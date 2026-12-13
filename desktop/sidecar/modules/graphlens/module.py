"""Модуль «Граф» (GraphLens) — интерактивный редактор графа агента: палитра→холст→связи→
инспектор→проверка исполнимости→запуск. Граф хранится локально (SQLite), узлы-агенты
запускаются цепочкой через шлюз. Вёрстка — по ДС GraphLens.dc.html.

Развилка здесь исполняемая (Д2): условие живёт на ребре, при запуске становится предикатом
шага (`when` в server/pipeline_graph.py), а после запуска состояние возвращается на холст —
статусы шагов, причины пропуска и короткие значения из задания очереди.
"""
from __future__ import annotations

import json

from fastapi import APIRouter
from pydantic import BaseModel

from ... import db
from ... import abop_client as abop

MANIFEST = {"id": "graphlens", "title": "Граф", "icon": "graphlens", "ui": "graphlens", "order": 30}
router = APIRouter()

# Палитра блоков (типы узлов) — из макета.
PALETTE = [
    {"kind": "input", "label": "входящие", "glyph": "▸"},
    {"kind": "agent", "label": "агент", "glyph": "🤖"},
    {"kind": "tool", "label": "инструмент", "glyph": "🔧"},
    {"kind": "cond", "label": "условие", "glyph": "◈"},
    {"kind": "wait", "label": "ожидание", "glyph": "⏳"},
    {"kind": "output", "label": "наружу", "glyph": "↗"},
]

# Виды условий на рёбрах — те же слова, что понимает сервер (pipeline_graph._validate_when).
WHEN_KEYS = ("has", "empty", "min_count", "eq")


def _edges(raw: list) -> list[dict]:
    """Связи в один вид {a, b, when}: холст хранит их как [a, b] или [a, b, условие]."""
    out: list[dict] = []
    for e in raw or []:
        if isinstance(e, dict):
            a, b, w = e.get("a"), e.get("b"), e.get("when")
        elif isinstance(e, (list, tuple)) and len(e) >= 2:
            a, b, w = e[0], e[1], (e[2] if len(e) > 2 else None)
        else:
            continue
        out.append({"a": a, "b": b, "when": w if isinstance(w, dict) and w else None})
    return out


def _агент_источник(от, nodes: list, edges: list[dict]):
    """Чей результат читает условие на ребре: сам узел-источник, а если он декоративный
    («условие», «вход») — ближайший агентный узел над ним по потоку. Без этого условие,
    поставленное за декоративным узлом, читало бы пустоту и ветвь гасла всегда."""
    byid = {n.get("id"): n for n in nodes}
    корень = byid.get(от) or {}
    if корень.get("kind") == "agent" and корень.get("agent_id"):
        return от
    seen = {от}
    frontier = [от]
    while frontier:
        cur = frontier.pop(0)
        for e in edges:
            if e["b"] == cur and e["a"] not in seen:
                seen.add(e["a"])
                n = byid.get(e["a"]) or {}
                if n.get("kind") == "agent" and n.get("agent_id"):
                    return e["a"]
                frontier.append(e["a"])
    return None


def _с_путями(w: dict, шаг: str) -> dict:
    """Путь условия на холсте относителен («находки»); шагу нужен абсолютный («n1.находки»)."""
    out = dict(w)
    for k in ("has", "empty"):
        if k in out:
            out[k] = f"{шаг}.{out[k]}"
    if isinstance(out.get("min_count"), dict):
        mc = dict(out["min_count"])
        mc["path"] = f"{шаг}.{mc.get('path')}"
        mc["n"] = int(mc.get("n") or 0)
        out["min_count"] = mc
    if isinstance(out.get("eq"), dict):
        eq = dict(out["eq"])
        eq["path"] = f"{шаг}.{eq.get('path')}"
        out["eq"] = eq
    return out


def _условия_ошибки(w, где: str) -> list[str]:
    if not isinstance(w, dict) or not w:
        return [f"{где}: условие описывается объектом"]
    errs: list[str] = []
    bad = [k for k in w if k not in WHEN_KEYS]
    if bad:
        errs.append(f"{где}: неизвестное условие {', '.join(map(str, bad))} (есть {', '.join(WHEN_KEYS)})")
    if "has" in w and not str(w.get("has") or "").strip():
        errs.append(f"{где}: у «непусто» не указано поле (например «находки»)")
    if "empty" in w and not str(w.get("empty") or "").strip():
        errs.append(f"{где}: у «пусто» не указано поле")
    mc = w.get("min_count")
    if "min_count" in w:
        if not isinstance(mc, dict) or not str((mc or {}).get("path") or "").strip():
            errs.append(f"{где}: «не меньше N» — поле и число записей")
        else:
            try:
                int(mc.get("n"))
            except (TypeError, ValueError):
                errs.append(f"{где}: «не меньше N» — число записей должно быть числом")
    eq = w.get("eq")
    if "eq" in w and (not isinstance(eq, dict) or not str((eq or {}).get("path") or "").strip()):
        errs.append(f"{где}: «поле равно» — поле и значение")
    return errs


class GraphIn(BaseModel):
    name: str = "Новый граф"
    nodes: list = []
    edges: list = []


class RunGraphIn(BaseModel):
    id: int
    task: str
    name: str = ""      # имя цепочки, в которую превращается граф


def _row(g: dict) -> dict:
    g["nodes"] = json.loads(g.get("nodes") or "[]")
    g["edges"] = json.loads(g.get("edges") or "[]")
    return g


@router.get("/palette")
def palette() -> list[dict]:
    return PALETTE


@router.get("/graphs")
def graphs() -> list[dict]:
    return [_row(g) for g in db.q("SELECT id,name,nodes,edges FROM graphs ORDER BY updated_at DESC")]


@router.post("/graphs")
def create(body: GraphIn) -> dict:
    gid = db.run("INSERT INTO graphs(name,nodes,edges,updated_at) VALUES(?,?,?,?)",
                 (body.name, json.dumps(body.nodes, ensure_ascii=False), json.dumps(body.edges), db.now()))
    return {"ok": True, "id": gid}


@router.patch("/graphs/{gid}")
def update(gid: int, body: GraphIn) -> dict:
    db.run("UPDATE graphs SET name=?,nodes=?,edges=?,updated_at=? WHERE id=?",
           (body.name, json.dumps(body.nodes, ensure_ascii=False), json.dumps(body.edges), db.now(), gid))
    return {"ok": True}


@router.delete("/graphs/{gid}")
def delete(gid: int) -> dict:
    db.run("DELETE FROM graphs WHERE id=?", (gid,))
    return {"ok": True}


@router.post("/check")
def check(body: GraphIn) -> dict:
    """Проверка исполнимости: доступность компонентов, связность, циклы, условия на рёбрах."""
    nodes = body.nodes or []
    edges = _edges(body.edges or [])
    ids = {n["id"] for n in nodes}
    byid = {n.get("id"): n for n in nodes}
    issues = []
    if not nodes:
        return {"ok": False, "issues": ["Холст пуст — добавьте блоки."]}
    # висячие связи
    for e in edges:
        if e["a"] not in ids or e["b"] not in ids:
            issues.append("Есть связь к несуществующему узлу.")
            break
    # связность (слабая): все узлы достижимы из входного/любого
    adj: dict = {n["id"]: set() for n in nodes}
    for e in edges:
        if e["a"] in adj and e["b"] in adj:
            adj[e["a"]].add(e["b"]); adj[e["b"]].add(e["a"])
    if len(nodes) > 1:
        seen = set(); stack = [nodes[0]["id"]]
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x); stack += [y for y in adj[x] if y not in seen]
        if len(seen) < len(nodes):
            issues.append("Не все блоки связаны (есть изолированные).")
    # циклы (в ориентированном графе)
    dadj: dict = {n["id"]: [] for n in nodes}
    for e in edges:
        if e["a"] in dadj and e["b"] in dadj:
            dadj[e["a"]].append(e["b"])
    WHITE, GREY, BLACK = 0, 1, 2
    color = {n["id"]: WHITE for n in nodes}
    cyc = [False]

    def dfs(u):
        color[u] = GREY
        for v in dadj[u]:
            if color[v] == GREY:
                cyc[0] = True
            elif color[v] == WHITE:
                dfs(v)
        color[u] = BLACK
    for n in nodes:
        if color[n["id"]] == WHITE:
            dfs(n["id"])
    if cyc[0]:
        issues.append("Обнаружен цикл — поток не завершится.")
    # честность (UX-аудит D-H10): исполняются только узлы «агент», и только с привязкой к каталогу.
    agent_nodes = [n for n in nodes if n.get("kind") == "agent"]
    for n in agent_nodes:
        if not str(n.get("agent_id") or "").strip():
            issues.append(f"Узел «{n.get('label') or 'агент'}» не привязан к агенту из каталога — выберите его в инспекторе.")
    if not agent_nodes:
        issues.append("В графе нет ни одного узла «агент» — запускать нечего.")
    # условия на рёбрах (Д2): развилка исполняется, только если предикат читает реальный шаг
    cond_count = 0
    for e in edges:
        if not e["when"]:
            continue
        cond_count += 1
        где = (f"условие на связи «{(byid.get(e['a']) or {}).get('label') or e['a']}»"
               f" → «{(byid.get(e['b']) or {}).get('label') or e['b']}»")
        errs = _условия_ошибки(e["when"], где)
        issues += errs
        if errs:
            continue
        tgt = byid.get(e["b"]) or {}
        if tgt.get("kind") != "agent":
            issues.append(f"{где}: условие стоит на связи в декоративный узел — применяться не к чему")
        if _агент_источник(e["a"], nodes, edges) is None:
            issues.append(f"{где}: читать нечего — над источником связи нет агентного узла с результатом")
    # два условия одного вида в один шаг не сольются: сервер проверил бы только одно
    per_target: dict = {}
    for e in edges:
        if e["when"]:
            per_target.setdefault(e["b"], []).extend(e["when"].keys())
    for k, keys in per_target.items():
        dup = {x for x in keys if keys.count(x) > 1}
        if dup:
            issues.append(f"узлу «{(byid.get(k) or {}).get('label') or k}» задано по два условия вида "
                          f"{', '.join(sorted(dup))} — оставьте по одному")
    other = [n for n in nodes if n.get("kind") != "agent"]
    warnings = []
    if other:
        kinds = sorted({str(n.get("kind")) for n in other})
        warnings.append(f"Узлы {', '.join(kinds)} ({len(other)}) — разметка потока: при запуске выполняются только узлы «агент».")
    return {"ok": not issues, "issues": issues, "warnings": warnings, "nodes": len(nodes), "edges": len(edges),
            "runnable": len(agent_nodes), "conditions": cond_count}


@router.post("/run")
def run(body: RunGraphIn) -> dict:
    """Запуск графа: агентные узлы в топологическом порядке — цепочкой через шлюз.
    Условия на рёбрах становятся предикатами шагов (`when`), путь — от шага-источника."""
    rows = db.q("SELECT name,nodes,edges FROM graphs WHERE id=?", (body.id,))
    if not rows:
        return {"ok": False, "error": "not_found"}
    _gname = rows[0]["name"] or ""
    nodes = json.loads(rows[0]["nodes"] or "[]")
    edges = _edges(json.loads(rows[0]["edges"] or "[]"))
    # порядок: топосорт; берём только агентные узлы
    order = [n["id"] for n in nodes]  # простой порядок добавления как fallback
    indeg = {n["id"]: 0 for n in nodes}
    dadj: dict = {n["id"]: [] for n in nodes}
    for e in edges:
        if e["a"] in indeg and e["b"] in indeg:
            dadj[e["a"]].append(e["b"]); indeg[e["b"]] += 1
    if edges:
        q = [i for i in indeg if indeg[i] == 0]; topo = []
        while q:
            x = q.pop(0); topo.append(x)
            for y in dadj[x]:
                indeg[y] -= 1
                if indeg[y] == 0:
                    q.append(y)
        if len(topo) == len(nodes):
            order = topo
    byid = {n["id"]: n for n in nodes}
    agent_nodes = [byid[i] for i in order if byid[i].get("kind") == "agent"]
    if not agent_nodes:
        return {"ok": False, "error": "no_agents", "message": "В графе нет агентных узлов."}
    # Узел без привязанного агента исполнять нечем. Раньше такой узел всё равно «работал» — модель
    # отвечала от его имени, и это выглядело результатом.
    bound = [n for n in agent_nodes if n.get("agent_id")]
    skipped = [str(n.get("label") or n.get("id")) for n in agent_nodes if not n.get("agent_id")]
    if not bound:
        return {"ok": False, "error": "no_agent_id",
                "message": "Ни у одного узла не выбран агент. Откройте узел и привяжите агента — "
                           "граф исполняется настоящими агентами, а не пересказом модели."}

    # Граф → цепочка ABOP: узел-агент становится шагом, ребро — зависимостью «после»,
    # условие на ребре — предикатом шага. Имена шагов свои, идентификаторы переводятся.
    ids = {n["id"] for n in bound}
    idx = {x["id"]: "n" + str(j) for j, x in enumerate(bound, 1)}
    steps = []
    for i, n in enumerate(bound, 1):
        after = [e["a"] for e in edges if e["b"] == n["id"] and e["a"] in ids]
        st = {"id": "n" + str(i), "agent_id": str(n["agent_id"]), "deliver": n.get("deliver") or "chat"}
        if after:
            st["after"] = [idx[a] for a in after if a in idx]
        when: dict = {}
        for e in edges:
            if e["b"] != n["id"] or not e["when"]:
                continue
            src = e["a"] if e["a"] in idx else _агент_источник(e["a"], nodes, edges)
            if src and src in idx:
                when.update(_с_путями(e["when"], idx[src]))
        if when:
            st["when"] = when
        steps.append(st)
    if len(steps) < 2:
        # Один шаг цепочкой не бывает — запускаем агента напрямую, это тот же настоящий прогон.
        try:
            r = abop.run_async(agent_id=steps[0]["agent_id"], context=body.task, no_cache=True,
                               deliver=steps[0].get("deliver") or "chat")
        except abop.AbopError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "kind": "run", "job_id": r.get("job_id"), "status": r.get("status"),
                "skipped": skipped, "map": {str(bound[0]["id"]): "run"},
                "message": "Запущен прогон агента. Результат появится в разделе «Прогоны»."}
    try:
        pl = abop._req("POST", "/api/pipelines",
                       {"name": (body.name or _gname or "Граф из десктопа"), "steps": steps}, timeout=60)
        # Асинхронно: цепочка уходит в очередь заданиями, окно не висит и результат не теряется,
        # если пользователь закроет раздел.
        started = abop._req("POST", "/api/pipelines/" + str(pl.get("id")) + "/run?async=1",
                            {"context": body.task}, timeout=60)
    except abop.AbopError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "kind": "pipeline", "pipeline_id": pl.get("id"),
            "job_id": (started or {}).get("job_id"), "steps_total": len(steps), "skipped": skipped,
            "map": idx,
            "message": f"Цепочка из {len(steps)} шагов запущена настоящим движком ABOP. "
                       "Ход и результат — в разделе «Прогоны»."}


def _кратко(data: dict) -> dict:
    """Короткие значения на холст: полные данные — в карточке прогона."""
    out: dict = {}
    for k, v in (data or {}).items():
        if isinstance(v, list):
            out[str(k)] = (f"{len(v)} шт." if v else "пусто")
        elif isinstance(v, dict):
            out[str(k)] = f"{len(v)} полей"
        else:
            out[str(k)] = str(v)[:80]
    return out


@router.get("/job/{job_id}")
def job_state(job_id: str) -> dict:
    """Состояние задания на холст: статус и по шагам — готово/пропущен/ошибка, причина, значения.
    Сайдкар не решает — переносит слова сервера (тот же тонкий прокси, что у остальных модулей)."""
    try:
        j = abop.run_job(job_id)
    except abop.AbopError as e:
        return {"ok": False, "error": str(e)}
    steps_out: list[dict] = []
    for st in (j.get("steps") or []):
        if not isinstance(st, dict):
            continue
        row = {"step": st.get("id"), "агент": st.get("agent_name") or st.get("agent_id") or ""}
        if st.get("skipped") and st.get("reason"):
            row["статус"] = "пропущен"; row["причина"] = str(st["reason"])[:200]
        elif st.get("error"):
            row["статус"] = "ошибка"; row["причина"] = str(st["error"])[:200]
        elif st.get("join"):
            row["статус"] = "готово"; row["слияние"] = st.get("note") or ""
        elif st.get("run_id"):
            row["статус"] = "готово"; row["прогон"] = st.get("run_id")
            row["значения"] = _кратко(st.get("data") or {})
        else:
            row["статус"] = "готово"
        steps_out.append(row)
    out = {"ok": True, "job_id": job_id, "status": j.get("status"), "kind": j.get("kind") or "run",
           "run_id": j.get("run_id"), "error": j.get("error"), "position": j.get("position") or 0,
           "steps": steps_out, "объяснение": j.get("объяснение") or ""}
    if (j.get("kind") or "run") == "pipeline":
        out["progress"] = j.get("progress") or {}
    return out

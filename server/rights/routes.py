"""`/api/rights/*` — шаг 3 плана имплементации прав (docs/ACCESS_RIGHTS_IMPL_PLAN.md §7).

UI не считает права: читает view-model и шлёт пакет изменённых строк, сервер превращает пакет
в гранты, отзывы и заявки. Ошибки — конверт `detail = {code, why: [...]}`, чтобы машинный код
доходил до интерфейса. Режимы гейтов и тень (§4, шаг 1) — `gates.py` и две ручки `/api/rights/gates`."""

from __future__ import annotations

import html
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from .. import bot_links, channel_tokens, kc_admin, llm_keys, mail, mcp_registry, systems_store, tenancy
from ..deps import _LEVELS, _role_level, _sub, уровень_не_ниже, user
from . import gates, hooks, notify, resolver, store, subjects

router = APIRouter()

OP = ("read", "write", "confirm", "allow")
OP_LABEL = {"allow": "доступ", "read": "чтение", "write": "изменение", "confirm": "с подтверждением",
            "narrow": "сужение", "deny": "запрет"}
KIND_LABEL = {"role": "Роль", "dept": "Отдел", "system": "Система", "tool": "Инструмент", "models": "Модели",
              "llm_key": "Ключ", "channel": "Канал", "mcp_client": "MCP-клиент", "agent": "Агент",
              "workspace": "Воркспейс"}
# Разделы карточки и шторки прав: id · подпись · заголовок (слово владельца 19.12: одна куча «инструменты,
# системы, подключения» — мусор, каждый вид своим разделом-аккордеоном). Агента здесь нет: он субъект
# прав, а не ресурс — его строки не собираются и не показываются
SECS = (("inh", "Наследует", "Наследует"), ("tools", "Инструменты", "Инструменты · MCP-серверы"),
        ("systems", "Системы", "Системы"), ("links", "Подключения", "Подключения · каналы, ключи, воркспейсы"),
        ("clients", "Клиенты", "Клиенты MCP"), ("models", "Модели", "Модели"),
        ("extra", "Доп. права", "Дополнительные роли"), ("who", "Доступ", "Доступ к отделам"))
SEC_KINDS = {"tools": ("tool",), "systems": ("system",), "links": ("channel", "llm_key", "workspace"),
             "clients": ("mcp_client",), "models": ("models",), "extra": ("role",), "who": ("dept",)}
HIDDEN_KINDS = ("agent",)


# ── доступ, ошибки, срок ─────────────────────────────────────────────────────────────────────

def _err(status: int, code: str, *why: str) -> HTTPException:
    return HTTPException(status, detail={"code": code, "why": [w for w in why if w]})


def _actor(u: dict) -> str:
    return str(u.get("sub") or u.get("name") or "?")


def _name(u: dict) -> str:
    """Имя действующего для текста уведомлений (sub — только если имени нет)."""
    return str(u.get("name") or u.get("display") or _actor(u))


def _owns(u: dict, rec: dict) -> bool:
    sb = rec.get("created_by_sub") or ""
    cb = rec.get("created_by") or ""
    return (bool(sb) and sb == _actor(u)) or (bool(cb) and cb in (_actor(u), u.get("name"), u.get("email")))


def _read(u: dict) -> None:
    if not уровень_не_ниже(u, "support"):
        raise _err(403, "forbidden", f"раздел прав читают support и admin (у вас {u.get('level')})")


def _admin(u: dict) -> None:
    if not уровень_не_ниже(u, "admin"):
        raise _err(403, "forbidden", "выдавать, отзывать и решать заявки может только admin")


async def _editable(u: dict, kind: str, rec: dict) -> str:
    """Кто вправе править строки субъекта: 'full' — admin, 'limited' — manager по своим агентам
    (сузить в пределах потолка); иначе 403."""
    if уровень_не_ниже(u, "admin"):
        return "full"
    if kind == "agent" and уровень_не_ниже(u, "manager") and _owns(u, rec):
        return "limited"
    raise _err(403, "forbidden", "выдавать и отзывать права может только admin",
               "свои агенты — сузить в пределах потолка (manager)")


async def _readable(u: dict, kind: str, rec: dict) -> bool:
    if уровень_не_ниже(u, "support") or (kind == "user" and rec.get("id") == _actor(u)):
        return True
    return kind in ("agent", "service") and _owns(u, rec)


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:  # noqa: BLE001 — пустое или не-JSON тело
        b = {}
    return b if isinstance(b, dict) else {}


def _term(t, *, who: str) -> tuple[date | None, bool]:
    """Срок → (till, never). Принимает {days} | {date} | 'never' | число дней | 'YYYY-MM-DD'.
    Нет срока — 422 term_required (лестница 7·30·90·180·365 — в UI, сервер проверяет наличие)."""
    if t in (None, "", {}):
        raise _err(422, "term_required", f"укажите срок: {who}")
    if isinstance(t, bool):
        raise _err(422, "term_required", f"срок не понят: {t!r}")
    if isinstance(t, (int, float)):
        return date.today() + timedelta(days=int(t)), False
    if isinstance(t, str):
        s = t.strip().lower()
        if s == "never":
            return None, True
        try:
            return date.fromisoformat(s[:10]), False
        except ValueError:
            raise _err(422, "term_required", f"срок не понят: {t!r}")
    if isinstance(t, dict):
        if t.get("never"):
            return None, True
        if t.get("days"):
            return date.today() + timedelta(days=int(t["days"])), False
        if t.get("date"):
            return date.fromisoformat(str(t["date"])[:10]), False
    raise _err(422, "term_required", f"срок не понят: {t!r}")


def _revision(if_match: str | None, current: int) -> None:
    if if_match is None:
        return
    want = str(if_match).strip().removeprefix("W/").strip('"')
    if want and want != str(current):
        raise _err(409, "revision_conflict", f"строки уже изменились (ревизия {current}, у вас {want}) — обновите")


# ── субъекты и эффект ────────────────────────────────────────────────────────────────────────

async def _resolve(kind: str, sid: str) -> dict | None:
    if kind == "user":
        return await subjects.user(sid)
    if kind == "agent":
        return await subjects.agent(sid)
    if kind == "dept":
        return await subjects.department(sid)
    if kind == "service":
        return await subjects.service(sid)
    return None


async def _live_department(kind: str, sid: str, rkind: str, resid: str) -> None:
    """Через отдел в архиве (шаг 2 плана прав: `status` реестра) новых строк и заявок не заводим —
    снимать и запрещать можно. Отдела-субъекта и отдела-ресурса касается одинаково."""
    for fid in {sid if kind == "dept" else "", resid if rkind == "dept" else ""} - {""}:
        d = await subjects.department(fid)
        if d is not None and d.get("status") == "archived":
            raise _err(422, "dept_archived", f"отдел «{d['title']}» в архиве — новые строки и заявки через него не заводятся")


async def _effect(kind: str, rec: dict, people: list[dict] | None = None):
    """Эффект субъекта: человек — роли и отдел из Keycloak; агент — семья отдела + владелец звеном;
    сервис-аккаунт (G8) — отдел-владелец, одна роль лестницы, звено — создатель."""
    if kind == "user":
        dept = rec.get("dept_id") or ""
        return await store.effective(kind="user", subject_id=rec["id"], dept_ids=[dept] if dept else [],
                                     roles=rec.get("roles") or [], base_level=rec.get("level"))
    if kind == "service":
        dept = rec.get("dept_id") or ""
        lv = rec.get("level") if rec.get("level") in _LEVELS else _LEVELS[0]
        owner, od = None, ""
        creator = await subjects.user(str(rec.get("created_by_sub"))) if rec.get("created_by_sub") else None
        if creator is not None:
            od = creator.get("dept_id") or ""
            owner = await store.effective(kind="user", subject_id=creator["id"], dept_ids=[od] if od else [],
                                          roles=creator.get("roles") or [], base_level=creator.get("level"))
        return await store.effective(kind="service", subject_id=rec["id"], dept_ids=[dept] if dept else [],
                                     roles=[lv], base_level=lv, owner=owner)
    if kind == "agent":
        dept = rec.get("family") or ""
        owner_rec = subjects.owner_of(rec.get("created_by") or "", people if people is not None else await subjects.users(),
                                      rec.get("created_by_sub") or "")
        roles: list = []
        owner = None
        if owner_rec:
            od = owner_rec.get("dept_id") or ""
            roles = list(owner_rec.get("roles") or [])
            owner = await store.effective(kind="user", subject_id=owner_rec["id"], dept_ids=[od] if od else [],
                                          roles=roles, base_level=owner_rec.get("level"))
        return await store.effective(kind="agent", subject_id=rec["id"], dept_ids=[dept] if dept else [],
                                     roles=roles, owner=owner)
    return None


def _base(kind: str, rec: dict, people: list[dict]) -> tuple[list, list]:
    """Базовые роли и отделы строки субъекта: человек — из Keycloak; сервис-аккаунт — его роль
    лестницы и отдел-владелец; агент — роли владельца и семья отдела."""
    if kind == "user":
        return list(rec.get("roles") or []), [rec["dept_id"]] if rec.get("dept_id") else []
    if kind == "service":
        return ([rec["level"]] if rec.get("level") in _LEVELS else []), [rec["dept_id"]] if rec.get("dept_id") else []
    owner = subjects.owner_of(rec.get("created_by") or "", people, rec.get("created_by_sub") or "")
    return list(owner.get("roles") or []) if owner else [], [rec["family"]] if rec.get("family") else []


def _n(n: int, one: str, few: str, many: str) -> str:
    """«1 инструмент · 2 инструмента · 5 инструментов»."""
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    return f"{n} {few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many}"


def _коротко(text: str) -> str:
    """Имя системы — имя до описания в заметке реестра: режем по самому раннему разделителю (« → », «. »,
    «; », « — », «: », « / »), но так, чтобы осталось ≥ 3 знаков со сбалансированными скобками; иначе вся
    заметка до 60 знаков. «Трекер задач (аналог Jira) → issue. …» → «Трекер задач (аналог Jira)»,
    «1С:Бухгалтерия (снимок…)» и «No-code БД (как база 1С: …)» остаются целыми."""
    cuts = sorted({i for sep in (" → ", ". ", "; ", " — ", ": ", " / ") for i in [text.find(sep)] if i > 0})
    for i in cuts:
        head = text[:i].strip()
        if len(head) >= 3 and head.count("(") == head.count(")"):
            return head[:60]
    return text.strip()[:60]


async def _mcp_clients() -> list[dict]:
    """Клиенты MCP — headless-клиенты realm abop с префиксом mcp- (те же, что в витрине «Шлюзы»).
    Keycloak не настроен или не ответил — пусто: шторка прав обязана открыться и без него."""
    if not kc_admin.configured():
        return []
    try:
        r = await kc_admin.call("GET", f"/admin/realms/{kc_admin.realm()}/clients", params={"max": 200})
    except Exception:  # noqa: BLE001
        return []
    if r.status != 200 or not isinstance(r.body, list):
        return []
    return [c for c in r.body if str(c.get("clientId") or "").startswith("mcp-")]


async def _catalog() -> dict[tuple[str, str], dict]:
    """Что можно выдать — по живым реестрам на момент запроса (шторка открылась — спросили, что есть и
    что подключено): роли, отделы, системы, MCP-серверы с инструментами, ключи, каналы, клиенты MCP + всё,
    что встречается в потолках (org, отделы). Строка каталога несёт `live` — {on: bool, txt}: подключено ли
    сейчас и чем это видно; сводка по каталогу — `_live`. Вид `models` — одна строка, модели — её сегменты."""
    out: dict = {}

    def add(kind: str, rid: str, name: str | None = None, **kw) -> None:
        key = (kind, rid)
        if key not in out:
            out[key] = {"kind": kind, "id": rid, "name": name or rid, **kw}

    seen: list[str] = []
    for p in await subjects.users():
        seen += p.get("roles") or []
    for r in subjects.known_roles(seen):
        if not r["id"].startswith("default-roles-"):  # служебная композитная роль realm — не право
            add("role", r["id"], ladder=r["ladder"], level=r["level"])
    for d in await subjects.departments():
        add("dept", d["id"], d["title"])
    systems = await systems_store.all()
    names = [_коротко(s.get("note") or s["id"]) for s in systems]
    for s, nm in zip(systems, names):
        if names.count(nm) > 1:  # одинаковое короткое имя («клиент реестра: …») — различает только заметка
            nm = (s.get("note") or s["id"]).strip()[:60]
        scope = [str(x) for x in (s.get("scope") or [])]
        add("system", s["id"], nm,
            live={"on": True, "txt": f"{s.get('kind') or 'rest'} · " + ("область: " + ", ".join(scope) if scope else "всем")})
    for s in await mcp_registry.all():
        if s.get("status") != "approved":
            continue  # черновик и отозванный — не ресурс, «Настроить» они не мусорят
        tools = [t.get("name") for t in (s.get("tools") or []) if isinstance(t, dict)]
        add("tool", s["id"], s.get("title") or s["id"], items=tools,
            live={"on": True, "txt": "утверждён · " + _n(len(tools), "инструмент", "инструмента", "инструментов")})
    for k in await llm_keys._все():
        on, used = bool(k.get("active")), str(k.get("last_used_at") or "")[:10]
        add("llm_key", k.get("id") or "", k.get("name") or k.get("id"),
            live={"on": on, "txt": ("активен" if on else "выключен") + (f" · расход {used}" if used else "")})
    binds = await channel_tokens.действующие()
    for ch in channel_tokens.КАНАЛЫ:
        n = sum(1 for b in binds if b.get("канал") == ch)
        add("channel", ch, ch, live={"on": n > 0, "n": n, "txt": _n(n, "привязка", "привязки", "привязок")})
    for c in await _mcp_clients():
        cid, on = str(c.get("clientId") or ""), bool(c.get("enabled", True))
        add("mcp_client", cid, cid, live={"on": on, "txt": "включён" if on else "отключён"})
    add("models", "", "Модели")
    ceil = await store.list_grants(subject_kind="org", state="active") + await store.list_grants(subject_kind="dept", state="active")
    for g in ceil:
        add(g["resource_kind"], g["resource_id"])
        lst = (g.get("scope") or {}).get("list")
        if g["resource_kind"] == "models" and isinstance(lst, list):
            out[("models", "")]["items"] = sorted(set(out[("models", "")].get("items") or []) | set(lst))
    return out


def _live(cat: dict) -> dict:
    """«Что подключено сейчас» — строкой в шапку «Настроить»; считается из тех же строк каталога,
    одним опросом реестров с ними."""
    lv: dict = {"systems": 0, "servers": 0, "tools": 0, "keys": [0, 0], "channels": {}, "clients": [0, 0], "workspaces": 0}
    for (_kind, rid), c in cat.items():
        on = bool((c.get("live") or {}).get("on"))
        if _kind == "system":
            lv["systems"] += 1
        elif _kind == "tool":
            lv["servers"] += 1
            lv["tools"] += len(c.get("items") or [])
        elif _kind == "llm_key":
            lv["keys"][0 if on else 1] += 1
        elif _kind == "channel":
            lv["channels"][rid] = int((c.get("live") or {}).get("n") or 0)
        elif _kind == "mcp_client":
            lv["clients"][0 if on else 1] += 1
        elif _kind == "workspace":
            lv["workspaces"] += 1
    return lv


def _lvl(name: str) -> int:
    return _LEVELS.index(name) if name in _LEVELS else -1


def _row(c: dict, eff, own: list[dict], *, base_roles=(), base_depts=(), limited: bool = False) -> dict:
    """Строка view-model: {id, kind, res, name, sub, st, op, ops, seg, segs, lim, off, till, never, why, lock, grant_ids}."""
    key = (c["kind"], c["id"])
    e = eff.res.get(key) if eff is not None else None
    inherited = bool(e) and e.get("action") != "deny"
    acts = {g["action"] for g in own}
    if "deny" in acts or ("narrow" in acts and not (own[0].get("scope") or {}).get("list")):
        st = "off"
    elif own:
        st = "on"
    elif inherited:
        st = "inh"
    else:
        st = "off"
    sc = (e or {}).get("scope") or {}
    own_sc = (own[0].get("scope") or {}) if own else {}
    if own and own[0]["action"] in OP:
        op = own[0]["action"]
    elif inherited and e["action"] in OP:
        op = e["action"]
    else:
        op = "read"
    tills = [g["till"] for g in own if g.get("till")]
    return {"id": f"{c['kind']}:{c['id']}", "kind": c["kind"], "res": c["id"], "name": c["name"],
            "sub": c.get("sub") or (c.get("live") or {}).get("txt") or KIND_LABEL.get(c["kind"], c["kind"]),
            "live": c.get("live"),
            "st": st, "op": op, "ops": list(OP) if c["kind"] in ("tool", "system", "agent", "workspace") else ["allow"],
            "seg": list(own_sc.get("list") or sc.get("list") or []),
            "segs": list(c.get("items") or sc.get("list") or []),
            "lim": own_sc.get("limit") if own else sc.get("limit"),
            "off": list(own_sc.get("off") or []), "till": min(tills) if tills else None,
            "never": bool(own) and all(g.get("never") for g in own),
            "why": list((e or {}).get("why") or []), "lock": (not inherited and not own) and not limited,
            "grant_ids": [g["id"] for g in own], "dept": (own[0].get("dept_id") if own else None)}


def _role_row(c: dict, eff, own: list[dict], base_roles) -> dict:
    rid = c["id"]
    ladder = bool(c.get("ladder"))
    st = "on" if own else ("inh" if rid in base_roles else "off")
    tills = [g["till"] for g in own if g.get("till")]
    ceiling = _lvl(eff.ceiling) if eff is not None and eff.ceiling else None
    lock = rid == "admin" or (ladder and ceiling is not None and _lvl(rid) > ceiling)
    return {"id": f"role:{rid}", "kind": "role", "res": rid, "name": rid, "sub": "уровень" if ladder else "доп. роль",
            "st": st, "op": "allow", "ops": ["allow"], "seg": [], "segs": [], "lim": None, "off": [],
            "till": min(tills) if tills else None, "never": bool(own) and all(g.get("never") for g in own),
            "why": [w for w in (eff.why_level if eff is not None else []) if w.get("layer")] if st == "on" else [],
            "lock": lock, "grant_ids": [g["id"] for g in own], "dept": (own[0].get("dept_id") if own else None),
            "ladder": ladder}


def _dept_row(c: dict, own: list[dict], base_depts) -> dict:
    did = c["id"]
    st = "on" if own else ("inh" if did in base_depts else "off")
    tills = [g["till"] for g in own if g.get("till")]
    return {"id": f"dept:{did}", "kind": "dept", "res": did, "name": c["name"], "sub": "отдел",
            "st": st, "op": "allow", "ops": ["allow"], "seg": [], "segs": [], "lim": None, "off": [],
            "till": min(tills) if tills else None, "never": bool(own) and all(g.get("never") for g in own),
            "why": [], "lock": False, "grant_ids": [g["id"] for g in own], "dept": did}


def _dept_secs(cat: dict, own_by: dict, fid: str) -> list[dict]:
    """Разделы вкладки «Настроить» отдела: весь каталог строками «в потолке / не в потолке» — та же
    машина черновика, что у субъекта, но без «наследует» (наследство отдела — org, в эффект не входит)."""
    secs = [{"id": i, "tab": t, "title": h, "rows": []} for i, t, h in SECS if i not in ("inh", "extra")]
    by_sec = {s["id"]: s for s in secs}
    for key, c in cat.items():
        if key[0] in ("role", *HIDDEN_KINDS):
            continue
        if key[0] == "dept":
            if key[1] != fid:  # доступ к самому себе не выдаётся
                by_sec["who"]["rows"].append(_dept_row(c, own_by.get(key, []), ()))
            continue
        sec = next((s for s in SECS if key[0] in SEC_KINDS.get(s[0], ())), None)
        if sec is not None:
            by_sec[sec[0]]["rows"].append(_row(c, None, own_by.get(key, []), limited=True))
    for s in secs:
        s["rows"].sort(key=lambda r: (r["st"] != "on", r["name"].lower()))
    return secs


async def _card(kind: str, rec: dict, *, mode: str) -> dict:
    """Карточка субъекта в форме шторки: шапка, лид наследования, разделы со строками."""
    people = await subjects.users()
    eff = await _effect(kind, rec, people)
    grants = await store.list_grants(subject_kind=kind, subject_id=rec["id"], state="active")
    cat = await _catalog()
    own_by: dict = {}
    for g in grants:
        own_by.setdefault((g["resource_kind"], g["resource_id"]), []).append(g)
    base_roles, base_depts = _base(kind, rec, people)
    depts = await subjects.departments_map()
    limited = mode == "limited"
    secs = [{"id": i, "tab": t, "title": h, "rows": []} for i, t, h in SECS]
    by_sec = {s["id"]: s for s in secs}
    for key, c in cat.items():
        if key[0] == "role":
            row = _role_row(c, eff, own_by.get(key, []), base_roles)
            by_sec["extra"]["rows"].append(row)
        elif key[0] in HIDDEN_KINDS:
            continue
        elif key[0] == "dept":
            by_sec["who"]["rows"].append(_dept_row(c, own_by.get(key, []), base_depts))
        else:
            sec = next(s for s in SECS if key[0] in SEC_KINDS.get(s[0], ()))
            by_sec[sec[0]]["rows"].append(_row(c, eff, own_by.get(key, []), base_roles=base_roles,
                                               base_depts=base_depts, limited=limited))
    for s in secs:
        s["rows"].sort(key=lambda r: (r["st"] != "on", r["st"] != "inh", r["name"].lower()))
    lvl = eff.level if eff is not None else None
    sub_lv = {"user": "роль из Keycloak", "service": "роль сервис-аккаунта"}.get(kind, "роли владельца")
    inh_rows = [{"id": "inh:level", "name": f"Уровень {lvl}", "sub": sub_lv, "st": "inh", "lock": True},
                {"id": "inh:dept", "name": "Отдел: " + (" · ".join(depts.get(d, d) for d in eff.depts) if eff.depts else "нет"),
                 "sub": "потолок отдела", "st": "inh", "lock": True}]
    by_sec["inh"]["rows"] = inh_rows
    dept_txt = " · ".join(depts.get(d, d) for d in eff.depts) if eff.depts else "без отдела"
    lead = (f"Наследует потолок отдела «{dept_txt}»" + (f" (уровень ≤ {eff.ceiling})" if eff.ceiling else "")
            + f" · базовая роль {_role_level(base_roles)}")
    head = {"id": rec["id"], "name": rec.get("name") or rec.get("title") or rec["id"],
            "meta": " · ".join(x for x in (lvl, dept_txt if dept_txt != "без отдела" else None, rec.get("status")) if x),
            "level": lvl, "ceiling": eff.ceiling if eff is not None else None, "depts": list(eff.depts) if eff is not None else [],
            "roles": sorted(set(base_roles) | set(eff.roles if eff is not None else [])),
            "email": rec.get("email"), "username": rec.get("username"), "enabled": rec.get("enabled", True),
            "family": rec.get("family"), "status": rec.get("status"), "version": rec.get("version"),
            "autonomy": rec.get("autonomy_max"), "owner": rec.get("created_by"), "until": rec.get("until")}
    reqs = await store.list_requests(subject_kind=kind, subject_id=rec["id"], state="open")
    return {"kind": kind, "head": head, "lead": lead, "secs": secs, "live": _live(cat), "requests": reqs,
            "revision": eff.revision if eff is not None else await store.revision(),
            "can": {"edit": mode, "request": kind == "user" and mode == "self"}}


# ── ручки: чтение ────────────────────────────────────────────────────────────────────────────

@router.get("/api/rights/me")
async def rights_me(u: dict = Depends(user)) -> dict:
    rec = {"id": _actor(u), "roles": u.get("roles") or [], "level": _role_level(u.get("roles") or []),
           "dept_id": "" if u.get("department") in ("*", None) else u.get("department")}
    eff = await _effect("user", rec)
    reqs = await store.list_requests(requested_by=_actor(u), state="open")
    # отделы, где вызывающий — руководитель (поле реестра head_sub, шаг 2)
    head_of = [d["id"] for d in await subjects.departments() if d.get("head_sub") == rec["id"]]
    return {"level": eff.level, "roles": eff.roles, "depts": eff.depts, "ceiling": eff.ceiling,
            "why_level": eff.why_level, "res": resolver.res_list(eff), "revision": eff.revision,
            "head_of": head_of,
            "requests_open": len(reqs), "can": {"read": уровень_не_ниже(u, "support"),
                                               "grant": уровень_не_ниже(u, "admin"), "request": True}}


@router.get("/api/rights/catalog")
async def rights_catalog(kind: str = "", q: str = "", u: dict = Depends(user)) -> dict:
    _read(u)
    cat = await _catalog()
    items = [c for c in cat.values() if c["kind"] not in HIDDEN_KINDS and (not kind or c["kind"] == kind)
             and (not q or q.lower() in c["name"].lower() or q.lower() in c["id"].lower())]
    items.sort(key=lambda c: (c["kind"], c["name"].lower()))
    return {"items": items, "kinds": KIND_LABEL}


@router.get("/api/rights/subjects")
async def rights_subjects(kind: str = "user", q: str = "", u: dict = Depends(user)) -> dict:
    _read(u)
    if kind not in ("user", "agent", "dept", "service"):
        raise _err(422, "bad_request", f"kind {kind!r}: user | agent | dept | service")
    depts = await subjects.departments_map()
    if kind == "user":
        by: dict = {}
        for g in await store.list_grants(subject_kind="user", state="active"):
            by.setdefault(g["subject_id"], []).append(g)
        items = [{"id": p["id"], "name": p["name"], "username": p["username"], "email": p["email"],
                  "level": p["level"], "roles": p["roles"], "dept_id": p["dept_id"],
                  "dept": depts.get(p["dept_id"], p["department"]) if p["dept_id"] else p["department"],
                  "enabled": p["enabled"], "personal": len(by.get(p["id"], [])),
                  "till": min((g["till"] for g in by.get(p["id"], []) if g.get("till")), default=None)}
                 for p in await subjects.users()]
    elif kind == "agent":
        by = {}
        for g in await store.list_grants(subject_kind="agent", state="active"):
            by.setdefault(g["subject_id"], []).append(g)
        items = [{"id": a["id"], "name": a.get("name") or a["id"], "family": a.get("family"),
                  "dept": depts.get(a.get("family"), a.get("family")), "status": a.get("status"),
                  "version": a.get("version"), "autonomy": a.get("autonomy_max"), "role": a.get("role"),
                  "engine": a.get("engine"), "personal": len(by.get(a["id"], []))}
                 for a in await subjects.agents()]
    elif kind == "service":
        # сервис-аккаунты = клиенты MCP (G8): срок — атрибут `until` в realm, личные строки — те же гранты
        by = {}
        for g in await store.list_grants(subject_kind="service", state="active"):
            by.setdefault(g["subject_id"], []).append(g)
        items = [{"id": s["id"], "name": s["client_id"], "client_id": s["client_id"], "username": s["username"],
                  "level": s["level"], "roles": s["roles"], "dept_id": s["dept_id"],
                  "dept": depts.get(s["dept_id"], s["department"]) if s["dept_id"] else s["department"],
                  "enabled": s["enabled"], "till": s["until"] or None, "owner": s["created_by"] or None,
                  "personal": len(by.get(s["id"], []))}
                 for s in await subjects.services()]
    else:
        lv: dict = {}
        rows = await store.list_grants(subject_kind="dept", state="active")
        for g in rows:
            if g["resource_kind"] == "role" and _lvl(g["resource_id"]) > _lvl(lv.get(g["subject_id"], "")):
                lv[g["subject_id"]] = g["resource_id"]
        people, agents = await subjects.users(), await subjects.agents()
        names = {p["id"]: p["name"] for p in people}
        items = [{"id": d["id"], "name": d["title"], "builtin": d["builtin"], "kind": d["kind"],
                  "ceiling": lv.get(d["id"]), "rows": sum(1 for g in rows if g["subject_id"] == d["id"]),
                  "users": sum(1 for p in people if p.get("dept_id") == d["id"]),
                  "agents": sum(1 for a in agents if a.get("family") == d["id"]),
                  # реестр отдела (шаг 2): руководитель, статус, кадровый ключ
                  "head": names.get(d.get("head_sub")) or (d.get("head_sub") and "не найден") or None,
                  "status": d.get("status") or "active", "hr_key": d.get("hr_key")}
                 for d in await subjects.departments()]
    q = (q or "").strip().lower()
    if q:
        items = [x for x in items if q in (x.get("name") or "").lower() or q in x.get("id", "").lower()
                 or q in (x.get("email") or "").lower() or q in (x.get("username") or "").lower()]
    return {"kind": kind, "items": items, "configured": kc_admin.configured() if kind in ("user", "service") else True,
            "revision": await store.revision()}


@router.get("/api/rights/subjects/{kind}/{sid}")
async def rights_subject(kind: str, sid: str, u: dict = Depends(user)) -> dict:
    rec = await _resolve(kind, sid)
    if rec is None:
        raise _err(404, "not_found", f"{kind} {sid} не найден")
    if not await _readable(u, kind, rec):
        raise _err(403, "forbidden", "карточку читают support, admin, сам человек и владелец агента")
    if уровень_не_ниже(u, "admin") or (kind == "agent" and уровень_не_ниже(u, "manager") and _owns(u, rec)):
        mode = "full" if уровень_не_ниже(u, "admin") else "limited"
    else:
        mode = "self" if kind == "user" and rec["id"] == _actor(u) else "none"
    return await _card(kind, rec, mode=mode)


@router.get("/api/rights/requests")
async def rights_requests(state: str = "open", mine: bool = False, u: dict = Depends(user)) -> list[dict]:
    flt = {"state": state} if state else {}
    if mine:
        return await store.list_requests(requested_by=_actor(u), **flt)
    _read(u)
    return await store.list_requests(**flt)


@router.get("/api/rights/audit")
async def rights_audit(subject: str = "", kind: str = "", limit: int = 100, u: dict = Depends(user)) -> list[dict]:
    _read(u)
    rows = await store.list_audit(limit=max(1, min(int(limit), 1000)))
    return [r for r in rows if (not subject or r.get("subject_id") == subject) and (not kind or r.get("subject_kind") == kind)]


@router.get("/api/rights/check")
async def rights_check(subject: str, kind: str, res_kind: str, res_id: str = "", action: str = "read",
                       item: str = "", u: dict = Depends(user)) -> dict:
    """«Почему есть доступ»: вердикт и цепочка why. О себе — каждый, о других — support."""
    if not уровень_не_ниже(u, "support") and not (kind == "user" and subject == _actor(u)):
        raise _err(403, "forbidden", "проверять чужие права могут support и admin")
    rec = await _resolve(kind, subject)
    if rec is None:
        raise _err(404, "not_found", f"{kind} {subject} не найден")
    eff = await _effect(kind, rec)
    v = resolver.check(eff, action, res_kind, res_id, item or None)
    return {"allow": v.allow, "code": v.code, "why": v.why, "level": eff.level, "revision": eff.revision}


@router.get("/api/rights/gates")
async def rights_gates(u: dict = Depends(user)) -> dict:
    """Режимы гейтов (off|shadow|enforce), расхождения тени за 7 и 30 дней, можно ли в enforce и
    последние 20 расхождений с причинами. Читают support и admin; ничего не включает."""
    _read(u)
    return await gates.report()


@router.post("/api/rights/gates/{name}")
async def rights_gate_mode(name: str, request: Request, u: dict = Depends(user)) -> dict:
    """Сменить режим гейта — только admin: `{mode: off|shadow|enforce}` (аудит `gate_switch`).
    В enforce — только после N чистых дней тени, иначе 409 `shadow_not_clean`; `{force: true}` —
    сразу, по слову владельца (помечается `forced`); назад — всегда."""
    _admin(u)
    if name not in gates.GATES:
        raise _err(404, "unknown_gate", f"гейт «{name}» не из: {', '.join(gates.GATES)}")
    body = await _body(request)
    want = str(body.get("mode") or "").strip()
    if want not in gates.MODES:
        raise _err(422, "bad_mode", f"режим — один из: {', '.join(gates.MODES)}")
    try:
        rec = await gates.set_mode(name, want, by=_actor(u), force=body.get("force") is True)
    except gates.NotClean as ex:
        raise _err(409, "shadow_not_clean", *ex.why)
    return {"gate": {**rec, "name": name}}


@router.get("/api/rights/departments/{fid}")
async def rights_department(fid: str, u: dict = Depends(user)) -> dict:
    _read(u)
    d = await subjects.department(fid)
    if d is None:
        raise _err(404, "not_found", f"отдел {fid} не найден")
    rows = await store.list_grants(subject_kind="dept", subject_id=fid, state="active")
    cat = await _catalog()
    own_by: dict = {}
    for g in rows:
        own_by.setdefault((g["resource_kind"], g["resource_id"]), []).append(g)
    level_rows = [g for g in rows if g["resource_kind"] == "role" and _lvl(g["resource_id"]) >= 0]
    ceiling = max((g["resource_id"] for g in level_rows), key=_lvl, default=None)
    people, agents = await subjects.users(), await subjects.agents()
    head = next((p for p in people if p["id"] == d.get("head_sub")), None)
    return {"id": d["id"], "name": d["title"], "mission": d["mission"], "builtin": d["builtin"],
            "ceiling": ceiling,
            # реестр отдела (шаг 2 плана прав): руководитель по sub из Keycloak, статус, кадровый ключ
            "head": {"id": head["id"], "name": head["name"], "username": head.get("username"),
                     "email": head.get("email"), "level": head["level"], "enabled": head.get("enabled", True)}
                    if head else None,
            "head_sub": d.get("head_sub"), "status": d.get("status") or "active", "hr_key": d.get("hr_key"),
            "rows": [_row(c, None, own_by.get(key, [])) for key, c in cat.items() if key in own_by and key[0] != "role"]
            + [_role_row(c, None, own_by.get(key, []), ()) for key, c in cat.items() if key in own_by and key[0] == "role"],
            # вкладка «Настроить»: весь каталог строками «в потолке / не в потолке»; уровень лестницы — сегментом, не строкой
            "levels": [lv for lv in _LEVELS if lv != "admin"], "secs": _dept_secs(cat, own_by, fid), "live": _live(cat),
            "people": [{"id": p["id"], "name": p["name"], "level": p["level"]} for p in people if p.get("dept_id") == fid],
            "agents": [{"id": a["id"], "name": a.get("name") or a["id"], "status": a.get("status")}
                       for a in agents if a.get("family") == fid],
            "revision": await store.revision()}


# ── ручки: запись ────────────────────────────────────────────────────────────────────────────

async def _close_sessions(kind: str, rec: dict) -> bool:
    """Эпоха сессий субъекта + logout в Keycloak (для человека)."""
    return await hooks.close_sessions(kind, rec)


async def _apply_rows(kind: str, sid: str, rows: list[dict], *, own_by: dict, eff, cat: dict, base_roles,
                      base_depts, by: str, who: str, basis: str, limited: bool, dry: bool) -> list[str]:
    """Пакет строк → гранты/отзывы. Сначала весь пакет проверяется (dry=True), потом применяется тем же
    кодом — ошибка в середине не оставляет половину выдач."""
    notes: list[str] = []
    role_grants = [g for (rk, _), gs in own_by.items() if rk == "role" for g in gs]
    for row in rows:
        rkind, _, resid = str(row.get("id") or "").partition(":")
        c = cat.get((rkind, resid))
        if c is None:
            raise _err(422, "bad_request", f"неизвестный ресурс {row.get('id')!r}")
        own = own_by.get((rkind, resid), [])
        st = row.get("st")
        if st not in ("on", "off"):
            raise _err(422, "bad_request", f"{c['name']}: st {st!r} не из on | off")
        if st == "on":
            await _live_department("dept" if row.get("dept") else "", str(row.get("dept") or ""), rkind, resid)
        if st == "off":
            if own:
                if not dry:
                    for g in own:
                        off = await store.revoke(grant_id=g["id"], by=by, reason=basis or "выключено строкой", actor_sub=by)
                        await notify.revoked(off, off["revoke_reason"], who)
                notes.append(f"отозвано: {c['name']}")
                continue
            e = eff.res.get((rkind, resid)) if eff is not None else None
            if e is None or rkind in ("role", "dept"):
                continue  # не было строки — нечего выключать
            if limited and (rkind not in resolver.DEPT_SCOPED and rkind != "models"):
                raise _err(403, "forbidden", f"{c['name']}: без права админа не выключить")
            till, never = _term(row.get("till"), who=c["name"])
            if not dry:
                await store.add_grant(subject_kind=kind, subject_id=sid, resource_kind=rkind, resource_id=resid,
                                      action="narrow" if limited else "deny", source="admin", granted_by=by,
                                      scope={} if limited else None, basis=basis, dept_id=row.get("dept"),
                                      till=till, never=never, actor_sub=by)
            notes.append(("сужено до пустого: " if limited else "запрещено: ") + c["name"])
            continue
        # st == on
        op = row.get("op") if row.get("op") in OP else "read"
        scope: dict = {}
        if rkind == "models":
            seg = [s for s in (row.get("seg") or []) if isinstance(s, str)]
            allseg = c.get("items") or []
            if seg and (not allseg or set(seg) < set(allseg)):
                scope["list"] = [s for s in seg if not allseg or s in allseg]
        if rkind == "llm_key" and isinstance(row.get("lim"), (int, float)):
            scope["limit"] = row["lim"]
        if isinstance(row.get("off"), list) and row["off"]:
            scope["off"] = list(row["off"])
        action = "narrow" if "list" in scope else op
        # «сузить» (мокап «Права агента», m2): пересечение со списком выше ничего не выдаёт — без срока и без
        # основания (слово владельца 18.12: срок — для всякой выдачи); в журнал — стандартная формулировка
        if action == "narrow":
            till, never, basis = None, True, basis or "сужение: пересечение со списком выше"
        else:
            if not str(basis or "").strip():
                raise _err(422, "basis_required", f"основание обязательно: {c['name']}")
            till, never = _term(row.get("till"), who=c["name"])
        e = eff.res.get((rkind, resid)) if eff is not None else None
        inherited = bool(e) and e.get("action") != "deny"
        if limited:
            if rkind in ("role", "dept") or not inherited or resolver._RANK.get(action, 0) > resolver._RANK.get(e["action"], 0) \
                    and action != "narrow":
                raise _err(403, "forbidden", f"{c['name']}: выше потолка — подайте заявку админу")
        if rkind == "role":
            if resid == "admin":
                raise _err(422, "exceeds_ceiling", "admin личной строкой не выдаётся — только роль в Keycloak")
            if c.get("ladder") and eff is not None and eff.ceiling and _lvl(resid) > _lvl(eff.ceiling):
                raise _err(422, "exceeds_ceiling", f"{resid} выше потолка отдела ({eff.ceiling}) — через заявку")
            other = bool(row.get("dept")) and row.get("dept") not in base_depts
            same = [g for g in role_grants if (bool(g.get("dept_id")) and g["dept_id"] not in base_depts) == other]
            if not own and len(same) >= (1 if other else 2):
                raise _err(422, "limit_reached", "доп. ролей не больше двух в своём отделе и одной в другом")
        dept_id = row.get("dept") or None
        if not dry:
            if own:
                if own[0]["action"] != action or (own[0].get("scope") or {}) != scope:
                    await store.amend(grant_id=own[0]["id"], action=action, scope=scope, by=by, reason=basis, actor_sub=by)
                for g in own[1:]:
                    await store.revoke(grant_id=g["id"], by=by, reason="заменено строкой", actor_sub=by)
                notes.append("изменено: " + c["name"])
            else:
                try:
                    await store.add_grant(subject_kind=kind, subject_id=sid, resource_kind=rkind, resource_id=resid,
                                          action=action, source="admin", granted_by=by, scope=scope, basis=basis,
                                          dept_id=dept_id, till=till, never=never, actor_sub=by)
                except ValueError as ex:
                    raise _err(422, "bad_request", str(ex))
                notes.append(("сужено: " if action == "narrow" else "выдано: ") + c["name"])
        else:
            notes.append(("изменено: " if own else ("сужено: " if action == "narrow" else "выдано: ")) + c["name"])
    return notes


@router.put("/api/rights/subjects/{kind}/{sid}")
async def rights_put_subject(kind: str, sid: str, request: Request, if_match: str | None = Header(None),
                             u: dict = Depends(user)) -> dict:
    """«Сохранить изменения (N)»: `{rows: [{id, st, op, seg, lim, off, till, dept?}], basis}` + `If-Match`."""
    rec = await _resolve(kind, sid)
    if rec is None:
        raise _err(404, "not_found", f"{kind} {sid} не найден")
    mode = await _editable(u, kind, rec)
    body = await _body(request)
    _revision(if_match, await store.revision())
    rows = [r for r in (body.get("rows") or []) if isinstance(r, dict)]
    by = _actor(u)
    if rows:
        people = await subjects.users()
        eff = await _effect(kind, rec, people)
        grants = await store.list_grants(subject_kind=kind, subject_id=sid, state="active")
        own_by: dict = {}
        for g in grants:
            own_by.setdefault((g["resource_kind"], g["resource_id"]), []).append(g)
        cat = await _catalog()
        base_roles, base_depts = _base(kind, rec, people)
        kw = dict(own_by=own_by, eff=eff, cat=cat, base_roles=base_roles, base_depts=base_depts, by=by,
                  who=_name(u), basis=str(body.get("basis") or "").strip(), limited=mode == "limited")
        await _apply_rows(kind, sid, rows, dry=True, **kw)
        notes = await _apply_rows(kind, sid, rows, dry=False, **kw)
        store.clear_cache()
    else:
        notes = []
    return {"ok": True, "notes": notes, "revision": await store.revision(),
            "card": await _card(kind, rec, mode=mode)}


@router.post("/api/rights/subjects/{kind}/{sid}/revoke-all")
async def rights_revoke_all(kind: str, sid: str, request: Request, u: dict = Depends(user)) -> dict:
    """Отзыв одного субъекта — одно действие: все строки, открытые заявки, сессии. Причина обязательна."""
    rec = await _resolve(kind, sid)
    if rec is None:
        raise _err(404, "not_found", f"{kind} {sid} не найден")
    _admin(u)
    reason = str((await _body(request)).get("reason") or "").strip()
    if not reason:
        raise _err(422, "basis_required", "укажите причину отзыва")
    by = _actor(u)
    active = await store.list_grants(subject_kind=kind, subject_id=sid, state="active")
    for g in active:
        await store.revoke(grant_id=g["id"], by=by, reason=reason, actor_sub=by)
    for r in await store.list_requests(subject_kind=kind, subject_id=sid, state="open"):
        await store.set_request(request_id=r["id"], state="cancelled", by=by, deny_reason=reason, actor_sub=by)
    # шаг 5 (§5): одни действием — и сторонние сторы: ключи vk-, привязки каналов, MCP-клиенты субъекта
    stores = await hooks.revoke_stores(kind, rec, by=u, reason=reason)
    await notify.revoked_all(kind, sid, len(active), reason, _name(u))
    await store.audit(action="revoke_all", subject_kind=kind, subject_id=sid, actor_sub=by,
                      after={"revoked": [g["id"] for g in active], "stores": stores}, reason=reason)
    sessions = await _close_sessions(kind, rec)
    store.clear_cache()
    return {"ok": True, "revoked": len(active), "stores": stores, "sessions_closed": sessions,
            "revision": await store.revision()}


@router.post("/api/rights/subjects/{kind}/{sid}/sessions")
async def rights_close_sessions(kind: str, sid: str, u: dict = Depends(user)) -> dict:
    rec = await _resolve(kind, sid)
    if rec is None:
        raise _err(404, "not_found", f"{kind} {sid} не найден")
    _admin(u)
    ok = await _close_sessions(kind, rec)
    await store.audit(action="session_close", subject_kind=kind, subject_id=sid, actor_sub=_actor(u))
    return {"ok": True, "sessions_closed": ok}


@router.post("/api/rights/grants")
async def rights_add_grant(request: Request, u: dict = Depends(user)) -> dict:
    """Выдать напрямую (admin): {subject_kind, subject_id, res_kind, res_id, action, term, basis, scope?, dept_id?}."""
    _admin(u)
    b = await _body(request)
    rec = await _resolve(b.get("subject_kind", ""), str(b.get("subject_id") or ""))
    if rec is None:
        raise _err(404, "not_found", "субъект не найден")
    basis = str(b.get("basis") or "").strip()
    if not basis:
        raise _err(422, "basis_required", "основание обязательно")
    till, never = _term(b.get("term"), who=str(b.get("res_id") or ""))
    await _live_department(str(b.get("subject_kind") or ""), str(b["subject_id"]), str(b.get("res_kind") or ""),
                           str(b.get("res_id") or ""))
    try:
        return await store.add_grant(subject_kind=b["subject_kind"], subject_id=str(b["subject_id"]),
                                     resource_kind=str(b.get("res_kind") or ""), resource_id=str(b.get("res_id") or ""),
                                     action=str(b.get("action") or "allow"), source="admin", granted_by=_actor(u),
                                     scope=b.get("scope") or {}, basis=basis, dept_id=b.get("dept_id"),
                                     till=till, never=never, actor_sub=_actor(u))
    except (KeyError, ValueError) as ex:
        raise _err(422, "bad_request", str(ex))


@router.patch("/api/rights/grants/{gid}")
async def rights_patch_grant(gid: str, request: Request, u: dict = Depends(user)) -> dict:
    """Сузить, сменить операцию или лимит — не срок (продление = новая строка с новым основанием)."""
    _admin(u)
    b = await _body(request)
    new = await store.amend(grant_id=gid, action=b.get("action"), scope=b.get("scope"), by=_actor(u),
                            reason=str(b.get("basis") or b.get("reason") or ""), actor_sub=_actor(u))
    if new is None:
        raise _err(404, "not_found", f"строка {gid} не найдена или не активна")
    store.clear_cache()
    return new


@router.post("/api/rights/grants/{gid}/revoke")
async def rights_revoke_grant(gid: str, request: Request, u: dict = Depends(user)) -> dict:
    _admin(u)
    reason = str((await _body(request)).get("reason") or "").strip()
    if not reason:
        raise _err(422, "basis_required", "укажите причину отзыва")
    new = await store.revoke(grant_id=gid, by=_actor(u), reason=reason, actor_sub=_actor(u))
    if new is None:
        raise _err(404, "not_found", f"строка {gid} не найдена или не активна")
    await notify.revoked(new, reason, _name(u))
    store.clear_cache()
    return new


@router.post("/api/rights/requests")
async def rights_post_request(request: Request, u: dict = Depends(user)) -> dict:
    """Подать заявку: {subject_kind, subject_id, res_kind, res_id, action, term?, basis, scope?, dept_id?}.
    О себе — каждый, за своего агента — manager и выше."""
    b = await _body(request)
    sk, sid = str(b.get("subject_kind") or ""), str(b.get("subject_id") or "")
    me = _actor(u)
    if sk == "user" and sid == me:
        pass
    elif sk == "agent" and уровень_не_ниже(u, "manager"):
        a = await subjects.agent(sid)
        if a is None:
            raise _err(404, "not_found", "агент не найден")
        if not _owns(u, a):
            raise _err(403, "forbidden", "заявка за агента — только за своего")
    else:
        raise _err(403, "forbidden", "заявка о себе — каждый; за агента — его владелец с уровнем manager")
    basis = str(b.get("basis") or "").strip()
    if not basis:
        raise _err(422, "basis_required", "основание обязательно")
    await _live_department(sk, sid, str(b.get("res_kind") or ""), str(b.get("res_id") or ""))
    try:
        req = await store.add_request(subject_kind=sk, subject_id=sid, resource_kind=str(b.get("res_kind") or ""),
                                      resource_id=str(b.get("res_id") or ""), action=str(b.get("action") or "allow"),
                                      requested_by=me, scope=b.get("scope") or {}, basis=basis,
                                      dept_id=b.get("dept_id"), actor_sub=me)
    except ValueError as ex:
        raise _err(422, "bad_request", str(ex))
    await notify.request_open(req, _name(u))
    return req


@router.post("/api/rights/requests/{rid}/decide")
async def rights_decide(rid: str, request: Request, u: dict = Depends(user)) -> dict:
    """Решить заявку: `{grant: {term, basis}}` или `{deny: {reason}}` (admin). Выдача и решение — пара записей
    одного решения: грант `source=request` с `request_id`, затем состояние заявки."""
    _admin(u)
    reqs = await store.list_requests(id=rid)
    req = reqs[0] if reqs else None
    if req is None:
        raise _err(404, "not_found", f"заявка {rid} не найдена")
    if req["state"] != "open":
        raise _err(409, "revision_conflict", f"заявка уже решена: {req['state']}")
    b = await _body(request)
    me = _actor(u)
    if isinstance(b.get("grant"), dict):
        g = b["grant"]
        basis = str(g.get("basis") or "").strip()
        if not basis:
            raise _err(422, "basis_required", "основание обязательно")
        till, never = _term(g.get("term"), who=req["resource_id"] or req["resource_kind"])
        await _live_department(req["subject_kind"], req["subject_id"], req["resource_kind"], req["resource_id"])
        try:
            grant = await store.add_grant(subject_kind=req["subject_kind"], subject_id=req["subject_id"],
                                          resource_kind=req["resource_kind"], resource_id=req["resource_id"],
                                          action=req["action"], source="request", granted_by=me,
                                          scope=req.get("scope") or {}, basis=basis, dept_id=req.get("dept_id"),
                                          till=till, never=never, request_id=rid, actor_sub=me)
        except ValueError as ex:
            raise _err(422, "bad_request", str(ex))
        new = await store.set_request(request_id=rid, state="granted", by=me, grant_id=grant["id"], actor_sub=me)
    elif isinstance(b.get("deny"), dict):
        reason = str(b["deny"].get("reason") or "").strip()
        if not reason:
            raise _err(422, "basis_required", "укажите причину отказа")
        new = await store.set_request(request_id=rid, state="denied", by=me, deny_reason=reason, actor_sub=me)
    else:
        raise _err(422, "bad_request", "нужно {grant: {term, basis}} или {deny: {reason}}")
    if new is not None:
        await notify.request_decided(req, new, _name(u))
    store.clear_cache()
    return new or req


@router.post("/api/rights/requests/{rid}/cancel")
async def rights_cancel_request(rid: str, u: dict = Depends(user)) -> dict:
    reqs = await store.list_requests(id=rid)
    req = reqs[0] if reqs else None
    if req is None:
        raise _err(404, "not_found", f"заявка {rid} не найдена")
    me = _actor(u)
    if req["requested_by"] != me and not уровень_не_ниже(u, "admin"):
        raise _err(403, "forbidden", "отменить заявку может подавший или admin")
    new = await store.set_request(request_id=rid, state="cancelled", by=me, deny_reason="отменено подавшим", actor_sub=me)
    if new is None:
        raise _err(409, "revision_conflict", f"заявка уже решена: {req['state']}")
    return new


@router.patch("/api/rights/departments/{fid}")
async def rights_patch_department(fid: str, request: Request, if_match: str | None = Header(None),
                                  u: dict = Depends(user)) -> dict:
    """Реестр отдела (шаг 2 плана прав, admin): `{head_sub?, status?, hr_key?, basis?}` + `If-Match`.
    `null` очищает поле, не переданное — остаётся как было. Руководитель — действующий пользователь
    realm (sub), статус `active | archived`, кадровый ключ — строка до 120 знаков, у отдела один.
    Журнал прав: `dept_edit` с было/стало. Отдел в архиве новых строк и заявок не получает."""
    _admin(u)
    d = await subjects.department(fid)
    if d is None:
        raise _err(404, "not_found", f"отдел {fid} не найден")
    b = await _body(request)
    _revision(if_match, await store.revision())
    new: dict = {}
    for k in ("head_sub", "status", "hr_key"):
        if k not in b:
            continue
        v = b[k]
        if v is not None and not isinstance(v, str):
            raise _err(422, "bad_request", f"{k}: ждём строку или null")
        v = (v or "").strip() or None
        if k == "status" and v not in ("active", "archived"):
            raise _err(422, "bad_request", "status: active | archived")
        if k == "hr_key" and v and len(v) > 120:
            raise _err(422, "bad_request", "hr_key: до 120 знаков")
        new[k] = v
    if new.get("head_sub"):
        p = await subjects.user(new["head_sub"])
        if p is None:
            raise _err(404, "not_found", f"пользователь {new['head_sub']} не найден в Keycloak")
        if not p.get("enabled", True):
            raise _err(422, "bad_request", f"{p['name']}: пользователь выключен — руководителем не ставится")
    if new.get("hr_key"):
        other = next((x for x in await subjects.departments() if x.get("hr_key") == new["hr_key"] and x["id"] != fid), None)
        if other:
            raise _err(409, "hr_key_taken", f"кадровый ключ уже у отдела «{other['title']}»")
    before = {k: d.get(k) for k in ("head_sub", "status", "hr_key")}
    after = {**before, **new}
    changed = [k for k in before if before[k] != after[k]]
    if changed:
        await subjects.set_registry(fid, **{k: after[k] for k in changed})
        await store.audit(action="dept_edit", subject_kind="dept", subject_id=fid, actor_sub=_actor(u),
                          before=before, after=after, reason=str(b.get("basis") or "").strip() or None)
    return {"ok": True, "changed": changed, **after, "revision": await store.revision()}


async def _mail_head(d: dict, notes: list[str], by_name: str) -> bool:
    """Решение владельца 18.12 (викторина №3–4): об изменении потолка письмо получает только
    руководитель отдела — когда он назначен и у него есть почта; релей недоступен — молча (не 500)."""
    head = await subjects.user(d["head_sub"]) if d.get("head_sub") else None
    if not head or not head.get("email"):
        return False
    items = "".join(f"<li>{html.escape(x)}</li>" for x in notes)
    ok, _ = await mail.отправить(
        head["email"], f"ABOP: потолок отдела «{d['title']}» изменён",
        f"<p>Администратор <b>{html.escape(by_name)}</b> изменил потолок отдела «<b>{html.escape(d['title'])}</b>»:</p>"
        f"<ul>{items}</ul><p style=\"color:#8a8fa3;font-size:12px\">Права доступа → Отделы → Настроить</p>")
    return ok


@router.put("/api/rights/departments/{fid}/ceiling")
async def rights_put_ceiling(fid: str, request: Request, if_match: str | None = Header(None),
                             u: dict = Depends(user)) -> dict:
    """Потолок отдела: `{rows: [{id, st, op?, seg?, lim?, off?, till}], basis}` + `If-Match`.
    Уровневая строка (role-лестница) одна: новая снимает прежнюю; off у строки отдела — отзыв строки.
    Отделу в архиве потолок не меняют (409 `dept_archived`); руководителю отдела — письмо."""
    _admin(u)
    d = await subjects.department(fid)
    if d is None:
        raise _err(404, "not_found", f"отдел {fid} не найден")
    if d.get("status") == "archived":
        raise _err(409, "dept_archived", f"отдел «{d['title']}» в архиве — сначала верните его в действующие")
    body = await _body(request)
    _revision(if_match, await store.revision())
    basis = str(body.get("basis") or "").strip()
    by = _actor(u)
    rows = await store.list_grants(subject_kind="dept", subject_id=fid, state="active")
    own_by: dict = {}
    for g in rows:
        own_by.setdefault((g["resource_kind"], g["resource_id"]), []).append(g)
    cat = await _catalog()
    notes: list[str] = []
    for row in [r for r in (body.get("rows") or []) if isinstance(r, dict)]:
        rkind, _, resid = str(row.get("id") or "").partition(":")
        c = cat.get((rkind, resid))
        if c is None:
            raise _err(422, "bad_request", f"неизвестный ресурс {row.get('id')!r}")
        own = own_by.get((rkind, resid), [])
        if row.get("st") == "off":
            for g in own:
                await store.revoke(grant_id=g["id"], by=by, reason=basis or "снято с потолка", actor_sub=by)
            notes.append(("снято: " if own else "нечего снимать: ") + c["name"])
            continue
        if not basis:
            raise _err(422, "basis_required", "основание обязательно")
        till, never = _term(row.get("till"), who=c["name"])
        op = row.get("op") if row.get("op") in OP + ("deny",) else "allow"
        scope: dict = {}
        if rkind == "models":
            seg = [s for s in (row.get("seg") or []) if isinstance(s, str)]
            if seg and (not c.get("items") or set(seg) < set(c["items"])):
                scope["list"] = [s for s in seg if not c.get("items") or s in c["items"]]
        if rkind == "llm_key" and isinstance(row.get("lim"), (int, float)):
            scope["limit"] = row["lim"]
        if isinstance(row.get("off"), list) and row["off"]:
            scope["off"] = list(row["off"])
        if rkind == "role":
            if resid not in _LEVELS:
                raise _err(422, "bad_request", "потолок отдела — уровень лестницы")
            for g in rows:
                if g["resource_kind"] == "role" and g["resource_id"] != resid:
                    await store.revoke(grant_id=g["id"], by=by, reason="потолок изменён", actor_sub=by)
            own = [g for g in own if g["resource_id"] == resid]
        if own:
            await store.amend(grant_id=own[0]["id"], action=op, scope=scope, by=by, reason=basis, actor_sub=by)
            notes.append("изменено: " + c["name"])
        else:
            try:
                await store.add_grant(subject_kind="dept", subject_id=fid, resource_kind=rkind, resource_id=resid,
                                      action=op, source="admin", granted_by=by, scope=scope, basis=basis,
                                      till=till, never=never, actor_sub=by)
            except ValueError as ex:
                raise _err(422, "bad_request", str(ex))
            notes.append("в потолок: " + c["name"])
    store.clear_cache()
    mailed = await _mail_head(d, notes, str(u.get("name") or _actor(u))) if notes else False
    return {"ok": True, "notes": notes, "mailed": mailed, "revision": await store.revision()}


# ── ручки: уведомления (шаг 5, аутбокс `rights_notify`) ───────────────────────────────────────

async def _prefs(u: dict) -> dict | None:
    """Подписки адресата: у бота кабинета — prefs привязки (привязки нет — выключено), у человека — все."""
    if not u.get("bot_id"):
        return None
    тен = u.get("tenant_active") or u.get("tenant") or tenancy.ПО_УМОЛЧАНИЮ
    настр = await bot_links.настройки(u["bot_id"], тен)
    return настр["prefs"] if настр else {"mode": "off"}


@router.get("/api/me/notify")
async def me_notify(limit: int = 50, u: dict = Depends(user)) -> dict:
    """Непрочитанные уведомления прав вызывающего, старые первыми: `{items: [{id, event, flag, text,
    subject_kind, subject_id, resource_kind, resource_id, created, payload}]}`. Бот кабинета забирает
    и отправляет в чат по своим подпискам (`PATCH /api/bot/me`: mode, decisions, rights), затем
    отмечает `POST /api/me/notify/sent`; человек (веб, десктоп) получает всё."""
    limit = max(1, min(int(limit), 200))
    prefs = await _prefs(u)
    items = [r for r in await store.notify_pending(to_sub=_sub(u), limit=limit) if notify.wanted(prefs, r["event"])]
    return {"items": items}


@router.post("/api/me/notify/sent")
async def me_notify_sent(request: Request, u: dict = Depends(user)) -> dict:
    """Отметить свои уведомления отправленными: `{ids: [int]}`; чужие и уже отмеченные не считаются."""
    ids = [x for x in ((await _body(request)).get("ids") or []) if isinstance(x, int) and not isinstance(x, bool)]
    return {"ok": True, "marked": await store.notify_sent(ids=ids, to_sub=_sub(u))}

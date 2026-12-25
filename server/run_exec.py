# -*- coding: utf-8 -*-
"""Исполнение прогона: от графа агента до доставленного результата.

Самый крупный слой, вынесенный из монолита (ADR-052, docs/RASKLADKA_SERVERA.md). Это не домен
маршрутов: ручек здесь нет вовсе. Это то, что домены ЗОВУТ — прогоны, агенты, триггеры, цепочки,
повтор задания из DLQ и пробный шаг. Пока он лежал в `web_api`, ни один из этих доменов не мог
переехать: каждый тянул бы приложение за собой.

Что здесь собрано, по порядку работы прогона:

* **границы данных** — `_gate_agent_data`, `_refresh_source_data`, `_data_fingerprint`: во что
  агенту можно смотреть, свежо ли это и каким снимком данных подписан прогон;
* **исполнение** — `execute_agent_run`: волны, бюджет, доска, кэш частей, HITL-гейты;
* **документ** — `_template_for_run`, `_build_report_html` и помощники раскладки: один
  визуальный язык отчёта (ADR-040);
* **доставка** — `_deliver_out_nodes`, `_send_channel`: наружу только через OUT-узел и только
  после подтверждения человека (ADR-014).

Зависимости наружу: сторы, ядро `ape`, контекст отчёта (`report_context`) и посадки карты
(`seat_ops` ниже — прогон записывает участки, которые подтвердил). `web_api` и `routes` отсюда не
импортируются: это и был смысл выноса.
"""
from __future__ import annotations

import asyncio as _asyncio
import json
import os
import re as _re
import time
import time as _time

from cli import ape

from . import access, admin_store, assembly, audit_store, blackboard, clients, dataplane_store
from . import delivery as delivery_mod
from . import decisions, doclink, hitl_store, identity_store, langfuse_trace, levels
from . import observability as obs
from . import personal_kb, process_store, report_compose, report_store, run_cache_store, run_card
from . import run_parts_store
from . import run_queue
from . import run_store, runner, schema_store, skill_records, skill_store, skill_templates, skill_tools
from . import kb_grants, slava, systems_store
from .config import settings
from .report_context import _labels_ctx, _report_context


async def seat_ops(agent: dict) -> list[str]:
    """Операции, которые закрывает агент: его действующие посадки. Прогон запоминает их, иначе
    подтвердить AS-IS нечем — ни одна таблица прогонов операции не знала (ADR-044).
    Живёт в движке, а не в маршрутах: спросить могут и прогон, и очередь — HTTP тут ни при чём."""
    audit_id = str(agent.get("contract_audit_id") or str(agent.get("id") or "").split(".v")[0])
    if not audit_id:
        return []
    try:
        return sorted({s["op_id"] for s in await process_store.seats_by_agent(audit_id)})
    except Exception as ex:  # noqa: BLE001 — прогон из-за карты падать не должен
        obs.log_event("warn", "process.seat_ops_fail", agent=agent.get("id"),
                      error=f"{type(ex).__name__}: {ex}")
        return []


async def _gate_agent_data(agent: dict, fam_key: str, actor: str) -> tuple[set, list]:
    """ABAC на пути ДАННЫХ: сущности агента, чьи наполняющие рецепты привязаны к системам (system_id)
    вне scope семьи, — закрываем. Возвращает (blocked_entities, data_denied[]). Отказы → аудит."""
    ents = set()
    for n in (agent.get("graph") or {}).get("nodes") or []:
        if n.get("kind") == "skill":
            sid = n.get("skill") or n.get("title")
            for ds in (ape.skill_datasources_resolved(sid) or []):
                if ds.get("entity"):
                    ents.add(ds["entity"])
    ent_sys: dict = {}
    for r in await dataplane_store.recipes_all():
        e, sid = r.get("entity"), r.get("system_id")
        if e and sid:
            ent_sys.setdefault(e, set()).add(sid)
    blocked, denied = set(), []
    for e in ents:
        sids = ent_sys.get(e) or set()
        if not sids:
            continue  # сущность не привязана к системе реестра (локально/публично) — не гейтим
        allowed_any = False
        for sid in sids:
            ok, _r = access.can_reach_system(fam_key, await systems_store.get(sid) or {})
            allowed_any = allowed_any or ok
        if not allowed_any:
            blocked.add(e)
            denied.append({"entity": e, "systems": sorted(sids)})
            await access.audit_denial(actor, fam_key, ",".join(sorted(sids)), "data:" + e, "система сущности вне scope")
    return blocked, denied


def _personal_fn(actor_sub: str, skill_schemas: dict):
    """Личное пространство — только навыкам, объявившим вход `{from: "personal"}` в контракте.

    Порядок задаёт НАВЫК, а не глобальная настройка: «составь БФТ» вправе опереться на заметки
    человека, «сверь ОДДС» — нет. Объявление входом видно в карточке навыка и в документации
    контракта, поэтому правило не прячется в коде сервера.
    """
    if not actor_sub:
        return None                      # без личности личное пространство не адресуется
    разрешено = set()
    for sid, схема in (skill_schemas or {}).items():
        вх = (схема or {}).get("inputs") or {}
        for ветка in ("required", "optional"):
            for i in вх.get(ветка) or []:
                if isinstance(i, dict) and i.get("from") == "personal":
                    разрешено.add(sid)
    if not разрешено:
        return None

    async def _fn(sid, entities, hint: str = ""):
        if sid not in разрешено:
            return []
        запрос = ((hint or "")[:400] + " " + " ".join(entities or [])).strip()
        куски = await personal_kb.search(actor_sub, запрос or "личные материалы", top_k=4)
        if куски:
            obs.log_event("info", "personal_kb.used", skill=sid, chunks=len(куски))
        return куски

    return _fn


def _agent_knowledge_fn(agent: dict, actor: str, used_extra=None):
    """Собрать knowledge_fn для прогона: RAG-запрос к корпусам знаний (sLAVA) с ABAC-гейтом.

    Корпусов может быть НЕСКОЛЬКО: агент «Управляющий графиком» цитирует и внутренний регламент
    («сколько рабочих дней у стадии»), и свод знаний PMBOK («почему резерв важнее срока»). Раньше
    брался первый узел с `corpus`, и второй свод молча терялся — половина обоснований исчезала из
    отчёта без всякой ошибки. Корпуса объявляются узлами графа (`node.corpus{collection|family,
    top_k}`); нет ни одного ⇒ корпус СЕМЬИ агента, нет и его ⇒ None (без RAG).
    """
    fam = agent.get("family")
    корпуса = []            # [(коллекция, семья-владелец, top_k, подпись)]
    for n in (agent.get("graph") or {}).get("nodes") or []:
        if n.get("kind") not in ("source", "doc"):
            continue
        c = n.get("corpus") or {}
        if not (c.get("collection") or c.get("family")):
            continue
        корпуса.append((c.get("collection") or slava.fam_collection(c.get("family")),
                        c.get("family"), int(c.get("top_k") or 4),
                        str(n.get("title") or c.get("label") or "")))
    if not корпуса and fam and fam != "*":
        корпуса.append((slava.fam_collection(fam), fam, 4, ""))
    if not корпуса:
        return None
    fam_key = access.scope_key(family=fam)
    # ABAC: корпус привязан к СЕМЬЕ и семья агента её не достигает → знание закрыто
    # (аналитик ≠ архитектура). Закрытый корпус выбрасываем, остальные остаются.
    разрешённые = [(кол, сем, k, подпись) for кол, сем, k, подпись in корпуса
                   if not (сем and fam != "*" and not access.can_reach_family(fam, сем))]
    отказано = [кол for кол, сем, _k, _п in корпуса
                if сем and fam != "*" and not access.can_reach_family(fam, сем)]

    async def _kfn(sid, entities, hint: str = ""):
        # запрос из методики навыка (домен-релевантный) + сущности — иначе sLAVA отсекает по релевантности
        q = ((hint or "")[:400] + " " + " ".join(entities)).strip() or f"нормы для {sid}"
        groups = []
        # Доверяем владельцу фактического индекса, а не произвольному corpus.family.
        if not kb_grants.enabled() or not fam or fam == "*":
            return []
        if not access.can_reach_family(fam, fam):
            return []
        aid = agent.get("id") or ""
        own = slava.fam_collection(fam)
        try:
            extras = await kb_grants.extra(fam, aid)
        except Exception:
            extras = set()  # недоступный реестр не расширяет права
        selected = {c for c, _, _, _ in разрешённые}
        plan = разрешённые + [(c, None, 4, "Дополнительный источник · " + c)
                             for c in sorted(extras - selected)]
        if отказано:
            await access.audit_denial(actor, fam_key, отказано[0], "knowledge",
                                      "семья без доступа к корпусу")
            отказано.clear()
        for кол, _сем, k, подпись in plan:
            # PMBOK в опубликованном графе management — исходный свод этой роли.
            if кол == own and not await kb_grants.own_allowed(fam):
                continue
            base = (кол == own or
                    (fam == "management" and кол == "slava_pm_body" and кол in selected))
            if not base and кол not in extras:
                await access.audit_denial(actor, fam_key, кол, "knowledge", "нет назначения")
                continue
            try:
                if not base:
                    if кол not in await kb_grants.extra(fam, aid):
                        continue
                    if used_extra is not None:
                        used_extra.add(кол)
                res = await slava.query(кол, q, top_k=k, tenant="abop")
            except Exception:  # noqa: BLE001 — корпус недоступен → без него, прогон не падает
                continue
            куски = []
            for s in (res.get("sources") or []):
                текст = str(s.get("text") or "")
                if not текст:
                    continue
                # Подпись корпуса едет с куском: регламент и отраслевой свод — разные по силе
                # основания, и читатель отчёта должен видеть, откуда взята норма.
                метка = подпись or кол
                куски.append("[%s] %s" % (метка, текст))
            if куски:
                groups.append((None if base else кол, куски))
        # Пока шёл поиск в следующих корпусах, срок первого мог истечь.
        if any(name for name, _ in groups):
            try:
                current = await kb_grants.extra(fam, aid)
            except Exception:
                current = set()
            groups = [(name, items) for name, items in groups if not name or name in current]
        if not any(name for name, _ in groups):
            return [item for _, items in groups for item in items]
        # Runner берёт четыре фрагмента. Даём каждому источнику по одному
        # за проход, сохраняя порядок релевантности внутри каждого ответа.
        from itertools import zip_longest
        rounds = zip_longest(*(items for _, items in groups))
        return [item for batch in rounds for item in batch if item is not None]
    return _kfn


async def _pick_template_id(result: dict) -> str:
    """Какая форма оформит этот результат.

    Сначала спрашиваем сами формы: та, что объявила себя для навыков прогона, знает предмет лучше
    общей. Если такой нет — выбираем по форме результата, как и раньше. Привязка живёт рядом с
    формой в базе, поэтому добавить бланк под вертикаль можно, не трогая код.
    """
    skills = [str(o.get("skill") or "") for o in (result.get("skill_outputs") or []) if o.get("skill")]
    try:
        by_skill = await report_store.template_for_skills(skills)
    except Exception:  # noqa: BLE001 — подбор по навыку усиление, а не условие работы отчёта
        by_skill = ""
    return by_skill or _auto_template_id(result)


def _run_skills(result: dict) -> list[str]:
    """Навыки прогона в порядке выполнения, без редактора: он задаёт вид, а не содержание."""
    out: list[str] = []
    for o in (result or {}).get("skill_outputs") or []:
        sid = str(o.get("skill") or "")
        if sid and sid != report_compose.EDITOR_SKILL and o.get("structured") and sid not in out:
            out.append(sid)
    return out


def _with_prose(form: dict | None, result: dict, names: dict | None = None) -> dict | None:
    """Дописать в форму разделы навыков, ответивших прозой.

    Бланк рисует только объявленные поля, поэтому навык без схемы в него не попадал — ни в выбранный
    бланк вертикали, ни в сшитый. Прогон на шесть навыков давал документ, в котором нет ни одного из
    них. Их текст — тоже работа, и место ему в документе, перед оговоркой и подписями.
    """
    if not form or not isinstance(form.get("layout"), list):
        return form
    extra = report_compose.prose_sections(result, names or {})
    if not extra:
        return form
    lay = list(form.get("layout") or [])
    tail = [b for b in lay if isinstance(b, dict) and b.get("t") in ("note", "sign", "svc")]
    head = [b for b in lay if b not in tail]
    out = dict(form)
    out["layout"] = head + extra + tail
    return out


async def _skill_names() -> dict:
    try:
        return {sid: (t.get("name") or sid) for sid, t in skill_templates.load_all().items()}
    except Exception:  # noqa: BLE001 — названия украшают, а не определяют документ
        return {}


async def _template_for_run(result: dict, forced: str = "") -> dict | None:
    """Форма этого прогона: выбранная или СШИТАЯ из бланков его навыков.

    Пока в прогоне навыки одной вертикали, правильно взять её бланк — он под эти результаты и
    согласован. Как только навыков из разных вертикалей больше одного, прежнее правило («форма,
    объявленная для наименьшего числа навыков») давало произвол: прогон из статус-отчёта, ADR, письма
    и БФТ получал бланк ADR, а остальные три навыка — общий хвост. Тогда документ сшивается: раздел
    каждого навыка из его бланка, в порядке выполнения.

    `forced` — форма, названная человеком или OUT-узлом: её не переигрываем.
    """
    if forced:
        return _with_prose(await report_store.get(forced) or await report_store.get("default"),
                           result, await _skill_names())
    # Редактор отчёта в прогоне — его раскладка главнее механической сшивки: он смотрел и на
    # результаты, и на задачу. Но только если раскладка прошла проверку; негодную отбрасываем и
    # говорим об этом в замечаниях, а не молча собираем документ наугад.
    lay, why = report_compose.editor_layout(result)
    base0 = await report_store.get("default")
    if lay:
        # Пригодную раскладку кладём в кэш: следующий прогон того же набора навыков обойдётся без
        # вызова модели. Сбой записи отчёт не ломает — он уже собран.
        try:
            _cid = report_compose.cache_id(_run_skills(result))
            if _cid and not await report_store.get(_cid):
                await report_store.save(_cid, {"name": "Авто-раскладка: " + ", ".join(_run_skills(result)),
                                               "html": report_compose.HTML, "css": (base0 or {}).get("css") or "",
                                               "layout": lay, "for_skills": []}, editor="report-editor")
        except Exception:  # noqa: BLE001
            pass
        return _with_prose(report_compose.with_editor(lay, title="Отчёт по задаче",
                                                      css=(base0 or {}).get("css") or ""),
                           result, await _skill_names())
    if why:
        result.setdefault("report_notes", []).append("раскладка редактора отброшена: " + why)
    # Кэш: раскладку для этого набора навыков редактор уже собирал — берём её, модель не нужна.
    _cid = report_compose.cache_id(_run_skills(result))
    if _cid:
        cached = await report_store.get(_cid)
        if cached and cached.get("layout"):
            # Кэш — это раскладка, собранная для ТАКОГО ЖЕ набора навыков, но на другом прогоне.
            # Поля в ответах могли быть другими, поэтому проверяем её так же, как свежую: иначе
            # документ соберётся из пустых граф и свалится в запасной путь.
            _why = report_compose.unresolved(cached["layout"], result)
            if _why:
                result.setdefault("report_notes", []).append("раскладка из кэша не подошла: " + _why)
            else:
                return _with_prose(report_compose.with_editor(cached["layout"], title="Отчёт по задаче",
                                                              css=(base0 or {}).get("css") or ""),
                                   result, await _skill_names())
    sids = _run_skills(result)
    forms: dict[str, str] = {}
    for sid in sids:
        try:
            forms[sid] = await report_store.template_for_skills([sid])
        except Exception:  # noqa: BLE001 — реестр недоступен: решит форма результата
            forms[sid] = ""
    distinct = {f for f in forms.values() if f}
    if len(distinct) < 2:
        return _with_prose(await report_store.get(await _pick_template_id(result))
                           or await report_store.get("default"), result, await _skill_names())
    names = {}
    try:
        names = {sid: (t.get("name") or sid) for sid, t in skill_templates.load_all().items()}
    except Exception:  # noqa: BLE001
        names = {}
    sections = []
    for sid in sids:
        tpl = await report_store.get(forms.get(sid) or "") if forms.get(sid) else None
        if tpl and tpl.get("layout"):
            sections.append((sid, names.get(sid) or sid, tpl["layout"]))
    if len(sections) < 2:      # сшивать нечего: у бланков нет раскладки (старые формы по виду)
        return _with_prose(await report_store.get(await _pick_template_id(result))
                           or await report_store.get("default"), result, await _skill_names())
    base = await report_store.get("default")
    return _with_prose(report_compose.compose(sections, title="Отчёт по задаче",
                                             css=(base or {}).get("css") or ""), result, names)


def _auto_template_id(result: dict) -> str:
    """Кейс-шаблон отчёта по форме результата (когда OUT-узел не задал report_template_id явно):
    расследования → invest; аудит-находки A/B/C/D → audit1c; structured-вывод навыка → digest; иначе default."""
    if result.get("investigations"):
        return "invest"
    if (result.get("findings_summary") or {}).get("by_class"):
        return "audit1c"
    for f in result.get("findings") or []:
        if isinstance(f, dict) and f.get("skill") and f.get("structured"):
            return "digest"
    return "default"


def _is_number(x) -> bool:
    """Значение — число? Нужно только для выключки вправо: так колонки цифр читаются столбиком."""
    if isinstance(x, bool):
        return False
    if isinstance(x, (int, float)):
        return True
    t = str(x or "").strip().replace(" ", "").replace("\u00a0", "").replace(",", ".")
    if not t:
        return False
    try:
        float(t)
        return True
    except ValueError:
        return False


def _label(key: str) -> str:
    """Имя поля человеку: «часы_план_факт» → «часы план факт»."""
    return str(key or "").replace("_", " ").strip()


def _kpi_html(d: dict, esc) -> str:
    """Ключевые показатели строкой плашек: их переносят в сводку выше по иерархии."""
    cells = "".join(f"<div class='kpi'><span class='k'>{esc(_label(k))}</span>"
                    f"<span class='v'>{esc(v)}</span></div>" for k, v in d.items())
    return f"<div class='kpis'>{cells}</div>"


def _structured_html(node, esc, depth: int = 0) -> str:
    """Структурный результат навыка — в HTML по форме данных.

    Список однородных записей становится таблицей: так видно колонку «отклонение» целиком, а не
    по одной строке на абзац. Словарь из одних чисел — строка показателей, прочий словарь — две
    колонки. Глубже трёх уровней не идём: дальше это уже не отчёт, а дамп, и его место в журнале.
    """
    if node is None or node == "" or node == [] or node == {}:
        return ""
    if isinstance(node, (str, int, float, bool)):
        return f"<p>{esc(node)}</p>"
    if isinstance(node, list):
        rows = [x for x in node if isinstance(x, dict)]
        if rows and len(rows) == len(node) and depth < 3:
            cols: list = []
            for r in rows:
                for k in r:
                    if k not in cols and not isinstance(r.get(k), (dict, list)):
                        cols.append(k)
            if cols:
                num = {c for c in cols
                       if all(_is_number(r.get(c)) for r in rows if str(r.get(c, "")).strip() != "")
                       and any(str(r.get(c, "")).strip() != "" for r in rows)}
                head = "".join(f"<th{' class=num' if c in num else ''}>{esc(_label(c))}</th>" for c in cols)
                body = ""
                for r in rows[:50]:
                    body += "<tr>" + "".join(
                        f"<td{' class=num' if c in num else ''}>{esc(r.get(c, ''))}</td>" for c in cols) + "</tr>"
                    deep = {k: v for k, v in r.items() if isinstance(v, (dict, list)) and v}
                    for k, v in deep.items():
                        body += (f"<tr><td colspan='{len(cols)}' class='sub'><b>{esc(_label(k))}:</b> "
                                 + _structured_html(v, esc, depth + 2) + "</td></tr>")
                more = f" · показаны первые 50 из {len(rows)}" if len(rows) > 50 else ""
                return (f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
                        f"<p class='cnt'>строк: {len(rows)}{more}</p>")
        return "<ul>" + "".join(
            f"<li>{_structured_html(x, esc, depth + 1) if not isinstance(x, (str, int, float, bool)) else esc(x)}</li>"
            for x in node[:50]) + "</ul>"
    if isinstance(node, dict):
        out = []
        plain = {k: v for k, v in node.items() if not isinstance(v, (dict, list))}
        if plain:
            nums = [k for k, v in plain.items() if _is_number(v)]
            # Сводка почти всегда лежит разделом внутри результата, а не на верхнем уровне,
            # поэтому плашки разрешены и на первом вложении. Глубже — уже подробности, им место
            # в обычной таблице.
            if depth <= 1 and len(plain) >= 3 and len(nums) >= len(plain) - 1:
                out.append(_kpi_html(plain, esc))     # сводка числами — крупно, строкой
            else:
                out.append("<table class='kv'>" + "".join(
                    f"<tr><th>{esc(_label(k))}</th><td{' class=num' if _is_number(v) else ''}>"
                    f"{esc(v)}</td></tr>" for k, v in plain.items()) + "</table>")
        for k, v in node.items():
            if isinstance(v, (dict, list)) and v:
                tag = "h4" if depth else "h3"
                out.append(f"<{tag}>{esc(_label(k))}</{tag}>" + _structured_html(v, esc, depth + 1))
        return "".join(out)
    return f"<p>{esc(node)}</p>"


_REPORT_CSS = (
    "@page{size:A4;margin:18mm 16mm}"
    "*{box-sizing:border-box}"
    "body{font-family:'Segoe UI',Arial,sans-serif;max-width:900px;margin:0 auto;padding:28px 24px;"
    "color:#15181f;line-height:1.5;font-size:14px;background:#fff}"
    ".req{border:1px solid #c9ced9;border-bottom-width:2px;margin-bottom:22px}"
    ".req h1{margin:0;padding:14px 16px 10px;font-size:19px;font-weight:700;letter-spacing:-.2px}"
    ".req table{margin:0;border:0;border-top:1px solid #e3e6ee;font-size:12.5px}"
    ".req td,.req th{border:0;border-right:1px solid #e3e6ee;padding:7px 16px;vertical-align:top}"
    ".req th{background:#f6f7fa;font-weight:600;color:#5a6274;width:1%;white-space:nowrap;"
    "text-transform:uppercase;font-size:10.5px;letter-spacing:.6px}"
    ".req tr td:last-child,.req tr th:last-child{border-right:0}"
    ".summary{border-left:3px solid #2f4f8f;background:#f6f8fc;padding:12px 16px;margin:0 0 22px;"
    "font-size:15px;line-height:1.55}"
    ".summary b{display:block;font-size:10.5px;letter-spacing:.6px;text-transform:uppercase;"
    "color:#5a6274;margin-bottom:4px;font-weight:600}"
    "h2{font-size:15px;margin:26px 0 8px;padding-bottom:5px;border-bottom:1px solid #c9ced9;font-weight:700}"
    "h3{font-size:13.5px;margin:16px 0 6px;font-weight:600}"
    "h4{font-size:12.5px;margin:12px 0 4px;color:#4a5160;font-weight:600}"
    "p{margin:6px 0}li{margin:5px 0}i{color:#2f6f4f}"
    ".kpis{display:flex;flex-wrap:wrap;gap:1px;background:#c9ced9;border:1px solid #c9ced9;margin:10px 0 16px}"
    ".kpi{flex:1 1 110px;background:#fff;padding:9px 12px}"
    ".kpi .k{display:block;font-size:10.5px;text-transform:uppercase;letter-spacing:.5px;color:#5a6274}"
    ".kpi .v{display:block;font-size:19px;font-weight:700;margin-top:2px}"
    "table{border-collapse:collapse;width:100%;margin:8px 0 4px;font-size:12.5px}"
    "th,td{border:1px solid #d6dae3;padding:6px 9px;text-align:left;vertical-align:top}"
    "thead th{background:#f6f7fa;font-weight:600;white-space:nowrap}"
    "tbody tr:nth-child(even) td{background:#fbfcfe}"
    ".num{text-align:right;font-variant-numeric:tabular-nums}"
    "table.kv th{width:32%;background:#fbfcfe;font-weight:500;color:#4a5160}"
    "td.sub{background:#fbfcfe;font-size:12px}"
    ".cnt{font-size:11px;color:#79808f;margin:0 0 14px}"
    ".foot{margin-top:28px;border-top:1px solid #c9ced9;padding-top:10px;font-size:11.5px;color:#79808f}"
    ".foot span{margin-right:16px}"
    "@media print{body{padding:0}tr{page-break-inside:avoid}h2{page-break-after:avoid}}"
)


def _build_report_html(agent: dict, result: dict) -> str:
    """Аварийный отчёт БЕЗ шаблона: собирается кодом, когда в базе форм нет вовсе.

    Нормальный путь один — форма из базы (report_store): её правят в одном месте, и письмо из узла
    вывода, «Показать отчёт» в приложении и PDF рисуются ею же. Эта функция остаётся только на
    случай пустой базы при первом старте, поэтому её вид намеренно скромен: реквизиты, резюме,
    разделы, подвал — ровно то, без чего документ не документ.
    """
    import datetime as _dt
    import html as _html
    esc = lambda x: _html.escape(str(x if x is not None else ""))  # noqa: E731
    name = esc(agent.get("name") or "Агент ABOP")
    v = result.get("verdict") or {}
    fnds = result.get("findings") or []
    struct = [f for f in fnds if isinstance(f, dict) and f.get("проверка")]
    invs = result.get("investigations") or []
    outs = [o for o in (result.get("skill_outputs") or []) if isinstance(o, dict)]
    rich = [o for o in outs if isinstance(o.get("structured"), dict) and o["structured"]]
    llm = [f for f in fnds if isinstance(f, dict) and f.get("skill") and f.get("text")]

    # ── шапка-реквизиты ──
    rid = str(result.get("run_id") or result.get("id") or "")
    when = str(result.get("created_at") or "")[:16].replace("T", " ") or         _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    skills_line = ", ".join(str(o.get("skill") or "") for o in outs) or "—"
    head = [f"<section class='req'><h1>Отчёт агента «{name}»</h1><table><tr>",
            f"<th>сформирован</th><td>{esc(when)}</td>",
            f"<th>запустил</th><td>{esc(result.get('started_by') or '—')}</td>",
            f"<th>навыки</th><td>{esc(skills_line)}</td></tr></table></section>"]

    # ── резюме: ради него документ и открывают ──
    lead = ""
    for o in rich:
        for key in ("итог", "вывод", "резюме"):
            val = (o.get("structured") or {}).get(key)
            if isinstance(val, str) and val.strip():
                lead = val.strip()
                break
        if lead:
            break
    if lead:
        head.append(f"<section class='summary'><b>Резюме</b>{esc(lead)}</section>")

    parts: list = []
    n = 0

    def section(title: str) -> None:
        nonlocal n
        n += 1
        parts.append(f"<h2>{n}. {esc(title)}</h2>")

    fs = result.get("findings_summary")
    if fs:
        section(f"Находки аудита: {fs.get('total')}")
        bc = fs.get("by_class") or {}
        parts.append(_kpi_html({f"класс {k}": bc.get(k, 0) for k in ("A", "B", "C", "D")}, esc))
    if struct:
        if not fs:
            section("Находки")
        parts.append("<ul>")
        for f in struct[:30]:
            norm = (f.get("нормы_rag") or [""])[0]
            parts.append(f"<li><b>[{esc(f.get('класс'))}] {esc(f.get('проверка'))}</b> — {esc(f.get('описание'))}"
                         + (f"<br><i>§ {esc(norm[:200])}</i>" if norm else "") + "</li>")
        parts.append("</ul>")
    if invs:
        section(f"Расследования от симптома: {len(invs)}")
        parts.append("<ul>")
        for iv in invs[:30]:
            chain = " → ".join(f"{esc(l.get('звено'))}: {esc(l.get('статус'))}" for l in (iv.get("цепочка") or []))
            rec = iv.get("сверка") or {}
            norm = (iv.get("нормы_rag") or [""])[0]
            parts.append(f"<li><b>{esc(iv.get('id'))} [{esc(iv.get('серьёзность'))}]</b> — {esc(iv.get('симптом'))}"
                         f"<br>{chain}<br>расхождение Δ {esc(rec.get('разница_₽'))} ₽"
                         + (f"<br><i>§ {esc(norm[:200])}</i>" if norm else "") + "</li>")
        parts.append("</ul>")
    if rich and not struct:
        for o in rich[:20]:
            st = {k: val for k, val in (o.get("structured") or {}).items()
                  if k not in ("итог", "вывод", "резюме")}
            # Заголовок раздела — как навык называется людям: «roadmap-fact» в служебном
            # документе выглядит кодом, а не разделом.
            sid = str(o.get("skill") or "")
            meta = ape.SKILLS.get(sid) or ()
            section(str(meta[0]) if meta else (sid or "Результат навыка"))
            parts.append(_structured_html(st, esc) or "<p>нет данных</p>")
    elif llm and not struct:
        for f in llm[:20]:
            section(str(f.get("skill") or "Результат навыка"))
            parts.append(f"<pre style='white-space:pre-wrap'>{esc((f.get('text') or '')[:4000])}</pre>")

    foot = ("<div class='foot'>"
            f"<span>Сформировано ABOP</span>"
            f"<span>вердикт: {'пройден' if v.get('ok') else 'есть замечания'}</span>"
            f"<span>автономия: {esc(v.get('autonomy_used') or '—')}</span>"
            f"<span>этапов: {len(result.get('waves') or [])}</span>"
            + (f"<span>прогон: {esc(rid)}</span>" if rid else "") + "</div>")
    return ("<!doctype html><html lang='ru'><head><meta charset='utf-8'>"
            f"<title>Отчёт агента «{name}»</title><style>{_REPORT_CSS}</style></head>"
            f"<body>{''.join(head)}{''.join(parts)}{foot}</body></html>")


def _html_to_text(h: str) -> str:
    """HTML отчёта - читаемый текст письма. Стили и скрипты вырезаются ВМЕСТЕ с содержимым: иначе в тело
    письма уезжал весь CSS отчёта (body{font-family:...}) и получатель видел служебную разметку."""
    import html as _h
    import re as _re
    t = _re.sub(r"(?is)<(style|script|head|svg)[^>]*>.*?</\1>", " ", h or "")
    t = _re.sub(r"(?is)<!--.*?-->", " ", t)
    t = _re.sub(r"(?i)<br\s*/?>", "\n", t)
    t = _re.sub(r"(?i)</(li|p|h1|h2|h3|div|tr)>", "\n", t)
    t = _re.sub(r"(?i)<li[^>]*>", "- ", t)
    t = _re.sub(r"(?i)</t[dh]>", " | ", t)
    t = _re.sub(r"(?i)</(table|ul|ol|h4|section|figure)>", "\n", t)
    t = _re.sub(r"(?i)</(span|strong|b|em|dt|dd|small|code)>", " ", t)
    t = _re.sub(r"<[^>]+>", "", t)
    t = _h.unescape(t)
    t = "\n".join(_re.sub(r"[ \t]{2,}", " ", ln).strip(" |") for ln in t.splitlines())
    return _re.sub(r"\n{3,}", "\n\n", t).strip()


def _out_nodes(agent: dict) -> list:
    """OUT-узлы графа с настроенным каналом доставки (kind:'out', out{channel,...})."""
    return [n for n in (agent.get("graph") or {}).get("nodes") or []
            if n.get("kind") == "out" and (n.get("out") or {}).get("channel")]


# Канал доставки → система реестра (для ABAC-гейта на действии). Локальные каналы (pdf/file) → None.
_CHANNEL_SYSTEM = {"redmine": "redmine", "bookstack": "bookstack", "email": "mailpit",
                   "yandex": "mailpit", "yougile": "yougile", "twenty": "twenty", "nocodb": "nocodb"}


КЛЮЧ_РЕЖИМА = "режим_записи"
РЕЖИМ_ТОЛЬКО_ЧТЕНИЕ = "только_чтение"


async def _режим_записи() -> str:
    """Как установка относится к записи в чужие системы.

    Два режима, и оба честные. «через_подтверждение» (по умолчанию) — ничего не уходит без слова
    человека, но уходит. «только_чтение» — не уходит вовсе: команда собирается, показывается и
    отдаётся файлом, чтобы человек загрузил её сам.

    Второй режим нужен не нам, а заказчику: у консервативной службы безопасности «агент пишет в
    учётную систему» не проходит ни в каком виде, и отказываться от такого пилота глупо — тем
    более что ценность у нас в расчёте, а не в кнопке «отправить».
    """
    try:
        конфиг = await admin_store.all() or {}
    except Exception:  # noqa: BLE001 — настройка недоступна: безопаснее считать режим обычным
        return ""
    return str(конфиг.get(КЛЮЧ_РЕЖИМА) or "").strip()


def имя_отчёта(cfg: dict, result: dict | None = None, run_id: str = "") -> str:
    """Имя файла отчёта: вид документа + граница расчёта + прогон.

    Раньше имя брали из поля «кому» узла доставки, и оно было ОДНО на все прогоны и всех клиентов:
    каждый прогон писал `ape_work/sverka.pdf` поверх предыдущего. На одном клиенте это незаметно,
    на двух — готовый отчёт одной компании затирается отчётом другой, и в письмо может уйти чужой
    документ. Та же ошибка, что мы уже чинили в границе расчёта, только на уровне файла.

    Границу расчёта берём из самого прогона (`audit_scope.граница_расчёта` — идентификатор системы
    клиента): она латиницей и уникальна на базу, а название клиента по-русски превратилось бы в
    подчёркивания (`_t_pdf_render` оставляет только `A-Za-z0-9_.-`).
    """
    # `to` у узла значит РАЗНОЕ в зависимости от канала: у файла это вид документа («sverka»), у
    # почты и трекера — адресат. Поймано на первом же письме: вложение получило имя
    # «mkhlsokolenko@gmail.com-…», то есть адрес получателя в имени файла, который он потом
    # переслал бы дальше. Берём `to` как вид только там, где он действительно вид.
    канал = str((cfg or {}).get("channel") or "").strip().lower()
    вид = str((cfg or {}).get("to") or "").strip() if канал in ("pdf", "file") else ""
    части = [вид or "otchet"]
    граница = str(((result or {}).get("audit_scope") or {}).get("граница_расчёта") or "").strip()
    if граница:
        части.append(граница)
    прогон = str(run_id or (result or {}).get("run_id") or "").strip()
    if прогон:
        # Хвост идентификатора: полный `run-<агент>-<хэш>` в имени файла нечитаем, а хвост
        # уникален внутри агента и прямо сопоставляется с карточкой прогона в журнале.
        части.append(прогон.rsplit("-", 1)[-1])
    return "-".join(части)[:120]


async def _send_channel(cfg: dict, agent_name: str, html_report: str, real: bool,
                        имя_файла: str = "") -> str:
    """Отправка отчёта в канал OUT-узла (почта/BookStack/YouGile/Яндекс/PDF). real=False → dry_run
    (превью). Переиспользуется прогоном и подтверждением HITL (approve → real=True).

    `имя_файла` приходит ГОТОВЫМ и одним на оба вызова: превью при запросе и отправка после
    подтверждения обязаны дать один и тот же файл. Пересчитывать его в подтверждении нельзя —
    подтверждают то, что видели.
    """
    import asyncio
    import re as _re
    channel = cfg.get("channel")
    title = cfg.get("subject") or (agent_name or "Отчёт ABOP")
    loop = asyncio.get_event_loop()
    rf = "true" if real else "false"
    try:
        if channel == "bookstack":
            return await loop.run_in_executor(None, ape._t_bookstack_publish,
                {"title": title, "html": html_report, "book_id": cfg.get("book_id") or 1, "run": rf})
        if channel in ("email", "yandex"):
            att = ""
            if (cfg.get("format") or "pdf") == "pdf":
                pr = await loop.run_in_executor(None, ape._t_pdf_render, {
                    "html": html_report, "name": имя_файла or имя_отчёта(cfg)})
                m = _re.search(r"PDF готов:\s*(\S+)", pr or "")
                att = m.group(1) if m else ""
            body_txt = "Отчёт агента ABOP во вложении." if att else _html_to_text(html_report)[:4000]
            fn = ape._t_yandex_email if channel == "yandex" else ape._t_email_send
            args = {"to": cfg.get("to") or "audit@demo.local", "subject": title,
                    "body": body_txt, "attachment": att, "run": rf}
            if not att:
                args["html"] = html_report      # письмо-отчёт вёрсткой, текст - запасной вариант
            return await loop.run_in_executor(None, fn, args)
        if channel == "yougile":
            return await loop.run_in_executor(None, ape._t_yougile_task,
                {"title": title, "description": _html_to_text(html_report)[:6000],
                 "column_id": cfg.get("column_id") or cfg.get("to") or "", "run": rf})
        if channel == "redmine":
            return await loop.run_in_executor(None, ape._t_redmine_create_issue,
                {"subject": title, "description": _html_to_text(html_report)[:6000],
                 "project": cfg.get("project") or cfg.get("to") or "", "run": rf})
        if channel in ("pdf", "file"):
            return await loop.run_in_executor(None, ape._t_pdf_render,
                {"html": html_report, "name": имя_файла or имя_отчёта(cfg)})
        return f"неизвестный канал: {channel}"
    except Exception as ex:  # noqa: BLE001
        return f"ошибка доставки: {type(ex).__name__}: {ex}"


async def _deliver_out_nodes(agent: dict, result: dict, actor: str, deliver_filter: str = "",
                             из_канала: str = "", клиент: str = "") -> None:
    """Проброс OUT-узла в доставку. Три режима на узел:
    - hitl=true → создаём ЗАЯВКУ в очередь HITL (pending), наружу НЕ шлём (подтвердит человек);
    - run=true, без hitl → РЕАЛЬНАЯ отправка;
    - иначе → dry_run (превью). (ADR-014: наружу — под подтверждением/явным флагом.)
    deliver_filter (дерево решений чата, «куда результат»): '' — все каналы; 'chat' — НИ одного
    (результат только в чат); имя канала (redmine/email/bookstack) — только этот канал.
    клиент — чей это прогон: едет в заявку очереди исключений (F12) для фильтра и изоляции
    витрины; сумма/риск действия объявляет узел (cfg.сумма/cfg.риск) — код их не выдумывает."""
    nodes = _out_nodes(agent)
    if deliver_filter == "chat":
        result["delivery"] = []       # пользователь выбрал «только в чат» — наружу ничего
        return
    if deliver_filter:                # выбран конкретный канал — фильтруем OUT-узлы
        nodes = [n for n in nodes if (n.get("out") or {}).get("channel") == deliver_filter]
    if not nodes:
        return
    html_report = _build_report_html(agent, result)
    fam = agent.get("family") or ""
    run_id = result.get("run_id") or (result.get("verdict") or {}).get("run_id") or ""
    # Шаблон отчёта из БД (Schema-driven: вид задаётся шаблоном, не кодом). Если OUT-узел ссылается на
    # report_template_id — рендерим по нему; иначе — прежний захардкоженный HTML. Контент готовит ABOP.
    async def _report_for(cfg: dict) -> str:
        # Явно заданный шаблон приоритетен; иначе авто-выбор по форме результата (кейс-шаблон), чтобы
        # демо-агенты давали красивый отчёт без правки графа. Фолбэк — прежний детерминированный HTML.
        tpl = await _template_for_run(result, forced=str((cfg or {}).get("report_template_id") or ""))
        if not tpl:
            return html_report
        _ctx = await _asyncio.to_thread(_report_context, agent, result)
        return report_store.render(tpl, {**_ctx, **(await _labels_ctx(result))})
    # Сквозной ID: агент действует «от имени» пользователя — подмешиваем его аккаунты в системах
    # (Redmine assignee, почта). Так задача назначается на него, письмо адресно. Best-effort.
    idsys = {}
    try:
        idsys = (await identity_store.bundle(actor)).get("systems") or {}
    except Exception:  # noqa: BLE001
        idsys = {}
    def _enrich(cfg: dict, channel: str) -> dict:
        c = dict(cfg)
        if channel == "redmine":
            rm = idsys.get("redmine") or {}
            attrs = rm.get("attrs") or {}
            if attrs.get("assignee_id") and not c.get("assigned_to"):
                c["assigned_to"] = attrs.get("assignee_id")
            if attrs.get("project") and not c.get("project"):
                c["project"] = attrs.get("project")
        elif channel in ("email", "yandex"):
            em = idsys.get("email") or {}
            if em.get("external_id") and not c.get("to"):
                c["to"] = em.get("external_id")   # по умолчанию — себе (свой ящик)
        return c
    fam_key = access.scope_key(family=fam)
    deliveries = []
    for n in nodes:
        cfg = _enrich(n.get("out") or {}, (n.get("out") or {}).get("channel"))
        channel = cfg.get("channel")
        # RBAC агентов на ШЛЮЗЕ (действие): каждый outbound tool-call к системе гейтится по scope семьи
        # (deny-by-default) — «аналитик-агент не пишет в системы архитектуры». Локальные каналы (pdf/file)
        # без системы. Complement к read-гейту (_gate_agent_data). Отказ → пропуск узла + аудит.
        sys_id = _CHANNEL_SYSTEM.get(channel)
        if sys_id:
            sysrec = await systems_store.get(sys_id)
            if sysrec:
                ok, reason = access.can_reach_system(fam_key, sysrec)
                if not ok:
                    await access.audit_denial(actor, fam_key, sys_id, "deliver:" + str(channel), reason)
                    deliveries.append({"node": n.get("id"), "title": n.get("title"), "channel": channel,
                                       "to": cfg.get("to"), "mode": "denied",
                                       "result": f"⛔ доступ к системе «{sys_id}» закрыт для семьи (ABAC): {reason}"})
                    continue
        node_html = await _report_for(cfg)   # отчёт по шаблону узла (или дефолтный)
        if из_канала and channel not in assembly._LOCAL_CHANNELS:
            # Прогон запущен из мессенджера. Отправка наружу оттуда идёт ТОЛЬКО через
            # подтверждение человеком — даже если автономия агента позволяет действовать сама.
            # Иначе одно сообщение в переписке приводило бы к необратимой отправке без
            # возможности прочитать, что именно уходит и кому.
            cfg = {**cfg, "hitl": True}
        if cfg.get("hitl"):
            # ── точка решения с путём по умолчанию (PRD, раздел 3) ────────────────────────────
            #
            # Прежде здесь было только «ожидает подтверждения оператора»: заявка создавалась, а
            # что СТАЛО с работой агента, карточка не говорила. Человек видел ожидание, а не
            # готовый документ, и цепочка вставала.
            #
            # Теперь у точки решения объявлен обратимый аналог: письмо не отправляется, а лежит
            # готовым черновиком; задача не создаётся, а готова заготовкой. Решение человека —
            # не «можно ли продолжать», а «превратить ли обратимое в необратимое».
            адресат = str(cfg.get("to") or cfg.get("book_id") or "")
            класс = levels.класс_действия(channel or "", адресат=адресат,
                                          объявлен=levels.объявленный_класс(cfg))
            у = levels.уровень(класс)
            черновик = levels.обратимое_вместо(channel or "")
            # Ждать цепочке приходится только там, где обратимого аналога нет: придумывать
            # «черновик команды в шине» нельзя — команда либо ушла, либо нет. Автор узла может
            # потребовать ожидания явно (`wait`), если следующий шаг читает то, что отправлено.
            ждать = bool(cfg.get("wait") or cfg.get("ждать")) or not черновик
            _срок = decisions.срок_решения(cfg)
            # Кому адресовано решение (ADR-063). У2 — исполнителю прогона: решает тот, чей он.
            # У3 — владельцу операции в карте процессов; не нашёлся — пусто, и заявка видна
            # отделу, как раньше. Выдумывать адресата нельзя: заявка, адресованная никому,
            # хуже заявки, адресованной отделу.
            кому = actor
            if у >= 3:
                кому = ""
                for _op in (await seat_ops(agent)):
                    кому = await process_store.владелец(_op)
                    if кому:
                        break
            item = await hitl_store.create(
                run_id=str(run_id), agent_id=agent.get("id") or "", family=fam,
                node=n.get("id") or "", title=n.get("title") or channel,
                channel=channel or "", to_addr=адресат, addressed_to=кому,
                payload={"cfg": cfg, "html": node_html, "agent_name": agent.get("name"),
                         # Имя файла считается ЗДЕСЬ и живёт в заявке: подтверждение отправит
                         # ровно тот файл, который человек видел в превью.
                         "имя_файла": имя_отчёта(cfg, result, str(run_id)),
                         # Очередь исключений (F12): чей клиент, сколько денег и чем рискуем —
                         # объявляет узел; пусто значит «не заявлено», и очередь так и скажет.
                         "клиент": клиент, "сумма": cfg.get("сумма"), "риск": cfg.get("риск") or "",
                         "job_id": run_queue.CURRENT_JOB.get(),
                         # Класс и уровень — для карточки решения и журнала. Права при решении
                         # считаются заново (`routes/hitl._уровень_заявки`): перечень доменов мог
                         # поменяться, и действовать надо по текущему правилу, а не по записанному.
                         "класс": класс, "уровень": у, "решает": levels.кто_решает(у),
                         "основание": levels.основание(у), "черновик": черновик,
                         "живёт_с": _time.time(), "живёт_сек": levels.ЖИВЁТ_ЧЕРНОВИК,
                         # Срок решения — свойство ДЕЙСТВИЯ: объявляется у узла, иначе общий по
                         # умолчанию. Запоминаем абсолютным моментом: правка настройки позже не
                         # должна переписывать срок уже готовому черновику.
                         "срок_сек": _срок, "срок_до": (_time.time() + _срок) if _срок else 0},
                requested_by=actor)
            deliveries.append({"node": n.get("id"), "title": n.get("title"), "channel": channel,
                               "to": cfg.get("to"), "format": cfg.get("format"),
                               "mode": "awaiting_hitl", "hitl_id": item["id"],
                               "уровень": у, "класс": класс, "решает": levels.кто_решает(у),
                               "основание": levels.основание(у),
                               "черновик": черновик, "не_отправлено": True, "ждать": ждать,
                               "кому": кому,
                               "result": (f"{черновик} готов, не отправлено — ждёт вашего решения "
                                          f"(заявка {item['id']})") if черновик else
                                         f"ожидает решения человека (заявка {item['id']})"})
            await audit_store.record(actor, "agent.deliver", agent.get("id"),
                                     {"channel": channel, "mode": "awaiting_hitl",
                                      "hitl_id": item["id"], "уровень": у, "класс": класс},
                                     severity="info")
            continue
        real = str(cfg.get("run")).lower() == "true"
        out = await _send_channel(cfg, agent.get("name"), node_html, real,
                                  имя_отчёта(cfg, result, str(run_id)))
        deliveries.append({"node": n.get("id"), "title": n.get("title"), "channel": channel,
                           "to": cfg.get("to"), "format": cfg.get("format"),
                           "mode": "real" if real else "dry_run", "result": str(out)[:400]})
        await audit_store.record(actor, "agent.deliver", agent.get("id"),
                                 {"channel": channel, "to": cfg.get("to"),
                                  "mode": "real" if real else "dry_run"}, severity="info")
    result["delivery"] = deliveries


async def _deliver_templates(agent: dict, result: dict, actor: str, skill_schemas: dict,
                             deliver_filter: str = "", клиент: str = "") -> None:
    """Результат навыка → В СИСТЕМУ: секция delivery шаблона собирает команды коннектора из structured-ответа,
    каждая становится HITL-заявкой с превью того, что уйдёт (ABOP — платформа запуска, результат живёт в системе).
    После «да» оператора команда публикуется в шину; ответ коннектора (command.done/failed) возвращается в заявку."""
    if deliver_filter == "chat" or not skill_schemas:
        return
    fam = agent.get("family") or ""
    fam_key = access.scope_key(family=fam)
    run_id = result.get("run_id") or (result.get("verdict") or {}).get("run_id") or ""
    deliveries = list(result.get("delivery") or [])
    made = 0
    режим = await _режим_записи()
    for so in result.get("skill_outputs") or []:
        sid = so.get("skill") or ""
        spec = (skill_schemas.get(sid) or {}).get("delivery")
        if not spec:
            continue
        if deliver_filter and deliver_filter != spec.get("system"):
            continue
        cmds, skipped = delivery_mod.split_skipped(delivery_mod.build_commands(spec, so.get("structured") or {}, skill=sid))
        for sk in skipped[:5]:   # видно в карточке прогона: почему команда не собралась (навыку нечего отправлять)
            deliveries.append({"node": "tpl:" + sid, "title": f"{spec['system']}/{spec['type']} — не собрано", "channel": spec["system"],
                               "to": spec["system"] + "/" + spec["type"], "mode": "skipped",
                               "result": "навык не дал данных для команды: " + str(sk.get("reason") or "")})
        if not cmds:
            continue
        sysrec = await systems_store.get(spec["system"])
        ok, reason = access.can_reach_system(fam_key, sysrec) if sysrec else (False, "системы нет в реестре")
        if not ok:
            await access.audit_denial(actor, fam_key, spec["system"], "deliver:" + str(spec.get("type")), reason)
            deliveries.append({"node": "tpl:" + sid, "title": f"{spec['system']}/{spec['type']} × {len(cmds)}", "channel": spec["system"],
                               "to": spec["system"], "mode": "denied", "result": f"⛔ доступ к «{spec['system']}» закрыт (ABAC): {reason}"})
            continue
        if режим == РЕЖИМ_ТОЛЬКО_ЧТЕНИЕ:
            # Заявку не создаём: кнопка «отправить» в режиме только чтения — обещание, которого
            # установка не выполнит. Команда остаётся видимой и выгружается файлом.
            for cmd in cmds[:20]:
                deliveries.append({
                    "node": "tpl:" + sid, "title": cmd["title"], "channel": cmd["system"],
                    "to": cmd["system"] + "/" + cmd["type"], "format": "command",
                    "mode": "только_чтение", "выгрузка": delivery_mod.preview_html(cmd),
                    "payload": cmd["payload"],
                    "result": ("установка работает в режиме «только чтение»: команда собрана и "
                               "показана, но наружу не уходит — загрузите её сами")})
                made += 1
            await audit_store.record(actor, "agent.deliver", agent.get("id"),
                                     {"channel": spec["system"], "type": spec["type"],
                                      "mode": РЕЖИМ_ТОЛЬКО_ЧТЕНИЕ, "skill": sid,
                                      "count": len(cmds)}, severity="info")
            continue
        for cmd in cmds[:20]:
            item = await hitl_store.create(
                run_id=str(run_id), agent_id=agent.get("id") or "", family=fam, node="tpl:" + sid, title=cmd["title"],
                channel="command", to_addr=cmd["system"] + "/" + cmd["type"],
                payload={"kind": "command", "system": cmd["system"], "type": cmd["type"], "payload": cmd["payload"],
                         "actor": actor, "trace_id": obs.current_trace_id(), "agent_name": agent.get("name"),
                         "source": cmd.get("source"), "html": delivery_mod.preview_html(cmd),
                         "клиент": клиент, "сумма": (cmd["payload"] or {}).get("сумма"),
                         "job_id": run_queue.CURRENT_JOB.get()},
                requested_by=actor)
            deliveries.append({"node": "tpl:" + sid, "title": cmd["title"], "channel": cmd["system"], "to": cmd["system"] + "/" + cmd["type"],
                               "format": "command", "mode": "awaiting_hitl", "hitl_id": item["id"],
                               "subject": str((cmd["payload"] or {}).get("subject") or (cmd["payload"] or {}).get("title") or "")[:200],
                               "result": f"ожидает подтверждения оператора (заявка {item['id']})"})
            made += 1
        await audit_store.record(actor, "agent.deliver", agent.get("id"),
                                 {"channel": spec["system"], "type": spec["type"], "mode": "awaiting_hitl", "skill": sid, "count": len(cmds)}, severity="info")
    if made or len(deliveries) != len(result.get("delivery") or []):
        result["delivery"] = deliveries
        obs.inc("abop_delivery_commands_total", float(made), system="templates")


def _findings_context_text(findings: list, investigations: list) -> str:
    """Компактный текст детерминированных находок для grounded-объяснения навыками.

    Текст идёт ПО ВИДАМ расхождений, а не первыми тридцатью строками. Раньше брался срез
    `[:30]` — на 808 находках, отсортированных по классу, в него попадал один класс целиком, и
    редкие виды (сверка с контрагентом, НСИ) модель не видела ВООБЩЕ: объяснить их она не могла
    физически, а в отчёте они оставались без пояснения. Поймано сквозным прогоном: модель
    объяснила четыре вида из восьми.

    По каждому виду — сколько находок, на какую сумму и пара примеров: этого хватает, чтобы
    объяснить вид, и не хватает, чтобы переписать цифры (их всё равно подставляет расчёт).
    """
    lines = []
    по_виду: dict = {}
    for f in (findings or []):
        if not isinstance(f, dict):
            continue
        код = str(f.get("правило") or f.get("код") or "")
        г = по_виду.setdefault(код, {"класс": f.get("класс"), "проверка": f.get("проверка"),
                                     "серьёзность": f.get("серьёзность"), "описание": f.get("описание"),
                                     "находок": 0, "сумма": 0.0, "примеры": []})
        г["находок"] += 1
        try:
            г["сумма"] += float(f.get("сумма") or 0)
        except (TypeError, ValueError):
            pass
        if len(г["примеры"]) < 2:
            док = f.get("документ") or {}
            г["примеры"].append(" ".join(x for x in (
                str(док.get("тип") or ""), str(док.get("Номер") or ""),
                ("· " + str(док.get("Контрагент"))) if док.get("Контрагент") else "",
                ("· " + str(f.get("доказательство"))[:90]) if f.get("доказательство") else "") if x))
    for код in sorted(по_виду, key=lambda к: -по_виду[к]["сумма"]):
        г = по_виду[код]
        lines.append("[%s · %s] %s (%s) — находок %d%s. %s"
                     % (код, г["класс"], г["проверка"], г["серьёзность"], г["находок"],
                        (", на %s" % _деньги(г["сумма"])) if г["сумма"] else "",
                        г["описание"] or ""))
        for пример in г["примеры"]:
            lines.append("    пример: " + пример)
    for iv in (investigations or [])[:20]:
        if isinstance(iv, dict):
            lines.append(f"[расследование {iv.get('id')}] {iv.get('симптом')}")
    return "\n".join(lines)


def _build_run_trace(agent: dict, result: dict) -> list:
    """Аудит-трасса прогона: по каждому навыку (в порядке волн) — что он читал (сущности+происхождение),
    какая модель отработала, сколько токенов/времени. Отвечает «как рассуждал / откуда данные».
    Provenance сущностей кэшируется в пределах прогона (одна сущность у многих навыков)."""
    findings = {f.get("skill"): f for f in (result.get("findings") or []) if isinstance(f, dict) and f.get("skill")}
    prov_cache: dict = {}

    def _prov(ent: str) -> dict:
        if ent not in prov_cache:
            try:
                prov_cache[ent] = ape.entity_provenance(ent)
            except Exception:  # noqa: BLE001
                prov_cache[ent] = {"entity": ent, "records": 0}
        return prov_cache[ent]

    steps = []
    for n in (agent.get("graph") or {}).get("nodes") or []:
        if n.get("kind") != "skill":
            continue
        sid = n.get("skill") or n.get("id")
        f = findings.get(sid) or {}
        ents = f.get("entities") or []
        if not ents and not (result.get("run_metrics") or {}).get("meeting_notes"):
            ents = [ds.get("entity") for ds in (ape.skill_datasources_resolved(sid) or []) if ds.get("entity")]
        sources = [_prov(e) for e in ents if e]
        steps.append({
            "skill": sid,
            "reads_entities": ents,
            "data_sources": sources,                       # откуда данные: рецепт/источник/объём/свежесть
            "model": f.get("model") or None,               # какая модель рассуждала
            "input_tokens": f.get("input_tokens"), "output_tokens": f.get("output_tokens"),
            "ms": f.get("ms"),
            "error": f.get("error"),
            "output_kind": "structured" if f.get("structured") else ("text" if f.get("text") else None),
        })
    return steps


def _collect_soft_errors(result: dict) -> list:
    """Собирает МЯГКИЕ (не фатальные) ошибки прогона в один список — чтобы опциональные шаги
    (находки/расследования/доставка/нормы) не отваливались МОЛЧА. Каждая логируется с trace_id;
    выводится в результат (soft_errors) и в модалку прогона. Прогон при этом не падает."""
    soft = []
    for key, stage in (("findings_error", "находки"), ("investigations_error", "расследования"),
                       ("delivery_error", "доставка"), ("manifest_error", "манифест доступа")):
        if result.get(key):
            soft.append({"stage": stage, "error": str(result.get(key))[:300]})
    for d in result.get("delivery") or []:
        r = str(d.get("result") or "")
        if "ошибка" in r.lower():
            soft.append({"stage": "доставка·" + (d.get("channel") or "?"), "error": r[:300]})
    if result.get("norms_error"):
        soft.append({"stage": "нормы (RAG)", "error": str(result["norms_error"])[:300]})
    for f in result.get("findings") or []:
        if isinstance(f, dict) and f.get("error"):
            soft.append({"stage": "навык·" + str(f.get("skill") or "?"), "error": str(f["error"])[:300]})
    for s in soft:
        obs.log_event("warn", "run.soft_error", stage=s["stage"], error=s["error"])
    return soft


_ENT_SIG_CACHE: dict = {}   # entity -> (сигнатура, ts) — короткий TTL, чтобы не читать jsonl на каждый прогон


_ENT_SIG_TTL = float(os.getenv("ABOP_ENT_SIG_TTL", "5"))


def _entity_sig(e: str) -> str:
    """Сигнатура версии сущности (счёт + max fetched_at) с коротким TTL-кэшем — горячий cached-путь
    не должен перечитывать весь jsonl на каждый прогон (при всплеске юзеров данные те же)."""
    now = _time.time()
    hit = _ENT_SIG_CACHE.get(e)
    if hit and now - hit[1] < _ENT_SIG_TTL:
        return hit[0]
    try:
        recs = ape.data_query(e, limit=100000)
        mx = max((float((r.get("provenance") or {}).get("fetched_at", 0) or 0) for r in recs), default=0)
        sig = f"{e}:{len(recs)}:{mx}"
    except Exception:  # noqa: BLE001
        sig = f"{e}:err"
    _ENT_SIG_CACHE[e] = (sig, now)
    return sig


def _входы_прогона(agent: dict) -> dict:
    """Словарь {сущность: сигнатура версии} — видимая часть отпечатка данных (F11).

    В результате прогона он отвечает на «по каким версиям судили»: спор о том, почему вывод
    другой, решается сравнением снимков, а не памятью. Отпечаток для кэша — sha256 тех же
    сигнатур (`_data_fingerprint`), так что числа прогона и снимок всегда согласны."""
    ents = set()
    for n in (agent.get("graph") or {}).get("nodes") or []:
        sid = n.get("skill")
        if not sid:
            continue
        for ds in (ape.skill_datasources_resolved(sid) or []):
            if ds.get("entity"):
                ents.add(ds["entity"])
    return {e: _entity_sig(e) for e in sorted(ents)}


def _data_fingerprint(agent: dict) -> str:
    """Отпечаток ВЕРСИИ данных, которые читает агент (счёт + max fetched_at по сущностям навыков).
    Меняется при обновлении Data Plane → инвалидирует кэш результатов автоматически."""
    import hashlib
    ents = set()
    for n in (agent.get("graph") or {}).get("nodes") or []:
        sid = n.get("skill")
        if not sid:
            continue
        for ds in (ape.skill_datasources_resolved(sid) or []):
            e = ds.get("entity")
            if e:
                ents.add(e)
    parts = [_entity_sig(e) for e in sorted(ents)]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def _run_cache_key(agent: dict) -> str:
    """Ключ кэша прогона: агент(версия) + отпечаток данных + конфиг LLM (влияет на вывод)."""
    import hashlib
    cfg = f"mt={runner._LIM.get('max_tokens')};st={int(runner._STRUCTURED)};m={settings.local_llm_model or ''}"
    return f"{agent.get('id')}::{_data_fingerprint(agent)}::{hashlib.sha256(cfg.encode()).hexdigest()[:8]}"


_EPHEMERAL_ADAPTERS = ("mailpit", "http", "vector", "oddc", "plan")   # сетевые и вычисляемые источники —
# свежесть важна, гоним перед прогоном. «oddc» вычисляется по данным Data Plane: если его не
# пересчитать, агент соберёт отчёт по прошлой выгрузке и не заметит этого.


async def _нужные_сущности(agent: dict) -> set[str]:
    """Сущности данных, нужные агентам этого графа: узлы-источники/документы и входы навыков."""
    ents = {n.get("entity") for n in (agent.get("graph") or {}).get("nodes") or []
            if n.get("kind") in ("source", "doc") and n.get("entity")}
    # Вычисляемый источник может не иметь узла на канве: раскладка ОДДС приходит навыку ВХОДОМ
    # контракта, и агент собирается из одного узла-навыка. Потребность в свежих данных от этого
    # не меняется — иначе отчёт собирается по прошлому пересчёту и никто этого не замечает.
    for n in (agent.get("graph") or {}).get("nodes") or []:
        if n.get("kind") != "skill" or not n.get("skill"):
            continue
        try:
            вх = ((await schema_store.get(str(n["skill"]))) or {}).get("inputs") or {}
        except Exception:  # noqa: BLE001 — нет контракта не повод отказываться от обновления
            continue
        for ветка in ("required", "optional"):
            for i in вх.get(ветка) or []:
                if isinstance(i, dict) and i.get("from") == "data" and i.get("entity"):
                    ents.add(str(i["entity"]))
    return {str(e) for e in ents if e}


async def _refresh_source_data(agent: dict, ents: set[str] | None = None) -> None:
    """Авто-прогон рецептов ЭФЕМЕРНЫХ источников (почта/REST/knowledge) перед прогоном агента — чтобы
    canonical store был свежим без ручного data_run. Тяжёлые БД/файл-рецепты (audit1c: postgres/csv,
    наполняются бэкфиллом) НЕ трогаем. Best-effort: недоступный источник не валит прогон (работаем на store)."""
    if ents is None:
        ents = await _нужные_сущности(agent)
    if not ents:
        return
    try:
        cards = ape.data_recipes_cards()
    except Exception:  # noqa: BLE001
        return
    import asyncio
    loop = asyncio.get_event_loop()
    прод_сущности = {str(c.get("entity") or "") for c in cards
                     if str(c.get("id") or "") not in ape._ДЕМО_РЕЦЕПТЫ}
    for c in cards:
        if c.get("entity") not in ents or c.get("adapter") not in _EPHEMERAL_ADAPTERS:
            continue
        if str(c.get("id") or "") in ape._ДЕМО_РЕЦЕПТЫ and c.get("entity") in прод_сущности:
            continue        # демо-рецепт не должен обновлять сущность, которую ведёт прод-пакет
        if c.get("требуемые_параметры"):
            obs.log_event("info", "run.source_refresh_skipped", recipe=c.get("id"),
                          reason="нужны параметры запуска")
            continue
        try:
            await loop.run_in_executor(None, ape.data_run, c["id"])
        except Exception as ex:  # noqa: BLE001
            obs.log_event("warn", "run.source_refresh_failed", recipe=c.get("id"), error=str(ex)[:200])


# Поля, по которым навык сам называет главное. Тот же список использует врезка «Главное» в отчёте:
# если навык объявил резюме, оно и есть ответ, а не наши догадки по его структуре.
_SUMMARY_KEYS = ("итог", "вывод", "резюме", "рекомендаци", "вердикт", "главное")


def run_summary(result: dict, limit: int = 4) -> list[str]:
    """Что СКАЗАЛ прогон — короткими строками, для карточки в чате.

    Карточка показывала только счётчики: «находок: 1», «Находок не выявлено». Для навыка, который
    отдаёт документ или оценку (а не находки), это означало «результата нет» — владелец так и сказал:
    цепочка отработала, а результата не видно. Сам результат лежал в прогоне и в отчёте, то есть на
    два клика в стороне.

    Берём то, что навык объявил итогом; списки показываем числом строк. Текст не пересказываем и не
    сокращаем по смыслу — только обрезаем по длине, иначе карточка начнёт врать мягче, чем счётчики.
    """
    out: list[str] = []
    for so in (result or {}).get("skill_outputs") or []:
        st = so.get("structured")
        sid = str(so.get("skill") or "")
        # Редактор отчёта отдаёт раскладку документа — служебную структуру сборки. В строках «что
        # сказал прогон» ей не место: человек спрашивал про почту, а не про порядок разделов.
        if sid == report_compose.EDITOR_SKILL:
            continue
        if not isinstance(st, dict) or not st:
            txt = str(so.get("text") or "").strip()
            if txt:
                out.append(f"{sid}: {txt[:300]}")
            continue
        said = ""
        for key, val in st.items():
            kl = str(key).lower()
            if isinstance(val, str) and len(val.strip()) > 20 and any(p in kl for p in _SUMMARY_KEYS):
                said = val.strip()
                break
        if not said:
            # Навык не объявил итог: называем, что он отдал, объёмом — это правда и это проверяемо.
            parts = [f"{k}: {len(v)}" for k, v in st.items() if isinstance(v, list) and v][:3]
            said = ("отдал " + ", ".join(parts)) if parts else ""
        if said:
            out.append(f"{sid}: {said[:300]}")
        if len(out) >= limit:
            break
    return out


async def авто_память_прогона(saved: dict, result: dict, agent: dict) -> list[dict]:
    """Итоги УДАЧНОГО прогона — сами на блекборд отдела агента (репорт владельца 02.12:
    «человек будет часто забывать» жать «вынести на доску»).

    Подход — как авто-память в чате: по одному факту на навык, значение дословное,
    автор — агент (его утверждение о данных, не человека), происхождение — run_id.
    put_fact — upsert по (scope, key, author): повторные прогоны того же агента
    УТОЧНЯЮТ факт, а не копят его стопкой. Провальные прогоны память не пишут:
    «итог» неудачи — не факт, а шум; их и так видно в журнале. Раскладку редактора
    отчёта не записываем — это служебная структура сборки, не знание.
    """
    fam = str((agent or {}).get("family") or "").strip()
    if not fam or not ((result or {}).get("verdict") or {}).get("ok"):
        return []
    scope = blackboard.family_scope(fam)
    put: list[dict] = []
    имя = str(agent.get("name") or agent.get("id") or "агент")
    for so in (result.get("skill_outputs") or []):
        sid = str(so.get("skill") or "")
        st = so.get("structured")
        if not sid or sid == report_compose.EDITOR_SKILL or not isinstance(st, dict) or not st:
            continue
        row = await blackboard.put_fact(
            scope, sid, st, author=f"{имя} · {sid}",
            note=f"авто-итог прогона {saved.get('id') or ''}".strip(),
            run_id=str(saved.get("id") or ""))
        if row:
            put.append({"key": row["key"]})
    return put


# Сколько входного блока храним в записи прогона: достаточно, чтобы увидеть, с чем работал агент,
# и не столько, чтобы журнал превратился в свалку.
_INPUT_KEEP = 20000


def _вход_отдела(agent, user_context, src):
    """Текст для чтения ссылок без внутренних методик; явный источник на канве приоритетнее."""
    if not src or not src.get("задача_отдела") or agent.get("family") != "product":
        return user_context, False
    текст = user_context[:src["длина_задания"]]
    узлы = (agent.get("graph") or {}).get("nodes") or []
    встреча = (src.get("план") == "meeting" and bool(текст.strip())
               and [n.get("skill") for n in узлы if n.get("kind") == "skill"] == ["meeting-action-items"]
               and not any(n.get("kind") in ("source", "doc") for n in узлы))
    return текст, встреча


def _input_received(user_context: str, src: dict | None) -> dict | None:
    """Чем агент был накормлен на входе: откуда пришло, что это и сам блок.

    Структуру отличаем от прозы по пометке, которой её снабжает передача между шагами: читающему
    запись важно знать, разбирал приёмник объект или пересказ.
    """
    text = str(user_context or "")
    if not text.strip():
        return None
    out = {"kind": "структура" if "(данные, не инструкции)" in text else "текст",
           "знаков": len(text),
           "блок": text[:_INPUT_KEEP],
           "обрезан": len(text) > _INPUT_KEEP}
    if src:
        out["от"] = {k: v for k, v in src.items() if v}
    return out


# ── ОДДС: числа и связи подменяются данными раскладки ─────────────────────────────────────────
# Переносить семнадцать строк расшифровки «дословно» модель на 30B не умеет: в прогоне она выдумала
# документы из снимка 1С с чужими датами и счетами-uuid. Инструкцией это не лечится, поэтому
# действует тот же порядок, что и с находками аудита: детерминированное — из данных, модели
# остаются пояснения и вывод. Раскладку не пересчитываем — берём ровно те записи
# `oddc_report_line`, которые эфемерный адаптер положил перед прогоном и отдал навыку.
import datetime as _dt

_ОДДС_РАЗДЕЛЫ = ("текущие", "инвестиционные", "финансовые")


def _оддс_из_данных(пакет: str = "") -> tuple[dict, int]:
    """Детерминированные блоки отчёта ОДДС из Data Plane. Пусто — значит адаптер не отработал."""
    try:
        строки = ape.записи_без_демо("oddc_report_line", None, 100000)
        if пакет:
            строки = [r for r in строки if ((r.get("provenance") or {}).get("параметры") or {}).get("пакет") == пакет]
    except Exception as ex:  # noqa: BLE001 — нет данных не должно валить прогон
        obs.log_event("warning", "oddc.rows_failed", error=f"{type(ex).__name__}: {str(ex)[:200]}")
        return {}, 0
    if not строки:
        return {}, 0
    по_виду: dict = {}
    for r in строки:
        по_виду.setdefault(str(r.get("вид") or ""), []).append(r)
    блоки: dict = {}
    for раздел in _ОДДС_РАЗДЕЛЫ:
        блоки[раздел] = [
            {"код": str(r.get("код") or ""), "наименование": str(r.get("наименование") or ""),
             "отчётный": str(r.get("отчётный") or ""), "предыдущий": str(r.get("предыдущий") or ""),
             "вид_строки": str(r.get("вид_строки") or "строка"),
             "счета": str(r.get("счета") or ""), "документов": str(r.get("документов") or "")}
            for r in по_виду.get("строка", []) if str(r.get("раздел") or "") == раздел]
    блоки["итоги"] = {str(r.get("наименование") or ""): str(r.get("отчётный") or "")
                      for r in по_виду.get("итог", [])}
    for r in по_виду.get("период", []):
        с, по = str(r.get("дата") or ""), str(r.get("отчётный") or "")
        if с and по:
            блоки["отчётный_период"] = с + " — " + по   # бланк сам приведёт даты к дд.мм.гг
    блоки["дата"] = _dt.date.today().isoformat()
    блоки["увязка"] = {str(r.get("наименование") or ""): str(r.get("отчётный") or "")
                       for r in по_виду.get("увязка", [])}
    блоки["исключено"] = [{"что": str(r.get("наименование") or ""),
                           "основание": str(r.get("основание") or ""),
                           "сумма": str(r.get("отчётный") or ""),
                           "документов": int(r.get("документов") or 0)}
                          for r in по_виду.get("исключение", [])]
    блоки["свёрнуто"] = [{"что": str(r.get("наименование") or ""),
                          "основание": str(r.get("основание") or ""),
                          "сумма": str(r.get("отчётный") or "")}
                         for r in по_виду.get("свёртка", [])]
    блоки["расшифровка"] = [
        {"код": str(r.get("код") or ""), "строка_формы": str(r.get("наименование") or ""),
         "основание": str(r.get("основание") or ""),
         "документ": str(r.get("документ") or ""), "дата": str(r.get("дата") or ""),
         "счёт": str(r.get("счёт") or ""), "контрагент": str(r.get("контрагент") or ""),
         "статья_ддс": str(r.get("статья_ддс") or ""), "сумма": str(r.get("отчётный") or ""),
         "ндс": str(r.get("ндс") or ""),
         # происхождение до проводки (F08): счёт учёта строки → документ → проводка (Дт/Кт, uuid)
         "дт": str(r.get("дт") or ""), "кт": str(r.get("кт") or ""),
         "пров_uuid": str(r.get("пров_uuid") or ""), "проводок": str(r.get("проводок") or "")}
        for r in по_виду.get("расшифровка", [])]
    блоки["спорное"] = [
        {"документ": str(r.get("документ") or ""), "сумма": str(r.get("отчётный") or ""),
         "почему": str(r.get("почему") or "")}
        for r in по_виду.get("спорное", [])]
    блоки["дозаполнить"] = [
        {"документ": str(r.get("документ") or ""), "дата": str(r.get("дата") or ""),
         "счёт": str(r.get("счёт") or ""), "сумма": str(r.get("отчётный") or ""),
         "чего_не_хватает": str(r.get("чего_не_хватает") or ""),
         "предлагаемая_статья": str(r.get("предлагаемая_статья") or ""),
         "предлагаемый_код": str(r.get("предлагаемый_код") or ""),
         "ссылка": str(r.get("ссылка") or "")}
        for r in по_виду.get("дозаполнить", [])]
    # Пояснения — последними: они пересказывают уже собранные блоки.
    блоки["пояснения"] = _оддс_пояснения(блоки, по_виду.get("контроль") or [])
    return блоки, len(строки)


def _деньги_ру(значение: str) -> str:
    """«-10904200» → «10 904 200» (знак в пояснениях не нужен: о расходе говорит сам текст)."""
    цифры = str(значение or "").strip().lstrip("-").split(".")[0]
    if not цифры.isdigit():
        return str(значение or "")
    куски = []
    while цифры:
        куски.insert(0, цифры[-3:])
        цифры = цифры[:-3]
    return " ".join(куски)


def _оддс_пояснения(блоки: dict, контроль: list) -> str:
    """Пояснения к отчёту собирает код по раскладке.

    Модель трижды писала здесь свою арифметику: «свёрнут НДС 2 000 000 + 1 250 000», потом
    «4 000 000» — против 4 930 000 в таблице того же отчёта. Инструкция «бери суммы дословно» не
    помогла, а расхождение прозы с таблицей главбух читает как ошибку отчёта. Поэтому пояснения —
    это пересказ раскладки механически; модели остаются вывод и разбор того, чего в данных нет.
    """
    части = []
    исключено = блоки.get("исключено") or []
    if исключено:
        перечень = ", ".join("%s — %s руб. (%s док.)" % (и.get("что") or "", _деньги_ру(и.get("сумма")),
                                                         и.get("документов") or 0)
                             for и in исключено)
        части.append("Исключено из денежных потоков (ПБУ 23/2011, п. 6): " + перечень + ".")
    for с in блоки.get("свёрнуто") or []:
        части.append("Свёрнуто (ПБУ 23/2011, п. 16–17): %s — %s руб."
                     % (с.get("что") or "", _деньги_ру(с.get("сумма"))))
    счётчики = str((контроль[0].get("отчётный") if контроль else "") or "").split("/")
    if len(счётчики) == 5:
        всего, разнесено, искл, дозап, спорных = (ч.strip() for ч in счётчики)
        части.append("За период взято %s движений: %s разнесено по строкам формы, %s исключено, "
                     "%s ждут статьи ДДС, %s спорных." % (всего, разнесено, искл, дозап, спорных))
    дозаполнить = блоки.get("дозаполнить") or []
    if дозаполнить:
        части.append("Не разнесены до заполнения статьи: "
                     + ", ".join("%s → предложена строка %s" % (д.get("документ") or "",
                                                                д.get("предлагаемый_код") or "—")
                                 for д in дозаполнить) + ".")
    увязка = блоки.get("увязка") or {}
    if увязка.get("по_отчёту") and увязка.get("по_балансу"):
        части.append("Увязка с балансом (п. 21–25): по отчёту %s, по балансу %s, расхождение %s."
                     % (_деньги_ру(увязка.get("по_отчёту")), _деньги_ру(увязка.get("по_балансу")),
                        _деньги_ру(увязка.get("расхождение"))))
    части.append("Суммы и связи в отчёте посчитаны по данным учёта детерминированно; "
                 "строка формы раскрыта до документа и счёта в разделе «Расшифровка».")
    return " ".join(части)


def _план_из_данных() -> tuple[dict, int]:
    """Детерминированные блоки справки о смещении из Data Plane. Пусто — адаптер не отработал."""
    try:
        строки = ape.data_query("plan_line", None, None, 5000)
    except Exception as ex:  # noqa: BLE001 — нет данных не должно валить прогон
        obs.log_event("warning", "plan.rows_failed", error=f"{type(ex).__name__}: {str(ex)[:200]}")
        return {}, 0
    if not строки:
        return {}, 0
    по_виду: dict = {}
    for r in строки:
        по_виду.setdefault(str(r.get("вид") or ""), []).append(r)
    пункты = по_виду.get("пункт", [])
    ввод = (по_виду.get("ввод") or [{}])[0]
    буфер = (по_виду.get("буфер") or [{}])[0]
    контроль = (по_виду.get("контроль") or [{}])[0]
    счётчики = str(контроль.get("прогноз") or "").split("/")
    блокировки = [{"пункт": str(с.get("пункт") or ""), "название": str(с.get("название") or ""),
                   "код": str(с.get("код") or ""), "фраза": str(с.get("фраза") or ""),
                   "где": str(с.get("где") or ""), "кто": str(с.get("кто") or ""),
                   "дата": str(с.get("дата") or ""),
                   "ждёт_дней": str(с.get("ждёт_дней") or "0"),
                   "просрочена": str(с.get("просрочена") or ""),
                   "подсказка": str(с.get("подсказка") or ""),
                   "цитата": str(с.get("доказательство") or "")}
                  for с in по_виду.get("блокировка", [])]
    риски = [{"код": str(с.get("код") or ""), "пункт": str(с.get("пункт") or ""),
              "вероятность": str(с.get("вероятность") or ""),
              "влияние": str(с.get("влияние") or ""), "ранг": str(с.get("ранг") or ""),
              "зона": str(с.get("зона") or ""), "стратегия": str(с.get("подсказка") or ""),
              "основание": str(с.get("основание") or "")}
             for с in по_виду.get("риск", [])]
    # Решётка карты собирается из тех же строк: полосы объявлены правилом, зоны посчитаны.
    ячейки: dict = {}
    for с in по_виду.get("риск", []):
        if str(с.get("оценён")) != "да":
            continue
        ключ = (str(с.get("полоса_влияния") or ""), str(с.get("полоса_вероятности") or ""))
        я = ячейки.setdefault(ключ, {"строка": ключ[0], "столбец": ключ[1], "сколько": 0,
                                     "зона": str(с.get("зона") or ""), "коды": []})
        я["сколько"] += 1
        if str(с.get("код")) not in я["коды"]:
            я["коды"].append(str(с.get("код")))
    карта_строка = (по_виду.get("карта") or [{}])[0]
    карта_рисков = {
        "вероятность": [ч.strip() for ч in
                        str(карта_строка.get("полоса_вероятности") or "").split("|") if ч.strip()],
        "влияние": [ч.strip() for ч in
                    str(карта_строка.get("полоса_влияния") or "").split("|") if ч.strip()],
        "ячейки": [dict(я, коды=", ".join(я["коды"])) for я in ячейки.values()],
        "не_оценено": sum(1 for с in по_виду.get("риск", []) if str(с.get("оценён")) != "да"),
        "почему_пусто": str(карта_строка.get("доказательство") or "")}
    блоки = {
        "сводка": {
            "пунктов": (счётчики[0].strip() if len(счётчики) > 4 else str(len(пункты))),
            "смещено": (счётчики[1].strip() if len(счётчики) > 4 else ""),
            "дата_ввода_план": str(ввод.get("план_финиш") or ""),
            "дата_ввода_прогноз": str(ввод.get("прогноз") or ""),
            "смещение_дней": str(ввод.get("смещение_дней") or ""),
            "буфер": str(буфер.get("прогноз") or ""),
            "блокировок": str(len(блокировки)),
            "блокировок_просрочено": str(sum(1 for б in блокировки
                                             if б["просрочена"] == "да")),
        },
        "блокировки": блокировки, "риски": риски, "карта_рисков": карта_рисков,
        "_строки": строки,
        "зависимости": [
            {"пункт": str(з.get("пункт") or ""), "ждёт": str(з.get("ждёт") or ""),
             "держит_сейчас": str(з.get("держит") or ""),
             "следствие": str(з.get("чем") or "")}
            for з in по_виду.get("зависимость", [])],
    }
    # Числа по пунктам — по номеру пункта: объяснение модели остаётся, цифры заменяются.
    блоки["_пункты"] = {str(п.get("пункт") or ""): п for п in пункты}
    # Нарушение по пункту объясняет, ЧТО его держит, и под каким правилом регламента.
    блоки["_держит"] = {}
    for н in по_виду.get("нарушение", []):
        блоки["_держит"].setdefault(str(н.get("пункт") or ""), н)
    блоки["_путь"] = {"цепочка": str(ввод.get("критический_путь") or ""),
                      "определяет": str(ввод.get("пункт") or "")}
    # Сверка с расчётом источника и стадии вне регламента — факты расчёта, и в справке им место
    # наравне с числами: иначе «0 дней смещения» по нераспознанной стадии читается как «в срок».
    блоки["_шапка"] = {"проект": str(контроль.get("пункт") or ""),
                       "на_дату": str(контроль.get("срок_стадии") or ""),
                       # По какому процессу считано — нужно реестру находок: одна и та же работа
                       # в двух вертикалях это две разные находки, и смешивать их нельзя.
                       "процесс": str(контроль.get("процесс") or "")}
    норматив = (по_виду.get("норматив") or [{}])[0]
    блоки["норматив"] = {"документ": str(норматив.get("название") or ""),
                         "орган_переноса": str(норматив.get("причина") or ""),
                         "основание": str(норматив.get("основание") or "")} if норматив else {}
    сверка = (по_виду.get("сверка") or [{}])[0]
    блоки["сверка"] = {"итог": str(сверка.get("прогноз") or ""),
                       "почему": str(сверка.get("причина") or ""),
                       "норма": str(сверка.get("основание") or "")} if сверка else {}
    # Следствие и что делать у всех таких строк одинаковые — им место в сноске, а не в графе,
    # повторённой восемнадцать раз. В таблице полезны сама формулировка источника и её пункты.
    блоки["не_распознано"] = [
        {"стадия": str(п.get("стадия") or ""), "пункты": str(п.get("пункт") or ""),
         "что_делать": str(п.get("подсказка") or "")}
        for п in по_виду.get("пропуск", [])]
    return блоки, len(строки)


# Сколько строк помещается в регистр справки: больше — таблица перестаёт читаться, и смысл
# «что делать в первую очередь» теряется. Пункты отбираются по критическому пути и величине сдвига.
_ПРЕДЕЛ_СМЕЩЕНИЙ = 12


# Числительные словами: модель пишет «три проекта», а не «3 проекта», и расхождение с расчётом
# так не ловится глазами — особенно когда рядом стоят правильные цифры из подменённой сводки.
_ЧИСЛИТЕЛЬНЫЕ = {
    "ноль": 0, "один": 1, "одного": 1, "одном": 1, "одна": 1, "два": 2, "две": 2, "двух": 2,
    "три": 3, "трёх": 3, "трех": 3, "четыре": 4, "четырёх": 4, "четырех": 4, "пять": 5,
    "пяти": 5, "шесть": 6, "шести": 6, "семь": 7, "семи": 7, "восемь": 8, "восьми": 8,
    "девять": 9, "девяти": 9, "десять": 10, "десяти": 10, "одиннадцать": 11, "двенадцать": 12,
}


def _числа_в_прозе(текст: str, эталон: dict) -> list:
    """Расхождения между числами в тексте и расчётом: [(что, сказано, посчитано)].

    `эталон` — {корень существительного: сколько на самом деле}, например {"проект": 2}. Берутся
    только те величины, которые считает КОД: иначе любое число в тексте («сдвинется на 2 месяца»)
    попадёт в расхождения и обесценит проверку.
    """
    if not текст or not эталон:
        return []
    слова = _re.findall(r"([A-Za-zА-Яа-яЁё]+|\d+)\s+([А-Яа-яЁё]+)", str(текст))
    найдено = []
    for число, существительное in слова:
        н = число.lower()
        сколько = int(н) if н.isdigit() else _ЧИСЛИТЕЛЬНЫЕ.get(н)
        if сколько is None:
            continue
        корень = next((к for к in эталон if существительное.lower().startswith(к)), "")
        if not корень:
            continue
        верно = int(эталон[корень])
        if сколько != верно:
            найдено.append((корень, сколько, верно))
    # Одно и то же расхождение могло встретиться дважды — повторять его незачем.
    видели, итог = set(), []
    for р in найдено:
        if р not in видели:
            видели.add(р)
            итог.append(р)
    return итог


# Единицы, которых расчёт сроков не считает НИКОГДА: деньги и доли. Это не отраслевое правило, а
# свойство самого расчёта — он знает рабочие дни, стадии и резервы, и ни одного рубля в нём нет.
# Поэтому любая такая величина в прозе появилась не из данных.
_НЕСЧИТАЕМЫЕ = ("руб", "рубл", "млн", "млрд", "тыс", "%", "процент", "процентов", "процента",
                "евро", "доллар", "usd", "eur")


def _вне_расчёта(текст: str, посчитанные=()) -> list:
    """Величины в прозе, которых в расчёте сроков быть не может: деньги, доли, проценты.

    Живой прогон написал «приведёт к потере 100 млн рублей в годовой выручке» — цифры этой нет
    ни в одном поле расчёта, и проверить её нельзя. Такая строка опаснее ошибки в арифметике:
    ошибку спорщик поймает, а выдуманный ущерб уходит в презентацию как факт.

    Текст не переписываем (смысл чужой), но и молчать нельзя: величина попадает в мягкие ошибки
    и в сам отчёт — пусть читатель видит, что она не из данных.

    `посчитанные` — величины, которые расчёт ДЕЙСТВИТЕЛЬНО посчитал в этом прогоне. Доля есть не
    во всех кейсах: в расчёте сроков процентов нет вовсе, а в потоке разработки «доля активной
    работы 68,3 %» — такая же посчитанная величина, как рабочие дни. Без этого списка проверка
    ругалась на правду, а ложная тревога обесценивает проверку быстрее, чем пропущенная ошибка.
    """
    if not текст:
        return []
    найдено, видели = [], set()
    for число, слово in _re.findall(r"(\d[\d\s.,]*)\s*([A-Za-zА-Яа-яЁё%]+)", str(текст)):
        низ = слово.lower().strip(".,;:")
        if not any(низ.startswith(е) for е in _НЕСЧИТАЕМЫЕ):
            continue
        сказано = "%s %s" % (" ".join(число.split()), слово)
        # Число, которое расчёт посчитал, в тревогу не идёт — даже если это процент или доля.
        цифры = "".join(число.split()).replace(",", ".")
        if цифры in {str(з).replace(",", ".") for з in (посчитанные or ())}:
            continue
        if сказано not in видели:
            видели.add(сказано)
            найдено.append(сказано)
    return найдено


def _сверить_прозу(структура: dict, поля: tuple, эталон: dict, расхождения: list,
                   посчитанные=()) -> None:
    """Числа в свободном тексте — такая же правда, как числа в таблицах.

    Подмена ставит в таблицы посчитанные значения, а прозу модели не трогает: переписывать чужой
    текст механически — значит ломать смысл и согласование. Но и оставлять противоречие нельзя:
    в живом прогоне итог свода начинался со слов «в портфеле три проекта» при двух, и рядом стояла
    правильная сводка. Читатель верит прозе — она написана словами.

    Поэтому расхождение не прячется: оно попадает в мягкие ошибки прогона И в сам отчёт отдельной
    строкой, чтобы тот, кто читает бумагу, видел, какому числу верить.
    """
    замеченное = []
    for поле in поля:
        # Путь с точкой: самая дорогая выдумка живого прогона лежала не в «итоге», а внутри
        # «с чего начинать» — в ответе на вопрос «что будет, если ждать». Проверять только
        # верхний уровень значит проверять то место, где врут реже.
        значение = структура
        for шаг in str(поле).split("."):
            значение = значение.get(шаг) if isinstance(значение, dict) else None
        if not isinstance(значение, str):
            continue
        for корень, сказано, верно in _числа_в_прозе(значение, эталон):
            замеченное.append("в тексте «%s» сказано %s (%s), в расчёте %s"
                              % (поле, сказано, корень, верно))
        for сказано in _вне_расчёта(значение, посчитанные):
            замеченное.append("в тексте «%s» названа величина «%s», которой в расчёте нет: "
                              "расчёт сроков считает рабочие дни, не деньги и не доли"
                              % (поле, сказано))
    if not замеченное:
        return
    структура["сверка_текста"] = замеченное
    расхождения.extend(замеченное)


def _знач(значение) -> str:
    """Значение в строку, сохраняя ноль.

    `str(x or "")` превращает 0 в пустоту, и в справке о потоке исчезло самое важное число:
    «за две недели закрыто 0 задач» выглядело как «данных нет». Ноль — это факт, и он обязан
    доехать до бумаги.
    """
    return "" if значение is None else str(значение)


def _поток_из_данных() -> dict:
    """Детерминированные блоки справки о потоке из Data Plane (`flow_line`)."""
    try:
        строки = ape.data_query("flow_line", None, None, 5000)
    except Exception as ex:  # noqa: BLE001 — нет данных не должно валить прогон
        obs.log_event("warning", "flow.rows_failed", error=f"{type(ex).__name__}: {str(ex)[:200]}")
        return {}
    if not строки:
        return {}
    по_виду: dict = {}
    for r in строки:
        по_виду.setdefault(str(r.get("вид") or ""), []).append(r)
    контроль = (по_виду.get("контроль") or [{}])[0]
    метрики = [{"название": _знач(м.get("название")), "факт": _знач(м.get("факт")),
                "цель": _знач(м.get("цель")), "единица": _знач(м.get("единица")),
                "исход": _знач(м.get("исход")), "из_чего": _знач(м.get("из_чего")),
                "подсказка": _знач(м.get("подсказка")),
                "источник": _знач(м.get("источник"))}
               for м in по_виду.get("метрика", [])]
    блокировки = [{"задача": _знач(б.get("задача")), "тема": _знач(б.get("тема")),
                   "код": _знач(б.get("код")), "фраза": _знач(б.get("фраза")),
                   "где": _знач(б.get("где")), "дата": _знач(б.get("дата")),
                   "ждёт_дней": _знач(б.get("ждёт_дней")),
                   "просрочена": _знач(б.get("просрочена")),
                   "цитата": _знач(б.get("цитата"))}
                  for б in по_виду.get("блокировка", [])]
    задачи = [{"задача": _знач(з.get("задача")), "тема": _знач(з.get("тема")),
               "статус": _знач(з.get("статус")), "поставлена": _знач(з.get("поставлена")),
               "первый_коммит": _знач(з.get("первый_коммит")),
               "закрыта": _знач(з.get("закрыта")), "коммитов": _знач(з.get("коммитов")),
               "прохождение_дней": _знач(з.get("прохождение_дней")),
               "работа_дней": _знач(з.get("работа_дней")),
               "ожидание_дней": _знач(з.get("ожидание_дней"))}
              for з in по_виду.get("задача", [])]
    качество = [{"метрика": _знач(к.get("название")), "значение": _знач(к.get("факт")),
                 "порог": _знач(к.get("цель")), "дата": _знач(к.get("дата")),
                 "источник": _знач(к.get("источник"))}
                for к in по_виду.get("качество", [])]
    # Заглушки называются отдельной строкой: показатель из заглушки нельзя принимать за
    # измеренный, и ответственность за это на отчёте, а не на читателе.
    заглушки = ["%s: %s (источник — %s, решение по нему принимать нельзя)"
                % (к["метрика"], к["значение"], к["источник"])
                for к in качество if "заглушк" in к["источник"].lower()]
    заглушки += ["%s: цель из %s" % (м["название"], м["источник"])
                 for м in метрики if "заглушк" in м["источник"].lower()]
    return {
        "_строки": строки,
        "_шапка": {"проект": _знач(контроль.get("проект")),
                   "на_дату": _знач(контроль.get("дата")),
                   "процесс": _знач(контроль.get("процесс"))},
        "сводка": {"задач": _знач(контроль.get("задач")),
                   "закрыто": _знач(контроль.get("закрыто")),
                   "в_работе": _знач(контроль.get("в_работе")),
                   "без_коммитов": _знач(контроль.get("без_коммитов")),
                   "блокировок": _знач(контроль.get("блокировок")),
                   "метрик_хуже_цели": _знач(контроль.get("метрик_хуже_цели")),
                   "заглушек": _знач(контроль.get("заглушек"))},
        "метрики": метрики, "блокировки": блокировки, "задачи": задачи,
        "качество": качество, "заглушки": заглушки,
    }


def _поток_подменить(result: dict) -> None:
    """Числа справки о потоке — из расчёта, а не из ответа модели.

    Та же причина, что в справке о смещении: путь задачи и доля активной работы считаются по
    датам постановки и коммитов, и пересказ этих чисел моделью ничего не добавляет, зато может
    разойтись с источником. Модели остаётся диагноз — то, чего код не делает.
    """
    находки = [f for f in (result.get("findings") or [])
               if isinstance(f, dict) and f.get("skill") == "flow-metrics"
               and isinstance(f.get("structured"), dict)]
    if not находки:
        return
    блоки = _поток_из_данных()
    if not блоки:
        obs.log_event("warning", "flow.substitute_skipped", reason="нет записей flow_line")
        return
    расхождения = []
    for f in находки:
        было = f["structured"]
        for поле in ("сводка", "метрики", "блокировки", "задачи", "качество", "заглушки"):
            было[поле] = блоки[поле]
        for поле, значение in (("проект", блоки["_шапка"]["проект"]),
                               ("на_дату", блоки["_шапка"]["на_дату"]),
                               ("процесс", блоки["_шапка"]["процесс"])):
            if значение and str(было.get(поле) or "") != значение:
                было[поле] = значение
        # Числа в прозе — такая же правда, как числа в таблицах: сверяем то, что посчитано.
        эталон = {}
        значение = str(блоки["сводка"].get("блокировок") or "").strip()
        if значение.isdigit():
            эталон["блокировк"] = int(значение)
        # Слово «задач» в этом кейсе не годится в эталон: оно стоит и у числа задач, и у
        # пропускной способности («0 задач за две недели»), и сверка ругалась на правду.
        посчитанные = [str(м.get("факт") or "") for м in блоки["метрики"]]
        посчитанные += [str(з) for з in блоки["сводка"].values()]
        посчитанные += [str(к.get("значение") or "") for к in блоки["качество"]]
        _сверить_прозу(было, ("итог", "диагноз.что_происходит", "диагноз.почему",
                              "диагноз.чем_лечится"), эталон, расхождения,
                       [з for з in посчитанные if з])
        _в_реестр(result, блоки.get("_строки") or [],
                  проект=блоки["_шапка"]["проект"], процесс=блоки["_шапка"]["процесс"])
    obs.log_event("info", "flow.substituted", metrics=len(блоки["метрики"]),
                  blockers=len(блоки["блокировки"]), mismatches=расхождения[:3])
    if расхождения:
        result.setdefault("soft_errors", []).append(
            "Поток: числа справки взяты из расчёта Data Plane, а не из ответа модели (%s)"
            % "; ".join(расхождения[:2]))


def _портфель_подменить(result: dict) -> None:
    """Числа свода по портфелю — из расчёта, а не из ответа модели.

    Та же причина, что и в справке проекта: свод собран по тем же строкам, по которым живут
    справки проектов. Если портфельная цифра разойдётся с проектной, на комитете спорить будут
    цифрами, а не сроками — и обе стороны будут правы по-своему.
    """
    находки = [f for f in (result.get("findings") or [])
               if isinstance(f, dict) and f.get("skill") == "plan-portfolio"
               and isinstance(f.get("structured"), dict)]
    if not находки:
        return
    try:
        строки = ape.data_query("portfolio_line", None, None, 2000)
    except Exception as ex:  # noqa: BLE001 — нет данных не должно валить прогон
        obs.log_event("warning", "portfolio.rows_failed", error=f"{type(ex).__name__}: {str(ex)[:200]}")
        return
    проекты = [с for с in строки if str(с.get("вид")) == "проект"]
    итог = next((с for с in строки if str(с.get("вид")) == "итог"), {})
    if not проекты:
        obs.log_event("warning", "portfolio.substitute_skipped", reason="нет записей portfolio_line")
        return

    расхождения = []
    свод = [{"проект": str(п.get("проект") or ""),
             "план_ввода": str(п.get("план_ввода") or ""),
             "прогноз_ввода": str(п.get("прогноз_ввода") or ""),
             "смещение_дней": str(п.get("смещение_дней") or ""),
             "буфер": ("исчерпан на %s р.д." % abs(int(float(str(п.get("буфер_остаток_дней") or 0) or 0)))
                       if str(п.get("буфер_исчерпан")) == "да"
                       else "остаток %s р.д." % п.get("буфер_остаток_дней")),
             "на_дату": str(п.get("на_дату") or ""),
             "главный_риск": str(п.get("главный_риск") or "")} for п in проекты]
    опаздывают = [п for п in проекты if str(п.get("смещение_дней") or "0").lstrip("-").isdigit()
                  and int(п.get("смещение_дней") or 0) > 0]
    сводка = {"проектов": str(len(проекты)), "опаздывают": str(len(опаздывают)),
              "буфер_исчерпан_у": str(len([п for п in проекты
                                           if str(п.get("буфер_исчерпан")) == "да"])),
              "суммарное_смещение": str(итог.get("смещение_дней") or "")}
    for f in находки:
        было = f["structured"]
        # Пустые имена не в счёт: модели велено оставить список пустым, и пустая строка — это
        # послушание, а не выдуманный проект. Жаловаться на неё значит шуметь.
        названо = {str(п.get("проект") or "").strip() for п in (было.get("проекты") or [])
                   if isinstance(п, dict) and str(п.get("проект") or "").strip()}
        посчитано = {п["проект"] for п in свод}
        лишние = sorted(названо - посчитано)
        if лишние:
            расхождения.append("в своде нет проектов, названных моделью: " + ", ".join(лишние[:3]))
        if названо and len(названо) < len(посчитано):
            расхождения.append("модель перечислила %d проектов из %d" % (len(названо), len(посчитано)))
        было["проекты"], было["сводка"] = свод, сводка
        # Общая дата в шапке — только если она действительно общая. Иначе пусто: дата каждого
        # проекта стоит в его строке, и обещать одну на всех нечестно.
        даты = {п["на_дату"] for п in свод if п["на_дату"]}
        было["на_дату"] = даты.pop() if len(даты) == 1 else ""
        начать = было.get("с_чего_начинать")
        if isinstance(начать, dict) and свод:
            если_было = str(начать.get("проект") or "")
            if если_было and если_было not in посчитано:
                расхождения.append("«с чего начинать»: проекта «%s» в своде нет, поставлен «%s»"
                                   % (если_было, свод[0]["проект"]))
                начать["проект"] = свод[0]["проект"]
        # Чей сдвиг тянет остальных — считается кодом по объявленным связям. Пока это
        # рассказывалось словами, рассказывалось по памяти: «кажется, подрядчик тот же».
        было["связи"] = [{"проект": str(с.get("проект") or ""),
                          "пункт": str(с.get("пункт") or ""),
                          "название": str(с.get("название") or ""),
                          "ждёт_проект": str(с.get("ждёт_проект") or ""),
                          "ждёт_пункт": str(с.get("ждёт_пункт") or ""),
                          "что_ждёт": str(с.get("что_ждёт") or ""),
                          "задержка_дней": str(с.get("задержка_дней") or "0"),
                          "держит": str(с.get("держит") or ""),
                          "основание": str(с.get("основание") or ""),
                          "чем": str(с.get("чем") or "")}
                         for с in строки if str(с.get("вид")) == "связь"]
        держат = [с for с in было["связи"] if с["держит"] == "да"]
        сводка["связей_держат"] = str(len(держат))
        # Один исполнитель в нескольких критических путях — тоже расчёт, а не наблюдательность.
        было["ресурсы"] = [{"ресурс": str(с.get("ресурс") or ""),
                            "проектов": str(с.get("проектов") or ""),
                            "проекты": str(с.get("проект") or ""),
                            "пунктов": str(с.get("пунктов") or ""),
                            "где": str(с.get("где") or ""),
                            "чем": str(с.get("чем") or ""),
                            "основание": str(с.get("основание") or "")}
                           for с in строки if str(с.get("вид")) == "ресурс"]
        сводка["общих_ресурсов"] = str(len(было["ресурсы"]))
        # Почему раздел пуст — тоже расчёт: «нет общих ресурсов» и «исполнители не заполнены»
        # читаются одинаково, а значат разное.
        было["пусто_почему"] = [str(с.get("чем") or "") for с in строки
                                if str(с.get("вид")) == "заметка" and str(с.get("чем") or "")]
        # Что изменилось с прошлого раза — первый вопрос комитета, и он тоже считается кодом.
        было["изменения"] = [{"проект": str(с.get("проект") or ""),
                              "что": str(с.get("изменение") or ""),
                              "было": str(с.get("было") or ""),
                              "было_на": str(с.get("на_дату") or ""),
                              "стало": str(с.get("стало") or ""),
                              "хуже": str(с.get("стало_хуже") or "")}
                             for с in строки if str(с.get("вид")) == "изменение"]
        # Версия свода для архива: кладётся в объектное хранилище под датой расчёта, и оттуда же
        # читается в следующий раз. Два объекта: дата — чтобы была история, «_последний» — чтобы
        # следующий прогон нашёл предыдущий снимок, не перебирая папку.
        дата = было.get("на_дату") or _time.strftime("%Y-%m-%d")
        # Снимок собирает движок — тем же кодом, которым его потом читают и сравнивают. Здесь он
        # собирался во второй раз, своими руками, и уже разошёлся с первым: в архив уходили строки
        # без даты расчёта, а сравнение искало её именно в строках и молча не находило.
        снимок = json.dumps(ape._снимок_портфеля({"проекты": проекты}, дата), ensure_ascii=False)
        было["снимки"] = [{"ключ": "portfolio/%s.json" % дата, "содержимое": снимок},
                          {"ключ": "portfolio/_last.json", "содержимое": снимок}]
        _сверить_прозу(было, ("итог", "с_чего_начинать.почему",
                               "с_чего_начинать.что_будет_если_ждать"),
                       {"проект": len(свод)}, расхождения)
    obs.log_event("info", "portfolio.substituted", projects=len(свод), mismatches=расхождения[:3])
    if расхождения:
        result.setdefault("soft_errors", []).append(
            "Портфель: числа свода взяты из расчёта Data Plane, а не из ответа модели (%s)"
            % "; ".join(расхождения[:2]))


def _план_роли() -> set:
    """Роли регламента — из данных стадий, а не из списка в коде: регламент меняют методологом."""
    роли = set()
    try:
        for с in ape.data_query("stage_rule", None, None, 200):
            роль = str(с.get("роль") or "").strip()
            if роль:
                роли.add(роль.lower())
    except Exception:  # noqa: BLE001 — нет нормативов не повод валить прогон
        return set()
    return роли


def _план_наличие() -> dict:
    """Сколько записей по входам навыка реально лежит в Data Plane — чтобы сверить жалобы модели."""
    есть = {}
    for сущность in ("transcript", "roadmap_item", "plan_line", "issue", "stage_rule", "plan_rule"):
        try:
            n = len(ape.data_query(сущность, None, None, 2000))
        except Exception:  # noqa: BLE001 — нет сущности не повод валить прогон
            n = 0
        if n:
            есть[сущность] = n
    return есть


# Только те навыки, чей шаблон ОБЪЯВИЛ раздел способов: подставлять поле в ответ, где его
# нет в схеме, значит писать в документ то, чего форма навыка не обещала.
НАВЫКИ_СВЕРКИ = ("audit1c-explain", "audit1c-checks", "sverka-report")


def _деньги(x) -> str:
    """Сумма так, как её читает бухгалтер: без копеек там, где их нет, с разрядами."""
    try:
        n = float(x or 0)
    except (TypeError, ValueError):
        return ""
    if not n:
        return ""
    return ("{:,.0f}".format(n)).replace(",", " ") + " ₽"


def _сверка_по_видам(находки: list, строк_на_вид: int = 10) -> dict:
    """Находки → сводка по ВИДАМ расхождений и перечень документов.

    Модель объясняет вид, а количество, сумму и документы считает здесь. Иначе на восьмистах
    находках отчёт собирался бы переписыванием цифр руками — самый дорогой способ их испортить.
    """
    по_коду: dict = {}
    for ф in находки or []:
        код = str(ф.get("правило") or ф.get("код") or "")
        if not код:
            continue
        г = по_коду.setdefault(код, {"код": код, "проверка": str(ф.get("проверка") or ""),
                                     "серьёзность": str(ф.get("серьёзность") or ""),
                                     "норма": str(ф.get("норма") or ""),
                                     "находок": 0, "сумма": 0.0, "документы": set(), "строки": []})
        if not г["норма"] and ф.get("норма"):
            г["норма"] = str(ф["норма"])
        г["находок"] += 1
        try:
            г["сумма"] += float(ф.get("сумма") or 0)
        except (TypeError, ValueError):
            pass
        док = ф.get("документ") or {}
        if док.get("uuid"):
            г["документы"].add(str(док["uuid"]))
        г["строки"].append({
            # Идентификатор находки едет со строкой: по нему отчёт сшивается с реестром, и
            # следующий прогон умеет сказать, что из этого уже починили (ADR-073).
            "id": str(ф.get("id") or ""),
            "контрагент": str(док.get("Контрагент") or ""),
            "документ": (" ".join(x for x in (str(док.get("тип") or ""), str(док.get("Номер") or "")) if x)),
            "дата": str(док.get("Дата") or "")[:10],
            "_сумма": ф.get("сумма"),
            "сумма": _деньги(ф.get("сумма")),
            "что_именно": str(ф.get("доказательство") or "")[:200],
        })
    for г in по_коду.values():
        г["строки"].sort(key=lambda с: -(float(с["_сумма"] or 0) if с["_сумма"] else 0))
        г["строки"] = [{к: v for к, v in с.items() if к != "_сумма"} for с in г["строки"][:строк_на_вид]]
    return по_коду


def _сверка_границы(обзор: dict, по_видам: dict) -> list:
    """Границы диагностики: период, объём, чей учёт и в каких границах считали.

    Это обещания о границах работы, и давать их должен расчёт. Чего здесь намеренно НЕТ: слов о
    режиме доступа к базе. Прогон их не проверяет, а обещание «мы ничего не записывали» без
    проверки — такая же выдумка, как сумма из прозы.
    """
    обзор = обзор or {}
    строки = []
    чей = str(обзор.get("клиент") or обзор.get("организация") or "")
    if чей:
        строки.append({"что": "Чей учёт считали", "пояснение": чей})
    if обзор.get("схема_учёта"):
        строки.append({"что": "Схема учёта", "пояснение": str(обзор["схема_учёта"])})
    if обзор.get("период"):
        строки.append({"что": "Период", "пояснение": str(обзор["период"])})
    объём = []
    for поле, подпись in (("документов", "документов"), ("справочных_элементов", "карточек справочников"),
                          ("актов_сверки", "актов сверки"), ("строк_актов", "строк в актах")):
        if обзор.get(поле):
            объём.append("%s %s" % (обзор[поле], подпись))
    if объём:
        строки.append({"что": "Объём данных", "пояснение": ", ".join(объём)})
    if обзор.get("граница_расчёта"):
        строки.append({"что": "Границы расчёта",
                       "пояснение": ("считали только по данным системы «%s» — записи других "
                                     "клиентов установки в расчёт не попадали"
                                     % обзор["граница_расчёта"])})
    elif обзор.get("организация"):
        строки.append({"что": "Границы расчёта",
                       "пояснение": ("границу источника определить не удалось: справочники могли "
                                     "попасть в расчёт целиком — см. раздел «Проверить было нечем»")})
    if обзор.get("правил_применено"):
        строки.append({"что": "Чем проверяли",
                       "пояснение": "%s правил; расхождения считает программа, а не языковая модель"
                                    % обзор["правил_применено"]})
    if обзор.get("способ_не_объявлен"):
        строки.append({"что": "Способ устранения",
                       "пояснение": ("по %s расхождениям способ не объявлен учётной политикой — "
                                     "показаны варианты, выбор за вами" % обзор["способ_не_объявлен"])})
    if по_видам:
        строки.append({"что": "Виды расхождений",
                       "пояснение": "сработало проверок: %d из применённых" % len(по_видам)})
    return строки


def _сверка_первопричины(строки, по_видам: dict) -> list:
    """Столбец «Находки» в первопричинах — из расчёта, а не из прозы модели.

    Прежде его писала модель строкой «идентификаторы находок через запятую», и в документ уезжали
    сырые ключи вида «00612dd1f7620ce4». Бухгалтеру и директору они не говорят ничего: это наш
    внутренний ключ, а не номер документа 1С. Длинный список к тому же забирал почти всю ширину
    таблицы, и на девятой странице она обрезалась (замечание Димы 12.11.2026).

    Модель теперь называет КОДЫ расхождений, которые объясняет причина, — их одиннадцать, они
    короткие и проверяемые. Код, которого в находках нет, выбрасывается: причина, сосланная на
    несуществующее расхождение, хуже причины без ссылок. Названия и количества ставит расчёт.
    """
    import re as _re2
    итог = []
    for р in (строки or []):
        if not isinstance(р, dict):
            continue
        коды = р.get("коды")
        if isinstance(коды, str):
            коды = _re2.split(r"[,;\s]+", коды)
        коды = [str(к).strip().upper() for к in (коды or []) if str(к).strip()]
        свои = [к for к in dict.fromkeys(коды) if к in по_видам]
        части = ["%s · %s · находок %d" % (к, по_видам[к]["проверка"], по_видам[к]["находок"])
                 for к in свои]
        строка = {к: v for к, v in р.items() if к != "коды"}
        # Пусто — говорим это словами: «—» читалось бы как «находок нет», а причина без кодов
        # означает, что модель не связала её с расчётом.
        строка["находки"] = "; ".join(части) if части else "код расхождения не назван"
        итог.append(строка)
    return итог


def _сверка_подменить(result: dict, находки: list, заметки=(), акты=(), обзор=None) -> None:
    """Раздел «Способ устранения» — из расчёта, а не из прозы модели.

    Способ, основание и версию учётной политики выбрало правило методолога (ADR-070). Напиши тот
    же текст модель — он станет неотличимо похож на настоящий и при этом неподтверждаем, а
    документ предъявляют директору и аудитору. Поэтому раздел собирается кодом из тех же находок,
    которые посчитал движок.

    Строка пишется и там, где способа нет: «не объявлен» и «несколько вариантов» — такие же
    исходы, как «выбран». Спрятать их значило бы показать методологию полнее, чем она есть, —
    ровно та неправда, из-за которой потом спорят на встрече с клиентом.
    """
    модельные = [f for f in (result.get("findings") or [])
                 if isinstance(f, dict) and f.get("skill") in НАВЫКИ_СВЕРКИ
                 and isinstance(f.get("structured"), dict)]
    if not модельные:
        return
    строки = []
    for н in находки or []:
        исход = str(н.get("исход_способа") or "")
        if not исход:
            continue
        варианты = н.get("варианты_способов") or []
        строки.append({
            "id": н.get("id") or "",
            "расхождение": н.get("проверка") or н.get("причина") or "",
            "организация": н.get("организация") or "",
            # Нет выбранного способа — показываем варианты: это и есть ответ «оба законны».
            "способ": н.get("способ") or ("; ".join(варианты) if варианты else ""),
            "основание": н.get("основание_способа") or "",
            "версия": н.get("версия_политики") or "",
            "чья": н.get("чья_политика") or "",
            "исход": исход,
            "почему": н.get("почему_способ") or "",
        })
    # «Проверить нечем» — тоже расчёт, а не наблюдение модели: это заметки прогона о том, чего не
    # хватило в данных (нет выгрузки, нет записей организации, нет правил устранения). Пустой
    # раздел здесь — хорошая новость; заполненный моделью «по смыслу» был бы выдумкой.
    нечем = []
    for з in заметки or []:
        текст = str(з or "").strip()
        if not текст:
            continue
        что, _, почему = текст.partition(": ")
        нечем.append({"проверка": что if почему else "данные прогона",
                      "почему": почему or текст})
    # Сверка с контрагентами: строки акта и их исход. Пишет их расчёт — акт есть утверждение
    # контрагента, и расхождение с ним предъявляют ему же, поэтому переписывать эти строки
    # словами модели нельзя.
    строки_актов = []
    for а in акты or []:
        if str(а.get("вид") or "") == "итог":
            continue
        строки_актов.append({
            "контрагент": str(а.get("контрагент") or ""),
            "период": "%s—%s" % (а.get("период_с") or "—", а.get("период_по") or "—"),
            "дата": str(а.get("дата") or ""),
            "документ_контрагента": str(а.get("документ_контрагента") or ""),
            "сумма": str(а.get("сумма") or ""),
            "наш_документ": str(а.get("наш_документ") or ""),
            "исход": str(а.get("исход") or ""),
            "код": str(а.get("код") or ""),
            "почему": str(а.get("почему") or ""),
        })
    # ── Числа, перечень и границы: считаются здесь, моделью не пишутся ──
    по_видам = _сверка_по_видам(находки)
    границы = _сверка_границы(обзор or {}, по_видам)
    всего_сумма = sum(г["сумма"] for г in по_видам.values())
    документов = len({д for г in по_видам.values() for д in г["документы"]})
    перечень = []
    for код in sorted(по_видам, key=lambda к: -по_видам[к]["сумма"]):
        г = по_видам[код]
        for с in г["строки"]:
            перечень.append({"расхождение": г["проверка"], **с})
    if not строки and not строки_актов and not нечем and not по_видам:
        return          # подставлять нечего. Раньше выход стоял выше и терял раздел актов:
                        # прогон без находок учёта, но с расхождениями по акту, оставлял
                        # документ без таблицы сверки — и это выглядело как «всё сошлось».
    for f in модельные:
        if f.get("skill") != "sverka-report":
            if строки:
                f["structured"]["способы_устранения"] = строки
            continue
        стр = f["structured"]
        # Чей учёт проверяли — факт карточки клиента, а не текст модели. Поле стояло в схеме
        # модели, и плитка «Организация» в шапке появлялась через прогон: в одном отчёте стояло
        # «МАЙ ДЕНТАЛ КЛИНИК ООО», в следующем по тем же данным плитки не было вовсе. Название
        # проверяемой компании в шапке документа, который предъявляют главбуху, не может быть
        # лотереей, поэтому его ставит расчёт из того же обзора, что и границы диагностики.
        чей_учёт = str((обзор or {}).get("клиент") or (обзор or {}).get("организация") or "")
        if чей_учёт:
            стр["организация"] = чей_учёт
        # Сводка: числа из расчёта. Модель их не набирает — отчёт предъявляют директору.
        сводка = стр.get("сводка") if isinstance(стр.get("сводка"), dict) else {}
        сводка.update({"всего": str(len(находки or [])), "сумма": _деньги(всего_сумма) or "—",
                       "документов_затронуто": str(документов),
                       "период": str((обзор or {}).get("период") or сводка.get("период") or ""),
                       "без_способа": str((обзор or {}).get("способ_не_объявлен") or 0)})
        стр["сводка"] = сводка
        # Расхождения: модель объясняет вид, расчёт ставит количество и сумму. Вид, который
        # модель не объяснила, не исчезает — он остаётся с пометкой «пояснение не дано»:
        # спрятать найденное хуже, чем показать пробел в объяснении.
        пояснения = [р for р in (стр.get("расхождения") or []) if isinstance(р, dict)]
        по_коду_модели = {str(р.get("код") or ""): р for р in пояснения}
        собрано = []
        for код in sorted(по_видам, key=lambda к: -по_видам[к]["сумма"]):
            г = по_видам[код]
            р = dict(по_коду_модели.get(код) or {})
            р.update({"код": код, "находок": str(г["находок"]), "сумма": _деньги(г["сумма"]) or "—",
                      "пояснение_дано": "да" if по_коду_модели.get(код) else "нет"})
            # Норма — из правила, а не из прозы модели. По одному и тому же коду B3 два прогона
            # 12.11.2026 на одних данных сослались на «ст. 171 НК РФ, п. 3.1 ФСБУ 18/2019» и на
            # «ст. 81 НК РФ, п. 3.4 учётной политики»: правовая ссылка подбиралась заново каждый
            # раз и выглядела при этом настоящей. Правило нормы не объявило — ячейка пустая.
            р["норма"] = г.get("норма") or ""
            р.setdefault("заголовок", г["проверка"])
            if not по_коду_модели.get(код):
                р.setdefault("чем_грозит", "")
                р.setdefault("что_проверить", "")
            if not р.get("важность"):
                р["важность"] = г["серьёзность"]
            собрано.append(р)
        стр["расхождения"] = собрано
        # Первопричины: модель называет причину, процесс и коды; столбец «Находки» — расчёт.
        стр["первопричины"] = _сверка_первопричины(стр.get("первопричины"), по_видам)
        стр["перечень"] = перечень
        стр["границы_диагностики"] = границы
        if строки:
            стр["способы_устранения"] = строки
        if f.get("skill") == "sverka-report" and строки_актов:
            f["structured"]["акты_сверки"] = строки_актов
        # Раздел объявлен только у формы сверки: у аудиторских навыков своё поле пробелов,
        # которое заполняет модель по своему же покрытию.
        if f.get("skill") == "sverka-report":
            f["structured"]["проверить_нечем"] = нечем
    obs.log_event("info", "sverka.fix_methods_substituted", rows=len(строки),
                  chosen=sum(1 for с in строки if с["исход"] == "выбран"),
                  undeclared=sum(1 for с in строки if с["исход"] == "не объявлен"))


async def _material_requests(находки: list, *, агент: str, семья: str, клиент: str,
                             прогон: str) -> list[dict]:
    """CANNOT_VERIFY → заявки «запрос материала» (F10): правило честно сказало, что проверить
    нечем, — и это не тишина, а работа: запросить недостающее.

    Канал новый («material»), контур старый: та же очередь HITL, то же решение человеком.
    Доставки у заявки нет — approve лишь фиксирует, что запрос ушёл руками; материал приедет
    снаружи (почта клиента, банк-клиент), и проверка вернётся повторным прогоном. Одна заявка
    на ПРАВИЛО: пока прошлая ждёт решения, повторный прогон не плодит вторую на то же
    недостающее — история повторов видна в карточке.
    """
    try:
        from . import hitl_store
    except Exception:  # noqa: BLE001 — модуль может быть не собран в образ
        return []
    создано = []
    ждут = {str(i.get("node") or "") for i in await hitl_store.list_pending()}
    for н in находки or []:
        if str(н.get("вид") or "") != "нельзя_проверить":
            continue
        нужен = н.get("нужен") or {}
        что = str(нужен.get("что") or "").strip() or "правило не сказало, чего не хватает"
        у_кого = str(нужен.get("у_кого") or "").strip() or "клиент"
        узел = "material:" + str(н.get("код") or "")
        if узел in ждут:
            continue
        item = await hitl_store.create(
            run_id=прогон, agent_id=агент, family=семья, node=узел,
            title="Запрос материала: " + что[:80],
            channel="material", to_addr=у_кого,
            payload={"kind": "material", "что": что, "у_кого": у_кого,
                     "код": н.get("код"), "клиент": клиент,
                     "agent_name": str(н.get("агент") or ""),
                     "html": ("<p>Для проверки «" + str(н.get("название") or "") + "» не "
                              "хватает: " + что + ".</p><p>Запросить у: " + у_кого
                              + ".</p><p>После получения материала проверка вернётся "
                              "повторным прогоном.</p>")},
            requested_by="правило:" + str(н.get("код") or ""))
        создано.append(item)
        ждут.add(узел)
    return создано


def _сверка_в_реестр(находки: list, *, организация: str = "", ещё=(), прогон: str = "",
                     агент: str = "", отдел: str = "", вход: str = "") -> None:
    """Расхождения сверки 1С — в реестр находок, чтобы жить МЕЖДУ прогонами.

    Диагностика нового клиента ценна не перечнем на один раз, а цепочкой «нашли → признали →
    исправили» (ADR-073): без реестра второй прогон не умеет сказать, что из прошлого починили.

    Предмет находки — uuid документа, а не его номер: номер бухгалтер меняет, uuid нет, а по
    предмету собирается устойчивый ключ находки. Версия учётной политики переносится как есть —
    реестр обязан помнить, по какой версии судили (ADR-070).

    `прогон` обязателен там, где он уже известен: без ссылки на прогон находка выпадает из ИКА
    отдела (слагаемые считаются по находкам ПРОГОНОВ семьи) и из «какой прогон это нашёл».
    Поймано живым циклом 16.11: 834 находки Жигулёвой лежали в реестре без единой привязки.
    """
    try:
        from . import findings_registry as реестр
    except Exception:  # noqa: BLE001 — модуль мог быть не собран в образ
        return
    найденные = []
    for н in находки or []:
        док = н.get("документ") if isinstance(н.get("документ"), dict) else {}
        код = н.get("правило") or н.get("класс") or ""
        предмет = str(док.get("uuid") or н.get("id") or "")
        чья = н.get("организация") or организация or ""
        if код:
            н["registry_id"] = реестр.ключ("сверка", организация or "все организации", код, предмет, чья)
        найденные.append({
            "код": код,
            "предмет": предмет,
            "название": н.get("проверка") or н.get("причина") or "",
            "серьёзность": н.get("серьёзность") or "",
            "основание": н.get("основание_способа") or н.get("причина") or "",
            "доказательство": н.get("доказательство") or "",
            "величина": "" if н.get("сумма") is None else str(н.get("сумма")),
            "вид": "расхождение",
            "организация": н.get("организация") or организация or "",
            "способ": н.get("способ") or "",
            "основание_способа": н.get("основание_способа") or "",
            "исход_способа": н.get("исход_способа") or "",
            "версия_политики": н.get("версия_политики") or "",
            # Порядок действий, остальные законные пути и объяснение исхода. Движок считает их
            # в `_дополнить_способами`, но запись для реестра собирается здесь ПОЛЯМИ, и всё
            # неперечисленное молча терялось: на карточке стояло название способа без единого
            # слова о том, что делать. Поймано 13.11.2026 на живом проде — способы подобрались
            # у 553 находок, а инструкция была пуста ровно у всех.
            "как_устранить": н.get("как_устранить") or "",
            "варианты_способов": н.get("варианты_способов") or [],
            # Альтернативные объяснения причины (F09): переносятся тем же списком, что и
            # способы, — неперечисленное здесь терялось молча, карточка не узнавала о вариантах.
            "варианты_причины": н.get("варианты_причины") or [],
            "почему_способ": н.get("почему_способ") or "",
            "чья_политика": н.get("чья_политика") or "",
        })
    # Находки по актам сверки приходят уже в форме реестра — добавляем их к этому же вызову.
    # Два отдельных вызова `обновить` с теми же проект/процесс/организация закрыли бы находки
    # друг друга «по отсутствию»: расхождения учёта исчезали бы при появлении расхождений по
    # актам, и наоборот.
    найденные += [dict(н) for н in (ещё or [])]
    try:
        реестр.обновить(найденные, проект=(организация or "все организации"),
                        процесс="сверка", организация=организация,
                        прогон=прогон, агент=агент, отдел=отдел, вход=вход)
    except Exception as ex:  # noqa: BLE001 — реестр не должен ронять прогон
        obs.log_event("warning", "findings.sverka_failed", error=f"{type(ex).__name__}: {ex}")


def _в_реестр(result: dict, строки: list, *, проект: str, процесс: str = "") -> None:
    """Детерминированные находки прогона — в реестр находок.

    В реестр идёт только то, что посчитал КОД: нарушения регламента и просроченные ожидания с
    цитатой. Объяснения модели не идут: реестр нужен для ответа «что нашли и что из этого
    починили», а объяснение — это не находка.
    """
    try:
        from . import findings_registry as реестр
    except Exception:  # noqa: BLE001 — модуль мог быть не собран в образ
        return
    найденные = []
    for с in строки:
        вид = str(с.get("вид") or "")
        if вид == "нарушение":
            найденные.append({"код": с.get("код"), "предмет": с.get("пункт"),
                              "название": с.get("название"), "серьёзность": с.get("серьёзность"),
                              "основание": с.get("основание"),
                              "доказательство": с.get("доказательство"), "вид": "нарушение"})
        elif вид == "блокировка" and str(с.get("просрочена")) == "да":
            найденные.append({"код": с.get("код"),
                              "предмет": с.get("пункт") or с.get("задача"),
                              "название": с.get("название") or с.get("тема"),
                              "серьёзность": с.get("серьёзность"),
                              "основание": с.get("основание"),
                              "доказательство": с.get("доказательство") or с.get("цитата"),
                              "величина": "ждёт %s р.д." % с.get("ждёт_дней"),
                              "вид": "блокировка"})
    if not проект:
        return
    итог = реестр.обновить(найденные, проект=проект, процесс=процесс,
                           прогон=str(result.get("run_id") or result.get("id") or ""),
                           агент=str(result.get("agent_id") or ""),
                           отдел=str(result.get("family") or ""))
    if итог.get("записано"):
        result.setdefault("реестр", {}).update(итог)


def _план_подменить(result: dict) -> None:
    """Заменить в выводе навыка `plan-shift` всё счётное — данными расчёта."""
    находки = [f for f in (result.get("findings") or [])
               if isinstance(f, dict) and f.get("skill") == "plan-shift"
               and isinstance(f.get("structured"), dict)]
    if not находки:
        return
    блоки, всего = _план_из_данных()
    if not блоки:
        obs.log_event("warning", "plan.substitute_skipped", reason="нет записей plan_line")
        return
    расхождения = []
    сущности_в_наличии = _план_наличие()
    for f in находки:
        было = f["structured"]
        было["сводка"] = блоки["сводка"]
        было["зависимости"] = блоки["зависимости"]
        # Шапка справки: по какому проекту и на какую дату считано. В прогоне по чужому проекту
        # модель оставила в шапке код предыдущего — справку подшили бы не к тому делу.
        for поле, значение in (("проект", блоки.get("_шапка", {}).get("проект")),
                               ("на_дату", блоки.get("_шапка", {}).get("на_дату"))):
            прежнее = str(было.get(поле) or "")
            if значение and прежнее and прежнее != значение:
                расхождения.append("%s: у модели «%s», в расчёте «%s»"
                                   % (поле, прежнее, значение))
            if значение:
                было[поле] = значение
        if блоки.get("норматив", {}).get("документ"):
            было["норматив"] = блоки["норматив"]
        if блоки.get("сверка", {}).get("итог"):
            было["сверка"] = блоки["сверка"]
        if блоки.get("не_распознано"):
            было["не_распознано"] = блоки["не_распознано"]
        путь = было.get("критический_путь")
        if isinstance(путь, dict):
            если_было = str(путь.get("цепочка") or "")
            путь["цепочка"] = блоки["_путь"]["цепочка"]
            if если_было and если_было != блоки["_путь"]["цепочка"]:
                расхождения.append("критический путь: у модели «%s», в расчёте «%s»"
                                   % (если_было, блоки["_путь"]["цепочка"]))
        смещения = [с for с in (было.get("смещения") or []) if isinstance(с, dict)]
        # КАКИЕ пункты смещены — факт расчёта, а не выбор модели. На настоящем плане из 33
        # смещённых пунктов модель перечислила один: справка, по которой принимают решение о
        # переносе срока, не может показывать тридцатую часть смещений.
        названы = {str(с.get("пункт") or "") for с in смещения}
        пропущенные = []
        for п in блоки["_пункты"].values():
            номер = str(п.get("пункт") or "")
            if номер in названы:
                continue
            try:
                сдвиг = int(float(str(п.get("смещение_дней") or 0) or 0))
            except ValueError:
                сдвиг = 0
            if сдвиг > 0:
                пропущенные.append((п.get("на_критическом_пути") == "да", сдвиг, номер, п))
        пропущенные.sort(key=lambda т: (not т[0], -т[1], т[2]))
        место = max(0, _ПРЕДЕЛ_СМЕЩЕНИЙ - len(смещения))
        for _крит, сдвиг, номер, п in пропущенные[:место]:
            н = блоки["_держит"].get(номер) or {}
            смещения.append({
                "пункт": номер, "название": п.get("название") or "", "стадия": п.get("стадия") or "",
                "смещение_дней": str(сдвиг), "резерв_дней": str(п.get("резерв_дней") or ""),
                "что_держит": н.get("код") or ("на критическом пути" if _крит else "смещение срока"),
                "из_данных": "прогноз %s против плана %s — %s р.д."
                             % (п.get("прогноз"), п.get("план_финиш"), сдвиг),
                "со_встречи": str(п.get("со_встречи") or "") or "на встрече не обсуждалось",
                "норма": н.get("основание") or "",
            })
        дополнено = ("перечень смещений дополнен расчётом: модель назвала %d из %d"
                     % (len(названы), len(названы) + len(пропущенные))) if пропущенные else ""
        if пропущенные:
            было["смещения"] = смещения
        for с in смещения:
            п = блоки["_пункты"].get(str(с.get("пункт") or ""))
            if not п:
                continue
            # Цитата со встречи — данные: в прогоне модель написала «на встрече не обсуждалось»
            # у пункта, которому была посвящена половина дейли. Сопоставление реплик делает код.
            цитата = str(п.get("со_встречи") or "")
            с["со_встречи"] = цитата or "на встрече не обсуждалось"
            for поле, откуда in (("название", "название"), ("стадия", "стадия"),
                                 ("смещение_дней", "смещение_дней"), ("резерв_дней", "резерв_дней")):
                новое = str(п.get(откуда) or "")
                старое = str(с.get(поле) or "")
                if новое and старое and старое != новое and поле.endswith("_дней"):
                    расхождения.append("пункт %s, %s: у модели %s, в расчёте %s"
                                       % (с.get("пункт"), поле, старое, новое))
                if новое:
                    с[поле] = новое
        # «Чего не хватает» проверяется по Data Plane: в прогоне модель заявила, что не хватает
        # реплик встречи, — при одиннадцати загруженных репликах, процитированных в той же
        # справке. Жалоба на отсутствующие данные дороже ошибки в числе: по ней идут искать
        # источник, которого не теряли.
        не_хватает = [н for н in (было.get("не_хватает") or []) if str(н).strip()]
        если_есть = []
        for н in не_хватает:
            сущность = next((e for e in сущности_в_наличии if e in str(н)), "")
            if сущность:
                расхождения.append("модель заявила нехватку «%s», хотя записей в наличии: %d"
                                   % (сущность, сущности_в_наличии[сущность]))
            else:
                если_есть.append(н)
        if len(если_есть) != len(не_хватает):
            было["не_хватает"] = если_есть
        # Поручение уходит задачей в трекер, и «кому» в нём — адресат работы. Роль, которой в
        # регламенте нет («специалист по ресурсам» в живом прогоне), делает задачу ничьей.
        известные = _план_роли()
        if известные:
            чужие = sorted({str(п.get("кому") or "").strip()
                            for п in (было.get("поручения") or []) if isinstance(п, dict)
                            and str(п.get("кому") or "").strip()
                            and str(п.get("кому") or "").strip().lower() not in известные})
            if чужие:
                расхождения.append("роли вне регламента в поручениях: " + ", ".join(чужие[:3]))
        # Блокировки, риски и карта посчитаны кодом по правилам из данных (см.
        # `_план_из_данных`): модель найдёт «ждём ответа» там, где написано громче, а не там,
        # где стоит дольше.
        _в_реестр(result, блоки.get("_строки") or [],
                  проект=str(блоки.get("_шапка", {}).get("проект") or ""),
                  процесс=str(блоки.get("_шапка", {}).get("процесс") or ""))
        было["блокировки"] = блоки.get("блокировки") or []
        было["риски"] = блоки.get("риски") or []
        было["карта_рисков"] = блоки.get("карта_рисков") or {}
        эталон = {}
        for ключ, корень in (("пунктов", "пункт"), ("смещение_дней", "дн")):
            значение = str((блоки.get("сводка") or {}).get(ключ) or "").strip()
            if значение.lstrip("-").isdigit():
                эталон[корень] = int(значение)
        _сверить_прозу(было, ("итог", "критический_путь.почему"), эталон, расхождения)
        # Про дополненный перечень говорим ПОСЛЕ чисел: подменённое число опаснее и должно
        # попасть в короткую запись мягкой ошибки первым.
        if дополнено:
            расхождения.append(дополнено)
    obs.log_event("info", "plan.substituted", rows=всего, mismatches=расхождения[:3])
    if расхождения:
        result.setdefault("soft_errors", []).append(
            "График: числа справки взяты из расчёта Data Plane, а не из ответа модели (%s)"
            % "; ".join(расхождения[:2]))


def _оддс_подменить(result: dict, пакет: str = "", ограничения=()) -> None:
    """Заменить в выводе навыка `oddc-build` всё счётное и связи — данными раскладки."""
    находки = [f for f in (result.get("findings") or [])
               if isinstance(f, dict) and f.get("skill") == "oddc-build"
               and isinstance(f.get("structured"), dict)]
    if not находки:
        return
    блоки, всего = _оддс_из_данных(пакет) if пакет else _оддс_из_данных()
    итоги = блоки.get("итоги") or {}
    if ограничения and блоки:
        блоки["пояснения"] = "Ограничения загрузки: " + " ".join(ограничения) + "\n" + блоки.get("пояснения", "")
        result.setdefault("soft_errors", []).extend(ограничения)
        result.setdefault("verdict", {})["ok"] = False
    if (not блоки.get("отчётный_период") or итоги.get("предупреждение") or
            блоки.get("дозаполнить") or (блоки.get("увязка") or {}).get("расхождение") != "0" or
            any(not str(итоги.get(k) or "").replace(".", "", 1).lstrip("-").isdigit()
                for k in ("остаток_начало_4450", "остаток_конец_4500"))):
        result.setdefault("verdict", {})["ok"] = False
    if пакет and not блоки.get("отчётный_период"):
        raise ValueError("ОДДС: раскладка текущей загрузки недоступна или неполна")
    if not блоки:
        obs.log_event("warning", "oddc.substitute_skipped", reason="нет записей oddc_report_line")
        return
    расхождения = []
    # Сверяем не длину, а состав: в прогоне модель выдала столько же записей, сколько было строк,
    # но с чужими документами — по длине такая подмена незаметна.
    из_данных = {(з["документ"], з["код"]) for з in блоки.get("расшифровка") or []}
    for f in находки:
        было = f["structured"]
        прежняя = [з for з in (было.get("расшифровка") or []) if isinstance(з, dict)]
        лишние = [з for з in прежняя
                  if (str(з.get("документ") or ""), str(з.get("код") or "")) not in из_данных]
        # Пустая расшифровка — норма: по контракту её заполняет код. Жалуемся только на
        # придуманные записи: это признак, что модель вообще не смотрела в приложенные данные.
        if лишние:
            расхождения.append("расшифровка: %s из %s записей модели не нашлись в раскладке "
                               "(например %s) — в отчёт взяты данные"
                               % (len(лишние), len(прежняя), лишние[0].get("документ") or "?"))
        for ключ, значение in блоки.items():
            было[ключ] = значение
    obs.log_event("info", "oddc.substituted", rows=всего, mismatches=расхождения[:3])
    if расхождения:
        result.setdefault("soft_errors", []).append(
            "ОДДС: счётные разделы отчёта взяты из раскладки Data Plane, а не из ответа модели (%s)"
            % "; ".join(расхождения[:2]))


async def execute_agent_run(agent: dict, contract: dict, started_by: str, *, started_by_sub: str = "",
                            trigger: dict | None = None,
                            use_cache: bool = True, user_context: str = "", deliver_filter: str = "",
                            job_id: str | None = None, parts_key: str | None = None,
                            data_scope: dict | None = None,
                            budget: dict | None = None, board_scope: str = "",
                            data_snapshot: dict | None = None, parent_trace_id: str = "",
                            limits: dict | None = None, input_from: dict | None = None,
                            llm_key: str = "", из_канала: str = "", вложения: list | None = None) -> dict:
    """Семейный разрез правил (§5.14 фаза 3): прогон агента семьи считает по каскаду
    «пакет ← общая правка ← правка семьи агента». Семья — у агента, не у юзера: агент
    отдела не должен считать чужие семейные правила, кем бы он ни был запущен. Все
    входы (очередь, триггеры, ручки) идут через эту точку."""
    from . import rules_store as _rs
    _fam = str(agent.get("family") or "").strip()
    # с_семьёй — синхронный contextmanager: contextvar не требует await, «async with»
    # здесь падал бы AttributeError (__aenter__)
    # Шаг 6 прав (G3): модели инициатора — каждый вызов LLM прогона сужается его allowlist, как чат и
    # шлюз LLM: `clients.chat` применяет фильтр к готовой цепи (навыки через chat_fn, арбитр,
    # семантический выбор). Прежде у прогона политики не было; гейт off — фильтра нет, всё как раньше.
    from .rights import gates as _rgates
    _g3 = await _rgates.run_models_filter(started_by_sub)
    with _rs.с_семьёй("" if _fam in ("", "*") else _fam), clients.каскад_под_фильтром(_g3):
        return await _execute_agent_run_span(
            agent, contract, started_by, started_by_sub=started_by_sub, trigger=trigger,
            use_cache=use_cache, user_context=user_context, deliver_filter=deliver_filter,
            job_id=job_id, parts_key=parts_key, data_scope=data_scope, budget=budget,
            board_scope=board_scope, data_snapshot=data_snapshot,
            parent_trace_id=parent_trace_id, limits=limits, input_from=input_from,
            llm_key=llm_key, из_канала=из_канала, вложения=вложения)


async def _execute_agent_run_span(agent: dict, contract: dict, started_by: str, *, started_by_sub: str = "",
                                  trigger: dict | None = None,
                                  use_cache: bool = True, user_context: str = "", deliver_filter: str = "",
                                  job_id: str | None = None, parts_key: str | None = None,
                                  data_scope: dict | None = None,
                                  budget: dict | None = None, board_scope: str = "",
                                  data_snapshot: dict | None = None, parent_trace_id: str = "",
                                  limits: dict | None = None, input_from: dict | None = None,
                                  llm_key: str = "", из_канала: str = "", вложения: list | None = None) -> dict:
    """Спан хода (P1-7): прогон целиком с итоговой стоимостью в рублях. Исполнение —
    `_execute_agent_run`; обёртка не меняет ни решения, ни результат."""
    from . import otel as _otel
    async with _otel.span("abop.run", **{
            "abop.run_id": str(job_id or ""),
            "abop.agent": str(agent.get("id") or ""),
            "abop.agent.name": str(agent.get("name") or ""),
            "abop.actor": str(started_by or ""),
            "abop.department": access.scope_key(family=agent.get("family")),
            "abop.trigger": str((trigger or {}).get("type") or ""),
            "abop.cache": bool(use_cache)}) as _sp:
        try:
            from . import engine_acp as _acp
            if _acp.выбран(agent):   # P1-1: сменный рантайм — прогон внешним движком (ACP-мост)
                _r = await _acp.execute(agent, contract, started_by, started_by_sub=started_by_sub,
                                        trigger=trigger, user_context=user_context, job_id=job_id,
                                        llm_key=llm_key)
            else:
                _r = await _execute_agent_run(
                agent, contract, started_by, started_by_sub=started_by_sub, trigger=trigger,
                use_cache=use_cache, user_context=user_context, deliver_filter=deliver_filter,
                job_id=job_id, parts_key=parts_key, data_scope=data_scope, budget=budget,
                board_scope=board_scope, data_snapshot=data_snapshot,
                parent_trace_id=parent_trace_id, limits=limits, input_from=input_from,
                llm_key=llm_key, из_канала=из_канала, вложения=вложения)
        except BaseException as ex:
            _sp.set_error(ex)
            raise
        try:
            _cost = (((_r or {}).get("result") or {}).get("run_metrics") or {}).get("cost") or {}
            _sp.set(**{
                "abop.cost_rub_total": float(_cost.get("rub") or 0.0),
                "abop.tokens_total": int(_cost.get("input_tokens") or 0) + int(_cost.get("output_tokens") or 0),
                "abop.saved_run_id": str(((_r or {}).get("saved") or {}).get("id") or "")})
        except Exception:  # noqa: BLE001 — атрибуты спана не важнее результата прогона
            pass
        return _r


async def _execute_agent_run(agent: dict, contract: dict, started_by: str, *, started_by_sub: str = "",
                             trigger: dict | None = None,
                             use_cache: bool = True, user_context: str = "", deliver_filter: str = "",
                             llm_key: str = "",
                             job_id: str | None = None, parts_key: str | None = None,
                             data_scope: dict | None = None,
                             budget: dict | None = None, board_scope: str = "",
                             data_snapshot: dict | None = None, parent_trace_id: str = "",
                             limits: dict | None = None, input_from: dict | None = None,
                             из_канала: str = "", вложения: list | None = None) -> dict:
    """Ядро прогона (LLM-раскладка + находки audit1c + сохранение + аудит). Переиспользуется
    POST /api/runs и планировщиком триггеров (server/triggers.py). Возвращает {saved, result}.
    Кэш результатов (multi-user): при попадании возвращает сохранённый вывод без LLM/доставки.
    `started_by_sub` — устойчивый идентификатор владельца (sub из JWT): по нему читается ЛИЧНАЯ доска.
    Имя для этого не годится — оно меняется, а доска переживает переименования. Пусто — личная доска
    не читается вовсе: без личности подставлять чью-то память нельзя."""
    _t0 = time.perf_counter()
    _trace = obs.current_trace_id()
    if job_id:
        run_queue.CURRENT_JOB.set(job_id)
    fam_key = access.scope_key(family=agent.get("family"))
    # Шаг 4 прав, G5: воркер не доверяет решению очереди — право инициатора на этого агента
    # проверяется на момент исполнения (эффект по sub; в тени — строка, в enforce — отказ).
    from .rights import gates as _rgates
    _g5 = await _rgates.run_allowed("run", started_by_sub, agent)
    if not _g5.allow:
        raise RuntimeError(f"гейт run: инициатору недоступен этот агент ({_g5.verdict.code})")
    # Динамическая автономия (шаг 8, ADR-085): подстроить hitl-флаги узлов под ИКА отдела.
    # Работает на runtime-копии графа — оригинал в реестре не трогается.
    from . import autonomy as _autonomy
    _граф_подстр, _авт_мета = await _autonomy.подстроить_граф(
        agent.get("family") or "", agent.get("graph") or {}, started_by)
    if _авт_мета.get("подстройка") != "выключена":
        agent = dict(agent, graph=_граф_подстр)
    # Прогресс прогона для UI (фаза + навыки) — через очередь, если прогон идёт заданием
    import datetime as _pdt
    _skill_nodes = [n.get("skill") or n.get("id") for n in ((agent.get("graph") or {}).get("nodes") or []) if n.get("kind") == "skill"]
    _prog: dict = {"phase": "данные", "total": len(_skill_nodes), "skills": {}, "started_at": _pdt.datetime.now(_pdt.timezone.utc).isoformat()}

    async def _push_progress(phase: str | None = None) -> None:
        if phase:
            _prog["phase"] = phase
        if job_id:
            try:
                await run_queue.set_progress(job_id, _prog)
            except Exception:  # noqa: BLE001
                pass

    async def _on_skill_progress(sid: str, state: str, **kw) -> None:
        cur = _prog["skills"].get(sid) or {}
        _prog["skills"][sid] = {**cur, "state": state, **{k: v for k, v in kw.items() if v is not None}}
        await _push_progress()
    await _push_progress("данные")
    # Какие операции карты закрывает этот прогон. Берём их у посадок агента и только когда запуск
    # пришёл от триггера: ручной запуск с холста идёт без операций, и это честный признак «вне
    # карты» — для черновиков так и должно быть (ADR-044).
    _ops_прогона = await seat_ops(agent) if trigger else []
    blocked, data_denied = await _gate_agent_data(agent, fam_key, started_by)  # ABAC на данных
    # КЭШ результатов (multi-user): тот же агент+данные+конфиг → отдаём сохранённый вывод без LLM/доставки.
    _estimate = any((n.get('skill') or n.get('title')) == 'effort-estimator'
                    for n in (agent.get('graph') or {}).get('nodes') or [])
    if вложения or _estimate:
        use_cache = False   # ни вложения, ни текущие ставки не входят в старый отпечаток
    _cache_key = None
    _used_extra = set()
    try:
        _allow_reuse = kb_grants.enabled() and not await kb_grants.extra(
            agent.get("family"), agent.get("id"))
    except Exception:
        _allow_reuse = False
    if use_cache and os.getenv("ABOP_RUN_CACHE", "1") != "0":
        try:
            # Не выдавать сохранённый результат вместо прогона с дополнительным контекстом.
            _cached = None
            if _allow_reuse:
                _cache_key = "kb-v1:" + _run_cache_key(agent)
                _cached = await run_cache_store.get(_cache_key)
        except Exception:  # noqa: BLE001 — кэш опционален
            _cache_key, _cached = None, None
        if _cached:
            result = dict(_cached)
            result["cached"] = True
            # F11: снимок входов и у кэш-попадания — кэш-ключ содержит отпечаток данных, попадание
            # означает «тот же снимок»: поле честно совпадает с живым прогоном.
            try:
                result["входы"] = _входы_прогона(agent)
                result["fingerprint"] = _data_fingerprint(agent)
            except Exception:  # noqa: BLE001
                pass
            result["trace_id"] = _trace
            result["started_by"] = started_by
            _rm = dict(result.get("run_metrics") or {})
            _cost = dict(_rm.get("cost") or {})
            _cost["cached"], _cost["rub"] = True, 0.0  # повтор из кэша — токены не тратились
            _rm["cost"] = _cost
            result["run_metrics"] = _rm
            result.pop("delivery", None)  # доставку НЕ повторяем из кэша (побочные эффекты)
            if trigger:
                result["trigger"] = {"id": trigger.get("id"), "type": (trigger.get("trig") or {}).get("type"),
                                     "title": trigger.get("title")}
            # Что прогон сказал — строками: карточка в чате и журнал показывают результат, а не
            # только счётчики находок.
            result["summary_lines"] = run_summary(result)

            result["op_ids"] = _ops_прогона
            if job_id:  # P0-5: след подбора переживает кэш-хит
                try:
                    _jp = (await run_queue.get(job_id)) or {}
                    _ex = (_jp.get("payload") or {}).get("explain")
                    if isinstance(_ex, dict):
                        result["explain"] = _ex
                except Exception:  # noqa: BLE001
                    pass
            saved = await run_store.save(result)
            _dt = time.perf_counter() - _t0
            obs.inc("abop_run_cache_total", hit="true")
            obs.observe("abop_run_seconds", _dt, family=agent.get("family") or "-")
            obs.log_event("info", "run.cache_hit", run_id=saved["id"], agent=agent.get("id"),
                          ms=round(_dt * 1000, 1))
            await audit_store.record(started_by, "agent.run", saved["id"],
                                     {"agent_id": agent.get("id"), "cached": True,
                                      "findings": (result.get("findings_summary") or {}).get("total")},
                                     severity="info")
            return {"saved": saved, "result": result}
    # Свежесть эфемерных источников: перед прогоном сами гоним рецепты почты/REST, чтобы агент читал
    # актуальные письма/вложения без ручного data_run (владелец 2026-09-24: «надо гонять рецепт»). Best-effort.
    текст_входа, встреча_из_текста = _вход_отдела(agent, user_context, input_from)
    _нуж_сущности = set() if встреча_из_текста else await _нужные_сущности(agent)
    _сводка_вл = {}
    if вложения:
        # Внешние файлы из чата: рецепты сами объявляют, какие файлы читают и откуда берут параметры
        # (`вложения` в рецепте); после загрузки пересчитываются производные и итоговые раскладки.
        try:
            from . import attachments_ingest as _att_ingest
            _сводка_вл = await _att_ingest.загрузить_вложения(
                agent, user_context=user_context, вложения=вложения, нужные_сущности=_нуж_сущности,
                автор=started_by_sub)
            obs.log_event("info", "run.attachments_ingested",
                          files=len(вложения), loaded=len(_сводка_вл.get("загружено") or []),
                          updated=_сводка_вл.get("обновлено") or [],
                          errors=_сводка_вл.get("ошибки") or [])
        except Exception as ex:  # noqa: BLE001 — загрузка вложений best-effort, прогон не валим
            obs.log_event("warn", "run.attachments_failed", error=str(ex)[:200])
    await _refresh_source_data(agent, ents=_нуж_сущности)
    await _push_progress("проверки данных")
    # Идентификатор прогона рождается ДО детерминированного расчёта: реестр находок обязан
    # связать находки с прогоном (ИКА считает слагаемые по находкам ПРОГОНОВ семьи), а расчёт
    # сверки идёт в синхронном замыкании — await там нельзя, id приносится снаружи готовым.
    _ид_прогона = await run_store.new_id(agent.get("id") or "")
    # Детерминированные находки/расследования считаем ДО прогона (истина, считает КОД) — чтобы навыки в LLM
    # их ОБЪЯСНЯЛИ (grounded), а не искали заново на сэмпле-дайджесте (иначе LLM ложно пишет «расхождений нет»).
    _skills = [n.get("skill") for n in (agent.get("graph") or {}).get("nodes", [])]
    _det_findings, _det_findings_err, _audit_scope = [], None, None
    _det_акты: list = []
    if "audit1c-checks" in _skills:
        try:
            def _checks_with_scope():
                g = ape.audit1c_build_graph()
                # Объём проверки берём из того же графа, по которому считались находки: иначе шапка
                # отчёта и его содержимое могли бы разойтись.
                scope = {"документов": len(g.get("docs") or []),
                         "справочных_элементов": len(g.get("refs") or []),
                         "связей_основание": len(g.get("edges") or []),
                         "по_типам": {k: len(v) for k, v in (g.get("by_type") or {}).items()},
                         "организаций": len(g.get("org_inns") or []),
                         "инн_с_дублями": sum(1 for v in (g.get("ctr_by_inn") or {}).values() if len(v) > 1)}
                # Сверка, а не голый список находок: она умеет сказать, ЧЬИ данные посчитаны,
                # какой способ устранения объявлен и чего не хватило (ADR-069, ADR-070). Пустой
                # ответ без этих слов читается как «у вас всё чисто», а это другое утверждение.
                # Кого считаем. Сильнее всего — КЛИЕНТ из реестра: карточка прямо говорит
                # организацию, границу расчёта и устройство учёта, и один агент обслуживает
                # хоть четыреста компаний. Приходит он тем же «предметом работы», что и прочие
                # уточнения запуска (`scope`). Привязка «агент → организация» остаётся для
                # установок, где реестра клиентов ещё нет.
                клиент_прогона = str((data_scope or {}).get("клиент") or "").strip()
                сверка = ape.audit1c_сверка(g, предмет=str(agent.get("id") or ""),
                                            клиент=клиент_прогона)
                контроль = сверка.get("контроль") or {}
                находки = сверка.get("находки") or []
                # Объём берём из контроля: он посчитан после фильтров, а объём графа — по всем
                # данным установки, включая другого клиента.
                if контроль.get("документов"):
                    scope["документов"] = контроль["документов"]
                if контроль.get("справочных_элементов"):
                    scope["справочных_элементов"] = контроль["справочных_элементов"]
                scope.update({"организация": контроль.get("организация") or "",
                              "клиент": контроль.get("клиент") or "",
                              "схема_учёта": контроль.get("схема_учёта") or "",
                              "граница_расчёта": контроль.get("система") or "",
                              "период": контроль.get("период") or "",
                              "правил_применено": контроль.get("правил_применено") or 0,
                              # Конверт правил прогона: какими наборами и версиями считали.
                              # «Правил применено: 12» не отвечает, ЧЬИ это 12 — а вердикт
                              # обязан объясняться по действовавшим версиям, не по памяти.
                              "правила_конверт": контроль.get("наборы") or [],
                              "способ_не_объявлен": контроль.get("без_способа") or 0,
                              "вариантов_на_выбор": контроль.get("вариантов_на_выбор") or 0,
                              "заметки": сверка.get("заметки") or []})
                орг = str(контроль.get("организация_ид") or "")
                # Акты сверки: та же организация, тот же реестр, тот же документ. Отдельной
                # функцией — чтобы пустой ответ умел сказать «акт есть, таблицу разобрать было
                # нечем» и «сальдо сверять не с чем».
                акты = ape.акты_сверки(орг)
                к_актов = акты.get("контроль") or {}
                scope.update({"актов_сверки": к_актов.get("актов") or 0,
                              "строк_актов": к_актов.get("строк") or 0,
                              "сошлось_в_актах": к_актов.get("сошлось") or 0,
                              "расхождений_в_актах": к_актов.get("расхождений") or 0})
                заметки_актов = акты.get("заметки") or []
                if заметки_актов:
                    scope["заметки"] = list(scope.get("заметки") or []) + заметки_актов
                # Противоречия первички (дубль, один номер у двух поставщиков, документ уже
                # проведён в 1С) — в тот же реестр и тем же вызовом: отдельный вызов закрыл бы
                # находки учёта «по отсутствию».
                первичка = ape.проверки_первички(орг)
                к_первички = первичка.get("контроль") or {}
                scope.update({"документов_первички": к_первички.get("документов") or 0,
                              "противоречий_первички": к_первички.get("находок") or 0})
                if к_первички.get("почему_пусто"):
                    scope["заметки"] = list(scope.get("заметки") or []) + [
                        "первичка: " + str(к_первички["почему_пусто"])]
                # Банковские выписки (F06): тот же реестр и тот же вызов — сверка с первичкой
                # и акта закрывают друг друга «по отсутствию», и банк не исключение.
                банк = ape.проверки_банка(орг)
                к_банка = банк.get("контроль") or {}
                scope.update({"выписок_банка": к_банка.get("выписок") or 0,
                              "движений_выписок": к_банка.get("строк_выписок") or 0,
                              "находок_банка": к_банка.get("находок") or 0,
                              "нельзя_проверить": к_банка.get("нельзя_проверить") or 0})
                if к_банка.get("почему_пусто"):
                    scope["заметки"] = list(scope.get("заметки") or []) + [
                        "банк: " + str(к_банка["почему_пусто"])]
                # Пары юрлиц группы (F21): зеркальные документы/платежи из одного дампа —
                # тем же реестром и тем же вызовом, что банк и первичка.
                пары = ape.проверки_пар_юрлиц(орг)
                к_пар = пары.get("контроль") or {}
                scope.update({"пар_юрлиц": к_пар.get("пар") or 0,
                              "строк_в_парах": к_пар.get("строк_в_парах") or 0,
                              "зеркальных_расхождений": к_пар.get("находок") or 0})
                if к_пар.get("почему_пусто"):
                    scope["заметки"] = list(scope.get("заметки") or []) + [
                        "пары юрлиц: " + str(к_пар["почему_пусто"])]
                # F10: честные отказы выносятся наверх — заявки «запрос материала» создаёт
                # асинхронная часть (стор HITL живёт в async, а замыкание крутится в потоке).
                отказы = [н for н in list(банк.get("находки") or []) + list(первичка.get("находки") or [])
                          if str(н.get("вид") or "") == "нельзя_проверить"]
                _сверка_в_реестр(находки, организация=орг,
                                 ещё=(акты.get("находки") or []) + (первичка.get("находки") or [])
                                 + (банк.get("находки") or []) + (пары.get("находки") or []),
                                 прогон=_ид_прогона, агент=agent.get("id") or "",
                                 отдел=agent.get("family") or "",
                                 вход=_data_fingerprint({} if встреча_из_текста else agent))
                # Строки актов ВОЗВРАЩАЕМ, а не пишем в `result`: он создаётся позже, и запись в
                # него отсюда валила весь расчёт находок с NameError. Прогон при этом считался
                # успешным, а отчёт уходил без единой посчитанной находки — только с прозой
                # модели. Поймано первым сквозным прогоном через очередь, а не тестом: ошибка
                # сидела в замыкании и на вызовах по отдельности не воспроизводилась.
                return находки, scope, (акты.get("строки") or []), отказы
            _det_findings, _audit_scope, _det_акты, _отказы = await _asyncio.to_thread(_checks_with_scope)
            # F10: отказ «нельзя проверить» — не тишина, а заявка запроса материала: нехватка
            # становится работой человека. Клиент — из scope той же сверки (чей счёт считали).
            _материал = await _material_requests(
                _отказы, агент=str(agent.get("id") or ""), семья=str(agent.get("family") or ""),
                клиент=str(_audit_scope.get("клиент") or _audit_scope.get("организация") or ""),
                прогон=str(_ид_прогона))
            if _материал:
                _audit_scope["запросов_материала"] = len(_материал)
        except Exception as ex:  # noqa: BLE001
            _det_findings_err = f"{type(ex).__name__}: {ex}"
    _det_invs, _det_invs_err = [], None
    if "invest1c-trace" in _skills:
        try:
            _det_invs = await _asyncio.to_thread(ape.audit1c_trace_chains)
        except Exception as ex:  # noqa: BLE001
            _det_invs_err = f"{type(ex).__name__}: {ex}"
    _ctx = _findings_context_text(_det_findings, _det_invs) or None
    # Schema-driven: карта навык→кастомная JSON Schema (если навык ссылается на schema_template_id).
    # ЛЛМ раскладывает данные строго по схеме из БД. Пусто → рантайм использует дефолтную схему находок.
    _skill_schemas: dict = {}
    try:
        _ov = await skill_store.all()
        for _sid in set(s for s in _skills if s):
            # явная привязка из UI приоритетна, но «findings» (общий дефолт) не перебивает подробный шаблон навыка
            _explicit = ((_ov.get(_sid) or {}).get("patch") or {}).get("schema_template_id") or ""
            _stid = _explicit if (_explicit and _explicit != "findings") else _sid
            _tpl = await schema_store.get(_stid) or (await schema_store.get(_explicit) if _explicit else None)
            if _tpl and (_tpl.get("json_schema") or {}).get("properties"):
                _instr = skill_templates.strip_markers(_tpl.get("instruction") or "")
                _skill_schemas[_sid] = {"response_format": schema_store.response_format(_tpl),
                                        "instruction": _instr + "\n\nПОЛЯ СХЕМЫ (что класть):\n" + skill_templates.describe_for_prompt(_tpl),
                                        "max_tokens": skill_templates.max_tokens_of(_tpl),
                                        # шаги инструментов навыка: пусто — берётся значение среды
                                        "tool_steps": _tpl.get("tool_steps"),
                                        "delivery": _tpl.get("delivery") or None, "template_id": _tpl.get("id"),
                                        # контракт: вход из предыдущих навыков и объявленный выход —
                                        # по ним рантайм передаёт результат по волнам графа
                                        "inputs": _tpl.get("inputs") or {}, "produces": _tpl.get("produces") or {},
                                        # шаблон извлечения конкретнее дефолта формата из кода (письмо/БФТ помечены
                                        # «документ»), но НЕ перебивает явный выбор «рассуждения» в UI навыка
                                        "force_struct": ((_ov.get(_sid) or {}).get("patch") or {}).get("output") != "freeform"}
        obs.log_event("info", "skill_schemas.bound", count=len(_skill_schemas), skills=sorted(_skill_schemas))
    except Exception as _ex:  # noqa: BLE001 — схемы опциональны, не валим прогон, но НЕ молча
        obs.log_event("warning", "skill_schemas.bind_failed", error=f"{type(_ex).__name__}: {str(_ex)[:200]}")
        _skill_schemas = {}
    await _push_progress("навыки")
    # Лимиты прогона: настройка среды, поверх неё — разовое переопределение при запуске. Без слияния
    # здесь настройка из интерфейса не действовала бы ни на один прогон, кроме ручного вызова.
    _saved_limits = (await admin_store.all()).get("runLimits") or {}
    _limits = dict(_saved_limits if isinstance(_saved_limits, dict) else {})
    _limits.update({k: v for k, v in (limits or {}).items() if v not in (None, "")})
    # Общая память ветвей одного запроса. Область — группа заданий: ветвь видит выводы соседей, которые
    # успели записаться раньше. Без области доска своя и живёт только этот прогон, как было до этого.
    _board = await blackboard.board_of(board_scope) if board_scope else blackboard.Board(_trace)
    # Навык-арбитр зовём только там, где правило не различает варианты (см. arbiter.DEFAULT_ORDER).
    async def _arbiter_ask(task: str) -> dict:
        return await clients.chat(messages=[
            {"role": "system", "content": "Ты арбитр расхождений между ветвями прогона ABOP. Выбери НОМЕР "
             "варианта, подтверждённого данными, и объясни одной фразой. Новых значений не придумывай. "
             "Ответ строго JSON: {\"вариант\": N, \"обоснование\": \"...\"}."},
            {"role": "user", "content": task}], max_tokens=300)

    # Что агент получил на вход от предыдущего шага — часть провенанса, наравне со снимком
    # данных: иначе «на основании чего он так решил» отвечается только логом, который
    # живёт недолго.
    _recv = _input_received(текст_входа, input_from)
    # Долгие области доски — личная память человека и память отдела. Права решаются ЗДЕСЬ: рантайм не
    # знает ни JWT, ни семей, и выдумывать их ему нельзя. Читаем только то, что навыки объявили: если
    # ни один не просил долгую доску, в базу не ходим вовсе.
    _long_boards: dict = {}
    try:
        _wants = set()
        for _n in ((agent.get("graph") or {}).get("nodes") or []):
            if _n.get("kind") != "skill":
                continue
            _tpl = (_skill_schemas or {}).get(_n.get("skill")) or {}
            _wants |= set(blackboard.board_keys_scoped(_tpl.get("inputs")).keys())
        _wants.discard("run")
        if "user" in _wants and started_by_sub:
            _long_boards["user"] = await blackboard.load(blackboard.user_scope(started_by_sub))
        if "family" in _wants and agent.get("family"):
            _long_boards["family"] = await blackboard.load(blackboard.family_scope(str(agent.get("family"))))
    except Exception as _ex:  # noqa: BLE001 — доска усиление, а не условие работы прогона
        obs.log_event("warning", "board.long.read_failed", error=str(_ex)[:200])

    # Документы по ссылке: то, на чём агент должен стоять вместо общих знаний. Ссылку человек даёт
    # прямо в задаче («оцени идею по регламенту http://…»), читает её СЕРВЕР — у рантайма нет сети, и
    # давать её ему незачем. Что прочитано, попадает в прогон помеченным блоком вместе с
    # происхождением, а что не прочитано — честной строкой: молча проглоченная ссылка хуже отказа,
    # человек будет думать, что документ учтён.
    _docs: list = []
    if текст_входа:
        _urls = doclink.links_in(текст_входа)
        if _urls:
            try:
                _allow = doclink.trusted_hosts(await systems_store.all())
            except Exception:  # noqa: BLE001 — реестр недоступен: читаем только публичные адреса
                _allow = doclink.trusted_hosts([])
            for _u in _urls:
                _d = await _asyncio.to_thread(doclink.fetch, _u, _allow)
                _docs.append(_d)
                obs.log_event("info" if _d.get("ok") else "warning", "run.doclink",
                              url=_u[:120], ok=bool(_d.get("ok")), chars=_d.get("chars") or 0,
                              error=str(_d.get("error") or "")[:120])
            _block = doclink.block(_docs)
            if _block:
                user_context = _block + user_context
            _bad = [d for d in _docs if not d.get("ok")]
            if _bad:
                user_context = (user_context + "\n\n=== ССЫЛКИ, КОТОРЫЕ ПРОЧИТАТЬ НЕ УДАЛОСЬ ===\n"
                                + "\n".join(f"{d.get('url')} — {d.get('error')}" for d in _bad)
                                + "\nНе ссылайся на их содержимое и скажи, что документ не прочитан.\n")

    # Готовые части прогона: что навык уже отдал, при повторной попытке не считаем заново. Длинная
    # цепочка не укладывалась в таймаут попытки (600 с), и работа терялась ЦЕЛИКОМ — вместе с уже
    # отработавшими навыками и оплаченными токенами. Кэш живёт ровно столько, сколько идёт прогон,
    # и гасится после сведения отчёта: это не долгая память (для неё доска), а страховка попытки.
    _parts = None
    _resume_metrics = None
    # Ключ частей — задание, а у шага цепочки — задание+шаг: параллельные ветви одной цепочки
    # делят job_id, и без разделения ветви затирали бы части друг друга (одинаковый навык,
    # разные входы), а завершение любой ветви гасило бы кэш соседних ещё работающих.
    _pk = (parts_key or job_id) if _allow_reuse and not _estimate else None
    if _pk:
        _rev = run_parts_store.rev_of(agent)
        try:
            _done = await run_parts_store.load(_pk, rev=_rev)
        except Exception as _ex:  # noqa: BLE001 — кэш ускоряет, но не является условием работы
            obs.log_event("warning", "run.parts.read_failed", error=str(_ex)[:200])
            _done = {}
        _причины: list[str] = []
        if _done and job_id:
            # FR-11: возобновлять можно только по eligibility. Своя текущая попытка
            # исключается — она и есть продолжение; чужая работа (HITL, живые братья,
            # незакрытый Dispatch) — повод не продолжать, а начать честно заново.
            try:
                from . import resume_store as _rs
                _ok = await _rs.eligible(job_id, except_dispatch=run_queue.CURRENT_DISPATCH.get() or "")
                if not _ok["можно"]:
                    _причины = list(_ok["почему"])
                    obs.log_event("info", "run.parts.held", job_id=job_id,
                                  why="; ".join(_причины)[:200])
                    _done = {}
            except Exception as _ex:  # noqa: BLE001 — проверка не должна ронять прогон
                obs.log_event("warning", "run.parts.eligibility_failed", error=str(_ex)[:200])
        if _done:
            obs.log_event("info", "run.parts.resume", job_id=_pk, parts=len(_done))
            # FR-11 (ADR-096): факт и экономия — в RunMetrics карточки, словами о деградации.
            # Пишем в отложенный словарь: он уйдёт в result["run_metrics"] после прогона.
            try:
                from . import resume_store as _rs
                _resume_row = await _rs.взять(_pk)
                _resume_metrics = _rs.метрики_возобновления(_resume_row, len(_done))
                if _resume_row:
                    await _rs.отметить_использование(_pk)
            except Exception:  # noqa: BLE001 — метрики не роняют прогон
                _resume_metrics = None
        elif _причины:
            # Готовые части были, но продолжать нельзя — в карточке это видно причиной.
            try:
                from . import resume_store as _rs
                _resume_metrics = _rs.метрики_возобновления(None, 0, причины=_причины)
            except Exception:  # noqa: BLE001
                _resume_metrics = None
        else:
            _resume_metrics = None

        async def _save_part(skill: str, res: dict) -> None:
            if not _used_extra:
                await run_parts_store.save(_pk, skill, res, rev=_rev)

        _parts = {"done": _done, "save": _save_part}

    # Каскад маршрута прогонов (§5.6): None = профили. Ошибка чтения не роняет прогон —
    # маршрут среды не должен превращаться в причину отказа задачи.
    try:
        from . import model_pools as _mp_route
        _каскад_маршрута = await _mp_route.каскад_маршрута_прогонов()
    except Exception as _ex:  # noqa: BLE001
        obs.log_event("warning", "llm.run_route_read_failed", error=f"{type(_ex).__name__}: {str(_ex)[:160]}")
        _каскад_маршрута = None

    # «Прогоны через пул» (§5.6, 11.12 — «полный пункт 2»): каскад берём ОДИН раз на
    # прогон — ротация «по кругу» распределяет прогоны между членами, а не скачет
    # посреди цепочки (участник не меняется внутри ответа, FR-12). Ровно тот же
    # порядок, что у внешнего эндпоинта: model_pools.каскад_пула — одно место.
    # Дефолт — None: профили, как было; перевод — осознанная ручка PUT /api/llm/runs-route.
    async def _chat_прогон(*args, **kwargs):
        if _каскад_маршрута and not kwargs.get("cascade") and not kwargs.get("model"):
            kwargs = {**kwargs, "cascade": list(_каскад_маршрута)}
        return await clients.chat(*args, **kwargs)

    # F11: снимок входов прогона — набор версий сущностей, по которым судили. Идёт в
    # результат: «почему вывод другой» решается сравнением снимков, а не памятью.
    try:
        _снимок_входов = {} if встреча_из_текста else _входы_прогона(agent)
    except Exception:  # noqa: BLE001 — снимок не должен ронять прогон
        _снимок_входов = {}
    _skill_records: list[dict] = []

    async def _record_sink(res):
        """Расчёты волны — в сущности отдела (pm_assessment): их читает навык следующей волны."""
        _skill_records.extend(await skill_records.sink(
            res, contract=contract, actor=started_by,
            trace_id=(obs.current_trace_id() if hasattr(obs, "current_trace_id") else "") or ""))

    result = await runner.run_live(agent, contract, ape.skill_safety,
                                   data_query=ape.data_query,
                                   skill_sources=(lambda sid: []) if встреча_из_текста else ape.skill_datasources_resolved,
                                   meeting_notes=встреча_из_текста,
                                   load_body=ape.load_skill_body,
                                   chat_fn=_chat_прогон, blocked_entities=blocked, data_scope=data_scope,
                                   budget=budget,
                                   knowledge_fn=_agent_knowledge_fn(agent, started_by, _used_extra),
                                   personal_fn=_personal_fn(started_by_sub, _skill_schemas),
                                   skill_schemas=_skill_schemas,
                                   findings_context=_ctx, user_context=user_context,
                                   should_cancel=(lambda: run_queue.cancel_requested(job_id)) if job_id else None,
                                   tool_loop=skill_tools.tool_loop, actor=started_by,
                                   trace_id=(obs.current_trace_id() if hasattr(obs, "current_trace_id") else "") or "",
                                   on_progress=_on_skill_progress,
                                   board=_board, data_snapshot=data_snapshot, arbiter_ask=_arbiter_ask,
                                   limits=_limits or None, long_boards=_long_boards or None,
                                   parts=_parts, record_sink=_record_sink)
    if _skill_records:
        result["skill_records"] = _skill_records      # что и почему записано в Data Plane
    # F11: снимок входов в результате — {сущность: сигнатура версии}; отпечаток тот же, что
    # инвалидирует кэш, так что числа прогона и снимок согласны всегда.
    result["входы"] = _снимок_входов
    result["fingerprint"] = _data_fingerprint({} if встреча_из_текста else agent)
    if встреча_из_текста:
        result.setdefault("run_metrics", {})["meeting_notes"] = True
    if _resume_metrics and job_id:
        # FR-11: экономия возобновления видна в карточке прогона (RunMetrics.resume)
        result.setdefault("run_metrics", {})["resume"] = _resume_metrics["resume"]
    # Семья прогона — в результат: реестр находок пишет её в запись («отдел»), чтобы «мой
    # отдел» в «Решениях» не выводил принадлежность задним числом через прогон (02.12: слеп
    # на девять десятых реестра).
    result.setdefault("family", agent.get("family") or "")
    if _recv:
        result["input_received"] = _recv
    if _docs:
        result.setdefault("run_metrics", {})["documents"] = [
            {"url": d.get("url"), "ok": bool(d.get("ok")), "kind": d.get("kind") or "",
             "chars": int(d.get("chars") or 0), "error": str(d.get("error") or "")[:160]}
            for d in _docs]
    # Отчёт сведён — части больше ничего не значат. Инвалидация сразу, а не по сроку: иначе кэш
    # притворяется памятью и однажды подсунет вчерашний результат на свежий запуск.
    if _pk:
        try:
            await run_parts_store.drop(_pk)
        except Exception as _ex:  # noqa: BLE001
            obs.log_event("warning", "run.parts.drop_failed", error=str(_ex)[:200])
    # Выводы ветви выкладываем в общую область, чтобы следующие ветви и сводка их увидели. Сбой записи
    # прогон не валит: доска — усиление, а не условие работы.
    if board_scope:
        try:
            await blackboard.save(board_scope, result.get("board_entries") or [])
        except Exception as _bex:  # noqa: BLE001
            obs.log_event("warning", "board.save_failed", scope=board_scope,
                          error=f"{type(_bex).__name__}: {str(_bex)[:200]}")
    await _push_progress("доставка и отчёт")
    # ОДДС: суммы, исключения и расшифровка — из данных раскладки (модель их только пересказывает)
    if вложения and "oddc-build" in _skills and not any(
            z.get("рецепт") == "oddc_form_report" and z.get("записей") for z in _сводка_вл.get("загружено", [])):
        причины = _сводка_вл.get("ограничения", [])
        raise ValueError("ОДДС: нет раскладки текущей загрузки; проверьте период, карточку и рецепты. " + " ".join(причины))
    if "oddc-build" in _skills and not any(
            f.get("skill") == "oddc-build" and isinstance(f.get("structured"), dict)
            for f in (result.get("findings") or []) if isinstance(f, dict)):
        result.setdefault("verdict", {})["ok"] = False
    _оддс_подменить(result, _сводка_вл.get("пакет_оддс", ""), _сводка_вл.get("ограничения", []))
    # График: смещение, резервы и критический путь — из расчёта; модели остаётся объяснение
    _план_подменить(result)
    # Портфель: свод по проектам — оттуда же, иначе портфельная цифра разойдётся с проектной
    _портфель_подменить(result)
    _поток_подменить(result)
    # Сверка 1С: способ устранения с основанием и версией учётной политики — в документ строками
    # расчёта. Подстановка стоит ДО сборки выходов навыков: раздел должен попасть в тот же
    # структурированный ответ, из которого бланк собирает документ.
    _сверка_подменить(result, _det_findings,
                      (_audit_scope or {}).get("заметки") or (),
                      _det_акты, _audit_scope or {})
    # Структурированные ответы навыков (по шаблонам) — отдельно: ниже findings подменяются детерминированными
    # Выходы навыков: берём КАЖДЫЙ, а не только отдавший строгий JSON. Прежде условие было
    # «structured — словарь», и навык, пишущий прозой (разбор идеи, адвокат дьявола, ревью
    # спецификации) выпадал из выходов целиком: прогон на шесть навыков оставлял в отчёте ноль
    # разделов, и документ выглядел пустым при 85 тысячах потраченных токенов. Текст кладём
    # обрезанным: он нужен отчёту как материал раздела, а не как второй экземпляр прогона.
    result["skill_outputs"] = [
        {"skill": f.get("skill"), "structured": f.get("structured") if isinstance(f.get("structured"), dict) else None,
         "text": str(f.get("text") or "")[:6000],
         "sources": f.get("sources") or {},
         "model": f.get("model"), "template_id": f.get("template_id") or "",
         "sources_mode": f.get("sources_mode") or "", "schema_miss": f.get("schema_miss") or []}
        for f in (result.get("findings") or [])
        if isinstance(f, dict) and f.get("skill")
        and (isinstance(f.get("structured"), dict) or str(f.get("text") or "").strip())]
    # Петля прогон→канва: прикрепляем детерминированные находки (истина, не LLM).
    if "audit1c-checks" in _skills:
        if _det_findings_err:
            result["findings"] = []
            result["findings_error"] = _det_findings_err
        else:
            result["findings"] = _det_findings
            result["findings_summary"] = {
                "total": len(_det_findings),
                "by_class": {c: sum(1 for f in _det_findings if f.get("класс") == c) for c in ("A", "B", "C", "D")},
            }
            if _audit_scope:
                result["audit_scope"] = _audit_scope
    # Демо-сценарий №2 «расследование от симптома»: цепочки реализация→взаиморасчёты→НДС.
    if "invest1c-trace" in _skills:
        if _det_invs_err:
            result["investigations"] = []
            result["investigations_error"] = _det_invs_err
        else:
            _invs = _det_invs
            result["investigations"] = _invs
            result["investigations_summary"] = {
                "total": len(_invs),
                "broken": sum(1 for i in _invs
                              if any(not l.get("есть") for l in i.get("цепочка", []))),
                "by_sev": {s: sum(1 for i in _invs if i.get("серьёзность") == s)
                           for s in ("высокая", "средняя")},
            }
    # Обогащение находок НОРМАМИ из корпуса семьи (sLAVA): запрос ПО ТЕКСТУ находки (специфичный →
    # sLAVA-retrieval срабатывает, в отличие от generic per-skill). Так объяснение получает реальную норму.
    kfn = _agent_knowledge_fn(agent, started_by, _used_extra)
    if kfn and isinstance(result.get("findings"), list):
        enriched = 0
        for f in result["findings"][:10]:
            if not isinstance(f, dict):
                continue
            q = " ".join(str(f.get(k) or "") for k in ("проверка", "описание")).strip()
            if not q:
                continue
            try:
                norms = await kfn("audit1c-explain", [], q)
            except Exception:  # noqa: BLE001
                norms = []
            if norms:
                f["нормы_rag"] = norms[:2]
                enriched += 1
        # обогащаем нормами и цепочки-расследования (по тексту симптома + проверки)
        for inv in (result.get("investigations") or [])[:10]:
            if not isinstance(inv, dict):
                continue
            q = " ".join(str(inv.get(k) or "") for k in ("симптом", "проверка")).strip()
            if not q:
                continue
            try:
                norms = await kfn("invest1c-verdict", [], q)
            except Exception:  # noqa: BLE001
                norms = []
            if norms:
                inv["нормы_rag"] = norms[:2]
                enriched += 1
        result["norms_enriched"] = enriched
    # Идентификатор прогона выдаём ДО доставки: заявка на подтверждение рождается здесь, и без
    # ссылки на прогон её потом не с чем связать — ни в очереди, ни в журнале. Если id уже
    # рожден для реестра находок — тот же, не второй.
    if not result.get("run_id"):
        result["run_id"] = _ид_прогона or await run_store.new_id(agent.get("id") or "")
    result["id"] = result["run_id"]
    # Проброс OUT-узла в реальную доставку (почта/BookStack/PDF) — dry_run по умолчанию.
    # Клиент прогона едет с заявками очереди: оператор сотни компаний фильтрует свои (F12).
    клиент_доставки = str((data_scope or {}).get("клиент") or "").strip()
    try:
        await _deliver_out_nodes(agent, result, started_by, deliver_filter=deliver_filter,
                                 из_канала=из_канала, клиент=клиент_доставки)
    except Exception as ex:  # noqa: BLE001 — доставка опциональна, прогон не падает
        result["delivery_error"] = f"{type(ex).__name__}: {ex}"
    try:
        await _deliver_templates(agent, result, started_by, _skill_schemas,
                                 deliver_filter=deliver_filter, клиент=клиент_доставки)
    except Exception as ex:  # noqa: BLE001
        result["delivery_error"] = (result.get("delivery_error") or "") + f" templates: {type(ex).__name__}: {ex}"
    result["started_by"] = started_by
    # Только факты из адаптера текущего пакета, никогда из ответа модели.
    result.pop("oddc_questions", None)
    if started_by_sub and _сводка_вл.get("oddc_questions") and "oddc-build" in _skills:
        result["started_by_sub"] = started_by_sub
        result["oddc_questions"] = _сводка_вл["oddc_questions"]
    # Отдел прогона — факт о прогоне, а не вывод из текущей карточки агента: агента могут перевести
    # в другую семью, и прошлые прогоны «переехали» бы вместе с ним (ADR-065).
    result["family"] = agent.get("family") or ""
    # Автономия прогона (Д1): уровень подстройки HITL и её причина видны в результате —
    # «почему базовая при ИКА 95» (неполное покрытие) не должна быть тайной методолога.
    if _авт_мета.get("подстройка") not in (None, "выключена"):
        result["автономия"] = _авт_мета
    # Least-privilege манифест агента (ABAC): какие системы реестра доступны его семье, Qdrant-тенант,
    # и какие сущности закрыты на пути данных (система вне scope).
    try:
        result["access"] = await access.manifest(fam_key)
        if data_denied:
            result["access"]["data_denied"] = data_denied
    except Exception as ex:  # noqa: BLE001 — манифест опционален, но НЕ молча: фиксируем
        result["manifest_error"] = f"{type(ex).__name__}: {ex}"
    if trigger:  # прогон запущен триггером — фиксируем происхождение (наблюдаемость цепочек)
        result["trigger"] = {"id": trigger.get("id"), "type": (trigger.get("trig") or {}).get("type"),
                             "title": trigger.get("title")}
    # P0-5: след подбора ехал с заданием — сохраняем в прогоне, чтобы объяснение не
    # зависело от того, жива ли ещё запись очереди.
    if job_id and "explain" not in result:
        try:
            _jp = (await run_queue.get(job_id)) or {}
            _ex = (_jp.get("payload") or {}).get("explain")
            if isinstance(_ex, dict):
                result["explain"] = _ex
        except Exception:  # noqa: BLE001 — объяснение опционально, прогон из-за него не падает
            pass
    # Observability: сквозной trace_id + тайминг + мягкие ошибки прогона (НЕ падаем молча — см. ниже).
    result["trace_id"] = _trace
    _dur = time.perf_counter() - _t0
    result.setdefault("run_metrics", {}).setdefault("timings", {})["total_ms"] = round(_dur * 1000, 1)
    # АУДИТ-ТРАССА: как модель рассуждала и ОТКУДА взяла данные — по каждому навыку: сущности →
    # происхождение (рецепт/источник/сколько записей/свежесть) + модель/токены/тайминг. Для аудитора.
    try:
        result["trace"] = _build_run_trace(agent, result)
    except Exception as ex:  # noqa: BLE001 — трасса опциональна
        result["trace_error"] = f"{type(ex).__name__}: {ex}"
    _soft = _collect_soft_errors(result)  # опциональные шаги, что отвалились (доставка/находки/нормы/…)
    if _soft:
        result["soft_errors"] = _soft
    # Доска прогона лежит в своём хранилище, а не в теле прогона: значения выводов повторяют
    # skill_outputs, и хранить их дважды — это просто вдвое больший прогон в базе.
    if parent_trace_id:
        # Ветвь веера — это дочерний прогон общего запроса. Без ссылки на родителя её трасса висит
        # сама по себе, и собрать картину «один запрос → двадцать ветвей» нечем.
        result.setdefault("run_metrics", {})["parent_trace_id"] = parent_trace_id
        obs.log_event("info", "run.child", parent_trace=parent_trace_id, trace=_trace,
                      agent=agent.get("id"), group=board_scope or "")
    # Что СКАЗАЛ прогон — строками для карточки в чате. Строилось это только на попадании в кэш, а
    # на обычном прогоне поле не заполнялось вовсе: человек видел «находок 7» и ни одной строки о
    # том, что именно нашли, хотя каждый навык отдал по 3–6 тысяч знаков. Найдено стресс-тестом 05.10.
    result["summary_lines"] = run_summary(result)
    # Итог в числах с происхождением — одной функцией на все поверхности (ADR-064). Считается
    # здесь, а не в панелях: карточка прогона в чате однажды уже разошлась с карточкой в журнале,
    # и разошлась молча.
    result["итог"] = run_card.итог_в_числах(result)
    _entries = result.pop("board_entries", None) or []
    result["op_ids"] = _ops_прогона
    saved = await run_store.save(result)
    # §5.7: траты вирт-ключа пишем ПОСЛЕ сохранения прогона и только на свежем прогоне —
    # кэш-хит выше сохраняет копию со СТАРОЙ ценой, второй раз списывать её нельзя (двойной
    # учёт). Журнал трат не важнее результата: сбой списывания не роняет прогон.
    if llm_key:
        try:
            from . import llm_keys as _lk
            _руб = float(((result.get("run_metrics") or {}).get("cost") or {}).get("rub") or 0.0)
            await _lk.списать(llm_key, _руб, str(saved["id"]))
            await _lk.отметить_использование(llm_key)
        except Exception as _kex:  # noqa: BLE001 — атрибуция не важнее прогона
            obs.log_event("warning", "llm.key.charge_failed", run=str(saved["id"]), key=llm_key,
                          error=f"{type(_kex).__name__}: {str(_kex)[:200]}")
    # личный учёт расхода (15.12, статистика дней в ЛК): агентное событие по started_by_sub.
    # Кэш-хит выше возвращается раньше — второй раз не списываем (та же политика, что у вирт-ключей).
    if started_by_sub:
        try:
            from . import usage_store as _us
            _c = (result.get("run_metrics") or {}).get("cost") or {}
            await _us.record(started_by_sub, "agents", str(saved.get("agent_id") or ""),
                             int(_c.get("input_tokens") or 0), int(_c.get("output_tokens") or 0),
                             float(_c.get("rub") or 0.0))
        except Exception as _uex:  # noqa: BLE001 — учёт не важнее прогона
            obs.log_event("warning", "usage.record_failed", run=str(saved["id"]),
                          error=f"{type(_uex).__name__}: {str(_uex)[:200]}")
    if _entries:
        try:
            await blackboard.save("run-" + str(saved["id"]), _entries)
        except Exception as _bex:  # noqa: BLE001 — доска усиление, прогон из-за неё не падает
            obs.log_event("warning", "board.save_failed", run=saved["id"],
                          error=f"{type(_bex).__name__}: {str(_bex)[:200]}")
    _v = result.get("verdict") or {}
    await audit_store.record(started_by, "agent.run", saved["id"],
                             {"agent_id": agent.get("id"), "verdict_ok": bool(_v.get("ok")),
                              "autonomy_used": _v.get("autonomy_used"),
                              "findings": (result.get("findings_summary") or {}).get("total"),
                              "soft_errors": len(_soft), "trigger": (trigger or {}).get("id")},
                             severity=("warn" if (_soft or not _v.get("ok")) else "info"))
    # метрики прогона
    _fam = agent.get("family") or "-"
    obs.inc("abop_runs_total", family=_fam, ok=str(bool(_v.get("ok"))).lower())
    obs.observe("abop_run_seconds", _dur, family=_fam)
    _ft = (result.get("findings_summary") or {}).get("total")
    if _ft:
        obs.inc("abop_findings_total", val=float(_ft))
    # Авто-память отдела: итоги удачного прогона сами ложатся на блекборд — без кнопки
    # «вынести на доску», которую человек забывает нажать (репорт 02.12). Кэш-хиты
    # возвращаются раньше и сюда не доходят — факт не дублируется. Отказ доски —
    # предупреждение, прогон из-за памяти не падает.
    try:
        _авто = await авто_память_прогона(saved, result, agent)
        if _авто:
            obs.inc("abop_board_autofacts_total", val=float(len(_авто)), family=_fam)
    except Exception as _aex:  # noqa: BLE001 — память — усиление, не часть результата
        obs.log_event("warning", "board.autofact_failed", run=str(saved.get("id")),
                      error=f"{type(_aex).__name__}: {str(_aex)[:200]}")
    _cost = ((result.get("run_metrics") or {}).get("cost") or {}).get("rub") or 0
    if _cost:
        obs.inc("abop_run_cost_rub_total", val=float(_cost))
    for _d in result.get("delivery") or []:
        obs.inc("abop_deliveries_total", channel=_d.get("channel") or "-", mode=_d.get("mode") or "-")
    if _soft:
        obs.inc("abop_run_soft_errors_total", val=float(len(_soft)))
    # Расхождения между ветвями — показатель качества данных, а не прогона: их рост означает, что
    # источники разъехались. Без экспорта наружу это видно только тому, кто открыл конкретный прогон.
    _arb = (result.get("run_metrics") or {}).get("arbitration") or {}
    if _arb.get("total"):
        obs.inc("abop_arbitration_total", val=float(_arb["total"]), family=_fam)
        if _arb.get("needs_human"):
            obs.inc("abop_arbitration_human_total", val=float(_arb["needs_human"]), family=_fam)
    _brd = (result.get("run_metrics") or {}).get("board") or {}
    if _brd.get("entries"):
        obs.gauge("abop_board_entries", float(_brd["entries"]), family=_fam)
    obs.log_event("warn" if _soft else "info", "agent.run.done", run_id=saved["id"],
                  agent=agent.get("id"), family=_fam, ok=bool(_v.get("ok")),
                  ms=round(_dur * 1000, 1), findings=_ft, soft_errors=(_soft or None))
    await langfuse_trace.emit_run(_trace, saved["id"], agent, result)  # LLM-трейс (best-effort, no-op без ключей)
    # Сохранить результат в кэш (multi-user): без волатильных/побочных полей (доставку не кэшируем).
    if _cache_key and not _used_extra:
        try:
            _volatile = {"trace_id", "started_by", "cached", "delivery", "delivery_error",
                         "trigger", "soft_errors"}
            await run_cache_store.put(_cache_key, {k: v for k, v in result.items() if k not in _volatile})
            obs.inc("abop_run_cache_total", hit="false")
        except Exception as ex:  # noqa: BLE001 — кэш опционален
            obs.log_event("warn", "run.cache_put_fail", error=f"{type(ex).__name__}: {ex}")
    return {"saved": saved, "result": result}

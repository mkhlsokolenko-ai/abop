"""Движок триггеров ABOP: стартовые события агентов + политика инстанциации (spawn).

Триггеры живут в графе агента (kind:'trigger', поле `trig`). Этот модуль: извлекает их, матчит
cron, подписывается на события систем реестра (systems_store), исполняет политику spawn
(count/per-item/dedup/HITL-на-создание, автономия ≤ потолок контракта) и крутит фоновый
планировщик. Реальный запуск прогона — задание очереди (run_queue): прогон по триггеру должен
переживать рестарт webapi и получать resume-счёт (FR-11). Параметр run_executor оставлен
для совместимости прежних вызовов и не исполняет.

Безопасность (реальный планировщик на общем стенде): фаерит ТОЛЬКО `trig.enabled==true`, min-interval
на триггер, глобальный кап фаеров за тик, дедуп по курсору событий. Kill-switch ABOP_SCHEDULER=0.
См. persistence-localstorage-hole, agent-rbac-mcp-gateway (реестр систем).
"""
from __future__ import annotations

import json

import asyncio
import datetime as dt
import os
import re
import time
import zoneinfo

from . import tenancy
from . import access, admin_store, agent_store, contract_store, hitl_store, observability as obs, systems_store, trigger_store

A_LEVELS = ["A0", "A1", "A2", "A3", "A4"]
TICK_SEC = int(os.getenv("ABOP_SCHEDULER_TICK", "45"))
MIN_INTERVAL_SEC = int(os.getenv("ABOP_SCHEDULER_MIN_INTERVAL", "60"))
MAX_FIRES_PER_TICK = int(os.getenv("ABOP_SCHEDULER_MAX_FIRES", "3"))
SCHEDULER_ON = os.getenv("ABOP_SCHEDULER", "1") != "0"
PAUSED_NOTE_SEC = 3600.0   # запись в аудит о паузе расписания без владельца — не чаще, чем раз в час
_PAUSED_NOTED: dict = {}   # (agent_id, trigger_id) → monotonic последней записи

_DEFAULT_PATH = {"mailpit": "/api/v1/messages", "redmine": "/issues.json", "nocodb": "", "twenty": "/rest/opportunities"}


def triggers_of(agent: dict) -> list[dict]:
    """Стартовые события из графа агента: [{id, title, trig{...}}]."""
    out = []
    for n in (agent.get("graph") or {}).get("nodes") or []:
        if n.get("kind") == "trigger":
            out.append({"id": n.get("id"), "title": n.get("title"), "trig": n.get("trig") or {}})
    return out


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _parse(iso) -> dt.datetime | None:
    if not iso:
        return None
    if isinstance(iso, dt.datetime):
        return iso if iso.tzinfo else iso.replace(tzinfo=dt.timezone.utc)
    try:
        d = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


# ── Таймзона расписаний (P2-9) ──────────────────────────────────────────────────────────────────
# Cron-время («06:00», «0 6 * * 1-5») — ЧЕЛОВЕЧЕСКОЕ время, не UTC: человек вводит 06:00 и ждёт
# 06:00 по своим часам. Хранится настройка инсталляции (admin_config `schedulerTz` → env
# ABOP_SCHEDULER_TZ → UTC — прежнее поведение сохраняется, пока tz не задана), у триггера можно
# переопределить (`trig.tz`). Интервальные (`*/N`) от таймзоны не зависят.
_TZ_CACHE: dict = {"value": None, "ts": 0.0}
_TZ_TTL = 30.0
_ZONES: dict[str, zoneinfo.ZoneInfo] = {}


def инвалидация_tz() -> None:
    _TZ_CACHE.update({"value": None, "ts": 0.0})


def zone(name: str | None) -> zoneinfo.ZoneInfo:
    """Зона по имени; неизвестная/пустая — UTC (расписание не должно молча исчезать)."""
    ключ = (name or "UTC").strip() or "UTC"
    if ключ not in _ZONES:
        try:
            _ZONES[ключ] = zoneinfo.ZoneInfo(ключ)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            _ZONES[ключ] = zoneinfo.ZoneInfo("UTC")
            obs.log_event("warn", "scheduler.tz_unknown", tz=ключ)
    return _ZONES[ключ]


async def scheduler_tz() -> str:
    """Действующая таймзона инсталляции: настройка админки → env ABOP_SCHEDULER_TZ → UTC."""
    now = time.monotonic()
    if _TZ_CACHE["value"] is not None and now - _TZ_CACHE["ts"] < _TZ_TTL:
        return str(_TZ_CACHE["value"])
    value = (os.getenv("ABOP_SCHEDULER_TZ") or "UTC").strip() or "UTC"
    try:
        cfg = (await admin_store.all()) or {}
        raw = cfg.get("schedulerTz")
        if isinstance(raw, dict):
            raw = raw.get("value")
        if raw not in (None, ""):
            value = str(raw).strip()
    except Exception:  # noqa: BLE001 — конфиг недоступен: действует env
        pass
    zone(value)                      # валидируем: неизвестное имя честно падает в UTC и пишется в лог
    _TZ_CACHE.update({"value": value, "ts": now})
    return value


def cron_due(cron: str, now: dt.datetime, last: dt.datetime | None, tz: str | None = None) -> bool:
    """Минимальный матчер: '*/N' (каждые N минут — интервал, tz не важна), 'HH:MM' или
    '5-field M H * * *' (ежедневно в это время — в таймзоне `tz`, по умолчанию UTC)."""
    cron = (cron or "").strip()
    if not cron:
        return False
    m = re.match(r"^\*/(\d+)$", cron)
    if m:
        n = max(1, int(m.group(1)))
        return last is None or (now - last).total_seconds() >= n * 60
    hh = mm = None
    m = re.match(r"^(\d{1,2}):(\d{2})$", cron)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
    else:
        parts = cron.split()
        if len(parts) == 5 and parts[0].isdigit() and parts[1].isdigit():
            mm, hh = int(parts[0]), int(parts[1])
    if hh is None:
        return False
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    local = now.astimezone(zone(tz))
    target = local.replace(hour=hh % 24, minute=mm % 60, second=0, microsecond=0)
    return now >= target and (last is None or last < target)


async def _poll_count(system: dict, path: str) -> int | None:
    """Опросить REST-систему реестра и вернуть счётчик элементов (детекция новых). Best-effort,
    секрет из env по auth_ref (не логируем)."""
    base = (system or {}).get("base_url") or ""
    if not base:
        return None
    url = base.rstrip("/") + "/" + (path or "").lstrip("/")
    headers = {}
    ref = (system or {}).get("auth_ref")
    val = os.getenv(ref) if ref else None
    if val:
        headers["X-Redmine-API-Key" if system.get("id") == "redmine" else "Authorization"] = (
            val if system.get("id") == "redmine" else "Bearer " + val)
    try:
        import httpx
        async with httpx.AsyncClient(timeout=15) as cli:
            r = await cli.get(url, headers=headers)
            r.raise_for_status()
            d = r.json()
        if isinstance(d, dict):
            for k in ("total", "messages_count", "total_count", "count"):
                if isinstance(d.get(k), int):
                    return d[k]
            for k in ("messages", "issues", "records", "data"):
                if isinstance(d.get(k), list):
                    return len(d[k])
        if isinstance(d, list):
            return len(d)
    except Exception:  # noqa: BLE001 — источник недоступен → тихо пропускаем тик
        return None
    return None


async def fire(agent: dict, trig_node: dict, reason: str, run_executor=None, context: str = "",
               actor_sub: str = "") -> dict:
    """Исполнить политику spawn: автономия ≤ потолок; HITL-на-создание → pending (не запускаем);
    иначе — прогон ставится в очередь заданий. Пишет фаер в trigger_store.

    `run_executor` оставлен для совместимости вызовов, но не исполняет: прогон по триггеру
    теперь задание очереди. Только так он переживает рестарт webapi и получает resume-счёт
    (FR-11, P1-2); прямой вызов исполнителя терял работу вместе с процессом.

    Инициатор прогона (шаг 4 прав): расписание и событие шины идут от владельца агента (G7);
    `actor_sub` задан — это ручной запуск человеком, прогон идёт от него (проверка как на ручке
    запуска, G4)."""
    trig = trig_node.get("trig") or {}
    tid = trig_node.get("id")
    spawn = trig.get("spawn") or {}
    contract = await contract_store.get(agent.get("contract_audit_id") or "") or \
        {"intake": {"autonomy_ceiling": agent.get("autonomy_max") or "A2"}, "bundle": {}}
    ceiling = (contract.get("intake") or {}).get("autonomy_ceiling") or "A2"
    want = spawn.get("autonomy_max") or agent.get("autonomy_max") or "A1"
    wi = A_LEVELS.index(want) if want in A_LEVELS else 1
    ci = A_LEVELS.index(ceiling) if ceiling in A_LEVELS else 2
    if wi > ci:  # ADR-013: автономия spawn выше конверта контракта — блок
        await trigger_store.record_fire(agent["id"], tid, trig.get("type"), None, "skipped",
                                        f"автономия spawn {want} > потолок {ceiling}")
        return {"status": "skipped", "note": f"autonomy {want} > ceiling {ceiling}"}
    # Шаг 4 прав: у задания прогона должен быть инициатор (sub). Автономный прогон идёт от владельца
    # агента — лишённый доступа владелец ставит расписание на паузу (G7); ручной запуск проверяется
    # как ручка запуска (G4). В тени пишется строка расхождения, прогон идёт как прежде.
    from .rights import gates as _rgates, subjects as _subjects
    from . import audit_store
    if actor_sub:
        owner, gate = actor_sub, "run_start"
    else:
        owner, gate = await _subjects.owner_sub_of(agent), "schedule"
    _g = await _rgates.run_allowed(gate, owner, agent)
    if not _g.allow:
        note = ("запуск от имени инициатора недоступен" if actor_sub
                else "владелец агента лишён доступа — расписание на паузе")
        await trigger_store.record_fire(agent["id"], tid, trig.get("type"), None, "skipped", note)
        if not actor_sub:
            # аудит — не чаще часа на триггер: расписание, оставшееся без владельца, тикает само
            _k = (agent["id"], tid)
            if time.monotonic() - _PAUSED_NOTED.get(_k, -PAUSED_NOTE_SEC) >= PAUSED_NOTE_SEC:
                _PAUSED_NOTED[_k] = time.monotonic()
                await audit_store.record("trigger:" + (trig.get("type") or "?"), "trigger.paused_owner", agent["id"],
                                         {"trigger_id": tid, "owner": owner,
                                          "code": _g.verdict.code if _g.verdict is not None else ""},
                                         severity="warn")
        return {"status": "skipped", "note": note}
    if spawn.get("hitl"):  # регулируемое создание: заявка в очередь HITL; approve → прогон через очередь заданий
        item = await hitl_store.create(
            run_id="", agent_id=agent.get("id") or "", family=agent.get("family") or "",
            node=str(tid or ""), title=f"Запуск по триггеру: {agent.get('name') or agent.get('id')}",
            channel="spawn", to_addr="",
            payload={"kind": "spawn", "agent_name": agent.get("name"), "trigger_node": trig_node, "reason": reason,
                     # инициатор едет с заявкой: подтверждённый прогон — его прогон, а не подтвердившего
                     "запуск": {"actor": "", "actor_sub": owner},
                     "html": f"<p>Триггер «{trig.get('type')}» просит запустить агента «{agent.get('name')}». "
                             f"Причина: {reason}. После подтверждения прогон встанет в очередь.</p>"},
            requested_by="trigger:" + (trig.get("type") or "?"))
        await trigger_store.record_fire(agent["id"], tid, trig.get("type"), None, "pending_hitl", reason)
        return {"status": "pending_hitl", "hitl_id": item["id"], "note": "ожидает подтверждения создания (HITL)"}
    from . import run_queue
    ttype = str(trig.get("type") or "?")
    # Приоритет 7 — «отдел»: человек, ждущий ответ, не должен стоять за кроном (лестница §9).
    job = await run_queue.enqueue(
        agent_id=agent["id"], actor="trigger:" + ttype,
        payload={"contract_audit_id": agent.get("contract_audit_id"),
                 # Поведение прямого вызова сохранено: кэш результатов разрешён (как раньше
                 # у execute_agent_run по умолчанию), меняется только путь исполнения.
                 "use_cache": True, "user_context": context or "",
                 "trigger": trig_node, "источник": "триггер: " + ttype,
                 "actor_sub": owner,   # инициатор автономного прогона — владелец агента (шаг 4 прав)
                 "trace_id": obs.current_trace_id()},
        priority=7, family=str(agent.get("family") or ""))
    try:
        from . import run_bus
        await run_bus.bus().publish_request(job, obs.current_trace_id())
    except Exception:  # noqa: BLE001 — шина ускоряет доставку, очередь — источник истины
        pass
    await trigger_store.record_fire(agent["id"], tid, ttype, job["id"], "fired", reason)
    return {"status": "fired", "job_id": job["id"], "run_id": None, "note": reason}


async def on_bus_event(system_id: str, event: dict, run_executor, headers: dict | None = None) -> list[dict]:
    """Событие из abop.<система>.events → все последние версии агентов с включённым event-триггером
    на эту систему (ABAC: семья агента ∈ scope системы). Полезная нагрузка события уходит в контекст прогона."""
    system = await systems_store.get(system_id)
    fired: list[dict] = []
    etype = str(event.get("type") or "")
    from . import safety as _safety
    ctx = _safety.data_block("СОБЫТИЕ ИЗ ШИНЫ · система " + system_id + " · тип " + etype,
                             json.dumps(event.get("payload") or {}, ensure_ascii=False), 4000)
    for a in await _latest_versions():
        full = await agent_store.get(a["id"])
        if not full or full.get("status") in ("paused", "retired"):
            continue
        for tn in triggers_of(full):
            trig = tn.get("trig") or {}
            if trig.get("type") != "event" or not trig.get("enabled") or trig.get("source") != system_id:
                continue
            want = trig.get("event_type") or trig.get("event") or ""
            if want and want != etype:
                continue
            if not want and etype.startswith("command."):
                continue   # служебный ответ коннектора (command.done/failed) — только для триггеров, подписанных на него явно
            if system:
                key = access.scope_key(family=full.get("family"))
                ok, reason = access.can_reach_system(key, system)
                if not ok:
                    await trigger_store.record_fire(full["id"], tn["id"], "event", None, "skipped", f"нет доступа к «{system_id}»: {reason}")
                    await access.audit_denial("agent:" + full["id"], key, system_id, "event", reason)
                    continue
            res = await fire(full, tn, f"событие {etype or '?'} из {system_id} (шина)", run_executor, context=ctx)
            fired.append({"agent_id": full["id"], "trigger_id": tn["id"], **res})
    obs.log_event("info", "bus.event.handled", system=system_id, type=etype, fired=len(fired))
    return fired


async def fire_manual(agent_id: str, trigger_id: str, run_executor, actor_sub: str = "") -> dict:
    """Ручной запуск триггера (кнопка/тест). Игнорирует enabled/min-interval, чтит spawn/HITL.
    `actor_sub` — инициатор прогона (кто нажал); пусто — владелец агента, как у расписания."""
    agent = await agent_store.get(agent_id)
    if not agent:
        return {"status": "error", "note": "нет агента"}
    tn = next((t for t in triggers_of(agent) if t["id"] == trigger_id), None)
    if not tn:
        return {"status": "error", "note": "нет триггера в графе"}
    return await fire(agent, tn, "ручной запуск", run_executor, actor_sub=actor_sub)


async def _latest_versions() -> list[dict]:
    """Только ПОСЛЕДНЯЯ версия каждого агента (по contract_audit_id). Триггеры живут в графе, а
    add/del триггера плодит версии — старые версии НЕ должны фаерить и НЕ должны показывать расписания
    (иначе дубли писем и «удаление не работает»: расписание всплывает из старой версии)."""
    latest: dict = {}
    for a in await agent_store.list_for(None):
        aid = a.get("contract_audit_id") or a.get("id")
        cur = latest.get(aid)
        if not cur or (a.get("version") or 0) > (cur.get("version") or 0):
            latest[aid] = a
    return list(latest.values())


async def list_triggers() -> list[dict]:
    """Триггеры по ПОСЛЕДНИМ версиям агентов + последний фаер (для наблюдаемости/UI)."""
    out = []
    for a in await _latest_versions():
        full = await agent_store.get(a["id"])
        if not full:
            continue
        for tn in triggers_of(full):
            trig = tn.get("trig") or {}
            last = await trigger_store.last_fire_at(full["id"], tn["id"])
            out.append({"agent_id": full["id"], "agent": full.get("name"), "trigger_id": tn["id"],
                        "title": tn.get("title"), "type": trig.get("type"), "enabled": bool(trig.get("enabled")),
                        "cron": trig.get("cron"), "source": trig.get("source"),
                        "spawn": trig.get("spawn") or {}, "last_fire": (last.isoformat() if hasattr(last, "isoformat") else last) if last else None})
    return out


async def _tick(run_executor) -> None:
    """Обход расписаний — по КАЖДОМУ арендатору отдельно.

    Планировщик живёт вне запроса: контекста арендатора у него нет. Без этого обхода он читал бы
    агентов арендатора по умолчанию, и расписания остальных компаний молча не запускались бы —
    худший вид поломки, потому что её никто не заметит.
    """
    for _tid in await agent_store.арендаторы():
        with tenancy.с_арендатором(_tid):
            await _tick_арендатора(run_executor)


async def _tick_арендатора(run_executor) -> None:
    fired = 0
    базовая_tz = await scheduler_tz()     # P2-9: одна настройка на тик; триггер может переопределить
    for a in await _latest_versions():   # только последние версии — старые не фаерят (нет дублей)
        if fired >= MAX_FIRES_PER_TICK:
            break
        full = await agent_store.get(a["id"])
        if not full:
            continue
        if full.get("status") in ("paused", "retired"):
            continue  # флот: «пауза» — развёртывание не принимает триггеры (POST /api/agents/{id}/status)
        for tn in triggers_of(full):
            if fired >= MAX_FIRES_PER_TICK:
                break
            trig = tn.get("trig") or {}
            if not trig.get("enabled"):
                continue  # фаерим только явно включённые триггеры (безопасность на общем стенде)
            last_dt = _parse(await trigger_store.last_fire_at(full["id"], tn["id"]))
            if last_dt and (_now() - last_dt).total_seconds() < MIN_INTERVAL_SEC:
                continue
            ttype = trig.get("type")
            tz_триггера = str(trig.get("tz") or "").strip() or базовая_tz
            if ttype == "schedule" and cron_due(trig.get("cron"), _now(), last_dt, tz_триггера):
                await fire(full, tn, f"расписание {trig.get('cron')}", run_executor)
                fired += 1
            elif ttype == "event":
                sysid = trig.get("source")
                system = await systems_store.get(sysid) if sysid else None
                if not system:
                    continue
                # ABAC: агент вправе слушать эту систему? (семья агента ∈ scope системы) — иначе отказ+аудит
                key = access.scope_key(family=full.get("family"))
                ok, reason = access.can_reach_system(key, system)
                if not ok:
                    await trigger_store.record_fire(full["id"], tn["id"], "event", None, "skipped",
                                                    f"нет доступа к «{sysid}»: {reason}")
                    await access.audit_denial("agent:" + full["id"], key, sysid, "event", reason)
                    continue
                cnt = await _poll_count(system, trig.get("path") or _DEFAULT_PATH.get(sysid, ""))
                if cnt is None:
                    continue
                ckey = f"{full['id']}:{tn['id']}:{sysid}"
                prev = await trigger_store.get_cursor(ckey)
                await trigger_store.set_cursor(ckey, str(cnt))
                if prev is not None and cnt > int(prev):
                    await fire(full, tn, f"новых в {sysid}: {cnt - int(prev)}", run_executor)
                    fired += 1


# ── Расписания рецептов (заявка pm-001-ref-cron; слово владельца 20.12 «делай все по 1-4 пункту», п. 3) ──
# Справочники отдела (курсы, цены, каталог моделей) наполняются из открытых источников БЕЗ модели —
# рецептом по расписанию. Расписание живёт в самом рецепте (`schedule: {cron, tz, enabled}`), тикает
# тот же планировщик под тем же лидер-локом, что и расписания агентов: двойного запуска на репликах нет.
MAX_RECIPE_FIRES_PER_TICK = int(os.getenv("ABOP_SCHEDULER_MAX_RECIPES", "4"))


def recipe_due(spec: dict, now: dt.datetime, tz_default: str = "") -> bool:
    """Настало ли время рецепта: cron/tz из spec.schedule, «последний запуск» — из spec.last_run_at."""
    sched = (spec or {}).get("schedule")
    if not isinstance(sched, dict) or sched.get("enabled") is False or not str(sched.get("cron") or "").strip():
        return False
    return cron_due(str(sched["cron"]), now, _parse(spec.get("last_run_at")),
                    str(sched.get("tz") or "").strip() or tz_default)


async def _fire_recipe(name: str, spec: dict) -> dict:
    """Один запуск по расписанию — тем же кодом, что кнопка «Запустить» (ape.data_run). Итог пишем
    в сам рецепт (last_run_at / last_result): следующий тик не гоняет источник повторно, а карточка
    рецепта отвечает, когда справочник обновлялся и чем закончилось. Сбой источника не роняет
    планировщик — он тоже становится итогом."""
    from cli import ape
    from . import audit_store, cachebus, dataplane_store
    now = _now()
    try:
        entity, written, dropped, invalid = await asyncio.to_thread(ape.data_run, name, False, None, dict(spec))
        итог = {"entity": entity, "written": written, "dropped": dropped, "invalid": invalid}
        obs.log_event("info", "recipe.schedule_fired", recipe=name, **итог)
    except Exception as ex:  # noqa: BLE001
        итог = {"error": f"{type(ex).__name__}: {ex}"[:300]}
        obs.log_event("warn", "recipe.schedule_failed", recipe=name, error=итог["error"])
    try:
        await dataplane_store.patch_recipe(name, {"last_run_at": now.isoformat(), "last_result": итог})
        await audit_store.record("scheduler", "data.recipe.schedule", name, итог)
        await cachebus.notify("dataplane")
    except Exception:  # noqa: BLE001 — отметка и уведомление не условие запуска
        pass
    return {"recipe": name, **итог}


async def _tick_recipes() -> list[dict]:
    """Обход расписаний рецептов — по каждому арендатору, как и расписания агентов: стор читаем сами
    (инжектированный читатель ape настроен на последний HTTP-запрос и в фоне смотрел бы на чужого
    арендатора). Возвращает список фаеров для журнала/метрики."""
    from . import dataplane_store
    fired: list[dict] = []
    for _tid in await agent_store.арендаторы():
        if len(fired) >= MAX_RECIPE_FIRES_PER_TICK:
            break
        with tenancy.с_арендатором(_tid):
            базовая_tz = await scheduler_tz()
            for spec in await dataplane_store.recipes_all():
                name = str((spec or {}).get("recipe") or (spec or {}).get("id") or "")
                if not name or not recipe_due(spec, _now(), базовая_tz):
                    continue
                fired.append(await _fire_recipe(name, spec))
                if len(fired) >= MAX_RECIPE_FIRES_PER_TICK:
                    break
    return fired


_LEADER_LOCK_KEY = 0x41424f50  # 'ABOP' — advisory-lock планировщика (фаерит только реплика-лидер)


async def _try_become_leader():
    """Захватить session-level advisory-lock (эта реплика = лидер планировщика). Держим на выделенном
    коннекте; при его падении Postgres освобождает lock → другая реплика перехватывает лидерство.
    Возвращает коннект-держатель или None (не лидер / нет PG)."""
    from .config import settings
    if not settings.pg_dsn:
        return None
    try:
        import psycopg
        conn = await psycopg.AsyncConnection.connect(settings.pg_dsn, autocommit=True)
        cur = await conn.execute("SELECT pg_try_advisory_lock(%s)", (_LEADER_LOCK_KEY,))
        row = await cur.fetchone()
        if row and row[0]:
            from . import observability as obs
            obs.log_event("info", "scheduler.leader_acquired")
            return conn
        await conn.close()
    except Exception:  # noqa: BLE001 — не смогли захватить → не лидер, попробуем позже
        return None
    return None


async def scheduler_loop(run_executor) -> None:
    """Фоновый планировщик (раз в TICK). Kill-switch ABOP_SCHEDULER=0. Leader-election через
    Postgres advisory-lock: тикает ТОЛЬКО реплика-лидер → нет двойного запуска триггеров на 2+ репликах."""
    if not SCHEDULER_ON:
        return
    from .config import settings
    single = not settings.pg_dsn  # без PG — одна реплика, всегда лидер
    leader = None                 # коннект-держатель advisory-lock (эта реплика — лидер)
    while True:
        try:
            if not single:
                if leader is not None and getattr(leader, "closed", False):
                    leader = None  # потеряли коннект → потеряли лидерство
                if leader is None:
                    leader = await _try_become_leader()  # пробуем перехватить лидерство
            if single or leader is not None:
                await _tick(run_executor)
                await _tick_recipes()
        except Exception:  # noqa: BLE001 — планировщик не должен падать
            pass
        await asyncio.sleep(TICK_SEC)

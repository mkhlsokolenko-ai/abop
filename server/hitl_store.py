"""Очередь HITL-подтверждений — Postgres + mem. Human-in-the-loop для действий наружу.

Когда OUT-узел (или action-навык) помечен `hitl`, прогон НЕ отправляет наружу сразу, а кладёт
ЗАЯВКУ в очередь (state=pending) с уже готовым артефактом (отчёт+конфиг канала). Оператор видит
очередь (GET /api/hitl/queue), подтверждает/отклоняет (POST /api/hitl/{id}/approve) → при approve
выполняется РЕАЛЬНАЯ доставка. Так «Под HITL» перестаёт быть вечным ожиданием. ABAC по семье агента.

hitl_items{id PK, run_id, agent_id, family, node, title, channel, to_addr, payload JSONB,
           state, requested_by, decided_by, reason, created_at, decided_at, tenant}.

Арендатор — тем же швом, что у агентов/прогонов (F39): очередь HITL показывала заявки ВСЕХ
арендаторов сразу, а approve чужого id менял его состояние. Фоновые проходы (сроки, уборка)
обходят арендаторов сами — им контекст запроса не приезжает.
"""
from __future__ import annotations

import json
import uuid

from . import tenancy
from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS hitl_items (
    id           TEXT PRIMARY KEY,
    run_id       TEXT,
    agent_id     TEXT,
    family       TEXT,
    node         TEXT,
    title        TEXT,
    channel      TEXT,
    to_addr      TEXT,
    payload      JSONB NOT NULL,
    state        TEXT NOT NULL DEFAULT 'pending',
    requested_by TEXT,
    decided_by   TEXT,
    reason       TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_hitl_state ON hitl_items (state, created_at DESC);
-- Адресность (ADR-063): кому именно адресовано решение. Пусто ⇒ видно отделу, как раньше.
ALTER TABLE hitl_items ADD COLUMN IF NOT EXISTS addressed_to TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_hitl_addressed ON hitl_items (addressed_to, state)
    WHERE state = 'pending';
"""
# Арендатор в первичном ключе: id заявки глобально уникален, но ключ обязан закрывать
# соседа по определению — очередь и есть та витрина, где чужое видно без поиска.
SCHEMA += tenancy.миграция_ключа("hitl_items", "id")

_MEM: dict[str, dict] = {}


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


async def create(*, run_id: str, agent_id: str, family: str, node: str, title: str,
                 channel: str, to_addr: str, payload: dict, requested_by: str,
                 addressed_to: str = "") -> dict:
    """Создать заявку. `addressed_to` — КОМУ адресовано решение; пусто ⇒ отделу, как раньше."""
    item = {"id": "hitl-" + uuid.uuid4().hex[:12], "run_id": run_id, "agent_id": agent_id,
            "family": family, "node": node, "title": title, "channel": channel, "to_addr": to_addr,
            "payload": payload, "state": "pending", "requested_by": requested_by,
            "addressed_to": addressed_to, "tenant": tenancy.текущий()}
    if not _has_pg():
        _MEM[item["id"]] = item
    else:
        from .db import _conn, без_nul
        async with _conn() as conn:
            await conn.execute(
                "INSERT INTO hitl_items (id,run_id,agent_id,family,node,title,channel,to_addr,payload,"
                "state,requested_by,addressed_to,tenant) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s,%s,%s)",
                (item["id"], run_id, agent_id, family, node, title, channel, to_addr,
                 json.dumps(без_nul(payload), ensure_ascii=False),  # контекст заявки несёт текст
                 # юзера с NUL — PG его не хранит (db.без_nul)
                 requested_by, addressed_to, item["tenant"]))
    # Слой 3 уведомлений: push тому, кому адресовано решение (или инициатору) — при закрытой
    # вкладке он иначе узнаёт о заявке лишь при следующем заходе. Фон, ошибки не роняют заявку.
    try:
        from . import push_send
        кому = str(item.get("addressed_to") or item.get("requested_by") or "")
        if кому:
            push_send.уведомить_фоном([кому], tenant=item["tenant"], заголовок="Нужно решение",
                                      тело=str(title or "заявка ждёт решения")[:200],
                                      go="go:decisions", вид="решение", тег=item["id"])
    except Exception:  # noqa: BLE001 — уведомление — не критичный путь заявки
        pass
    return item


def _чужой(v: dict) -> bool:
    """Запись не этого арендатора (старые записи памяти без поля — «default», как в БД)."""
    return (v.get("tenant") or "default") != tenancy.текущий()


async def get(item_id: str) -> dict | None:
    if not _has_pg():
        v = _MEM.get(item_id)
        return None if not v or _чужой(v) else v
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id,run_id,agent_id,family,node,title,channel,to_addr,payload,state,requested_by,"
            "decided_by,reason,addressed_to,tenant FROM hitl_items WHERE id=%s AND tenant=%s",
            (item_id, tenancy.текущий()))
        r = await cur.fetchone()
    if not r:
        return None
    keys = ["id", "run_id", "agent_id", "family", "node", "title", "channel", "to_addr", "payload",
            "state", "requested_by", "decided_by", "reason", "addressed_to", "tenant"]
    return dict(zip(keys, r))


async def list_pending() -> list[dict]:
    """Ждущие решения заявки. Несут то, что нужно карточке: КТО просил, что лежит готовым, уровень.

    Прежде список отдавал только «что и куда», и по нему нельзя было ни отобрать свои решения, ни
    показать «не отправлено»: карточка показывала ожидание вместо готового документа.
    """
    if not _has_pg():
        итог = []
        for v in _MEM.values():
            if v.get("state") != "pending" or _чужой(v):
                continue
            пз = v.get("payload") or {}
            итог.append({**{k: v.get(k) for k in
                            ("id", "run_id", "agent_id", "family", "node", "title", "channel",
                             "to_addr", "requested_by", "addressed_to", "created_at")},
                         "черновик": пз.get("черновик") or "", "уровень": пз.get("уровень"),
                         "основание": пз.get("основание") or "", "решает": пз.get("решает") or "",
                         "срок_до": пз.get("срок_до"), "срок_истёк": bool(пз.get("срок_отмечен")),
                         "клиент": пз.get("клиент") or "", "сумма": пз.get("сумма"),
                         "риск": пз.get("риск") or ""})
        return итог
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id,run_id,agent_id,family,node,title,channel,to_addr,created_at,requested_by,"
            "payload->>'черновик',payload->>'уровень',payload->>'основание',payload->>'решает',"
            "payload->>'срок_до',(payload->>'срок_отмечен') IS NOT NULL,addressed_to,"
            "payload->>'клиент',payload->>'сумма',payload->>'риск' "
            "FROM hitl_items WHERE state='pending' AND tenant=%s ORDER BY created_at DESC LIMIT 100",
            (tenancy.текущий(),))
        rows = await cur.fetchall()
    keys = ["id", "run_id", "agent_id", "family", "node", "title", "channel", "to_addr",
            "created_at", "requested_by", "черновик", "уровень", "основание", "решает",
            "срок_до", "срок_истёк", "addressed_to", "клиент", "сумма", "риск"]
    return [dict(zip(keys, r)) for r in rows]


async def ждущие_с_payload(limit: int = 500) -> list[dict]:
    """Ждущие решения заявки ЦЕЛИКОМ, с payload. Нужно проходу по срокам (`server/decisions`).

    Отдельно от `list_pending`, потому что у них разные читатели: карточке нужен короткий список
    без вложений (там лежит готовое письмо, иногда большое), фоновому проходу — срок и признак
    отметки, то есть сам payload.
    """
    if not _has_pg():
        return [dict(v) for v in _MEM.values() if v.get("state") == "pending" and not _чужой(v)]
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id,run_id,agent_id,family,node,title,channel,to_addr,payload,requested_by,"
            "addressed_to,created_at FROM hitl_items WHERE state='pending' AND tenant=%s "
            "ORDER BY created_at LIMIT %s", (tenancy.текущий(), int(limit)))
        rows = await cur.fetchall()
    keys = ["id", "run_id", "agent_id", "family", "node", "title", "channel", "to_addr", "payload",
            "requested_by", "addressed_to", "created_at"]
    return [dict(zip(keys, r)) for r in rows]


async def решённые(*, дней: int = 7, limit: int = 300) -> list[dict]:
    """История решений за период: что подтвердили, что отклонили, что просрочено.

    Нужна ленте контроля руководителя (ADR-066): необратимое уже случилось, и единственное, что с
    ним можно сделать, — увидеть. Отдаём и `approved`, и `rejected`/`expired`: «не дошло» для
    руководителя важнее, чем «дошло», потому что там стоит работа.
    """
    if not _has_pg():
        import datetime as _dt

        порог = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=дней)
        итог = []
        for v in _MEM.values():
            if v.get("state") == "pending" or _чужой(v):
                continue
            пз = v.get("payload") or {}
            итог.append({**{k: v.get(k) for k in
                            ("id", "channel", "to_addr", "state", "requested_by", "addressed_to",
                             "decided_by", "reason", "family", "agent_id", "run_id")},
                         "когда": v.get("decided_at") or v.get("created_at"),
                         "уровень": пз.get("уровень"), "агент": пз.get("agent_name")})
        _ = порог    # в памяти история короткая, период не отсекаем
        return итог[:limit]
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id,channel,to_addr,state,requested_by,addressed_to,decided_by,reason,family,"
            "agent_id,run_id,decided_at,created_at,payload->>'уровень',payload->>'agent_name' "
            "FROM hitl_items WHERE state <> 'pending' AND tenant=%s "
            "AND COALESCE(decided_at, created_at) > now() - (%s || ' days')::interval "
            "ORDER BY COALESCE(decided_at, created_at) DESC LIMIT %s",
            (tenancy.текущий(), str(int(дней)), int(limit)))
        rows = await cur.fetchall()
    итог = []
    for r in rows:
        когда = r[11] or r[12]
        итог.append({"id": r[0], "channel": r[1], "to_addr": r[2], "state": r[3],
                     "requested_by": r[4], "addressed_to": r[5], "decided_by": r[6],
                     "reason": r[7], "family": r[8], "agent_id": r[9], "run_id": r[10],
                     "когда": когда.isoformat() if когда else None,
                     "уровень": r[13], "агент": r[14]})
    return итог


async def адресаты_до(*, дней: int = 7) -> set[str]:
    """Адресаты, которым подтверждали отправку РАНЬШЕ периода ленты.

    Нужны, чтобы «новый адресат» означал новизну, а не край окна: в любом окне каждый адрес
    встречается впервые, и без прежнего перечня аномалией становилась бы вся переписка.
    """
    if not _has_pg():
        return set()
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT DISTINCT lower(to_addr) FROM hitl_items WHERE state='approved' "
            "AND tenant=%s AND to_addr <> '' "
            "AND COALESCE(decided_at, created_at) <= now() - (%s || ' days')::interval",
            (tenancy.текущий(), str(int(дней)),))
        return {r[0] for r in await cur.fetchall() if r[0]}


async def просрочить_черновики(старше_сек: int | None = None) -> int:
    """Черновики старше срока уходят в `expired`. Возвращает число убранных.

    **Почему закрытие, а не удаление.** Черновик — работа агента и след решения, которого не
    приняли; стереть его значит потерять ответ на вопрос «что мы не отправили и почему». Он
    перестаёт лежать в «Результатах», но остаётся в журнале.

    Срок — 30 дней (`levels.ЖИВЁТ_ЧЕРНОВИК`, решение владельца 13.10). Один UPDATE, идемпотентный:
    реплик может быть несколько, и выбирать среди них главную ради уборки незачем.
    """
    from . import levels

    срок = int(старше_сек if старше_сек is not None else levels.ЖИВЁТ_ЧЕРНОВИК)
    причина = f"решение не принято за {срок // 86400} дн. — черновик закрыт фоновой уборкой"
    if not _has_pg():
        import time as _t

        убрано = 0
        for v in _MEM.values():
            родился = float((v.get("payload") or {}).get("живёт_с") or 0)
            if v.get("state") == "pending" and not _чужой(v) and родился and _t.time() - родился > срок:
                v.update({"state": "expired", "decided_by": "система", "reason": причина})
                убрано += 1
        return убрано
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "UPDATE hitl_items SET state='expired', decided_by='система', reason=%s, "
            "decided_at=now() WHERE state='pending' AND tenant=%s "
            "AND created_at < now() - (%s || ' seconds')::interval",
            (причина, tenancy.текущий(), str(срок)))
        return int(getattr(cur, "rowcount", 0) or 0)


async def аренаторы() -> list[str]:
    """Арендаторы, у которых есть заявки. Фоновым проходам (сроки, уборка) контекст запроса
    не приезжает — как у расписаний (`triggers._tick`), они обходят каждого сами."""
    if not _has_pg():
        return sorted({(v.get("tenant") or "default") for v in _MEM.values()})
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute("SELECT DISTINCT tenant FROM hitl_items")
        return sorted(r[0] for r in await cur.fetchall() if r[0])


async def уборка_loop(период: int = 3600) -> None:
    """Фоновая уборка просроченных черновиков. Сбой одного круга не должен ронять цикл.

    Уборка идёт ПО АРЕНДАТОРУ: без обхода второй компании её черновики жили бы вечно,
    и никто бы этого не заметил."""
    import asyncio

    while True:
        try:
            for tid in await аренаторы():
                with tenancy.с_арендатором(tid):
                    убрано = await просрочить_черновики()
                if убрано:
                    from . import observability as obs

                    obs.inc("abop_hitl_expired_total", убрано)
        except Exception:  # noqa: BLE001 — уборка не критична, цикл обязан выжить
            pass
        await asyncio.sleep(период)


async def update_payload(item_id: str, patch: dict) -> None:
    """Дописать поля в payload заявки (id команды в шине, результат коннектора) — без смены state."""
    if not _has_pg():
        if item_id in _MEM:
            _MEM[item_id]["payload"] = {**(_MEM[item_id].get("payload") or {}), **patch}
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute("UPDATE hitl_items SET payload = payload || %s::jsonb WHERE id=%s AND tenant=%s",
                           (json.dumps(patch, ensure_ascii=False), item_id, tenancy.текущий()))


async def повторы(agent_id: str, node: str, кроме_id: str = "", limit: int = 10) -> list[dict]:
    """История повторных прогонов того же действия: заявки (agent, node) до текущей.

    Исключение — рабочий предмет: пока оно висит, прогон повторяют, и каждый повтор рождает
    заявку на то же действие. Решающий текущую должен видеть, чем кончили прошлые (и что
    ждёт рядом, параллельно), — иначе «мы отправляем это уже третий раз» выясняется по
    получателю, а не по очереди. Сортировка свежими вперёд; клиент — для фильтра витрины.
    """
    if not _has_pg():
        ряд = [dict(v) for v in _MEM.values()
               if v.get("id") != кроме_id and v.get("agent_id") == agent_id
               and v.get("node") == node and not _чужой(v)]
        ряд.sort(key=lambda v: str(v.get("decided_at") or v.get("created_at") or ""), reverse=True)
        return [{"id": v.get("id"), "run_id": v.get("run_id"), "state": v.get("state"),
                 "decided_by": v.get("decided_by"),
                 "когда": v.get("decided_at") or v.get("created_at"),
                 "клиент": (v.get("payload") or {}).get("клиент") or ""}
                for v in ряд[:int(limit)]]
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id,run_id,state,decided_by,COALESCE(decided_at,created_at),payload->>'клиент' "
            "FROM hitl_items WHERE agent_id=%s AND node=%s AND id<>%s AND tenant=%s "
            "ORDER BY COALESCE(decided_at,created_at) DESC LIMIT %s",
            (agent_id, node, кроме_id, tenancy.текущий(), int(limit)))
        rows = await cur.fetchall()
    return [{"id": r[0], "run_id": r[1], "state": r[2], "decided_by": r[3],
             "когда": r[4].isoformat() if r[4] else None, "клиент": r[5] or ""} for r in rows]


async def find_by_command(command_id: str) -> dict | None:
    """Заявка, чья команда ушла в шину под этим id (ответ коннектора command.done/failed → карточка).

    Шина приходит БЕЗ контекста арендатора, поэтому адрес решаем по самой записи (command_id
    глобально уникален), а тело читаем уже от имени найденного арендатора — тот же приём, что
    у воркера с заданием."""
    if not command_id:
        return None
    if not _has_pg():
        v = next((v for v in _MEM.values() if (v.get("payload") or {}).get("command_id") == command_id), None)
        if not v:
            return None
        with tenancy.с_арендатором(v.get("tenant") or "default"):
            return await get(v["id"])
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id,tenant FROM hitl_items WHERE payload->>'command_id' = %s ORDER BY created_at DESC LIMIT 1",
            (command_id,))
        r = await cur.fetchone()
    if not r:
        return None
    with tenancy.с_арендатором(r[1]):
        return await get(r[0])


async def purge(pending_only: bool = True) -> int:
    """Снять заявки на подтверждение. По умолчанию только ожидающие.

    Заявка — это превью того, что уйдёт наружу. Накопившиеся с проверок превью на показе всплывают
    чужими и смазывают кульминацию, поэтому перед демо очередь обнуляют. Соседнему арендатору
    демонстрацию не портим: чистим только своего.
    """
    if not _has_pg():
        ids = [k for k, v in _MEM.items()
               if not _чужой(v) and (not pending_only or v.get("state") == "pending")]
        for k in ids:
            _MEM.pop(k, None)
        return len(ids)
    from .db import _conn
    sql = ("DELETE FROM hitl_items WHERE tenant=%s"
           + (" AND state = 'pending'" if pending_only else ""))
    async with _conn() as conn:
        cur = await conn.execute(sql, (tenancy.текущий(),))
        return int(cur.rowcount or 0)


async def decide(item_id: str, state: str, decided_by: str, reason: str = "") -> None:
    if not _has_pg():
        v = _MEM.get(item_id)
        if v and not _чужой(v):
            v.update({"state": state, "decided_by": decided_by, "reason": reason})
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "UPDATE hitl_items SET state=%s, decided_by=%s, reason=%s, decided_at=now() "
            "WHERE id=%s AND tenant=%s",
            (state, decided_by, reason, item_id, tenancy.текущий()))

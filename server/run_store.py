"""Хранилище прогонов (Run) — результаты исполнения агентов. Postgres + фолбэк в память."""
from __future__ import annotations

import json

from . import tenancy
from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id            TEXT PRIMARY KEY,
    agent_id      TEXT NOT NULL,
    contract_audit_id TEXT,
    verdict_ok    BOOLEAN,
    autonomy_used TEXT,
    hitl_count    INT,
    payload       JSONB NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_runs_agent ON runs (agent_id);
-- Арендатор (шаг 5): журнал прогонов — это находки и деньги конкретной компании.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS tenant TEXT NOT NULL DEFAULT 'default';
CREATE INDEX IF NOT EXISTS idx_runs_tenant ON runs (tenant, created_at DESC);
-- Управленческие поля колонками (ADR-065): по ним считаются срезы руководителя в Grafana. Лежали
-- в payload (`started_by`, `run_metrics.cost.rub`, тайминги), а отдел не хранился вовсе — его
-- доставали join'ом по агентам. SQL-панель с тремя стрелками в JSONB никто не станет править.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS actor    TEXT;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS family   TEXT;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS cost_rub NUMERIC(12,4);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS seconds  NUMERIC(10,2);
-- Токены прогона: агрегат по шагам из run_metrics.steps (допрос 21.11, «токены сегодня»).
ALTER TABLE runs ADD COLUMN IF NOT EXISTS tokens_total BIGINT DEFAULT 0;
CREATE INDEX IF NOT EXISTS idx_runs_family ON runs (tenant, family, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_actor ON runs (tenant, actor, created_at DESC);
"""
SCHEMA += tenancy.миграция_ключа("runs", "id")

_MEM: dict[str, dict] = {}
_SEQ = {"n": 0}


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


ДОСЫПКА = """
UPDATE runs SET
    actor    = COALESCE(actor,    payload->>'started_by'),
    family   = COALESCE(family,   payload->>'family'),
    cost_rub = COALESCE(cost_rub, NULLIF(payload->'run_metrics'->'cost'->>'rub','')::numeric),
    seconds  = COALESCE(seconds,
                        NULLIF(payload->'run_metrics'->'timings'->>'total_ms','')::numeric / 1000)
WHERE actor IS NULL OR family IS NULL OR cost_rub IS NULL OR seconds IS NULL
"""

# Токены прогона: сумма input+output по шагам из JSONB-массива steps.
# Задним числом для исторических прогонов (та же логика, что у cost_rub).
ТОКЕНЫ_ДОСЫПКА = """
UPDATE runs SET tokens_total = sub.total
FROM (
    SELECT r.id,
        COALESCE(SUM(
            COALESCE((s->>'input_tokens')::bigint, 0) +
            COALESCE((s->>'output_tokens')::bigint, 0)
        ), 0) AS total
    FROM runs r,
    LATERAL jsonb_array_elements(
        COALESCE(r.payload->'run_metrics'->'steps', '[]'::jsonb)
    ) AS s(s)
    GROUP BY r.id
) AS sub
WHERE runs.id = sub.id AND runs.tokens_total = 0
"""


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)
        # Досыпка задним числом: без неё срезы руководителя начинались бы с сегодняшнего дня, а
        # журнал за месяц выглядел бы пустым — и это читалось бы как «мы ничего не делали».
        # Один UPDATE, идемпотентный (COALESCE + WHERE по NULL): реплик может быть несколько,
        # выбирать среди них главную ради миграции незачем. Прогон без стоимости в payload так и
        # останется с NULL — врать нулём там, где числа не было, нельзя.
        try:
            await conn.execute(ДОСЫПКА)
        except Exception as ex:  # noqa: BLE001 — журнал мог быть пуст или колонки только созданы
            from . import observability as obs

            obs.log_event("warn", "runs.backfill_fail", error=f"{type(ex).__name__}: {ex}")
        try:
            await conn.execute("ALTER TABLE runs ADD COLUMN IF NOT EXISTS tokens_total BIGINT DEFAULT 0")
            await conn.execute(ТОКЕНЫ_ДОСЫПКА)
        except Exception as ex:  # noqa: BLE001
            from . import observability as obs

            obs.log_event("warn", "runs.tokens_backfill_fail", error=f"{type(ex).__name__}: {ex}")
        try:
            await conn.execute(ТОКЕНЫ_ДОСЫПКА)
        except Exception as ex:  # noqa: BLE001
            from . import observability as obs

            obs.log_event("warn", "runs.tokens_backfill_fail", error=f"{type(ex).__name__}: {ex}")


async def _next_id(agent_id: str) -> str:
    if _has_pg():  # in-memory счётчик сбрасывается при рестарте → коллизия с PG; случайный суффикс безопасен
        import secrets
        return f"run-{agent_id}-{secrets.token_hex(3)}"
    _SEQ["n"] += 1
    return f"run-{agent_id}-{_SEQ['n']:03d}"


async def new_id(agent_id: str) -> str:
    """Идентификатор прогона ДО записи.

    Доставка и заявки на подтверждение создаются внутри прогона, то есть раньше, чем он сохранён.
    Пока идентификатор выдавался только при записи, в заявке оставалось пустое поле, и понять, к
    какому прогону относится ожидающее «да», было нечем.
    """
    return await _next_id(agent_id)


async def save(run: dict) -> dict:
    rid = str(run.get("id") or "") or await _next_id(run["agent_id"])
    row = dict(run); row["id"] = rid
    row["tenant"] = tenancy.текущий()
    if not _has_pg():
        import datetime as _dt
        row["created_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
        _MEM[tenancy.ключ_памяти(rid)] = row
        return row
    from .db import _conn
    v = run.get("verdict") or {}
    м = run.get("run_metrics") or {}
    g = м.get("governance") or {}
    цена = (м.get("cost") or {}).get("rub")
    мс = (м.get("timings") or {}).get("total_ms")
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO runs (id,agent_id,contract_audit_id,verdict_ok,autonomy_used,hitl_count,"
            "payload,tenant,actor,family,cost_rub,seconds) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (rid, run["agent_id"], run.get("contract_audit_id"), bool(v.get("ok")),
             v.get("autonomy_used"), int(g.get("hitl_count") or 0), json.dumps(run),
             tenancy.текущий(), run.get("started_by"), run.get("family"),
             # NULL, а не 0: прогон без обращений к модели стоит ноль, а прогон, в котором
             # стоимость не посчиталась, — неизвестно сколько. В сводке это разные вещи.
             float(цена) if цена is not None else None,
             round(float(мс) / 1000, 2) if мс is not None else None))
    out = await get(rid)
    if out is not None:
        out["id"] = rid  # payload хранит run без id — восстанавливаем
        return out
    return row


async def purge(before: str | None = None, agent_id: str | None = None) -> int:
    """Удалить прогоны из журнала. Возвращает, сколько удалено.

    Нужна перед показом: следы проверочных прогонов в журнале выглядят как настоящая работа и
    сбивают и зрителя, и метрики. `before` — ISO-время, старше которого удаляем (без него — всё);
    `agent_id` — ограничить одним агентом.
    """
    if not _has_pg():
        ids = [k for k, r in _MEM.items()
               if (not agent_id or r.get("agent_id") == agent_id)
               and (not before or str(r.get("created_at") or "") < before)
               and r.get("tenant") == tenancy.текущий()]
        for k in ids:
            _MEM.pop(k, None)
        return len(ids)
    from .db import _conn
    # Чистка журнала — тоже только своего: «удалить всё» одного арендатора не должно задеть
    # соседа, даже если вызвал её вендорский администратор по привычке.
    where, args = [], [tenancy.текущий()]
    if agent_id:
        where.append("agent_id = %s")
        args.append(agent_id)
    if before:
        where.append("created_at < %s")
        args.append(before)
    # «tenant = %s» стоит текстом: чистка журнала не должна зависеть от порядка сборки условий.
    sql = "DELETE FROM runs WHERE tenant = %s" + ("".join(" AND " + w for w in where))
    async with _conn() as conn:
        cur = await conn.execute(sql, tuple(args))
        return int(cur.rowcount or 0)


async def list_runs(agent_id: str | None = None, limit: int = 100) -> list[dict]:
    """Сводки прогонов (для журнала): без тяжёлого payload, свежие сверху."""
    if not _has_pg():
        rows = [r for r in _MEM.values()
                if (not agent_id or r.get("agent_id") == agent_id)
                and r.get("tenant") == tenancy.текущий()]
        rows.sort(key=lambda r: r.get("created_at") or "", reverse=True)
        out = []
        for r in rows[:limit]:
            v = r.get("verdict") or {}
            g = (r.get("run_metrics") or {}).get("governance") or {}
            out.append({"id": r["id"], "agent_id": r.get("agent_id"),
                        "contract_audit_id": r.get("contract_audit_id"),
                        "verdict_ok": bool(v.get("ok")), "autonomy_used": v.get("autonomy_used"),
                        "hitl_count": int(g.get("hitl_count") or 0), "created_at": r.get("created_at"),
                        "started_by": r.get("started_by"),
                        "op_ids": r.get("op_ids") or [],
                        # Прогон чужого агента приходит ОТЧЁТОМ по MCP, а не исполняется нами.
                        # Подтверждение участка такими прогонами слабее — и это обязано быть
                        # видно до самого экрана, иначе карта снова начнёт утверждать больше,
                        # чем знает (ADR-044).
                        "source": r.get("source") or "abop",
                        "reported_by": r.get("reported_by"),
                        "family": r.get("family"),
                        "seconds": (round(float(((r.get("run_metrics") or {}).get("timings") or {})
                                                .get("total_ms") or 0) / 1000, 2) or None),
                        "cost": (r.get("run_metrics") or {}).get("cost") or {}})
        return out
    from .db import _conn
    # op_ids в сводке: по ним считается подтверждение участка прогонами (ADR-044). Список коротких
    # идентификаторов — сводка остаётся лёгкой, тянуть payload целиком ради этого не нужно.
    cols = ("id,agent_id,contract_audit_id,verdict_ok,autonomy_used,hitl_count,created_at,"
            "payload->>'started_by',payload->'run_metrics'->'cost',payload->'op_ids',"
            "payload->>'source',payload->>'reported_by',family,seconds,tokens_total")
    async with _conn() as conn:
        if agent_id:
            cur = await conn.execute(
                f"SELECT {cols} FROM runs WHERE tenant=%s AND agent_id=%s "
                "ORDER BY created_at DESC LIMIT %s", (tenancy.текущий(), agent_id, limit))
        else:
            cur = await conn.execute(
                f"SELECT {cols} FROM runs WHERE tenant=%s ORDER BY created_at DESC LIMIT %s",
                (tenancy.текущий(), limit))
        rows = await cur.fetchall()
    return [{"id": r[0], "agent_id": r[1], "contract_audit_id": r[2], "verdict_ok": r[3],
             "autonomy_used": r[4], "hitl_count": r[5],
             "created_at": r[6].isoformat() if r[6] else None, "started_by": r[7],
             "cost": r[8] or {}, "op_ids": r[9] or [],
             "source": r[10] or "abop", "reported_by": r[11],
             "family": r[12], "seconds": float(r[13]) if r[13] is not None else None,
             "tokens_total": int(r[14]) if r[14] is not None else None}
            for r in rows]


async def стоимости_за_период(since: str, until: str, limit: int = 200000) -> list[dict]:
    """Строки расхода за период [since; until] включительно — вход FinOps-выгрузки (P1-5).

    Читаются ТОЛЬКО управленческие колонки и `run_metrics.cost`, без payload целиком: месячная
    выгрузка не должна тянуть тела сотен прогонов. Границы — даты `YYYY-MM-DD`.
    """
    т = tenancy.текущий()
    if not _has_pg():
        out = []
        for r in _MEM.values():
            if r.get("tenant") != т:
                continue
            день = str(r.get("created_at") or "")[:10]
            if not (since <= день <= until):
                continue
            out.append({"id": r.get("id"), "agent_id": r.get("agent_id"),
                        "family": r.get("family"), "created_at": r.get("created_at"),
                        "started_by": r.get("started_by"),
                        "cost": (r.get("run_metrics") or {}).get("cost") or {},
                        "tokens_total": int((r.get("run_metrics") or {}).get("tokens_total") or 0)})
        out.sort(key=lambda x: x.get("created_at") or "")
        return out[:limit]
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id, agent_id, family, created_at, "
            "payload->'run_metrics'->'cost', payload->>'started_by' "
            "FROM runs WHERE tenant=%s AND created_at >= %s::date "
            "AND created_at < (%s::date + INTERVAL '1 day') "
            "ORDER BY created_at LIMIT %s", (т, since, until, limit))
        rows = await cur.fetchall()
    return [{"id": r[0], "agent_id": r[1], "family": r[2],
             "created_at": r[3].isoformat() if r[3] else None,
             "cost": r[4] or {}, "started_by": r[5]} for r in rows]


async def обновить_доставку(run_id: str, *, hitl_id: str, mode: str, result: str = "") -> bool:
    """Записать исход доставки в прогон: заявка решена — запись больше не «ждёт».

    Правим ТУ запись, которая ссылается на эту заявку (`hitl_id`), а не все: у прогона может быть
    несколько OUT-узлов, и решение по одному ничего не говорит про остальные.

    Читаем и пишем в одной транзакции с `FOR UPDATE`: два решения по разным заявкам одного прогона
    приходят независимо, и без блокировки второе перезаписало бы первое.
    """
    т = tenancy.текущий()
    if not _has_pg():
        строка = _MEM.get(tenancy.ключ_памяти(str(run_id)))
        if not строка:
            return False
        тронули = False
        for d in (строка.get("delivery") or []):
            if str(d.get("hitl_id") or "") == str(hitl_id):
                d["mode"], d["result"] = mode, result[:400]
                d["не_отправлено"] = mode not in ("real", "sent")
                тронули = True
        return тронули
    import json as _json

    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT payload FROM runs WHERE id=%s AND tenant=%s FOR UPDATE", (str(run_id), т))
        строка = await cur.fetchone()
        if not строка:
            return False
        груз = строка[0] or {}
        тронули = False
        for d in (груз.get("delivery") or []):
            if str(d.get("hitl_id") or "") == str(hitl_id):
                d["mode"], d["result"] = mode, str(result)[:400]
                d["не_отправлено"] = mode not in ("real", "sent")
                тронули = True
        if not тронули:
            return False
        await conn.execute("UPDATE runs SET payload=%s WHERE id=%s AND tenant=%s",
                           (_json.dumps(груз, ensure_ascii=False), str(run_id), т))
    return True


async def недавние_с_доставкой(*, дней: int = 30, limit: int = 300) -> list[dict]:
    """Прогоны за период с тем, что нужно сверке бэклога: доставка, находки, участки, ошибки.

    Отдельно от `list_runs`, потому что сводке журнала доставка не нужна, а агенту бэклога нужна
    именно она: «задача создана в Redmine: #123» — самое прямое основание связки. Тянуть payload
    целиком ради этого не надо, поэтому поля достаём точечно.
    """
    т = tenancy.текущий()
    if not _has_pg():
        из = []
        for r in _MEM.values():
            if r.get("tenant") != т:
                continue
            из.append({"id": r.get("id"), "delivery": r.get("delivery") or [],
                       "findings_summary": r.get("findings_summary") or {},
                       "op_ids": r.get("op_ids") or [], "run_metrics": r.get("run_metrics") or {},
                       "soft_errors": r.get("soft_errors") or [],
                       "created_at": r.get("created_at")})
        return из[:limit]
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id, payload->'delivery', payload->'findings_summary', payload->'op_ids', "
            "payload->'run_metrics', payload->'soft_errors', created_at FROM runs "
            "WHERE tenant=%s AND created_at > now() - (%s || ' days')::interval "
            "ORDER BY created_at DESC LIMIT %s", (т, str(int(дней)), int(limit)))
        rows = await cur.fetchall()
    return [{"id": r[0], "delivery": r[1] or [], "findings_summary": r[2] or {},
             "op_ids": r[3] or [], "run_metrics": r[4] or {}, "soft_errors": r[5] or [],
             "created_at": r[6].isoformat() if r[6] else None} for r in rows]


async def get(run_id: str) -> dict | None:
    """Прогон по id — только свой: в нём находки, суммы и выгрузка данных компании."""
    if not _has_pg():
        r = _MEM.get(tenancy.ключ_памяти(run_id))
        return r if r and r.get("tenant") == tenancy.текущий() else None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute("SELECT payload, created_at FROM runs WHERE id=%s AND tenant=%s",
                                 (run_id, tenancy.текущий()))
        r = await cur.fetchone()
    if not r:
        return None
    out = dict(r[0]); out["created_at"] = r[1].isoformat() if r[1] else None
    return out

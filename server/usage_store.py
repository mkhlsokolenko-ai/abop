"""Учёт расхода по событиям (владелец 15.12): чат-запросы и агентные прогоны одним рядом.

Владелец просил статистику расходов в разрезе дней — столбец из агентных сценариев и обычных
запросов чата, в токенах и рублях. Прогоны уже несут cost в run_metrics, а чат-стрим токенов
не писал вовсе. Теперь каждый вызов пишется сюда (sub, модель, токены, рубли по тарифу).
Оценок здесь нет: что прислал провайдер — то и записано; стрим без usage-чанка не записывается
(честнее нуля, чем выдуманное число). Агентные события пишутся из run_exec — ЛИЧНЫЙ расход
по `started_by_sub`; кэш-хит прогона не списывается второй раз (та же политика, что у
вирт-ключей)."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from . import tenancy
from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_events (
    id          BIGSERIAL PRIMARY KEY,
    user_sub    TEXT NOT NULL,
    kind        TEXT NOT NULL,
    model       TEXT NOT NULL DEFAULT '',
    tokens_in   INT NOT NULL DEFAULT 0,
    tokens_out  INT NOT NULL DEFAULT 0,
    rub         DOUBLE PRECISION NOT NULL DEFAULT 0,
    tenant      TEXT NOT NULL DEFAULT 'default',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS usage_events_day_idx ON usage_events (tenant, user_sub, created_at DESC);
"""

_MEM: list[dict] = []          # Фолбэк без Postgres: тот же вид ряда, живёт в процессе


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        for stmt in (s.strip() for s in SCHEMA.split(";")):
            if stmt:
                await conn.execute(stmt)


async def record(user_sub: str, kind: str, model: str, tokens_in: int, tokens_out: int, rub: float) -> None:
    """Записать событие расхода. Учёт не должен ронять ответ: любой сбой молча проглатываем."""
    sub = str(user_sub or "").strip()
    if not sub or not ((tokens_in or 0) or (tokens_out or 0) or (rub or 0)):
        return
    row = {"user_sub": sub, "kind": str(kind or ""), "model": str(model or ""),
           "tokens_in": int(tokens_in or 0), "tokens_out": int(tokens_out or 0),
           "rub": float(rub or 0.0), "tenant": tenancy.текущий(), "at": time.time()}
    if not _has_pg():
        _MEM.append(row)
        return
    from .db import _conn
    try:
        async with _conn() as conn:
            await conn.execute(
                "INSERT INTO usage_events(user_sub,kind,model,tokens_in,tokens_out,rub,tenant) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s)",
                (row["user_sub"], row["kind"], row["model"], row["tokens_in"],
                 row["tokens_out"], row["rub"], row["tenant"]))
    except Exception:  # noqa: BLE001 — не ронять вызов из-за учёта
        pass


async def daily(user_sub: str, days: int = 7) -> dict:
    """Расход по суткам ЭТОГО человека: {«YYYY-MM-DD»: {chat:{токены,руб}, agents:{токены,руб}}}.

    Дни от сегодня назад, пропусков нет — пустой день это честный ноль, а не дыра в оси.
    Памятный фолбэк (без PG) держит только последние 2000 событий — десктоп-однонулевая
    установка увидит свои же свежие события, не всю историю."""
    n = max(1, min(90, int(days or 7)))
    sub = str(user_sub or "").strip()
    ось = {}
    for i in range(n - 1, -1, -1):
        d = (datetime.now(timezone.utc) - timedelta(days=i)).strftime("%Y-%m-%d")
        ось[d] = {"chat": {"токены": 0, "руб": 0.0}, "agents": {"токены": 0, "руб": 0.0}}
    if not sub:
        return {"days": ось, "чат_есть": False}
    ряд: list[tuple[str, str, int, float]] = []
    if _has_pg():
        from .db import _conn
        try:
            async with _conn() as conn:
                cur = await conn.execute(
                    "SELECT to_char(created_at AT TIME ZONE 'UTC','YYYY-MM-DD'), kind, "
                    "SUM(tokens_in+tokens_out), SUM(rub) FROM usage_events "
                    "WHERE user_sub=%s AND tenant=%s AND created_at > now() - make_interval(days => %s) "
                    "GROUP BY 1,2", (sub, tenancy.текущий(), n))
                ряд = [(str(r[0]), str(r[1] or ""), int(r[2] or 0), float(r[3] or 0.0))
                       for r in await cur.fetchall()]
        except Exception:  # noqa: BLE001 — статистика не должна ломать экран
            ряд = []
    else:
        край = time.time() - n * 86400
        for r in _MEM[-2000:]:
            if r["user_sub"] != sub or r["at"] < край:
                continue
            d = datetime.fromtimestamp(r["at"], timezone.utc).strftime("%Y-%m-%d")
            ряд.append((d, r["kind"], r["tokens_in"] + r["tokens_out"], r["rub"]))
    чат_есть = False
    for d, kind, токены, руб in ряд:
        ячейка = ось.get(d)
        слот = ячейка and (ячейка.get("chat" if kind == "chat" else "agents"))
        if not слот:
            continue
        слот["токены"] += токены
        слот["руб"] += round(руб, 4)
        if kind == "chat" and токены:
            чат_есть = True
    события = await _events(sub, n)
    return {"days": ось, "чат_есть": чат_есть, "events": события}


async def _events(user_sub: str, days: int, limit: int = 60) -> list[dict]:
    """Свежие события расхода одного человека — для перечня под статистикой."""
    ряд: list[tuple[str, str, str, int, float, str]] = []
    if _has_pg():
        from .db import _conn
        try:
            async with _conn() as conn:
                cur = await conn.execute(
                    "SELECT kind, model, tokens_in, tokens_out, rub, "
                    "to_char(created_at AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI') FROM usage_events "
                    "WHERE user_sub=%s AND tenant=%s AND created_at > now() - make_interval(days => %s) "
                    "ORDER BY created_at DESC LIMIT %s", (user_sub, tenancy.текущий(), days, int(limit)))
                ряд = [(str(r[0]), str(r[1] or ""), int(r[2] or 0), int(r[3] or 0),
                        float(r[4] or 0.0), str(r[5] or "")) for r in await cur.fetchall()]
        except Exception:  # noqa: BLE001
            ряд = []
    else:
        край = time.time() - days * 86400
        ряд = [(r["kind"], r["model"], r["tokens_in"], r["tokens_out"], r["rub"],
                datetime.fromtimestamp(r["at"], timezone.utc).strftime("%Y-%m-%d %H:%M"))
               for r in list(_MEM)[-limit:] if r["user_sub"] == user_sub and r["at"] >= край]
    out = []
    for kind, model, ti, to, руб, когда in ряд:
        out.append({"kind": kind, "model": model, "tokens": ti + to, "rub": round(руб, 2), "at": когда})
    return out

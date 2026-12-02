# -*- coding: utf-8 -*-
"""Заявки подтверждения со сроком и единственным ответом (FR-3, ADR-087).

Первая версия HITL жила в очереди чата без времени жизни: заявка могла висеть
вечно, второй клик не отличался от первого, а подзадачи отделов заявок не имели
вовсе (HITL знал только команды коннектора). Ядро здесь:

- approval_id и срок жизни (по умолчанию 24 ч, правило FR-3);
- «первый ответ побеждает» — атомарным UPDATE по статусу open, дубль физически
  не может стать вторым решением;
- просрочка отменяет ПОДЗАДАЧУ с причиной, но не действие: оно остаётся
  заблокированным до новой заявки — срок снимает запрос, а не запрет.

Правила — данные: срок по умолчанию читается из env ABOP_APPROVAL_TTL_SEC
(86400), меняется без деплоя.
"""
from __future__ import annotations

import os
import time as _time

from . import audit_store

SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_requests (
    approval_id TEXT PRIMARY KEY,
    job_id      TEXT NOT NULL DEFAULT '',
    dispatch_id TEXT NOT NULL DEFAULT '',
    subtask_id  TEXT NOT NULL DEFAULT '',
    kind        TEXT NOT NULL DEFAULT 'subtask',
    subject     TEXT NOT NULL DEFAULT '',
    created_by  TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    answered_by TEXT,
    answered_at TIMESTAMPTZ,
    answer      TEXT,
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS approval_requests_open ON approval_requests (status, expires_at);
CREATE INDEX IF NOT EXISTS approval_requests_job ON approval_requests (job_id, kind);
-- ADR-087 объявил колонку «заведённой заранее»; на проде таблица уже существует —
-- CREATE IF NOT EXISTS колонку не добавит, поэтому ALTER (миграция беззаботная).
ALTER TABLE approval_requests ADD COLUMN IF NOT EXISTS dispatch_id TEXT NOT NULL DEFAULT '';
"""

_TTL = max(60, int(os.getenv("ABOP_APPROVAL_TTL_SEC", "86400")))
_MEM: dict[str, dict] = {}


def _has_pg() -> bool:
    from .config import settings
    return bool(settings.pg_dsn)


def ttl_по_умолчанию() -> int:
    return _TTL


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


def _row(r, cols) -> dict:
    d = dict(zip(cols, r))
    for k in ("created_at", "expires_at", "answered_at"):
        d[k] = str(d.get(k) or "") or None
    return d


async def создать(*, job_id: str = "", subtask_id: str = "", dispatch_id: str = "",
                  kind: str = "subtask", subject: str = "", кем: str = "система",
                  ttl: int | None = None, payload: dict | None = None) -> dict:
    """Открыть заявку. Идемпотентно: открытая заявка того же задания возвращается,
    а не плодится — повторное событие ожидания не создаёт вторую очередь."""
    import json as _json
    import secrets as _secrets
    ttl = ttl or _TTL
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT approval_id,job_id,subtask_id,kind,subject,created_by,created_at,expires_at,status "
                "FROM approval_requests WHERE job_id=%s AND kind=%s AND status='open' LIMIT 1",
                (str(job_id or ""), kind))
            r = await cur.fetchone()
            if r:
                return _row(r, ("approval_id", "job_id", "subtask_id", "kind", "subject",
                                "created_by", "created_at", "expires_at", "status"))
            aid = "APR-" + _secrets.token_hex(4)
            expires = f"now() + interval '{int(ttl)} seconds'"
            await conn.execute(
                "INSERT INTO approval_requests(approval_id,job_id,subtask_id,dispatch_id,kind,subject,created_by,expires_at,payload) "
                f"VALUES(%s,%s,%s,%s,%s,%s,%s,{expires},%s)",
                (aid, str(job_id or ""), str(subtask_id or ""), str(dispatch_id or ""), kind, subject[:300], кем,
                 _json.dumps(payload or {}, ensure_ascii=False)))
            cur = await conn.execute(
                "SELECT approval_id,job_id,subtask_id,kind,subject,created_by,created_at,expires_at,status "
                "FROM approval_requests WHERE approval_id=%s", (aid,))
            return _row(await cur.fetchone(), ("approval_id", "job_id", "subtask_id", "kind",
                                               "subject", "created_by", "created_at", "expires_at", "status"))
    key = str(job_id or "") + "|" + kind
    for з in _MEM.values():
        if з["job_id"] + "|" + з["kind"] == key and з["status"] == "open":
            return dict(з)
    aid = "APR-" + _secrets.token_hex(4)
    now = _time.time()
    _MEM[aid] = {"approval_id": aid, "job_id": str(job_id or ""), "subtask_id": str(subtask_id or ""),
                 "dispatch_id": str(dispatch_id or ""),
                 "kind": kind, "subject": subject[:300], "created_by": кем,
                 "created_at": now, "expires_at": now + ttl, "status": "open",
                 "answered_by": None, "answered_at": None, "answer": None, "payload": payload or {}}
    return dict(_MEM[aid])


async def ответить(approval_id: str, ответ: str, кем: str) -> dict | None:
    """Ответить. Первый ответ побеждает: атомарная смена open → answered; всё,
    что пришло позже (дубль клика, второй канал), получает None, а не второй исход."""
    ответ = str(ответ or "").strip().lower()
    if ответ not in ("approve", "deny", "одобрить", "отклонить"):
        return {"ошибка": "ответ не понят: approve | deny"}
    ответ = "deny" if ответ in ("deny", "отклонить") else "approve"
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "UPDATE approval_requests SET status='answered', answer=%s, answered_by=%s, answered_at=now() "
                "WHERE approval_id=%s AND status='open' RETURNING approval_id,subtask_id,kind,status,answer",
                (ответ, кем, approval_id))
            r = await cur.fetchone()
            return _row(r, ("approval_id", "subtask_id", "kind", "status", "answer")) if r else None
    з = _MEM.get(approval_id)
    if not з or з["status"] != "open":
        return None
    з.update(status="answered", answer=ответ, answered_by=кем, answered_at=_time.time())
    return dict(з)


async def просроченные() -> list[dict]:
    """Закрыть истёкшие открытые заявки. Возвращает их списком — вызывающий решает,
    что отменять (подзадачу), а что просто убрать из очереди."""
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "UPDATE approval_requests SET status='expired' "
                "WHERE status='open' AND expires_at < now() "
                "RETURNING approval_id,job_id,subtask_id,kind,subject")
            return [_row(r, ("approval_id", "job_id", "subtask_id", "kind", "subject"))
                    for r in await cur.fetchall()]
    now = _time.time()
    вышли = []
    for з in _MEM.values():
        if з["status"] == "open" and з["expires_at"] < now:
            з["status"] = "expired"
            вышли.append(dict(з))
    return вышли


async def список(только_открытые: bool = True) -> list[dict]:
    if _has_pg():
        from .db import _conn
        cols = ("approval_id", "job_id", "subtask_id", "kind", "subject", "created_by",
                "created_at", "expires_at", "status", "answered_by", "answered_at", "answer")
        sql = f"SELECT {','.join(cols)} FROM approval_requests "
        if только_открытые:
            sql += "WHERE status='open' "
        sql += "ORDER BY expires_at LIMIT 200"
        async with _conn() as conn:
            cur = await conn.execute(sql)
            return [_row(r, cols) for r in await cur.fetchall()]
    значения = sorted(_MEM.values(), key=lambda з: з["expires_at"])
    return [dict(з) for з in значения if not только_открытые or з["status"] == "open"]


async def закрыть_просроченные() -> list[dict]:
    """Один проход: истёкшая заявка отменяет свою подзадачу с причиной; действие остаётся
    заблокированным — новую заявку просит тот, кому нужен результат. Отдельна от цикла,
    чтобы судьбу просрочки можно было проверить тестом."""
    from . import dept_tasks
    отменены = []
    for з in await просроченные():
        if з.get("subtask_id"):
            await dept_tasks.обновить_подзадачу(
                з["subtask_id"], статус="отменена",
                причины=[f"срок заявки {з['approval_id']} истёк — действие осталось "
                         "заблокированным, запросите подтверждение заново"])
            await audit_store.record("система", "dept.approval.expired", з["subtask_id"],
                                     {"заявка": з["approval_id"], "задание": з.get("job_id")})
            отменены.append(з)
    return отменены


async def убрать_просроченные(период: int = 300) -> None:  # pragma: no cover — цикл фоновый
    """Фоновая уборка просроченных заявок (FR-3): цикл поверх одного прохода."""
    import asyncio as _asyncio
    while True:
        try:
            await закрыть_просроченные()
        except Exception:  # noqa: BLE001 — цикл не умирает
            import logging
            logging.getLogger("abop.approvals").exception("уборка просроченных заявок")
        await _asyncio.sleep(период)

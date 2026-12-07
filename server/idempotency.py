# -*- coding: utf-8 -*-
"""Идемпотентность мутаций по `X-Request-ID` (P2-3, реплей ответа).

Коннектор или интеграция, повторяющая POST после таймаута, не должна создать вторую сущность
или второй заказ. Правило: клиент присылает `X-Request-ID` (уникальный на попытку) — первый
запрос исполняется, ОТВЕТ запоминается (status, тело, заголовки); повтор с тем же ID в течение
суток получает ТОТ ЖЕ ответ с `X-Idempotent-Replay: 1`, и обработчик второй раз не вызывается.

Границы (осознанные):
  * только мутации: POST/PUT/PATCH/DELETE и только `/api/*`, `/scim/*`;
  * только JSON-ответы до `MAX_BODY` (SSE/стримы и бинарники не кэшируются — там реплей
    бессмыслен, а буферизация вредна);
  * ключ включает хэш Authorization: чужой токен с тем же Request-ID не получит чужой ответ;
  * конкурентный дубль (первый ещё исполняется) получает 409 `X-Idempotent: pending` —
    честнее, чем молча выполнить дважды;
  * TTL 24 ч, ленивая чистка.
Без заголовка поведение не меняется — фича только для тех, кто её просит.
"""
from __future__ import annotations

import hashlib
import json
import time

from fastapi import Request
from starlette.responses import Response

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS idempotency_keys (
    key         TEXT PRIMARY KEY,
    state       TEXT NOT NULL DEFAULT 'pending',   -- pending | done
    status      INT,
    body        BYTEA,
    headers     JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_idem_exp ON idempotency_keys (expires_at);
"""

TTL_SEC = 24 * 3600
PENDING_TTL_SEC = 600          # резерв без результата старше 10 минут считаем брошенным
MAX_BODY = 256 * 1024
_МУТАЦИИ = {"POST", "PUT", "PATCH", "DELETE"}
_ПУТИ = ("/api/", "/scim/")
_MEM: dict[str, dict] = {}
# JSON-подобные типы, чей ответ можно реплеить. SCIM отдаёт application/scim+json — первый
# прогон live-проверки это поймал: фильтр «только application/json» пропускал SCIM мимо кэша,
# и повтор честно исполнялся второй раз (Keycloak отбивал дубль своим 409 — похоже на наш,
# но это был не реплей).
_JSON_TYPES = ("application/json", "application/scim+json", "application/problem+json")


def _json_тип(ctype: str) -> bool:
    c = (ctype or "").lower()
    return any(c.startswith(t) for t in _JSON_TYPES)


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


def _ключ(request: Request, rid: str) -> str:
    auth = request.headers.get("authorization") or ""
    сырьё = "|".join([request.method, request.url.path, rid, hashlib.sha256(auth.encode()).hexdigest()])
    return hashlib.sha256(сырьё.encode()).hexdigest()


def _свежая(rec: dict) -> bool:
    return float(rec.get("expires") or 0) > time.time()


async def _забрать(key: str) -> dict | None:
    """Читает запись. Вызывается ДО исполнения: pending → 409, done → реплей."""
    if not _has_pg():
        rec = _MEM.get(key)
        if rec and _свежая(rec):
            return dict(rec)
        _MEM.pop(key, None)
        return None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT state,status,body,headers,extract(epoch from expires_at)::float "
            "FROM idempotency_keys WHERE key=%s AND expires_at > now()", (key,))
        r = await cur.fetchone()
    if not r:
        return None
    return {"state": r[0], "status": r[1], "body": bytes(r[2] or b""),
            "headers": r[3] or {}, "expires": float(r[4] or 0)}


async def _резерв(key: str) -> bool:
    """True — резерв наш (исполняем); False — уже есть запись (гонка/повтор)."""
    if not _has_pg():
        if key in _MEM and _свежая(_MEM[key]):
            return False
        _MEM[key] = {"state": "pending", "expires": time.time() + TTL_SEC}
        return True
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "INSERT INTO idempotency_keys(key,state,expires_at) VALUES(%s,'pending',now()+make_interval(secs=>%s)) "
            "ON CONFLICT (key) DO UPDATE SET "
            "  state='pending', expires_at=now()+make_interval(secs=>%s) "
            "WHERE idempotency_keys.state='pending' "
            "  AND idempotency_keys.created_at < now() - make_interval(secs=>%s) "
            "RETURNING key",
            (key, TTL_SEC, TTL_SEC, PENDING_TTL_SEC))
        r = await cur.fetchone()
    return bool(r)


async def _сохранить(key: str, status: int, body: bytes, headers: dict) -> None:
    if not _has_pg():
        _MEM[key] = {"state": "done", "status": status, "body": body, "headers": headers,
                     "expires": time.time() + TTL_SEC}
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "UPDATE idempotency_keys SET state='done', status=%s, body=%s, headers=%s::jsonb, "
            "expires_at=now()+make_interval(secs=>%s) WHERE key=%s",
            (status, body, json.dumps(headers, ensure_ascii=False), TTL_SEC, key))
        # ленивая чистка: раз на запись, когда истёкших накопилось много
        await conn.execute("DELETE FROM idempotency_keys WHERE expires_at < now()")


async def _снять_резерв(key: str) -> None:
    """Ответ не кэшируемый (стрим/большое) или обработчик упал — резерв снимаем, чтобы повтор
    мог исполниться заново."""
    if not _has_pg():
        _MEM.pop(key, None)
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute("DELETE FROM idempotency_keys WHERE key=%s AND state='pending'", (key,))


def middleware(app):
    @app.middleware("http")
    async def _idempotency(request: Request, call_next):
        rid = (request.headers.get("x-request-id") or "").strip()
        path = request.url.path
        if (not rid or request.method not in _МУТАЦИИ
                or not any(path.startswith(p) for p in _ПУТИ)
                or "stream" in path
                or "text/event-stream" in (request.headers.get("accept") or "")):
            return await call_next(request)
        key = _ключ(request, rid)
        рекорд = await _забрать(key)
        if рекорд is not None:
            if рекорд.get("state") == "done":
                try:
                    from . import observability as _obs
                    _obs.inc("abop_idempotent_replays_total", path=path)
                    _obs.log_event("info", "idempotent.replay", path=path, request_id=rid)
                except Exception:  # noqa: BLE001 — наблюдаемость не должна ломать реплей
                    pass
                return Response(content=рекорд.get("body") or b"",
                                status_code=int(рекорд.get("status") or 200),
                                headers={**(рекорд.get("headers") or {}),
                                         "X-Idempotent-Replay": "1"})
            # pending: первый запрос ещё исполняется — честный 409, а не двойное действие
            return Response(content=json.dumps({"detail": "запрос с этим X-Request-ID уже исполняется",
                                                "request_id": rid}, ensure_ascii=False),
                            status_code=409, media_type="application/json",
                            headers={"X-Idempotent": "pending"})
        if not await _резерв(key):
            # гонка: кто-то успел раньше — отвечаем как повтор
            рекорд = await _забрать(key)
            if рекорд and рекорд.get("state") == "done":
                return Response(content=рекорд.get("body") or b"",
                                status_code=int(рекорд.get("status") or 200),
                                headers={**(рекорд.get("headers") or {}), "X-Idempotent-Replay": "1"})
            return Response(content='{"detail":"запрос с этим X-Request-ID уже исполняется"}',
                            status_code=409, media_type="application/json",
                            headers={"X-Idempotent": "pending"})
        try:
            resp = await call_next(request)
        except Exception:
            await _снять_резерв(key)
            raise
        ctype = resp.headers.get("content-type") or ""
        if (not _json_тип(ctype) or resp.status_code >= 500
                or resp.status_code in (401, 403)):
            await _снять_резерв(key)          # стрим/бинарник/сбой/отказ доступа — не кэшируем
            return resp
        # Собираем тело маленьких JSON-ответов, не ломая заголовки
        тело = b""
        async for кусок in resp.body_iterator:
            тело += кусок if isinstance(кусок, (bytes, bytearray)) else str(кусок).encode()
            if len(тело) > MAX_BODY:
                await _снять_резерв(key)
                return Response(content=тело, status_code=resp.status_code,
                                headers=dict(resp.headers))
        заголовки = {k: v for k, v in resp.headers.items()
                     if k.lower() not in ("content-length", "transfer-encoding")}
        await _сохранить(key, resp.status_code, тело, заголовки)
        return Response(content=тело, status_code=resp.status_code, headers=заголовки)

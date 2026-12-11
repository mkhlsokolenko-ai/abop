# -*- coding: utf-8 -*-
"""Состояние синка источников БЗ (knowledge_sync) — Postgres + фолбэк в память.

Фаза 2 §5.14: документы Outline льются в корпуса sLAVA. Чтобы синк был повторяемым
(а не «залили дважды — получили дубли чанков»), по каждому документу источника
помним версию: Outline отдаёт updatedAt, чекпоинт — ровно он. Изменился документ —
заливаем заново (upsert в sLAVA по filename-ключу), не изменился — не трогаем.

`knowledge_sync{source, doc_id, collection, title, version, synced_at}` — PK (source, doc_id).
"""
from __future__ import annotations

from . import tenancy
from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_sync (
    source     TEXT NOT NULL,          -- 'outline' | другие источники фазы 2+
    doc_id     TEXT NOT NULL,          -- id документа в источнике
    collection TEXT NOT NULL,          -- куда лег в sLAVA (slava_fam_* / общий)
    title      TEXT,
    version    TEXT,                   -- updatedAt источника на момент синка
    synced_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""
SCHEMA += tenancy.миграция_ключа("knowledge_sync", "source", "doc_id")

_MEM: dict[str, dict] = {}


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


def _ключ(source: str, doc_id: str) -> str:
    return tenancy.ключ_памяти(source + "|" + doc_id)


def _row(r) -> dict:
    return {"source": r[0], "doc_id": r[1], "collection": r[2], "title": r[3],
            "version": r[4], "synced_at": r[5].isoformat() if r[5] else None}


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


async def чекпоинт(source: str, doc_id: str) -> dict | None:
    """Последняя залитая версия документа (None — синка не было)."""
    if not _has_pg():
        v = _MEM.get(_ключ(source, doc_id))
        return dict(v) if v else None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT source,doc_id,collection,title,version,synced_at FROM knowledge_sync "
            "WHERE source=%s AND doc_id=%s AND tenant=%s",
            (source, doc_id, tenancy.текущий()))
        r = await cur.fetchone()
        return _row(r) if r else None


async def записать(source: str, doc_id: str, *, collection: str, title: str, version: str) -> None:
    if not _has_pg():
        _MEM[_ключ(source, doc_id)] = {"source": source, "doc_id": doc_id, "collection": collection,
                                       "title": title, "version": version,
                                       "synced_at": _сейчас()}
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO knowledge_sync(tenant,source,doc_id,collection,title,version,synced_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,now()) "
            "ON CONFLICT (tenant,source,doc_id) DO UPDATE SET collection=%s, title=%s, "
            "version=%s, synced_at=now()",
            (tenancy.текущий(), source, doc_id, collection, title, version,
             collection, title, version))


async def сводка(source: str) -> dict:
    """Документов залито / когда последний синк — для витрины источников."""
    if not _has_pg():
        ряды = [v for k, v in _MEM.items() if k.startswith(tenancy.ключ_памяти(source + "|"))]
        return {"документов": len(ряды),
                "последний": max((v["synced_at"] for v in ряды), default=None)}
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT count(*), max(synced_at) FROM knowledge_sync WHERE source=%s AND tenant=%s",
            (source, tenancy.текущий()))
        r = await cur.fetchone()
        return {"документов": int(r[0] or 0), "последний": r[1].isoformat() if r[1] else None}


def _сейчас() -> str:
    from datetime import datetime
    return datetime.now().isoformat(timespec="seconds")

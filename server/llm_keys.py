# -*- coding: utf-8 -*-
"""Виртуальные ключи LLM (§5.7, мокап scr-llm «виртуальные ключи»).

Ключ — атрибуция и дневной бюджет прогонов: у владельца может быть несколько ключей
(«пилот 1С», «личные эксперименты»), каждый со своим лимитом ₽/день. Наружу выходит
только вирт-ключ — реальные ключи провайдеров остаются внутри контура. Факт трат по
ключу пишется в `llm_spend_log` (scope 'key') — тот же журнал, что у лимитов скоупов,
поэтому окно суток одно на всех, а «сброс окна» админ-ручкой сбрасывает и ключи.

Границы v1 (проговорены в карточках экрана): владелец ключа — тот, кто его выдал
(выдать «на другого» — следующий шаг, когда появится внешний эндпоинт §5.8);
атрибуция — запуски прогонов, чат остаётся на пользователе; строка ключа показывается
один раз — хранится только хэш (канон `channel_tokens`).
"""
from __future__ import annotations

import hashlib
import secrets

ОКНО_СУТКИ = 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_keys (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    key_hash      TEXT NOT NULL,
    sub           TEXT NOT NULL,
    owner_name    TEXT NOT NULL DEFAULT '',
    department    TEXT NOT NULL DEFAULT '',
    limit_rub_day NUMERIC,
    active        BOOL NOT NULL DEFAULT true,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_used_at  TIMESTAMPTZ
);
"""

_MEM: dict[str, dict] = {}          # стенд без PG: ключи в памяти
_MEM_SPEND: dict[str, float] = {}   # и траты за окно тоже (прод пишет в llm_spend_log)


def _has_pg() -> bool:
    from .config import settings
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)
        # §5.6: пул у ключа появился позже таблицы — на проде колонку добавляем на месте.
        await conn.execute("ALTER TABLE llm_keys ADD COLUMN IF NOT EXISTS pool TEXT NOT NULL DEFAULT ''")


def _хэш(строка: str) -> str:
    return hashlib.sha256(строка.encode("utf-8")).hexdigest()


def _строка_ключа() -> str:
    return "vk-" + secrets.token_hex(12)


def _день_лимита(запись: dict) -> float:
    try:
        return float(запись.get("limit_rub_day") or 0)
    except (TypeError, ValueError):
        return 0.0


# ── выдача и поиск ─────────────────────────────────────────────────────────────────────────────

async def выдать(u: dict, name: str, limit_rub_day: float | None, pool: str = "") -> dict:
    """Завести ключ. Строка возвращается ОДИН раз — дальше её знает только владелец."""
    строка = _строка_ключа()
    rec = {"id": "vk-" + secrets.token_hex(4),
           "name": name[:80], "key_hash": _хэш(строка),
           "sub": str(u.get("sub") or ""), "owner_name": str(u.get("name") or u.get("sub") or ""),
           "department": str(u.get("department") or ""),
           "limit_rub_day": float(limit_rub_day) if limit_rub_day else None,
           "pool": str(pool or "")[:80],
           "active": True, "created_at": "", "last_used_at": ""}
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(
                "INSERT INTO llm_keys(id,name,key_hash,sub,owner_name,department,limit_rub_day,pool,active) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (rec["id"], rec["name"], rec["key_hash"], rec["sub"], rec["owner_name"],
                 rec["department"], rec["limit_rub_day"], rec["pool"], True))
    else:
        _MEM[rec["id"]] = dict(rec)
    out = dict(rec)
    out["key"] = строка          # единственный раз наружу
    return out


async def найти(id_: str) -> dict | None:
    if not str(id_ or "").strip():
        return None
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT id,name,sub,owner_name,department,limit_rub_day,active,created_at,last_used_at,pool "
                "FROM llm_keys WHERE id=%s", (str(id_),))
            r = await cur.fetchone()
        if not r:
            return None
        return {"id": r[0], "name": r[1], "sub": r[2], "owner_name": r[3], "department": r[4],
                "limit_rub_day": float(r[5]) if r[5] is not None else None, "active": bool(r[6]),
                "created_at": str(r[7] or ""), "last_used_at": str(r[8] or ""), "pool": str(r[9] or "")}
    rec = _MEM.get(str(id_))
    return dict(rec) if rec else None


async def найти_по_хэшу(хэш: str) -> dict | None:
    """Ключ по хэшу строки — вход внешнего эндпоинта §5.8 (Bearer vk-…): строку не
    храним, находим запись хэшем. Не активен — не найден: отозванный ключ отвергается."""
    хэш = str(хэш or "").strip()
    if not хэш:
        return None
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT id,name,sub,owner_name,department,limit_rub_day,active,pool "
                "FROM llm_keys WHERE key_hash=%s AND active", (хэш,))
            r = await cur.fetchone()
        if not r:
            return None
        return {"id": r[0], "name": r[1], "sub": r[2], "owner_name": r[3], "department": r[4],
                "limit_rub_day": float(r[5]) if r[5] is not None else None, "active": True,
                "pool": str(r[7] or "")}
    for rec in _MEM.values():
        if rec.get("key_hash") == хэш and rec.get("active"):
            return dict(rec)
    return None


async def перевести_на_пул(id_: str, pool: str, u: dict) -> bool:
    """Смена пула ключа (владелец или админ): маршрут внешних вызовов этого ключа."""
    rec = await найти(id_)
    if not rec or not rec.get("active"):
        return False
    if str(u.get("sub") or "") != rec["sub"] and str(u.get("level") or "") != "admin":
        return False
    pool = str(pool or "")[:80]
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute("UPDATE llm_keys SET pool=%s WHERE id=%s", (pool, id_))
    else:
        _MEM[id_]["pool"] = pool
    return True


async def видимые(u: dict) -> list[dict]:
    """Кому какие ключи видеть: свои — всем; отдел — менеджеру; всё — админу."""
    rows = await _все()
    уровень = str(u.get("level") or "")
    отдел = str(u.get("department") or "")
    sub = str(u.get("sub") or "")
    if уровень == "admin":
        видимые_ = rows
    elif уровень in ("manager", "support"):
        видимые_ = [r for r in rows if r["sub"] == sub or r["department"] == отдел]
    else:
        видимые_ = [r for r in rows if r["sub"] == sub]
    out = []
    for r in видимые_:
        v = dict(r)
        v.pop("key_hash", None)
        v["потрачено_за_день"] = round(await потрачено_за_день(r["id"]), 2)
        out.append(v)
    return out


async def _все() -> list[dict]:
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT id,name,sub,owner_name,department,limit_rub_day,active,created_at,last_used_at,pool "
                "FROM llm_keys ORDER BY created_at DESC LIMIT 300")
            rs = await cur.fetchall()
        return [{"id": r[0], "name": r[1], "sub": r[2], "owner_name": r[3], "department": r[4],
                 "limit_rub_day": float(r[5]) if r[5] is not None else None, "active": bool(r[6]),
                 "created_at": str(r[7] or ""), "last_used_at": str(r[8] or ""),
                 "pool": str(r[9] or "")} for r in rs]
    return [dict(v) for v in _MEM.values()]


# ── траты: тот же журнал, что у лимитов скоупов ────────────────────────────────────────────────

async def потрачено_за_день(id_: str) -> float:
    if _has_pg():
        from . import model_pools as mp
        return await mp.потрачено("key", id_, ОКНО_СУТКИ)
    return float(_MEM_SPEND.get(id_, 0.0))


async def списать(id_: str, руб: float, run_id: str = "") -> None:
    """Факт потраченного ключом — основа его дневного лимита. Пишем всегда, как и
    журнал скоупов: без записи лимит считается по домыслу."""
    if руб <= 0:
        return
    if _has_pg():
        from . import model_pools as mp
        await mp.записать_трату(руб=руб, scope_kind="key", scope_id=id_, run_id=run_id)
    else:
        _MEM_SPEND[id_] = _MEM_SPEND.get(id_, 0.0) + float(руб)


async def исчерпан(запись: dict) -> bool:
    лимит = _день_лимита(запись)
    if лимит <= 0:
        return False
    return (await потрачено_за_день(запись["id"])) >= лимит


async def доступен(id_: str, u: dict) -> dict | None:
    """Ключ для запуска: существует, активен, и этот человек имеет право им списывать
    (владелец или коллега по отделу — как видимость, но без admin-обхода: админ
    запускает СВОИ прогоны, чужой ключ ему брать незачем)."""
    rec = await найти(id_)
    if not rec or not rec.get("active"):
        return None
    sub = str(u.get("sub") or "")
    if rec["sub"] == sub:
        return rec
    отдел = str(u.get("department") or "")
    if отдел and rec.get("department") == отдел:
        return rec
    return None


async def отозвать(id_: str, u: dict) -> bool:
    """Владелец (или админ) гасит ключ: новые запуски по нему отвергаются, история
    трат остаётся — это журнал, а не украшение. Повторный отзыв не ок: состояние
    должно быть видно, а не молча проглатываться."""
    rec = await найти(id_)
    if not rec or not rec.get("active"):
        return False
    sub = str(u.get("sub") or "")
    if sub != rec["sub"] and str(u.get("level") or "") != "admin":
        return False
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute("UPDATE llm_keys SET active=false WHERE id=%s", (id_,))
    else:
        _MEM[id_]["active"] = False
    return True


async def отметить_использование(id_: str) -> None:
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute("UPDATE llm_keys SET last_used_at=now() WHERE id=%s", (id_,))
    elif id_ in _MEM:
        import datetime as _dt
        _MEM[id_]["last_used_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()

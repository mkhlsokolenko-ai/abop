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
import time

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
    last_used_at  TIMESTAMPTZ,
    till          DATE                       # G9 плана прав: последний день действия ключа (срок выдачи)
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
        # R-04 (16.12): модельный allowlist на ключе — политика шлюза (llm_policy).
        await conn.execute("ALTER TABLE llm_keys ADD COLUMN IF NOT EXISTS allowed_models JSONB "
                           "NOT NULL DEFAULT '[]'::jsonb")
        # G9 плана прав (20.12): срок ключа — последний день действия; пусто = ключ выдан до сроков
        await conn.execute("ALTER TABLE llm_keys ADD COLUMN IF NOT EXISTS till DATE")


# кортеж имён (R-04 фикс: строка ломала _строка — .index давал позицию СИМВОЛА
# в строке, а не колонки, keyed-доступ падал IndexError на проде)
_КОЛОНКИ = ("id", "name", "sub", "owner_name", "department", "limit_rub_day",
            "active", "created_at", "last_used_at", "pool", "allowed_models", "till")
_SQL_КОЛОНКИ = ", ".join(_КОЛОНКИ)


def _строка(r, ключи: tuple) -> dict:
    """Одна строка таблицы → dict (единый маппинг для всех SELECT)."""
    ам = r[ключи.index("allowed_models")] if "allowed_models" in ключи else []
    if isinstance(ам, str):        # jsonb через TEXT-каст/память
        import json as _json
        try:
            ам = _json.loads(ам or "[]")
        except ValueError:
            ам = []
    return {"id": r[0], "name": r[1], "sub": r[2], "owner_name": r[3], "department": r[4],
            "limit_rub_day": float(r[5]) if r[5] is not None else None, "active": bool(r[6]),
            "created_at": str(r[7] or ""), "last_used_at": str(r[8] or ""),
            "pool": str(r[9] or ""), "allowed_models": [str(m) for m in (ам or [])],
            "till": str(r[-1] or "")[:10] if "till" in ключи else ""}


def истёк(запись: dict, *, сегодня=None) -> bool:
    """Срок ключа прошёл (G9): `till` — последний день действия. Ключ без срока не стареет — так жили
    все ключи до гейта `keys`."""
    до = str((запись or {}).get("till") or "")[:10]
    if not до:
        return False
    if сегодня is None:
        import datetime as _dt
        сегодня = _dt.date.today()
    return str(сегодня) > до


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

async def выдать(u: dict, name: str, limit_rub_day: float | None, pool: str = "",
                 allowed_models: list[str] | None = None, till: str = "") -> dict:
    """Завести ключ. Строка возвращается ОДИН раз — дальше её знает только владелец.
    allowed_models (R-04) — модельный allowlist ключа; пусто = ключ не сужает политику.
    till (G9 плана прав) — последний день действия, ISO-дата; пусто — без срока (так выдали все ключи
    до гейта `keys`; дальше срок обязателен — `routes/llm_keys.выдать`)."""
    строка = _строка_ключа()
    import json as _json
    модели = [str(m or "").strip() for m in (allowed_models or []) if str(m or "").strip()]
    rec = {"id": "vk-" + secrets.token_hex(4),
           "name": name[:80], "key_hash": _хэш(строка),
           "sub": str(u.get("sub") or ""), "owner_name": str(u.get("name") or u.get("sub") or ""),
           "department": str(u.get("department") or ""),
           "limit_rub_day": float(limit_rub_day) if limit_rub_day else None,
           "pool": str(pool or "")[:80],
           "allowed_models": list(dict.fromkeys(модели)),
           "active": True, "created_at": "", "last_used_at": "", "till": str(till or "")[:10]}
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(
                "INSERT INTO llm_keys(id,name,key_hash,sub,owner_name,department,limit_rub_day,pool,"
                "allowed_models,active,till) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)",
                (rec["id"], rec["name"], rec["key_hash"], rec["sub"], rec["owner_name"],
                 rec["department"], rec["limit_rub_day"], rec["pool"],
                 _json.dumps(rec["allowed_models"]), True, rec["till"] or None))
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
                f"SELECT {_SQL_КОЛОНКИ} FROM llm_keys WHERE id=%s", (str(id_),))
            r = await cur.fetchone()
        if not r:
            return None
        return _строка(r, _КОЛОНКИ)
    rec = _MEM.get(str(id_))
    return dict(rec) if rec else None


async def найти_по_хэшу(хэш: str) -> dict | None:
    """Ключ по хэшу строки — вход внешнего эндпоинта §5.8 (Bearer vk-…): строку не
    храним, находим запись хэшем. Не активен — не найден: отозванный ключ отвергается;
    с истёкшим сроком (`till` прошёл, G9) — то же."""
    хэш = str(хэш or "").strip()
    if not хэш:
        return None
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                f"SELECT {_SQL_КОЛОНКИ} FROM llm_keys WHERE key_hash=%s AND active "
                "AND (till IS NULL OR till >= CURRENT_DATE)", (хэш,))
            r = await cur.fetchone()
        if not r:
            return None
        return _строка(r, _КОЛОНКИ)
    for rec in _MEM.values():
        if rec.get("key_hash") == хэш and rec.get("active") and not истёк(rec):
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
        v["истёк"] = истёк(r)
        v["потрачено_за_день"] = round(await потрачено_за_день(r["id"]), 2)
        out.append(v)
    return out


async def _все() -> list[dict]:
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                f"SELECT {_SQL_КОЛОНКИ} FROM llm_keys ORDER BY created_at DESC LIMIT 300")
            rs = await cur.fetchall()
        return [_строка(r, _КОЛОНКИ) for r in rs]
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
        rec = await найти(id_)
        if rec:
            from . import llm_policy as _lp
            _lp.алерт_80(id_, await потрачено_за_день(id_), rec.get("limit_rub_day"))
    else:
        _MEM_SPEND[id_] = _MEM_SPEND.get(id_, 0.0) + float(руб)


# ── R-04: атомарные квоты — резерв/довыплата в advisory-lock транзакции (анти-R11) ───────────

class QuotaExceeded(Exception):
    """Дневной лимит ключа: отказ ДО upstream. Лечится решением человека (поднять лимит
    или ждать окна) — другой моделью не лечится."""
    def __init__(self, id_: str, name: str, limit_rub_day: float, retry_after: int):
        self.retry_after = retry_after
        super().__init__(
            f"дневной лимит ключа «{name}» ({limit_rub_day:.0f} ₽) будет пробит этим вызовом — "
            f"поднимите лимит или ждите сброса окна; повтор через {retry_after} с")


async def занять(id_: str, руб_резерв: float, run_id: str = "") -> None:
    """Атомарный резерв против лимита ПЕРЕД вызовом: advisory-lock транзакция
    (проверка + запись резерва неразделимы — race параллельных вызовов закрыт),
    перебор → откат резерва и QuotaExceeded. Резерв — оценка (pricing по промпту),
    довыплата фактом после ответа. Прогоны это не используют: их цена известна
    только после прогона, там проверка до очереди + списание после (граница v1)."""
    if not _has_pg():
        rec = await найти(id_) or {}
        лимит = _день_лимита(rec)
        потрачено = float(_MEM_SPEND.get(id_, 0.0))
        if лимит > 0 and (потрачено >= лимит or потрачено + max(0.0, float(руб_резерв)) > лимит):
            raise QuotaExceeded(id_, rec.get("name") or id_, лимит, 3600)
        _MEM_SPEND[id_] = потрачено + max(0.0, float(руб_резерв))
        return
    from .db import _conn
    rec = await найти(id_)
    if not rec:
        return                      # ключ исчез между гейтом и вызовом — трату не резервируем
    лимит = _день_лимита(rec)
    async with _conn() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("llm_key:" + id_,))
            cur = await conn.execute(
                "SELECT COALESCE(SUM(rub),0) FROM llm_spend_log "
                "WHERE scope_kind='key' AND scope_id=%s AND at > now() - make_interval(secs => %s)",
                (id_, ОКНО_СУТКИ))
            потрачено = float((await cur.fetchone())[0] or 0)
            if лимит > 0:
                if потрачено >= лимит or потрачено + max(0.0, руб_резерв) > лимит:
                    raise QuotaExceeded(id_, rec.get("name") or id_, лимит,
                                        max(60, ОКНО_СУТКИ - int(time.time() % ОКНО_СУТКИ)))
            if руб_резерв > 0:
                await conn.execute(
                    "INSERT INTO llm_spend_log(rub,provider,model,scope_kind,scope_id,run_id) "
                    "VALUES(%s,'','', 'key', %s, %s)",
                    (float(руб_резерв), id_, run_id[:60]))
            from . import llm_policy as _lp
            _lp.алерт_80(id_, потрачено + max(0.0, руб_резерв), лимит or None)


async def довыполнить(id_: str, руб_факт: float, руб_резерв: float, run_id: str = "") -> None:
    """Свести факт с резервом: разница (может быть отрицательной — возврат остатка
    резерва) дописывается той же строкой журнала. Отрицательная компенсация —
    честный журнал: сумма окна всегда равна факту, а не оценке."""
    разница = float(руб_факт) - float(руб_резерв)
    if abs(разница) < 0.005:
        return
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(
                "INSERT INTO llm_spend_log(rub,provider,model,scope_kind,scope_id,run_id) "
                "VALUES(%s,'','', 'key', %s, %s)",
                (разница, id_, run_id[:60]))
    else:
        _MEM_SPEND[id_] = _MEM_SPEND.get(id_, 0.0) + разница


async def назначить_модели(id_: str, allowed_models: list[str], u: dict) -> bool:
    """Правка allowlist ключа (владелец или админ): политика R-04 живёт на ключе —
    сузить может и владелец, расширение не расширяет инсталляцию (слои пересекаются)."""
    rec = await найти(id_)
    if not rec or not rec.get("active"):
        return False
    if str(u.get("sub") or "") != rec["sub"] and str(u.get("level") or "") != "admin":
        return False
    модели = [str(m or "").strip() for m in (allowed_models or []) if str(m or "").strip()]
    модели = list(dict.fromkeys(модели))
    if _has_pg():
        import json as _json
        from .db import _conn
        async with _conn() as conn:
            await conn.execute("UPDATE llm_keys SET allowed_models=%s::jsonb WHERE id=%s",
                               (_json.dumps(модели), id_))
    else:
        _MEM[id_]["allowed_models"] = модели
    return True


async def исчерпан(запись: dict) -> bool:
    лимит = _день_лимита(запись)
    if лимит <= 0:
        return False
    return (await потрачено_за_день(запись["id"])) >= лимит


async def доступен(id_: str, u: dict) -> dict | None:
    """Ключ для запуска: существует, активен, и этот человек имеет право им списывать
    (владелец или коллега по отделу — как видимость, но без admin-обхода: админ
    запускает СВОИ прогоны, чужой ключ ему брать незачем). Истёкший по сроку — как отозванный."""
    rec = await найти(id_)
    if not rec or not rec.get("active") or истёк(rec):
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

# -*- coding: utf-8 -*-
"""Подписки Web Push (слой 3 уведомлений, HTTPS-домен 20.12).

Браузер человека подписывается на push у push-сервиса (FCM/Mozilla/WNS) и присылает сюда
endpoint + ключи шифрования (p256dh, auth). Сервер хранит их по человеку и арендатору и шлёт
уведомление, когда вкладка закрыта. Без PG — память процесса (стенд/CI), как у остальных сторов.
Endpoint — секрет получателя (в нём токен): в журнал и ответы других людей он не попадает,
удаление — только своей подписки.
"""
from __future__ import annotations

SCHEMA = """
CREATE TABLE IF NOT EXISTS push_subscriptions (
  endpoint   text        PRIMARY KEY,
  user_sub   text        NOT NULL DEFAULT '',
  user_name  text        NOT NULL DEFAULT '',
  tenant     text        NOT NULL DEFAULT 'default',
  p256dh     text        NOT NULL,
  auth       text        NOT NULL,
  ua         text        NOT NULL DEFAULT '',
  created_at timestamptz DEFAULT now(),
  updated_at timestamptz DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_push_subs_user ON push_subscriptions (tenant, user_sub);
CREATE INDEX IF NOT EXISTS idx_push_subs_name ON push_subscriptions (tenant, user_name);
"""

МАКС_ПОДПИСОК = 10          # одно устройство — одна подписка; человек редко имеет больше десяти

_ПАМЯТЬ: dict[str, dict] = {}   # endpoint → запись (без PG)


def _has_pg() -> bool:
    from .config import settings
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


def _чужая_фильтр(records, tenant: str, токены) -> list[dict]:
    ток = {str(t) for t in (токены or []) if str(t or "").strip()}
    if not ток:
        return []
    return [r for r in records
            if (r.get("tenant") or "default") == (tenant or "default")
            and (r.get("user_sub") in ток or r.get("user_name") in ток)]


async def сохранить(*, user_sub: str, user_name: str, tenant: str, endpoint: str,
                     p256dh: str, auth: str, ua: str = "") -> None:
    """Upsert подписки. Старые сверх МАКС_ПОДПИСОК у того же человека снимаются."""
    user_sub, user_name = str(user_sub or ""), str(user_name or "")
    tenant = str(tenant or "default")
    запись = {"endpoint": endpoint, "user_sub": user_sub, "user_name": user_name,
              "tenant": tenant, "p256dh": p256dh, "auth": auth, "ua": ua[:300]}
    if not _has_pg():
        _ПАМЯТЬ[endpoint] = запись
        свои = [r["endpoint"] for r in _ПАМЯТЬ.values()
                if r["tenant"] == tenant and r["user_sub"] == user_sub
                and r["user_name"] == user_name]
        for лишняя in свои[:-МАКС_ПОДПИСОК]:
            _ПАМЯТЬ.pop(лишняя, None)
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO push_subscriptions(endpoint,user_sub,user_name,tenant,p256dh,auth,ua,updated_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,now()) "
            "ON CONFLICT (endpoint) DO UPDATE SET user_sub=EXCLUDED.user_sub, "
            "user_name=EXCLUDED.user_name, tenant=EXCLUDED.tenant, p256dh=EXCLUDED.p256dh, "
            "auth=EXCLUDED.auth, ua=EXCLUDED.ua, updated_at=now()",
            (endpoint, user_sub, user_name, tenant, p256dh, auth, ua[:300]))
        await conn.execute(
            "DELETE FROM push_subscriptions WHERE endpoint IN ("
            " SELECT endpoint FROM push_subscriptions WHERE tenant=%s AND user_sub=%s "
            " AND user_name=%s ORDER BY updated_at DESC OFFSET %s)",
            (tenant, user_sub, user_name, МАКС_ПОДПИСОК))


async def удалить(endpoint: str, *, user_sub: str, user_name: str, tenant: str) -> bool:
    """Убрать свою подписку (по endpoint). Чужую не трогает: False."""
    ток = {user_sub, user_name} - {""}
    if not _has_pg():
        запись = _ПАМЯТЬ.get(endpoint)
        if чужая(запись, tenant, ток):
            return False
        _ПАМЯТЬ.pop(endpoint, None)
        return True
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "DELETE FROM push_subscriptions WHERE endpoint=%s AND tenant=%s "
            "AND (user_sub = ANY(%s) OR user_name = ANY(%s))",
            (endpoint, tenant or "default", list(ток), list(ток)))
        return (cur.rowcount or 0) > 0


def чужая(запись: dict | None, tenant: str, ток) -> bool:
    return (not запись or (запись.get("tenant") or "default") != (tenant or "default")
            or (запись.get("user_sub") not in ток and запись.get("user_name") not in ток))


async def удалить_протухшую(endpoint: str) -> None:
    """Push-сервис ответил 404/410 — подписка мертва, убираем у любого владельца."""
    if not _has_pg():
        _ПАМЯТЬ.pop(endpoint, None)
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute("DELETE FROM push_subscriptions WHERE endpoint=%s", (endpoint,))


async def подписки(tenant: str, токены) -> list[dict]:
    """Все подписки человека: совпадение по sub ИЛИ по имени (логину) — в заявках HITL и
    прогонах адресат бывает то тем, то другим."""
    ток = sorted({str(t) for t in (токены or []) if str(t or "").strip()})
    if not ток:
        return []
    if not _has_pg():
        return _чужая_фильтр(_ПАМЯТЬ.values(), tenant, ток)
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT endpoint,user_sub,user_name,tenant,p256dh,auth,ua FROM push_subscriptions "
            "WHERE tenant=%s AND (user_sub = ANY(%s) OR user_name = ANY(%s))",
            (tenant or "default", ток, ток))
        rows = await cur.fetchall()
    keys = ("endpoint", "user_sub", "user_name", "tenant", "p256dh", "auth", "ua")
    return [dict(zip(keys, r)) for r in rows]


async def все() -> list[dict]:
    """Все подписки (админ/диагностика, тесты)."""
    if not _has_pg():
        return [dict(r) for r in _ПАМЯТЬ.values()]
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT endpoint,user_sub,user_name,tenant,p256dh,auth,ua FROM push_subscriptions")
        rows = await cur.fetchall()
    keys = ("endpoint", "user_sub", "user_name", "tenant", "p256dh", "auth", "ua")
    return [dict(zip(keys, r)) for r in rows]

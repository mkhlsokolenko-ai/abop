# -*- coding: utf-8 -*-
"""Пространства сотрудников: воркспейсы Coder по роли.

«Пространство» (слово владельца 25.12) — workspace в Coder на server-1,
http://5.129.192.63:7080/@<владелец>/<имя>; не «рабочее место» старой фабрики (91xx).

Заводит не платформа, а SSO-мост Coder (`coder-sso/sso.py`, репо fabric-gateway): он — хозяин
связки «почта Keycloak → юзер Coder» (users.json, allowed.txt, persist-каталог), и вход
человека в Coder идёт через него же. Платформа просит: `POST {ABOP_CODER_SSO_URL}/provision`
{email, template, name, ttl_ms} с общим секретом `ABOP_CODER_SSO_TOKEN` (мост принимает только
с 127.0.0.1). Пока мост не настроен — карточка честно говорит «не настроено», онбординг
работает как раньше.

Роль → шаблон: уровень manager и выше получает пространство «Менеджер» (тонкий клиент + OpenCode
на кредитах платформы); analyst — без пространства. Обеспечение идемпотентно: после активации
по коду — в фоне (провал не ломает активацию, причина сохраняется), а карточка «Пространство»
каждый раз спрашивает мост — так получают пространство и те, кто активирован раньше, и
восстанавливается после сбоя.
"""
from __future__ import annotations

import asyncio
import os
import time

from . import observability as obs

ШАБЛОН_МЕНЕДЖЕРА = "manager"
# Уровень → шаблон пространства. support/admin не ниже manager по правам — им то же пространство;
# отдельный шаблон для старших уровней — по решению владельца.
ШАБЛОНЫ_ПО_УРОВНЮ = {"manager": ШАБЛОН_МЕНЕДЖЕРА, "support": ШАБЛОН_МЕНЕДЖЕРА,
                     "admin": ШАБЛОН_МЕНЕДЖЕРА}
АВТОСТОП_МС = 30 * 60 * 1000      # 30 минут простоя (слово владельца 25.12)

_НЕ_НАСТРОЕН = ("пространства не настроены: нет ABOP_CODER_SSO_URL/ABOP_CODER_SSO_TOKEN "
                "(SSO-мост Coder). Сотруднику доступны бот и тонкий клиент.")

_ПОЛЯ = ("sub", "owner", "name", "template", "url", "login_url", "status", "error",
         "created_at", "updated_at")

SCHEMA = """
CREATE TABLE IF NOT EXISTS coder_spaces (
    sub         TEXT PRIMARY KEY,
    owner       TEXT NOT NULL DEFAULT '',
    name        TEXT NOT NULL DEFAULT '',
    template    TEXT NOT NULL DEFAULT '',
    url         TEXT NOT NULL DEFAULT '',
    login_url   TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT '',
    error       TEXT NOT NULL DEFAULT '',
    created_at  DOUBLE PRECISION NOT NULL,
    updated_at  DOUBLE PRECISION NOT NULL
);
"""

_МЕМ_ПРОСТРАНСТВА: dict[str, dict] = {}
_ФОНОВЫЕ: set = set()              # фоновые обеспечения после активации (как push_send._ФОНОВЫЕ)


def _есть_pg() -> bool:
    from .config import settings
    return bool(settings.pg_dsn)


def настроен() -> bool:
    return bool(os.getenv("ABOP_CODER_SSO_URL")) and bool(os.getenv("ABOP_CODER_SSO_TOKEN"))


def шаблон_для(уровень) -> str:
    return ШАБЛОНЫ_ПО_УРОВНЮ.get(str(уровень or "").strip().lower(), "")


async def init() -> None:
    if not _есть_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


# ── стор ───────────────────────────────────────────────────────────────────────────────────────

async def _найти(sub: str) -> dict | None:
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT sub,owner,name,template,url,login_url,status,error,created_at,updated_at "
                "FROM coder_spaces WHERE sub=%s", (sub,))
            строка = await cur.fetchone()
        return dict(zip(_ПОЛЯ, строка)) if строка else None
    з = _МЕМ_ПРОСТРАНСТВА.get(sub)
    return dict(з) if з else None


async def _записать(sub: str, **поля) -> None:
    было = await _найти(sub) or {}
    з = {**было, **поля, "sub": sub, "updated_at": time.time(),
         "created_at": было.get("created_at") or time.time()}
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(
                "INSERT INTO coder_spaces (" + ",".join(_ПОЛЯ) + ") VALUES ("
                + ",".join(["%s"] * len(_ПОЛЯ)) + ") ON CONFLICT (sub) DO UPDATE SET "
                + ",".join(f"{к}=EXCLUDED.{к}" for к in _ПОЛЯ if к != "sub"),
                tuple(з.get(к) for к in _ПОЛЯ))
    else:
        _МЕМ_ПРОСТРАНСТВА[sub] = з


# ── мост Coder ─────────────────────────────────────────────────────────────────────────────────

async def _мост(тело: dict) -> tuple[int, dict]:
    """Один вызов SSO-моста: POST /provision с общим секретом."""
    import httpx
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(os.getenv("ABOP_CODER_SSO_URL", "").rstrip("/") + "/provision",
                         json=тело, headers={"X-SSO-Token": os.getenv("ABOP_CODER_SSO_TOKEN", "")})
    try:
        data = r.json()
    except ValueError:
        data = {"error": r.text[:200]}
    return r.status_code, data if isinstance(data, dict) else {"error": str(data)[:200]}


async def обеспечить(sub: str, email: str, уровень) -> dict:
    """Попросить мост завести пространство; результат — в стор и в карточку. Исключений наружу
    не бросает: сбой моста — карточка с причиной, активация сотрудника не страдает."""
    sub = str(sub or "").strip()
    шаблон = шаблон_для(уровень)
    если_нет = {"sub": sub, "name": шаблон, "template": шаблон}
    if not шаблон:
        return {**если_нет, "exists": False, "configured": настроен(),
                "reason": "Пространство положено уровням manager и выше — вашей роли его не заводят."}
    было = await _найти(sub)
    if not настроен():
        return {**(было or если_нет), "exists": bool(было and было.get("url")),
                "configured": False, "reason": _НЕ_НАСТРОЕН}
    try:
        st, data = await _мост({"email": email, "template": шаблон, "name": шаблон,
                                "ttl_ms": АВТОСТОП_МС})
    except Exception as exc:  # noqa: BLE001 — мост недоступен: причина в карточку
        st, data = 0, {"error": f"мост Coder недоступен: {type(exc).__name__}"}
    if st == 200:
        await _записать(sub, owner=str(data.get("owner") or ""), name=str(data.get("name") or шаблон),
                        template=шаблон, url=str(data.get("url") or ""),
                        login_url=str(data.get("login_url") or ""),
                        status=str(data.get("status") or ""), error="")
        obs.log_event("info", "space.provisioned", who=data.get("owner") or sub, template=шаблон)
        return {**await _найти(sub), "exists": True, "configured": True}
    причина = str(data.get("error") or f"HTTP {st}")[:300]
    деталь = str(data.get("detail") or "")[:200]
    await _записать(sub, owner=str((было or {}).get("owner") or ""), name=шаблон, template=шаблон,
                    url=str((было or {}).get("url") or ""),
                    login_url=str((было or {}).get("login_url") or ""),
                    status="", error=(причина + (": " + деталь if деталь else ""))[:500])
    obs.log_event("warning", "space.provision_failed", uid=sub, status=st, error=причина[:80])
    # прежний адрес остаётся: мост недоступен, а пространство, если оно уже было, живёт
    return {**(было or если_нет), "exists": bool(было and было.get("url")), "configured": True,
            "error": причина, "reason": "Пространство пока не готово: " + причина}


def обеспечить_фоном(sub: str, email: str, уровень) -> None:
    """После активации по коду: не держать ответ бота на сети моста."""
    try:
        петля = asyncio.get_running_loop()
    except RuntimeError:
        return
    задача = петля.create_task(_безопасно(sub, email, уровень))
    _ФОНОВЫЕ.add(задача)
    задача.add_done_callback(_ФОНОВЫЕ.discard)


async def _безопасно(sub: str, email: str, уровень) -> None:
    try:
        await обеспечить(sub, email, уровень)
    except Exception:  # noqa: BLE001 — фон не оставляет необработанных исключений
        obs.log_event("error", "space.background_failed", uid=sub)

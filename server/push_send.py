# -*- coding: utf-8 -*-
"""Отправка Web Push: VAPID-ключи, доставка, фоновые уведомления о решениях и прогонах.

VAPID-пара генерируется один раз при старте и лежит в `app_config` (ключ `pushVapid`);
env `ABOP_VAPID_PUBLIC` / `ABOP_VAPID_PRIVATE` перекрывают (стенд/ротация). Публичный ключ
уходит клиенту, приватный не покидает сервер. Отправка — в потоке (pywebpush синхронный
requests); подписка, на которую push-сервис ответил 404/410, удаляется как протухшая.
Уведомление — не критичный путь: любая ошибка глотается в журнал, прогон и заявка не падают.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging

from . import observability as obs

log = logging.getLogger("abop.push")

КЛЮЧ_КОНФИГА = "pushVapid"
_КЭШ: dict[str, str] = {}          # {"public":…, "private":…} — загружается init()
_ФОНОВЫЕ: set = set()


def _b64url(сырые: bytes) -> str:
    return base64.urlsafe_b64encode(сырые).decode("ascii").rstrip("=")


def _сгенерировать() -> dict[str, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    ключ = ec.generate_private_key(ec.SECP256R1())
    приватный = ключ.private_numbers().private_value.to_bytes(32, "big")
    публичный = ключ.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"public": _b64url(публичный), "private": _b64url(приватный)}


def _из_env() -> dict[str, str]:
    import os
    return {"public": (os.getenv("ABOP_VAPID_PUBLIC") or "").strip(),
            "private": (os.getenv("ABOP_VAPID_PRIVATE") or "").strip()}


async def init() -> None:
    """Поднять ключи: env → app_config → сгенерировать и сохранить."""
    _КЭШ.clear()
    из_env = _из_env()
    if из_env["public"] and из_env["private"]:
        _КЭШ.update(из_env)
        return
    try:
        from . import admin_store
        все = await admin_store.all()
        пара = все.get(КЛЮЧ_КОНФИГА)
        if isinstance(пара, dict) and пара.get("public") and пара.get("private"):
            _КЭШ.update({"public": str(пара["public"]), "private": str(пара["private"])})
            return
        пара = _сгенерировать()
        await admin_store.save(КЛЮЧ_КОНФИГА, пара, "system")
        _КЭШ.update(пара)
        obs.log_event("info", "push.vapid", generated=True, public=пара["public"][:12])
    except Exception as ex:  # noqa: BLE001 — без ключей просто молчим (push выключен)
        obs.log_event("warning", "push.vapid_failed", error=str(ex)[:200])


def публичный() -> str:
    return _КЭШ.get("public", "")


def включён() -> bool:
    return bool(_КЭШ.get("public") and _КЭШ.get("private"))


async def _доставить(подписка: dict, данные: str) -> int | None:
    """Одна отправка. Возвращает HTTP-код отказа (404/410 = протухла) или None при успехе."""
    from pywebpush import WebPushException, webpush

    def _отправить():
        return webpush(
            subscription_info={"endpoint": подписка["endpoint"],
                               "keys": {"p256dh": подписка["p256dh"], "auth": подписка["auth"]}},
            data=данные,
            vapid_private_key=_КЭШ["private"],
            vapid_claims={"sub": "mailto:abop@engineer-ai.pro"},
            ttl=300, timeout=10)

    try:
        await asyncio.to_thread(_отправить)
        return None
    except WebPushException as ex:
        код = getattr(getattr(ex, "response", None), "status_code", None)
        return int(код) if код else 500
    except Exception as ex:  # noqa: BLE001 — сеть/битый ключ: не роняем вызывающего
        log.warning("push: доставка не удалась: %s", type(ex).__name__)
        return 500


async def _разослать(подписки: list[dict], заголовок: str, тело: str, go: str,
                     тег: str = "") -> dict:
    from . import push_store
    данные = json.dumps({"title": заголовок, "body": тело, "go": go, "tag": тег or go},
                        ensure_ascii=False)
    отправлено = ошибок = 0
    for п in подписки:
        код = await _доставить(п, данные)
        if код is None:
            отправлено += 1
        elif код in (404, 410):
            await push_store.удалить_протухшую(п["endpoint"])
            ошибок += 1
        else:
            ошибок += 1
            obs.log_event("warning", "push.deliver_failed", status=код,
                          кто=п.get("user_name") or п.get("user_sub") or "")
    if отправлено:
        obs.inc("abop_push_sent_total", n=отправлено)
    return {"отправлено": отправлено, "ошибок": ошибок}


async def уведомить(токены, *, tenant: str, заголовок: str, тело: str, go: str,
                    вид: str = "", тег: str = "") -> dict:
    """Дождаться отправки всем подпискам адресата (ручка «Проверить» и тесты)."""
    if not включён():
        return {"отправлено": 0, "ошибок": 0}
    from . import push_store
    подписки = await push_store.подписки(tenant, токены)
    if not подписки:
        return {"отправлено": 0, "ошибок": 0}
    return await _разослать(подписки, заголовок, тело, go, тег or вид)


def уведомить_фоном(токены, *, tenant: str = "", заголовок: str, тело: str, go: str,
                    вид: str = "", тег: str = "") -> None:
    """Отправить в фоне: вызывающий (прогон, заявка HITL) не ждёт сеть и не падает."""
    if not включён():
        return
    ток = [str(t) for t in (токены or []) if str(t or "").strip()]
    if not ток:
        return
    try:
        петля = asyncio.get_running_loop()
    except RuntimeError:
        log.debug("push: нет событийного цикла — уведомление пропущено")
        return
    задача = петля.create_task(_уведомить_безопасно(
        ток, tenant, заголовок, тело, go, вид, тег))
    _ФОНОВЫЕ.add(задача)
    задача.add_done_callback(_ФОНОВЫЕ.discard)


async def _уведомить_безопасно(токены, tenant, заголовок, тело, go, вид, тег) -> None:
    try:
        await уведомить(токены, tenant=tenant, заголовок=заголовок, тело=тело,
                        go=go, вид=вид, тег=тег)
    except Exception:  # noqa: BLE001 — фон не должен оставлять необработанных исключений
        log.exception("push: фоновое уведомление упало")

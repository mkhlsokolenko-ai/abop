# -*- coding: utf-8 -*-
"""Web Push тонкого клиента: ключ VAPID, подписка устройства, тестовая отправка.

Живёт только в HTTPS-режиме браузера (слой 3 уведомлений, 20.12): раньше вкладка получала
уведомление лишь открытой, а push приходит и при закрытом браузере. Подписка — личная:
человек видит и удаляет только свои устройства; endpoint в аудит и чужие ответы не пишется.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import audit_store, push_send, push_store, tenancy
from ..deps import user

router = APIRouter()


def _кто(u: dict) -> tuple[str, str]:
    return str(u.get("sub") or "").strip(), str(u.get("name") or u.get("preferred_username") or "").strip()


def _токены(u: dict) -> list[str]:
    return [x for x in _кто(u) if x]


@router.get("/api/me/push/key")
async def push_key(u: dict = Depends(user)) -> dict:
    """Публичный VAPID-ключ и состояние: включён ли push на сервере, сколько моих подписок."""
    свои = await push_store.подписки(tenancy.текущий(), _токены(u)) if push_send.включён() else []
    return {"enabled": push_send.включён(), "key": push_send.публичный(),
            "subscriptions": len(свои)}


@router.post("/api/me/push/subscription")
async def push_subscribe(тело: dict, u: dict = Depends(user)) -> dict:
    """Сохранить подписку браузера: {endpoint, keys:{p256dh,auth}, ua?}."""
    b = тело or {}
    endpoint = str(b.get("endpoint") or "").strip()
    keys = b.get("keys") or {}
    p256dh = str(keys.get("p256dh") or "").strip()
    auth = str(keys.get("auth") or "").strip()
    ua = str(b.get("ua") or "")[:300]
    if not endpoint.startswith("https://") or len(endpoint) > 2048:
        raise HTTPException(422, "endpoint подписки должен быть https-адресом push-сервиса")
    if len(p256dh) < 40 or len(auth) < 12:
        raise HTTPException(422, "нужны ключи шифрования подписки p256dh и auth")
    sub, имя = _кто(u)
    if not sub and not имя:
        raise HTTPException(422, "не с кем связать подписку: в токене нет sub/имени")
    тенант = tenancy.текущий()
    await push_store.сохранить(user_sub=sub, user_name=имя, tenant=тенант,
                               endpoint=endpoint, p256dh=p256dh, auth=auth, ua=ua)
    свои = await push_store.подписки(тенант, _токены(u))
    await audit_store.record(имя or sub, "me.push.subscribe", "", {"subscriptions": len(свои)})
    return {"ок": True, "subscriptions": len(свои)}


@router.delete("/api/me/push/subscription")
async def push_unsubscribe(endpoint: str = Query(..., min_length=8, max_length=2048),
                           u: dict = Depends(user)) -> dict:
    """Убрать свою подписку по endpoint (чужую — 404)."""
    sub, имя = _кто(u)
    удалено = await push_store.удалить(endpoint, user_sub=sub, user_name=имя,
                                        tenant=tenancy.текущий())
    if not удалено:
        raise HTTPException(404, "подписка не найдена")
    return {"ок": True}


@router.post("/api/me/push/test")
async def push_test(u: dict = Depends(user)) -> dict:
    """Тестовый push на все мои подписки — проверка, что устройство получает уведомления."""
    if not push_send.включён():
        raise HTTPException(503, "Web Push не настроен на сервере")
    итог = await push_send.уведомить(_токены(u), tenant=tenancy.текущий(),
                                      заголовок="ABOP · проверка уведомлений",
                                      тело="Push-уведомления на этом устройстве работают",
                                      go="go:cabinet", вид="проверка", тег="abop-test")
    await audit_store.record(_кто(u)[1] or _кто(u)[0], "me.push.test", "", итог)
    return итог

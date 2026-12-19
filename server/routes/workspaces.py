# -*- coding: utf-8 -*-
"""Воркспейсы Codex (демо-контур R-05 «1 подписка ChatGPT → много сотрудников»).

Тонкий мост платформы к фабрике fabric-gateway (отдельный репо/контейнер на том же
хосте: webapi докера не имеет, а воркспейс — это docker run). Сама фабрика слушает
127.0.0.1:8795 и управляется общим секретом ABOP_WS_FACTORY_TOKEN.

Ручки зеркалят фабрику: создать (идемпотентно — второй вызов вернёт тот же доступ),
список, удалить. Доступ юзеру (URL + пароль ttyd) выдаёт админ руками — бот
онбординга показывает его в карточке юзера и в личной карточке «Рабочее место»
(GET /api/me/workspace-access — только свой воркспейс, без админских прав).
Квот, TTL и шифрования нет — контур осознанно «без обвязки» до демо холдинга;
подписка ≠ API (ToS-риск, банку не обещать).
"""
from __future__ import annotations

import os
import re

from fastapi import APIRouter, Depends, HTTPException

from .. import audit_store
from ..deps import require_level, user

router = APIRouter()

_UID_OK = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")

_НЕ_НАСТРОЕН = ("воркспейсы не настроены: нет ABOP_WS_FACTORY (URL фабрики fabric-gateway). "
                "Демо-контур R-05 — включается env'ом, без него ручки честно молчат, "
                "а не притворяются пустым списком.")


def _factory_url() -> str:
    return (os.getenv("ABOP_WS_FACTORY") or "").rstrip("/")


def _configured() -> bool:
    return bool(_factory_url()) and bool(os.getenv("ABOP_WS_FACTORY_TOKEN"))


async def _factory(method: str, path: str, body: dict | None = None) -> dict:
    """Один вызов фабрики: секрет в заголовке, сбои фабрики — 502 с её текстом."""
    import httpx
    headers = {"X-Factory-Token": os.getenv("ABOP_WS_FACTORY_TOKEN", "")}
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.request(method, _factory_url() + path, headers=headers, json=body)
    if r.status_code >= 400:
        raise HTTPException(502, f"фабрика воркспейсов: {(r.json().get('error') or r.text)[:200]}")
    return r.json()


@router.get("/api/admin/workspaces")
async def workspaces_list(u: dict = Depends(user)) -> dict:
    """Список живых воркспейсов (fg-ws-*, порт+URL). support+."""
    require_level(u, "support")
    if not _configured():
        return {"items": [], "configured": False, "reason": _НЕ_НАСТРОЕН}
    return await _factory("GET", "/ws")


@router.get("/api/me/workspace-access")
async def my_workspace_access(u: dict = Depends(user)) -> dict:
    """Свой воркспейс: ссылка и пароль для входа — без админских прав.

    Только собственный sub из JWT; чужой не показываем и новый воркспейс не
    поднимаем: если его ещё нет, отвечаем exists=False с причиной (создаёт админ).
    """
    if not _configured():
        return {"exists": False, "configured": False, "reason": _НЕ_НАСТРОЕН}
    uid = str(u.get("sub") or "").strip()
    if not _UID_OK.match(uid):
        return {"exists": False, "configured": True,
                "reason": "учётная запись без подходящего идентификатора (sub)"}
    список = await _factory("GET", "/ws")
    мои = [x for x in (список.get("items") or [])
           if isinstance(x, dict) and x.get("uid") == uid and x.get("url")]
    if not мои:
        return {"exists": False, "configured": True,
                "reason": "рабочее место ещё не создано — попросите администратора ABOP"}
    # POST к фабрике идемпотентен для живого контейнера и отдаёт пароль из WS_PASS
    out = await _factory("POST", "/ws", {"uid": uid})
    return {**out, "configured": True}


@router.post("/api/admin/workspaces")
async def workspaces_create(body: dict, u: dict = Depends(user)) -> dict:
    """Поднять воркспейс {uid} (sub пользователя KC). Идемпотентно: существующий
    вернёт тот же URL/пароль. Ответ — доступ юзера: url, login, password."""
    require_level(u, "support")
    if not _configured():
        raise HTTPException(501, _НЕ_НАСТРОЕН)
    uid = str((body or {}).get("uid", "")).strip()
    if not _UID_OK.match(uid):
        raise HTTPException(400, "uid: ждём [a-z0-9-], до 40 знаков (sub пользователя)")
    out = await _factory("POST", "/ws", {"uid": uid})
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "admin.workspaces",
                             "workspace", {"uid": uid, "url": out.get("url")},
                             severity="info")
    return out


@router.delete("/api/admin/workspaces/{uid}")
async def workspaces_delete(uid: str, u: dict = Depends(user)) -> dict:
    """Снести воркспейс юзера (docker rm -f, данные внутри теряются). support+."""
    require_level(u, "support")
    if not _configured():
        raise HTTPException(501, _НЕ_НАСТРОЕН)
    if not _UID_OK.match(uid):
        raise HTTPException(400, "uid: ждём [a-z0-9-], до 40 знаков")
    out = await _factory("DELETE", f"/ws/{uid}")
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "admin.workspaces",
                             "workspace", {"uid": uid, "action": "delete"},
                             severity="info")
    return out

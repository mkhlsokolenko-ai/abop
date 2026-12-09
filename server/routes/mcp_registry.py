# -*- coding: utf-8 -*-
"""Приватный реестр MCP-серверов (P1-6): заявка → ревью → публикация.

Права по шагам: заявка и правка — manager+ (интегратор отдела), проверка сервера (discover) —
manager+ (ревьюеру нужно видеть, что сервер открывает), решение approve/reject/revoke и
удаление — только admin. Каждое действие — в журнал аудита: кто, что, с какой причиной.
Выключено по умолчанию не ручкой, а содержанием: реестр пуст, пока сервер не заведён.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from .. import audit_store, mcp_client, mcp_registry
from ..deps import require_level, user, уровень_не_ниже

router = APIRouter()


def _кто(u: dict) -> str:
    return str(u.get("name") or u.get("sub") or "dev")


def _ошибка(ex: ValueError) -> HTTPException:
    return HTTPException(400, str(ex))


@router.get("/api/mcp/servers")
async def mcp_servers(u: dict = Depends(user)) -> dict:
    """Реестр MCP-серверов. manager+ видит все карточки (это экран ревью); остальные —
    только утверждённые в своей области. Секретов в ответе нет — лишь имя `auth_ref`."""
    все = await mcp_registry.all()
    отдел = u.get("department")
    if not уровень_не_ниже(u, "manager"):
        все = [с for с in все if с.get("status") == "approved"
               and mcp_registry._ключ_видимости(с, отдел)]
    return {"servers": все, "department": отдел}


@router.post("/api/mcp/servers")
async def mcp_save(body: dict, u: dict = Depends(user)) -> dict:
    """Завести/поправить заявку (черновик). Тело: {id, title, url, transport?, auth_ref?,
    scope?, note?}. Правка утверждённого запрещена — сначала отзыв."""
    require_level(u, "manager")
    sid = (body or {}).get("id") or (body or {}).get("sid")
    try:
        карточка = await mcp_registry.save_draft(str(sid or ""), body or {}, _кто(u))
    except ValueError as ex:
        raise _ошибка(ex)
    await audit_store.record(_кто(u), "mcp.draft", карточка["id"],
                             {"url": карточка["url"], "scope": карточка["scope"]})
    return карточка


@router.post("/api/mcp/servers/{sid}/discover")
async def mcp_discover(sid: str, u: dict = Depends(user)) -> dict:
    """Опрос сервера: какие тулы он открывает. Обязательный шаг перед подачей на ревью —
    ревьюер утверждает поверхность, а не обещание."""
    require_level(u, "manager")
    сервер = await mcp_registry.get(sid)
    if not сервер:
        raise HTTPException(404, "нет такого сервера")
    итог = await mcp_client.список_тулов(сервер)
    if итог.get("error"):
        await audit_store.record(_кто(u), "mcp.discover", sid, {"error": итог["error"]})
        return {"server": сервер, "tools": [], "error": итог["error"]}
    await mcp_registry.set_tools(sid, итог["tools"])
    сервер = await mcp_registry.get(sid) or сервер  # перечитываем: карточка несёт цену контекста
    await audit_store.record(_кто(u), "mcp.discover", sid, {"tools": len(итог["tools"])})
    return {"server": сервер, "tools": итог["tools"], "error": None}


@router.post("/api/mcp/servers/{sid}/submit")
async def mcp_submit(sid: str, u: dict = Depends(user)) -> dict:
    """Черновик → ревью. Только manager+ и только с пройденной проверкой (tools не пусто)."""
    require_level(u, "manager")
    try:
        карточка = await mcp_registry.submit(sid)
    except ValueError as ex:
        raise _ошибка(ex)
    await audit_store.record(_кто(u), "mcp.submit", sid, {"tools": len(карточка.get("tools") or [])})
    return карточка


@router.post("/api/mcp/servers/{sid}/approve")
async def mcp_approve(sid: str, body: dict | None = None, u: dict = Depends(user)) -> dict:
    """Ревью → публикация (только admin). Причина необязательна, для истории полезна."""
    require_level(u, "admin")
    try:
        карточка = await mcp_registry.decide(sid, approve=True, reviewer=_кто(u),
                                             note=str((body or {}).get("note") or ""))
    except ValueError as ex:
        raise _ошибка(ex)
    await audit_store.record(_кто(u), "mcp.approve", sid,
                             {"note": карточка.get("decision_note") or ""}, severity="warn")
    return карточка


@router.post("/api/mcp/servers/{sid}/reject")
async def mcp_reject(sid: str, body: dict | None = None, u: dict = Depends(user)) -> dict:
    """Ревью → отклонение (только admin). Причина обязательна: «почему нет» — часть процесса."""
    require_level(u, "admin")
    try:
        карточка = await mcp_registry.decide(sid, approve=False, reviewer=_кто(u),
                                             note=str((body or {}).get("note") or ""))
    except ValueError as ex:
        raise _ошибка(ex)
    await audit_store.record(_кто(u), "mcp.reject", sid,
                             {"note": карточка.get("decision_note") or ""}, severity="warn")
    return карточка


@router.post("/api/mcp/servers/{sid}/revoke")
async def mcp_revoke(sid: str, body: dict | None = None, u: dict = Depends(user)) -> dict:
    """Публикация → отзыв (только admin): агенты перестают видеть сервер немедленно."""
    require_level(u, "admin")
    try:
        карточка = await mcp_registry.revoke(sid, reviewer=_кто(u),
                                             note=str((body or {}).get("note") or ""))
    except ValueError as ex:
        raise _ошибка(ex)
    await audit_store.record(_кто(u), "mcp.revoke", sid,
                             {"note": карточка.get("decision_note") or ""}, severity="warn")
    return карточка


@router.delete("/api/mcp/servers/{sid}")
async def mcp_delete(sid: str, u: dict = Depends(user)) -> dict:
    """Удалить карточку можно, пока сервер не утверждён (утверждённый — только отозвать)."""
    require_level(u, "admin")
    try:
        await mcp_registry.delete(sid)
    except ValueError as ex:
        raise _ошибка(ex)
    await audit_store.record(_кто(u), "mcp.delete", sid, {})
    return {"ok": True}

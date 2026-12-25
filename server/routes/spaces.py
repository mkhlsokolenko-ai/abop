# -*- coding: utf-8 -*-
"""Пространства сотрудников (воркспейсы Coder): своя карточка и админская выдача.

`GET /api/me/space` — карточка «Пространство» в боте и в вебе: каждый раз спрашивает SSO-мост
(идемпотентно), поэтому заведёт пространство, если роли положено и его ещё нет, и покажет
текущий статус. `POST /api/admin/spaces` — то же для сотрудника {sub} руками (support+).
Заводит не платформа, а мост: он хозяин связки «почта Keycloak → юзер Coder» (см. coder_spaces).
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException

from .. import audit_store, coder_spaces, kc_admin
from ..deps import _role_level, require_level, user
from .scim import _роли_пользователя

router = APIRouter()

_SUB_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,127}$")   # sub Keycloak — UUID


async def _цель(u: dict) -> dict:
    """sub, email, уровень: из токена, а почты в нём нет (грабля realm abop) — из карточки Keycloak."""
    email = str(u.get("email") or "").strip()
    sub = str(u.get("sub") or "").strip()
    if email and sub:
        return {"sub": sub, "email": email, "level": u.get("level") or "analyst"}
    return await _карточка_kc(sub)


async def _карточка_kc(sub: str) -> dict:
    if not _SUB_RE.match(sub):
        raise HTTPException(400, "sub: ждём id пользователя Keycloak")
    r = await kc_admin.call("GET", f"/admin/realms/{kc_admin.realm()}/users/{sub}")
    if r.status != 200 or not isinstance(r.body, dict):
        raise HTTPException(502, f"Keycloak: не удалось получить пользователя (HTTP {r.status})")
    email = str(r.body.get("email") or "").strip()
    if not email:
        raise HTTPException(422, "у пользователя нет email в Keycloak — пространство заводится по почте")
    return {"sub": sub, "email": email, "level": _role_level(await _роли_пользователя(sub))}


@router.get("/api/me/space")
async def моё_пространство(u: dict = Depends(user)) -> dict:
    """Своя карточка «Пространство» (без админских прав): заведёт, если положено по роли."""
    ц = await _цель(u)
    return await coder_spaces.обеспечить(ц["sub"], ц["email"], ц["level"])


@router.post("/api/admin/spaces")
async def обеспечить_пространство(body: dict, u: dict = Depends(user)) -> dict:
    """Завести/проверить пространство сотрудника {sub} (support+). Идемпотентно; ответ — как в своей карточке."""
    require_level(u, "support")
    ц = await _карточка_kc(str((body or {}).get("sub") or "").strip())
    out = await coder_spaces.обеспечить(ц["sub"], ц["email"], ц["level"])
    await audit_store.record(str(u.get("name") or u.get("sub") or "dev"), "admin.spaces", ц["sub"],
                             {"template": out.get("template"), "exists": bool(out.get("exists")),
                              "error": str(out.get("error") or "")[:100]}, severity="info")
    return out

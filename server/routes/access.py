# -*- coding: utf-8 -*-
"""Личный доступ и политика входа (§5.11, мокап scr-settings, подсекция «Доступ»).

Сессии, смена пароля и 2FA живут в Keycloak — ABOP их не дублирует: показывает и
меняет через мост `kc_admin` (админ-токен realm) и Account REST (токен самого
человека, с проверкой СТАРОГО пароля — админ-сброс без старого пароля здесь не
подходит: ручка про «сменить себе», а не «взломать соседа»).

* `GET /api/me/access` — одним ответом всё для вкладки: активные сессии, 2FA
  (настроена ли у человека + «обязать всех»), срок жизни сессии, SCIM-статус.
  Нет KC_ADMIN_PASS — `kc: false`: это режим разработки (вход ABOP_DEV_AUTH),
  вкладка честно говорит «сессии ведёт Keycloak, которого тут нет», а не рисует
  пустоту как «сессий нет».
* `POST /api/me/sessions/revoke` — отзыв ВСЕХ своих сессий (users/{sub}/logout):
  «выйти со всех устройств», живые входы гаснут сразу.
* `POST /api/me/password` — смена своего пароля через Account REST; после смены
  Keycloak сам гасит сессии (мокап: «смена отзывает все сессии»).
* `PUT /api/admin/access/2fa {enforced}` — defaultAction required-action
  CONFIGURE_TOTP: при следующем входе человек настраивает OTP.
* `PUT /api/admin/access/token-life {hours}` — ssoSessionIdleTimeout: как долго
  живёт вход без обращения (1 час / 7 дней / 30 дней).
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import audit_store, kc_admin, observability as obs
from ..deps import _sub, require_level, user

router = APIRouter()

_СРОКИ = (1, 168, 720)          # часы: 1 ч / 7 дней / 30 дней (мокап-селект)


def _кто(u: dict) -> str:
    return str(u.get("name") or u.get("sub") or "dev")


def _метка_срока(сек: int | None) -> str:
    """Человеческая метка ssoSessionIdleTimeout: KC отдаёт секунды."""
    if not сек or сек <= 0:
        return "—"
    часы = round(сек / 3600)
    if часы >= 48:
        return f"{часы // 24} дн"
    if часы >= 1:
        return f"{часы} ч"
    return f"{max(1, round(сек / 60))} мин"


async def _realm() -> kc_admin.Resp:
    return await kc_admin.call("GET", f"/admin/realms/{kc_admin.realm()}")


@router.get("/api/me/access")
async def сводка(u: dict = Depends(user)) -> dict:
    """Всё для вкладки «Доступ» одним ответом: сессии, 2FA, срок жизни входа, SCIM.
    Keycloak не ответил (502 из моста) — поле `kc_error`: красная строка вместо
    выдуманного «пусто», человек видит, что данные не добыли, а не что их нет."""
    if not kc_admin.configured():
        return {"kc": False, "kc_error": "", "sessions": [],
                "twofa": {"on": False, "enforced": False},
                "session_life": "", "scim_on": bool(os.getenv("SCIM_TOKEN", ""))}
    sub = _sub(u)
    сессии_r = await kc_admin.call("GET", f"/admin/realms/{kc_admin.realm()}/users/{sub}/sessions")
    cred_r = await kc_admin.call("GET", f"/admin/realms/{kc_admin.realm()}/users/{sub}/credentials")
    act_r = await kc_admin.call(
        "GET", f"/admin/realms/{kc_admin.realm()}/authentication/required-actions/CONFIGURE_TOTP")
    realm_r = await _realm()
    ошибка = ""
    for r in (сессии_r, cred_r, act_r, realm_r):
        if r.status != 200:
            ошибка = f"Keycloak не ответил (HTTP {r.status})"
            break
    сессии = []
    for s in (сессии_r.body or []) if isinstance(сессии_r.body, list) else []:
        сессии.append({"id": str(s.get("id") or ""), "ip": str(s.get("ipAddress") or ""),
                       "start": str(s.get("start") or ""),
                       "last": str(s.get("lastAccess") or ""),
                       "clients": ", ".join(sorted({str(c) for c in (s.get("clients") or []) if c})) or "—"})
    креды = cred_r.body if isinstance(cred_r.body, list) else []
    twofa_on = any(str(c.get("type") or "") == "otp" for c in креды)
    enforced = bool((act_r.body or {}).get("defaultAction")) if isinstance(act_r.body, dict) else False
    idle = (realm_r.body or {}).get("ssoSessionIdleTimeout") if isinstance(realm_r.body, dict) else None
    return {"kc": True, "kc_error": ошибка, "sessions": сессии,
            "twofa": {"on": twofa_on, "enforced": enforced},
            "session_life": _метка_срока(int(idle)) if idle is not None else "",
            "session_life_hours": round(int(idle) / 3600) if idle else None,
            "account_url": (os.getenv("KEYCLOAK_ISSUER")
                            or "http://127.0.0.1:8811/realms/abop") + "/account",
            "scim_on": bool(os.getenv("SCIM_TOKEN", ""))}


@router.post("/api/me/sessions/revoke")
async def отозвать_свои(u: dict = Depends(user)) -> dict:
    """«Выйти со всех устройств»: Keycloak гасит все сессии юзера (users/{sub}/logout).
    Текущий токен останется валиден до exp — минут на пять, потом вход заново."""
    if not kc_admin.configured():
        raise HTTPException(503, "вход без Keycloak (режим разработки) — сессий нет")
    r = await kc_admin.call("POST", f"/admin/realms/{kc_admin.realm()}/users/{_sub(u)}/logout")
    if r.status >= 400:
        raise HTTPException(502, f"Keycloak не погасил сессии (HTTP {r.status})")
    await audit_store.record(_кто(u), "me.sessions.revoke", _sub(u), {})
    obs.log_event("info", "me.sessions.revoke", who=_кто(u))
    return {"ok": True}


@router.post("/api/me/password")
async def сменить_пароль(body: dict, request: Request, u: dict = Depends(user)) -> dict:
    """Смена СВОЕГО пароля: Account REST с токеном человека, Keycloak проверяет старый
    пароль и политику realm — ABOP паролей не видит и не хранит. Сессии после смены
    гасит Keycloak (мокап: «смена отзывает все сессии»)."""
    import httpx
    текущий = str((body or {}).get("current") or "")
    новый = str((body or {}).get("next") or "")
    if not текущий or not новый:
        raise HTTPException(422, "нужны текущий и новый пароль")
    if len(новый) < 8:
        raise HTTPException(422, "новый пароль короче 8 символов — политика не пропустит")
    bearer = request.headers.get("Authorization", "")
    if not bearer.startswith("Bearer "):
        raise HTTPException(503, "вход без Keycloak (режим разработки) — пароль менять негде")
    iss = os.getenv("KEYCLOAK_ISSUER") or "http://127.0.0.1:8811/realms/abop"
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(iss.rstrip("/") + "/account/credentials/password",
                             json={"currentPassword": текущий, "newPassword": новый,
                                   "confirmPassword": новый},
                             headers={"Authorization": bearer})
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(502, f"Keycloak недоступен: {str(ex)[:120]}")
    if r.status_code == 400:
        # KC так отвечает и на неверный старый, и на слабый новый — без тела не различить
        raise HTTPException(422, "Keycloak не принял: старый пароль не подошёл или новый слабее политики")
    if r.status_code >= 400:
        raise HTTPException(502, f"Keycloak отказал (HTTP {r.status_code})")
    await audit_store.record(_кто(u), "me.password", _sub(u), {})   # без значений: пароль — не журнал
    obs.log_event("info", "me.password.changed", who=_кто(u))
    return {"ok": True}


@router.post("/api/me/profile")
async def профиль_имя(body: dict, u: dict = Depends(user)) -> dict:
    """Правка СВОЕГО имени/фамилии. Пишется в Keycloak через admin-мост по своему sub
    (чужого тронуть нельзя — sub из токена), Account REST не подходит: он требует
    полный профиль с email, а email есть не у всех. Аудит — без значений, только факт."""
    b = body or {}
    first = str(b.get("firstName") or "").strip()
    last = str(b.get("lastName") or "").strip()
    if not (first or last):
        raise HTTPException(422, "нужно хотя бы имя или фамилию")
    if len(first) > 60 or len(last) > 60:
        raise HTTPException(422, "слишком длинно (максимум 60 символов)")
    if not kc_admin.configured():
        raise HTTPException(503, "вход без Keycloak (режим разработки) — профиль менять негде")
    r = await kc_admin.call("GET", f"/admin/realms/{kc_admin.realm()}/users/{_sub(u)}")
    if r.status != 200 or not isinstance(r.body, dict):
        raise HTTPException(502, f"Keycloak не отдал профиль (HTTP {r.status})")
    payload = dict(r.body)
    payload["firstName"], payload["lastName"] = first, last
    rp = await kc_admin.call("PUT", f"/admin/realms/{kc_admin.realm()}/users/{_sub(u)}",
                             json=payload)
    if rp.status not in (200, 204):
        raise HTTPException(502, f"Keycloak не сохранил профиль (HTTP {rp.status})")
    await audit_store.record(_кто(u), "me.profile", _sub(u), {})
    obs.log_event("info", "me.profile", who=_кто(u))
    return {"ok": True, "name": (first + " " + last).strip()}


@router.put("/api/admin/access/2fa")
async def политика_2fa(body: dict, u: dict = Depends(user)) -> dict:
    """«Обязать всех» (admin): required-action CONFIGURE_TOTP с defaultAction — при
    следующем входе человек настраивает OTP. Снятие не выкидывает тех, у кого OTP уже
    настроен: ручка про требование при входе, а не про изъятие фактора."""
    require_level(u, "admin")
    enforced = bool((body or {}).get("enforced"))
    if not kc_admin.configured():
        raise HTTPException(503, "Keycloak не настроен (KC_ADMIN_PASS) — политика 2FA не применилась")
    тек = await kc_admin.call(
        "GET", f"/admin/realms/{kc_admin.realm()}/authentication/required-actions/CONFIGURE_TOTP")
    if тек.status != 200:
        raise HTTPException(502, f"Keycloak не отдал required-action (HTTP {тек.status})")
    представление = {"enabled": True, "defaultAction": enforced}
    представление.update({k: тек.body[k] for k in ("alias", "name", "providerId", "priority")
                          if isinstance(тек.body, dict) and k in тек.body})
    r = await kc_admin.call(
        "PUT", f"/admin/realms/{kc_admin.realm()}/authentication/required-actions/CONFIGURE_TOTP",
        json=представление)
    if r.status >= 400:
        raise HTTPException(502, f"Keycloak не принял политику 2FA (HTTP {r.status})")
    await audit_store.record(_кто(u), "access.2fa", "CONFIGURE_TOTP", {"enforced": enforced})
    obs.log_event("info", "access.2fa", enforced=enforced, who=_кто(u))
    return {"ok": True, "enforced": enforced}


@router.put("/api/admin/access/token-life")
async def срок_жизни(body: dict, u: dict = Depends(user)) -> dict:
    """Срок жизни входа (admin): ssoSessionIdleTimeout в часах из мокап-селекта
    (1 / 168 / 720). Access-токен всегда короткий — эта ручка про «как часто
    переспрашивают пароль при простое», не про сам токен."""
    require_level(u, "admin")
    try:
        часы = int((body or {}).get("hours") or 0)
    except (TypeError, ValueError):
        raise HTTPException(422, "hours: 1, 168 или 720")
    if часы not in _СРОКИ:
        raise HTTPException(422, "hours: 1 (час), 168 (7 дней) или 720 (30 дней)")
    if not kc_admin.configured():
        raise HTTPException(503, "Keycloak не настроен (KC_ADMIN_PASS) — срок не применился")
    r = await kc_admin.call("PUT", f"/admin/realms/{kc_admin.realm()}",
                            json={"ssoSessionIdleTimeout": часы * 3600})
    if r.status >= 400:
        raise HTTPException(502, f"Keycloak не принял срок (HTTP {r.status})")
    await audit_store.record(_кто(u), "access.token_life", "realm",
                             {"hours": часы, "label": _метка_срока(часы * 3600)})
    return {"ok": True, "hours": часы, "label": _метка_срока(часы * 3600)}

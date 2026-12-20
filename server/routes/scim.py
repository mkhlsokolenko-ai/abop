# -*- coding: utf-8 -*-
"""SCIM 2.0 — провизионирование людей и отделов из IdP (P1-4).

IdP (Keycloak, Okta, Azure AD, …) толкает пользователей и группы по RFC 7643/7644, а ABOP
переносит их в Keycloak realm через Admin REST. Своей базы учёток у ABOP нет и не должно
быть: единственный источник личности — Keycloak, здесь только перевод SCIM ↔ Keycloak.

Решения:
- **Группа = уровень роли** (analyst / manager / support / admin). Новые роли не создаются:
  уровни заданы кодом (`rbac_map.УРОВНИ`), и самодельная роль всё равно не открыла бы ручки.
  Поэтому POST/DELETE группы отвечают 501/403, а членство правится.
- **Отдел** — атрибут Keycloak `department` (та же ABAC-область, что читает `deps._identity`);
  в SCIM это enterprise-расширение `urn:ietf:params:scim:schemas:extension:enterprise:2.0:User`.
- **externalId** хранится атрибутом `externalId`: по нему IdP находит своего пользователя,
  даже если сменился userName.
- Авторизация — Bearer `SCIM_TOKEN` (не JWT пользователя): у IdP нет учётки в ABOP. Токенов
  может быть несколько через запятую — для ротации без простоя.
"""
from __future__ import annotations

import logging
import os
import re
import secrets

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse

from .. import kc_admin
from ..rbac_map import УРОВНИ

router = APIRouter()
logger = logging.getLogger("abop.scim")

СРЕДА_SCIM = "application/scim+json"

URN_USER = "urn:ietf:params:scim:schemas:core:2.0:User"
URN_ENTERPRISE = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
URN_GROUP = "urn:ietf:params:scim:schemas:core:2.0:Group"
URN_LIST = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
URN_ERROR = "urn:ietf:params:scim:api:messages:2.0:Error"


class ScimError(Exception):
    """Ошибка в формате SCIM; обрабатывается error_handler'ом, зарегистрированным в web_api."""

    def __init__(self, status: int, detail: str, scim_type: str | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.scim_type = scim_type


async def error_handler(_request: Request, exc: ScimError) -> JSONResponse:
    body: dict[str, Any] = {"schemas": [URN_ERROR], "detail": exc.detail, "status": str(exc.status)}
    if exc.scim_type:
        body["scimType"] = exc.scim_type
    return JSONResponse(body, status_code=exc.status, media_type=СРЕДА_SCIM)


def require_scim(authorization: str | None = Header(default=None)) -> None:
    """Bearer-токен IdP: SCIM_TOKEN (можно несколько через запятую)."""
    tokens = [t.strip() for t in (os.getenv("SCIM_TOKEN") or "").split(",") if t.strip()]
    if not tokens:
        raise ScimError(503, "SCIM не включён: задайте SCIM_TOKEN на сервере")
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ScimError(401, "нужен заголовок Authorization: Bearer <SCIM_TOKEN>")
    got = authorization.split(" ", 1)[1].strip()
    if not any(secrets.compare_digest(got, t) for t in tokens):
        raise ScimError(401, "неверный токен SCIM")
    if not kc_admin.configured():
        raise ScimError(503, "Keycloak Admin REST не настроен: задайте KC_ADMIN_PASS")


# ════════════════════════════ перевод Keycloak ↔ SCIM ════════════════════════════

def _путь_пользователей() -> str:
    return f"/admin/realms/{kc_admin.realm()}/users"


def _путь_ролей() -> str:
    return f"/admin/realms/{kc_admin.realm()}/roles"


def _стр(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def _первый(lst: Any) -> str:
    if isinstance(lst, list) and lst:
        return _стр(lst[0])
    return ""


def _имя_полное(usr: dict) -> str:
    return (str(usr.get("firstName") or "") + " " + str(usr.get("lastName") or "")).strip() \
        or str(usr.get("username") or "")


def _отдел(usr: dict) -> str:
    return _первый((usr.get("attributes") or {}).get("department"))


def _внешний(usr: dict) -> str:
    return _первый((usr.get("attributes") or {}).get("externalId"))


def _iso(ms: Any) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError):
        return None


def _ресурс_пользователя(usr: dict, роли: list[str]) -> dict:
    uid = str(usr.get("id") or "")
    имя = _имя_полное(usr)
    meta: dict[str, Any] = {"resourceType": "User", "location": f"/scim/v2/Users/{uid}"}
    создан, изменён = _iso(usr.get("createdTimestamp")), _iso(usr.get("lastModifiedTimestamp"))
    if создан:
        meta["created"] = создан
    if изменён or создан:
        meta["lastModified"] = изменён or создан
    out: dict[str, Any] = {
        "schemas": [URN_USER],
        "id": uid,
        "userName": usr.get("username"),
        "name": {"givenName": usr.get("firstName") or "", "familyName": usr.get("lastName") or "",
                 "formatted": имя},
        "displayName": имя,
        "active": bool(usr.get("enabled", True)),
        "emails": ([{"value": usr["email"], "type": "work", "primary": True}]
                   if usr.get("email") else []),
        "groups": [{"value": r, "display": r, "type": "direct"}
                   for r in sorted(роли, key=lambda x: УРОВНИ.index(x) if x in УРОВНИ else 99)],
        "meta": meta,
    }
    if _внешний(usr):
        out["externalId"] = _внешний(usr)
    if _отдел(usr):
        out["schemas"].append(URN_ENTERPRISE)
        out[URN_ENTERPRISE] = {"department": _отдел(usr)}
    return out


def _ресурс_группы(имя: str, участники: list[dict]) -> dict:
    return {
        "schemas": [URN_GROUP],
        "id": имя,
        "displayName": имя,
        "members": [{"value": str(x.get("id")), "display": x.get("username"), "type": "User"}
                    for x in участники],
        "meta": {"resourceType": "Group", "location": f"/scim/v2/Groups/{имя}"},
    }


def _ответ(данные: Any, status: int = 200, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(данные, status_code=status, media_type=СРЕДА_SCIM,
                        headers=headers or {})


async def _все_пользователи() -> list[dict]:
    r = await kc_admin.call("GET", _путь_пользователей(),
                            params={"max": 1000, "briefRepresentation": "false"})
    if r.status != 200:
        raise ScimError(502, f"Keycloak: не удалось получить пользователей (HTTP {r.status})")
    return r.body if isinstance(r.body, list) else []


async def _пользователь(uid: str) -> dict:
    r = await kc_admin.call("GET", _путь_пользователей() + "/" + uid)
    if r.status == 404:
        raise ScimError(404, "пользователь не найден")
    if r.status != 200 or not isinstance(r.body, dict):
        raise ScimError(502, f"Keycloak: не удалось получить пользователя (HTTP {r.status})")
    return r.body


async def _роли_пользователя(uid: str) -> list[str]:
    r = await kc_admin.call("GET", _путь_пользователей() + "/" + uid + "/role-mappings/realm")
    if r.status != 200 or not isinstance(r.body, list):
        return []
    return [x.get("name") for x in r.body if x.get("name") in УРОВНИ]


async def _уровни_по_людям() -> dict[str, list[str]]:
    """uid → уровни. Четыре запроса (по роли) вместо запроса на каждого человека."""
    карта: dict[str, list[str]] = {}
    for роль in УРОВНИ:
        r = await kc_admin.call("GET", _путь_ролей() + "/" + роль + "/users", params={"max": 1000})
        if r.status != 200 or not isinstance(r.body, list):
            continue
        for x in r.body:
            if x.get("id"):
                карта.setdefault(str(x["id"]), []).append(роль)
    return карта


async def _роль(имя: str) -> dict | None:
    """Представление уровня-роли. На свежем realm роли ещё нет — создаём её сами: уровни
    заданы кодом (`rbac_map.УРОВНИ`), IdP новых ролей не создаёт, но эти четыре обязаны быть."""
    r = await kc_admin.call("GET", _путь_ролей() + "/" + имя)
    if r.status == 200 and isinstance(r.body, dict):
        return r.body
    if r.status != 404:
        return None
    c = await kc_admin.call("POST", _путь_ролей(),
                            json={"name": имя, "description": f"Уровень доступа ABOP: {имя}"})
    if c.status not in (201, 204, 409):
        return None
    g = await kc_admin.call("GET", _путь_ролей() + "/" + имя)
    return g.body if g.status == 200 and isinstance(g.body, dict) else None


async def _назначить(uid: str, имя: str) -> bool:
    роль = await _роль(имя)
    if not роль:
        return False
    r = await kc_admin.call("POST", _путь_пользователей() + "/" + uid + "/role-mappings/realm",
                            json=[роль])
    return r.status in (200, 204)


async def _снять(uid: str, имя: str) -> bool:
    роль = await _роль(имя)
    if not роль:
        return False
    r = await kc_admin.call("DELETE", _путь_пользователей() + "/" + uid + "/role-mappings/realm",
                            json=[роль])
    return r.status in (200, 204)


async def _привести_роли(uid: str, текущие: list[str], цель: set[str]) -> list[str]:
    """Сделать членство в уровнях равным `цель`. Возвращает итоговые роли."""
    for роль in текущие:
        if роль not in цель:
            await _снять(uid, роль)
    for роль in цель - set(текущие):
        if роль in УРОВНИ:
            await _назначить(uid, роль)
    return sorted(цель, key=lambda x: УРОВНИ.index(x))


def _роли_из_групп(body: dict) -> list[str] | None:
    """Уровни из SCIM `groups`; None — поля нет (менять членство не просили)."""
    if "groups" not in body:
        return None
    группы = body.get("groups") or []
    if isinstance(группы, dict):
        группы = [группы]
    out: list[str] = []
    for g in группы:
        v = (g.get("value") or g.get("display")) if isinstance(g, dict) else g
        v = _стр(v)
        if v in УРОВНИ and v not in out:
            out.append(v)
    return out


def _отдел_из(body: dict) -> str:
    ext = body.get(URN_ENTERPRISE) or {}
    return _стр(ext.get("department") if isinstance(ext, dict) else "") or _стр(body.get("department"))


def _почта_из(body: dict) -> str:
    emails = body.get("emails") or []
    if isinstance(emails, dict):
        emails = [emails]
    for e in emails:
        if isinstance(e, dict) and _стр(e.get("value")):
            return _стр(e.get("value"))
    return ""


def _имя_из(body: dict) -> tuple[str, str]:
    name = body.get("name") or {}
    if not isinstance(name, dict):
        name = {}
    given = _стр(name.get("givenName"))
    family = _стр(name.get("familyName"))
    formatted = _стр(name.get("formatted")) or _стр(body.get("displayName"))
    if not (given or family) and formatted:
        части = formatted.split(" ", 1)
        given = части[0]
        family = части[1] if len(части) > 1 else ""
    return given, family


def _kc_тело(usr: dict, изменения: dict) -> dict:
    """Собрать тело PUT из текущего представления Keycloak и правок."""
    out = {
        "id": usr.get("id"),
        "username": изменения.get("username", usr.get("username")),
        "email": изменения.get("email", usr.get("email") or ""),
        "firstName": изменения.get("firstName", usr.get("firstName") or ""),
        "lastName": изменения.get("lastName", usr.get("lastName") or ""),
        "enabled": изменения.get("enabled", usr.get("enabled", True)),
        "emailVerified": usr.get("emailVerified", False),
        "attributes": dict(usr.get("attributes") or {}),
    }
    a = out["attributes"]
    if "externalId" in изменения:
        if изменения["externalId"]:
            a["externalId"] = [изменения["externalId"]]
        else:
            a.pop("externalId", None)
    if "department" in изменения:
        if изменения["department"]:
            a["department"] = [изменения["department"]]
        else:
            a.pop("department", None)
    if not a:
        out.pop("attributes")
    return out


# ════════════════════════════ служебные ресурсы ════════════════════════════

@router.get("/scim/v2/ServiceProviderConfig")
async def service_provider_config(_=Depends(require_scim)) -> JSONResponse:
    return _ответ({
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
        "documentationUri": "/docs/ABOP_API.md",
        "patch": {"supported": True},
        "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": 1000},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": False},
        "authenticationSchemes": [{
            "type": "oauthbearertoken", "name": "Bearer", "description": "SCIM_TOKEN",
            "specUri": "https://www.rfc-editor.org/rfc/rfc6750", "primary": True}],
    })


@router.get("/scim/v2/ResourceTypes")
async def resource_types(_=Depends(require_scim)) -> JSONResponse:
    return _ответ([
        {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:ResourceType"], "id": "User",
         "name": "User", "endpoint": "/Users", "schema": URN_USER},
        {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:ResourceType"], "id": "Group",
         "name": "Group", "endpoint": "/Groups", "schema": URN_GROUP},
    ])


@router.get("/scim/v2/Schemas")
async def schemas(_=Depends(require_scim)) -> JSONResponse:
    def аттр(name: str, typ: str, multi: bool = False, mut: str = "readWrite",
             sub: str | None = None) -> dict:
        a: dict[str, Any] = {"name": name, "type": typ, "multiValued": multi, "mutability": mut,
                             "required": False, "caseExact": False,
                             "uniqueness": "server" if name in ("userName", "externalId") else "none"}
        if sub:
            a["subAttributes"] = [{"name": s, "type": "string", "multiValued": False,
                                   "required": False, "caseExact": False, "mutability": "readWrite"}
                                  for s in sub]
        return a
    return _ответ([
        {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:Schema"], "id": URN_USER,
         "name": "User", "attributes": [
             аттр("userName", "string"), аттр("name", "complex", sub=["givenName", "familyName", "formatted"]),
             аттр("displayName", "string"), аттр("emails", "complex", multi=True, sub=["value", "type", "primary"]),
             аттр("active", "boolean"), аттр("externalId", "string"), аттр("groups", "complex", multi=True,
                                                                          mut="readOnly", sub=["value", "display"])]},
        {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:Schema"], "id": URN_ENTERPRISE,
         "name": "EnterpriseUser", "attributes": [аттр("department", "string")]},
        {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:Schema"], "id": URN_GROUP,
         "name": "Group", "attributes": [аттр("displayName", "string"), аттр("members", "complex", multi=True,
                                                                            sub=["value", "display"])]},
    ])


# ════════════════════════════ Users ════════════════════════════

def _значение_поля(usr: dict, поле: str) -> Any:
    п = поле.lower().replace("urn:ietf:params:scim:schemas:extension:enterprise:2.0:user.", "")
    if п in ("username", "user.name"):
        return str(usr.get("username") or "")
    if п in ("emails.value", "emails", "email"):
        return str(usr.get("email") or "")
    if п == "externalid":
        return _внешний(usr)
    if п == "active":
        return bool(usr.get("enabled", True))
    if п == "displayname":
        return _имя_полное(usr)
    if п == "name.givenname":
        return str(usr.get("firstName") or "")
    if п == "name.familyname":
        return str(usr.get("lastName") or "")
    if п in ("department", "urn:department"):
        return _отдел(usr)
    raise ScimError(400, f"фильтр по полю «{поле}» не поддерживается", "invalidFilter")


def _совпало(usr: dict, фильтр: str) -> bool:
    for часть in re.split(r"\s+and\s+", фильтр.strip(), flags=re.I):
        m = re.match(r'^([\w.:]+)\s+(eq|ne|co|sw|pr)\s*(?:"((?:[^"\\]|\\.)*)"|(\S+))?\s*$',
                     часть.strip(), flags=re.I)
        if not m:
            raise ScimError(400, f"фильтр не поддерживается: {часть}", "invalidFilter")
        поле, оп, кавычки, голое = m.group(1), m.group(2).lower(), m.group(3), m.group(4)
        знач = кавычки if кавычки is not None else голое
        if знач is not None:
            знач = знач.replace('\\"', '"').replace("\\\\", "\\")
        факт = _значение_поля(usr, поле)
        if оп == "pr":
            if not факт:
                return False
            continue
        if isinstance(факт, bool):
            if оп != "eq":
                raise ScimError(400, "для active поддерживается только eq", "invalidFilter")
            if факт != (str(знач).strip().lower() == "true"):
                return False
            continue
        ф, з = str(факт), str(знач or "")
        if оп == "eq" and ф != з:
            return False
        if оп == "ne" and ф == з:
            return False
        if оп == "co" and з not in ф:
            return False
        if оп == "sw" and not ф.startswith(з):
            return False
    return True


@router.get("/scim/v2/Users")
async def list_users(filter_: str | None = Query(default=None, alias="filter"),
                     startIndex: int = 1, count: int = 100,
                     _=Depends(require_scim)) -> JSONResponse:
    if startIndex < 1:
        raise ScimError(400, "startIndex начинается с 1", "invalidValue")
    if count < 1 or count > 200:
        raise ScimError(400, "count должен быть в диапазоне 1..200", "invalidValue")
    люди = await _все_пользователи()
    if filter_:
        люди = [x for x in люди if _совпало(x, filter_)]
    люди.sort(key=lambda x: str(x.get("username") or "").lower())
    всего = len(люди)
    страница = люди[startIndex - 1:startIndex - 1 + count]
    роли = await _уровни_по_людям()
    ресурсы = [_ресурс_пользователя(x, роли.get(str(x.get("id")), [])) for x in страница]
    return _ответ({"schemas": [URN_LIST], "totalResults": всего,
                   "itemsPerPage": len(ресурсы), "startIndex": startIndex,
                   "Resources": ресурсы})


@router.post("/scim/v2/Users")
async def create_user(body: dict, request: Request, _=Depends(require_scim)) -> JSONResponse:
    if not isinstance(body, dict):
        raise ScimError(400, "нужно JSON-тело пользователя", "invalidSyntax")
    username = _стр(body.get("userName"))
    if not username:
        raise ScimError(400, "userName обязателен", "invalidValue")
    given, family = _имя_из(body)
    payload: dict[str, Any] = {"username": username, "enabled": bool(body.get("active", True)),
                               "firstName": given, "lastName": family}
    почта = _почта_из(body)
    if почта:
        payload["email"] = почта
    attrs: dict[str, list[str]] = {}
    if _отдел_из(body):
        attrs["department"] = [_отдел_из(body)]
    if _стр(body.get("externalId")):
        attrs["externalId"] = [_стр(body.get("externalId"))]
    if attrs:
        payload["attributes"] = attrs

    r = await kc_admin.call("POST", _путь_пользователей(), json=payload)
    if r.status == 409:
        raise ScimError(409, f"пользователь «{username}» уже существует", "uniqueness")
    if r.status not in (200, 201):
        raise ScimError(502, f"Keycloak: не удалось создать пользователя (HTTP {r.status})")
    uid = ""
    loc = str((r.headers or {}).get("Location") or (r.headers or {}).get("location") or "")
    if loc:
        uid = loc.rstrip("/").rsplit("/", 1)[-1]
    if not uid:
        нашли = await kc_admin.call("GET", _путь_пользователей(),
                                    params={"username": username, "exact": "true"})
        if нашли.status == 200 and isinstance(нашли.body, list) and нашли.body:
            uid = str(нашли.body[0].get("id") or "")
    if not uid:
        raise ScimError(502, "Keycloak создал пользователя, но не вернул id")

    роли = _роли_из_групп(body) or []
    for роль in роли:
        await _назначить(uid, роль)
    usr = await _пользователь(uid)
    место = str(request.base_url).rstrip("/") + f"/scim/v2/Users/{uid}"
    return _ответ(_ресурс_пользователя(usr, await _роли_пользователя(uid)),
                  status=201, headers={"Location": место})


@router.get("/scim/v2/Users/{uid}")
async def get_user(uid: str, _=Depends(require_scim)) -> JSONResponse:
    usr = await _пользователь(uid)
    return _ответ(_ресурс_пользователя(usr, await _роли_пользователя(uid)))


async def _записать(usr: dict, изменения: dict, роли_цель: set[str] | None) -> dict:
    uid = str(usr.get("id") or "")
    было = _права_человека(usr, await _роли_пользователя(uid))
    if изменения:
        r = await kc_admin.call("PUT", _путь_пользователей() + "/" + uid,
                                json=_kc_тело(usr, изменения))
        if r.status not in (200, 204):
            raise ScimError(502, f"Keycloak: не удалось сохранить пользователя (HTTP {r.status})")
    if роли_цель is not None:
        await _привести_роли(uid, await _роли_пользователя(uid), роли_цель)
    usr = await _пользователь(uid)
    роли = await _роли_пользователя(uid)
    # Шаг 5 плана прав (docs/ACCESS_RIGHTS_IMPL_PLAN.md §5): смена роли, отдела или отключение аккаунта
    # закрывают сессии человека — эпоха + logout в Keycloak. Ошибка крючка не ломает ответ: права
    # в realm уже применены, человек всё равно перелогинится.
    if "enabled" in изменения or "department" in изменения or роли_цель is not None:
        from ..rights import hooks
        try:
            await hooks.on_identity_change(uid, было, _права_человека(usr, роли), by="scim")
        except Exception:  # noqa: BLE001
            logger.exception("scim: сессии после смены прав %s не закрыты", uid)
    return _ресурс_пользователя(usr, роли)


def _права_человека(usr: dict, роли: list[str]) -> dict:
    """То в записи realm, что определяет права человека: роли-уровни, отдел, включён ли аккаунт."""
    отдел = (usr.get("attributes") or {}).get("department")
    return {"roles": sorted(роли),
            "department": (отдел[0] if isinstance(отдел, list) and отдел else str(отдел or "")).strip(),
            "enabled": bool(usr.get("enabled", True))}


@router.put("/scim/v2/Users/{uid}")
async def replace_user(uid: str, body: dict, _=Depends(require_scim)) -> JSONResponse:
    usr = await _пользователь(uid)
    if not isinstance(body, dict):
        raise ScimError(400, "нужно JSON-тело пользователя", "invalidSyntax")
    изменения: dict[str, Any] = {}
    if _стр(body.get("userName")):
        изменения["username"] = _стр(body.get("userName"))
    if "name" in body or "displayName" in body:
        изменения["firstName"], изменения["lastName"] = _имя_из(body)
    if "emails" in body:
        изменения["email"] = _почта_из(body)
    if "active" in body:
        изменения["enabled"] = bool(body.get("active"))
    if "externalId" in body:
        изменения["externalId"] = _стр(body.get("externalId"))
    if URN_ENTERPRISE in body or "department" in body:
        изменения["department"] = _отдел_из(body)
    роли = _роли_из_групп(body)
    return _ответ(await _записать(usr, изменения, set(роли) if роли is not None else None))


def _путь_норм(path: str) -> str:
    п = path.strip()
    if п.lower().startswith(URN_ENTERPRISE.lower()):
        п = п[len(URN_ENTERPRISE):].lstrip(":.")
    return п.lower()


def _значение_почты(val: Any) -> str:
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, dict):
        return _стр(val.get("value"))
    if isinstance(val, list):
        for x in val:
            v = _значение_почты(x)
            if v:
                return v
    return ""


@router.patch("/scim/v2/Users/{uid}")
async def patch_user(uid: str, body: dict, _=Depends(require_scim)) -> JSONResponse:
    usr = await _пользователь(uid)
    if not isinstance(body, dict):
        raise ScimError(400, "нужно JSON-тело PatchOp", "invalidSyntax")
    ops = body.get("Operations") or body.get("operations") or []
    if not isinstance(ops, list):
        raise ScimError(400, "Operations должен быть списком", "invalidSyntax")

    изменения: dict[str, Any] = {}
    роли_set: set[str] | None = None
    роли_add: list[str] = []
    роли_del: list[str] = []

    def применить_поле(path: str, value: Any, op: str) -> None:
        nonlocal роли_set
        п = _путь_норм(path)
        if п == "active":
            if op == "remove":
                raise ScimError(400, "active нельзя удалить — поставьте false", "invalidPath")
            изменения["enabled"] = bool(value)
        elif п == "username":
            изменения["username"] = _стр(value)
        elif п == "name.givenname":
            изменения["firstName"] = _стр(value)
        elif п == "name.familyname":
            изменения["lastName"] = _стр(value)
        elif п in ("name.formatted", "displayname"):
            изменения["firstName"], изменения["lastName"] = _имя_из({"name": {"formatted": _стр(value)}})
        elif п.startswith("emails"):
            изменения["email"] = _значение_почты(value) if op != "remove" else ""
        elif п == "externalid":
            изменения["externalId"] = "" if op == "remove" else _стр(value)
        elif п == "department":
            изменения["department"] = "" if op == "remove" else _стр(value)
        elif п == "groups" or п.startswith("groups["):
            v = value or []
            if isinstance(v, dict):
                v = [v]
            имена = [_стр(x.get("value") or x.get("display")) if isinstance(x, dict) else _стр(x)
                     for x in v] if isinstance(v, list) else []
            имена = [x for x in имена if x in УРОВНИ]
            if op == "replace":
                роли_set = set(имена)
            elif op == "add":
                роли_add.extend(имена)
            else:
                роли_del.extend(имена)
        else:
            raise ScimError(400, f"путь «{path}» не поддерживается", "invalidPath")

    for op in ops:
        if not isinstance(op, dict):
            raise ScimError(400, "операция должна быть объектом", "invalidSyntax")
        имя_оп = _стр(op.get("op")).lower()
        if имя_оп not in ("add", "replace", "remove"):
            raise ScimError(400, f"операция «{op.get('op')}» не поддерживается", "invalidSyntax")
        path = _стр(op.get("path"))
        val = op.get("value")
        if not path:
            if имя_оп == "remove":
                raise ScimError(400, "remove требует path", "invalidSyntax")
            if not isinstance(val, dict):
                raise ScimError(400, "add/replace без path требует объект", "invalidSyntax")
            for k, v in val.items():
                if k == "groups":
                    применить_поле("groups", v, имя_оп)
                else:
                    применить_поле(k, v, имя_оп)
            continue
        применить_поле(path, val, имя_оп)

    if роли_set is None:
        текущие = set(await _роли_пользователя(uid))
        цель = (текущие | set(роли_add)) - set(роли_del) if (роли_add or роли_del) else None
    else:
        цель = set(роли_set)
    return _ответ(await _записать(usr, изменения, цель))


@router.delete("/scim/v2/Users/{uid}")
async def delete_user(uid: str, _=Depends(require_scim)) -> Response:
    r = await kc_admin.call("DELETE", _путь_пользователей() + "/" + uid)
    if r.status == 404:
        raise ScimError(404, "пользователь не найден")
    if r.status not in (200, 204):
        raise ScimError(502, f"Keycloak: не удалось удалить пользователя (HTTP {r.status})")
    return Response(status_code=204)


# ════════════════════════════ Groups (= уровни ролей) ════════════════════════════

async def _участники(роль: str) -> list[dict]:
    r = await kc_admin.call("GET", _путь_ролей() + "/" + роль + "/users", params={"max": 1000})
    return r.body if r.status == 200 and isinstance(r.body, list) else []


@router.get("/scim/v2/Groups")
async def list_groups(_=Depends(require_scim)) -> JSONResponse:
    ресурсы = [_ресурс_группы(роль, await _участники(роль)) for роль in УРОВНИ]
    return _ответ({"schemas": [URN_LIST], "totalResults": len(ресурсы),
                   "itemsPerPage": len(ресурсы), "startIndex": 1, "Resources": ресурсы})


@router.post("/scim/v2/Groups")
async def create_group(_body: dict, _=Depends(require_scim)) -> JSONResponse:
    raise ScimError(501, "новые группы не создаются: уровни ролей заданы кодом "
                         "(analyst/manager/support/admin), IdP может только менять членство",
                    "mutability")


@router.get("/scim/v2/Groups/{gid}")
async def get_group(gid: str, _=Depends(require_scim)) -> JSONResponse:
    if gid not in УРОВНИ:
        raise ScimError(404, "группа не найдена")
    return _ответ(_ресурс_группы(gid, await _участники(gid)))


@router.patch("/scim/v2/Groups/{gid}")
async def patch_group(gid: str, body: dict, _=Depends(require_scim)) -> JSONResponse:
    if gid not in УРОВНИ:
        raise ScimError(404, "группа не найдена")
    if not isinstance(body, dict):
        raise ScimError(400, "нужно JSON-тело PatchOp", "invalidSyntax")
    ops = body.get("Operations") or body.get("operations") or []
    if not isinstance(ops, list):
        raise ScimError(400, "Operations должен быть списком", "invalidSyntax")
    for op in ops:
        if not isinstance(op, dict):
            raise ScimError(400, "операция должна быть объектом", "invalidSyntax")
        имя_оп = _стр(op.get("op")).lower()
        path = _путь_норм(_стр(op.get("path")))
        if имя_оп not in ("add", "remove", "replace") or (path and path != "members"):
            raise ScimError(400, "группа поддерживает только add/remove/replace members", "invalidPath")
        члены = op.get("value") or []
        if isinstance(члены, dict):
            члены = члены.get("members") if "members" in члены else [члены]
        if not isinstance(члены, list):
            raise ScimError(400, "members должен быть списком", "invalidValue")
        uids = [_стр(m.get("value") if isinstance(m, dict) else m) for m in члены]
        uids = [x for x in uids if x]
        if имя_оп == "replace":
            # SCIM replace = «ровно этот состав»: лишних снимаем, новых назначаем.
            текущие = {str(x.get("id")) for x in await _участники(gid)}
            for uid in текущие - set(uids):
                await _снять(uid, gid)
            for uid in uids:
                await _назначить(uid, gid)
            continue
        for uid in uids:
            if имя_оп == "remove":
                await _снять(uid, gid)
            else:
                await _назначить(uid, gid)
    return _ответ(_ресурс_группы(gid, await _участники(gid)))


@router.delete("/scim/v2/Groups/{gid}")
async def delete_group(gid: str, _=Depends(require_scim)) -> JSONResponse:
    raise ScimError(403, f"группа «{gid}» — уровень роли из кода, удалить её нельзя", "mutability")

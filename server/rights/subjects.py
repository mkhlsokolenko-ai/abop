"""Субъекты прав (шаг 3 плана имплементации, docs/ACCESS_RIGHTS_IMPL_PLAN.md §3.1).

Люди — из Keycloak тем же путём, что Админ-панель (`routes/admin.py::admin_users`), агенты и
отделы — из их сторов. Здесь только чтение: права в Keycloak не пишутся, читаются роли и отдел
из кадров. Люди кэшируются на 30 секунд — по ним ходит каждая строка списка «Пользователи».
subject_id человека — id пользователя Keycloak (совпадает с `sub` токена)."""

from __future__ import annotations

import time

from .. import agent_store, families_store, kc_admin
from ..deps import _LEVELS, _role_level, СЕРВИС_ПРЕФИКС

TTL = 30.0
_КЭШ: dict = {"ts": 0.0, "users": [], "services": []}

# Пользователь сервис-аккаунта клиента Keycloak (username = service-account-<clientId>) — не человек
# (шаг 4 прав, G8): отдельный вид субъекта `service` с атрибутами на пользователе в realm —
# отдел-владелец (тот же `department`, что у людей), кто завёл и срок.

# Роли вне лестницы, которые вправе появляться строками грантов (доп. роли). Лестница — deps._LEVELS.
EXTRA_ROLES: tuple = ("auditor", "viewer")


def levels() -> list[dict]:
    """Лестница снизу вверх: [{id, level, ladder: true}] — выдаётся строками, кроме admin."""
    return [{"id": lv, "level": i, "ladder": True} for i, lv in enumerate(_LEVELS)]


def known_roles(seen: list[str] = ()) -> list[dict]:
    """Каталог ролей: лестница + доп. роли (известные из кодца и реально встреченные у людей)."""
    out = levels()
    for r in sorted({x for x in list(EXTRA_ROLES) + list(seen) if x and x not in _LEVELS}):
        out.append({"id": r, "level": None, "ladder": False})
    return out


async def users() -> list[dict]:
    """Люди realm: [{id, username, email, name, enabled, roles, level, dept_id, department}].
    Без настройки админ-API — пусто; при сбое Keycloak — прошлый список (права не должны
    пропадать из-за дышащего IdP)."""
    if not kc_admin.configured():
        return []
    await _загрузить()
    return [dict(x) for x in _КЭШ["users"]]


async def services() -> list[dict]:
    """Сервис-аккаунты realm — headless-клиенты: [{id, client_id, username, name, enabled, roles, level,
    dept_id, department, created_by, created_by_sub, until}]. Заведённые до шага 4 (роли создателя
    без отдела и срока) читаются тем же списком — с пустыми `dept_id`/`until`, это видно в витрине."""
    if not kc_admin.configured():
        return []
    await _загрузить()
    return [dict(x) for x in _КЭШ["services"]]


async def service(uid: str) -> dict | None:
    return next((x for x in await services() if x["id"] == uid), None)


def invalidate() -> None:
    """Сброс кэша realm — после записи в Keycloak (клиент заведён, аккаунт отключён), чтобы шлюз и
    витрина не ждали 30 секунд."""
    _КЭШ["ts"] = 0.0


def _атрибут(usr: dict, имя: str) -> str:
    return str(((usr.get("attributes") or {}).get(имя) or [""])[0] or "").strip()


async def _загрузить() -> None:
    """Один опрос realm — люди и сервис-аккаунты вместе (тот же список /users)."""
    if not kc_admin.configured():
        return
    if _КЭШ["users"] and time.monotonic() - _КЭШ["ts"] < TTL:
        return
    realm = kc_admin.realm()
    r = await kc_admin.call("GET", f"/admin/realms/{realm}/users", params={"max": 200})
    if r.status != 200 or not isinstance(r.body, list):
        return
    люди: list[dict] = []
    сервисы: list[dict] = []
    for usr in r.body:
        uid = usr.get("id")
        roles: list = []
        try:
            rr = await kc_admin.call("GET", f"/admin/realms/{realm}/users/{uid}/role-mappings/realm")
            roles = [x.get("name") for x in (rr.body if rr.status == 200 and isinstance(rr.body, list) else [])
                     if isinstance(x, dict) and x.get("name")]
        except Exception:  # noqa: BLE001 — роли не прочитались: субъект остаётся с базовым уровнем
            pass
        dept = _атрибут(usr, "department")
        username = str(usr.get("username") or "")
        if username.startswith(СЕРВИС_ПРЕФИКС):
            сервисы.append({"id": uid, "username": username, "client_id": username[len(СЕРВИС_ПРЕФИКС):],
                            "name": username[len(СЕРВИС_ПРЕФИКС):], "enabled": usr.get("enabled", True),
                            "roles": roles, "level": _role_level(roles), "dept_id": dept, "department": dept or "—",
                            "created_by": _атрибут(usr, "created_by"), "created_by_sub": _атрибут(usr, "created_by_sub"),
                            "until": _атрибут(usr, "until")})
            continue
        люди.append({"id": uid, "username": username, "email": usr.get("email"),
                     "name": (usr.get("firstName", "") + " " + usr.get("lastName", "")).strip() or username,
                     "enabled": usr.get("enabled", True), "roles": roles, "level": _role_level(roles),
                     "dept_id": dept, "department": dept or "—"})
    люди.sort(key=lambda x: (_LEVELS.index(x["level"]) * -1, x["username"] or ""))
    сервисы.sort(key=lambda x: x["client_id"])
    _КЭШ.update(ts=time.monotonic(), users=люди, services=сервисы)


async def user(uid: str) -> dict | None:
    return next((x for x in await users() if x["id"] == uid), None)


async def agents(q: str = "", limit: int = 500) -> list[dict]:
    """Агенты арендатора (не retired): [{id, name, family, role, status, version, autonomy_max, created_at,
    source, engine}] — как `agent_store.list_for`, с поиском по имени."""
    items = await agent_store.list_for(None, limit=limit)
    q = (q or "").strip().lower()
    return [a for a in items if not q or q in (a.get("name") or "").lower() or q in a.get("id", "")]


async def agent(aid: str) -> dict | None:
    return await agent_store.get(aid)


async def departments() -> list[dict]:
    """Отделы = семьи: [{id, title, mission, kind, builtin, members, head_sub, status, hr_key}].
    Поля реестра отдела (шаг 2 плана прав) — руководитель, `active|archived`, кадровый ключ."""
    return [{"id": f["id"], "title": f.get("title") or f["id"], "mission": f.get("mission") or "",
             "kind": f.get("kind") or "", "builtin": bool(f.get("builtin")), "members": f.get("members") or {},
             "head_sub": f.get("head_sub") or None, "status": f.get("status") or "active", "hr_key": f.get("hr_key") or None}
            for f in await families_store.all()]


async def set_registry(fid: str, **fields) -> dict | None:
    return await families_store.set_registry(fid, **fields)


async def department(fid: str) -> dict | None:
    return next((d for d in await departments() if d["id"] == fid), None)


async def departments_map() -> dict[str, str]:
    """id отдела → название (для строк «отдел · роль»)."""
    return {d["id"]: d["title"] for d in await departments()}


def owner_of(created_by: str, people: list[dict], created_by_sub: str = "") -> dict | None:
    """Владелец агента: по `created_by_sub` (устойчивый id), у версий до 19.12 — по `created_by`
    (sub, username или имя — как совпало). Не найден — None
    (агент остаётся на строках org и потолке отдела, без звена владельца)."""
    sb = (created_by_sub or "").strip()
    if sb:
        hit = next((p for p in people if sb == p["id"]), None)
        if hit:
            return hit
    cb = (created_by or "").strip()
    if not cb or cb == "dev":
        return None
    return next((p for p in people if cb in (p["id"], p.get("username"), p.get("name"), p.get("email"))), None)


async def owner_sub_of(agent: dict) -> str:
    """sub владельца агента — инициатор автономного прогона (шаг 4, G7): `created_by_sub` версий,
    у заведённых до 19.12 — по имени `created_by` через realm. Не найден — пусто."""
    audit_id = agent.get("contract_audit_id") or str(agent.get("id") or "").split(".v")[0]
    sb = await agent_store.owner_sub(audit_id)
    if sb:
        return sb
    hit = owner_of(agent.get("created_by") or "", await users())
    return hit["id"] if hit else ""

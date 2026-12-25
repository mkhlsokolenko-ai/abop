# -*- coding: utf-8 -*-
"""Админ-панель: люди и роли из Keycloak, штат из Redmine, аудит ИБ, настройки среды, лимиты.

Пятый домен, вынесенный из монолита (ADR-052, docs/RASKLADKA_SERVERA.md). Домен связный и
замкнутый: ручки читают Keycloak/Redmine и четыре стора, и ни одна другая часть сервиса в них не
заглядывает. Единственное наружу — `nlu_config` (пороги подбора) осталась в монолите: это
настройка ПОДБОРА, а не админки, и её зовут планировщик и NLU.

Главное правило домена сохранено дословно: матрица прав **выводится** из гейтов кода
(`rbac_map.собрать()`), а не задаётся константой. Словесное описание уровня (`POLICY_УРОВНЕЙ`) —
подпись к матрице, не сама матрица: раньше экран отвечал на вопрос «что мы написали про права»
вместо «как они работают».

Зависимости наружу: `server/deps` (кто пользователь и что ему можно) и сторы. `web_api` отсюда
не импортируется.
"""
from __future__ import annotations

import os

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from .. import admin_store, audit_store, bot_links, cachebus, clients, dlq_store, hitl_store, kc_admin
from .. import tenancy
from .. import observability as obs
from .. import pipeline_store, rbac_map, run_bus, run_queue, run_store, runner
from ..deps import _LEVELS, _role_level, require_level, user
from ..rbac_map import УРОВНИ
from .scim import _назначить, _роли_пользователя, _снять

from cli import ape
from .. import agent_store, assembly, audit_store, contract_store, ingress
from ..deps import can_see_family, user
from .agents import _resolve_role
from .agents import _skills_reading_data

router = APIRouter()


# Каталог демо-пакетов считается от КОРНЯ репозитория. При расщеплении монолита этот код
# уехал на уровень глубже (server/ → server/routes/), и `parents[1]` стал указывать в
# server/demo: «Собрать и запустить» молча отвечало «нет демо-пакета». Путь от корня
# пакета, а не от файла, — и тест, который это сторожит.
_DEMO_DIR = Path(__file__).resolve().parents[2] / "demo"




@router.get("/api/admin/llm")
async def admin_llm_get(u: dict = Depends(user)) -> dict:
    """Текущий self-host LLM-эндпоинт (для UI-настройки «эндпоинт бокса»)."""
    return {"llm": clients.llm_active()}


@router.post("/api/admin/llm")
async def admin_llm_set(body: dict, u: dict = Depends(user)) -> dict:
    """1-клик переключение self-host LLM-эндпоинта БЕЗ правки .env/рестарта. Тело:
    {base_url, model?, api_key?}. Сохраняется в admin_config (PG, переживает рестарт) + инжект в clients.
    Пустой base_url → сброс на env. manager+."""
    require_level(u, "manager")
    base_url = str((body or {}).get("base_url", "")).strip()
    cfg = {}
    if base_url:
        cfg = {"base_url": base_url,
               "model": str((body or {}).get("model", "")).strip() or None,
               "api_key": str((body or {}).get("api_key", "")).strip() or None}
        cfg = {k: v for k, v in cfg.items() if v}
    clients.set_llm_override(cfg)
    await admin_store.save("llmOverride", cfg, editor=u.get("name") or u.get("sub") or "dev")
    await cachebus.notify("llm")   # применить на других репликах
    await audit_store.record(u.get("name") or "dev", "admin.llm", "llmOverride",
                             {"base_url": base_url or "(reset to env)"}, severity="info")
    return {"ok": True, "llm": clients.llm_active()}


# ═══════════════ АДМИН-ПАНЕЛЬ: реальные пользователи (Keycloak) и штат (Redmine) ═══════════════

def _kc_base() -> str:
    """Базовый URL Keycloak (без /realms/...), из KEYCLOAK_ADMIN_BASE или ISSUER."""
    base = os.getenv("KEYCLOAK_ADMIN_BASE")
    if base:
        return base.rstrip("/")
    iss = os.getenv("KEYCLOAK_ISSUER") or "http://127.0.0.1:8811/realms/abop"
    return iss.split("/realms/")[0].rstrip("/")


_KC_НЕ_НАСТРОЕН = ("админ-API Keycloak не настроено: нет KC_ADMIN_PASS (env) и секрета "
                   "keycloak/admin-pass в менеджере секретов. Пользователи, роли и штат ведутся "
                   "в Keycloak — без доступа к нему читать нечего.")


def _kc_configured() -> bool:
    """Настроено ли админ-API Keycloak. READ-ручки при `false` отвечают 200 с пустым телом и
    причиной: 501 «не реализовано» было неправдой — ручка реализована, просто не настроена, и
    браузер писал ошибку в консоль на каждой загрузке."""
    return kc_admin.configured()


async def _kc_admin_token(client) -> str:
    """Токен админа Keycloak (realm master, client admin-cli) по KC_ADMIN_USER/KC_ADMIN_PASS."""
    usr = os.getenv("KC_ADMIN_USER", "admin")
    pw = kc_admin._pass()
    if not pw:
        raise HTTPException(501, "KC_ADMIN_PASS не задан на сервере (нужен для админ-панели)")
    r = await client.post(_kc_base() + "/realms/master/protocol/openid-connect/token",
                          data={"client_id": "admin-cli", "grant_type": "password",
                                "username": usr, "password": pw})
    if r.status_code != 200:
        raise HTTPException(502, "Keycloak admin: не удалось получить токен")
    return r.json()["access_token"]


@router.get("/api/admin/users")
async def admin_users(u: dict = Depends(user)) -> dict:
    """Реальные пользователи Keycloak realm abop: роли (уровень) + отдел (ABAC). Только admin/support."""
    require_level(u, "support")
    if not _kc_configured():
        return {"users": [], "configured": False, "reason": _KC_НЕ_НАСТРОЕН}
    import httpx
    realm = (os.getenv("KEYCLOAK_ISSUER") or "/realms/abop").split("/realms/")[-1].strip("/") or "abop"
    async with httpx.AsyncClient(timeout=20) as c:
        at = await _kc_admin_token(c)
        h = {"Authorization": "Bearer " + at}
        ru = await c.get(_kc_base() + f"/admin/realms/{realm}/users?max=200", headers=h)
        if ru.status_code != 200:
            raise HTTPException(502, "Keycloak: не удалось получить пользователей")
        out = []
        for usr in ru.json():
            uid = usr.get("id")
            roles = []
            try:
                rr = await c.get(_kc_base() + f"/admin/realms/{realm}/users/{uid}/role-mappings/realm", headers=h)
                roles = [x.get("name") for x in (rr.json() if rr.status_code == 200 else []) if x.get("name")]
            except Exception:  # noqa: BLE001
                pass
            attrs = usr.get("attributes") or {}
            dept = (attrs.get("department") or [None])[0]
            level = _role_level(roles)
            if level == "admin":
                dept = "*"     # сквозной доступ — только admin; support без отдела — только общее (fail-closed)
            name = (usr.get("firstName", "") + " " + usr.get("lastName", "")).strip() or usr.get("username")
            out.append({"id": uid, "username": usr.get("username"), "email": usr.get("email"),
                        "name": name, "enabled": usr.get("enabled", True),
                        "roles": roles, "level": level, "department": dept or "—",
                        "totp": "CONFIGURE_TOTP" in (usr.get("requiredActions") or [])})
    out.sort(key=lambda x: (_LEVELS.index(x["level"]) * -1, x["username"] or ""))
    return {"users": out, "realm": realm}


# ═══════════════════ Онбординг из админки: те же люди, что придут по SCIM ═══════════════════
# SCIM — путь для IdP; эти ручки — для пилота и первичной настройки, когда IdP ещё не подключён.
# Источник по-прежнему Keycloak: ABOP не заводит вторую базу учёток.

async def _kc_user(uid: str) -> dict:
    r = await kc_admin.call("GET", f"/admin/realms/{kc_admin.realm()}/users/{uid}")
    if r.status == 404:
        raise HTTPException(404, "пользователь не найден")
    if r.status != 200 or not isinstance(r.body, dict):
        raise HTTPException(502, f"Keycloak: не удалось получить пользователя (HTTP {r.status})")
    return r.body


def _отдел_человека(usr: dict) -> str:
    """Атрибут `department` записи realm — строкой (в Keycloak он список)."""
    d = (usr.get("attributes") or {}).get("department")
    return str(d[0] if isinstance(d, list) and d else (d or "")).strip()


def _имя_из_тела(b: dict) -> tuple[str, str]:
    name = str(b.get("name") or "").strip()
    given = str(b.get("firstName") or "").strip()
    family = str(b.get("lastName") or "").strip()
    if name and not (given or family):
        части = name.split(" ", 1)
        given, family = части[0], (части[1] if len(части) > 1 else "")
    return given, family


def _роль_из_тела(b: dict) -> str:
    role = str(b.get("role") or "").strip()
    if role and role not in УРОВНИ:
        raise HTTPException(422, f"роль должна быть одной из: {', '.join(УРОВНИ)}")
    return role


async def _id_созданного(r, username: str) -> str:
    uid = ""
    loc = str((r.headers or {}).get("Location") or (r.headers or {}).get("location") or "")
    if loc:
        uid = loc.rstrip("/").rsplit("/", 1)[-1]
    if not uid:
        нашли = await kc_admin.call("GET", f"/admin/realms/{kc_admin.realm()}/users",
                                    params={"username": username, "exact": "true"})
        if нашли.status == 200 and isinstance(нашли.body, list) and нашли.body:
            uid = str(нашли.body[0].get("id") or "")
    if not uid:
        raise HTTPException(502, "Keycloak создал пользователя, но не вернул id")
    return uid


@router.post("/api/admin/users")
async def admin_user_create(body: dict, u: dict = Depends(user)) -> dict:
    """Завести человека в Keycloak (admin+). Тело: {username, email?, name?|firstName+lastName?,
    department?, role?, active?, password?, invite_bot?}. При приглашении вход закрыт до проверки кода.

    Дублирует не SCIM, а первичную настройку: когда IdP ещё не подключён, отдел заводится отсюда.
    После подключения SCIM источником правды остаётся IdP — ручное заведение не мешает ему.
    """
    require_level(u, "admin")
    b = body or {}
    if not _kc_configured():
        raise HTTPException(503, _KC_НЕ_НАСТРОЕН)
    username = str(b.get("username") or "").strip()
    if not username:
        raise HTTPException(422, "username обязателен")
    role = _роль_из_тела(b)
    given, family = _имя_из_тела(b)
    payload: dict = {"username": username, "enabled": bool(b.get("active", True)),
                     "firstName": given, "lastName": family}
    email = str(b.get("email") or "").strip()
    invite_bot = b.get("invite_bot") is True
    if invite_bot and (not payload["enabled"] or not email):
        raise HTTPException(422, "Для приглашения в Telegram нужны почта и активная учётная запись")
    if invite_bot:
        payload["enabled"] = False
    if email:
        payload["email"] = email
    attrs: dict[str, list[str]] = {}
    if str(b.get("department") or "").strip():
        attrs["department"] = [str(b["department"]).strip()]
    if attrs:
        payload["attributes"] = attrs
    if str(b.get("password") or ""):
        payload["credentials"] = [{"type": "password", "value": str(b["password"]),
                                   "temporary": False}]
    пароль_сгенерирован = ""
    if not payload.get("credentials"):
        # Пароль не передали — генерируем действующий сами: человек без пароля не вошёл бы,
        # а «завести руками в Keycloak» — ровно то, от чего экран избавляет. НЕ временный:
        # password grant (веб и тонкий клиент) не пускает с required action — смена пароля
        # живёт в профиле платформы (/api/me/password, Account REST проверит старый).
        # Значение возвращается ОДИН раз в ответе (в БД/аудит не попадает).
        import secrets as _sec
        алфавит = "23456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz"
        пароль_сгенерирован = "".join(_sec.choice(алфавит) for _ in range(12))
        payload["credentials"] = [{"type": "password", "value": пароль_сгенерирован,
                                   "temporary": False}]

    r = await kc_admin.call("POST", f"/admin/realms/{kc_admin.realm()}/users", json=payload)
    if r.status == 409:
        raise HTTPException(409, f"пользователь «{username}» уже существует")
    if r.status not in (200, 201):
        raise HTTPException(502, f"Keycloak: не удалось создать пользователя (HTTP {r.status})")
    uid = await _id_созданного(r, username)
    if role:
        await _назначить(uid, role)
    editor = u.get("name") or u.get("sub") or "dev"
    await audit_store.record(editor, "admin.user.create", username,
                             {"department": str(b.get("department") or ""), "role": role})
    extra = {}
    if invite_bot:
        from .bot import пригласить_нового
        # KC уже создал сотрудника. Повторять нужно только приглашение, не создание.
        try:
            invite = await пригласить_нового(uid, email, u)
            extra["bot_invite"] = {"mail_ok": invite["mail_ok"], "id": invite["id"]}
        except Exception as exc:
            obs.log_event("warning", "admin.user.invite_failed", uid=uid, error=type(exc).__name__)
            extra["bot_invite"] = {"mail_ok": False}
    return {**extra, "ok": True, "id": uid, "username": username, "role": role or "analyst",
            "password": пароль_сгенерирован or str(b.get("password") or ""),
            "generated": bool(пароль_сгенерирован),
            "note": "действующий пароль — показывается один раз; сменит сам в профиле платформы"
                    if пароль_сгенерирован else ""}


@router.patch("/api/admin/users/{uid}")
async def admin_user_patch(uid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Изменить человека: роль, отдел, статус, почту, имя, 2FA (admin+). Пустая роль снимает
    уровень — действует умолчание кода (analyst). Остальные уровни при смене роли снимаются:
    уровень один.

    Права (роль/отдел) приезжают в токене: они применяются при СЛЕДУЮЩЕМ входе человека. Ответ
    честно говорит `rights_changed`, а тело `{"logout": true}` гасит живые сессии сразу —
    Keycloak перевыпустит токен уже с новыми правами, человеку достаточно перелогиниться.
    `{"totp": true}` — required-action CONFIGURE_TOTP: при следующем входе KC проведёт
    настройку приложения-аутентификатора (QR), `{"totp": false}` — снимает требование."""
    require_level(u, "admin")
    b = body or {}
    if not _kc_configured():
        raise HTTPException(503, _KC_НЕ_НАСТРОЕН)
    cur = await _kc_user(uid)
    роли_до = await _роли_пользователя(uid)     # шаг 5 прав: что было — решает, закрывать ли сессии
    payload = {
        "id": uid,
        "username": str(b.get("username") or cur.get("username") or ""),
        "email": str((b.get("email") if "email" in b else cur.get("email")) or ""),
        "firstName": cur.get("firstName") or "",
        "lastName": cur.get("lastName") or "",
        "enabled": bool(b.get("enabled", b.get("active", cur.get("enabled", True)))),
        "emailVerified": cur.get("emailVerified", False),
        "attributes": dict(cur.get("attributes") or {}),
    }
    if any(k in b for k in ("name", "firstName", "lastName")):
        payload["firstName"], payload["lastName"] = _имя_из_тела(b)
    if "department" in b:
        d = str(b.get("department") or "").strip()
        if d:
            payload["attributes"]["department"] = [d]
        else:
            payload["attributes"].pop("department", None)
    if "totp" in b:
        # 2FA: required-action CONFIGURE_TOTP — KC спросит код при следующем входе
        действия = [str(x) for x in (cur.get("requiredActions") or [])]
        if b.get("totp"):
            if "CONFIGURE_TOTP" not in действия:
                действия.append("CONFIGURE_TOTP")
        else:
            действия = [x for x in действия if x != "CONFIGURE_TOTP"]
        if действия:
            payload["requiredActions"] = действия
    if not payload["attributes"]:
        payload.pop("attributes")
    r = await kc_admin.call("PUT", f"/admin/realms/{kc_admin.realm()}/users/{uid}", json=payload)
    if r.status not in (200, 204):
        raise HTTPException(502, f"Keycloak: не удалось сохранить пользователя (HTTP {r.status})")

    if "role" in b:
        роль = _роль_из_тела(b)
        текущие = await _роли_пользователя(uid)
        for old in текущие:
            if old != роль:
                await _снять(uid, old)
        if роль and роль not in текущие:
            await _назначить(uid, роль)
    editor = u.get("name") or u.get("sub") or "dev"
    await audit_store.record(editor, "admin.user.update", payload["username"],
                             {"fields": sorted(b.keys()), "role": b.get("role")})
    права_менялись = any(k in b for k in ("role", "department"))
    # Смена роли/отдела или отключение человека гасит его бот-привязки: токен `abopbt_` несёт
    # уровень и отдел на момент привязки, продолжать с ними после смены прав нельзя.
    # `{"bot_unbind": true}` — явное «отвязать Telegram» из карточки бота, права не трогаем.
    отвязать_бота = bool(b.get("bot_unbind"))
    бот_отвязан = 0
    if права_менялись or not payload["enabled"] or отвязать_бота:
        бот_отвязан = await bot_links.погасить_привязки(uid, tenancy.текущий())
    # Шаг 5 плана прав (docs/ACCESS_RIGHTS_IMPL_PLAN.md §5): смена роли, отдела или отключение ВСЕГДА
    # закрывают сессии — эпоха в rights_subjects + logout в Keycloak, аудит `session_close`
    # (`server/rights/hooks.py`). Кнопочный `{"logout": true}` ниже — погасить ещё раз, без смены прав.
    сессии_закрыты = False
    if права_менялись or not payload["enabled"]:
        from ..rights import hooks as _rights_hooks
        отдел_после = (payload.get("attributes") or {}).get("department") or [""]
        try:
            сессии_закрыты = bool(await _rights_hooks.on_identity_change(
                uid, {"roles": роли_до, "department": _отдел_человека(cur), "enabled": bool(cur.get("enabled", True))},
                {"roles": await _роли_пользователя(uid), "department": str(отдел_после[0] or ""),
                 "enabled": bool(payload["enabled"])}, by=editor))
        except Exception as _ex:  # noqa: BLE001 — права в realm уже применены, ответ не ломаем
            obs.log_event("warning", "admin.user.sessions_close_failed", uid=uid, error=str(_ex)[:200])
    сессии_погашены = False
    if права_менялись and b.get("logout"):
        rl = await kc_admin.call("POST", f"/admin/realms/{kc_admin.realm()}/users/{uid}/logout")
        сессии_погашены = rl.status < 400
    действия_итог = payload.get("requiredActions", cur.get("requiredActions") or [])
    return {"ok": True, "id": uid, "username": payload["username"],
            "roles": await _роли_пользователя(uid),
            "totp": "CONFIGURE_TOTP" in действия_итог,
            "rights_changed": права_менялись, "sessions_killed": сессии_погашены,
            "sessions_closed": сессии_закрыты,
            "bot_revoked": бот_отвязан}


@router.post("/api/admin/users/{uid}/logout")
async def admin_user_logout(uid: str, u: dict = Depends(user)) -> dict:
    """Отзыв сессий человека (admin, §5.11): Keycloak гасит его живые входы сразу,
    учётку не трогая — «права отозваны, перелогинься». Смена роли уже писала это
    обещание в тосты мокапа; теперь действие живое."""
    require_level(u, "admin")
    if not _kc_configured():
        raise HTTPException(503, _KC_НЕ_НАСТРОЕН)
    cur = await _kc_user(uid)
    r = await kc_admin.call("POST", f"/admin/realms/{kc_admin.realm()}/users/{uid}/logout")
    if r.status >= 400:
        raise HTTPException(502, f"Keycloak не погасил сессии (HTTP {r.status})")
    editor = u.get("name") or u.get("sub") or "dev"
    await audit_store.record(editor, "admin.user.logout", str(cur.get("username") or uid), {})
    return {"ok": True, "id": uid, "username": cur.get("username") or ""}


@router.post("/api/admin/users/{uid}/password")
async def admin_user_password(uid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Выдать человеку новый пароль (admin+). Значение живёт только в Keycloak: ABOP его не
    хранит, не логирует и не возвращает — в аудит попадает сам факт сброса, без секрета.
    Умолчание — действующий пароль: password grant (веб и тонкий клиент) не пускает с
    required action, смена живёт в профиле платформы. `temporary=true` — для каналов
    с браузерным входом (PKCE-десктоп): Keycloak сам покажет смену."""
    require_level(u, "admin")
    b = body or {}
    pw = str(b.get("password") or "")
    if len(pw) < 8:
        raise HTTPException(422, "пароль короче 8 символов")
    if not _kc_configured():
        raise HTTPException(503, _KC_НЕ_НАСТРОЕН)
    cur = await _kc_user(uid)
    temporary = bool(b.get("temporary", False))
    r = await kc_admin.call("PUT", f"/admin/realms/{kc_admin.realm()}/users/{uid}/reset-password",
                            json={"type": "password", "value": pw, "temporary": temporary})
    if r.status not in (200, 204):
        raise HTTPException(502, f"Keycloak не принял пароль (HTTP {r.status})")
    editor = u.get("name") or u.get("sub") or "dev"
    await audit_store.record(editor, "admin.user.password", str(cur.get("username") or uid),
                             {"temporary": temporary})  # значение — никуда, только факт
    return {"ok": True, "id": uid, "username": cur.get("username") or "", "temporary": temporary}


@router.get("/api/admin/staff")
async def admin_staff(u: dict = Depends(user)) -> dict:
    """Штатное расписание из Redmine (users API) — источник для ABAC-областей. Только admin/support."""
    require_level(u, "support")
    import httpx
    base = (os.getenv("REDMINE_BASE") or "http://127.0.0.1:3000").rstrip("/")
    key = os.getenv("REDMINE_API_KEY", "")
    if not key:
        return {"staff": [], "note": "REDMINE_API_KEY не задан на сервере"}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(base + "/users.json?limit=100&status=1",
                        headers={"X-Redmine-API-Key": key})
        if r.status_code != 200:
            raise HTTPException(502, f"Redmine: HTTP {r.status_code}")
        staff = []
        for x in (r.json().get("users") or []):
            staff.append({"id": x.get("id"), "login": x.get("login"),
                          "name": (x.get("firstname", "") + " " + x.get("lastname", "")).strip(),
                          "mail": x.get("mail"), "created_on": x.get("created_on"),
                          "last_login_on": x.get("last_login_on")})
    return {"staff": staff, "source": "redmine"}


@router.post("/api/admin/cleanup")
async def admin_cleanup(body: dict, u: dict = Depends(user)) -> dict:
    """Убрать следы проверочных прогонов перед показом (admin).

    Стенд, на котором тестировались, и стенд, который показывают заказчику, — разные вещи: журнал с
    сотней проверочных прогонов, очередь чужих превью и тестовые цепочки выглядят как настоящая
    работа и смазывают демо.

    Тело: {what: [runs|jobs|hitl|dlq|pipelines], confirm: "зачистить", dry_run: bool, before?: ISO}.
    По умолчанию **сухой прогон**: возвращает, сколько чего будет удалено, и ничего не трогает.
    Удаление требует `confirm: "зачистить"` — случайный вызов не должен стирать историю.

    Что НЕ трогает ни при каких параметрах: агентов, навыки и шаблоны, данные Data Plane,
    засеянные демо-материалы, журнал аудита ИБ. Чистятся только следы исполнения.
    """
    require_level(u, "admin")
    b = body or {}
    known = ("runs", "jobs", "hitl", "dlq", "pipelines")
    what = [w for w in (b.get("what") or known) if w in known]
    if not what:
        raise HTTPException(422, "нечего чистить: what пуст или содержит неизвестное")
    dry = b.get("dry_run") is not False
    before = str(b.get("before") or "").strip() or None
    if not dry and str(b.get("confirm") or "") != "зачистить":
        raise HTTPException(422, 'удаление требует confirm: "зачистить"')

    plan: dict[str, int] = {}
    if "runs" in what:
        plan["runs"] = len(await run_store.list_runs(limit=100000))
    if "jobs" in what:
        st = await run_queue.stats()
        by = st.get("by_status") or {}
        plan["jobs"] = sum(int(v or 0) for k, v in by.items() if k in ("done", "failed", "cancelled"))
    if "hitl" in what:
        plan["hitl"] = len(await hitl_store.list_pending())
    if "dlq" in what:
        # Сообщение Kafka удалить нельзя — состояние разбора живёт отдельно, по ключу partition:offset.
        # Поэтому считаем и помечаем сами сообщения хвоста DLQ, а не уже существующие отметки.
        _acks = await dlq_store.all()
        _tail = await run_bus.bus().tail(run_bus.TOPIC_DLQ, 200)
        plan["dlq"] = len([m for m in _tail
                           if (_acks.get(dlq_store.key_of(m.get("partition") or 0, m.get("offset") or 0)) or {}).get("state") != "acked"])
    if "pipelines" in what:
        plan["pipelines"] = len(await pipeline_store.all())

    if dry:
        return {"dry_run": True, "что_будет_удалено": plan,
                "подсказка": 'повторите с {"confirm": "зачистить", "dry_run": false}',
                "не_трогаем": ["агентов", "навыки и шаблоны", "данные Data Plane",
                               "засеянные демо-материалы", "журнал аудита"]}

    done: dict[str, int] = {}
    if "runs" in what:
        done["runs"] = await run_store.purge(before=before)
    if "jobs" in what:
        done["jobs"] = await run_queue.purge()
    if "hitl" in what:
        done["hitl"] = await hitl_store.purge(pending_only=True)
    if "dlq" in what:
        acks = await dlq_store.all()
        n = 0
        for m in await run_bus.bus().tail(run_bus.TOPIC_DLQ, 200):
            k = dlq_store.key_of(m.get("partition") or 0, m.get("offset") or 0)
            if (acks.get(k) or {}).get("state") != "acked":
                await dlq_store.mark(k, "acked", u.get("name") or "admin", "зачистка перед показом")
                n += 1
        done["dlq"] = n
    if "pipelines" in what:
        n = 0
        for p in await pipeline_store.all():
            if await pipeline_store.delete(p["id"]):
                n += 1
        done["pipelines"] = n

    await audit_store.record(u.get("name") or u.get("sub") or "dev", "admin.cleanup", ",".join(what), done)
    obs.log_event("warn", "admin.cleanup", **{k: int(v) for k, v in done.items()})
    return {"dry_run": False, "удалено": done,
            "note": "следы прогонов убраны; агенты, навыки, шаблоны и данные на месте"}


@router.get("/api/admin/audit")
async def admin_audit(limit: int = 100, u: dict = Depends(user)) -> dict:
    """Аудит ИБ: неизменяемый лог governance-событий среды (не хардкод). Только admin/support."""
    require_level(u, "support")
    return {"events": await audit_store.list_events(limit=limit), "source": "audit_log"}


# Словесное описание уровня — ПОДПИСЬ к матрице, а не сама матрица: фактические разрешения
# выводятся разбором гейтов require_level в исходнике (server/rbac_map.py). Раньше здесь была
# только эта проза, и экран отвечал на вопрос «что мы написали про права», а не «как они работают».
POLICY_УРОВНЕЙ = {
    "admin":   {"allow": "всё: RBAC, арендаторы, модели, все отделы, деплой в прод",
                "deny": "—"},
    "support": {"allow": "чтение всех отделов, аудит ИБ, штат, эскалации",
                "deny": "правка RBAC, деплой в прод"},
    "manager": {"allow": "сборка/прогон/деплой агентов своего отдела, HITL-подтверждения",
                "deny": "чужие отделы, правка политик безопасности"},
    "analyst": {"allow": "чтение агентов/прогонов/данных своего отдела",
                "deny": "любые мутации (read-only), действия наружу"},
}


@router.get("/api/admin/rbac")
async def admin_rbac(u: dict = Depends(user)) -> dict:
    """RBAC-матрица из РЕАЛЬНЫХ ролей Keycloak: роль → люди + разрешения/запреты (не хардкод-константа)."""
    require_level(u, "support")
    карта0 = rbac_map.собрать()
    гейты = {"levels": list(rbac_map.УРОВНИ), "routes_total": карта0["total"],
             "routes_gated": карта0["total"] - карта0["open"],
             "routes_open": карта0["open"], "derived_from": карта0["source"]}
    if not _kc_configured():
        # Людей без Keycloak не назвать, но ГЕЙТЫ выводятся из кода и доступны всегда —
        # «кто есть в системе» и «что уровню разрешено» это два разных вопроса. Отдаём строки
        # уровней без людей: экран показывает права, а не выдуманный список сотрудников.
        пусто = [{"role": lv, "count": 0, "people": "—", "departments": [],
                  "allow": POLICY_УРОВНЕЙ[lv]["allow"], "deny": POLICY_УРОВНЕЙ[lv]["deny"],
                  "enforced": rbac_map.сводка(lv)} for lv in rbac_map.УРОВНИ]
        return {"rows": пусто, "configured": False, "reason": _KC_НЕ_НАСТРОЕН,
                "editable": False, "enforcement": гейты}
    try:
        data = await admin_users(u)  # переиспользуем живой список Keycloak
    except HTTPException:
        raise
    users = data.get("users", [])
    POLICY = POLICY_УРОВНЕЙ
    rows = []
    for lvl in ("admin", "support", "manager", "analyst"):
        people = [usr["name"] or usr["username"] for usr in users if usr.get("level") == lvl]
        depts = sorted({usr.get("department") for usr in users if usr.get("level") == lvl and usr.get("department") not in (None, "—", "*")})
        pol = POLICY.get(lvl, {"allow": "—", "deny": "—"})
        факт = rbac_map.сводка(lvl)
        rows.append({"role": lvl, "count": len(people), "people": ", ".join(people[:6]) or "нет пользователей",
                     "departments": depts, "allow": pol["allow"], "deny": pol["deny"],
                     "enforced": факт})
    карта = rbac_map.собрать()
    return {"rows": rows, "realm": data.get("realm"), "source": "keycloak",
            # Матрица не редактируется из интерфейса: права живут в ролях Keycloak и в гейтах кода.
            # Кнопка «применить», которая показывала успех и ничего не писала, убрана — см. §7.1
            # docs/ISSLEDOVANIE_VEB_DESKTOP_2026-10-08.md.
            "editable": False,
            "editable_note": "матрица выводится из ролей Keycloak и гейтов кода и здесь не правится: "
                             "роли меняются в Keycloak, гейты — в исходнике",
            "enforcement": {"levels": list(rbac_map.УРОВНИ), "routes_total": карта["total"],
                            "routes_gated": карта["total"] - карта["open"],
                            "routes_open": карта["open"], "derived_from": карта["source"]}}


# ── Админ-конфиг среды (модели/арендаторы/квоты/пороги ИБ) + карта процессов (области) в Postgres — §7.2/БД-фаза ──
# Раньше эти настройки правились в UI и оседали в localStorage браузера (per-браузер, терялись
# при перенакате). Теперь общие для всех операторов и переживают рестарт. См.
# persistence-localstorage-hole. Отсутствующие ключи ⇒ клиент берёт свой дефолт (сид в state).
# tree/assignments — карта процессов (области ответственности агентов), авторится в RBAC-редакторе.
# `tree` и `assignments` отсюда убраны 08.10: карта процессов и посадки живут в собственных
# таблицах (ADR-042/043), и эти ключи больше никто не читает. Оставлять их в белом списке записи
# значило бы держать настройку, которую можно поменять и не получить ничего, — худший вид мёртвого
# интерфейса. Чистка уже записанных значений — `scripts/cleanup_legacy_config.py`.
_ADMIN_CONFIG_KEYS = {"modelCfg", "defaultProfile", "tenantMode", "quotaLimit", "quotaPolicy",
                      "escThresholds", "tokenQuota", "nluConfig", "runLimits"}

@router.get("/api/admin/config")
async def admin_config(u: dict = Depends(user)) -> dict:
    """Сохранённые в Postgres админ-настройки среды (только правки; дефолты — на клиенте)."""
    return {"config": await admin_store.all()}


@router.post("/api/admin/config")
async def admin_config_set(body: dict, u: dict = Depends(user)) -> dict:
    """Сохранить админ-настройку в Postgres (общая для всех операторов, переживает перенакат —
    не localStorage). Тело: {key, value}. key ∈ modelCfg/defaultProfile/tenantMode/quotaLimit/
    quotaPolicy/escThresholds. Правка настроек среды — уровень manager+ (RBAC-гейт)."""
    require_level(u, "manager")
    key = (body or {}).get("key")
    if key not in _ADMIN_CONFIG_KEYS:
        raise HTTPException(422, "неизвестный ключ конфига")
    value = (body or {}).get("value")
    editor = u.get("name") or u.get("sub") or "dev"
    await admin_store.save(key, value, editor=editor)
    await audit_store.record(editor, "admin.config", key, {"key": key})
    return {"key": key, "value": value}


@router.get("/api/admin/run-limits")
async def run_limits_get(u: dict = Depends(user)) -> dict:
    """Действующие лимиты прогона: что задано кодом, что изменено настройкой и в каких границах.

    Раньше это жило только в переменных окружения сервера: человек видел лимит ответа навыка в
    карточке, но изменить его не мог и не знал, откуда взялось число."""
    saved = (await admin_store.all()).get("runLimits") or {}
    saved = saved if isinstance(saved, dict) else {}
    defaults = runner.default_limits()
    return {"limits": runner.effective_limits(saved), "defaults": defaults, "saved": saved,
            "fields": [{"key": k, "label": v[0], "min": v[1], "max": v[2],
                        "default": defaults.get(k), "changed": k in saved}
                       for k, v in runner.LIMIT_FIELDS.items()]}


@router.post("/api/admin/run-limits")
async def run_limits_set(body: dict, u: dict = Depends(user)) -> dict:
    """Изменить лимиты прогона (manager+). Пустое значение поля возвращает его к умолчанию.

    Значение вне границ не отвергается молча, а подрезается: опечатка в поле иначе ломала бы прогоны
    до тех пор, пока кто-нибудь не догадается заглянуть в настройки."""
    require_level(u, "manager")
    cur = (await admin_store.all()).get("runLimits") or {}
    cur = dict(cur) if isinstance(cur, dict) else {}
    patch = (body or {}).get("limits")
    if not isinstance(patch, dict):
        raise HTTPException(422, "нужен объект limits")
    for k, v in patch.items():
        if k not in runner.LIMIT_FIELDS:
            raise HTTPException(422, f"неизвестный лимит «{k}»")
        if v in (None, ""):
            cur.pop(k, None)
            continue
        cur[k] = v
    clean = {k: v for k, v in runner.effective_limits(cur).items() if k in cur}
    editor = u.get("name") or u.get("sub") or "dev"
    await admin_store.save("runLimits", clean, editor=editor)
    await audit_store.record(editor, "admin.run_limits", "runLimits", {"keys": sorted(clean)})
    obs.log_event("info", "run_limits.changed", editor=editor, keys=sorted(clean))
    return await run_limits_get(u)


@router.get("/api/admin/parallelism")
async def parallelism_get(u: dict = Depends(user)) -> dict:
    """P2-8: лимит параллельных прогонов НА ИНСТАЛЛЯЦИЮ (не на один прогон — это run-limits).

    Источники по старшинству: настройка админки `runConcurrency` → env `ABOP_RUN_CONCURRENCY` →
    0 («без дополнительного лимита»; верхняя граница — пул воркеров `ABOP_RUN_WORKERS`).
    Лишние задания ждут в очереди (queued), а не падают. Действует без рестарта (кэш 15 с).
    """
    from .. import run_queue
    saved = (await admin_store.all()).get(run_queue.INSTALL_CONCURRENCY_KEY) or {}
    saved_val = saved.get("value") if isinstance(saved, dict) else saved
    limit, busy = await run_queue.лимит_и_занято()
    return {"параллельно": limit, "занято": busy,
            "источник": "настройка" if saved_val not in (None, "") else ("env" if run_queue._лимит_из_env() else "по умолчанию"),
            "окружение": run_queue._лимит_из_env(),
            "воркеров": run_queue.WORKERS,
            "пределы": {"мин": 0, "макс": 64}}


@router.post("/api/admin/parallelism")
async def parallelism_set(body: dict, u: dict = Depends(user)) -> dict:
    """Изменить лимит параллельности инсталляции (manager+). 0 — без дополнительного лимита.

    Значение подрезается в 0..64 (опечатка не ломает очередь); сохранение — в app_config и в
    журнал; следующее взятие задания уже видит новый лимит (кэш сбрасывается).
    """
    require_level(u, "manager")
    from .. import run_queue
    raw = (body or {}).get("параллельно", (body or {}).get("parallel"))
    if raw in (None, ""):
        raise HTTPException(422, "нужно число «параллельно» (0 — без дополнительного лимита)")
    try:
        value = int(max(0, min(64, float(str(raw).replace(",", ".")))))
    except (TypeError, ValueError):
        raise HTTPException(422, "«параллельно» должно быть числом 0..64")
    editor = u.get("name") or u.get("sub") or "dev"
    await admin_store.save(run_queue.INSTALL_CONCURRENCY_KEY, value, editor=editor)
    run_queue.инвалидация_лимита()
    await audit_store.record(editor, "admin.parallelism", run_queue.INSTALL_CONCURRENCY_KEY,
                             {"параллельно": value})
    obs.log_event("info", "run_queue.parallelism", editor=editor, параллельно=value)
    return await parallelism_get(u)


@router.get("/api/admin/scheduler-tz")
async def scheduler_tz_get(u: dict = Depends(user)) -> dict:
    """P2-9: таймзона расписаний инсталляции. Cron-время («06:00», «0 6 * * 1-5») — человеческое
    время в этой зоне, а не UTC; у триггера можно переопределить (`trig.tz`)."""
    from .. import triggers
    saved = (await admin_store.all()).get("schedulerTz")
    if isinstance(saved, dict):
        saved = saved.get("value")
    return {"таймзона": await triggers.scheduler_tz(),
            "источник": "настройка" if saved not in (None, "") else
                        ("env" if os.getenv("ABOP_SCHEDULER_TZ") else "по умолчанию (UTC)"),
            "окружение": os.getenv("ABOP_SCHEDULER_TZ") or "",
            "пример": ["UTC", "Europe/Moscow", "Asia/Novosibirsk", "Asia/Yekaterinburg"]}


@router.post("/api/admin/scheduler-tz")
async def scheduler_tz_set(body: dict, u: dict = Depends(user)) -> dict:
    """Сменить таймзону расписаний (manager+). Неизвестное имя — 422 (опечатка не должна молча
    превращаться в UTC). Действует без рестарта (кэш планировщика сбрасывается)."""
    require_level(u, "manager")
    from .. import triggers
    name = str((body or {}).get("таймзона") or (body or {}).get("tz") or "").strip()
    if not name:
        raise HTTPException(422, "нужно имя таймзоны (IANA), например Europe/Moscow")
    try:
        triggers.zone(name)
        import zoneinfo as _z
        _z.ZoneInfo(name)
    except Exception:
        raise HTTPException(422, f"неизвестная таймзона «{name}» — нужно имя IANA, например Europe/Moscow")
    editor = u.get("name") or u.get("sub") or "dev"
    await admin_store.save("schedulerTz", name, editor=editor)
    triggers.инвалидация_tz()
    await audit_store.record(editor, "admin.scheduler_tz", "schedulerTz", {"таймзона": name})
    obs.log_event("info", "scheduler.tz", editor=editor, tz=name)
    return await scheduler_tz_get(u)


@router.post("/api/demo/prepare")
async def demo_prepare(body: dict, u: dict = Depends(user)) -> dict:
    """Один клик «Собрать и запустить»: идемпотентно готовит демо-сценарий к прогону —
    ингест контракта + сохранение AgentVersion из demo/<key>/ (contract*.json + agent_body.json).
    Возвращает {audit_id, agent_id, contract} для привязки на канве. Сценарий без демо-пакета → 404.

    Закрывает разрыв UX: вкладка сценария на канве не привязывала контракт, поэтому «Запустить
    прогон» молча ничего не делал. Теперь запуск из UI доступен в один клик (см. persistence-hole)."""
    import json as _json
    import glob as _glob
    key = str((body or {}).get("scenario") or "").strip()
    ddir = _DEMO_DIR / key
    if not key or not ddir.is_dir():
        raise HTTPException(404, f"нет демо-пакета для сценария «{key}»")
    cfiles = sorted(_glob.glob(str(ddir / "contract*.json")))
    bfile = ddir / "agent_body.json"
    if not cfiles or not bfile.is_file():
        raise HTTPException(404, f"демо-пакет «{key}» неполон (нужны contract*.json + agent_body.json)")
    with open(cfiles[0], encoding="utf-8") as f:
        contract = _json.load(f)
    audit_id = ((contract.get("capability_request") or {}).get("audit_id") or "").strip()
    if not audit_id:
        raise HTTPException(422, "в контракте нет capability_request.audit_id")
    actor = u.get("name") or u.get("sub") or "demo"
    # 1) контракт — ингест, если ещё не принят (идемпотентно)
    if not await contract_store.get(audit_id):
        res = ingress.validate(contract)
        if not res.accepted:
            raise HTTPException(422, {"errors": res.errors})
        await contract_store.save(contract, res.intake, ingested_by=actor)
    cs = await contract_store.get(audit_id)
    intake = cs.get("intake") or {}
    # ABAC: пользователь должен иметь доступ к семье контракта (иначе чужой процесс не запустить)
    if not can_see_family(u, intake.get("family")):
        raise HTTPException(403, f"нет доступа к семье «{intake.get('family')}»")
    # 2) агент — upsert draft из agent_body.json (идемпотентно: правки файла, вкл. OUT-узел,
    #    подхватываются на следующем «Собрать и запустить», версии не плодятся — ADR-024).
    with open(bfile, encoding="utf-8") as f:
        body_data = _json.load(f)
    graph = body_data.get("graph") or {}
    check = assembly.check_graph(graph, intake, ape.skill_safety, reads_data=await _skills_reading_data())
    if check["errors"]:
        raise HTTPException(422, {"errors": check["errors"]})
    fam = intake.get("family") or ""
    saved = await agent_store.save_draft(
        name=body_data.get("name") or key, audit_id=audit_id, graph=graph,
        autonomy_max=check["autonomy_max"], created_by=actor,
        family=fam, role=_resolve_role(fam, intake))
    agent_id = saved["id"]
    await audit_store.record(actor, "agent.save", agent_id,
                             {"family": fam, "via": "demo.prepare", "scenario": key})
    return {"audit_id": audit_id, "agent_id": agent_id,
            "contract": {"audit_id": audit_id, "autonomy": intake.get("autonomy_ceiling"),
                         "family": intake.get("family"), "skills": intake.get("skills") or []}}


# ── ADR-091: реестр LLM-провайдеров — любая модель по API-ключу, из интерфейса ───────────────
@router.get("/api/admin/providers")
async def admin_providers_list(u: dict = Depends(user)) -> dict:
    """Провайдеры с маскированными ключами. Полный ключ не покидает сервер — интерфейс
    шлёт маску обратно, если не меняет её."""
    require_level(u, "manager")
    from .. import providers_store
    return {"провайдеры": await providers_store.список_для_api()}


@router.get("/api/admin/secrets")
async def admin_secrets_status(u: dict = Depends(user)) -> dict:
    """Где живут секреты и готов ли менеджер (P0-4). Значений здесь нет — только состояние."""
    require_level(u, "manager")
    from .. import secrets
    return secrets.здоровье()


@router.post("/api/admin/providers")
async def admin_providers_save(body: dict, u: dict = Depends(user)) -> dict:
    """Создать/обновить провайдера: {id?, name, base_url, api_key?, enabled, модели:[{id,
    input_rub, output_rub}]}. Пустой/замаскированный api_key — ключ не меняется.
    Тест-вызов — отдельной ручкой: сохранить можно и недоступного (например, ключ выдадут позже)."""
    require_level(u, "manager")
    from .. import providers_store, audit_store
    from ..secrets import SecretStoreError
    try:
        итог = await providers_store.сохранить(body or {}, кем=u.get("name") or u.get("sub") or "dev")
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    except SecretStoreError as ex:
        raise HTTPException(503, f"хранилище секретов недоступно: {ex}")
    await audit_store.record(u.get("name") or "dev", "admin.provider.save", итог.get("id", ""),
                             {"base_url": итог.get("base_url")})
    return {"ок": True, **итог}


@router.post("/api/admin/providers/test")
async def admin_providers_test(body: dict, u: dict = Depends(user)) -> dict:
    """Проверить доступность: GET {base_url}/models с ключом. Ничего не сохраняет —
    проверка соединения это операция, а не изменение (как у шлюзов подключений).
    Карточки провайдеров знают ключ ТОЛЬКО маской (полный не покидает сервер):
    пустой ключ или маска — берём сохранённый ключ из реестра по URL и пробуем им; в реестре нет — идём без ключа (DeepSeek и др. ответят честный 401)."""
    require_level(u, "manager")
    import httpx
    base = str((body or {}).get("base_url") or "").strip().rstrip("/")
    key = str((body or {}).get("api_key") or "")
    if "***" in key or not key:
        key = ""
        try:
            from .. import providers_store
            from .. import secrets as _sec
            for п in providers_store.все_включённые():
                if str(п.get("base_url") or "").rstrip("/") == base:
                    key = _sec.разрешить(п.get("api_key"))  # ключ из менеджера, если ссылка
                    break
        except Exception:  # noqa: BLE001 — реестра нет — без ключа
            pass
    if not base.startswith(("http://", "https://")):
        raise HTTPException(422, "base_url обязан начинаться с http(s)://")
    заголовки = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(base + "/models", headers=заголовки)
        ок = r.status_code == 200
        моделей = 0
        причина = ""
        if ок:
            try:
                тело = r.json() or {}
                моделей = len((тело.get("data") or []))
                # z.ai и иные шлюзы отвечают 200 с ошибкой В ТЕЛЕ ({"code":500,"msg":"404"}):
                # коду верить нельзя — доступность это список моделей, а не статус-строка
                if not моделей and ("error" in тело or "code" in тело or "msg" in тело):
                    ок = False
                    err = тело.get("error") or тело.get("msg") or тело.get("code")
                    текст = err.get("message") if isinstance(err, dict) else err
                    причина = "эндпоинт ответил 200 с ошибкой в теле: " + str(текст)[:160]
            except Exception:  # noqa: BLE001
                pass
        return {"доступен": ок, "код": r.status_code, "моделей": моделей, "причина": причина}
    except Exception as ex:  # noqa: BLE001
        return {"доступен": False, "причина": f"{type(ex).__name__}: {str(ex)[:120]}"}


@router.delete("/api/admin/providers/{pid}")
async def admin_providers_delete(pid: str, u: dict = Depends(user)) -> dict:
    require_level(u, "manager")
    from .. import providers_store, audit_store
    await providers_store.удалить(pid)
    await audit_store.record(u.get("name") or "dev", "admin.provider.delete", pid, {})
    return {"ок": True}


# ── P2-7: пул учёток провайдера (ротация и продление входа) ─────────────────────────────────
@router.post("/api/admin/providers/{pid}/accounts")
async def admin_account_add(pid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Добавить учётку в пул: {api_key, note?, enabled?}. Отказ ключа/квоты одной
    учётки больше не рвёт запрос — модель прозрачно уходит на следующую."""
    require_level(u, "manager")
    from .. import providers_store, audit_store
    from ..secrets import SecretStoreError
    ключ = str((body or {}).get("api_key") or "").strip()
    if not ключ or "***" in ключ:
        raise HTTPException(422, "учётке нужен новый (не замаскированный) ключ")
    try:
        итог = await providers_store.учётка_сохранить(
            pid, body or {}, кем=u.get("name") or u.get("sub") or "dev")
    except ValueError as ex:
        raise HTTPException(404, str(ex))
    except SecretStoreError as ex:
        raise HTTPException(503, f"хранилище секретов недоступно: {ex}")
    await audit_store.record(u.get("name") or "dev", "admin.account.add",
                             f"{pid}/{итог.get('id', '')}", {})
    return {"ок": True, **итог}


@router.post("/api/admin/providers/{pid}/accounts/{aid}")
async def admin_account_save(pid: str, aid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Обновить учётку: {api_key?, enabled?, note?}. Пустой/замаскированный api_key —
    ключ не меняется; так же работает и «продление входа»: замена просроченного ключа
    без деплоя, пул подхватит её без рестарта."""
    require_level(u, "manager")
    from .. import providers_store, audit_store
    from ..secrets import SecretStoreError
    try:
        итог = await providers_store.учётка_сохранить(
            pid, {**(body or {}), "id": aid}, кем=u.get("name") or u.get("sub") or "dev")
    except ValueError as ex:
        raise HTTPException(404, str(ex))
    except SecretStoreError as ex:
        raise HTTPException(503, f"хранилище секретов недоступно: {ex}")
    await audit_store.record(u.get("name") or "dev", "admin.account.save",
                             f"{pid}/{итог.get('id', '')}", {})
    return {"ок": True, **итог}


@router.delete("/api/admin/providers/{pid}/accounts/{aid}")
async def admin_account_delete(pid: str, aid: str, u: dict = Depends(user)) -> dict:
    require_level(u, "manager")
    from .. import providers_store, audit_store
    await providers_store.учётка_удалить(pid, aid)
    await audit_store.record(u.get("name") or "dev", "admin.account.delete", f"{pid}/{aid}", {})
    return {"ок": True}


# ── FR-12 (ADR-097): лимиты по скоупам ──────────────────────────────────────────────────────
@router.get("/api/admin/llm-limits")
async def admin_llm_limits(u: dict = Depends(user)) -> dict:
    """Лимиты стоимости по скоупам (user/dept/agent/global): soft предупреждает,
    hard отказывает 402/429 с Retry-After. Правила — данные, меняются без деплоя."""
    require_level(u, "manager")
    from ..db import _conn
    ряды = []
    try:
        async with _conn() as conn:
            cur = await conn.execute("SELECT scope_kind, scope_id, soft_rub, hard_rub, window_sec "
                                     "FROM llm_limits")
            ряды = [{"скоуп": r[0], "id": r[1], "soft_₽": float(r[2]) if r[2] is not None else None,
                     "hard_₽": float(r[3]) if r[3] is not None else None, "окно_с": r[4]}
                    for r in await cur.fetchall()]
    except Exception:  # noqa: BLE001 — таблицы нет — пусто
        pass
    return {"лимиты": ряды}


@router.post("/api/admin/llm-limits")
async def admin_llm_limits_set(body: dict, u: dict = Depends(user)) -> dict:
    """Задать лимит: {scope_kind: user|dept|agent|global, scope_id, soft_rub?, hard_rub?}.
    null в поле снимает его. Окно по умолчанию — сутки скользящая."""
    require_level(u, "manager")
    from ..db import _conn
    from .. import audit_store
    b = body or {}
    kind = str(b.get("scope_kind") or "").strip()
    if kind not in ("user", "dept", "agent", "global"):
        raise HTTPException(422, "scope_kind: user | dept | agent | global")
    id_ = str(b.get("scope_id") or "")
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO llm_limits(scope_kind, scope_id, soft_rub, hard_rub, window_sec, updated_by) "
            "VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT (scope_kind, scope_id) DO UPDATE SET "
            "soft_rub=EXCLUDED.soft_rub, hard_rub=EXCLUDED.hard_rub, updated_by=EXCLUDED.updated_by, updated_at=now()",
            (kind, id_, b.get("soft_rub"), b.get("hard_rub"), int(b.get("window_sec") or 86400),
             u.get("name") or u.get("sub") or "dev"))
    await audit_store.record(u.get("name") or "dev", "admin.llm.limit", kind + ":" + id_,
                             {"soft": b.get("soft_rub"), "hard": b.get("hard_rub")})
    return {"ок": True}


@router.post("/api/admin/llm-limits/reset")
async def admin_llm_limits_reset(body: dict, u: dict = Depends(user)) -> dict:
    """Сброс окна лимита: обнулить фактические траты скоупа за его окно. Окно скользящее —
    считаем по llm_spend_log, поэтому «сброс» — удаление записей, а не флажок. Доверие после
    решения человека: владелец лимита увидит счётчик с нуля, лимит остаётся прежним."""
    require_level(u, "manager")
    from ..db import _conn
    from .. import audit_store
    from .. import model_pools
    b = body or {}
    kind = str(b.get("scope_kind") or "").strip()
    id_ = str(b.get("scope_id") or "").strip()
    if kind not in ("user", "dept", "agent", "global"):
        raise HTTPException(422, "scope_kind: user | dept | agent | global")
    лим = await model_pools.лимиты_скоупа(kind, id_)
    if not лим:
        raise HTTPException(404, f"у скоупа {kind}:{id_} нет лимита — сбрасывать нечего")
    окно = лим["window_sec"]
    снято = 0.0
    async with _conn() as conn:
        cur = await conn.execute(
            "DELETE FROM llm_spend_log WHERE scope_kind=%s AND scope_id=%s "
            "AND at > now() - make_interval(secs => %s) RETURNING rub",
            (kind, id_, окно))
        for row in await cur.fetchall():
            снято += float(row[0] or 0)
    await audit_store.record(u.get("name") or "dev", "admin.llm.limit.reset", kind + ":" + id_,
                             {"снято_руб": round(снято, 2), "окно_с": окно})
    return {"ок": True, "снято_руб": round(снято, 2), "окно_с": окно}


@router.get("/api/admin/acp")
async def acp_status(u: dict = Depends(user)) -> dict:
    """Этап 4б: параметры внешнего ACP-движка для строки в Настройках → Модели. Только чтение:
    .env живёт на хосте, из контейнера недоступен на запись — правит ops, применяется пересборкой
    (автосейв в env из API был бы новой поверхностью записи мимо ops). Значения — не секреты:
    команда без ключей (ключи движок берёт сам из env/менеджера), таймауты — числа."""
    require_level(u, "manager")
    import os as _os
    from .. import engine_acp
    return {
        "включён": bool(engine_acp.команда()),
        "команда": " ".join(engine_acp.команда()),
        "таймаут_прогона": int(engine_acp.таймаут_прогона()),
        "таймаут_разрешений": int(engine_acp.таймаут_разрешения()),
        "таймаут_модели": int(_os.getenv("ABOP_ACP_LLM_TIMEOUT") or 120),
    }


# ═══════════════════ §5.10: персональные надбавки прав со сроком ═══════════════════
# Право-надбавка = уровень выше роли (require_level видит её сразу через deps.user),
# ABAC-области не трогает: полномочия без расширения доступа к данным. Всегда со сроком,
# каждая выдача/отзыв — в журнал ИБ. Механика — server/access_grants.py.

@router.get("/api/admin/grants")
async def admin_grants(u: dict = Depends(user)) -> dict:
    """Активные (и недавние истёкшие) персональные надбавки — вкладка «Права»."""
    require_level(u, "support")
    from .. import access_grants
    записи = await access_grants._прочитать()
    return {"grants": [dict(з, expired=access_grants._истекла(з)) for з in записи]}


@router.post("/api/admin/grants")
async def admin_grants_give(body: dict, u: dict = Depends(user)) -> dict:
    """Выдать/продлить надбавку {sub, login?, level, until}. Только admin."""
    require_level(u, "admin")
    from .. import access_grants
    try:
        з = await access_grants.выдать(body, кем=str(u.get("name") or u.get("sub") or "dev"))
    except ValueError as ош:
        raise HTTPException(422, str(ош))
    await audit_store.record(u.get("name") or "dev", "grant.grant",
                             f"{з['level']} до {з['until']}",
                             {"кому": з["sub"], "login": з.get("login"),
                              "уровень": з["level"], "до": з["until"]})
    return {"grant": з}


@router.post("/api/admin/grants/revoke")
async def admin_grants_revoke(body: dict, u: dict = Depends(user)) -> dict:
    """Снять надбавку {sub}. Отзыв пустоты — 404, а не «ок». Только admin."""
    require_level(u, "admin")
    from .. import access_grants
    снятая = await access_grants.отозвать(str(body.get("sub") or ""), кем=str(u.get("name") or "dev"))
    if снятая is None:
        raise HTTPException(404, "надбавки на этого человека нет")
    await audit_store.record(u.get("name") or "dev", "grant.revoke",
                             f"{снятая.get('level')} снято",
                             {"кому": снятая.get("sub"), "login": снятая.get("login"),
                              "было_до": снятая.get("until")})
    return {"отозвано": True, "grant": снятая}


@router.post("/api/admin/mail/test")
async def admin_mail_test(body: dict, u: dict = Depends(user)) -> dict:
    """Тестовое письмо на адрес {to} через релей server-1 (ops/mailrelay).

    Проверка доставки «из платформы»: письмо идёт с DKIM-подписью и платформенным
    оформлением — то, чем будет пользоваться бот онбординга. Ошибка релея — словами
    в {diag}, а не 500: инфраструктура, не бизнес-логика.
    """
    require_level(u, "admin")
    кому = str(body.get("to") or "").strip()
    if "@" not in кому or "." not in кому.split("@")[-1]:
        raise HTTPException(422, "укажите адрес получателя (to)")
    from .. import mail
    ок, диагн = await mail.отправить(
        кому, "ABOP: проверка доставки",
        "<h3 style='margin:0 0 12px;color:#17142b'>Проверка доставки</h3>"
        "<p>Это тестовое письмо платформы ABOP, отправленное через релей "
        "<b>mail.engineer-ai.pro</b>.</p>"
        "<p>Если оно у вас во «Входящих» (а не в спаме) — записи SPF/DKIM работают.</p>")
    await audit_store.record(u.get("name") or "dev", "admin.mail.test",
                             "ок" if ок else f"отказ: {диагн}", {"кому": кому})
    return {"ok": ок, "diag": диагн}


@router.post("/api/admin/mail/send")
async def admin_mail_send(body: dict, u: dict = Depends(user)) -> dict:
    """Отправить письмо с платформенным оформлением: {to, subject, body_html}.

    Единый почтовый выход для сервисов платформы (бот онбординга шлёт сюда коды
    подтверждения и письма о заведённых доступах): DKIM и каркас живут здесь
    (server/mail.py + ops/mailrelay), каналам не нужно знать про SMTP. Тело —
    внутренний HTML до 10 КБ; получатель/тема пишутся в аудит, тело — нет.
    """
    require_level(u, "admin")
    кому = str(body.get("to") or "").strip()
    тема = str(body.get("subject") or "").strip()
    тело = str(body.get("body_html") or "").strip()
    if "@" not in кому or "." not in кому.split("@")[-1] or not тема or not тело:
        raise HTTPException(422, "нужны to, subject и body_html")
    if len(тема) > 200 or len(тело) > 10240:
        raise HTTPException(422, "тема до 200 символов, тело до 10 КБ")
    from .. import mail
    ок, диагн = await mail.отправить(кому, тема, тело)
    await audit_store.record(u.get("name") or "dev", "admin.mail.send",
                             "ок" if ок else f"отказ: {диагн}",
                             {"кому": кому, "тема": тема})
    return {"ok": ок, "diag": диагн}

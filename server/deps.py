# -*- coding: utf-8 -*-
"""Общие зависимости HTTP-слоя: кто пользователь и что ему можно.

Вынесено из `web_api.py` при расщеплении монолита (п.23 исследования 08.10). Модули маршрутов
обязаны брать аутентификацию и гейты ОТСЮДА, а не из `web_api`: иначе первый же вынесенный роутер
импортировал бы приложение целиком, и расщепление свелось бы к перестановке строк между файлами.

Здесь намеренно нет ни одного маршрута и ни одного стора — только разбор токена, уровни доступа и
ABAC по отделу. Это та часть, которую переиспользуют все: HTTP-ручки, MCP-сервер и фоновые задачи.
"""
from __future__ import annotations

import os
import time

from fastapi import HTTPException, Request

from . import bot_links, channel_tokens, tenancy
from .config import settings  # noqa: F401  (часть помощников читает настройки)

# ── Auth: Keycloak JWT. Dev-режим без JWKS. Multi-issuer: смычка с desktop (realm ai-product-engineer)
# требует принимать JWT ДВУХ realm — свой `abop` (demo-логин ABOP) и desktop-realm — оба ВЕРИФИЦИРУЯ
# по своему JWKS. ABOP_EXTRA_JWKS = "<issuer>|<jwks_url>,..." добавляет доп. доверенные issuer.
# См. docs/ADR_DESKTOP_ABOP_SMYCHKA.md (Фаза 0, auth-фундамент).
def _jwks_url() -> str:
    return os.getenv("KEYCLOAK_JWKS_URI") or os.getenv("KEYCLOAK_JWKS_INTERNAL") or ""


def _extra_issuers() -> dict:
    """{issuer: jwks_url} доп. доверенных realm (напр. desktop ai-product-engineer)."""
    out = {}
    for pair in (os.getenv("ABOP_EXTRA_JWKS", "") or "").split(","):
        pair = pair.strip()
        if "|" in pair:
            iss, jwks = pair.split("|", 1)
            out[iss.strip()] = jwks.strip()
    return out


_jwk_clients: dict = {}   # jwks_url -> PyJWKClient (кэш по URL, чтобы не плодить клиентов)


def _client(jwks_url: str | None = None):
    from jwt import PyJWKClient
    url = jwks_url or _jwks_url()
    cli = _jwk_clients.get(url)
    if cli is None:
        cli = PyJWKClient(url)
        _jwk_clients[url] = cli
    return cli


# ── Кэш верифицированных JWT: verify (RS256) один раз, дальше запросы того же токена — из кэша ──
# Ключ = хэш токена (не храним сырой токен и не привязываем к юзеру → чужим токеном не прокатиться).
# TTL = min(остаток жизни токена, потолок) — НИКОГДА не отдаём после exp. Первый запрос токена всё
# равно полностью верифицирует подпись; в кэш попадает только успех. Потолок мал → окно на ротацию/
# отзыв ключей крошечное (revocation-list нет → паритет с текущим «принимаем до exp»). Per-worker.
import hashlib as _hashlib
import time as _t
_JWT_CACHE: dict = {}                                   # tokhash -> (identity, deadline_ts)
_JWT_CACHE_TTL = max(5, int(os.getenv("ABOP_JWT_CACHE_TTL", "60")))
_JWT_CACHE_MAX = max(256, int(os.getenv("ABOP_JWT_CACHE_MAX", "5000")))


def _jwt_cache_get(token: str):
    h = _hashlib.sha256(token.encode()).hexdigest()
    hit = _JWT_CACHE.get(h)
    if hit and _t.time() < hit[1]:                      # не отдаём после дедлайна (учитывает exp)
        return hit[0]
    if hit:
        _JWT_CACHE.pop(h, None)                         # протухло — выкидываем
    return None


def _jwt_cache_put(token: str, identity: dict, exp) -> None:
    if len(_JWT_CACHE) >= _JWT_CACHE_MAX:               # bounded: не растём бесконечно
        _JWT_CACHE.clear()
    deadline = _t.time() + _JWT_CACHE_TTL
    try:
        if exp:                                         # не пережить exp токена
            deadline = min(deadline, float(exp))
    except (TypeError, ValueError):
        pass
    _JWT_CACHE[_hashlib.sha256(token.encode()).hexdigest()] = (identity, deadline)


_LEVELS = ["analyst", "manager", "support", "admin"]  # по возрастанию прав (support/admin — сквозной доступ)


def _role_level(roles: list) -> str:
    """Уровень доступа (RBAC) из realm-ролей. admin>support>manager>analyst."""
    for lv in ("admin", "support", "manager", "analyst"):
        if lv in roles:
            return lv
    return "analyst"


def claims_без_подписи(токен: str) -> dict:
    """Claims JWT без проверки подписи.

    Для ОТВЕТОВ обмена с Keycloak (routes/auth.py, веб-вход десктопа): токен только что
    выдал сам KC по https — подпись уже проверена фактом обмена, а ключа у нас нет (клиент
    публичный). Входящие Bearer так разбирать НЕЛЬЗЯ — их проверяет `личность()` по JWKS.
    """
    import jwt
    return jwt.decode(токен, options={"verify_signature": False})


СЕРВИС_ПРЕФИКС = "service-account-"   # так Keycloak зовёт пользователя сервис-аккаунта клиента


def _identity(claims: dict, dev: bool = False) -> dict:
    roles = (claims.get("realm_access") or {}).get("roles") or []
    level = _role_level(roles)
    dept = claims.get("department")
    if isinstance(dept, list):
        dept = dept[0] if dept else None
    # fail-closed (решение 17.12, переход по техсписку 20.12): admin видит всё (область «*»)
    # даже без department; support — не суперпользователь, отдел остаётся из токена; без
    # атрибута — пустая область (только общее уровня организации).
    if level == "admin":
        dept = "*"
    имя = str(claims.get("preferred_username") or claims.get("name") or "dev")
    return {"sub": claims.get("sub", "dev"), "name": имя,
            # почта и имя человека — из токена (realm abop кладёт email/given_name в access-токен):
            # приветствие и «Личный кабинет» читают их через /api/auth/me; name остаётся логином —
            # на нём лежат именные сторы (runs.actor, agent_versions.created_by)
            "email": str(claims.get("email") or ""),
            "display": str(claims.get("name") or " ".join(
                filter(None, (claims.get("given_name"), claims.get("family_name"))))),
            "roles": roles, "level": level, "department": dept or "", "dev": dev,
            # Токен сервис-аккаунта (client_credentials): это не человек, а субъект вида `service`
            # (шаг 4 прав, G8). Поле — clientId клиента, у людей пусто.
            "service": имя[len(СЕРВИС_ПРЕФИКС):] if имя.startswith(СЕРВИС_ПРЕФИКС) else "",
            # Арендатор — из токена, а не выбор пользователя: работодатель у человека один.
            # Фильтруют по нему СТОРЫ (server/tenancy.py), поэтому ручка не может прочитать чужое,
            # даже если её автор о тенантах не думал.
            "tenant": tenancy.из_заявки(claims)}


def _клиент_только_шлюз(request: Request, ident: dict) -> dict:
    """Токен клиента шлюза (`mcp-*`, шаг 4 прав G8) — только для `/mcp/{id}`: REST и общий `/mcp`
    ему закрыты. Клиент заведён ради шлюза отдела; всё остальное с его токеном — чужая поверхность."""
    if not str(ident.get("service") or "").startswith("mcp-"):
        return ident
    путь = str(getattr(getattr(request, "url", None), "path", "") or "").split("/")
    if len(путь) < 3 or путь[1] != "mcp" or not путь[2]:
        raise HTTPException(403, "токен клиента MCP — только для шлюза отдела /mcp/{id}")
    return ident


def _применить_арендатора(request: Request, ident: dict) -> dict:
    """Поставить арендатора на контекст запроса — и пустить вендорский переход только явно.

    Ставится ОДИН раз и здесь: дальше по нему фильтруют сторы. Заголовок `X-ABOP-Tenant` работает
    только для вендора (admin/support) и пишется в журнал: «посмотреть у клиента» не должно быть
    тихой операцией.
    """
    # Бот привязывается к арендатору при создании токена: вендорский переход ему закрыт, даже
    # если уровень человека admin/support — иначе утёкший токен админа гулял бы по всем клиентам.
    просят = ((request.headers.get("X-ABOP-Tenant") or "").strip()
              if request and not ident.get("bot") else "")
    действует = tenancy.для_пользователя(ident, просят or None)
    tenancy.установить(действует)
    свой = tenancy.нормализовать(ident.get("tenant"))
    if просят and действует != свой:
        # Переход вендора на данные клиента — событие управления, и оно обязано быть видно.
        # `user_level`, а не `level`: у `log_event` первый параметр так и называется, и прежний
        # вызов падал на TypeError внутри `except Exception: pass` — запись не велась ВООБЩЕ,
        # а глушитель прятал мою же ошибку. Поэтому глушитель сужен до отказа записи.
        from . import observability as _obs
        try:
            _obs.log_event("warning", "tenant.switch", who=ident.get("name"),
                           user_level=ident.get("level"), from_tenant=свой,
                           to_tenant=действует)
        except OSError:                       # поток вывода закрыт — не повод ронять запрос
            pass
    return {**ident, "tenant_active": действует, "tenant_own": свой}


def личность(request: Request) -> dict:
    """Разбор Bearer-JWT: кто это и какой у него арендатор. Контекст НЕ ставит.
    Bearer есть → декодируем (JWKS-верификация если настроена, иначе decode для демо-переключателя).
    Bearer нет: без JWKS — dev-admin; с JWKS — 401."""
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:]
        # Токен внешнего канала (бот в мессенджере) — не JWT: это узкий токен ABOP с правами
        # `analyst` и без возможности переключить арендатора. Проверяем ДО разбора JWT: иначе
        # `jwt.decode` на нём упадёт и канал получит «невалидный токен» вместо работы.
        if token.startswith(bot_links.ПРЕФИКС):
            # Личный бот ABOP: узкий токен, области — белым списком «метод+путь → область».
            # Не описано в таблице — 403 (fail-closed), проверка здесь, а не в маршрутах.
            из_бота = bot_links.личность_по_токену(token)
            if из_бота is None:
                raise HTTPException(401, "токен бота не действует — привяжите бота заново")
            область = bot_links.область_запроса(request.method, request.url.path)
            if not область or область not in (из_бота.get("bot_scopes") or []):
                from . import observability as _obs
                try:
                    _obs.log_event("warning", "bot.scope_denied", who=из_бота.get("name"),
                                   user_level=из_бота.get("level"), method=request.method,
                                   path=str(request.url.path)[:120], scope=область or "")
                except OSError:               # поток вывода закрыт — не повод ронять запрос
                    pass
                raise HTTPException(403, "действие недоступно токену бота")
            return _применить_арендатора(request, из_бота)
        if token.startswith(channel_tokens.ПРЕФИКС):
            из_канала = channel_tokens.личность_по_токену(token)
            if из_канала is None:
                raise HTTPException(401, "токен канала не действует — привяжите канал заново")
            return _применить_арендатора(request, из_канала)
        import jwt
        cached = _jwt_cache_get(token) if _jwks_url() else None   # verify один раз на токен
        if cached is not None:
            return _применить_арендатора(request, _клиент_только_шлюз(request, cached))
        extra = _extra_issuers()
        try:
            if _jwks_url() or extra:  # строгая верификация подписи по JWKS (свой realm + доп. issuer)
                unv = jwt.decode(token, options={"verify_signature": False})  # issuer до верификации
                iss = unv.get("iss") or ""
                if iss in extra:                       # доп. доверенный realm (desktop) → его JWKS
                    if os.getenv("ABOP_ORG_LOGIN"):
                        # Организация заведена — вход только её учётками (слово владельца 19.12
                        # «перевести всех на кейлок АБОП»): токен доп. realm не пускаем, даже пока
                        # его JWKS ещё в ABOP_EXTRA_JWKS. Иначе десктоп со старой запомненной сессией
                        # аккаунта приложения молча остаётся «вошедшим» чужой учёткой без своей
                        # истории чатов. 401 оболочка понимает: гасит старую сессию и просит войти
                        raise HTTPException(401, "вход — только учётной записью организации: войдите заново")
                    jwks_url, exp_iss = extra[iss], iss
                else:                                   # свой realm ABOP
                    jwks_url, exp_iss = _jwks_url(), (os.getenv("KEYCLOAK_ISSUER") or None)
                if not jwks_url:
                    raise HTTPException(401, "issuer не доверен")
                key = _client(jwks_url).get_signing_key_from_jwt(token).key
                claims = jwt.decode(token, key, algorithms=["RS256"],
                                    audience=os.getenv("KEYCLOAK_AUDIENCE") or None,
                                    issuer=exp_iss,
                                    options={"verify_aud": bool(os.getenv("KEYCLOAK_AUDIENCE"))})
            else:  # демо/переключатель: decode без проверки подписи (токен от нашего Keycloak)
                claims = jwt.decode(token, options={"verify_signature": False})
        except HTTPException:
            raise
        except Exception:  # noqa: BLE001
            raise HTTPException(401, "невалидный токен")
        ident = _identity(claims, dev=False)
        if _jwks_url() or extra:                          # кэшируем только верифицированный успех
            _jwt_cache_put(token, ident, claims.get("exp"))
        return _применить_арендатора(request, _клиент_только_шлюз(request, ident))
    if _jwks_url() or _extra_issuers():
        raise HTTPException(401, "нужен Bearer-JWT")
    # red-team #3: без Keycloak аноним = admin — только при явном ABOP_DEV_AUTH=1 (локальная разработка/CI);
    # иначе fail-closed, чтобы забытый env на стенде не открывал API всем.
    if os.getenv("ABOP_DEV_AUTH", "") != "1":
        raise HTTPException(401, "аутентификация не настроена: задайте KEYCLOAK_JWKS_URI (или ABOP_DEV_AUTH=1 для локальной разработки)")
    return _применить_арендатора(request, _identity(
        {"sub": "dev", "preferred_username": "dev (admin)",
         "realm_access": {"roles": ["admin"]}, "department": "*"}, dev=True))


async def user(request: Request) -> dict:
    """Зависимость маршрутов: кто пользователь И какой арендатор действует в этом запросе.

    **Асинхронная намеренно.** Синхронную зависимость FastAPI исполняет в пуле потоков, и
    `contextvars`, выставленный там, в задачу запроса НЕ возвращается: арендатор терялся, `/api/me`
    показывал переключение, а сторы читали арендатора по умолчанию. Поймано живой проверкой на
    проде, а не тестом, — поэтому порядок сторожит `tests/test_tenancy.py`.
    """
    u = личность(request)
    # §5.10: персональная надбавка уровня со сроком («лично до 31.12») — поверх роли из IdP.
    from . import access_grants
    u = await access_grants.применить(u)
    tenancy.установить(u.get("tenant_active") or u.get("tenant"))
    # Гейты прав (шаг 1 плана, docs/ACCESS_RIGHTS_IMPL_PLAN.md §4): режимы и эффект субъекта —
    # один раз на запрос (арендатор уже установлен), дальше гейты синхронны
    u = await _гейты().prepare(u)
    await _записать_переход(u)
    if u.get("bot_id"):
        await bot_links.отметить_обращение(u["bot_id"],
                                           u.get("tenant_active") or u.get("tenant") or "")
    return u


_ПЕРЕХОДЫ: dict = {}          # (кто, арендатор) → когда записали в журнал последний раз
_ПЕРЕХОД_ОКНО = 300.0         # не чаще раза в пять минут на пару: журнал читают, а не листают


async def _записать_переход(u: dict) -> None:
    """Вендорский просмотр чужого арендатора — в append-only журнал, а не только в поток логов.

    Поток логов контейнера живёт до перезапуска; «кто смотрел данные клиента» — вопрос, который
    задают через месяц. Частота ограничена: без этого каждая прокрутка экрана писала бы строку, и
    журнал стал бы нечитаемым — то есть бесполезным.
    """
    свой, действует = u.get("tenant_own"), u.get("tenant_active")
    if not действует or действует == свой:
        return
    ключ = (str(u.get("sub") or u.get("name")), действует)
    сейчас = time.time()
    if сейчас - float(_ПЕРЕХОДЫ.get(ключ) or 0) < _ПЕРЕХОД_ОКНО:
        return
    _ПЕРЕХОДЫ[ключ] = сейчас
    try:
        from . import audit_store
        await audit_store.record(str(u.get("name") or u.get("sub") or "?"),
                                 "tenant.switch", действует,
                                 {"from": свой, "level": u.get("level")},
                                 # не «info»: чтение данных чужой компании должно выделяться
                                 # в журнале, который читают глазами
                                 severity="warning")
    except Exception:  # noqa: BLE001 — журнал не должен ронять запрос, но и молчать не должен
        from . import observability as _obs
        _obs.log_event("error", "tenant.switch.audit_failed", to_tenant=действует)


_ГЕЙТЫ = None  # server.rights.gates — импорт по требованию: пакет прав сам импортирует deps


def _гейты():
    global _ГЕЙТЫ
    if _ГЕЙТЫ is None:
        from .rights import gates
        _ГЕЙТЫ = gates
    return _ГЕЙТЫ


def _legacy_уровень(u: dict, minimum: str) -> bool:
    return _LEVELS.index(u.get("level", "analyst")) >= _LEVELS.index(minimum)


def can_see_family(u: dict, family: str) -> bool:
    """ABAC: admin (область *) видит все семьи; иначе только свою (department == family); без отдела —
    отказ (fail-closed, решение 17.12). Гейт G2 плана прав (§4): в тени новый вердикт только считается,
    наружу — этот; в enforce — новый."""
    legacy = u.get("department") == "*" or u.get("department") == family
    return _гейты().gate("dept", "read", "dept", family, legacy).allow


def can_decide_family(u: dict, family: str, action: str = "write") -> bool:
    """G11 плана прав (§4): решение и чтение записи реестра — тому, кто в отделе записи (или admin).
    Проверки не было вовсе: любой manager решал по любому отделу — поэтому legacy всегда True, и тень
    считает ровно чужие ID. Запись без отдела (прогон ушёл) — только admin."""
    return _гейты().gate("registry", action, "dept", family or "-", True).allow


def can_work_family(u: dict, family: str, legacy: bool, action: str = "write") -> bool:
    """G10 плана прав (§4): рабочая копия отдела — по эффекту (список: family «*» — «все копии», прежде
    их видел manager+). `legacy` — прежнее правило вызывающего."""
    return _гейты().gate("workspace", action, "dept", family or "-", legacy).allow


def уровень_не_ниже(u: dict, minimum: str) -> bool:
    """То же сравнение, что и `require_level`, но ответом, а не исключением.

    Нужно там, где недостаток уровня — не ошибка, а ВЕТКА: лестница ответственности на запуске
    прогона не отказывает человеку без `manager`, а заводит ему заявку на подтверждение
    (`routes/runs`, PRD 2.3). Через `try/except HTTPException` такое читается как обработка сбоя,
    которым оно не является.

    Гейт G1 плана прав: пока в тени — уровень токена с надбавками, в enforce — уровень эффекта.
    """
    return _гейты().level_gate(minimum, _legacy_уровень(u, minimum)).allow


def require_level(u: dict, minimum: str) -> None:
    """RBAC-гейт мутаций: уровень пользователя ≥ minimum (иначе 403; в enforce отказ — в аудит прав)."""
    d = _гейты().level_gate(minimum, _legacy_уровень(u, minimum), point=True)
    if not d.allow:
        code = f" · гейт level: {d.verdict.code}" if d.verdict is not None and d.verdict.code != "ok" else ""
        raise HTTPException(403, f"нужен уровень доступа ≥ {minimum} (у вас {u.get('level')}){code}")


def сквозной(u: dict, *, point: bool = False) -> bool:
    """G12 плана прав (Приложение А): область «*» из токена сама по себе значила «админ» в рукописных
    проверках — заявки подтверждения, чужая идентичность, чужие расписания, полный рейл, правка
    методологов. Через G1: в off — как прежде (отдел «*»), в тень попадает ровно не-админ со «*»,
    в enforce сквозной доступ даёт только уровень admin."""
    return _гейты().level_gate("admin", u.get("department") == "*", point=point).allow


def _sub(u: dict) -> str:
    """Устойчивый идентификатор человека: имя меняется, личная доска переживает переименование."""
    return str((u or {}).get("sub") or (u or {}).get("name") or "dev")

def _uid_of(u: dict) -> str:
    """Мастер-UID пользователя для сквозного ID: preferred_username/name/sub из JWT.

    Отличается от `_sub`: тот отвечает «кто это устойчиво внутри ABOP», а этот — «под каким именем
    его знают внешние системы» (почта, трекер, CRM). Живёт в шве, потому что нужен и домену
    сквозного ID, и прогонам, и доске.
    """
    return str(u.get("name") or u.get("preferred_username") or u.get("sub") or "").strip()

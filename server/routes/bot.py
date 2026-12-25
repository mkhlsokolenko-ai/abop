# -*- coding: utf-8 -*-
"""Личный бот ABOP: приглашения, привязка по одноразовому паролю, настройки привязки.

Ручки делятся на три группы:

* **админ создаёт и отзывает приглашения** (`/api/bot/invites*`) — от имени админа, обычная
  проверка уровня `admin`; письмо №1 уходит отсюда же;
* **бот (секрет `X-Bot-Secret`) открывает приглашение и меняет пароль на токен** (`begin`,
  `verify`) — тут нет JWT: бот ещё никого не знает; защита — секрет, частота и сам протокол
  (ссылка закрепляется за первым `tg_id`, пароль уходит только в почту владельца);
* **привязанный бот работает от имени человека** (`/api/bot/me`, `/api/bot/unbind`) — токен
  `abopbt_`, области проверяет `deps.личность`.

Пароль привязки не возвращается, не пишется в журнал и не попадает в тело ответа: в ответе
`begin` — только маска почты. В аудит попадают id приглашения, Telegram ID и факт отправки.
"""
from __future__ import annotations

import hmac
import os
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from .. import audit_store, bot_links, coder_spaces, kc_admin, mail, tenancy
from .. import observability as obs
from ..deps import _role_level, _sub, require_level, user
from .scim import _роли_пользователя

router = APIRouter()

# Секрет бота — тот же, что у обмена кода канала (`routes/channels.py`): один бот, один секрет.
_СЕКРЕТ = os.getenv("ABOP_BOT_SECRET", "")
if _СЕКРЕТ and not _СЕКРЕТ.isascii():
    raise RuntimeError("ABOP_BOT_SECRET должен быть только из ASCII: он уходит заголовком HTTP. "
                       "Сгенерируйте так: python -c \"import secrets;print(secrets.token_urlsafe(32))\"")

# Частота begin/verify: 10 обращений в минуту на приглашение (перебор пароля и спам письмами).
_ОКНО = 60.0
_ПРЕДЕЛ = 10
_ПОПЫТКИ: dict[str, list[float]] = {}


def _частота_в_норме(ключ: str) -> bool:
    сейчас = time.time()
    было = [t for t in _ПОПЫТКИ.get(ключ, []) if сейчас - t < _ОКНО]
    if len(было) >= _ПРЕДЕЛ:
        _ПОПЫТКИ[ключ] = было
        return False
    было.append(сейчас)
    _ПОПЫТКИ[ключ] = было
    if len(_ПОПЫТКИ) > 5000:
        for к in [к for к, в in list(_ПОПЫТКИ.items()) if not в or сейчас - в[-1] > _ОКНО]:
            _ПОПЫТКИ.pop(к, None)
    return True


def _секрет_ок(значение: str, request: Request, событие: str) -> None:
    if not _СЕКРЕТ:
        raise HTTPException(503, "бот не настроен: не задан ABOP_BOT_SECRET")
    if not значение or not hmac.compare_digest(значение, _СЕКРЕТ):
        obs.log_event("warning", событие + "_bad_secret",
                      peer=str(getattr(request.client, "host", "") or "")[:40])
        raise HTTPException(403, "секрет бота не подходит")


def _тг_id(тело: dict) -> str:
    тг = str((тело or {}).get("tg_id") or "").strip()
    if not тг or not тг.lstrip("-").isdigit():
        raise HTTPException(422, "нужен числовой tg_id")
    return тг


async def _пользователь_kc(тело: dict, *, первичный=False) -> dict:
    """Цель приглашения из Keycloak: sub | username | email → поля привязки."""
    b = тело or {}
    sub = str(b.get("sub") or b.get("user_id") or "").strip()
    логин = str(b.get("username") or b.get("email") or b.get("login") or "").strip()
    if not sub and not логин:
        raise HTTPException(422, "укажите sub, логин или email пользователя")
    realm = kc_admin.realm()
    if sub:
        r = await kc_admin.call("GET", f"/admin/realms/{realm}/users/{sub}")
        if r.status == 404:
            raise HTTPException(404, "пользователь не найден")
        if r.status != 200 or not isinstance(r.body, dict):
            raise HTTPException(502, f"Keycloak: не удалось получить пользователя (HTTP {r.status})")
        usr = r.body
    else:
        r = await kc_admin.call("GET", f"/admin/realms/{realm}/users",
                                params={"search": логин, "max": 20})
        if r.status != 200 or not isinstance(r.body, list):
            raise HTTPException(502, f"Keycloak: не удалось найти пользователя (HTTP {r.status})")
        иском = логин.lower()
        точные = [u for u in r.body
                  if str(u.get("username") or "").lower() == иском
                  or str(u.get("email") or "").lower() == иском
                  or str(u.get("id") or "") == логин]
        if len(точные) == 1:
            usr = точные[0]
        elif len(r.body) == 1:
            usr = r.body[0]
        elif not r.body:
            raise HTTPException(404, f"пользователь «{логин}» не найден в Keycloak")
        else:
            raise HTTPException(422, "нашлось несколько пользователей — уточните логин, email или id")
    uid = str(usr.get("id") or "")
    if not uid:
        raise HTTPException(502, "Keycloak не вернул id пользователя")
    if (usr.get("enabled") is False) != первичный:
        raise HTTPException(422, "Статус сотрудника не допускает это приглашение")
    почта = str(usr.get("email") or "").strip()
    if not почта:
        raise HTTPException(422, "у пользователя нет email в Keycloak — приглашение не отправлено, "
                                 "укажите почту в карточке сотрудника")
    роли = await _роли_пользователя(uid)
    уровень = _role_level(роли)
    атрибуты = usr.get("attributes") or {}
    отдел = str((атрибуты.get("department") or [""])[0] or "").strip()
    if уровень == "admin":
        отдел = "*"     # сквозной доступ — только admin; support без отдела — только общее (fail-closed)
    фио = (str(usr.get("firstName") or "") + " " + str(usr.get("lastName") or "")).strip()
    return {"sub": uid, "username": str(usr.get("username") or ""),
            "display": фио or str(usr.get("username") or uid), "email": почта,
            "level": уровень, "department": отдел}


# ── админ: приглашения ──────────────────────────────────────────────────────────────────────────

@router.post("/api/bot/invites")
async def пригласить(тело: dict, u: dict = Depends(user)) -> dict:
    """Создать приглашение в бота и отправить письмо №1 (admin)."""
    require_level(u, "admin")
    первичный = тело.get("activate_after_code") is True
    if первичный and u.get("bot_id"):
        raise HTTPException(403, "Подтверждение активации доступно в веб-админке")
    ц = await _пользователь_kc(тело, первичный=первичный)
    if первичный:
        await bot_links.погасить_привязки(ц["sub"], tenancy.текущий())
    return await _отправить(ц, u, первичный)


async def пригласить_нового(uid: str, email: str, u: dict) -> dict:
    ц = await _пользователь_kc({"sub": uid}, первичный=True)
    if ц["email"].casefold() != email.casefold():
        raise HTTPException(422, "Почта в Keycloak не совпадает с заявкой")
    return await _отправить(ц, u, True)


async def _отправить(ц: dict, u: dict, первичный: bool) -> dict:
    итог = await bot_links.создать_приглашение(ц, кем=str(u.get("name") or _sub(u)),
                                               отправитель=mail.отправить, activate_user=первичный)
    await audit_store.record(str(u.get("name") or _sub(u)), "bot.invite.create", ц["sub"],
                             {"invite": итог["id"], "email": ц["email"],
                              "mail_ok": bool(итог["mail_ok"])})
    obs.log_event("info" if итог["mail_ok"] else "warning", "bot.invite.create",
                  invite=итог["id"], who=ц["username"] or ц["sub"], mail_ok=bool(итог["mail_ok"]))
    ответ = {"ok": True, "id": итог["id"], "sub": ц["sub"], "username": ц["username"],
             "name": ц["display"], "email": ц["email"], "level": ц["level"],
             "department": ц["department"], "mail_ok": bool(итог["mail_ok"]),
             "diag": итог["diag"]}
    if not итог["mail_ok"]:
        ответ["link"] = итог["ссылка"]     # почта не ушла — админ передаст ссылку сам
    return ответ


@router.get("/api/bot/invites")
async def приглашения(u: dict = Depends(user)) -> dict:
    """Приглашения и привязки арендатора со статусами (admin)."""
    require_level(u, "admin")
    return await bot_links.список(tenancy.текущий())


@router.post("/api/bot/invites/{invite_id}/revoke")
async def отозвать_приглашение(invite_id: str, u: dict = Depends(user)) -> dict:
    """Погасить приглашение и привязанный к нему токен (admin)."""
    require_level(u, "admin")
    ок = await bot_links.отозвать(invite_id, tenancy.текущий())
    if not ок:
        raise HTTPException(404, "приглашение не найдено")
    await audit_store.record(str(u.get("name") or _sub(u)), "bot.invite.revoke", invite_id, {})
    obs.log_event("info", "bot.invite.revoke", invite=invite_id, who=u.get("name") or _sub(u))
    return {"ok": True}


# ── бот (секрет): открытие приглашения и обмен пароля на токен ──────────────────────────────────

@router.post("/api/bot/invites/{invite}/begin")
async def начать(invite: str, body: dict, request: Request,
                 x_bot_secret: str = Header(default="")) -> dict:
    """Шаг 1: закрепить приглашение за tg_id и выслать одноразовый пароль письмом."""
    _секрет_ок(x_bot_secret, request, "bot.invite.begin")
    ид = bot_links.ид_приглашения(invite)
    if not _частота_в_норме(ид):
        raise HTTPException(429, "слишком много обращений к приглашению — подождите минуту")
    тг = _тг_id(body)
    ник = str((body or {}).get("tg_username") or "").strip()[:64]
    итог = await bot_links.начать_привязку(invite, тг, ник, отправитель=mail.отправить)
    if not итог.get("ok"):
        obs.log_event("warning", "bot.invite.begin_failed", invite=ид, code=str(итог.get("code") or ""))
        return итог
    await audit_store.record(f"telegram:{тг}", "bot.invite.begin", ид,
                             {"tg_id": тг, "email_mask": итог.get("email_mask") or ""})
    obs.log_event("info", "bot.invite.begin", invite=ид, tg_id=тг)
    return итог


@router.post("/api/bot/invites/{invite}/verify")
async def подтвердить(invite: str, body: dict, request: Request,
                      x_bot_secret: str = Header(default="")) -> dict:
    """Шаг 2: пароль из письма + срок привязки → привязка и узкий токен `abopbt_`.

    `term` — `{days: 30|90|180|365}` или `{date: 'ГГГГ-ММ-ДД'}` (не дольше года); неприемлемый срок —
    422 до сверки пароля, чтобы попытка не сгорала.
    """
    _секрет_ок(x_bot_secret, request, "bot.invite.verify")
    ид = bot_links.ид_приглашения(invite)
    if not _частота_в_норме(ид):
        raise HTTPException(429, "слишком много обращений к приглашению — подождите минуту")
    тг = _тг_id(body)
    пароль = str((body or {}).get("password") or "")
    if not пароль.strip():
        raise HTTPException(422, "нужен пароль из письма")
    term = (body or {}).get("term")
    try:
        bot_links.срок_в_днях(term)
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    запись = await bot_links._найти_приглашение(ид)
    итог = await bot_links.подтвердить_привязку(invite, тг, пароль, term=term)
    if not итог.get("ok"):
        obs.log_event("warning", "bot.bind_failed", invite=ид, tg_id=тг,
                      code=str(итог.get("code") or ""))
        return итог
    кто = итог["user"]
    if запись and запись.get("activate_user"):
        uid = кто["sub"]
        try:
            актуальный = await _пользователь_kc({"sub": uid}, первичный=True)
            if any(актуальный[k] != запись[k] for k in ("email", "level", "department", "username")):
                raise ValueError("Карточка сотрудника изменилась")
            # Не активировать по приглашению, погашенному администратором во время проверки.
            привязка = await bot_links.настройки(итог["binding_id"], кто["tenant"])
            if not привязка:
                raise ValueError("Привязка отозвана")
            ответ = await kc_admin.call("PUT", f"/admin/realms/{kc_admin.realm()}/users/{uid}",
                                        json={"enabled": True})
            if ответ.status not in (200, 204):
                raise RuntimeError("Keycloak не подтвердил активацию")
        except Exception as exc:
            await bot_links.отвязать(итог["binding_id"], кто["tenant"])
            obs.log_event("warning", "bot.activation_failed", uid=uid, error=type(exc).__name__)
            return {"ok": False, "code": "activation_failed",
                    "message": "Вход не подтверждён. Попросите администратора проверить учётную запись."}
        итог["activated"] = True
        # пространство (воркспейс Coder) — по роли, в фоне: мост не должен держать ответ бота,
        # а его сбой — не ломать активацию (причину человек увидит в карточке «Пространство»)
        coder_spaces.обеспечить_фоном(uid, str(кто.get("email") or ""), кто.get("level"))
    await audit_store.record(f"telegram:{тг}", "bot.bind", f"telegram:{тг}",
                             {"sub": кто.get("sub"), "tg_id": тг, "level": кто.get("level"),
                              "scopes": итог.get("scopes") or [], "activated": bool(итог.get("activated"))})
    obs.log_event("info", "bot.bind", who=кто.get("username") or кто.get("sub"), tg_id=тг,
                  user_level=кто.get("level"))
    return итог


# ── привязанный бот (токен `abopbt_`) ───────────────────────────────────────────────────────────

def _нужен_бот(u: dict) -> None:
    if not u.get("bot_id"):
        raise HTTPException(403, "ручка доступна только привязанному боту")


@router.get("/api/bot/me")
async def бот_я(u: dict = Depends(user)) -> dict:
    """Профиль привязки, подписки и прогресс онбординга."""
    _нужен_бот(u)
    тен = u.get("tenant_active") or u.get("tenant") or tenancy.ПО_УМОЛЧАНИЮ
    настр = await bot_links.настройки(u["bot_id"], тен)
    if настр is None:
        raise HTTPException(401, "привязка не найдена или отозвана — привяжите бота заново")
    return {
        "user": {"sub": u.get("sub"), "username": u.get("username") or u.get("name") or "",
                 "name": u.get("display") or "", "display": u.get("display") or "",
                 "email": u.get("email") or "", "level": u.get("level") or "analyst",
                 "department": u.get("department") or "", "tenant": тен},
        "bot": {"id": u["bot_id"], "tg_id": u.get("bot_tg_id") or "",
                "scopes": list(u.get("bot_scopes") or []), "term": настр["term"]},
        "prefs": настр["prefs"], "onboarding": настр["onboarding"],
    }


@router.patch("/api/bot/me")
async def бот_я_патч(тело: dict, u: dict = Depends(user)) -> dict:
    """Подписки на уведомления, тихие часы, часовой пояс, прогресс онбординга."""
    _нужен_бот(u)
    тен = u.get("tenant_active") or u.get("tenant") or tenancy.ПО_УМОЛЧАНИЮ
    чистое = {к: тело[к] for к in ("prefs", "onboarding") if к in (тело or {})}
    if not чистое:
        raise HTTPException(422, "ждём prefs и/или onboarding")
    try:
        итог = await bot_links.обновить_настройки(u["bot_id"], тен, чистое)
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    if итог is None:
        raise HTTPException(401, "привязка не найдена или отозвана — привяжите бота заново")
    await audit_store.record(str(u.get("name") or u.get("sub") or "?"), "bot.settings", u["bot_id"],
                             {"fields": sorted(чистое.keys())})
    return {"ok": True, **итог}


@router.post("/api/bot/me/term")
async def бот_срок(тело: dict, u: dict = Depends(user)) -> dict:
    """Продлить срок привязки — только пока она действует. Срок называет человек: лестница прав."""
    _нужен_бот(u)
    тен = u.get("tenant_active") or u.get("tenant") or tenancy.ПО_УМОЛЧАНИЮ
    try:
        итог = await bot_links.продлить_срок(u["bot_id"], тен, (тело or {}).get("term"))
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    if итог is None:
        raise HTTPException(401, "привязка не найдена или отозвана — привяжите бота заново")
    if not итог.get("ok"):
        raise HTTPException(409, str(итог.get("message") or "срок привязки истёк"))
    await audit_store.record(str(u.get("name") or u.get("sub") or "?"), "bot.term", u["bot_id"],
                             {"till": итог["term"]["till"], "days": итог["days"]})
    obs.log_event("info", "bot.term", who=u.get("name") or u.get("sub"), days=итог["days"],
                  till=итог["term"]["till"])
    return итог


@router.post("/api/bot/unbind")
async def отвязать_бота(u: dict = Depends(user)) -> dict:
    """Отвязать Telegram и отозвать токен. Повторное приглашение — у администратора."""
    _нужен_бот(u)
    тен = u.get("tenant_active") or u.get("tenant") or tenancy.ПО_УМОЛЧАНИЮ
    ок = await bot_links.отвязать(u["bot_id"], тен)
    if not ок:
        raise HTTPException(404, "привязка не найдена или уже отозвана")
    await audit_store.record(str(u.get("name") or u.get("sub") or "?"), "bot.unbind",
                             f"telegram:{u.get('bot_tg_id') or ''}",
                             {"sub": u.get("sub"), "binding": u["bot_id"]})
    obs.log_event("info", "bot.unbind", who=u.get("name") or u.get("sub"), tg_id=u.get("bot_tg_id"))
    return {"ok": True}

# -*- coding: utf-8 -*-
"""Привязка личного бота ABOP к человеку: приглашение, одноразовый пароль, узкий токен `abopbt_`.

**Зачем отдельный модуль, а не `channel_tokens`.** Канал «спросить данные» даёт токен уровня
`analyst` и умеет только спрашивать. Личный бот-кабинет — другое: он действует от имени человека
(решения по находкам, HITL, заявки на права, админка для admin), но по белым спискам областей.
Поэтому здесь свой токен `abopbt_`, свой уровень (равен уровню человека на момент привязки) и
свой отзыв. Токен фиксирует арендатора: переключать его бот не может.

**Путь привязки (решение владельца 19.12, О2).**
1. Админ создаёт приглашение — письмо №1 с персональной ссылкой `?start=<токен>` (72 часа).
2. Человек открывает бота: приглашение закрепляется за первым `tg_id`; платформа шлёт письмо №2
   с одноразовым паролем привязки (10 знаков, 15 минут, 3 попытки, пауза 60 с на переотправку).
3. Бот присылает `verify`: пароль сверяется по HMAC за константное время, создаётся привязка и
   выдаётся токен `abopbt_`. На сервере хранятся только хэши (`sha256` токена, HMAC пароля и
   токена приглашения) — утечка базы не даёт ни войти в бота, ни выдать себя за человека.

**Области** проверяются на входе в маршрут (`deps.личность` → `область_запроса`): метод+путь не
описан в таблице — 403 (fail-closed). Урезание живёт в одном месте, а не в каждом маршруте.

Таблицы: `bot_invites` (приглашения и одноразовые пароли) и `bot_bindings` (привязки и токены).
У обоих есть `tenant`: приглашение и привязка принадлежат арендатору человека; сквозные выборки
по токену приглашения/привязки объявлены в `tests/test_tenancy.py: СКВОЗНЫЕ`.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import math
import os
import re
import secrets
import time
from datetime import date, datetime, timedelta, timezone

from . import tenancy
from .config import settings

ПРЕФИКС = "abopbt_"            # по нему `deps.личность` отличает токен бота от JWT и канала
АЛФАВИТ = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # без 0/O и 1/I — пароль диктуют и читают глазами
ПАРОЛЬ_ДЛИНА = 10              # две группы по 5 через дефис
ПРИГЛАШЕНИЕ_ЖИВЁТ = 72 * 3600  # с
ПАРОЛЬ_ЖИВЁТ = 15 * 60         # с
ПАРОЛЬ_ПОПЫТОК = 3
ПАУЗА_ПИСЬМА = 60              # с; повторная отправка пароля не чаще раза в минуту
# Срок привязки называет сам человек (G9 плана прав, решение владельца 20.12): лестница 30/90/180/365
# дней или своя дата, не дольше года. Срок фиксированный — обращением не продлевается; продление —
# отдельным действием человека (`продлить_срок`), и только пока привязка жива. По умолчанию 90 дней
# получают только привязки без явного срока (бот старой версии).
СРОК_ПО_УМОЛЧАНИЮ = 90         # дней
СУТКИ = 24 * 3600
УРОВНИ_БОТА = ("analyst", "manager", "support", "admin")

# Канонический порядок областей: одинаковый в токене и в списках.
ОБЛАСТИ_ПОРЯДОК = ("me", "inbox", "findings_decide", "hitl_approve", "rights_request",
                   "rights_decide", "runs", "reports", "notify", "admin_users", "admin_invites")
_БАЗА = {"me", "inbox", "rights_request", "runs", "reports", "notify"}
_РЕШЕНИЯ = _БАЗА | {"findings_decide", "hitl_approve"}
_ОБЛАСТИ_УРОВНЯ = {
    "analyst": _БАЗА,
    "manager": _РЕШЕНИЯ,
    "support": _РЕШЕНИЯ | {"admin_users"},
    "admin": _РЕШЕНИЯ | {"rights_decide", "admin_users", "admin_invites"},
}

ПРЕФС_ПО_УМОЛЧАНИЮ = {
    "mode": "all", "decisions": True, "runs": True, "rights": True, "reports": True,
    "digest": False, "quiet_from": "20:00", "quiet_to": "09:00", "tz": "Europe/Moscow",
}
ОНБОРДИНГ_ПО_УМОЛЧАНИЮ = {
    "done": False, "reminded": False,
    "steps": {"password": False, "totp": False, "notify": False},
}
РЕЖИМЫ_УВЕДОМЛЕНИЙ = ("all", "decisions", "off")
ФЛАГИ_УВЕДОМЛЕНИЙ = ("decisions", "runs", "rights", "reports", "digest")

# Порядок обязателен: таблицы → миграция ключа (добавляет колонку `tenant`) → индексы по
# `(tenant, …)`. Если индексы поставить в CREATE INDEX до миграции, старт на настоящей PG падает
# `column "tenant" does not exist` — память и тесты без DSN этого не видели (грабля прода 19.12).
SCHEMA = """
CREATE TABLE IF NOT EXISTS bot_invites (
    id            TEXT PRIMARY KEY,
    sub           TEXT NOT NULL,
    username      TEXT NOT NULL DEFAULT '',
    display       TEXT NOT NULL DEFAULT '',
    email         TEXT NOT NULL DEFAULT '',
    level         TEXT NOT NULL DEFAULT 'analyst',
    department    TEXT NOT NULL DEFAULT '*',
    created_by    TEXT NOT NULL DEFAULT '',
    created_at    DOUBLE PRECISION NOT NULL,
    expires_at    DOUBLE PRECISION NOT NULL,
    used_at       DOUBLE PRECISION,
    revoked       BOOLEAN NOT NULL DEFAULT FALSE,
    locked_tg_id  TEXT NOT NULL DEFAULT '',
    tg_username   TEXT NOT NULL DEFAULT '',
    pw_hash       TEXT NOT NULL DEFAULT '',
    pw_expires_at DOUBLE PRECISION,
    pw_attempts   INTEGER NOT NULL DEFAULT 0,
    pw_sent_at    DOUBLE PRECISION,
    binding_id    TEXT NOT NULL DEFAULT ''
);
ALTER TABLE bot_invites ADD COLUMN IF NOT EXISTS activate_user BOOLEAN NOT NULL DEFAULT FALSE;
CREATE TABLE IF NOT EXISTS bot_bindings (
    id            TEXT PRIMARY KEY,
    token_hash    TEXT NOT NULL,
    sub           TEXT NOT NULL,
    username      TEXT NOT NULL DEFAULT '',
    display       TEXT NOT NULL DEFAULT '',
    email         TEXT NOT NULL DEFAULT '',
    tg_id         TEXT NOT NULL DEFAULT '',
    tg_username   TEXT NOT NULL DEFAULT '',
    level         TEXT NOT NULL DEFAULT 'analyst',
    department    TEXT NOT NULL DEFAULT '*',
    scopes        TEXT NOT NULL DEFAULT '',
    prefs         TEXT NOT NULL DEFAULT '{}',
    onboarding    TEXT NOT NULL DEFAULT '{}',
    created_at    DOUBLE PRECISION NOT NULL,
    expires_at    DOUBLE PRECISION NOT NULL,
    last_used_at  DOUBLE PRECISION,
    revoked       BOOLEAN NOT NULL DEFAULT FALSE
);
"""
SCHEMA += tenancy.миграция_ключа("bot_invites", "id")
SCHEMA += tenancy.миграция_ключа("bot_bindings", "id")
SCHEMA += """
CREATE INDEX IF NOT EXISTS idx_botinv_sub ON bot_invites(tenant, sub);
CREATE INDEX IF NOT EXISTS idx_botbind_hash ON bot_bindings(token_hash);
CREATE INDEX IF NOT EXISTS idx_botbind_sub ON bot_bindings(tenant, sub);
CREATE INDEX IF NOT EXISTS idx_botbind_tg ON bot_bindings(tenant, tg_id);
"""

_МЕМ_ПРИГЛАШЕНИЯ: dict[str, dict] = {}
_МЕМ_ПРИВЯЗКИ: dict[str, dict] = {}
_МЕМ_ТОКЕНЫ: dict[str, dict] = {}            # sha256(токен) → запись привязки (кэш на процесс)
_ПОСЛЕДНЕЕ_ОБРАЩЕНИЕ: dict[str, float] = {}
_СЕКРЕТ_ПРОЦЕССА = ""


def _есть_pg() -> bool:
    return bool(settings.pg_dsn)


def _секрет() -> bytes:
    """Ключ HMAC приглашений и паролей. Из env; без env — случайный на процесс (dev/тесты:
    после рестарта старые приглашения перестают подходить, и это честно)."""
    global _СЕКРЕТ_ПРОЦЕССА
    с = os.getenv("ABOP_BOT_LINK_SECRET") or os.getenv("ABOP_BOT_SECRET") or ""
    if not с:
        if not _СЕКРЕТ_ПРОЦЕССА:
            _СЕКРЕТ_ПРОЦЕССА = secrets.token_urlsafe(32)
        с = _СЕКРЕТ_ПРОЦЕССА
    return с.encode("utf-8")


def _хэш(значение: str) -> str:
    return hashlib.sha256(str(значение or "").encode("utf-8")).hexdigest()


def _hmac(метка: str, значение: str) -> str:
    return hmac.new(_секрет(), f"{метка}:{значение}".encode("utf-8"), hashlib.sha256).hexdigest()


def ид_приглашения(токен: str) -> str:
    """Публичный id приглашения = HMAC(токена). Сырой токен есть только в ссылке письма."""
    return _hmac("invite", str(токен or "").strip())[:32]


def ссылка_бота(токен: str) -> str:
    имя = (os.getenv("ABOP_BOT_USERNAME") or "abop_onboarding_bot").strip().lstrip("@")
    return f"https://t.me/{имя}?start={токен}"


def _маска_почты(email: str) -> str:
    а = str(email or "").strip()
    if "@" not in а:
        return "***"
    local, домен = а.split("@", 1)
    return f"{local[:1]}***@{домен}"


def _маска_телефона(tg_id: str) -> str:
    и = str(tg_id or "").strip()
    return ("…" + и[-4:]) if len(и) > 4 else "…"


# ── области и нормализация ──────────────────────────────────────────────────────────────────────

def список_областей(уровень: str) -> list[str]:
    """Области токена по уровню человека. Незнакомый уровень — минимальный набор."""
    у = str(уровень or "").strip().lower()
    набор = _ОБЛАСТИ_УРОВНЯ.get(у, _БАЗА)
    return [о for о in ОБЛАСТИ_ПОРЯДОК if о in набор]


def нормализовать_пароль(значение: str) -> str:
    """Дефисы, пробелы и регистр не должны мешать: диктуют и вставляют по-разному."""
    return re.sub(r"[\s\-]+", "", str(значение or "")).upper()


def сгенерировать_пароль() -> str:
    з = "".join(secrets.choice(АЛФАВИТ) for _ in range(ПАРОЛЬ_ДЛИНА))
    return з[:5] + "-" + з[5:]


def _хэш_пароля(пароль: str) -> str:
    return _hmac("pw", нормализовать_пароль(пароль))


# ── схема ───────────────────────────────────────────────────────────────────────────────────────

async def init() -> None:
    if not _есть_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


# ── письма ──────────────────────────────────────────────────────────────────────────────────────

def письмо_приглашения(ц: dict, ссылка: str, часов: int) -> tuple[str, str]:
    имя = html.escape(ц.get("display") or ц.get("username") or "коллега")
    роль = html.escape(str(ц.get("level") or "analyst"))
    отдел = html.escape("" if ц.get("department") in ("*", "", None) else str(ц["department"]))
    роль_текст = f"<b>{роль}</b>" + (f", отдел «{отдел}»" if отдел else ", вся организация")
    л = html.escape(ссылка, quote=True)
    тело = (
        f"<p>Здравствуйте, {имя}!</p>"
        f"<p>Для вас заведён доступ к платформе ABOP: {роль_текст}.</p>"
        f"<p><a href=\"{л}\" style=\"display:inline-block;background:#6366f1;color:#ffffff;"
        "text-decoration:none;padding:10px 18px;border-radius:8px;font-weight:600\">"
        "Открыть бота</a></p>"
        f"<p style=\"color:#8a8fa3;font-size:12px\">Если кнопка не открывается, скопируйте ссылку:<br>{л}</p>"
        f"<p>Ссылка персональная и действует {часов} часа. Пароль для входа придёт отдельным "
        "письмом после того, как вы откроете бота.</p>"
        "<p>Если вы не ждали это письмо — сообщите администратору.</p>"
    )
    return "ABOP: доступ создан — откройте бота", тело


def письмо_пароля(имя: str, пароль: str, минут: int) -> tuple[str, str]:
    и = html.escape(имя or "коллега")
    п = html.escape(пароль)
    тело = (
        f"<p>Здравствуйте, {и}!</p>"
        "<p>Вы открыли доступ к боту ABOP. Пароль для входа:</p>"
        f"<p style=\"font-size:22px;font-weight:700;letter-spacing:.08em;"
        f"font-family:Consolas,monospace\">{п}</p>"
        f"<p>Введите его в боте. Действует {минут} минут, один раз.</p>"
        "<p>Если вы не открывали бота — не вводите его и сообщите администратору.</p>"
    )
    return "ABOP: пароль для входа в бота", тело


# ── создание приглашения ────────────────────────────────────────────────────────────────────────

def _цель_поля(цель: dict) -> dict:
    уровень = str(цель.get("level") or "analyst").strip().lower()
    if уровень not in УРОВНИ_БОТА:
        уровень = "analyst"
    return {
        "sub": str(цель.get("sub") or "").strip(),
        "username": str(цель.get("username") or "").strip(),
        "display": str(цель.get("display") or "").strip(),
        "email": str(цель.get("email") or "").strip(),
        "level": уровень,
        "department": str(цель.get("department") or "").strip(),
    }


async def создать_приглашение(цель: dict, *, кем: str, отправитель=None, activate_user: bool = False) -> dict:
    """Приглашение + письмо №1. Старые неиспользованные приглашения человека гасятся."""
    from . import mail as _mail
    отпр = отправитель or _mail.отправить
    ц = _цель_поля(цель)
    if not ц["sub"] or not ц["email"]:
        raise ValueError("для приглашения нужны sub и email")
    тен = tenancy.текущий()
    токен = secrets.token_urlsafe(24)
    ид = ид_приглашения(токен)
    сейчас = time.time()
    запись = {
        "id": ид, **ц, "activate_user": activate_user, "created_by": str(кем or ""), "created_at": сейчас,
        "expires_at": сейчас + ПРИГЛАШЕНИЕ_ЖИВЁТ, "used_at": None, "revoked": False,
        "locked_tg_id": "", "tg_username": "", "pw_hash": "", "pw_expires_at": None,
        "pw_attempts": 0, "pw_sent_at": None, "binding_id": "", "tenant": тен,
    }
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(
                "UPDATE bot_invites SET revoked=TRUE WHERE sub=%s AND tenant=%s "
                "AND used_at IS NULL AND revoked=FALSE", (ц["sub"], тен))
            await conn.execute(
                "INSERT INTO bot_invites(id,sub,username,display,email,level,department,created_by,"
                "created_at,expires_at,used_at,revoked,locked_tg_id,tg_username,pw_hash,"
                "pw_expires_at,pw_attempts,pw_sent_at,binding_id,tenant,activate_user) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,FALSE,'','','',NULL,0,NULL,'',%s,%s)",
                (запись["id"], ц["sub"], ц["username"], ц["display"], ц["email"], ц["level"],
                 ц["department"], запись["created_by"], запись["created_at"],
                 запись["expires_at"], тен, activate_user))
    else:
        for з in _МЕМ_ПРИГЛАШЕНИЯ.values():
            if (з["sub"] == ц["sub"] and з["tenant"] == тен
                    and з.get("used_at") is None and not з.get("revoked")):
                з["revoked"] = True
        _МЕМ_ПРИГЛАШЕНИЯ[ид] = запись
    ссылка = ссылка_бота(токен)
    тема, тело = письмо_приглашения(ц, ссылка, ПРИГЛАШЕНИЕ_ЖИВЁТ // 3600)
    ok, diag = await отпр(ц["email"], тема, тело)
    return {"id": ид, "токен": токен, "ссылка": ссылка, "mail_ok": ok, "diag": diag,
            "email": ц["email"], "sub": ц["sub"]}


# ── поиск приглашения ───────────────────────────────────────────────────────────────────────────

_ПОЛЯ_ПРИГЛАШЕНИЯ = (
    "id", "sub", "username", "display", "email", "level", "department", "created_by", "created_at",
    "expires_at", "used_at", "revoked", "locked_tg_id", "tg_username", "pw_hash", "pw_expires_at",
    "pw_attempts", "pw_sent_at", "binding_id", "tenant", "activate_user")


def _приглашение_из_строки(r) -> dict:
    з = dict(zip(_ПОЛЯ_ПРИГЛАШЕНИЯ, r))
    з["revoked"] = bool(з.get("revoked"))
    з["pw_attempts"] = int(з.get("pw_attempts") or 0)
    return з


async def _найти_приглашение(ид: str) -> dict | None:
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            # Сквозная выборка по HMAC токена приглашения: токен сам определяет арендатора
            # (`tests/test_tenancy.py: СКВОЗНЫЕ`).
            cur = await conn.execute(
                "SELECT id,sub,username,display,email,level,department,created_by,created_at,"
                "expires_at,used_at,revoked,locked_tg_id,tg_username,pw_hash,pw_expires_at,"
                "pw_attempts,pw_sent_at,binding_id,tenant,activate_user "
                "FROM bot_invites WHERE id=%s", (ид,))
            строка = await cur.fetchone()
        return _приглашение_из_строки(строка) if строка else None
    з = _МЕМ_ПРИГЛАШЕНИЯ.get(ид)
    return dict(з) if з else None


def _отказ_приглашения(з: dict | None, тг: str, сейчас: float) -> dict | None:
    if not з:
        return {"ok": False, "code": "invalid",
                "message": "Ссылка не подходит. Запросите новое приглашение у администратора."}
    if з.get("revoked"):
        return {"ok": False, "code": "revoked",
                "message": "Приглашение больше не действует. Запросите новое у администратора."}
    if з.get("used_at"):
        return {"ok": False, "code": "used",
                "message": "Ссылка уже использована. Если бот потерял доступ — запросите новое "
                           "приглашение у администратора."}
    if float(з.get("expires_at") or 0) < сейчас:
        return {"ok": False, "code": "expired",
                "message": "Срок приглашения истёк (72 часа). Запросите новое у администратора."}
    закреплён = str(з.get("locked_tg_id") or "")
    if закреплён and закреплён != тг:
        return {"ok": False, "code": "locked_other",
                "message": "Ссылка уже открыта в другом Telegram. Запросите новое приглашение "
                           "у администратора."}
    return None


# ── шаг 1: открытие ссылки → письмо с одноразовым паролем ──────────────────────────────────────

async def начать_привязку(токен: str, tg_id, tg_username: str = "", *, отправитель=None) -> dict:
    """Открыть приглашение в Telegram: закрепить за tg_id, выслать одноразовый пароль письмом.

    Пароль не возвращается и не пишется в аудит — только маска почты и факт отправки.
    """
    from . import mail as _mail
    отпр = отправитель or _mail.отправить
    тк = str(токен or "").strip()
    тг = str(tg_id or "").strip()
    if not тк or not тг:
        return {"ok": False, "code": "bad_request", "message": "Нужны ссылка и Telegram ID."}
    ид = ид_приглашения(тк)
    з = await _найти_приглашение(ид)
    сейчас = time.time()
    отказ = _отказ_приглашения(з, тг, сейчас)
    if отказ:
        return отказ
    assert з is not None
    было = з.get("pw_sent_at")
    if было and сейчас - float(было) < ПАУЗА_ПИСЬМА:
        ждать = int(math.ceil(ПАУЗА_ПИСЬМА - (сейчас - float(было))))
        return {"ok": False, "code": "too_often", "retry_after": max(1, ждать),
                "message": f"Пароль уже отправлен. Повторить можно через {max(1, ждать)} с."}
    пароль = сгенерировать_пароль()
    хэш = _хэш_пароля(пароль)
    срок = сейчас + ПАРОЛЬ_ЖИВЁТ
    тен = з["tenant"]
    # Закрепление за первым tg_id — условным UPDATE: два разных Telegram одновременно
    # открыть одну ссылку не могут даже при гонке.
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "UPDATE bot_invites SET locked_tg_id=%s, tg_username=%s, pw_hash=%s, "
                "pw_expires_at=%s, pw_attempts=0, pw_sent_at=%s WHERE id=%s AND tenant=%s "
                "AND revoked=FALSE AND used_at IS NULL AND (locked_tg_id='' OR locked_tg_id=%s) "
                "RETURNING id", (тг, str(tg_username or "")[:64], хэш, срок, сейчас, ид, тен, тг))
            if not await cur.fetchone():
                свежая = await _найти_приглашение(ид)
                return _отказ_приглашения(свежая, тг, сейчас) or {
                    "ok": False, "code": "conflict",
                    "message": "Не получилось открыть приглашение. Попробуйте ещё раз."}
    else:
        м = _МЕМ_ПРИГЛАШЕНИЯ.get(ид)
        if not м or м.get("revoked") or м.get("used_at") or м["expires_at"] < сейчас:
            return _отказ_приглашения(м, тг, сейчас) or {
                "ok": False, "code": "conflict", "message": "Приглашение больше не действует."}
        if м.get("locked_tg_id") and м["locked_tg_id"] != тг:
            return _отказ_приглашения(м, тг, сейчас) or {
                "ok": False, "code": "locked_other",
                "message": "Ссылка уже открыта в другом Telegram. Запросите новое приглашение."}
        м["locked_tg_id"], м["tg_username"] = тг, str(tg_username or "")[:64]
        м["pw_hash"], м["pw_expires_at"], м["pw_attempts"], м["pw_sent_at"] = хэш, срок, 0, сейчас
    тема, тело = письмо_пароля(з.get("display") or з.get("username"), пароль, ПАРОЛЬ_ЖИВЁТ // 60)
    ok, diag = await отпр(з["email"], тема, тело)
    if not ok:
        # Письмо не ушло — пауза не должна мешать нажать «Выслать ещё раз» сразу.
        if _есть_pg():
            from .db import _conn
            async with _conn() as conn:
                await conn.execute(
                    "UPDATE bot_invites SET pw_hash='', pw_expires_at=NULL, pw_attempts=0, "
                    "pw_sent_at=NULL WHERE id=%s AND tenant=%s", (ид, тен))
        else:
            м = _МЕМ_ПРИГЛАШЕНИЯ.get(ид)
            if м:
                м["pw_hash"], м["pw_expires_at"], м["pw_attempts"], м["pw_sent_at"] = "", None, 0, None
        return {"ok": False, "code": "mail_failed", "email_mask": _маска_почты(з["email"]),
                "diag": diag,
                "message": "Не получилось отправить письмо с паролем. Попробуйте ещё раз или "
                           "сообщите администратору."}
    return {"ok": True, "email_mask": _маска_почты(з["email"]),
            "name": з.get("display") or з.get("username") or "", "expires_min": ПАРОЛЬ_ЖИВЁТ // 60}


# ── шаг 2: пароль → привязка и токен ────────────────────────────────────────────────────────────

_ПОЛЯ_ПРИВЯЗКИ = (
    "id", "token_hash", "sub", "username", "display", "email", "tg_id", "tg_username", "level",
    "department", "scopes", "prefs", "onboarding", "created_at", "expires_at", "last_used_at",
    "revoked", "tenant")


def _привязка_из_строки(r) -> dict:
    з = dict(zip(_ПОЛЯ_ПРИВЯЗКИ, r))
    з["revoked"] = bool(з.get("revoked"))
    return з


def _области_из_строки(с) -> list[str]:
    if isinstance(с, (list, tuple)):
        return [str(x) for x in с if x]
    return [x for x in str(с or "").split(",") if x]


def _словарь_из_json(значение, умолчание: dict) -> dict:
    if isinstance(значение, dict):
        return значение
    try:
        из = json.loads(значение or "{}")
    except (TypeError, ValueError):
        из = {}
    return из if isinstance(из, dict) else dict(умолчание)


def _забыть_кэш(ид: str = "", *критерии: tuple) -> None:
    """Убрать привязки из кэша токенов: отзыв обязан действовать сразу, до рестарта."""
    for хэш, з in list(_МЕМ_ТОКЕНЫ.items()):
        if ид and з.get("id") == ид:
            _МЕМ_ТОКЕНЫ.pop(хэш, None)
            continue
        for ключ, знач in критерии:
            if з.get(ключ) == знач:
                _МЕМ_ТОКЕНЫ.pop(хэш, None)
                break


def срок_в_днях(term) -> int:
    """Срок привязки по лестнице прав (`rights.terms`): `{days: N}`, `{date: 'ГГГГ-ММ-ДД'}` или N.

    1–365 дней; «бессрочно» не принимается. Без срока — `СРОК_ПО_УМОЛЧАНИЮ`. Ошибка срока — `ValueError`:
    её проверяют ДО сверки пароля, иначе неприемлемый срок сжигал бы попытку.
    """
    if term is None or term == "" or (isinstance(term, dict) and not term):
        return СРОК_ПО_УМОЛЧАНИЮ
    from .rights.terms import TermError, parse
    try:
        до, бессрочно = parse({"term": term}, never=False)
    except TermError as ex:
        raise ValueError(ex.why) from None
    if бессрочно or not до:
        return СРОК_ПО_УМОЛЧАНИЮ
    return max(1, (date.fromisoformat(до) - date.today()).days)


def срок_привязки(запись: dict) -> dict:
    """Срок привязки в ответе: epoch, дата по Москве и сколько дней осталось."""
    эксп = float(запись.get("expires_at") or 0)
    мск = timezone(timedelta(hours=3))
    return {"expires_at": эксп, "till": datetime.fromtimestamp(эксп, мск).date().isoformat(),
            "days_left": max(0, math.ceil((эксп - time.time()) / СУТКИ))}


async def подтвердить_привязку(токен: str, tg_id, пароль: str, *, term=None) -> dict:
    """Пароль из письма → привязка `telegram_id ↔ sub` и узкий токен `abopbt_`.

    `term` — срок привязки, его называет человек; без срока — 90 дней.
    """
    дней = срок_в_днях(term)
    тк = str(токен or "").strip()
    тг = str(tg_id or "").strip()
    if not тк or not тг:
        return {"ok": False, "code": "bad_request", "message": "Нужны ссылка и Telegram ID."}
    ид = ид_приглашения(тк)
    з = await _найти_приглашение(ид)
    сейчас = time.time()
    отказ = _отказ_приглашения(з, тг, сейчас)
    if отказ:
        return отказ
    assert з is not None
    тен = з["tenant"]
    закреплён = str(з.get("locked_tg_id") or "")
    if not закреплён:
        return {"ok": False, "code": "no_password",
                "message": "Пароль ещё не высылался. Нажмите «Выслать ещё раз»."}
    if not з.get("pw_hash") or not з.get("pw_expires_at") or float(з["pw_expires_at"]) < сейчас:
        return {"ok": False, "code": "password_expired",
                "message": "Пароль истёк. Нажмите «Выслать ещё раз» — придёт новый."}
    введён = нормализовать_пароль(пароль)
    if not hmac.compare_digest(_хэш_пароля(введён), str(з["pw_hash"])):
        новые = int(з.get("pw_attempts") or 0) + 1
        if новые >= ПАРОЛЬ_ПОПЫТОК:
            if _есть_pg():
                from .db import _conn
                async with _conn() as conn:
                    await conn.execute(
                        "UPDATE bot_invites SET revoked=TRUE, pw_hash='', pw_expires_at=NULL, "
                        "pw_attempts=%s WHERE id=%s AND tenant=%s", (новые, ид, тен))
            else:
                м = _МЕМ_ПРИГЛАШЕНИЯ.get(ид)
                if м:
                    м.update({"revoked": True, "pw_hash": "", "pw_expires_at": None, "pw_attempts": новые})
            return {"ok": False, "code": "locked", "attempts_left": 0,
                    "message": "Неверный пароль. Попытки закончились — приглашение погашено, "
                               "запросите новое у администратора."}
        if _есть_pg():
            from .db import _conn
            async with _conn() as conn:
                await conn.execute(
                    "UPDATE bot_invites SET pw_attempts=%s WHERE id=%s AND tenant=%s",
                    (новые, ид, тен))
        else:
            м = _МЕМ_ПРИГЛАШЕНИЯ.get(ид)
            if м:
                м["pw_attempts"] = новые
        осталось = ПАРОЛЬ_ПОПЫТОК - новые
        return {"ok": False, "code": "wrong", "attempts_left": осталось,
                "message": f"Неверный пароль. Осталось попыток: {осталось}."}
    # Успех: привязка и одноразовый токен. Старые привязки этого человека или этого Telegram
    # в том же арендаторе гасятся — один человек = одна привязка.
    уровень = str(з.get("level") or "analyst")
    if уровень not in УРОВНИ_БОТА:
        уровень = "analyst"
    области = список_областей(уровень)
    токен_бота = ПРЕФИКС + secrets.token_urlsafe(32)
    ид_привязки = secrets.token_hex(8)
    запись = {
        "id": ид_привязки, "token_hash": _хэш(токен_бота), "sub": з["sub"],
        "username": з.get("username") or "", "display": з.get("display") or "",
        "email": з.get("email") or "", "tg_id": тг, "tg_username": str(з.get("tg_username") or ""),
        "level": уровень, "department": з.get("department") or "",
        "scopes": ",".join(области),
        "prefs": json.dumps(ПРЕФС_ПО_УМОЛЧАНИЮ, ensure_ascii=False),
        "onboarding": json.dumps(ОНБОРДИНГ_ПО_УМОЛЧАНИЮ, ensure_ascii=False),
        "created_at": сейчас, "expires_at": сейчас + дней * СУТКИ, "last_used_at": None,
        "revoked": False, "tenant": тен,
    }
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "UPDATE bot_invites SET used_at=%s, binding_id=%s, pw_hash='', pw_expires_at=NULL, "
                "pw_attempts=0 WHERE id=%s AND tenant=%s AND revoked=FALSE AND used_at IS NULL "
                "AND locked_tg_id=%s AND pw_hash=%s AND pw_expires_at >= %s AND expires_at >= %s RETURNING id",
                    (сейчас, ид_привязки, ид, тен, тг, з["pw_hash"], сейчас, сейчас))
            if not await cur.fetchone():
                return {"ok": False, "code": "conflict",
                        "message": "Приглашение уже использовано. Запросите новое у администратора."}
            await conn.execute(
                "UPDATE bot_bindings SET revoked=TRUE WHERE (sub=%s OR tg_id=%s) AND tenant=%s "
                "AND revoked=FALSE", (з["sub"], тг, тен))
            await conn.execute(
                "INSERT INTO bot_bindings(id,token_hash,sub,username,display,email,tg_id,tg_username,"
                "level,department,scopes,prefs,onboarding,created_at,expires_at,last_used_at,"
                "revoked,tenant) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,FALSE,%s)",
                (запись["id"], запись["token_hash"], запись["sub"], запись["username"],
                 запись["display"], запись["email"], запись["tg_id"], запись["tg_username"],
                 запись["level"], запись["department"], запись["scopes"], запись["prefs"],
                 запись["onboarding"], запись["created_at"], запись["expires_at"], тен))
    else:
        м = _МЕМ_ПРИГЛАШЕНИЯ.get(ид)
        if not м or м.get("revoked") or м.get("used_at"):
            return {"ok": False, "code": "conflict",
                    "message": "Приглашение уже использовано. Запросите новое у администратора."}
        м.update({"used_at": сейчас, "binding_id": ид_привязки, "pw_hash": "",
                  "pw_expires_at": None, "pw_attempts": 0})
        for ид_ст, ст in list(_МЕМ_ПРИВЯЗКИ.items()):
            if (ст["tenant"] == тен and not ст.get("revoked")
                    and (ст["sub"] == з["sub"] or ст["tg_id"] == тг)):
                ст["revoked"] = True
                _МЕМ_ПРИВЯЗКИ.pop(ид_ст, None)
        _МЕМ_ПРИВЯЗКИ[ид_привязки] = запись
    _забыть_кэш("", ("sub", з["sub"]), ("tg_id", тг))
    _МЕМ_ТОКЕНЫ[запись["token_hash"]] = запись
    return {
        "ok": True, "token": токен_бота, "binding_id": ид_привязки, "scopes": области,
        "user": {"sub": з["sub"], "username": з.get("username") or "",
                 "name": з.get("display") or з.get("username") or "",
                 "display": з.get("display") or "", "email": з.get("email") or "",
                 "level": уровень, "department": з.get("department") or "", "tenant": тен},
        "prefs": dict(ПРЕФС_ПО_УМОЛЧАНИЮ), "onboarding": json.loads(json.dumps(ОНБОРДИНГ_ПО_УМОЛЧАНИЮ)),
        "term": срок_привязки(запись),
    }


async def продлить_срок(ид: str, тен: str, term=None) -> dict | None:
    """Продлить срок действующей привязки: новый срок считается от сегодня, не дольше 365 дней.

    `None` — привязки нет; `{"ok": False, "code": "expired"}` — срок уже вышел, нужно новое
    приглашение. Продлевать можно только пока привязка жива: иначе истёкший токен оживлял бы сам себя.
    """
    дней = срок_в_днях(term)
    з = await _запись_по_id(ид, тен)
    if з is None:
        return None
    сейчас = time.time()
    if float(з.get("expires_at") or 0) < сейчас:
        return {"ok": False, "code": "expired",
                "message": "Срок привязки истёк — запросите новое приглашение у администратора."}
    запись = {**з, "expires_at": сейчас + дней * СУТКИ}
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(
                "UPDATE bot_bindings SET expires_at=%s WHERE id=%s AND tenant=%s AND revoked=FALSE",
                (запись["expires_at"], ид, тен))
        _забыть_кэш(ид)            # в кэше токенов осталась старая дата — перечитаем из базы
    elif ид in _МЕМ_ПРИВЯЗКИ:
        _МЕМ_ПРИВЯЗКИ[ид]["expires_at"] = запись["expires_at"]   # та же запись, что в кэше токенов
    return {"ok": True, "days": дней, "term": срок_привязки(запись)}


# ── проверка токена (синхронно, как у channel_tokens) ───────────────────────────────────────────

def личность_по_токену(токен: str) -> dict | None:
    """Токен `abopbt_` → личность для `deps`. `None`, если не наш, отозван или истёк."""
    if not str(токен or "").startswith(ПРЕФИКС):
        return None
    хэш = _хэш(токен)
    з = _МЕМ_ТОКЕНЫ.get(хэш)
    if з is None and _есть_pg():
        з = _из_pg(хэш)
    if not з or з.get("revoked"):
        return None
    if float(з.get("expires_at") or 0) < time.time():
        _МЕМ_ТОКЕНЫ.pop(хэш, None)
        return None
    return {
        "sub": з["sub"], "name": з.get("username") or з["sub"],
        "username": з.get("username") or "",
        "email": з.get("email") or "", "display": з.get("display") or "",
        "roles": [з.get("level") or "analyst"], "level": з.get("level") or "analyst",
        "department": з.get("department") or "", "dev": False,
        "tenant": з.get("tenant") or tenancy.ПО_УМОЛЧАНИЮ,
        # Бот: арендатор зафиксирован привязкой, переключать его нельзя; область проверяет deps.
        "bot": True, "bot_id": з.get("id") or "", "bot_tg_id": з.get("tg_id") or "",
        "bot_scopes": _области_из_строки(з.get("scopes")),
    }


def _из_pg(хэш: str) -> dict | None:
    try:
        import psycopg
    except ImportError:
        return None
    try:
        with psycopg.connect(settings.pg_dsn, connect_timeout=3) as conn:
            # Сквозная выборка по хэшу токена: токен сам определяет арендатора
            # (`tests/test_tenancy.py: СКВОЗНЫЕ`).
            cur = conn.execute(
                "SELECT id,token_hash,sub,username,display,email,tg_id,tg_username,level,department,"
                "scopes,prefs,onboarding,created_at,expires_at,last_used_at,revoked,tenant "
                "FROM bot_bindings WHERE token_hash=%s", (хэш,))
            r = cur.fetchone()
    except Exception:            # noqa: BLE001 — база недоступна: бот не пускаем, но не падаем
        return None
    if not r:
        return None
    з = _привязка_из_строки(r)
    if not з["revoked"]:
        _МЕМ_ТОКЕНЫ[хэш] = з
    return з


# ── области запроса: метод+путь → область (fail-closed) ─────────────────────────────────────────

def _правила():
    из = []
    def добавить(метод: str, шаблон: str, область: str) -> None:
        из.append((метод.upper(), re.compile("^" + шаблон + "$"), область))
    ID = r"[^/]+"
    # me: профиль, доступ, смена пароля в веб — из бота только чтение профиля/доступа и отвязка
    добавить("GET", r"/api/bot/me", "me")
    добавить("PATCH", r"/api/bot/me", "me")
    добавить("POST", r"/api/bot/me/term", "me")
    добавить("POST", r"/api/bot/unbind", "me")
    добавить("GET", r"/api/me", "me")
    добавить("GET", r"/api/me/access", "me")
    добавить("GET", r"/api/me/prefs", "me")
    добавить("GET", r"/api/me/workspace-access", "me")
    добавить("POST", r"/api/me/sessions/revoke", "me")
    добавить("GET", r"/api/families", "me")
    # notify: непрочитанные уведомления прав (аутбокс `rights_notify`, шаг 5 прав) и отметка отправки
    добавить("GET", r"/api/me/notify", "notify")
    добавить("POST", r"/api/me/notify/sent", "notify")
    # inbox: чтение ленты решений
    добавить("GET", r"/api/inbox", "inbox")
    добавить("GET", r"/api/registry/findings", "inbox")
    добавить("GET", rf"/api/registry/findings/{ID}", "inbox")
    добавить("GET", r"/api/registry/groups", "inbox")
    добавить("GET", r"/api/registry/fix-methods", "inbox")
    добавить("GET", r"/api/hitl/queue", "inbox")
    добавить("GET", rf"/api/hitl/{ID}", "inbox")
    # решения по находкам и HITL
    добавить("POST", rf"/api/registry/findings/{ID}/decide", "findings_decide")
    добавить("POST", rf"/api/registry/findings/{ID}/verify", "findings_decide")
    добавить("POST", r"/api/registry/findings/decide-batch", "findings_decide")
    добавить("POST", rf"/api/hitl/{ID}/approve", "hitl_approve")
    # прогоны
    добавить("GET", r"/api/runs", "runs")
    добавить("GET", r"/api/runs/search", "runs")
    добавить("GET", r"/api/runs/queue", "runs")
    добавить("GET", rf"/api/runs/{ID}", "runs")
    добавить("GET", rf"/api/runs/{ID}/explain", "runs")
    добавить("GET", rf"/api/runs/{ID}/findings", "runs")
    добавить("GET", rf"/api/runs/jobs/{ID}", "runs")
    добавить("GET", rf"/api/runs/jobs/{ID}/explain", "runs")
    добавить("GET", rf"/api/runs/groups/{ID}/summary", "runs")
    добавить("POST", rf"/api/runs/jobs/{ID}/cancel", "runs")
    добавить("POST", rf"/api/runs/jobs/{ID}/retry-step", "runs")
    # отчёты и артефакты
    добавить("GET", rf"/api/runs/{ID}/report", "reports")
    добавить("GET", r"/api/artifacts", "reports")
    добавить("GET", rf"/api/artifacts/{ID}", "reports")
    # права: свои и заявки
    добавить("GET", r"/api/rights/me", "rights_request")
    добавить("GET", r"/api/rights/catalog", "rights_request")
    добавить("GET", r"/api/rights/subjects", "rights_request")
    добавить("GET", rf"/api/rights/subjects/{ID}/{ID}", "rights_request")
    добавить("GET", r"/api/rights/requests", "rights_request")
    добавить("POST", r"/api/rights/requests", "rights_request")
    добавить("POST", rf"/api/rights/requests/{ID}/cancel", "rights_request")
    добавить("POST", rf"/api/rights/requests/{ID}/decide", "rights_decide")
    # админка пользователей
    добавить("GET", r"/api/admin/users", "admin_users")
    добавить("POST", r"/api/admin/users", "admin_users")
    добавить("PATCH", rf"/api/admin/users/{ID}", "admin_users")
    добавить("POST", rf"/api/admin/users/{ID}/password", "admin_users")
    добавить("POST", rf"/api/admin/users/{ID}/logout", "admin_users")
    добавить("GET", r"/api/admin/staff", "admin_users")
    добавить("GET", r"/api/admin/workspaces", "admin_users")
    добавить("POST", r"/api/admin/workspaces", "admin_users")
    добавить("DELETE", rf"/api/admin/workspaces/{ID}", "admin_users")
    # пространства (воркспейсы Coder по роли)
    добавить("GET", r"/api/me/space", "me")
    добавить("POST", r"/api/admin/spaces", "admin_users")
    # приглашения в бота
    добавить("GET", r"/api/bot/invites", "admin_invites")
    добавить("POST", r"/api/bot/invites", "admin_invites")
    добавить("POST", rf"/api/bot/invites/{ID}/revoke", "admin_invites")
    return из


_ПРАВИЛА = _правила()


def область_запроса(метод: str, путь: str) -> str | None:
    """Область токена для метода и пути. Не описано — None (fail-closed: 403 в deps)."""
    м = str(метод or "").upper()
    п = str(путь or "")
    if len(п) > 1:
        п = п.rstrip("/")
    for м_прав, шаблон, область in _ПРАВИЛА:
        if м == м_прав and шаблон.match(п):
            return область
    return None


# ── настройки (подписки, онбординг) и отметка обращения ─────────────────────────────────────────

async def _запись_по_id(ид: str, тен: str) -> dict | None:
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT id,token_hash,sub,username,display,email,tg_id,tg_username,level,department,"
                "scopes,prefs,onboarding,created_at,expires_at,last_used_at,revoked,tenant "
                "FROM bot_bindings WHERE id=%s AND tenant=%s AND revoked=FALSE", (ид, тен))
            строка = await cur.fetchone()
        return _привязка_из_строки(строка) if строка else None
    з = _МЕМ_ПРИВЯЗКИ.get(ид)
    if з and not з.get("revoked") and з.get("tenant") == тен:
        return dict(з)
    return None


async def настройки(ид: str, тен: str) -> dict | None:
    з = await _запись_по_id(ид, тен)
    if з is None:
        return None
    return {"prefs": _словарь_из_json(з.get("prefs"), ПРЕФС_ПО_УМОЛЧАНИЮ),
            "onboarding": _словарь_из_json(з.get("onboarding"), ОНБОРДИНГ_ПО_УМОЛЧАНИЮ),
            "term": срок_привязки(з)}


def _слить_prefs(старые: dict, патч: dict) -> dict:
    if not isinstance(патч, dict):
        raise ValueError("prefs: ждём объект")
    из = {**ПРЕФС_ПО_УМОЛЧАНИЮ, **dict(старые or {})}
    if "mode" in патч:
        м = str(патч.get("mode") or "")
        if м not in РЕЖИМЫ_УВЕДОМЛЕНИЙ:
            raise ValueError("prefs.mode: all | decisions | off")
        из["mode"] = м
    for к in ФЛАГИ_УВЕДОМЛЕНИЙ:
        if к in патч:
            из[к] = bool(патч[к])
    for к in ("quiet_from", "quiet_to"):
        if к in патч:
            в = str(патч.get(к) or "").strip()
            if в and not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", в):
                raise ValueError(f"prefs.{к}: ждём ЧЧ:ММ или пусто")
            из[к] = в
    if "tz" in патч:
        в = str(патч.get("tz") or "").strip()
        if len(в) > 64:
            raise ValueError("prefs.tz: до 64 знаков")
        из["tz"] = в or "Europe/Moscow"
    return из


def _слить_onboarding(старое: dict, патч: dict) -> dict:
    if not isinstance(патч, dict):
        raise ValueError("onboarding: ждём объект")
    из = {**ОНБОРДИНГ_ПО_УМОЛЧАНИЮ, **dict(старое or {})}
    шаги = dict(ОНБОРДИНГ_ПО_УМОЛЧАНИЮ["steps"])
    шаги.update({к: bool(в) for к, в in (dict(из.get("steps") or {})).items() if к in шаги})
    if "steps" in патч:
        if not isinstance(патч["steps"], dict):
            raise ValueError("onboarding.steps: ждём объект")
        for к in ("password", "totp", "notify"):
            if к in патч["steps"]:
                шаги[к] = bool(патч["steps"][к])
    for к in ("done", "reminded"):
        if к in патч:
            из[к] = bool(патч[к])
    из["steps"] = шаги
    return из


async def обновить_настройки(ид: str, тен: str, тело: dict) -> dict | None:
    з = await _запись_по_id(ид, тен)
    if з is None:
        return None
    старые_prefs = _словарь_из_json(з.get("prefs"), ПРЕФС_ПО_УМОЛЧАНИЮ)
    старое_onb = _словарь_из_json(з.get("onboarding"), ОНБОРДИНГ_ПО_УМОЛЧАНИЮ)
    т = тело or {}
    новые_prefs = (_слить_prefs(старые_prefs, т["prefs"]) if "prefs" in т else старые_prefs)
    новое_onb = (_слить_onboarding(старое_onb, т["onboarding"]) if "onboarding" in т else старое_onb)
    р_prefs = json.dumps(новые_prefs, ensure_ascii=False)
    р_onb = json.dumps(новое_onb, ensure_ascii=False)
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(
                "UPDATE bot_bindings SET prefs=%s, onboarding=%s WHERE id=%s AND tenant=%s",
                (р_prefs, р_onb, ид, тен))
    else:
        м = _МЕМ_ПРИВЯЗКИ.get(ид)
        if м:
            м["prefs"], м["onboarding"] = р_prefs, р_onb
    for к in _МЕМ_ТОКЕНЫ.values():
        if к.get("id") == ид:
            к["prefs"], к["onboarding"] = р_prefs, р_onb
    return {"prefs": новые_prefs, "onboarding": новое_onb}


async def отметить_обращение(ид: str, тен: str = "") -> None:
    """Когда привязкой пользовались последний раз. Срок привязки фиксированный — обращение его
    НЕ продлевает (продление — `продлить_срок`, по слову человека).
    Не чаще раза в минуту на привязку и никогда не роняет запрос."""
    сейчас = time.time()
    if сейчас - _ПОСЛЕДНЕЕ_ОБРАЩЕНИЕ.get(ид, 0.0) < 60:
        return
    _ПОСЛЕДНЕЕ_ОБРАЩЕНИЕ[ид] = сейчас
    тен = тен or tenancy.текущий()
    if _есть_pg():
        try:
            from .db import _conn
            async with _conn() as conn:
                await conn.execute(
                    "UPDATE bot_bindings SET last_used_at=%s "
                    "WHERE id=%s AND tenant=%s AND revoked=FALSE",
                    (сейчас, ид, тен))
        except Exception:            # noqa: BLE001 — отметка не повод ронять запрос
            return
    else:
        з = _МЕМ_ПРИВЯЗКИ.get(ид)
        if з and not з.get("revoked") and з.get("tenant") == тен:
            з["last_used_at"] = сейчас


# ── отзыв, отвязка, список ──────────────────────────────────────────────────────────────────────

async def отвязать(ид: str, тен: str) -> bool:
    """Погасить привязку (самообслуживание `/unbind` или админ). Токен перестаёт действовать сразу."""
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "UPDATE bot_bindings SET revoked=TRUE WHERE id=%s AND tenant=%s AND revoked=FALSE "
                "RETURNING token_hash", (ид, тен))
            строка = await cur.fetchone()
        if not строка:
            return False
        _МЕМ_ТОКЕНЫ.pop(строка[0], None)
        _забыть_кэш(ид)
        return True
    з = _МЕМ_ПРИВЯЗКИ.get(ид)
    if not з or з.get("revoked") or з.get("tenant") != тен:
        return False
    з["revoked"] = True
    _МЕМ_ПРИВЯЗКИ.pop(ид, None)
    _забыть_кэш(ид)
    return True


async def отозвать(ид: str, тен: str) -> bool:
    """Отозвать приглашение (и его привязку, если уже привязано)."""
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "UPDATE bot_invites SET revoked=TRUE, pw_hash='', pw_expires_at=NULL "
                "WHERE id=%s AND tenant=%s RETURNING binding_id", (ид, тен))
            строка = await cur.fetchone()
        if not строка:
            return False
        if строка[0]:
            await отвязать(строка[0], тен)
        return True
    з = _МЕМ_ПРИГЛАШЕНИЯ.get(ид)
    if not з or з.get("tenant") != тен:
        return False
    з["revoked"] = True
    з["pw_hash"], з["pw_expires_at"] = "", None
    if з.get("binding_id"):
        await отвязать(з["binding_id"], тен)
    return True


async def погасить_привязки(sub: str, тен: str) -> int:
    """Смена роли/отдела или блокировка человека гасит его бот-привязки и приглашения — как сессии."""
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "UPDATE bot_bindings SET revoked=TRUE WHERE sub=%s AND tenant=%s AND revoked=FALSE "
                "RETURNING id", (sub, тен))
            строки = await cur.fetchall()
            await conn.execute(
                "UPDATE bot_invites SET revoked=TRUE, pw_hash='', pw_expires_at=NULL "
                "WHERE sub=%s AND tenant=%s AND used_at IS NULL AND revoked=FALSE", (sub, тен))
        for (ид,) in строки:
            _забыть_кэш(ид)
        _забыть_кэш("", ("sub", sub))
        return len(строки)
    было = 0
    for ид, з in list(_МЕМ_ПРИВЯЗКИ.items()):
        if з.get("sub") == sub and з.get("tenant") == тен and not з.get("revoked"):
            з["revoked"] = True
            _МЕМ_ПРИВЯЗКИ.pop(ид, None)
            было += 1
    for з in _МЕМ_ПРИГЛАШЕНИЯ.values():
        if (з.get("sub") == sub and з.get("tenant") == тен
                and з.get("used_at") is None and not з.get("revoked")):
            з["revoked"] = True
    _забыть_кэш("", ("sub", sub))
    return было


def _статус_приглашения(з: dict, сейчас: float) -> str:
    if з.get("revoked"):
        return "отозвано"
    if з.get("used_at"):
        return "привязано"
    if float(з.get("expires_at") or 0) < сейчас:
        return "истекло"
    if з.get("locked_tg_id"):
        return "открыто"
    return "ждёт открытия"


async def список(тен: str) -> dict:
    """Приглашения и действующие привязки арендатора для админ-карточки бота."""
    сейчас = time.time()
    if _есть_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT id,sub,username,display,email,level,department,created_by,created_at,"
                "expires_at,used_at,revoked,locked_tg_id,tg_username,pw_hash,pw_expires_at,"
                "pw_attempts,pw_sent_at,binding_id,tenant "
                "FROM bot_invites WHERE tenant=%s ORDER BY created_at DESC LIMIT 200", (тен,))
            приг = [_приглашение_из_строки(r) for r in await cur.fetchall()]
            cur = await conn.execute(
                "SELECT id,token_hash,sub,username,display,email,tg_id,tg_username,level,department,"
                "scopes,prefs,onboarding,created_at,expires_at,last_used_at,revoked,tenant "
                "FROM bot_bindings WHERE tenant=%s AND revoked=FALSE "
                "ORDER BY created_at DESC LIMIT 200", (тен,))
            прив = [_привязка_из_строки(r) for r in await cur.fetchall()]
    else:
        приг = [dict(з) for з in _МЕМ_ПРИГЛАШЕНИЯ.values() if з.get("tenant") == тен]
        приг.sort(key=lambda з: -float(з.get("created_at") or 0))
        прив = [dict(з) for з in _МЕМ_ПРИВЯЗКИ.values()
                if з.get("tenant") == тен and not з.get("revoked")]
        прив.sort(key=lambda з: -float(з.get("created_at") or 0))
    return {
        "приглашения": [{
            "id": з["id"], "sub": з["sub"], "username": з.get("username") or "",
            "имя": з.get("display") or з.get("username") or "", "email": з.get("email") or "",
            "уровень": з.get("level") or "analyst", "отдел": з.get("department") or "",
            "статус": _статус_приглашения(з, сейчас),
            "создано": з.get("created_at"), "истекает": з.get("expires_at"),
            "открыто": з.get("pw_sent_at"), "used_at": з.get("used_at"),
            "tg_id": з.get("locked_tg_id") or "", "tg_username": з.get("tg_username") or "",
            "binding_id": з.get("binding_id") or "", "кем": з.get("created_by") or "",
        } for з in приг],
        "привязки": [{
            "id": з["id"], "sub": з["sub"], "username": з.get("username") or "",
            "имя": з.get("display") or з.get("username") or "", "email": з.get("email") or "",
            "tg_id": з.get("tg_id") or "", "tg_username": з.get("tg_username") or "",
            "уровень": з.get("level") or "analyst", "отдел": з.get("department") or "",
            "создано": з.get("created_at"), "последнее": з.get("last_used_at"),
            "истекает": з.get("expires_at"),
        } for з in прив],
    }

# -*- coding: utf-8 -*-
"""ТГ-бот онбординга ABOP: заявка → код на почту → апрув админом → доступы.

Первая версия (по слову владельца: «чисто для подтверждения входа — заявка на
регистрацию от пользователя»):

  1. /start от незнакомого — заявка: ФИО → рабочая почта → телефон → отдел
     (можно /skip). Почта подтверждается одноразовым кодом (6 цифр) — письмо
     через релей server-1 в платформенном оформлении.
  2. Админ (telegram-id из env ABOP_BOT_ADMINS) видит очередь /pend и выдаёт
     доступы /grant <id> <роль> [отдел] — бот зовёт POST /api/admin/users:
     платформа создаёт юзера в Keycloak и ГЕНЕРИРУЕТ пароль (возвращает один раз).
  3. Пароль уходит заявителю в личку + письмом на подтверждённую почту
     («смените в профиле»). Пароль в логи не пишется.

Секреты — OpenBao (контракт secrets.py: один секрет = одна строка):
  bot/telegram-token   токен BotFather
  bot/onboarding-pass  пароль сервисной учётки bot.onboarding (realm abop, admin)

Сервисная учётка нужна, потому что заведение людей — админ-ручка платформы;
бот сознительно умеет только три вызова (login, users, families) — широкий
admin не расширяется кодом бота.
"""
from __future__ import annotations

import json
import os
import re
import secrets as _rnd
import sqlite3
import time

import httpx
import urllib.parse

ABOP = os.getenv("ABOP_URL", "http://127.0.0.1:8091")
BOT_TOKEN = os.getenv("ABOP_BOT_TOKEN", "")
BOT_PASS = os.getenv("ABOP_BOT_PASS", "")
ADMINS = {x.strip() for x in os.getenv("ABOP_BOT_ADMINS", "").split(",") if x.strip()}
DB = os.getenv("ABOP_BOT_DB", "/data/bot.db")
ROLES = ("analyst", "manager", "support", "admin")
TG_API = "https://api.telegram.org/bot"

# ── платформа: сервисная учётка → Bearer; 401 перезаходит (пароль из Bao) ─────────────────────
class Платформа:
    def __init__(self) -> None:
        self.bearer = ""
        self._ttl = 0.0

    def _логин(self) -> None:
        r = httpx.post(ABOP + "/api/auth/login",
                       json={"username": "bot.onboarding", "password": BOT_PASS},
                       timeout=30)
        r.raise_for_status()
        tok = r.json()
        self.bearer = "Bearer " + tok["access_token"]
        self._ttl = time.time() + int(tok.get("expires_in") or 300) - 30

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        if not self.bearer or time.time() > self._ttl:
            self._логин()
        r = httpx.request(method, ABOP + path, json=body,
                          headers={"Authorization": self.bearer}, timeout=60)
        if r.status_code == 401:                        # сессия ботa умерла — один раз заново
            self.bearer = ""
            self._логин()
            r = httpx.request(method, ABOP + path, json=body,
                              headers={"Authorization": self.bearer}, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"платформа {r.status_code}: {str(r.text)[:200]}")
        return r.json()

    def отделы(self) -> list[str]:
        fam = self.call("GET", "/api/families") or {}
        return [str(x) for x in (fam.get("families") or []) if str(x)]


ПЛАТФОРМА = Платформа()


# ── письма: через платформу (POST /api/admin/mail/send) ───────────────────────────────────────
# Оформление и DKIM живут на проде (server/mail.py + ops/mailrelay) — бот передаёт только
# получателя, тему и внутренний HTML. Так почта одна на все каналы: веб, бот, будущие сервисы.
def письмо(кому: str, тема: str, тело_html: str) -> None:
    ПЛАТФОРМА.call("POST", "/api/admin/mail/send",
                   {"to": кому, "subject": тема, "body_html": тело_html})


def код_письмо(почта: str, код: str) -> None:
    письмо(почта, "ABOP: код подтверждения",
           f"<h3 style='margin:0 0 12px;color:#17142b'>Подтверждение почты</h3>"
           f"<p>Кто-то подал заявку на доступ ABOP с этой почтой. Если это вы — "
           f"введите в боте код:</p>"
           f"<p style='font-size:22px;font-weight:700;letter-spacing:.2em'>{код}</p>"
           f"<p>Код действует 30 минут. Если это не вы — просто игнорируйте письмо.</p>")


def доступ_письмо(почта: str, логин: str, отдел: str) -> None:
    письмо(почта, "ABOP: доступ заведён",
           f"<h3 style='margin:0 0 12px;color:#17142b'>Доступ заведён</h3>"
           f"<p>Учётная запись ABOP готова.</p>"
           f"<p>Логин: <b>{логин}</b></p>"
           f"<p>Пароль пришёл вам в Telegram (личным сообщением от бота) — "
           f"смените его в личном кабинете при первом входе.</p>"
           f"<p>Вход: веб-платформа ABOP или приложение ABOP Desktop "
           f"(вход — та же почта и пароль){' · отдел: ' + отдел if отдел else ''}.</p>")


# ── заявки: SQLite в volume — переживает рестарт контейнера ────────────────────────────────────
def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB)
    con.execute("""CREATE TABLE IF NOT EXISTS requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tg_id TEXT NOT NULL, tg_user TEXT NOT NULL DEFAULT '',
        fio TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '',
        phone TEXT NOT NULL DEFAULT '', dept TEXT NOT NULL DEFAULT '',
        code TEXT NOT NULL DEFAULT '', code_ok INT NOT NULL DEFAULT 0,
        state TEXT NOT NULL DEFAULT 'fio',
        created REAL NOT NULL)""")
    con.commit()
    return con


def заявка_по(tg_id: str) -> dict | None:
    with db() as con:
        row = con.execute("SELECT * FROM requests WHERE tg_id=? ORDER BY id DESC LIMIT 1",
                          (tg_id,)).fetchone()
    cols = ("id", "tg_id", "tg_user", "fio", "email", "phone", "dept", "code", "code_ok",
            "state", "created")
    return dict(zip(cols, row)) if row else None


def поле(з: dict, **kv) -> None:
    з.update(kv)
    with db() as con:
        for k, v in kv.items():
            con.execute(f"UPDATE requests SET {k}=? WHERE id=?", (v, з["id"]))


def создать_заявку(tg_id: str, tg_user: str) -> dict:
    with db() as con:
        con.execute("INSERT INTO requests (tg_id, tg_user, created) VALUES (?,?,?)",
                    (tg_id, tg_user, time.time()))
    return заявка_по(tg_id)


КОД_ЖИВ_С = 30 * 60


def код_жив(з: dict) -> bool:
    return bool(з["code"]) and (з["created"] + КОД_ЖИВ_С) > time.time()


# ── Telegram: длинный опрос ────────────────────────────────────────────────────────────────────
_token = ""


def tg(method: str, **kw) -> dict:
    r = httpx.post(f"{TG_API}{_token}/{method}", json=kw, timeout=70)
    if r.status_code != 200:
        print("[bot] tg", method, r.status_code, r.text[:200], flush=True)
        return {}
    return r.json()


def say(chat: str, текст: str, **kb) -> None:
    tg("sendMessage", chat_id=chat, text=текст, parse_mode="HTML", **kb)


ЭМАЙЛ = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")


def админ(chat_id: str) -> bool:
    return str(chat_id) in ADMINS


def обработать(msg: dict) -> None:
    chat = str((msg.get("chat") or {}).get("id") or "")
    if not chat:
        return
    текст = str(msg.get("text") or "").strip()
    user = (msg.get("from") or {})
    tid = str(user.get("id") or "")

    if текст.startswith("/start"):
        if админ(chat):
            say(chat, "Вы админ онбординга. /pend — очередь заявок, /grant <id> <роль> [отдел] "
                      f"— выдать доступы. Роли: {', '.join(ROLES)}.")
            return
        з = создать_заявку(tid, str(user.get("username") or ""))
        say(chat, "Заявка на доступ ABOP.\n\n<b>1/4</b> — укажите ФИО (полностью).")
        return

    # Админ-команды — ДО поиска своей заявки: админ управляет чужими заявками, своей у него
    # может не быть (и это нормально), раньше /pend без заявки отвечал «Начните с /start».
    if админ(chat) and текст.startswith("/pend"):
        with db() as con:
            rows = con.execute("SELECT * FROM requests WHERE code_ok=1 ORDER BY id DESC LIMIT 20").fetchall()
        if not rows:
            say(chat, "Подтверждённых заявок нет.")
            return
        say(chat, "\n\n".join(
            f"#{r[0]} · {r[3]} · {r[4]} · тел. {r[5] or '—'} · отдел: {r[6] or '—'}" for r in rows)
            + "\n\nВыдать: /grant <id> <роль> [отдел]")
        return

    if админ(chat) and текст.startswith("/grant"):
        try:
            _, ид, роль, *отдел = текст.split()
            if роль not in ROLES:
                raise ValueError
            with db() as con:
                row = con.execute("SELECT * FROM requests WHERE id=?", (int(ид),)).fetchone()
            if not row:
                raise LookupError
            з2 = dict(zip(("id", "tg_id", "tg_user", "fio", "email", "phone", "dept", "code",
                           "code_ok", "state", "created"), row))
        except (ValueError, LookupError):
            say(chat, f"Формат: /grant <id> <роль> [отдел]. Роли: {', '.join(ROLES)}.")
            return
        фио = str(з2["fio"] or "").split()
        тело = {"username": з2["email"], "email": з2["email"], "role": роль,
                "firstName": фио[0] if фио else "", "lastName": " ".join(фио[1:]) or "",
                "department": " ".join(отдел) or з2["dept"] or "",
                "attributes": {"phoneNumber": [з2["phone"]]} if з2["phone"] else None}
        тело = {k: v for k, v in тело.items() if v not in (None, "")}
        try:
            отв = ПЛАТФОРМА.call("POST", "/api/admin/users", тело)
        except Exception as ex:  # noqa: BLE001 — платформа скажет словами
            say(chat, f"Платформа отказала: {str(ex)[:300]}")
            return
        пароль = str(отв.get("password") or "")
        say(з2["tg_id"], f"Доступ заведён ✅\n\nЛогин: <b>{з2['email']}</b>\n"
                         f"Пароль: <code>{пароль}</code>\n\n"
                         "Смените пароль в личном кабинете (раздел «Доступ»). "
                         "Вход — веб-платформа ABOP или ABOP Desktop.")
        say(chat, f"#{з2['id']} заведён: {з2['email']} · {роль}. Пароль отправлен в личку.")
        try:
            доступ_письмо(з2["email"], з2["email"], тело.get("department") or "")
        except Exception as ex:  # noqa: BLE001 — письмо — не повод откатывать заведение
            say(chat, f"(письмо не ушло: {type(ex).__name__})")
        with db() as con:
            con.execute("DELETE FROM requests WHERE id=?", (з2["id"],))
        return

    з = заявка_по(tid)
    if not з:
        say(chat, "Начните с /start — подать заявку на доступ ABOP.")
        return

    if текст == "/cancel":
        поле(з, state="fio", code_ok=0)
        say(chat, "Заявка сброшена. Начните заново с /start.")
        return

    # машина состояний заявки: fio → email → код → phone → dept → готово
    if з["state"] == "fio":
        if len(текст) < 3 or " " not in текст:
            say(chat, "ФИО — полностью, через пробел (минимум имя и фамилия).")
            return
        поле(з, fio=текст[:80], state="email")
        say(chat, "<b>2/4</b> — рабочая почта (на неё придёт код подтверждения и доступы).")
        return
    if з["state"] == "email":
        if not ЭМАЙЛ.match(текст):
            say(chat, "Это не похоже на почту — попробуйте ещё раз (или /cancel).")
            return
        код = "".join(_rnd.choice("0123456789") for _ in range(6))
        try:
            код_письмо(текст, код)
        except Exception as ex:  # noqa: BLE001
            say(chat, f"Письмо не ушло ({type(ex).__name__}) — попробуйте позже или /cancel.")
            return
        поле(з, email=текст[:120], code=код, code_ok=0, state="code",
             created=time.time())
        say(chat, "Код подтверждения отправлен на почту. Введите его здесь "
                  "(действует 30 минут).")
        return
    if з["state"] == "code":
        if текст != з["code"] or not код_жив(з):
            say(chat, "Код не совпал или истёк. Запросить новый — /start заново "
                      "или /cancel.")
            return
        поле(з, code_ok=1, state="phone")
        say(chat, "Почта подтверждена ✅\n<b>3/4</b> — рабочий телефон "
                  "(для связи; /skip — пропустить).")
        return
    if з["state"] == "phone":
        if текст != "/skip":
            поле(з, phone=re.sub(r"[^\d+]", "", текст)[:20])
        поле(з, state="dept")
        try:
            отделы = ПЛАТФОРМА.отделы()
            подпись = ("\n\nОтделы платформы: " + ", ".join(отделы[:12])) if отделы else ""
        except Exception:  # noqa: BLE001 — офлайн не мешает заявке
            подпись = ""
        say(chat, "<b>4/4</b> — ваш отдел (словом; /skip — без отдела)." + подпись)
        return
    if з["state"] == "dept":
        if текст != "/skip":
            поле(з, dept=текст[:60])
        поле(з, state="done")
        say(chat, "Заявка подана и ждёт подтверждения администратора. "
                  "Как только доступы заведут — пароль придёт сюда и на почту.")
        return
    say(chat, "Заявка уже подана — ждём администратора. Новая заявка: /start.")


def main() -> None:
    global _token
    _token = BOT_TOKEN
    assert _token and BOT_PASS, "нужны ABOP_BOT_TOKEN и ABOP_BOT_PASS (env-файл)"
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    db()                                   # схема создаётся при старте
    print(f"[bot] старт: админы={len(ADMINS)}, платформа={ABOP}", flush=True)
    offset = 0
    while True:
        try:
            r = httpx.get(f"{TG_API}{_token}/getUpdates",
                          params={"timeout": 60, "offset": offset}, timeout=70)
            for upd in (r.json().get("result") or []):
                offset = upd["update_id"] + 1
                if upd.get("message"):
                    обработать(upd["message"])
        except Exception as ex:  # noqa: BLE001 — долгий опрос живёт дальше любой ошибки
            print("[bot] цикл:", type(ex).__name__, str(ex)[:120], flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()

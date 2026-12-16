# -*- coding: utf-8 -*-
"""ТГ-бот онбординга ABOP: заявка → код на почту → апрув админом → доступы.

v2 — кнопочный интерфейс: шаги заявки с inline-кнопками (пропустить/отменить/
выслать код заново), ввод полей через force-reply («ответьте на сообщение» —
ближайший аналог модального поля в Telegram), перед отправкой — карточка-сводка
с кнопками «изменить поле»; у админа — панель: очередь карточками, выдача роли
и отклонение кнопками прямо на заявке. Текстовые /pend и /grant остаются
запасным каналом.

Архитектура: бот на пилоте (прод не видит api.telegram.org), письма — только
через платформу POST /api/admin/mail/send (DKIM и оформление там же), секреты —
env-файл, собранный из Bao прода. Сервисная учётка bot.onboarding (realm abop,
admin): код бота умеет только login/users/families/mail/send, шире не
расширяется.
"""
from __future__ import annotations

import html
import os
import re
import secrets as _rnd
import sqlite3
import time

import httpx

ABOP = os.getenv("ABOP_URL", "http://127.0.0.1:8091")
BOT_TOKEN = os.getenv("ABOP_BOT_TOKEN", "")
BOT_PASS = os.getenv("ABOP_BOT_PASS", "")
ADMINS = {x.strip() for x in os.getenv("ABOP_BOT_ADMINS", "").split(",") if x.strip()}
DB = os.getenv("ABOP_BOT_DB", "/data/bot.db")
ROLES = ("analyst", "manager", "support", "admin")
РОЛЬ_ЭМОДЗИ = {"analyst": "🔍", "manager": "🧭", "support": "🛠", "admin": "👑"}
TG_API = "https://api.telegram.org/bot"


# ── платформа: сервисная учётка → Bearer; 401 перезаходит ─────────────────────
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
        if r.status_code == 401:                        # сессия бота умерла — один раз заново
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


# ── письма: через платформу (POST /api/admin/mail/send) ───────────────────────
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


# ── заявки: SQLite в volume — переживает рестарт контейнера ────────────────────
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


# ── Telegram: длинный опрос ────────────────────────────────────────────────────
_token = ""


def tg(method: str, **kw) -> dict:
    # Telegram-контракт: None-параметры (reply_markup без клавиатуры, text без
    # ответа) уходят как null → 400 «object expected as reply markup». Выкидываем.
    kw = {k: v for k, v in kw.items() if v is not None}
    r = httpx.post(f"{TG_API}{_token}/{method}", json=kw, timeout=70)
    if r.status_code != 200:
        print("[bot] tg", method, r.status_code, r.text[:200], flush=True)
        return {}
    return r.json()


def esc(s: str) -> str:
    return html.escape(str(s or ""))


def kb(*строки: list[tuple[str, str]]) -> dict:
    """inline-клавиатура: kb([("текст","data"),…], [("текст","data"),…]) — по строке кнопок."""
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in строка]
                                for строка in строки]}


def force() -> dict:
    """«Модальное поле» Telegram: кнопка Ответить под сообщением-подсказкой."""
    return {"force_reply": True}


def say(chat: str, текст: str, разметка: dict | None = None) -> None:
    tg("sendMessage", chat_id=chat, text=текст, parse_mode="HTML",
       reply_markup=разметка)


def answer(cb_id, текст: str = "") -> None:
    tg("answerCallbackQuery", callback_query_id=cb_id, text=текст[:190])


ЭМАЙЛ = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")


def админ(chat_id: str) -> bool:
    return str(chat_id) in ADMINS


ОТМЕНА = ("❌ Отменить", "cancel")


# ── тексты шагов заявки (state → сообщение) ────────────────────────────────────
def спросить_fio(chat: str) -> None:
    say(chat, "<b>Заявка 1/4 · 👤 ФИО</b>\n\n"
              "Введите полностью — имя и фамилию (можно с отчеством): "
              "так вас увидит администратор.", force())


def спросить_email(chat: str) -> None:
    say(chat, "<b>2/4 · 📧 рабочая почта</b>\n\n"
              "На неё придёт код подтверждения и доступы.", force())


def спросить_code(chat: str, email: str) -> None:
    say(chat, f"<b>📧 код подтверждения</b>\n\n"
              f"Код из 6 цифр отправлен на <b>{esc(email)}</b>. "
              f"Введите его здесь — действует 30 минут.",
        kb([("🔁 Выслать код заново", "resend")], [ОТМЕНА]))


def спросить_phone(chat: str) -> None:
    say(chat, "<b>3/4 · 📱 рабочий телефон</b>\n\n"
              "Для связи при заведении — можно пропустить.",
        kb([("⏭ Пропустить", "skip")], [ОТМЕНА]))


def спросить_dept(chat: str) -> None:
    кнопки: list[list[tuple[str, str]]] = []
    try:
        отделы = ПЛАТФОРМА.отделы()
    except Exception:  # noqa: BLE001 — офлайн не мешает заявке
        отделы = []
    строка: list[tuple[str, str]] = []
    for отл in отделы[:12]:                       # 2 колонки, чтобы не расползалась
        строка.append((esc(отл), "d:" + отл))
        if len(строка) == 2:
            кнопки.append(строка)
            строка = []
    if строка:
        кнопки.append(строка)
    подпись = ("\n\nОтделы платформы — кнопками (или своим словом):"
               if отделы else "\n\nНапишите ваш отдел словом:")
    say(chat, "<b>4/4 · 🏢 ваш отдел</b>" + подпись,
        kb(*кнопки, [("⏭ Без отдела", "skip")], [ОТМЕНА]))


def карточка_заявки(з: dict) -> tuple[str, dict]:
    """Сводка перед отправкой: поля + ✅ отправить + ✏️ изменить."""
    тел = з["phone"] or "<i>не указан</i>"
    отл = esc(з["dept"]) or "<i>без отдела</i>"
    текст = ("<b>Проверьте заявку</b>\n\n"
             f"👤 ФИО: <b>{esc(з['fio'])}</b>\n"
             f"📧 Почта: <b>{esc(з['email'])}</b> ✅ подтверждена\n"
             f"📱 Телефон: {esc(тел) if з['phone'] else тел}\n"
             f"🏢 Отдел: {отл}\n\n"
             "Отправьте заявку — администратор заведёт доступ. "
             "Пароль придёт в этот чат и на почту.")
    return текст, kb(
        [("✅ Отправить заявку", "submit")],
        [ОТМЕНА],
        [("✏️ ФИО", "edit:fio"), ("✏️ почту", "edit:email")],
        [("✏️ телефон", "edit:phone"), ("✏️ отдел", "edit:dept")])


def спросить_шаг(з: dict, chat: str) -> None:
    """Спрашивает текущий шаг заявки (после «продолжить» или «изменить»)."""
    ст = з["state"].removeprefix("edit_") if з["state"].startswith("edit_") else з["state"]
    if ст == "fio":
        спросить_fio(chat)
    elif ст == "email":
        спросить_email(chat)
    elif ст == "code":
        спросить_code(chat, з["email"])
    elif ст == "phone":
        спросить_phone(chat)
    elif ст == "dept":
        спросить_dept(chat)
    elif з["state"] == "confirm":
        т, разметка = карточка_заявки(з)
        say(chat, т, разметка)


# ── сообщения юзера: машина состояний заявки ─────────────────────────────────
def обработать(msg: dict) -> None:
    chat = str((msg.get("chat") or {}).get("id") or "")
    if not chat:
        return
    текст = str(msg.get("text") or "").strip()
    user = (msg.get("from") or {})
    tid = str(user.get("id") or "")

    if текст.startswith("/start"):
        if админ(chat):
            say(chat, "<b>ABOP · панель онбординга</b>\n\n"
                      "Вы администратор: очередь подтверждённых заявок и выдача прав — "
                      "кнопками на карточке заявки. Запасной канал — текстом "
                      "<code>/pend</code> и <code>/grant &lt;id&gt; &lt;роль&gt; [отдел]</code>.",
                kb([("📋 Очередь заявок", "queue")]))
            return
        say(chat, "<b>ABOP · доступ к платформе</b>\n\n"
                  "Платформа инженерных агентов: агенты, отделы, прогоны, отчёты.\n\n"
                  "Заявка занимает минуту: ФИО → рабочая почта (код подтверждения) → "
                  "телефон → отдел.",
            kb([("📝 Подать заявку", "go")]))
        return

    # текстовые команды — запасной канал (кнопки основной)
    if текст.startswith("/pend"):
        if админ(chat):
            очередь(chat)
        return
    if текст.startswith("/grant") and админ(chat):
        текстовый_grant(chat, текст)
        return

    з = заявка_по(tid)
    if not з:
        say(chat, "Начните с /start — подать заявку на доступ ABOP.")
        return

    if текст == "/cancel":
        поле(з, state="fio", code_ok=0)
        say(chat, "Заявка сброшена. Начните заново с /start.")
        return

    # confirm ждёт кнопки, а не текста
    if з["state"] == "confirm":
        т, разметка = карточка_заявки(з)
        say(chat, "Заявка заполнена — кнопкой ✅ отправьте или ✏️ измените поле.\n\n" + т,
            разметка)
        return
    if з["state"] == "done":
        say(chat, "Заявка уже подана — ждём администратора. Новая заявка: /start.")
        return

    # редактирование полей из карточки: ввод сразу возвращается к сводке
    редакт = з["state"].startswith("edit_")
    поле_шага = з["state"][5:] if редакт else ""

    if з["state"] in ("fio", "edit_fio"):
        if len(текст) < 3 or " " not in текст:
            say(chat, "ФИО — полностью, через пробел (минимум имя и фамилия).")
            return
        поле(з, fio=текст[:80])
    elif з["state"] == "email":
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
        спросить_code(chat, з["email"])
        return
    elif з["state"] == "code":
        if текст != з["code"] or not код_жив(з):
            say(chat, "Код не совпал или истёк — выслать новый: 🔁 или /start заново.")
            return
        поле(з, code_ok=1)
        з["code_ok"] = 1
    elif з["state"] in ("phone", "edit_phone"):
        if текст != "/skip":
            поле(з, phone=re.sub(r"[^\d+]", "", текст)[:20])
    elif з["state"] in ("dept", "edit_dept"):
        if текст != "/skip":
            поле(з, dept=текст[:60])
    else:
        спросить_шаг(з, chat)
        return

    # после успешного ввода: edit_* → сразу сводка, обычный шаг → следующий
    if редакт and поле_шага in ("fio", "phone", "dept"):
        поле(з, state="confirm")
        з["state"] = "confirm"
        т, разметка = карточка_заявки(з)
        say(chat, "Поле обновлено.\n\n" + т, разметка)
        return
    следующий = {"fio": "email", "code": "phone", "phone": "dept", "dept": "confirm"}
    з["state"] = следующий.get(з["state"], з["state"])
    поле(з, state=з["state"])
    спросить_шаг(з, chat)


# ── кнопки: callback-запросы ──────────────────────────────────────────────────
def обработать_callback(cb: dict) -> None:
    data = str(cb.get("data") or "")
    from_id = str((cb.get("from") or {}).get("id") or "")
    chat = str(((cb.get("message") or {}).get("chat") or {}).get("id") or "")
    cbid = cb.get("id")
    if not chat:
        return

    # админская панель — проверка на нажавшего, не на чат
    if data == "queue":
        if админ(from_id):
            очередь(chat)
        else:
            answer(cbid, "Очередь — только для администратора.")
        return
    if data.startswith("grant:"):
        if not админ(from_id):
            answer(cbid, "Выдача прав — только администратору.")
            return
        _, ид, роль = data.split(":", 2)
        выдать(chat, int(ид), роль, cbid)
        return
    if data.startswith("deny:"):
        if not админ(from_id):
            answer(cbid, "Только администратору.")
            return
        _, ид = data.split(":", 1)
        with db() as con:
            row = con.execute("SELECT tg_id FROM requests WHERE id=?", (int(ид),)).fetchone()
            con.execute("DELETE FROM requests WHERE id=?", (int(ид),))
        if row:
            say(row[0], "Заявку отклонили. Если это ошибка — подайте заново: /start.")
        answer(cbid, "Заявка отклонена.")
        return

    # заявка — смотрим по нажавшему (в личном чате он и владелец заявки)
    з = заявка_по(from_id)
    if data == "go":
        if not з:
            з = создать_заявку(from_id, str((cb.get("from") or {}).get("username") or ""))
        if з["state"] == "done":
            поле(з, state="fio", fio="", email="", phone="", dept="", code_ok=0)
            з.update(state="fio", fio="", email="", phone="", dept="", code_ok=0)
        answer(cbid)
        спросить_шаг(з, chat)
        return
    if not з:
        answer(cbid, "Начните с /start.")
        return

    if data == "submit":
        if з["code_ok"] and з["fio"] and з["email"]:
            поле(з, state="done")
            answer(cbid, "Заявка отправлена")
            say(chat, "<b>✅ Заявка отправлена</b>\n\n"
                      "Ждём подтверждения администратора — пароль придёт в этот чат "
                      "и на почту.")
        else:
            answer(cbid, "Заявка не заполнена — пройдите шаги заново (/start).")
        return
    if data == "cancel":
        поле(з, state="fio", code_ok=0)
        answer(cbid, "Заявка сброшена")
        say(chat, "Заявка сброшена. Начните заново: /start.")
        return
    if data == "resend" and з["state"] == "code":
        код = "".join(_rnd.choice("0123456789") for _ in range(6))
        try:
            код_письмо(з["email"], код)
            поле(з, code=код, created=time.time())
            answer(cbid, "Новый код отправлен")
            say(chat, f"Новый код отправлен на <b>{esc(з['email'])}</b> — действует 30 минут.")
        except Exception as ex:  # noqa: BLE001
            answer(cbid, f"Письмо не ушло: {type(ex).__name__}")
        return
    if data == "skip":
        if з["state"] == "phone":
            поле(з, state="dept")
            answer(cbid)
            спросить_dept(chat)
        elif з["state"] == "dept":
            поле(з, state="confirm")
            answer(cbid)
            т, разметка = карточка_заявки(з)
            say(chat, т, разметка)
        return
    if data.startswith("d:") and з["state"] == "dept":
        отл = data[2:][:60]
        поле(з, dept=отл, state="confirm")
        answer(cbid)
        т, разметка = карточка_заявки(з)
        say(chat, т, разметка)
        return
    if data.startswith("edit:"):
        что = data.split(":", 1)[1]
        карта = {"fio": "edit_fio", "phone": "edit_phone", "dept": "edit_dept",
                 "email": "email"}                       # почту подтверждаем заново кодом
        if что in карта:
            поле(з, state=карта[что])
            answer(cbid)
            спросить_шаг(з, chat)
        return
    answer(cbid)


# ── админ: очередь и выдача ───────────────────────────────────────────────────
def очередь(chat: str) -> None:
    with db() as con:
        rows = con.execute(
            "SELECT * FROM requests WHERE code_ok=1 ORDER BY id DESC LIMIT 10").fetchall()
    if not rows:
        say(chat, "Подтверждённых заявок нет.\n\nЖдём: пользователь проходит "
                  "почту кодом — заявка появляется здесь.")
        return
    cols = ("id", "tg_id", "tg_user", "fio", "email", "phone", "dept", "code",
            "code_ok", "state", "created")
    say(chat, f"<b>📋 Заявки · {len(rows)}</b>")
    for r in rows:
        з = dict(zip(cols, r))
        когда = time.strftime("%d.%m %H:%M", time.localtime(з["created"]))
        тел = esc(з["phone"]) if з["phone"] else "—"
        отл = esc(з["dept"]) if з["dept"] else "—"
        роль_кнопки = [[(f"{РОЛЬ_ЭМОДЗИ[р]} {р}", f"grant:{з['id']}:{р}") for р in ROLES[:2]],
                       [(f"{РОЛЬ_ЭМОДЗИ[р]} {р}", f"grant:{з['id']}:{р}") for р in ROLES[2:]],
                       [("❌ Отклонить", f"deny:{з['id']}")]]
        say(chat, f"<b>#{з['id']} · {esc(з['fio'])}</b>\n"
                  f"📧 {esc(з['email'])}\n"
                  f"📱 {тел} · 🏢 {отл}\n"
                  f"@{esc(з['tg_user']) or '—'} · {когда}",
            kb(*роль_кнопки))


def выдать(chat: str, ид: int, роль: str, cbid=None) -> None:
    if роль not in ROLES:
        answer(cbid, f"Неизвестная роль: {роль}")
        return
    with db() as con:
        row = con.execute("SELECT * FROM requests WHERE id=?", (ид,)).fetchone()
    if not row:
        answer(cbid, "Заявка не найдена (уже выдана или отклонена).")
        return
    з = dict(zip(("id", "tg_id", "tg_user", "fio", "email", "phone", "dept", "code",
                  "code_ok", "state", "created"), row))
    фио = str(з["fio"] or "").split()
    тело = {"username": з["email"], "email": з["email"], "role": роль,
            "firstName": фио[0] if фио else "", "lastName": " ".join(фио[1:]) or "",
            "department": з["dept"] or "",
            "attributes": {"phoneNumber": [з["phone"]]} if з["phone"] else None}
    тело = {k: v for k, v in тело.items() if v not in (None, "")}
    try:
        отв = ПЛАТФОРМА.call("POST", "/api/admin/users", тело)
    except Exception as ex:  # noqa: BLE001 — платформа скажет словами
        answer(cbid, "Платформа отказала — деталь в чате")
        say(chat, f"#{з['id']} — платформа отказала: {str(ex)[:300]}")
        return
    пароль = str(отв.get("password") or "")
    answer(cbid, f"#{з['id']} заведён: {роль}")
    say(з["tg_id"], f"<b>Доступ заведён ✅</b>\n\n"
                    f"Логин: <b>{esc(з['email'])}</b>\n"
                    f"Пароль: <code>{esc(пароль)}</code>\n\n"
                    f"Роль: {РОЛЬ_ЭМОДЗИ.get(роль, '')} {esc(роль)}\n\n"
                    "Смените пароль в личном кабинете (раздел «Доступ»). "
                    "Вход — веб-платформа ABOP или ABOP Desktop.")
    say(chat, f"#{з['id']} · {esc(з['email'])} заведён, роль {роль}. Пароль отправлен в личку.")
    try:
        доступ_письмо(з["email"], з["email"], з["dept"] or "")
    except Exception as ex:  # noqa: BLE001 — письмо не повод откатывать заведение
        say(chat, f"(#{з['id']} письмо не ушло: {type(ex).__name__})")
    with db() as con:
        con.execute("DELETE FROM requests WHERE id=?", (з["id"],))


def текстовый_grant(chat: str, текст: str) -> None:
    try:
        _, ид, роль, *отдел = текст.split()
        if роль not in ROLES:
            raise ValueError
    except ValueError:
        say(chat, f"Формат: /grant &lt;id&gt; &lt;роль&gt; [отдел]. Роли: {', '.join(ROLES)}.")
        return
    выдать(chat, int(ид), роль)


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
                elif upd.get("callback_query"):
                    обработать_callback(upd["callback_query"])
        except Exception as ex:  # noqa: BLE001 — долгий опрос живёт дальше любой ошибки
            print("[bot] цикл:", type(ex).__name__, str(ex)[:120], flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()

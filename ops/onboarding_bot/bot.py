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
import queue
import re
import secrets as _rnd
import socket
import sqlite3
import ssl
import threading
import time
import zlib

import httpx

ABOP = os.getenv("ABOP_URL", "http://127.0.0.1:8091")
BOT_TOKEN = os.getenv("ABOP_BOT_TOKEN", "")
BOT_PASS = os.getenv("ABOP_BOT_PASS", "")
ADMINS = {x.strip() for x in os.getenv("ABOP_BOT_ADMINS", "").split(",") if x.strip()}
DB = os.getenv("ABOP_BOT_DB", "/data/bot.db")
ROLES = ("analyst", "manager", "support", "admin")
РОЛЬ_ЭМОДЗИ = {"analyst": "🔍", "manager": "🧭", "support": "🛠", "admin": "👑"}
TG_API = "https://api.telegram.org/bot"

# ── сеть Telegram: IPv4 + health-ranked адрес + постоянные соединения ─────────
# 19.12 с пилота: DNS api.telegram.org отдаёт IPv4 149.154.166.110 (5/8 TCP-проб) и
# IPv6 без маршрута; 149.154.167.220 — 8/8. Поэтому адрес выбирается пробой, а не
# первым из DNS, и соединения переиспользуются (keep-alive) вместо TLS на каждый вызов.
TG_ХОСТ = "api.telegram.org"
TG_АДРЕСА = ("149.154.167.220", "149.154.167.222", "149.154.166.110", "149.154.167.50")
TG_CONNECT_TIMEOUT = 3.0
TG_READ_TIMEOUT = 10.0
TG_POLL_TIMEOUT = 65.0
_tg_ip = ""
_исходный_getaddrinfo = socket.getaddrinfo
_патч_addrinfo = False
_замок_сети = threading.Lock()
_последняя_проба_сети = 0.0
_клиент_tg: httpx.Client | None = None
_замок_клиента_tg = threading.Lock()


def _проба_tg(ip: str, timeout: float = 1.0) -> float | None:
    """Время TLS-рукопожатия с SNI api.telegram.org до ip:443 или None.
    TCP-пробы мало: 149.154.167.50 принимает TCP, но не говорит по TLS."""
    начало = time.monotonic()
    try:
        контекст = ssl.create_default_context()
        with socket.create_connection((ip, 443), timeout=timeout) as сокет:
            with контекст.wrap_socket(сокет, server_hostname=TG_ХОСТ):
                return time.monotonic() - начало
    except (OSError, ssl.SSLError):
        return None


def _выбрать_tg_ip() -> str:
    """Лучший IPv4 API Telegram: адреса из DNS + проверенные, по пробе TCP."""
    кандидаты: list[str] = []
    try:
        for запись in _исходный_getaddrinfo(TG_ХОСТ, 443, socket.AF_INET, socket.SOCK_STREAM):
            ip = str(запись[4][0])
            if ip not in кандидаты:
                кандидаты.append(ip)
    except OSError:
        pass
    for ip in TG_АДРЕСА:
        if ip not in кандидаты:
            кандидаты.append(ip)
    лучшие: list[tuple[float, str]] = []
    for ip in кандидаты:
        замер = _проба_tg(ip)
        if замер is not None:
            лучшие.append((замер, ip))
    лучшие.sort()
    return лучшие[0][1] if лучшие else ""


def _патч_getaddrinfo() -> None:
    """Для api.telegram.org отдаём только проверенный IPv4 (IPv6 без маршрута не пробуем)."""
    global _патч_addrinfo
    if _патч_addrinfo:
        return
    _патч_addrinfo = True

    def _getaddrinfo_бот(host, port, family=0, type=0, proto=0, flags=0):
        if host == TG_ХОСТ:
            ip = _tg_ip
            if ip:
                try:
                    return _исходный_getaddrinfo(ip, port, socket.AF_INET, type, proto, flags)
                except OSError:
                    pass
            try:
                адреса = _исходный_getaddrinfo(host, port, family, type, proto, flags)
                только4 = [a for a in адреса if a[0] == socket.AF_INET]
                if только4:
                    return только4
            except OSError:
                pass
        return _исходный_getaddrinfo(host, port, family, type, proto, flags)

    socket.getaddrinfo = _getaddrinfo_бот


def _настроить_сеть_telegram(перепроверить: bool = False) -> None:
    """Выбрать рабочий IPv4 Telegram и включить IPv4-патч (однократно; перепроверка — с паузой)."""
    global _tg_ip, _последняя_проба_сети
    with _замок_сети:
        сейчас = time.monotonic()
        if _tg_ip and not перепроверить:
            _патч_getaddrinfo()
            return
        if перепроверить and _последняя_проба_сети and сейчас - _последняя_проба_сети < 30.0:
            return
        _последняя_проба_сети = сейчас
        новый = _выбрать_tg_ip()
        if новый:
            _tg_ip = новый
        _патч_getaddrinfo()


def _tg_клиент() -> httpx.Client:
    """Один клиент Telegram на процесс: keep-alive, пул соединений, короткий connect."""
    global _клиент_tg
    if _клиент_tg is None:
        with _замок_клиента_tg:
            if _клиент_tg is None:
                _настроить_сеть_telegram()
                _клиент_tg = httpx.Client(
                    timeout=httpx.Timeout(TG_READ_TIMEOUT, connect=TG_CONNECT_TIMEOUT),
                    limits=httpx.Limits(max_connections=16, max_keepalive_connections=16,
                                        keepalive_expiry=60.0),
                )
    return _клиент_tg


def _очистить_токен(текст: str) -> str:
    """Токен бота не должен попасть в лог из текста ошибки."""
    глобальный = globals().get("_token") or ""
    return текст.replace(глобальный, "***") if глобальный else текст


# ── платформа: сервисная учётка → Bearer; 401 перезаходит ─────────────────────
class Платформа:
    def __init__(self) -> None:
        self.bearer = ""
        self._ttl = 0.0
        self._замок = threading.Lock()
        self._клиент: httpx.Client | None = None
        self._отделы_кэш: tuple[float, list[str]] = (0.0, [])

    def _сеть(self) -> httpx.Client:
        if self._клиент is None:
            self._клиент = httpx.Client(
                timeout=httpx.Timeout(60.0, connect=TG_CONNECT_TIMEOUT),
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=8,
                                    keepalive_expiry=60.0),
            )
        return self._клиент

    def _логин(self) -> None:
        r = self._сеть().post(ABOP + "/api/auth/login",
                              json={"username": "bot.onboarding", "password": BOT_PASS},
                              timeout=httpx.Timeout(15.0, connect=TG_CONNECT_TIMEOUT))
        r.raise_for_status()
        tok = r.json()
        self.bearer = "Bearer " + tok["access_token"]
        self._ttl = time.time() + int(tok.get("expires_in") or 300) - 30

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        if not self.bearer or time.time() > self._ttl:
            with self._замок:
                if not self.bearer or time.time() > self._ttl:
                    self._логин()
        r = self._сеть().request(method, ABOP + path, json=body,
                                 headers={"Authorization": self.bearer}, timeout=60)
        if r.status_code == 401:                        # сессия бота умерла — один раз заново
            with self._замок:
                self.bearer = ""
                self._логин()
            r = self._сеть().request(method, ABOP + path, json=body,
                                     headers={"Authorization": self.bearer}, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"платформа {r.status_code}: {str(r.text)[:200]}")
        return r.json()

    def отделы(self) -> list[str]:
        когда, данные = self._отделы_кэш
        if данные and time.time() - когда < 60:
            return list(данные)
        fam = self.call("GET", "/api/families") or {}
        данные = [str(x) for x in (fam.get("families") or []) if str(x)]
        self._отделы_кэш = (time.time(), данные)
        return list(данные)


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
_локальные_бд = threading.local()
_схемы_готовы: set[str] = set()
_замок_схемы = threading.Lock()
_СХЕМА_ЗАЯВОК = """CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id TEXT NOT NULL, tg_user TEXT NOT NULL DEFAULT '',
    fio TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '', dept TEXT NOT NULL DEFAULT '',
    code TEXT NOT NULL DEFAULT '', code_ok INT NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'fio',
    created REAL NOT NULL)"""


def db() -> sqlite3.Connection:
    """Соединение своё на поток (воркеры!), WAL, схема создаётся один раз."""
    con = getattr(_локальные_бд, "con", None)
    новый = con is None or getattr(_локальные_бд, "путь", None) != DB
    if новый:
        if con is not None:
            try:
                con.close()
            except Exception:  # noqa: BLE001
                pass
        con = sqlite3.connect(DB, timeout=10.0)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA busy_timeout=5000")
        _локальные_бд.con = con
        _локальные_бд.путь = DB
    if новый or DB not in _схемы_готовы:
        with _замок_схемы:
            con.execute(_СХЕМА_ЗАЯВОК)
            con.commit()
            _схемы_готовы.add(DB)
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
    if not kv:
        return
    поля = ", ".join(f"{k}=?" for k in kv)
    with db() as con:
        con.execute(f"UPDATE requests SET {поля} WHERE id=?", (*kv.values(), з["id"]))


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
    адрес = f"{TG_API}{_token}/{method}"
    клиент = _tg_клиент()
    таймаут = (httpx.Timeout(TG_POLL_TIMEOUT, connect=TG_CONNECT_TIMEOUT)
               if method == "getUpdates" else
               httpx.Timeout(TG_READ_TIMEOUT, connect=TG_CONNECT_TIMEOUT))
    for попытка in range(3):
        try:
            r = клиент.post(адрес, json=kw, timeout=таймаут)
            break
        except (httpx.ConnectError, httpx.ConnectTimeout) as ex:
            if попытка == 2:
                print("[bot] tg", method, "сеть:", type(ex).__name__, flush=True)
                return {}
            time.sleep(0.2 * (попытка + 1))
            if попытка == 1:
                threading.Thread(target=_настроить_сеть_telegram, args=(True,),
                                 daemon=True).start()
        except httpx.HTTPError as ex:  # noqa: BLE001
            print("[bot] tg", method, "ошибка:", type(ex).__name__, flush=True)
            return {}
    if r.status_code == 429:
        try:
            пауза = min(float((r.json() or {}).get("parameters", {}).get("retry_after") or 0), 3.0)
        except Exception:  # noqa: BLE001
            пауза = 0.0
        if method != "getUpdates" and пауза:
            time.sleep(пауза)
            try:
                r = клиент.post(адрес, json=kw, timeout=таймаут)
            except httpx.HTTPError:
                return {}
    if r.status_code != 200:
        print("[bot] tg", method, r.status_code, r.text[:200], flush=True)
        return {}
    try:
        return r.json()
    except ValueError:
        return {}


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


_контекст_ответа = threading.local()


def answer(cb_id, текст: str = "") -> None:
    """Один ответ на callback за обработку: Telegram принимает только первый."""
    if not cb_id:
        return
    отвечено = getattr(_контекст_ответа, "ids", None)
    if отвечено is None:
        отвечено = set()
        _контекст_ответа.ids = отвечено
    if cb_id in отвечено:
        return
    отвечено.add(cb_id)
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
            панель(chat)
            return
        say(chat, "<b>ABOP · доступ к платформе</b>\n\n"
                  "Платформа инженерных агентов: агенты, отделы, прогоны, отчёты.\n\n"
                  "Заявка занимает минуту: ФИО → рабочая почта (код подтверждения) → "
                  "телефон → отдел.",
            kb([("📝 Подать заявку", "go")]))
        return

    # текстовые команды — запасной канал (кнопки основной)
    if текст.startswith("/pend") and админ(chat):
        очередь(chat)
        return
    if текст.startswith("/grant") and админ(chat):
        текстовый_grant(chat, текст)
        return
    if текст.startswith(("/list", "/users")) and админ(chat):
        список_юзеров(chat)
        return
    if текст.startswith("/find") and админ(chat):
        q = текст[5:].strip()
        if not q:
            say(chat, "Формат: <code>/find &lt;строка&gt;</code> — поиск по ФИО, логину, почте.")
            return
        юз = юзеры_платформы()
        q = q.lower()
        найд = [ю for ю in юз
                if q in " ".join(str(ю.get(k) or "") for k in ("name", "username", "email")).lower()]
        if not найд:
            say(chat, f"Не нашёл «{esc(q)}». Весь список: /list.")
            return
        if len(найд) == 1:
            карточка_юзера(chat, str(найд[0].get("id")))
            return
        ряд = [[(f"👤 {esc((ю.get('name') or ю.get('username') or '?')[:28])} · "
                 f"{ю.get('level') or '—'}", f"u:{ю['id']}")] for ю in найд[:9]]
        say(chat, f"<b>🔍 Нашёл {len(найд)}</b>", kb(*ряд, [("◀ Панель", "home")]))
        return
    if текст.startswith("/stats") and админ(chat):
        сводка(chat)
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
    _контекст_ответа.ids = set()          # новый ответ на этот callback
    data = str(cb.get("data") or "")
    from_id = str((cb.get("from") or {}).get("id") or "")
    chat = str(((cb.get("message") or {}).get("chat") or {}).get("id") or "")
    cbid = cb.get("id")
    if not chat:
        return

    # админская панель и управление пользователями — проверка на нажавшего
    if data.split(":")[0] in ("l", "u", "ur", "ud", "ue", "ul", "up", "ut", "uw") or data in (
            "stats", "home", "noop", "queue") or data.startswith(("grant:", "deny:")):
        if not админ(from_id):
            answer(cbid, "Только администратору.")
            return
        if data == "noop":
            answer(cbid)
            return
        if data == "home":
            answer(cbid)
            панель(chat)
            return
        if data == "stats":
            answer(cbid)
            сводка(chat)
            return
        префикс = data.split(":", 1)[0]
        if префикс == "l":
            _, стр, роль, отл = (data.split(":", 3) + ["-", "-"])[:4]
            answer(cbid)
            try:
                список_юзеров(chat, int(стр), роль, отл)
            except ValueError:
                список_юзеров(chat)
            return
        if префикс == "u":
            answer(cbid)
            карточка_юзера(chat, data[2:])
            return
        if префикс == "ur":
            _, uid, роль = data.split(":", 2)
            answer(cbid, f"Роль → {роль}")
            if _патч(chat, uid, {"role": роль}, cbid, "Смена роли"):
                карточка_юзера(chat, uid)
            return
        if префикс == "ud":
            _, uid, отл = data.split(":", 2)
            answer(cbid, "Отдел обновлён")
            if _патч(chat, uid, {"department": отл}, cbid, "Смена отдела"):
                карточка_юзера(chat, uid)
            return
        if префикс == "ue":
            _, uid, вкл = data.split(":", 2)
            answer(cbid, "Включён" if вкл == "1" else "Отключён")
            if _патч(chat, uid, {"enabled": вкл == "1"}, cbid, "Статус"):
                карточка_юзера(chat, uid)
            return
        if префикс == "ut":
            _, uid, вкл = data.split(":", 2)
            answer(cbid, "2FA включена" if вкл == "1" else "2FA снята")
            if _патч(chat, uid, {"totp": вкл == "1"}, cbid, "2FA"):
                карточка_юзера(chat, uid)
            return
        if префикс == "uw":
            # воркспейс ИИ-фабрики (демо R-05): оболочка code-server (VS Code в браузере)
            # с выбором ИИ-инструмента (Codex — коммунальная подписка, Claude Code — свой
            # ключ); пароль живёт, пока контейнер жив (пересоздание = новый)
            uid = data[3:]
            answer(cbid, "Поднимаю воркспейс…")
            try:
                ws = ПЛАТФОРМА.call("POST", "/api/admin/workspaces", {"uid": uid})
            except Exception as ex:  # noqa: BLE001
                say(chat, f"Воркспейс не поднялся: {str(ex)[:200]}")
                return
            say(chat, f"⌨ Воркспейс ИИ-фабрики {'(уже поднят)' if ws.get('exists') else ''}\n\n"
                      f"🔗 {esc(ws.get('url') or '—')}\n"
                      f"Пароль: <code>{esc(ws.get('password') or '—')}</code> (логин не нужен)\n\n"
                      "В браузере откроется VS Code (code-server). ИИ-инструменты — меню "
                      "Terminal → Run Task: Codex (коммунальная подписка ChatGPT, вход "
                      "настроен), Claude Code (свой ключ). Пилотный вход, квот нет. "
                      "Передай доступ пользователю лично.",
                kb([("⟳", f"u:{uid}"), ("◀ К списку", "l:0:-:-")]))
            return
        if префикс == "ul":
            uid = data[3:]
            answer(cbid, "Сессии погашены")
            try:
                ПЛАТФОРМА.call("POST", f"/api/admin/users/{uid}/logout", {})
                say(chat, "🚪 Сессии пользователя погашены — при входе перевыпустятся права.")
            except Exception as ex:  # noqa: BLE001
                say(chat, f"Отзыв сессий не удался: {str(ex)[:200]}")
            return
        if префикс == "up":
            uid = data[3:]
            pw = новый_пароль()
            answer(cbid, "Меняю пароль…")
            try:
                ПЛАТФОРМА.call("POST", f"/api/admin/users/{uid}/password",
                               {"password": pw})
            except Exception as ex:  # noqa: BLE001
                answer(cbid, "Не удалось")
                say(chat, f"Сброс пароля не удался: {str(ex)[:200]}")
                return
            try:
                ответ = юзеры_платформы()
                лог = next((x.get("username") for x in ответ if x.get("id") == uid), uid)
            except Exception:                                  # noqa: BLE001
                лог = uid
            say(chat, f"🔑 Новый пароль <b>{esc(лог)}</b>:\n"
                      f"<code>{esc(pw)}</code>\n\n"
                      "Передайте сотруднику лично и попросите сменить в кабинете "
                      "(раздел «Доступ»). В переписке не хранить.")
            answer(cbid, "Пароль выдан — в чат")
            return
        if data == "queue":
            answer(cbid)
            очередь(chat)
            return
        if data.startswith("grant:"):
            _, ид, роль = data.split(":", 2)
            выдать(chat, int(ид), роль, cbid)
            return
        if data.startswith("deny:"):
            _, ид = data.split(":", 1)
            with db() as con:
                row = con.execute("SELECT tg_id FROM requests WHERE id=?",
                                  (int(ид),)).fetchone()
                con.execute("DELETE FROM requests WHERE id=?", (int(ид),))
            if row:
                say(row[0], "Заявку отклонили. Если это ошибка — подайте заново: /start.")
            answer(cbid, "Заявка отклонена.")
            return

    # ниже — заявочная навигация (go/submit/skip/…): работает по заявителю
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
        answer(cbid, "Отправляю код…")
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


# ── админ: пользователи платформы — существующие ручки (GET/PATCH/logout/password) ──
СТР_ЮЗЕРОВ = 6
РОЛИ_ФИЛЬТР = ("-",) + ROLES


_кэш_юзеров: dict = {"t": 0.0, "данные": []}
_замок_кэша_юзеров = threading.Lock()


def _сбросить_кэш_юзеров() -> None:
    with _замок_кэша_юзеров:
        _кэш_юзеров["t"] = 0.0
        _кэш_юзеров["данные"] = []


def юзеры_платформы() -> list[dict]:
    сейчас = time.time()
    with _замок_кэша_юзеров:
        if _кэш_юзеров["данные"] and сейчас - _кэш_юзеров["t"] < 12.0:
            return [dict(ю) for ю in _кэш_юзеров["данные"]]
    отв = ПЛАТФОРМА.call("GET", "/api/admin/users")
    данные = [ю for ю in (отв.get("users") or []) if isinstance(ю, dict)]
    with _замок_кэша_юзеров:
        _кэш_юзеров["t"] = time.time()
        _кэш_юзеров["данные"] = данные
    return [dict(ю) for ю in данные]


def отделы_из(юз: list[dict]) -> list[str]:
    вс = {(ю.get("department") or "").strip() for ю in юз}
    вс -= {"*", "—", ""}
    return sorted(вс)


def панель(chat: str) -> None:
    say(chat, "<b>ABOP · панель онбординга</b>\n\n"
              "Вы администратор.\n"
              "👥 Пользователи — список с фильтрами, правка роли/отдела/статуса, "
              "сброс пароля и отзыв сессий кнопками.\n"
              "📋 Очередь — заявки на доступ, выдача кнопкой роли.\n"
              "Текстом: <code>/list</code>, <code>/find &lt;строка&gt;</code>, <code>/pend</code>, "
              "<code>/grant &lt;id&gt; &lt;роль&gt; [отдел]</code>, <code>/stats</code>.",
        kb([("👥 Пользователи", "l:0:-:-"), ("📋 Очередь заявок", "queue")],
           [("📊 Сводка", "stats")]))


def список_юзеров(chat: str, стр: int = 0, роль: str = "-", отл: str = "-") -> None:
    юз = юзеры_платформы()
    ф = [ю for ю in юз
         if (роль == "-" or (ю.get("level") or "") == роль)
         and (отл == "-" or (ю.get("department") or "").strip() == отл)]
    стр_всего = max(1, -(-len(ф) // СТР_ЮЗЕРОВ))
    стр = max(0, min(стр, стр_всего - 1))
    ряд = [[(f"👤 {esc((ю.get('name') or ю.get('username') or '?')[:28])} · "
             f"{ю.get('level') or '—'} · {esc((ю.get('department') or '—')[:14])}",
             f"u:{ю['id']}")] for ю in ф[стр * СТР_ЮЗЕРОВ:(стр + 1) * СТР_ЮЗЕРОВ]]
    нав = []
    if стр > 0:
        нав.append(("◀", f"l:{стр - 1}:{роль}:{отл}"))
    нав.append((f"{стр + 1}/{стр_всего}", "noop"))
    if стр < стр_всего - 1:
        нав.append(("▶", f"l:{стр + 1}:{роль}:{отл}"))
    # фильтры листаются кнопкой: в callback — СЛЕДУЮЩЕЕ значение;
    # длинные отделы не влезают в лимит callback_data (64 байта) — в цикл не идут
    и_р = РОЛИ_ФИЛЬТР.index(роль) if роль in РОЛИ_ФИЛЬТР else 0
    след_р = РОЛИ_ФИЛЬТР[(и_р + 1) % len(РОЛИ_ФИЛЬТР)]
    ц_отд = ("-",) + tuple(о for о in отделы_из(юз)
                            if len(f"l:0:{роль}:{о}".encode()) < 63)
    и_о = ц_отд.index(отл) if отл in ц_отд else 0
    след_о = ц_отд[(и_о + 1) % len(ц_отд)]
    say(chat, f"<b>👥 Пользователи · {len(ф)}</b>",
        kb(*ряд, нав,
           [(f"Роль: {роль if роль != '-' else 'все'} ▸", f"l:0:{след_р}:{отл}"),
            (f"Отдел: {отл if отл != '-' else 'все'} ▸", f"l:0:{роль}:{след_о}")],
           [("⟳ Обновить", f"l:{стр}:{роль}:{отл}"), ("◀ Панель", "home")]))


def карточка_юзера(chat: str, uid: str) -> None:
    юз = юзеры_платформы()
    ю = next((x for x in юз if x.get("id") == uid), None)
    if not ю:
        say(chat, "Пользователь не найден (удалён?). Список: /list")
        return
    отдел = (ю.get("department") or "").strip()
    вкл = bool(ю.get("enabled", True))
    тотп = bool(ю.get("totp"))
    текст = (f"<b>{esc(ю.get('name') or ю.get('username') or '')}</b>\n"
             f"📧 {esc(ю.get('email') or '—')}\n"
             f"🔑 {esc(ю.get('level') or '—')} · 🏢 {esc(отдел or '—')}\n"
             f"{'✅ активен' if вкл else '⏸ отключён'} · "
             f"{'🔐 2FA требуется' if тотп else '2FA нет'}\n\n"
             "Роль и отдел применятся при следующем входе; «сессии» — погасить входы сразу.\n"
             "2FA: при следующем входе Keycloak проведёт настройку приложения (QR-код).")
    роль_кнопки = [[(f"{РОЛЬ_ЭМОДЗИ[р]}{'' if (ю.get('level') or '') != р else ' ✔'} {р}",
                     f"ur:{uid}:{р}") for р in ряд] for ряд in (ROLES[:2], ROLES[2:])]
    отл_кнопки, строка = [], []
    for о in отделы_из(юз) + [""]:
        if len(f"ud:{uid}:{о}".encode()) >= 63:     # лимит callback_data
            continue
        строка.append((f"{esc(о) or '— без отдела'}{'' if отдел != о else ' ✔'}",
                       f"ud:{uid}:{о}"))
        if len(строка) == 2:
            отл_кнопки.append(строка)
            строка = []
    if строка:
        отл_кнопки.append(строка)
    say(chat, текст, kb(*роль_кнопки, *отл_кнопки,
                        [(("▶ Включить" if not вкл else "⏸ Отключить"),
                          f"ue:{uid}:{0 if вкл else 1}")],
                        [(("🔐 2FA: требовать" if not тотп else "🔐 2FA: снять"),
                          f"ut:{uid}:{0 if тотп else 1}")],
                        [("🔑 Новый пароль", f"up:{uid}"), ("🚪 Отозвать сессии", f"ul:{uid}")],
                        [("⌨ Воркспейс (Codex)", f"uw:{uid}")],
                        [("⟳", f"u:{uid}"), ("◀ К списку", "l:0:-:-")]))


def _патч(chat: str, uid: str, тело: dict, cbid, что: str) -> bool:
    try:
        ПЛАТФОРМА.call("PATCH", f"/api/admin/users/{uid}", тело)
    except Exception as ex:  # noqa: BLE001
        answer(cbid, f"{что} не удалось")
        say(chat, f"{что}: платформа отказала — {str(ex)[:200]}")
        return False
    _сбросить_кэш_юзеров()
    return True


def сводка(chat: str) -> None:
    юз = юзеры_платформы()
    по_р: dict[str, int] = {}
    по_о: dict[str, int] = {}
    for ю in юз:
        по_р[ю.get("level") or "—"] = по_р.get(ю.get("level") or "—", 0) + 1
        о = (ю.get("department") or "").strip() or "—"
        по_о[о] = по_о.get(о, 0) + 1
    with db() as con:
        в_очереди = con.execute("SELECT count(*) FROM requests WHERE code_ok=1").fetchone()[0]
    роли = "\n".join(f"  {РОЛЬ_ЭМОДЗИ.get(р, '·')} {р}: {n}" for р, n in
                     sorted(по_р.items(), key=lambda x: -x[1]))
    отделы = "\n".join(f"  🏢 {esc(о)}: {n}" for о, n in sorted(по_о.items(), key=lambda x: -x[1]))
    say(chat, f"<b>📊 Сводка</b>\n\nПользователи ({len(юз)}) по уровням:\n{роли}\n\n"
              f"По отделам:\n{отделы}\n\n📋 Заявки в ожидании: {в_очереди}",
        kb([("👥 Пользователи", "l:0:-:-"), ("◀ Панель", "home")]))


def новый_пароль() -> str:
    алф = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(_rnd.choice(алф) for _ in range(20))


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
    answer(cbid, f"#{з['id']}: завожу…")
    try:
        отв = ПЛАТФОРМА.call("POST", "/api/admin/users", тело)
    except Exception as ex:  # noqa: BLE001 — платформа скажет словами
        answer(cbid, "Платформа отказала — деталь в чате")
        say(chat, f"#{з['id']} — платформа отказала: {str(ex)[:300]}")
        return
    _сбросить_кэш_юзеров()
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


ОБРАБОТЧИКОВ = 4
_очереди_воркеров: list[queue.Queue] = []


def _чат_апдейта(обновление: dict) -> str:
    сообщение = обновление.get("message") or {}
    чат = (сообщение.get("chat") or {}).get("id")
    if чат is None:
        кв = обновление.get("callback_query") or {}
        чат = ((кв.get("message") or {}).get("chat") or {}).get("id")
    return str(чат if чат is not None else "0")


def _маршрут(чат: str) -> queue.Queue:
    """Один чат — всегда один воркер: события чата обрабатываются по порядку."""
    return _очереди_воркеров[zlib.crc32(чат.encode("utf-8")) % len(_очереди_воркеров)]


def _обработать_апдейт(обновление: dict) -> None:
    if обновление.get("message"):
        обработать(обновление["message"])
    elif обновление.get("callback_query"):
        обработать_callback(обновление["callback_query"])


def _воркер(очередь_воркера: queue.Queue) -> None:
    while True:
        обновление = очередь_воркера.get()
        try:
            _обработать_апдейт(обновление)
        except Exception as ex:  # noqa: BLE001 — один апдейт не валит воркер и очередь
            print("[bot] апдейт:", type(ex).__name__, _очистить_токен(str(ex))[:160],
                  flush=True)
        finally:
            очередь_воркера.task_done()


def _цикл_опроса() -> None:
    """Только получает апдейты и раскладывает по воркерам: долгие обработчики
    (письмо, платформа, отчёт) больше не задерживают long-poll."""
    offset = 0
    подряд_ошибок = 0
    клиент = _tg_клиент()
    while True:
        try:
            r = клиент.get(
                f"{TG_API}{_token}/getUpdates",
                params={"timeout": 50, "offset": offset},
                timeout=httpx.Timeout(TG_POLL_TIMEOUT, connect=TG_CONNECT_TIMEOUT),
            )
            if r.status_code != 200:
                raise RuntimeError(f"getUpdates HTTP {r.status_code}")
            обновления = r.json().get("result") or []
            подряд_ошибок = 0
            for обновление in обновления:
                offset = обновление["update_id"] + 1
                _маршрут(_чат_апдейта(обновление)).put(обновление)
        except Exception as ex:  # noqa: BLE001 — долгий опрос живёт дальше любой ошибки
            подряд_ошибок += 1
            print("[bot] цикл:", type(ex).__name__,
                  _очистить_токен(str(ex))[:120], flush=True)
            if isinstance(ex, (httpx.ConnectError, httpx.ConnectTimeout, OSError)):
                threading.Thread(target=_настроить_сеть_telegram, args=(True,),
                                 daemon=True).start()
            time.sleep(min(5.0, 0.5 * (2 ** min(подряд_ошибок - 1, 4))))


def main() -> None:
    global _token
    _token = BOT_TOKEN
    assert _token and BOT_PASS, "нужны ABOP_BOT_TOKEN и ABOP_BOT_PASS (env-файл)"
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    db()                                   # схема создаётся при старте
    _настроить_сеть_telegram()
    for номер in range(ОБРАБОТЧИКОВ):
        очередь_воркера: queue.Queue = queue.Queue()
        _очереди_воркеров.append(очередь_воркера)
        threading.Thread(target=_воркер, args=(очередь_воркера,),
                         name=f"бот-воркер-{номер + 1}", daemon=True).start()
    print(f"[bot] старт: админы={len(ADMINS)}, платформа={ABOP}, "
          f"tg-ip={_tg_ip or 'dns'}, воркеров={ОБРАБОТЧИКОВ}", flush=True)
    _цикл_опроса()


if __name__ == "__main__":
    main()

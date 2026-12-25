"""Личный Telegram-бот ABOP v4 (редизайн 19.12.2026, docs/BOT_REDESIGN.md).

Один бот на все роли; права — из узкого токена `abopbt_`, который платформа выдаёт при
привязке по одноразовому паролю из письма. Бот не хранит пароли и не пишет их в логи;
токен привязки лежит в SQLite зашифрованным ключом `ABOP_BOT_DB_KEY`.

Что умеет:
* привязка по ссылке-приглашению: `/start <id>` → одноразовый пароль из письма → токен;
* онбординг из трёх шагов (пароль, 2FA, уведомления);
* рабочий стол и входящие: находки (по причинам и по одной), подтверждения HITL,
  поля первички (просмотр);
* прогоны: список, карточка задания, объяснение, остановка, повтор шага, отчёт PDF;
* отчёты и артефакты файлом в чат (до 20 МБ, документы);
* права: запрос доступа, мои заявки, решения администратора (сроки 30/90/365 дней);
* уведомления: режим, категории, тихие часы;
* админка: пользователи (роль, отдел, статус, 2FA, сессии, воркспейс, отвязка Telegram),
  приглашения (создать / выслать заново / отозвать / посмотреть привязки).

Сеть Telegram: IPv4-проба с SNI, постоянные keep-alive-соединения, 4 воркера по чатам
(сохранено из v3 — скорость ответа).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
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
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, unquote

import httpx

ABOP = os.getenv("ABOP_URL", "http://127.0.0.1:8091").rstrip("/")
ABOP_WEB = os.getenv("ABOP_WEB_URL", ABOP).rstrip("/")
ТОНКИЙ_КЛИЕНТ = ("Открыть тонкий клиент", ABOP_WEB + "/desktop-ui/", "url")
BOT_TOKEN = os.getenv("ABOP_BOT_TOKEN", "")
BOT_SECRET = os.getenv("ABOP_BOT_SECRET", "")
BOT_PASS = os.getenv("ABOP_BOT_PASS", "")
DB = os.getenv("ABOP_BOT_DB", "/data/bot.db")
DB_KEY = os.getenv("ABOP_BOT_DB_KEY", "")
ROLES = ("analyst", "manager", "support", "admin")
РОЛЬ_РУС = {"analyst": "аналитик", "manager": "руководитель",
            "support": "поддержка", "admin": "администратор"}
TG_API = "https://api.telegram.org/bot"

# ── сеть Telegram: IPv4 + health-ranked адрес + постоянные соединения ─────────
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
        with (socket.create_connection((ip, 443), timeout=timeout) as сокет,
              контекст.wrap_socket(сокет, server_hostname=TG_ХОСТ)):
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


# ── платформа: три режима вызова ──────────────────────────────────────────────
class Платформа:
    """HTTP-клиент платформы. Режимы: секрет бота (`secret=True`), токен человека
    (`token=...`) и служебная учётка (без них, только для писем/справочников)."""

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

    def _запрос(self, method: str, path: str, **kw) -> httpx.Response:
        """Сетевые сбои — в RuntimeError: их ловят карточки ошибок бота."""
        try:
            return self._сеть().request(method, ABOP + path, **kw)
        except httpx.TimeoutException as ex:
            raise RuntimeError("таймаут: платформа не ответила вовремя") from ex
        except httpx.HTTPError as ex:
            raise RuntimeError(f"сеть: нет связи с платформой ({type(ex).__name__})") from ex

    def _логин(self) -> None:
        r = self._запрос("POST", "/api/auth/login",
                         json={"username": "bot.onboarding", "password": BOT_PASS},
                         timeout=httpx.Timeout(15.0, connect=TG_CONNECT_TIMEOUT))
        if r.status_code >= 400:
            raise RuntimeError(f"платформа {r.status_code}: {self._ошибка(r)}")
        tok = r.json()
        self.bearer = "Bearer " + tok["access_token"]
        self._ttl = time.time() + int(tok.get("expires_in") or 300) - 30

    @staticmethod
    def _ошибка(r: httpx.Response) -> str:
        try:
            з = r.json()
            if isinstance(з, dict):
                д = з.get("detail")
                if isinstance(д, dict):
                    д = д.get("message") or д.get("why") or д.get("code") or д
                if д:
                    return str(д)[:200]
        except ValueError:
            pass
        return str(r.text)[:200]

    def call(self, method: str, path: str, body: dict | None = None, *,
             token: str | None = None, secret: bool = False):
        if secret:
            r = self._запрос(method, path, json=body,
                             headers={"X-Bot-Secret": BOT_SECRET}, timeout=60)
            if r.status_code >= 400:
                raise RuntimeError(f"платформа {r.status_code}: {self._ошибка(r)}")
            return r.json() if r.content else {}
        if token:
            r = self._запрос(method, path, json=body,
                             headers={"Authorization": "Bearer " + str(token)}, timeout=60)
            if r.status_code >= 400:
                raise RuntimeError(f"платформа {r.status_code}: {self._ошибка(r)}")
            return r.json() if r.content else {}
        if not self.bearer or time.time() > self._ttl:
            with self._замок:
                if not self.bearer or time.time() > self._ttl:
                    self._логин()
        r = self._запрос(method, path, json=body,
                         headers={"Authorization": self.bearer}, timeout=60)
        if r.status_code == 401:                        # сессия бота умерла — один раз заново
            with self._замок:
                self.bearer = ""
                self._логин()
            r = self._запрос(method, path, json=body,
                             headers={"Authorization": self.bearer}, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"платформа {r.status_code}: {self._ошибка(r)}")
        return r.json() if r.content else {}

    def скачать(self, path: str, token: str) -> tuple[bytes, str, str]:
        try:
            r = self._сеть().get(ABOP + path,
                                 headers={"Authorization": "Bearer " + str(token)},
                                 timeout=httpx.Timeout(120.0, connect=TG_CONNECT_TIMEOUT))
        except httpx.TimeoutException as ex:
            raise RuntimeError("таймаут: платформа не ответила вовремя") from ex
        except httpx.HTTPError as ex:
            raise RuntimeError(f"сеть: нет связи с платформой ({type(ex).__name__})") from ex
        if r.status_code >= 400:
            raise RuntimeError(f"платформа {r.status_code}: {self._ошибка(r)}")
        ct = r.headers.get("content-type", "application/octet-stream").split(";")[0].strip()
        имя = ""
        cd = r.headers.get("content-disposition", "")
        м = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)\"?", cd)
        if м:
            имя = unquote(м.group(1))
        return r.content, ct, имя

    def отделы(self) -> list[str]:
        когда, данные = self._отделы_кэш
        if данные and time.time() - когда < 60:
            return list(данные)
        fam = self.call("GET", "/api/families") or {}
        данные = [str(x) for x in (fam.get("families") or []) if str(x)]
        self._отделы_кэш = (time.time(), данные)
        return list(данные)


ПЛАТФОРМА = Платформа()


def вызов(method: str, path: str, body: dict | None = None, *,
          токен: str = "", секрет: bool = False):
    if секрет:
        return ПЛАТФОРМА.call(method, path, body, token="", secret=True)
    if токен:
        return ПЛАТФОРМА.call(method, path, body, token=токен)
    return ПЛАТФОРМА.call(method, path, body)


def скачать(путь: str, токен: str) -> tuple[bytes, str, str]:
    return ПЛАТФОРМА.скачать(путь, токен)


# ── шифр токена привязки в SQLite ──────────────────────────────────────────────
_КЛЮЧ_ШИФРА: bytes | None = None
_ПРЕДУПРЕЖДЕНИЕ_КЛЮЧА = False


def _ключ_шифра() -> bytes:
    global _КЛЮЧ_ШИФРА, _ПРЕДУПРЕЖДЕНИЕ_КЛЮЧА
    if _КЛЮЧ_ШИФРА is None:
        try:
            сырой = DB_KEY.encode("ascii") if DB_KEY else b""
        except UnicodeEncodeError:
            raise RuntimeError("ABOP_BOT_DB_KEY должен быть только из ASCII")
        if not сырой:
            сырой = _rnd.token_bytes(32)
            if not _ПРЕДУПРЕЖДЕНИЕ_КЛЮЧА:
                _ПРЕДУПРЕЖДЕНИЕ_КЛЮЧА = True
                print("[bot] ABOP_BOT_DB_KEY не задан — ключ случаен на процесс; "
                      "после перезапуска привязки придётся повторить", flush=True)
        _КЛЮЧ_ШИФРА = hashlib.sha256(сырой).digest()
    return _КЛЮЧ_ШИФРА


def _поток_ключ(ключ: bytes, nonce: bytes, длина: int) -> bytes:
    блоки = []
    for i in range((длина + 31) // 32):
        блоки.append(hashlib.sha256(ключ + nonce + i.to_bytes(4, "big")).digest())
    return b"".join(блоки)[:длина]


def _зашифровать(текст: str) -> str:
    if not текст:
        return ""
    ключ = _ключ_шифра()
    данные = текст.encode("utf-8")
    nonce = _rnd.token_bytes(16)
    поток = _поток_ключ(ключ, nonce, len(данные))
    шифр = bytes(a ^ b for a, b in zip(данные, поток))
    mac = hmac.new(ключ, b"mac:" + nonce + шифр, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + mac + шифр).decode("ascii")


def _расшифровать(строка: str) -> str:
    if not строка:
        return ""
    try:
        сырое = base64.urlsafe_b64decode(строка.encode("ascii"))
        nonce, mac, шифр = сырое[:16], сырое[16:48], сырое[48:]
        ключ = _ключ_шифра()
        ожидаем = hmac.new(ключ, b"mac:" + nonce + шифр, hashlib.sha256).digest()
        if not hmac.compare_digest(mac, ожидаем):
            return ""
        поток = _поток_ключ(ключ, nonce, len(шифр))
        return bytes(a ^ b for a, b in zip(шифр, поток)).decode("utf-8")
    except Exception:  # noqa: BLE001
        return ""


# ── SQLite: привязки, состояния, кэш, алиасы, пожелания по срокам ──────────────
_локальные_бд: dict[str, threading.local] = {}
_схемы_готовы: set[str] = set()
_замок_схемы = threading.Lock()

_СХЕМА = (
    """CREATE TABLE IF NOT EXISTS bindings (
        tg_id TEXT PRIMARY KEY,
        token TEXT NOT NULL DEFAULT '',
        sub TEXT NOT NULL DEFAULT '',
        username TEXT NOT NULL DEFAULT '',
        name TEXT NOT NULL DEFAULT '',
        email TEXT NOT NULL DEFAULT '',
        level TEXT NOT NULL DEFAULT 'analyst',
        department TEXT NOT NULL DEFAULT '*',
        scopes TEXT NOT NULL DEFAULT '',
        prefs TEXT NOT NULL DEFAULT '{}',
        onboarding TEXT NOT NULL DEFAULT '{}',
        created REAL NOT NULL DEFAULT 0,
        last_seen REAL NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS states (
        tg_id TEXT PRIMARY KEY,
        state TEXT NOT NULL DEFAULT '',
        data TEXT NOT NULL DEFAULT '{}',
        updated REAL NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS cache (
        tg_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        data TEXT NOT NULL DEFAULT '{}',
        updated REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (tg_id, kind)
    )""",
    """CREATE TABLE IF NOT EXISTS aliases (
        alias TEXT PRIMARY KEY,
        tg_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        ref TEXT NOT NULL,
        created REAL NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS idx_aliases_ref ON aliases(tg_id, kind, ref)",
    """CREATE TABLE IF NOT EXISTS wishes (
        rid TEXT PRIMARY KEY,
        days INTEGER NOT NULL DEFAULT 0,
        created REAL NOT NULL DEFAULT 0
    )""",
)


def db() -> sqlite3.Connection:
    путь = DB
    локальное = _локальные_бд.setdefault(путь, threading.local())
    con = getattr(локальное, "con", None)
    if con is None:
        каталог = os.path.dirname(путь)
        if каталог:
            os.makedirs(каталог, exist_ok=True)
        con = sqlite3.connect(путь, timeout=5.0, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA busy_timeout=5000")
        with _замок_схемы:
            if путь not in _схемы_готовы:
                for запрос in _СХЕМА:
                    con.execute(запрос)
                con.commit()
                _схемы_готовы.add(путь)
        локальное.con = con
    return con


def _json_или(текст, умолчание):
    try:
        з = json.loads(текст or "")
        return з if isinstance(з, (dict, list)) else умолчание
    except (ValueError, TypeError):
        return умолчание


def привязка(tg_id: str) -> dict | None:
    row = db().execute("SELECT * FROM bindings WHERE tg_id=?", (str(tg_id),)).fetchone()
    if not row:
        return None
    д = dict(row)
    токен = _расшифровать(д.pop("token", "") or "")
    if not токен:
        return None
    prefs = _json_или(д.get("prefs"), {}) if isinstance(д.get("prefs"), str) else (д.get("prefs") or {})
    онб = _json_или(д.get("onboarding"), {}) if isinstance(д.get("onboarding"), str) else (д.get("onboarding") or {})
    return {"tg_id": д["tg_id"], "токен": токен, "sub": д["sub"], "username": д["username"],
            "name": д["name"], "email": д["email"], "level": д["level"],
            "department": д["department"], "scopes": д["scopes"],
            "prefs": prefs if isinstance(prefs, dict) else {},
            "onboarding": онб if isinstance(онб, dict) else {},
            "created": д.get("created") or 0, "last_seen": д.get("last_seen") or 0}


def сохранить_привязку(tg_id: str, итог: dict) -> None:
    п = итог.get("user") or {}
    области = итог.get("scopes") or []
    prefs = итог.get("prefs") or {}
    онб = итог.get("onboarding") or {}
    сейчас = time.time()
    with db() as con:
        con.execute(
            "INSERT OR REPLACE INTO bindings(tg_id,token,sub,username,name,email,level,"
            "department,scopes,prefs,onboarding,created,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(tg_id), _зашифровать(str(итог.get("token") or "")),
             str(п.get("sub") or ""), str(п.get("username") or ""),
             str(п.get("name") or п.get("display") or ""), str(п.get("email") or ""),
             str(п.get("level") or "analyst"), str(п.get("department") or "*"),
             ",".join(str(x) for x in области),
             json.dumps(prefs, ensure_ascii=False), json.dumps(онб, ensure_ascii=False),
             сейчас, сейчас))


def обновить_привязку(tg_id: str, *, prefs: dict | None = None,
                      onboarding: dict | None = None, user: dict | None = None) -> None:
    поля: list[str] = []
    значения: list = []
    if prefs is not None:
        поля.append("prefs=?")
        значения.append(json.dumps(prefs, ensure_ascii=False))
    if onboarding is not None:
        поля.append("onboarding=?")
        значения.append(json.dumps(onboarding, ensure_ascii=False))
    if user:
        for ключ in ("name", "email", "username", "sub", "level", "department"):
            if ключ in user:
                поля.append(f"{ключ}=?")
                значения.append(str(user.get(ключ) or ""))
    if not поля:
        return
    значения.append(str(tg_id))
    with db() as con:
        con.execute(f"UPDATE bindings SET {', '.join(поля)} WHERE tg_id=?", значения)


def удалить_привязку(tg_id: str) -> None:
    with db() as con:
        con.execute("DELETE FROM bindings WHERE tg_id=?", (str(tg_id),))
        con.execute("DELETE FROM states WHERE tg_id=?", (str(tg_id),))


def состояние(tg_id: str) -> tuple[str, dict]:
    row = db().execute("SELECT state, data FROM states WHERE tg_id=?", (str(tg_id),)).fetchone()
    if not row:
        return "", {}
    д = _json_или(row["data"], {})
    return str(row["state"] or ""), д if isinstance(д, dict) else {}


def поставить_состояние(tg_id: str, state: str, data: dict | None = None) -> None:
    with db() as con:
        con.execute("INSERT OR REPLACE INTO states(tg_id,state,data,updated) VALUES(?,?,?,?)",
                    (str(tg_id), state, json.dumps(data or {}, ensure_ascii=False), time.time()))


def сбросить_состояние(tg_id: str) -> None:
    with db() as con:
        con.execute("DELETE FROM states WHERE tg_id=?", (str(tg_id),))


def кэш_положить(tg_id: str, вид: str, данные: dict) -> None:
    with db() as con:
        con.execute("INSERT OR REPLACE INTO cache(tg_id,kind,data,updated) VALUES(?,?,?,?)",
                    (str(tg_id), вид, json.dumps(данные, ensure_ascii=False), time.time()))


def кэш_взять(tg_id: str, вид: str) -> dict | None:
    row = db().execute("SELECT data FROM cache WHERE tg_id=? AND kind=?",
                       (str(tg_id), вид)).fetchone()
    if not row:
        return None
    з = _json_или(row["data"], {})
    return з if isinstance(з, dict) else None


def алиас(tg_id: str, вид: str, ссылка: str) -> str:
    """Короткий стабильный ключ для callback_data (8 hex); живёт в SQLite бота."""
    tg_id, ссылка = str(tg_id), str(ссылка)
    row = db().execute("SELECT alias FROM aliases WHERE tg_id=? AND kind=? AND ref=?",
                       (tg_id, вид, ссылка)).fetchone()
    if row:
        return str(row["alias"])
    for _ in range(8):
        а = _rnd.token_hex(4)
        try:
            with db() as con:
                con.execute("INSERT INTO aliases(alias,tg_id,kind,ref,created) VALUES(?,?,?,?,?)",
                            (а, tg_id, вид, ссылка, time.time()))
            return а
        except sqlite3.IntegrityError:
            continue
    а = _rnd.token_hex(8)
    with db() as con:
        con.execute("INSERT OR REPLACE INTO aliases(alias,tg_id,kind,ref,created) VALUES(?,?,?,?,?)",
                    (а, tg_id, вид, ссылка, time.time()))
    return а


def из_алиаса(tg_id: str, а: str, вид: str) -> str | None:
    row = db().execute("SELECT ref FROM aliases WHERE alias=? AND tg_id=? AND kind=?",
                       (str(а), str(tg_id), вид)).fetchone()
    return str(row["ref"]) if row else None


def запомнить_срок(rid: str, days: int) -> None:
    with db() as con:
        con.execute("INSERT OR REPLACE INTO wishes(rid,days,created) VALUES(?,?,?)",
                    (str(rid), int(days), time.time()))


def желаемый_срок(rid: str) -> int:
    row = db().execute("SELECT days FROM wishes WHERE rid=?", (str(rid),)).fetchone()
    return int(row["days"]) if row else 0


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
        except httpx.HTTPError as ex:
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
        if method == "editMessageText" and "message is not modified" in r.text:
            return {}
        print("[bot] tg", method, r.status_code, r.text[:200], flush=True)
        return {}
    try:
        return r.json()
    except ValueError:
        return {}


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""))


def kb(*строки) -> dict:
    """inline-клавиатура: строки кнопок; кнопка = (текст, callback_data) или (текст, url, "url")."""
    клав = []
    for строка in строки:
        ряд = []
        for кнопка in строка:
            if not кнопка:
                continue
            if len(кнопка) >= 3 and кнопка[2] == "url":
                ряд.append({"text": кнопка[0], "url": кнопка[1]})
            else:
                ряд.append({"text": кнопка[0], "callback_data": кнопка[1]})
        if ряд:
            клав.append(ряд)
    return {"inline_keyboard": клав}


def force() -> dict:
    """«Модальное поле» Telegram: кнопка Ответить под сообщением-подсказкой."""
    return {"force_reply": True}


def say(chat: str, текст: str, разметка: dict | None = None):
    отв = tg("sendMessage", chat_id=chat, text=текст, parse_mode="HTML",
             reply_markup=разметка)
    try:
        return (отв or {}).get("result", {}).get("message_id")
    except AttributeError:
        return None


def edit(chat: str, mid, текст: str, разметка: dict | None = None) -> None:
    if not mid:
        say(chat, текст, разметка)
        return
    tg("editMessageText", chat_id=chat, message_id=mid, text=текст, parse_mode="HTML",
       reply_markup=разметка)


def delete_message(chat: str, mid) -> None:
    if mid:
        tg("deleteMessage", chat_id=chat, message_id=mid)


def send_document(chat: str, имя: str, данные: bytes, подпись: str = "",
                  разметка: dict | None = None) -> bool:
    адрес = f"{TG_API}{_token}/sendDocument"
    клиент = _tg_клиент()
    таймаут = httpx.Timeout(60.0, connect=TG_CONNECT_TIMEOUT)
    файлы = {"document": (имя or "file.bin", данные, "application/octet-stream")}
    поля = {"chat_id": str(chat)}
    if подпись:
        поля["caption"] = подпись[:1024]
        поля["parse_mode"] = "HTML"
    if разметка:
        поля["reply_markup"] = json.dumps(разметка, ensure_ascii=False)
    for попытка in range(3):
        try:
            r = клиент.post(адрес, data=поля, files=файлы, timeout=таймаут)
            break
        except (httpx.ConnectError, httpx.ConnectTimeout) as ex:
            if попытка == 2:
                print("[bot] tg sendDocument сеть:", type(ex).__name__, flush=True)
                return False
            time.sleep(0.2 * (попытка + 1))
            if попытка == 1:
                threading.Thread(target=_настроить_сеть_telegram, args=(True,),
                                 daemon=True).start()
        except httpx.HTTPError as ex:
            print("[bot] tg sendDocument ошибка:", type(ex).__name__, flush=True)
            return False
    if r.status_code != 200:
        print("[bot] tg sendDocument", r.status_code, r.text[:200], flush=True)
        return False
    return True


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


# ── форматирование ─────────────────────────────────────────────────────────────
def _сокр(текст, предел: int = 120) -> str:
    т = re.sub(r"\s+", " ", str(текст if текст is not None else "")).strip()
    return т if len(т) <= предел else т[:предел - 1].rstrip() + "…"


def _имя(п: dict) -> str:
    п = п or {}
    return str(п.get("name") or п.get("display") or п.get("username") or п.get("sub") or "пользователь")


def _роль(уровень: str) -> str:
    return РОЛЬ_РУС.get(str(уровень or ""), str(уровень or "аналитик"))


def _отдел(отд: str) -> str:
    о = str(отд or "").strip()
    return "вся организация" if о in ("", "*") else о


def дата_мск(значение) -> str:
    if значение in (None, ""):
        return "—"
    дт = None
    if isinstance(значение, (int, float)):
        дт = datetime.fromtimestamp(float(значение), tz=timezone.utc)  # noqa: UP017
    else:
        с = str(значение).strip()
        if с.endswith("Z"):
            с = с[:-1] + "+00:00"
        try:
            дт = datetime.fromisoformat(с)
        except ValueError:
            try:
                дт = datetime.fromtimestamp(float(с), tz=timezone.utc)  # noqa: UP017
            except (ValueError, OSError):
                return str(значение)[:16]
    if дт.tzinfo is None:
        дт = дт.replace(tzinfo=timezone.utc)  # noqa: UP017
    return дт.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m %H:%M")


def _руб(з) -> str:
    try:
        ч = float(з)
    except (TypeError, ValueError):
        return "—"
    if abs(ч) < 0.005:
        return "0 ₽"
    if abs(ч) >= 100:
        return f"{ч:,.0f}".replace(",", " ") + " ₽"
    return f"{ч:,.2f}".replace(",", " ").replace(".", ",") + " ₽"


def _размер(n) -> str:
    try:
        ч = float(n)
    except (TypeError, ValueError):
        return "—"
    if ч < 1024:
        return f"{int(ч)} Б"
    if ч < 1024 * 1024:
        return f"{ч / 1024:.0f} КБ"
    return f"{ч / (1024 * 1024):.1f} МБ"


def _короткий_ид(ид: str) -> str:
    с = str(ид or "")
    return с if len(с) <= 14 else с[:10] + "…"


def _значение(v, предел: int = 200) -> str:
    if v is None or v == "":
        return "—"
    if isinstance(v, (dict, list)):
        return _сокр(json.dumps(v, ensure_ascii=False, default=str), предел)
    if isinstance(v, bool):
        return "да" if v else "нет"
    return _сокр(v, предел)


def _из_html(текст: str) -> str:
    т = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", str(текст or ""))
    т = re.sub(r"<[^>]+>", " ", т)
    return html.unescape(т)


def _сетка(кнопки: list[tuple[str, str]], по: int = 2) -> list[list[tuple[str, str]]]:
    return [кнопки[i:i + по] for i in range(0, len(кнопки), по)]


def _инт(з, по_умолчанию: int = 0) -> int:
    try:
        return int(str(з).strip())
    except (TypeError, ValueError):
        return по_умолчанию


# ── ошибки платформы: карточка «что случилось + что делать + Повторить» ────────
def _код_ошибки(ex: Exception) -> int:
    м = re.search(r"платформа (\d{3})", str(ex))
    return int(м.group(1)) if м else 0


def _ошибка_карточка(что: str, ex: Exception, повтор_cb: str | None = None,
                     ) -> tuple[str, dict]:
    код = _код_ошибки(ex)
    if код == 401:
        return (("<b>Доступ к боту больше не действует</b>\n\n"
                 "Привязка отозвана или права изменились. Получите новое приглашение "
                 "у администратора и откройте ссылку заново."),
                kb([("Помощь", "help")]))
    if код == 403:
        return (f"<b>Недостаточно прав</b>\n\n{esc(_сокр(str(ex), 160))}",
                kb([("Рабочий стол", "menu")]))
    ряды: list[list[tuple]] = []
    if повтор_cb:
        ряды.append([("Повторить", повтор_cb)])
    ряды.append([("Рабочий стол", "menu")])
    if код == 429:
        return ("<b>Слишком часто</b>\n\nПлатформа просит подождать минуту и повторить.",
                kb(*ряды))
    if код == 404:
        return (f"<b>Не найдено</b>\n\n{esc(что)} — запись не найдена или уже удалена.",
                kb(*ряды))
    причина = str(ex).lower()
    if (isinstance(ex, (httpx.TimeoutException, TimeoutError))
            or "timed out" in причина or "таймаут" in причина or "timeout" in причина):
        текст = (f"<b>Не получилось: {esc(что)}</b>\n\n"
                 "Платформа не ответила вовремя. Данные не потеряны — попробуйте ещё раз.")
    elif isinstance(ex, httpx.ConnectError) or причина.startswith("сеть:"):
        текст = (f"<b>Не получилось: {esc(что)}</b>\n\n"
                 "Нет связи с платформой. Проверьте её доступность и повторите.")
    else:
        текст = (f"<b>Не получилось: {esc(что)}</b>\n\n"
                 f"{esc(_сокр(str(ex), 180))}\n\nПопробуйте ещё раз. "
                 "Если повторяется — сообщите администратору.")
    return (текст, kb(*ряды))


def _ответ_ошибкой(chat: str, mid, что: str, ex: Exception, повтор_cb: str | None = None) -> None:
    код = _код_ошибки(ex)
    if повтор_cb and код and код not in (429, 500, 502, 503, 504):
        повтор_cb = None
    текст, разметка = _ошибка_карточка(что, ex, повтор_cb)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _платформа(прив: dict, method: str, path: str, body: dict | None = None, *,
               tg_id: str = ""):
    try:
        return вызов(method, path, body, токен=str(прив.get("токен") or ""))
    except RuntimeError as ex:
        if _код_ошибки(ex) == 401 and tg_id:
            удалить_привязку(tg_id)
        raise


def _скачать_платформа(прив: dict, path: str, tg_id: str) -> tuple[bytes, str, str]:
    try:
        return скачать(path, str(прив.get("токен") or ""))
    except RuntimeError as ex:
        if _код_ошибки(ex) == 401 and tg_id:
            удалить_привязку(tg_id)
        raise


def _тихий_get(прив: dict, path: str, tg_id: str):
    try:
        return _платформа(прив, "GET", path, tg_id=tg_id)
    except RuntimeError as ex:
        if _код_ошибки(ex) == 401:
            raise
        return None


def _области(прив: dict) -> set[str]:
    return {x.strip() for x in str((прив or {}).get("scopes") or "").split(",") if x.strip()}


def _отказ_доступа_карточка() -> tuple[str, dict]:
    return ("<b>Недоступно</b>\n\nЭто действие доступно администратору.",
            kb([("Рабочий стол", "menu")]))


def _отказ_доступа(chat: str, mid=None) -> None:
    текст, разметка = _отказ_доступа_карточка()
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


# ── привязка Telegram по одноразовому паролю ──────────────────────────────────
def _объяснение_приглашения(chat: str, mid=None) -> None:
    текст = ("<b>ABOP · Telegram-бот</b>\n\n"
             "Бот работает по личному приглашению администратора. Ссылка приходит на рабочую "
             "почту — откройте её и введите одноразовый пароль из письма.\n\n"
             "Уже привязаны? Откройте /menu.")
    разметка = kb([("Помощь", "help")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _карточка_ожидания_пароля(имя: str, маска: str, минуты) -> tuple[str, dict]:
    текст = ("<b>ABOP · Подключение</b>\n\n"
             "<b>Шаг 1 из 2 · Подтвердите личность</b>\n\n"
             f"Здравствуйте, {esc(имя)}.\n"
             f"Пароль отправлен на {esc(маска)}. Он действует {esc(минуты)} минут — "
             "введите его следующим сообщением.\n\n"
             "Пароль одноразовый: бот сразу удалит сообщение и никуда его не запишет.")
    разметка = kb([("Выслать ещё раз", "bind:resend")], [("Я не открывал(а)", "bind:notme")])
    return текст, разметка


def _сбой_привязки(ex: Exception) -> tuple[str, dict]:
    if _код_ошибки(ex) == 429:
        текст = ("<b>ABOP · Подключение</b>\n\n"
                 "<b>Слишком часто</b>\n\nПодождите минуту и нажмите «Выслать ещё раз».")
    else:
        текст = ("<b>ABOP · Подключение</b>\n\n"
                 "<b>Не получилось связаться с платформой</b>\n\n"
                 f"{esc(_сокр(str(ex), 160))}\n\nНажмите «Выслать ещё раз» и попробуйте снова.")
    return текст, kb([("Выслать ещё раз", "bind:resend")], [("Я не открывал(а)", "bind:notme")])


def _отказ_привязки(chat: str, итог: dict, invite: str, ник: str, mid) -> None:
    код = str(итог.get("code") or "")
    if код in ("too_often", "mail_failed"):
        if код == "too_often":
            текст = ("<b>ABOP · Подключение</b>\n\n<b>Слишком часто</b>\n\n"
                     "Подождите минуту и нажмите «Выслать ещё раз».")
        else:
            текст = ("<b>ABOP · Подключение</b>\n\n<b>Письмо не ушло</b>\n\n"
                     "Попробуйте «Выслать ещё раз». Если повторяется — сообщите администратору.")
        разметка = kb([("Выслать ещё раз", "bind:resend")], [("Я не открывал(а)", "bind:notme")])
        поставить_состояние(chat, "bind", {"invite": invite, "username": ник, "mid": int(mid or 0)})
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    постоянные = {
        "invalid": "Ссылка недействительна — возможно, скопирована не целиком.",
        "revoked": "Приглашение отозвано администратором.",
        "used": "Приглашение уже использовано.",
        "expired": "Срок ссылки истёк — приглашение действует 72 часа.",
        "locked_other": "Ссылка уже открыта в другом Telegram-аккаунте.",
        "activation_failed": "Активация не подтверждена. Администратору нужно проверить учётную запись.",
    }
    сбросить_состояние(chat)
    if код in постоянные:
        текст = ("<b>Ссылка больше не действует</b>\n\n"
                 f"{постоянные[код]}\n\nПопросите у администратора новое приглашение.")
    else:
        причина = str(итог.get("message") or "приглашение сейчас нельзя открыть.")
        текст = ("<b>Не получилось открыть приглашение</b>\n\n"
                 f"{esc(причина)}\n\nПопросите у администратора новое приглашение.")
    разметка = kb([("Помощь", "help")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _начать_привязку(chat: str, invite: str, ник: str = "", mid=None) -> None:
    try:
        итог = вызов("POST", f"/api/bot/invites/{invite}/begin",
                     {"tg_id": str(chat), "tg_username": ник}, секрет=True)
    except RuntimeError as ex:
        поставить_состояние(chat, "bind", {"invite": invite, "username": ник, "mid": int(mid or 0)})
        текст, разметка = _сбой_привязки(ex)
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    итог = итог if isinstance(итог, dict) else {}
    if not итог.get("ok"):
        _отказ_привязки(chat, итог, invite, ник, mid)
        return
    текст, разметка = _карточка_ожидания_пароля(
        итог.get("name") or "коллега", итог.get("email_mask") or "почта из профиля",
        итог.get("expires_min") or 15)
    if mid:
        edit(chat, mid, текст, разметка)
        новый_mid = mid
    else:
        новый_mid = say(chat, текст, разметка) or 0
    поставить_состояние(chat, "bind", {"invite": invite, "username": ник,
                                        "mid": int(новый_mid or 0)})


def _обработать_start(chat: str, msg: dict) -> None:
    текст = str(msg.get("text") or "").strip()
    части = текст.split(maxsplit=1)
    payload = части[1].strip() if len(части) > 1 else ""
    ник = str((msg.get("from") or {}).get("username") or "")[:64]
    if payload:
        _начать_привязку(chat, payload, ник)
        return
    сбросить_состояние(chat)
    _меню(chat, None, привязка(chat))


def _ввести_пароль(chat: str, msg: dict, сд: dict) -> None:
    delete_message(chat, msg.get("message_id"))
    пароль = str(msg.get("text") or "").strip()
    if not пароль:
        return
    invite = str(сд.get("invite") or "")
    mid = int(сд.get("mid") or 0) or None
    if not invite:
        сбросить_состояние(chat)
        _объяснение_приглашения(chat, mid)
        return
    try:
        итог = вызов("POST", f"/api/bot/invites/{invite}/verify",
                     {"tg_id": str(chat), "password": пароль}, секрет=True)
    except RuntimeError as ex:
        текст, разметка = _сбой_привязки(ex)
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    итог = итог if isinstance(итог, dict) else {}
    if итог.get("ok"):
        сохранить_привязку(chat, итог)
        сбросить_состояние(chat)
        п = итог.get("user") or {}
        имя = п.get("name") or п.get("display") or п.get("username") or "пользователь"
        текст = ("<b>ABOP · Аккаунт привязан</b>\n\n"
                 f"{esc(имя)}\n{esc(_роль(п.get('level')))} · {esc(_отдел(п.get('department')))}")
        текст += ("\n\nВ тонком клиенте используйте логин и пароль ABOP, не код из письма. Coder не требуется. "
                  "Если вашей роли положено пространство — оно уже собирается, кнопка ниже.")
        разметка = kb([ТОНКИЙ_КЛИЕНТ], [("Пространство", "space"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        прив = привязка(chat)
        if прив:
            прив["term"] = итог.get("term") if isinstance(итог.get("term"), dict) else None
            # Срок привязки называет сам человек (G9): сразу после пароля — лестница. Ответ платформы
            # здесь не нужен (срок уже в ответе verify), поэтому отказ по сети онбординг не ломает.
            try:
                _срок_карточка(chat, None, прив, вопрос=True)
            except Exception:              # noqa: BLE001 — вопрос о сроке не повод ронять приветствие
                pass
        онб = (прив or {}).get("onboarding") or {}
        if прив and not онб.get("done"):
            _онбординг(chat, None, прив)
        else:
            _рабочий_стол(chat, None, прив)
        return
    код = str(итог.get("code") or "")
    if код == "wrong":
        осталось = итог.get("attempts_left")
        текст = ("<b>ABOP · Подключение</b>\n\n<b>Неверный пароль</b>\n\n"
                 f"Осталось попыток: {esc(осталось if осталось is not None else '—')}. "
                 "Введите пароль ещё раз.")
        разметка = kb([("Выслать ещё раз", "bind:resend")], [("Я не открывал(а)", "bind:notme")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    if код == "no_password":
        текст = ("<b>ABOP · Подключение</b>\n\nПароль ещё не отправлен. "
                 "Нажмите «Выслать ещё раз».")
        разметка = kb([("Выслать ещё раз", "bind:resend")], [("Я не открывал(а)", "bind:notme")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    if код == "password_expired":
        текст = ("<b>ABOP · Подключение</b>\n\nСрок пароля истёк. "
                 "Нажмите «Выслать ещё раз» — придёт новый пароль на 15 минут.")
        разметка = kb([("Выслать ещё раз", "bind:resend")], [("Я не открывал(а)", "bind:notme")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    if код == "locked":
        текст = ("<b>ABOP · Подключение</b>\n\nПопытки закончились. "
                 "Нажмите «Выслать ещё раз» — придёт новый пароль.")
        разметка = kb([("Выслать ещё раз", "bind:resend")], [("Я не открывал(а)", "bind:notme")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    if код == "conflict":
        сбросить_состояние(chat)
        текст = ("<b>Этот Telegram уже привязан к другому сотруднику</b>\n\n"
                 "Сообщите администратору — он отзовёт старую привязку и выдаст новое приглашение.")
        разметка = kb([("Помощь", "help")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    _отказ_привязки(chat, итог, invite, str(сд.get("username") or ""), mid)


# ── онбординг ──────────────────────────────────────────────────────────────────
def _режим_рус(mode: str) -> str:
    return {"all": "всё важное", "decisions": "только решения", "off": "выключено"}.get(
        str(mode or "all"), str(mode or "всё важное"))


def _изменить_настройки(прив: dict, *, prefs: dict | None = None,
                        onboarding: dict | None = None) -> tuple[dict, dict]:
    тело: dict = {}
    if prefs is not None:
        тело["prefs"] = prefs
    if onboarding is not None:
        тело["onboarding"] = onboarding
    отв = _платформа(прив, "PATCH", "/api/bot/me", тело, tg_id=str(прив.get("tg_id") or ""))
    отв = отв if isinstance(отв, dict) else {}
    новые_prefs = отв.get("prefs") if isinstance(отв.get("prefs"), dict) else (prefs or прив.get("prefs") or {})
    новое_онб = отв.get("onboarding") if isinstance(отв.get("onboarding"), dict) else (
        onboarding or прив.get("onboarding") or {})
    tgid = str(прив.get("tg_id") or "")
    if tgid:
        обновить_привязку(tgid, prefs=новые_prefs, onboarding=новое_онб)
    прив["prefs"] = новые_prefs
    прив["onboarding"] = новое_онб
    return новые_prefs, новое_онб


def _отметить_шаг(прив: dict, шаг: str) -> dict:
    онб = dict(прив.get("onboarding") or {})
    шаги = dict(онб.get("steps") or {})
    if шаги.get(шаг):
        return онб
    шаги[шаг] = True
    онб["steps"] = шаги
    _, новое = _изменить_настройки(прив, onboarding=онб)
    return новое


def _обновить_из_me(chat: str, прив: dict) -> None:
    отв = _платформа(прив, "GET", "/api/bot/me", tg_id=chat)
    отв = отв if isinstance(отв, dict) else {}
    п = отв.get("user") if isinstance(отв.get("user"), dict) else {}
    prefs = отв.get("prefs") if isinstance(отв.get("prefs"), dict) else None
    онб = отв.get("onboarding") if isinstance(отв.get("onboarding"), dict) else None
    бот = отв.get("bot") if isinstance(отв.get("bot"), dict) else {}
    if isinstance(бот.get("term"), dict):
        прив["term"] = бот["term"]
    if isinstance(бот.get("scopes"), list):
        строка = ",".join(str(x) for x in бот["scopes"])
        with db() as con:
            con.execute("UPDATE bindings SET scopes=? WHERE tg_id=?", (строка, chat))
        прив["scopes"] = строка
    if prefs is not None:
        прив["prefs"] = prefs
    if онб is not None:
        прив["onboarding"] = онб
    user = {к: п[к] for к in ("name", "display", "email", "username", "sub", "level", "department")
            if п.get(к) not in (None, "")}
    if "display" in user and "name" not in user:
        user["name"] = user["display"]
    if user:
        обновить_привязку(chat, prefs=prefs, onboarding=онб, user=user)
        for к in ("name", "email", "username", "sub", "level", "department"):
            if к in user:
                прив[к] = user[к]


def _онбординг(chat: str, mid=None, прив: dict | None = None) -> None:
    прив = прив or привязка(chat)
    if not прив:
        _объяснение_приглашения(chat, mid)
        return
    онб = прив.get("onboarding") or {}
    шаги = онб.get("steps") or {}
    def галочка(к: str) -> str:
        return "✓" if шаги.get(к) else "○"
    все_готово = all(bool(шаги.get(к)) for к in ("password", "totp", "notify"))
    текст = ("<b>ABOP · Настройка</b>\n\n"
             f"{esc(_имя(прив))}, осталось три коротких шага — потом откроется рабочий стол.\n\n"
             f"{галочка('password')} 1. Пароль — вход в веб-версию\n"
             f"{галочка('totp')} 2. 2FA — защита учётной записи\n"
             f"{галочка('notify')} 3. Уведомления — о чём писать боту\n\n"
             "Можно пропустить и вернуться позже командой /menu.")
    последняя = [("Продолжить", "ob:done")] if все_готово else [("Пропустить", "ob:skip")]
    разметка = kb([(f"{галочка('password')} Пароль", "ob:pwd")],
                  [(f"{галочка('totp')} 2FA", "ob:2fa")],
                  [(f"{галочка('notify')} Уведомления", "ob:notify")],
                  последняя)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _ob_pwd(chat: str, mid, прив: dict) -> None:
    try:
        дост = _платформа(прив, "GET", "/api/me/access", tg_id=chat)
        _отметить_шаг(прив, "password")
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Настройка пароля", ex, "ob:pwd")
        return
    url = str((дост or {}).get("account_url") or ABOP_WEB) if isinstance(дост, dict) else ABOP_WEB
    текст = ("<b>Пароль для входа</b>\n\n"
             "Откройте ABOP и войдите своей учётной записью. Если пароль забыт — смените его "
             "в профиле по ссылке ниже.\n\n"
             "Пароль в чат не вводится и ботом не хранится. Шаг отмечен выполненным.")
    разметка = kb([("Открыть ABOP", url, "url")], [("Готово", "ob:back")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _ob_2fa(chat: str, mid, прив: dict) -> None:
    try:
        дост = _платформа(прив, "GET", "/api/me/access", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Проверка 2FA", ex, "ob:2fa")
        return
    дост = дост if isinstance(дост, dict) else {}
    два = дост.get("twofa") if isinstance(дост.get("twofa"), dict) else {}
    url = str(дост.get("account_url") or ABOP_WEB)
    if два.get("on"):
        try:
            _отметить_шаг(прив, "totp")
        except RuntimeError as ex:
            _ответ_ошибкой(chat, mid, "Настройка 2FA", ex, "ob:2fa")
            return
        текст = ("<b>Двухфакторная защита</b>\n\n"
                 "Двухфакторная защита уже включена — шаг засчитан.")
        разметка = kb([("Открыть ABOP", url, "url")], [("Готово", "ob:back")])
    else:
        текст = ("<b>Двухфакторная защита</b>\n\n"
                 "Включите приложение-аутентификатор в профиле ABOP. Это защищает вход "
                 "и доступ к данным.\n\n"
                 "После настройки нажмите «Проверить».")
        разметка = kb([("Открыть ABOP", url, "url")], [("Проверить", "ob:2fa"),
                                                       ("Назад", "ob:back")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _ob_notify(chat: str, mid, прив: dict) -> None:
    текст = ("<b>Уведомления в Telegram</b>\n\n"
             "Выберите, о чём боту писать:\n"
             "• Всё важное — находки, подтверждения, прогоны, заявки и отчёты\n"
             "• Только решения — то, что ждёт вашего решения\n"
             "• Выключить — бот молчит, пока вы не откроете его сами")
    разметка = kb([("Всё важное", "ob:m:all"), ("Только решения", "ob:m:decisions")],
                  [("Выключить", "ob:m:off")],
                  [("Назад", "ob:back")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _ob_mode(chat: str, mid, прив: dict, mode: str) -> None:
    if mode not in ("all", "decisions", "off"):
        mode = "all"
    prefs = dict(прив.get("prefs") or {})
    prefs["mode"] = mode
    онб = dict(прив.get("onboarding") or {})
    шаги = dict(онб.get("steps") or {})
    шаги["notify"] = True
    онб["steps"] = шаги
    try:
        _изменить_настройки(прив, prefs=prefs, onboarding=онб)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Настройка уведомлений", ex, f"ob:m:{mode}")
        return
    текст = ("<b>Уведомления</b>\n\n"
             f"Режим: {esc(_режим_рус(mode))}.\n"
             "Поменять можно в любой момент командой /notify.")
    разметка = kb([("Продолжить", "ob:back")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _ob_finish(chat: str, mid, прив: dict) -> None:
    онб = dict(прив.get("onboarding") or {})
    онб["done"] = True
    try:
        _изменить_настройки(прив, onboarding=онб)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Завершение настройки", ex, "ob:skip")
        return
    _рабочий_стол(chat, mid, прив)


# ── напоминание о незаконченной настройке (одно, через 24 часа) ───────────────
НАПОМИНАНИЕ_ЧЕРЕЗ = 24 * 3600
ПЕРИОД_НАПОМИНАНИЙ = 300
_ШАГИ_ОНБОРДИНГА_РУС = (
    ("password", "Пароль — вход в веб-версию"),
    ("totp", "2FA — защита учётной записи"),
    ("notify", "Уведомления — о чём писать боту"),
)


def _нужно_напоминание(онб: dict, создано: float, сейчас: float) -> bool:
    if not isinstance(онб, dict) or онб.get("done") or онб.get("reminded"):
        return False
    return bool(создано) and сейчас - float(создано) >= НАПОМИНАНИЕ_ЧЕРЕЗ


def _напоминание_текст(прив: dict, онб: dict) -> str:
    шаги = онб.get("steps") or {}
    строки = [f"○ {назв}" for ключ, назв in _ШАГИ_ОНБОРДИНГА_РУС if not шаги.get(ключ)]
    return ("<b>ABOP · Настройка не закончена</b>\n\n"
            f"{esc(_имя(прив))}, вы начали настройку бота, но не прошли шаги:\n"
            + "\n".join(строки) + "\n\n"
            "Это напоминание одно — больше не потревожим. Вернуться или пропустить: /menu.")


def напомнить_о_онбординге(сейчас: float | None = None) -> int:
    """Одно напоминание в личный чат через 24 часа после привязки, если настройка не закончена.
    Отметка `reminded` живёт в onboarding привязки (как и остальной прогресс), плюс локальная
    копия в SQLite — чтобы рестарт бота не прислал напоминание второй раз."""
    сейчас = time.time() if сейчас is None else float(сейчас)
    строки = db().execute("SELECT tg_id, onboarding, created FROM bindings").fetchall()
    отправлено = 0
    for строка in строки:
        tgid = str(строка["tg_id"] or "")
        онб = _json_или(строка["onboarding"], {})
        if not isinstance(онб, dict) or not _нужно_напоминание(
                онб, float(строка["created"] or 0), сейчас):
            continue
        прив = привязка(tgid)
        if not прив:
            continue
        mid = say(tgid, _напоминание_текст(прив, онб),
                  kb([("Продолжить настройку", "ob:back"), ("Пропустить", "ob:skip")]))
        if not mid:
            continue                       # Telegram не принял — попробуем в следующий обход
        отправлено += 1
        новое = {**онб, "reminded": True}
        try:
            _изменить_настройки(прив, onboarding=новое)
        except RuntimeError as ex:
            print("[bot] напоминание: отметка на платформе не сохранена:",
                  _очистить_токен(str(ex))[:120], flush=True)
            if привязка(tgid):
                обновить_привязку(tgid, onboarding=новое)
    return отправлено


def _цикл_напоминаний() -> None:
    while True:
        try:
            отправлено = напомнить_о_онбординге()
            if отправлено:
                print(f"[bot] напоминаний о настройке: {отправлено}", flush=True)
        except Exception as ex:  # noqa: BLE001 — напоминания не валят бота
            print("[bot] напоминания:", type(ex).__name__,
                  _очистить_токен(str(ex))[:160], flush=True)
        time.sleep(ПЕРИОД_НАПОМИНАНИЙ)


# ── рабочий стол, профиль, помощь, отвязка ────────────────────────────────────
def _меню(chat: str, mid=None, прив: dict | None = None) -> None:
    прив = прив or привязка(chat)
    if not прив:
        _объяснение_приглашения(chat, mid)
        return
    онб = прив.get("onboarding") or {}
    if not онб.get("done"):
        _онбординг(chat, mid, прив)
        return
    _рабочий_стол(chat, mid, прив)


def _рабочий_стол(chat: str, mid=None, прив: dict | None = None) -> None:
    прив = прив or привязка(chat)
    if not прив:
        _объяснение_приглашения(chat, mid)
        return
    try:
        inб = _тихий_get(прив, "/api/inbox", chat)
        inб = inб if isinstance(inб, dict) else {}
        решений = len(inб.get("находки") or []) + len(inб.get("заявки") or [])
        if not inб:
            хит = _тихий_get(прив, "/api/hitl/queue?mine=1", chat)
            if isinstance(хит, dict):
                решений = int(хит.get("всего") if хит.get("всего") is not None
                              else len(хит.get("queue") or []))
        прогонов = 0
        р = _тихий_get(прив, "/api/runs?limit=100", chat)
        if isinstance(р, dict):
            прогонов = len(р.get("running") or [])
        заявок = 0
        п = _тихий_get(прив, "/api/rights/me", chat)
        if isinstance(п, dict):
            заявок = _инт(п.get("requests_open"))
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Рабочий стол", ex, "menu")
        return
    текст = ("<b>ABOP · Рабочий стол</b>\n\n"
             f"{esc(_имя(прив))} · {esc(_роль(прив.get('level')))} · "
             f"{esc(_отдел(прив.get('department')))}\n"
             f"Ждёт вашего решения: {решений}\n"
             f"Мои прогоны: {прогонов} · Права: {заявок}")
    ряды: list[list[tuple]] = [
        [("Ждёт решения · " + str(решений), "in:home"), ("Прогоны · " + str(прогонов), "runs")],
        [("Права · " + str(заявок), "rights"), ("Профиль", "profile")],
        [ТОНКИЙ_КЛИЕНТ],
        [("Пространство", "space"), ("Отчёты", "reports")],
        [("Уведомления", "notify"), ("Помощь", "help")],
    ]
    области = _области(прив)
    if "admin_users" in области:
        ряды.append([("Пользователи", "l:0:0:0")])
    if "admin_invites" in области:
        ряды.append([("Пригласить", "iv:new"), ("Приглашения", "inv")])
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _профиль(chat: str, mid, прив: dict) -> None:
    try:
        _обновить_из_me(chat, прив)
    except RuntimeError as ex:
        if _код_ошибки(ex) == 401:
            _ответ_ошибкой(chat, mid, "Профиль", ex)
            return
    пред = прив.get("prefs") or {}
    текст = ("<b>Профиль</b>\n\n"
             f"{esc(_имя(прив))}\n"
             f"{esc(_роль(прив.get('level')))} · {esc(_отдел(прив.get('department')))}\n"
             f"{esc(прив.get('email') or '—')}\n\n"
             f"Привязка создана {esc(дата_мск(прив.get('created')))}, "
             f"действует {_срок_строкой(прив.get('term'))}.\n"
             f"Уведомления: {esc(_режим_рус(пред.get('mode') or 'all'))}.")
    разметка = kb([("Открыть ABOP", ABOP_WEB, "url")],
                  [("Пространство", "space"), ("Уведомления", "notify")],
                  [("Срок привязки", "term"), ("Отвязать Telegram", "unbind")],
                  [("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


# ── срок привязки: называет человек, продление — пока привязка жива (G9) ─────────────────────

ЛЕСТНИЦА_СРОКА = (30, 90, 180, 365)


def _срок_строкой(term) -> str:
    """«до 20.03.2026 (осталось 30 дней)» по ответу платформы; срока нет — «—»."""
    if not isinstance(term, dict) or not term.get("till"):
        return "—"
    до = str(term["till"])
    дней = _инт(term.get("days_left"), -1)
    остаток = "" if дней < 0 else f" (осталось {дней} дн.)"
    return f"до {до[8:10]}.{до[5:7]}.{до[:4]}{остаток}"


def _срок_карточка(chat: str, mid, прив: dict, вопрос: bool = False) -> None:
    """Срок привязки и лестница продления. `вопрос=True` — сразу после привязки: срок называет человек."""
    заголовок = ("<b>На какой срок привязать этот Telegram?</b>\n\n"
                 "Пока срок не выбран — 90 дней." if вопрос else
                 "<b>Срок привязки</b>\n\nПривязка действует "
                 f"{_срок_строкой((прив or {}).get('term'))}.")
    текст = (заголовок + "\n\nПродлить можно в любой момент, пока привязка действует. "
             "Когда срок выйдет, понадобится новое приглашение администратора.")
    разметка = kb([(f"{ЛЕСТНИЦА_СРОКА[0]} дней", f"term:{ЛЕСТНИЦА_СРОКА[0]}"),
                   (f"{ЛЕСТНИЦА_СРОКА[1]} дней", f"term:{ЛЕСТНИЦА_СРОКА[1]}")],
                  [(f"{ЛЕСТНИЦА_СРОКА[2]} дней", f"term:{ЛЕСТНИЦА_СРОКА[2]}"),
                   (f"{ЛЕСТНИЦА_СРОКА[3]} дней", f"term:{ЛЕСТНИЦА_СРОКА[3]}")],
                  [("Профиль", "profile"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _срок_показать(chat: str, mid, прив: dict) -> None:
    """/срок и кнопка «Срок привязки»: срок берём с платформы, она же считает оставшиеся дни."""
    try:
        _обновить_из_me(chat, прив)
    except RuntimeError as ex:
        if _код_ошибки(ex) == 401:
            _ответ_ошибкой(chat, mid, "Срок привязки", ex)
            return
        raise
    _срок_карточка(chat, mid, прив)


def _срок_выбран(chat: str, days: int, mid, прив: dict) -> None:
    if days not in ЛЕСТНИЦА_СРОКА:
        answer_текст = "Такого срока нет: 30, 90, 180 или 365 дней."
        say(chat, answer_текст)
        return
    try:
        итог = _платформа(прив, "POST", "/api/bot/me/term", {"term": {"days": days}}, tg_id=chat)
    except RuntimeError as ex:
        код = _код_ошибки(ex)
        if код == 409:                      # срок уже вышел — привязка мертва, себя не оживит
            удалить_привязку(chat)
            текст = ("<b>Срок привязки истёк</b>\n\nЭтот Telegram больше не привязан к ABOP. "
                     "Чтобы вернуться, запросите новое приглашение у администратора.")
            разметка = kb([("Помощь", "help")])
            if mid:
                edit(chat, mid, текст, разметка)
            else:
                say(chat, текст, разметка)
            return
        if код == 401:
            _ответ_ошибкой(chat, mid, "Срок привязки", ex)
            return
        raise
    итог = итог if isinstance(итог, dict) else {}
    текст = (f"<b>Срок привязки: {days} дней</b>\n\nПривязка действует "
             f"{_срок_строкой(итог.get('term'))}. Когда срок выйдет, понадобится новое "
             "приглашение администратора.")
    разметка = kb([("Профиль", "profile"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _помощь(chat: str, mid=None, прив: dict | None = None) -> None:
    строки = ["<b>Помощь</b>", "",
              "Бот присылает то, что ждёт вашего решения, и позволяет действовать без компьютера:",
              "• находки — подтвердить, отклонить, проверить исправление",
              "• подтверждения HITL — отправить или отклонить действие",
              "• прогоны — статус, объяснение, остановка, отчёт PDF",
              "• права — запросить доступ и решить заявку",
              "• отчёты — приходят файлом в чат",
              "• срок привязки — /срок: продлить на 30–365 дней, пока привязка действует", "",
              "Команды: /menu, /runs, /rights, /notify, /reports, /profile, /срок, /unbind, /help."]
    if прив:
        области = _области(прив)
        if "admin_users" in области or "admin_invites" in области:
            строки.append("Администратору: /users, /find, /stats, /invite, /invites.")
    разметка = kb([("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _не_понял(chat: str) -> None:
    текст = ("<b>Не понял сообщение</b>\n\n"
             "Я работаю кнопками. Откройте рабочий стол — там всё, что ждёт вашего решения.")
    say(chat, текст, kb([("Рабочий стол", "menu")]))


def _подтвердить_отвязку(chat: str, mid, прив: dict) -> None:
    текст = ("<b>Отвязать Telegram?</b>\n\n"
             "Бот перестанет присылать уведомления и выполнять действия. Вернуться можно "
             "только по новому приглашению администратора.")
    разметка = kb([("Да, отвязать", "ub:y")], [("Отмена", "profile")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _отвязать(chat: str, mid, прив: dict) -> None:
    try:
        _платформа(прив, "POST", "/api/bot/unbind", {}, tg_id=chat)
    except RuntimeError as ex:
        if _код_ошибки(ex) not in (401, 404):
            _ответ_ошибкой(chat, mid, "Отвязка Telegram", ex, "ub:y")
            return
    удалить_привязку(chat)
    текст = ("<b>Telegram отвязан</b>\n\n"
             "Уведомления больше не приходят. Чтобы вернуться, попросите у администратора "
             "новое приглашение.")
    разметка = kb([("Понятно", "start")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


# ── входящие: находки ──────────────────────────────────────────────────────────
СОСТОЯНИЕ_НАХОДКИ = {
    "найдено": "ждёт решения", "подтверждено": "подтверждена", "отклонено": "отклонена",
    "отложено": "отложена", "исправлено": "исправлена",
    "не воспроизводится": "не воспроизводится",
}


def _входящие(chat: str, mid, прив: dict) -> None:
    try:
        inб = _платформа(прив, "GET", "/api/inbox", tg_id=chat)
        inб = inб if isinstance(inб, dict) else {}
        находки = len(inб.get("находки") or [])
        поля = len(inб.get("поля") or [])
        хит = 0
        try:
            оч = _платформа(прив, "GET", "/api/hitl/queue?mine=1", tg_id=chat)
            if isinstance(оч, dict):
                хит = _инт(оч.get("всего")) if оч.get("всего") is not None else len(оч.get("queue") or [])
        except RuntimeError as ex:
            if _код_ошибки(ex) == 401:
                raise
            хит = len(inб.get("заявки") or [])
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Загрузка входящих", ex, "in:home")
        return
    всего = находки + хит + поля
    if всего:
        текст = ("<b>Ждёт вашего решения</b>\n\n"
                 f"Находки: {находки}\n"
                 f"Подтверждения: {хит}\n"
                 f"Поля первички: {поля}")
    else:
        текст = ("<b>Ждёт вашего решения</b>\n\n"
                 "Пока ничего не ждёт решения — все находки разобраны, подтверждений нет. "
                 "Когда появится новое, бот напишет.")
    разметка = kb([("Находки · " + str(находки), "in:f")],
                  [("Подтверждения · " + str(хит), "in:h")],
                  [("Поля первички · " + str(поля), "in:p")],
                  [("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _группы_получить(chat: str, прив: dict) -> dict:
    отв = _платформа(прив, "GET", "/api/registry/groups", tg_id=chat)
    if not isinstance(отв, dict):
        отв = {"группы": [], "всего": 0, "находок": 0}
    кэш_положить(chat, "groups", отв)
    return отв


def _группа_взять(chat: str, прив: dict, idx: int) -> tuple[dict | None, int]:
    кэш = кэш_взять(chat, "groups") or {}
    группы = кэш.get("группы") or []
    if not (0 <= idx < len(группы)):
        кэш = _группы_получить(chat, прив)
        группы = кэш.get("группы") or []
    if 0 <= idx < len(группы):
        return группы[idx], len(группы)
    return None, len(группы)


def _находки_группы(chat: str, страница: int, mid, прив: dict) -> None:
    try:
        отв = _группы_получить(chat, прив)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Загрузка находок", ex, "in:f")
        return
    группы = отв.get("группы") or []
    if not группы:
        текст = ("<b>Находки по причинам</b>\n\n"
                 "Находок пока нет — реестр пуст. Когда прогон найдёт расхождение, "
                 "оно появится здесь.")
        разметка = kb([("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    по = 5
    всего_стр = max(1, -(-len(группы) // по))
    страница = max(0, min(страница, всего_стр - 1))
    кусок = группы[страница * по:(страница + 1) * по]
    кнопки = []
    for смещение, г in enumerate(кусок):
        idx = страница * по + смещение
        код = str(г.get("код") or "—")
        кнопки.append(((f"{код} · {_сокр(г.get('название') or 'без названия', 26)} · "
                        f"{г.get('находок') or 0}"), f"in:g:{idx}"))
    нав = []
    if страница > 0:
        нав.append(("◀ Назад", f"in:fg:{страница - 1}"))
    нав.append((f"{страница + 1}/{всего_стр}", "noop"))
    if страница < всего_стр - 1:
        нав.append(("Вперёд ▶", f"in:fg:{страница + 1}"))
    строки = ["<b>Находки по причинам</b>", "",
              f"Причин: {len(группы)} · находок: {отв.get('находок') or sum(_инт(г.get('находок')) for г in группы)}",
              "Один код — одна причина; решение принимается сразу по группе."]
    разметка = kb(*[[к] for к in кнопки], нав, [("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _карточка_группы(chat: str, idx: int, mid, прив: dict) -> None:
    try:
        г, _ = _группа_взять(chat, прив, idx)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Карточка причины", ex, f"in:g:{idx}")
        return
    if not г:
        текст = "<b>Список обновился</b>\n\nОткройте причины заново."
        разметка = kb([("Находки", "in:f")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    код = str(г.get("код") or "—")
    строки = [f"<b>{esc(код)} · {esc(_сокр(г.get('название') or 'без названия', 120))}</b>", ""]
    строки.append(f"Серьёзность: {esc(г.get('серьёзность') or '—')} · стадия: {esc(г.get('стадия') or '—')}")
    строки.append(f"Находок: {г.get('находок') or 0} · подтверждено: {г.get('подтверждено') or 0}"
                  f" · отложено: {г.get('отложено') or 0}")
    орг = г.get("организации") or []
    if орг:
        строки.append(f"Организаций: {len(орг)} · {esc(_сокр(', '.join(str(x) for x in орг[:3]), 100))}")
    if г.get("сумма"):
        строки.append(f"Сумма: {esc(_руб(г.get('сумма')))}, неизвестно: {г.get('сумм_неизвестно') or 0}")
    if г.get("способ"):
        строки.append(f"Способ: {esc(_сокр(г.get('способ'), 140))}")
    if г.get("как_устранить"):
        строки.append(f"Как устранить: {esc(_сокр(г.get('как_устранить'), 220))}")
    if г.get("почему_способ"):
        строки.append(f"Почему так: {esc(_сокр(г.get('почему_способ'), 180))}")
    try:
        inб = _платформа(прив, "GET", "/api/inbox", tg_id=chat)
        ждут = [н for н in ((inб or {}).get("находки") or [])
                if str(н.get("что") or "") == код] if isinstance(inб, dict) else []
    except RuntimeError as ex:
        if _код_ошибки(ex) == 401:
            _ответ_ошибкой(chat, mid, "Группа находок", ex)
            return
        ждут = []
    if ждут:
        строки.append(f"Ждут решения: {len(ждут)}")
    else:
        строки.append("Новых находок в группе нет — все уже рассмотрены.")
    ряды: list[list[tuple]] = []
    if ждут:
        ряды.append([("Подтвердить все · " + str(len(ждут)), f"in:gc:{idx}"),
                     ("Отклонить все", f"in:gn:{idx}")])
        ряды.append([("Показать находки", f"in:gi:{idx}:0")])
    ряды.append([("◀ Причины", "in:f"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _подтвердить_группу_карточка(chat: str, idx: int, mid, прив: dict) -> None:
    try:
        г, _ = _группа_взять(chat, прив, idx)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Подтверждение группы", ex, f"in:g:{idx}")
        return
    if not г:
        _карточка_группы(chat, idx, mid, прив)
        return
    текст = ("<b>Подтвердить все находки?</b>\n\n"
             f"{esc(г.get('код') or '—')} · {esc(_сокр(г.get('название') or '', 100))}\n"
             f"Находок: {г.get('находок') or 0}\n\n"
             "Решение запишется в журнал по каждой находке отдельно.")
    разметка = kb([("Да, подтвердить · " + str(г.get("находок") or 0), f"in:gcy:{idx}")],
                  [("Назад", f"in:g:{idx}")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _ждащие_ids(chat: str, прив: dict, код: str) -> list[str]:
    inб = _платформа(прив, "GET", "/api/inbox", tg_id=chat)
    if not isinstance(inб, dict):
        return []
    return [str(н.get("id") or "") for н in (inб.get("находки") or [])
            if str(н.get("что") or "") == код and str(н.get("id") or "")]


def _решить_пакетом(прив: dict, chat: str, ids: list[str], состояние_новое: str,
                    почему: str = "") -> tuple[int, int, int]:
    решено = не_н = проп = 0
    for i in range(0, len(ids), 500):
        кусок = ids[i:i + 500]
        тело: dict = {"ids": кусок, "состояние": состояние_новое}
        if почему:
            тело["почему"] = почему
        отв = _платформа(прив, "POST", "/api/registry/findings/decide-batch", тело, tg_id=chat)
        if isinstance(отв, dict):
            решено += _инт(отв.get("решено"))
            не_н += _инт(отв.get("не_найдено"))
            проп += _инт(отв.get("пропущено"))
    return решено, не_н, проп


def _группа_подтвердить(chat: str, idx: int, mid, прив: dict) -> None:
    try:
        г, _ = _группа_взять(chat, прив, idx)
        if not г:
            _карточка_группы(chat, idx, mid, прив)
            return
        код = str(г.get("код") or "")
        ids = _ждащие_ids(chat, прив, код)
        if not ids:
            текст = ("<b>Уже обработано</b>\n\n"
                     f"В группе {esc(код)} не осталось находок, ждущих решения.")
            разметка = kb([("◀ Находки", "in:f"), ("Рабочий стол", "menu")])
            if mid:
                edit(chat, mid, текст, разметка)
            else:
                say(chat, текст, разметка)
            return
        решено, не_н, проп = _решить_пакетом(прив, chat, ids, "подтверждено")
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Подтверждение группы", ex, f"in:gcy:{idx}")
        return
    строки = ["<b>Находки подтверждены</b>", "",
              f"{esc(код)} · {esc(_сокр(г.get('название') or '', 100))}",
              f"Решено: {решено}"]
    if не_н or проп:
        строки.append(f"Не найдено: {не_н} · пропущено: {проп}")
    разметка = kb([("◀ Находки", "in:f"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _отклонить_группу(chat: str, idx: int, mid, прив: dict) -> None:
    try:
        г, _ = _группа_взять(chat, прив, idx)
        if not г:
            _карточка_группы(chat, idx, mid, прив)
            return
        код = str(г.get("код") or "")
        ids = _ждащие_ids(chat, прив, код)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Отклонение группы", ex, f"in:g:{idx}")
        return
    if not ids:
        текст = ("<b>Уже обработано</b>\n\n"
                 f"В группе {esc(код)} не осталось находок, ждущих решения.")
        разметка = kb([("◀ Находки", "in:f"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    текст_промпта = ("<b>Отклонить группу находок</b>\n\n"
                     f"{esc(код)} · {esc(_сокр(г.get('название') or '', 100))}\n"
                     f"Находок: {len(ids)}\n\n"
                     "Напишите причину — она попадёт в журнал решения по каждой находке. "
                     "Или /cancel.")
    промпт = say(chat, текст_промпта, force())
    поставить_состояние(chat, "reason", {"kind": "batch", "ids": ids, "код": код,
                                          "название": str(г.get("название") or ""),
                                          "mid": int(промпт or 0)})


def _находки_группы_список(chat: str, idx: int, страница: int, mid, прив: dict) -> None:
    try:
        г, _ = _группа_взять(chat, прив, idx)
        if not г:
            _карточка_группы(chat, idx, mid, прив)
            return
        код = str(г.get("код") or "")
        inб = _платформа(прив, "GET", "/api/inbox", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Находки группы", ex, f"in:gi:{idx}:{страница}")
        return
    находки = [н for н in ((inб or {}).get("находки") or [])
               if str(н.get("что") or "") == код] if isinstance(inб, dict) else []
    if not находки:
        текст = ("<b>Находок в очереди нет</b>\n\n"
                 f"По коду {esc(код)} все находки уже рассмотрены.")
        разметка = kb([("◀ Причина", f"in:g:{idx}"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    по = 5
    всего_стр = max(1, -(-len(находки) // по))
    страница = max(0, min(страница, всего_стр - 1))
    кусок = находки[страница * по:(страница + 1) * по]
    кнопки = []
    for н in кусок:
        fid = str(н.get("id") or "")
        кнопки.append(((f"{_сокр(н.get('название') or n_код(н), 30)} · "
                        f"{н.get('серьёзность') or '—'}"), f"in:f:{fid}"))
    нав = []
    if страница > 0:
        нав.append(("◀ Назад", f"in:gi:{idx}:{страница - 1}"))
    нав.append((f"{страница + 1}/{всего_стр}", "noop"))
    if страница < всего_стр - 1:
        нав.append(("Вперёд ▶", f"in:gi:{idx}:{страница + 1}"))
    текст = (f"<b>{esc(код)} · находки</b>\n\n"
             f"Ждут решения: {len(находки)}")
    разметка = kb(*[[к] for к in кнопки], нав,
                  [("◀ Причина", f"in:g:{idx}"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def n_код(н: dict) -> str:
    return str((н or {}).get("код") or "находка")


def _текст_находки(н: dict) -> str:
    код = str(н.get("код") or "—")
    сост = str(н.get("состояние") or "")
    сост_рус = СОСТОЯНИЕ_НАХОДКИ.get(сост, сост or "—")
    строки = [f"<b>Находка #{esc(код)}</b> · {esc(сост_рус)}"]
    сер = str(н.get("серьёзность") or "").strip()
    if сер:
        строки[0] = f"<b>Находка #{esc(код)}</b> · {esc(сер)} · {esc(сост_рус)}"
    if н.get("название"):
        строки += ["", f"<b>{esc(_сокр(н.get('название'), 180))}</b>"]
    строки.append("")
    if н.get("предмет"):
        строки.append(f"Предмет: {esc(_сокр(н.get('предмет'), 120))}")
    где = []
    if н.get("организация"):
        где.append(str(н.get("организация")))
    if н.get("проект"):
        где.append(f"проект {н.get('проект')}")
    if н.get("процесс"):
        где.append(f"процесс {н.get('процесс')}")
    if где:
        строки.append(f"Где: {esc(_сокр(' · '.join(где), 160))}")
    if н.get("основание"):
        строки.append(f"Что не так: {esc(_сокр(н.get('основание'), 220))}")
    if н.get("величина"):
        строки.append(f"Величина: {esc(_сокр(н.get('величина'), 100))}")
    if н.get("доказательство"):
        строки.append(f"Доказательство: «{esc(_сокр(н.get('доказательство'), 200))}»")
    способ = н.get("как_устранить") or н.get("способ")
    if способ:
        строки.append(f"Как устранить: {esc(_сокр(способ, 220))}")
    if н.get("версия_политики"):
        строки.append(f"Версия политики: {esc(н.get('версия_политики'))}")
    if н.get("впервые") or н.get("когда"):
        строки.append(f"Найдено: {esc(дата_мск(н.get('впервые') or н.get('когда')))}")
    if н.get("прогон"):
        строки.append(f"Прогон: {esc(_короткий_ид(н.get('прогон')))}")
    if сост == "найдено":
        строки.append("Статус: ждёт вашего решения.")
    elif сост == "подтверждено":
        кто = н.get("кем") or ""
        строки.append(f"Статус: подтверждена {esc(дата_мск(н.get('когда_решение')))}"
                      + (f", {esc(_сокр(кто, 60))}" if кто else "") + ".")
    elif сост == "отклонено":
        строки.append(f"Статус: отклонена {esc(дата_мск(н.get('когда_решение')))}.")
        if н.get("решение"):
            строки.append(f"Причина: {esc(_сокр(н.get('решение'), 180))}")
    elif сост == "исправлено":
        строки.append(f"Статус: исправлена {esc(дата_мск(н.get('когда_решение')))}.")
    if н.get("к_пересмотру") == "да" and н.get("почему_пересмотра"):
        строки.append(f"К пересмотру: {esc(_сокр(н.get('почему_пересмотра'), 180))}")
    return "\n".join(строки)


def _карточка_находки(chat: str, fid: str, mid, прив: dict) -> None:
    try:
        отв = _платформа(прив, "GET", f"/api/registry/findings/{fid}", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Карточка находки", ex, f"in:f:{fid}")
        return
    н = (отв or {}).get("finding") if isinstance(отв, dict) else None
    if not isinstance(н, dict):
        текст = "<b>Находка не найдена</b>\n\nВозможно, запись удалена или список обновился."
        разметка = kb([("Ждёт решения", "in:home"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    сост = str(н.get("состояние") or "")
    может = "findings_decide" in _области(прив)
    строки = [_текст_находки(н)]
    if сост == "найдено" and not может:
        строки.append("Только руководитель может подтвердить или отклонить находку.")
    ряды: list[list[tuple]] = []
    if может and сост == "найдено":
        ряды.append([("Подтвердить", f"in:ok:{fid}"), ("Отклонить", f"in:no:{fid}")])
    if может and сост == "подтверждено":
        ряды.append([("Проверить исправление", f"in:v:{fid}")])
    ряды.append([("Открыть в ABOP", ABOP_WEB, "url")])
    ряды.append([("◀ Ждёт решения", "in:home"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _карточка_решённой_находки(н: dict, состояние_новое: str, почему: str = "") -> tuple[str, dict]:
    код = str(н.get("код") or "—")
    название = _сокр(н.get("название") or "", 140)
    if состояние_новое == "подтверждено":
        текст = ("<b>Находка подтверждена</b>\n\n"
                 f"#{esc(код)} · {esc(название)}\n"
                 f"Вы подтвердили {esc(дата_мск(н.get('когда_решение') or time.time()))}.")
        разметка = kb([("Проверить исправление", f"in:v:{н.get('id')}")],
                      [("Открыть в ABOP", ABOP_WEB, "url")],
                      [("◀ Ждёт решения", "in:home"), ("Рабочий стол", "menu")])
        return текст, разметка
    текст = ("<b>Находка отклонена</b>\n\n"
             f"#{esc(код)} · {esc(название)}\n"
             f"Причина: {esc(_сокр(почему or н.get('решение') or '—', 220))}")
    разметка = kb([("Открыть в ABOP", ABOP_WEB, "url")],
                  [("◀ Ждёт решения", "in:home"), ("Рабочий стол", "menu")])
    return текст, разметка


def _находка_подтвердить(chat: str, fid: str, mid, прив: dict) -> None:
    try:
        отв = _платформа(прив, "POST", f"/api/registry/findings/{fid}/decide",
                         {"состояние": "подтверждено"}, tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Подтверждение находки", ex, f"in:ok:{fid}")
        return
    н = (отв or {}).get("finding") if isinstance(отв, dict) else None
    if not isinstance(н, dict):
        текст = "<b>Находка подтверждена</b>"
        разметка = kb([("◀ Ждёт решения", "in:home"), ("Рабочий стол", "menu")])
    else:
        текст, разметка = _карточка_решённой_находки(н, "подтверждено")
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _находка_отклонить_начать(chat: str, fid: str, mid, прив: dict) -> None:
    try:
        отв = _платформа(прив, "GET", f"/api/registry/findings/{fid}", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Отклонение находки", ex, f"in:no:{fid}")
        return
    н = (отв or {}).get("finding") if isinstance(отв, dict) else {}
    н = н if isinstance(н, dict) else {}
    промпт = say(chat, ("<b>Отклонить находку</b>\n\n"
                        f"#{esc(н.get('код') or '—')} · {esc(_сокр(н.get('название') or '', 140))}\n\n"
                        "Напишите причину — она попадёт в журнал решения. Или /cancel."),
                 force())
    поставить_состояние(chat, "reason", {
        "kind": "finding", "id": fid, "код": str(н.get("код") or ""),
        "название": str(н.get("название") or ""), "mid": int(промпт or 0)})


def _находка_проверить(chat: str, fid: str, mid, прив: dict) -> None:
    try:
        отв = _платформа(прив, "POST", f"/api/registry/findings/{fid}/verify", {}, tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Проверка исправления", ex, f"in:v:{fid}")
        return
    отв = отв if isinstance(отв, dict) else {}
    вердикт = str(отв.get("вердикт") or "")
    далее = str(отв.get("дальше") or "")
    if вердикт == "исправлено":
        текст = ("<b>Исправление подтверждено</b>\n\n"
                 "Находка больше не воспроизводится — состояние «исправлено»."
                 + (f"\n\n{esc(далее)}" if далее else ""))
    elif вердикт == "воспроизводится":
        текст = ("<b>Находка всё ещё воспроизводится</b>\n\n"
                 "Точечная проверка не подтвердила исправление."
                 + (f"\n\n{esc(далее)}" if далее else ""))
    else:
        текст = ("<b>Проверка выполнена</b>\n\n"
                 f"Вердикт: {esc(_значение(отв.get('вердикт')))}")
    разметка = kb([("◀ Находка", f"in:f:{fid}"), ("Открыть в ABOP", ABOP_WEB, "url")],
                  [("◀ Ждёт решения", "in:home"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _поля_первички(chat: str, mid, прив: dict) -> None:
    try:
        inб = _платформа(прив, "GET", "/api/inbox", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Поля первички", ex, "in:p")
        return
    inб = inб if isinstance(inб, dict) else {}
    поля = inб.get("поля") or []
    if not поля:
        первичка = inб.get("первичка") if isinstance(inб.get("первичка"), dict) else {}
        пояснение = str(первичка.get("почему_пусто") or "")
        текст = ("<b>Поля первички</b>\n\n"
                 "Полей, которые не удалось прочитать уверенно, нет."
                 + (f"\n\n{esc(_сокр(пояснение, 200))}" if пояснение else ""))
        разметка = kb([("Открыть в ABOP", ABOP_WEB, "url")],
                      [("◀ Ждёт решения", "in:home"), ("Рабочий стол", "menu")])
    else:
        строки = ["<b>Поля первички · ждут проверки</b>", ""]
        for д in поля[:5]:
            строки.append(f"• {esc(_сокр(д.get('что') or 'документ', 42))} · "
                          f"{esc(_сокр(д.get('организация') or '—', 24))} · "
                          f"на проверку: {д.get('на_проверку') or 0}")
        if len(поля) > 5:
            строки.append(f"… ещё {len(поля) - 5}")
        строки += ["", "Значения вводят в ABOP — в чате это ошибкоопасно."]
        текст = "\n".join(строки)
        разметка = kb([("Открыть в ABOP", ABOP_WEB, "url")],
                      [("◀ Ждёт решения", "in:home"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


# ── входящие: подтверждения HITL ───────────────────────────────────────────────
def _hitl_заголовок(э: dict) -> str:
    return str(э.get("title") or э.get("subject") or "внешнее действие")


def _hitl_куда(э: dict) -> str:
    п = э.get("payload") if isinstance(э.get("payload"), dict) else {}
    return str(э.get("to") or э.get("to_addr") or п.get("system") or "")


def _список_подтверждений(chat: str, страница: int, mid, прив: dict) -> None:
    try:
        отв = _платформа(прив, "GET", "/api/hitl/queue?mine=1", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Очередь подтверждений", ex, f"in:hp:{страница}")
        return
    отв = отв if isinstance(отв, dict) else {}
    очередь = отв.get("queue") or []
    может = "hitl_approve" in _области(прив)
    if not очередь:
        текст = ("<b>Подтверждения · ждут вас</b>\n\n"
                 "Вам ничего не адресовано. Подтверждения появятся здесь, когда агент "
                 "попросит отправить внешнее действие.")
        разметка = kb([("◀ Ждёт решения", "in:home"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    по = 5
    всего_стр = max(1, -(-len(очередь) // по))
    страница = max(0, min(страница, всего_стр - 1))
    кусок = очередь[страница * по:(страница + 1) * по]
    кнопки = []
    for э in кусок:
        hid = str(э.get("id") or "")
        куда = _сокр(_hitl_куда(э), 18)
        подпись = _сокр(_hitl_заголовок(э), 26)
        кнопки.append((f"{подпись}" + (f" · {куда}" if куда else ""), f"h:{hid}"))
    нав = []
    if страница > 0:
        нав.append(("◀ Назад", f"in:hp:{страница - 1}"))
    нав.append((f"{страница + 1}/{всего_стр}", "noop"))
    if страница < всего_стр - 1:
        нав.append(("Вперёд ▶", f"in:hp:{страница + 1}"))
    строки = ["<b>Подтверждения · ждут вас</b>", "",
              f"Адресовано вам: {len(очередь)}"]
    if not может:
        строки.append("Открывать подтверждения может только руководитель — здесь просмотр.")
    текст = "\n".join(строки)
    разметка = kb(*[[к] for к in кнопки], нав,
                  [("◀ Ждёт решения", "in:home"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _поле_команды(ключ, значение) -> str:
    к = str(ключ or "")
    if any(с in к.lower() for с in ("pass", "парол", "secret", "token", "ключ")):
        return f"• <code>{esc(к)}</code>: •••"
    return f"• <code>{esc(к)}</code>: {esc(_сокр(значение, 120))}"


def _карточка_подтверждения(chat: str, hid: str, mid, прив: dict, подробно: bool = False) -> None:
    try:
        отв = _платформа(прив, "GET", f"/api/hitl/{hid}", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Карточка подтверждения", ex, f"h:{hid}")
        return
    д = отв if isinstance(отв, dict) else {}
    if not д:
        текст = "<b>Подтверждение не найдено</b>\n\nВозможно, оно уже обработано."
        разметка = kb([("◀ Ждёт решения", "in:h"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    заголовок = _hitl_заголовок(д)
    строки = [f"<b>{esc(_сокр(заголовок, 160))}</b>"]
    if д.get("subject") and str(д.get("subject")) != заголовок:
        строки.append(esc(_сокр(д.get("subject"), 180)))
    строки.append("")
    куда = _hitl_куда(д)
    if куда:
        строки.append(f"Куда: {esc(_сокр(куда, 120))}")
    канал = str(д.get("channel") or д.get("system") or "")
    if канал:
        строки.append(f"Канал: {esc(_сокр(канал, 80))}")
    if д.get("format"):
        строки.append(f"Формат: {esc(д.get('format'))}")
    тело = str(д.get("body") or "")
    if not тело and д.get("html"):
        тело = _из_html(str(д.get("html")))
    предел = 1500 if подробно else 250
    if тело:
        строки += ["", esc(_сокр(тело, предел))]
    поля = д.get("command_fields") or []
    if isinstance(поля, list) and поля:
        строки += ["", "<b>Параметры</b>"]
        for пара in поля[:6 if not подробно else 20]:
            if isinstance(пара, (list, tuple)) and len(пара) >= 2:
                строки.append(_поле_команды(пара[0], пара[1]))
    кто = д.get("requested_by") or д.get("agent_name") or д.get("agent_id") or "—"
    строки += ["", f"Запросил: {esc(_сокр(кто, 80))} · {esc(дата_мск(д.get('created_at')))}"]
    сост = str(д.get("state") or "")
    сост_рус = {"pending": "ждёт решения", "approved": "одобрено", "rejected": "отклонено"}.get(
        сост, сост or "—")
    строки.append(f"Статус: {esc(сост_рус)}")
    if д.get("риск"):
        строки.append(f"Риск: {esc(_значение(д.get('риск'), 80))}")
    if д.get("сумма") not in (None, "", 0):
        строки.append(f"Сумма: {esc(_значение(д.get('сумма'), 80))}")
    может = "hitl_approve" in _области(прив)
    ряды: list[list[tuple]] = []
    if сост == "pending" and может:
        ряды.append([("Отправить", f"h:ok:{hid}"), ("Не отправлять", f"h:no:{hid}")])
    elif сост == "pending" and not может:
        строки.append("Одобрять может только руководитель.")
    ряды.append([("Кратко", f"h:{hid}")] if подробно else [("Подробнее", f"h:more:{hid}")])
    ряды.append([("Открыть в ABOP", ABOP_WEB, "url")])
    ряды.append([("◀ Ждёт решения", "in:h"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _hitl_одобрить(chat: str, hid: str, mid, прив: dict) -> None:
    try:
        _платформа(прив, "POST", f"/api/hitl/{hid}/approve", {"decision": "approve"}, tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Одобрение", ex, f"h:ok:{hid}")
        return
    текст = ("<b>Одобрено</b>\n\n"
             "Подтверждение отправлено. Платформа продолжит выполнение сама.")
    разметка = kb([("◀ Ждёт решения", "in:h"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _hitl_отклонить_начать(chat: str, hid: str, mid, прив: dict) -> None:
    try:
        отв = _платформа(прив, "GET", f"/api/hitl/{hid}", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Отклонение", ex, f"h:no:{hid}")
        return
    д = отв if isinstance(отв, dict) else {}
    заголовок = _hitl_заголовок(д)
    промпт = say(chat, ("<b>Не отправлять</b>\n\n"
                        f"{esc(_сокр(заголовок, 160))}\n\n"
                        "Напишите причину — она уйдёт агенту, чтобы он понял, что поправить. "
                        "Или /cancel."),
                 force())
    поставить_состояние(chat, "reason", {
        "kind": "hitl", "id": hid, "заголовок": заголовок, "mid": int(промпт or 0)})


# ── отказ с причиной: общий обработчик для находок, HITL, прав и групп ─────────
def _сбой_причины(chat: str, mid, ex: Exception) -> None:
    код = _код_ошибки(ex)
    if код == 401 or (код and код not in (429, 500, 502, 503, 504)):
        сбросить_состояние(chat)
        _ответ_ошибкой(chat, mid, "Отправка решения", ex)
    else:
        текст, разметка = _ошибка_карточка("Отправка решения", ex, "rs:retry")
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)


def _выполнить_причину(chat: str, mid, прив: dict, сд: dict) -> None:
    вид = str(сд.get("kind") or "")
    почему = str(сд.get("почему") or "").strip()
    try:
        if вид == "batch":
            ids = [str(x) for x in (сд.get("ids") or [])]
            решено, не_н, проп = _решить_пакетом(прив, chat, ids, "отклонено", почему)
            сбросить_состояние(chat)
            строки = ["<b>Группа отклонена</b>", "",
                      f"{esc(сд.get('код') or '')} · {esc(_сокр(сд.get('название') or '', 100))}",
                      f"Отклонено: {решено}", f"Причина: {esc(_сокр(почему, 220))}"]
            if не_н or проп:
                строки.append(f"Не найдено: {не_н} · пропущено: {проп}")
            текст = "\n".join(строки)
            разметка = kb([("◀ Находки", "in:f"), ("Рабочий стол", "menu")])
        elif вид == "finding":
            fid = str(сд.get("id") or "")
            отв = _платформа(прив, "POST", f"/api/registry/findings/{fid}/decide",
                             {"состояние": "отклонено", "почему": почему}, tg_id=chat)
            сбросить_состояние(chat)
            н = (отв or {}).get("finding") if isinstance(отв, dict) else None
            if isinstance(н, dict):
                текст, разметка = _карточка_решённой_находки(н, "отклонено", почему)
            else:
                текст = ("<b>Находка отклонена</b>\n\n"
                         f"#{esc(сд.get('код') or '—')} · {esc(_сокр(сд.get('название') or '', 140))}\n"
                         f"Причина: {esc(_сокр(почему, 220))}")
                разметка = kb([("◀ Ждёт решения", "in:home"), ("Рабочий стол", "menu")])
        elif вид == "hitl":
            hid = str(сд.get("id") or "")
            _платформа(прив, "POST", f"/api/hitl/{hid}/approve",
                       {"decision": "reject", "reason": почему}, tg_id=chat)
            сбросить_состояние(chat)
            текст = ("<b>Отправка отклонена</b>\n\n"
                     f"{esc(_сокр(сд.get('заголовок') or '', 160))}\n"
                     f"Причина: {esc(_сокр(почему, 220))}\n\n"
                     "Агент получит её и сможет исправить.")
            разметка = kb([("◀ Ждёт решения", "in:h"), ("Рабочий стол", "menu")])
        elif вид == "rights_deny":
            rid = str(сд.get("id") or "")
            _платформа(прив, "POST", f"/api/rights/requests/{rid}/decide",
                       {"deny": {"reason": почему}}, tg_id=chat)
            сбросить_состояние(chat)
            текст = ("<b>Заявка отклонена</b>\n\n"
                     f"{esc(_сокр(сд.get('ресурс') or rid, 160))}\n"
                     f"Причина: {esc(_сокр(почему, 220))}")
            разметка = kb([("◀ Заявки", "rq:adm"), ("Рабочий стол", "menu")])
        else:
            сбросить_состояние(chat)
            _ответ_ошибкой(chat, mid, "Решение", RuntimeError("неизвестное действие"))
            return
    except RuntimeError as ex:
        _сбой_причины(chat, mid, ex)
        return
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _ввести_причину(chat: str, msg: dict, прив: dict | None, сд: dict) -> None:
    причина = str(msg.get("text") or "").strip()
    if len(причина) < 2:
        say(chat, "Причина слишком короткая — напишите хотя бы пару слов.")
        return
    if not прив:
        сбросить_состояние(chat)
        _объяснение_приглашения(chat)
        return
    новое = dict(сд)
    новое["почему"] = причина
    поставить_состояние(chat, "reason", новое)
    _выполнить_причину(chat, int(новое.get("mid") or 0) or None, прив, новое)


def _повторить_причину(chat: str, mid, прив: dict | None) -> None:
    вид, сд = состояние(chat)
    if вид != "reason" or not сд.get("почему"):
        текст = ("<b>Повторить нечего</b>\n\n"
                 "Действие уже завершено или отменено — откройте его заново.")
        разметка = kb([("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    if not прив:
        сбросить_состояние(chat)
        _объяснение_приглашения(chat, mid)
        return
    _выполнить_причину(chat, mid, прив, сд)


# ── прогоны ────────────────────────────────────────────────────────────────────
СТАТУС_ПРОГОНА = {"queued": "в очереди", "running": "идёт", "awaiting_hitl": "ждёт подтверждения",
                  "done": "завершён", "failed": "упал", "cancelled": "отменён"}
АКТИВНЫЕ_СТАТУСЫ = ("queued", "running", "awaiting_hitl")


def _статус_прогона(з: dict) -> str:
    return СТАТУС_ПРОГОНА.get(str((з or {}).get("status") or ""),
                              str((з or {}).get("status") or "—"))


def _итог_прогона(з: dict) -> str:
    в = (з or {}).get("verdict")
    if isinstance(в, dict):
        if "ok" in в:
            return "успешно" if в.get("ok") else "есть замечания"
        if в.get("вердикт"):
            return str(в.get("вердикт"))
        if в.get("итог"):
            return str(в.get("итог"))
    ок = (з or {}).get("verdict_ok")
    if ок is True:
        return "успешно"
    if ок is False:
        return "есть замечания"
    return "завершён"


def _прогоны(chat: str, mid, прив: dict) -> None:
    try:
        отв = _платформа(прив, "GET", "/api/runs?limit=20", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Список прогонов", ex, "runs")
        return
    отв = отв if isinstance(отв, dict) else {}
    идут = отв.get("running") or []
    прошлые = отв.get("runs") or []
    if not идут and not прошлые:
        текст = ("<b>Прогоны</b>\n\n"
                 "Прогонов пока нет. Запустите агента в ABOP — прогон появится здесь.")
        разметка = kb([("Обновить", "runs"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    ряды: list[list[tuple]] = []
    строки = ["<b>Прогоны</b>"]
    if идут:
        строки += ["", f"Идут сейчас: {len(идут)}"]
        for ж in идут[:4]:
            job_id = str(ж.get("job_id") or ж.get("id") or "")
            if not job_id:
                continue
            а = алиас(chat, "job", job_id)
            имя = ж.get("agent_name") or ж.get("agent_id") or "агент"
            ряды.append([(f"{_сокр(имя, 22)} · {_статус_прогона(ж)}", f"rj:{а}")])
    if прошлые:
        строки += ["", f"Последние прогоны: {len(прошлые)}"]
        for п in прошлые[:4]:
            рид = str(п.get("id") or п.get("run_id") or "")
            if not рид:
                continue
            а = алиас(chat, "run", рид)
            имя = п.get("agent_name") or п.get("agent_id") or "агент"
            подпись = f"{_сокр(имя, 20)} · {_итог_прогона(п)} · {дата_мск(п.get('created_at'))}"
            ряды.append([(подпись, f"rn:{а}")])
    ряды.append([("Обновить", "runs"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _ид_прогона(з: dict) -> str:
    rid = str((з or {}).get("run_id") or "")
    if not rid:
        прог = (з or {}).get("progress") if isinstance((з or {}).get("progress"), dict) else {}
        р = прог.get("run")
        if isinstance(р, str):
            rid = р
    return rid


def _карточка_задания(chat: str, а: str, mid, прив: dict, примечание: str = "") -> None:
    job_id = из_алиаса(chat, а, "job")
    if not job_id:
        текст = "<b>Карточка устарела</b>\n\nОткройте список прогонов заново."
        разметка = kb([("Прогоны", "runs")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    try:
        з = _платформа(прив, "GET", f"/api/runs/jobs/{job_id}", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Карточка прогона", ex, f"rj:{а}")
        return
    з = з if isinstance(з, dict) else {}
    if not з:
        текст = "<b>Задание не найдено</b>\n\nВозможно, оно уже удалено."
        разметка = kb([("◀ Прогоны", "runs"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    статус = str(з.get("status") or "")
    имя = з.get("agent_name") or з.get("agent_id") or "агент"
    строки = [f"<b>Прогон · {esc(_сокр(имя, 80))}</b>", ""]
    строка_статуса = f"Статус: {esc(_статус_прогона(з))}"
    if з.get("cancel_requested"):
        строка_статуса += " (отмена запрошена)"
    строки.append(строка_статуса)
    прог = з.get("progress") if isinstance(з.get("progress"), dict) else {}
    if прог.get("awaiting_hitl"):
        строки.append("Ждёт подтверждения человека.")
    части = []
    if прог.get("steps_total"):
        части.append(f"шагов готово: {прог.get('steps_done') or 0} из {прог.get('steps_total')}")
    if прог.get("step"):
        части.append(f"сейчас: {_сокр(прог.get('step'), 50)}")
    if части:
        строки.append(" · ".join(части))
    if статус == "queued" and з.get("position"):
        строки.append(f"Позиция в очереди: {з.get('position')}")
    if з.get("attempts") and _инт(з.get("attempts")) > 1:
        строки.append(f"Попытка: {з.get('attempts')}")
    if з.get("started_at"):
        строки.append(f"Начат: {esc(дата_мск(з.get('started_at')))}")
    if з.get("error"):
        строки += ["", f"Ошибка: {esc(_сокр(з.get('error'), 220))}"]
    if з.get("объяснение"):
        строки += ["", esc(_сокр(з.get("объяснение"), 220))]
    if примечание:
        строки += ["", esc(примечание)]
    rid = _ид_прогона(з)
    а_run = алиас(chat, "run", rid) if rid else None
    ряды: list[list[tuple]] = []
    if статус in АКТИВНЫЕ_СТАТУСЫ:
        ряды.append([("Обновить", f"rj:{а}"), ("Остановить", f"rc:{а}")])
    elif статус == "failed":
        ряд = []
        if прог.get("step"):
            ряд.append(("Повторить шаг", f"rts:{а}"))
        ряд.append(("Объяснить", f"jx:{а}"))
        ряды.append(ряд)
        ряд2 = [("Обновить", f"rj:{а}")]
        if а_run:
            ряд2.append(("Открыть прогон", f"rn:{а_run}"))
        ряды.append(ряд2)
    elif статус == "done":
        if а_run:
            ряды.append([("Открыть прогон", f"rn:{а_run}"), ("Отчёт PDF", f"rp:{а_run}")])
        ряды.append([("Объяснить", f"jx:{а}"), ("Обновить", f"rj:{а}")])
    elif статус == "cancelled":
        ряды.append([("Обновить", f"rj:{а}"), ("Объяснить", f"jx:{а}")])
    ряды.append([("◀ Прогоны", "runs"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _остановить_карточка(chat: str, а: str, mid, прив: dict) -> None:
    job_id = из_алиаса(chat, а, "job")
    if not job_id:
        _карточка_задания(chat, а, mid, прив)
        return
    имя = job_id
    try:
        з = _платформа(прив, "GET", f"/api/runs/jobs/{job_id}", tg_id=chat)
        if isinstance(з, dict):
            имя = з.get("agent_name") or з.get("agent_id") or job_id
    except RuntimeError:
        pass
    текст = ("<b>Остановить прогон?</b>\n\n"
             f"{esc(_сокр(имя, 100))}\n\n"
             "Текущий шаг прервётся. Продолжить можно будет новым запуском.")
    разметка = kb([("Да, остановить", f"rcy:{а}"), ("Назад", f"rj:{а}")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _остановить(chat: str, а: str, mid, прив: dict) -> None:
    job_id = из_алиаса(chat, а, "job")
    if not job_id:
        _карточка_задания(chat, а, mid, прив)
        return
    try:
        _платформа(прив, "POST", f"/api/runs/jobs/{job_id}/cancel", {}, tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Остановка прогона", ex, f"rcy:{а}")
        return
    _карточка_задания(chat, а, mid, прив, примечание="Отмена запрошена.")


def _повторить_шаг(chat: str, а: str, mid, прив: dict) -> None:
    job_id = из_алиаса(chat, а, "job")
    if not job_id:
        _карточка_задания(chat, а, mid, прив)
        return
    try:
        з = _платформа(прив, "GET", f"/api/runs/jobs/{job_id}", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Повтор шага", ex, f"rts:{а}")
        return
    з = з if isinstance(з, dict) else {}
    прог = з.get("progress") if isinstance(з.get("progress"), dict) else {}
    шаг = str(прог.get("step") or "").strip()
    if not шаг:
        текст = ("<b>Шаг не указан</b>\n\n"
                 "Платформа не сообщила, какой шаг повторять. Откройте задание в ABOP.")
        разметка = kb([("◀ Задание", f"rj:{а}"), ("Открыть в ABOP", ABOP_WEB, "url")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    try:
        отв = _платформа(прив, "POST", f"/api/runs/jobs/{job_id}/retry-step",
                         {"step": шаг}, tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Повтор шага", ex, f"rts:{а}")
        return
    отв = отв if isinstance(отв, dict) else {}
    текст = ("<b>Шаг поставлен в очередь</b>\n\n"
             f"{esc(_сокр(з.get('agent_name') or з.get('agent_id') or 'прогон', 80))} · "
             f"шаг {esc(_сокр(шаг, 80))}")
    разметка = kb([("Обновить", f"rj:{а}")],
                  [("Прогоны", "runs"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _правило_текст(правило) -> str:
    if isinstance(правило, dict):
        части = []
        if правило.get("источник"):
            части.append(str(правило.get("источник")))
        if правило.get("класс"):
            части.append(str(правило.get("класс")))
        строка = " · ".join(части)
        if правило.get("почему_класс"):
            строка += (" — " if строка else "") + _сокр(правило.get("почему_класс"), 160)
        return строка or _значение(правило)
    return _значение(правило)


def _объяснить_задание(chat: str, а: str, mid, прив: dict) -> None:
    job_id = из_алиаса(chat, а, "job")
    if not job_id:
        _карточка_задания(chat, а, mid, прив)
        return
    try:
        отв = _платформа(прив, "GET", f"/api/runs/jobs/{job_id}/explain", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Объяснение задания", ex, f"jx:{а}")
        return
    д = отв if isinstance(отв, dict) else {}
    строки = ["<b>Объяснение задания</b>", ""]
    if д.get("агент"):
        строки.append(f"Агент: {esc(_сокр(д.get('агент'), 100))}")
    if д.get("статус"):
        строки.append(f"Статус: {esc(_значение(д.get('статус'), 60))}")
    if д.get("правило"):
        строки.append(f"Правило: {esc(_правило_текст(д.get('правило')))}")
    if д.get("попытка") not in (None, ""):
        строки.append(f"Попытка: {esc(_значение(д.get('попытка'), 60))}")
    if д.get("ждёт_человека") not in (None, ""):
        строки.append(f"Ждёт человека: {esc(_значение(д.get('ждёт_человека'), 200))}")
    if д.get("следующий_шаг"):
        строки.append(f"Следующий шаг: {esc(_сокр(д.get('следующий_шаг'), 200))}")
    if д.get("кандидаты") not in (None, "", [], {}):
        строки.append(f"Кандидаты: {esc(_значение(д.get('кандидаты'), 260))}")
    if д.get("trace_id"):
        строки.append(f"Trace: <code>{esc(_сокр(д.get('trace_id'), 80))}</code>")
    разметка = kb([("Обновить", f"jx:{а}")],
                  [("◀ Задание", f"rj:{а}"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _карточка_прогона(chat: str, а: str, mid, прив: dict) -> None:
    rid = из_алиаса(chat, а, "run")
    if not rid:
        текст = "<b>Карточка устарела</b>\n\nОткройте список прогонов заново."
        разметка = kb([("Прогоны", "runs")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    try:
        отв = _платформа(прив, "GET", f"/api/runs/{rid}", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Карточка прогона", ex, f"rn:{а}")
        return
    з = отв if isinstance(отв, dict) else {}
    if isinstance(з.get("run"), dict) and not з.get("run_id"):
        з = з.get("run") or {}
    if not з:
        текст = "<b>Прогон не найден</b>\n\nВозможно, запись удалена."
        разметка = kb([("◀ Прогоны", "runs"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    метрики = з.get("run_metrics") if isinstance(з.get("run_metrics"), dict) else {}
    стоимость = (метрики.get("cost") or {}).get("rub") if isinstance(метрики.get("cost"), dict) else None
    if стоимость is None:
        стоимость = з.get("cost")
    секунды = з.get("seconds")
    if секунды in (None, ""):
        тайм = метрики.get("timings") if isinstance(метрики.get("timings"), dict) else {}
        if тайм.get("total_ms") not in (None, ""):
            секунды = _инт(тайм.get("total_ms")) / 1000.0
    находки = з.get("findings") if isinstance(з.get("findings"), list) else []
    шаги = з.get("skill_outputs")
    шагов = len(шаги) if isinstance(шаги, (list, dict)) else 0
    строки = [f"<b>Прогон {esc(_короткий_ид(rid))}</b>", "",
              f"Агент: {esc(_сокр(з.get('agent_name') or з.get('agent_id') or '—', 100))}",
              f"Итог: {esc(_итог_прогона(з))}"]
    когда = f"Когда: {esc(дата_мск(з.get('created_at')))}"
    if секунды not in (None, ""):
        try:
            когда += f" · Время: {float(секунды):.0f} с"
        except (TypeError, ValueError):
            когда += f" · Время: {esc(секунды)}"
    строки.append(когда)
    if стоимость not in (None, ""):
        строки.append(f"Стоимость: {esc(_руб(стоимость))}")
    строки.append(f"Находок: {len(находки)} · шагов: {шагов}")
    if з.get("family"):
        строки.append(f"Отдел: {esc(з.get('family'))}")
    разметка = kb([("Отчёт PDF", f"rp:{а}"), ("Объяснить", f"rx:{а}")],
                  [("◀ Прогоны", "runs"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _объяснить_прогон(chat: str, а: str, mid, прив: dict) -> None:
    rid = из_алиаса(chat, а, "run")
    if not rid:
        _карточка_прогона(chat, а, mid, прив)
        return
    try:
        отв = _платформа(прив, "GET", f"/api/runs/{rid}/explain", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Объяснение прогона", ex, f"rx:{а}")
        return
    д = отв if isinstance(отв, dict) else {}
    строки = ["<b>Объяснение прогона</b>", ""]
    if д.get("агент"):
        строки.append(f"Агент: {esc(_сокр(д.get('агент'), 100))}")
    if д.get("правило"):
        строки.append(f"Правило: {esc(_правило_текст(д.get('правило')))}")
    if д.get("стоимость") not in (None, ""):
        строки.append(f"Стоимость: {esc(_значение(д.get('стоимость'), 100))}")
    if д.get("токены") not in (None, ""):
        строки.append(f"Токены: {esc(_значение(д.get('токены'), 100))}")
    if д.get("ждёт_человека") not in (None, ""):
        строки.append(f"Ждёт человека: {esc(_значение(д.get('ждёт_человека'), 200))}")
    if д.get("следующий_шаг"):
        строки.append(f"Следующий шаг: {esc(_сокр(д.get('следующий_шаг'), 200))}")
    if д.get("кандидаты") not in (None, "", [], {}):
        строки.append(f"Кандидаты: {esc(_значение(д.get('кандидаты'), 260))}")
    разметка = kb([("Обновить", f"rx:{а}")],
                  [("◀ Прогон", f"rn:{а}"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


# ── отчёты и артефакты ────────────────────────────────────────────────────────
_ПРЕДЕЛ_ФАЙЛА = 20 * 1024 * 1024
_ДОК_РАСШИРЕНИЯ = (".pdf", ".csv", ".txt", ".doc", ".docx", ".xls", ".xlsx",
                    ".ppt", ".pptx", ".rtf")


def _док_mime(mime: str, имя: str = "") -> bool:
    м = str(mime or "").split(";")[0].strip().lower()
    if м.startswith(("text/plain", "text/csv", "application/pdf", "application/msword",
                     "application/rtf", "application/vnd.ms-",
                     "application/vnd.openxmlformats-officedocument")):
        return True
    if м in ("", "application/octet-stream"):
        return str(имя or "").lower().endswith(_ДОК_РАСШИРЕНИЯ)
    return False


def _артефакты_список(chat: str, прив: dict, предел: int = 20) -> list[dict]:
    отв = _платформа(прив, "GET", f"/api/artifacts?предел={int(предел)}", tg_id=chat)
    if isinstance(отв, list):
        return [a for a in отв if isinstance(a, dict)]
    if isinstance(отв, dict):
        return [a for a in (отв.get("артефакты") or []) if isinstance(a, dict)]
    return []


def _отчёты(chat: str, mid, прив: dict) -> None:
    try:
        р = _платформа(прив, "GET", "/api/runs?limit=5", tg_id=chat)
        файлы = _артефакты_список(chat, прив, 20)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Отчёты и файлы", ex, "reports")
        return
    прогоны = (р.get("runs") or [])[:4] if isinstance(р, dict) else []
    строки = ["<b>Отчёты и файлы</b>", "",
              "Отчёт по прогону приходит PDF-файлом в чат. Файлы — если это документ до 20 МБ.",
              "Файл уходит в Telegram (внешний сервис)."]
    ряды: list[list[tuple]] = []
    if прогоны:
        строки += ["", "Последние отчёты:"]
        for п in прогоны:
            рид = str(п.get("id") or п.get("run_id") or "")
            if not рид:
                continue
            а = алиас(chat, "run", рид)
            имя = п.get("agent_name") or п.get("agent_id") or "прогон"
            ряды.append([(f"PDF · {_сокр(имя, 22)} · {дата_мск(п.get('created_at'))}",
                          f"rp:{а}")])
    if файлы:
        строки += ["", f"Файлы: {len(файлы)}"]
        for ар in файлы[:4]:
            aid = str(ар.get("id") or "")
            if not aid:
                continue
            а = алиас(chat, "art", aid)
            ряды.append([(f"{_сокр(ар.get('имя') or 'файл', 28)} · {_размер(ар.get('размер'))}",
                          f"ar:{а}")])
    if not прогоны and not файлы:
        строки += ["", "Отчётов и файлов пока нет — они появятся после первого прогона."]
    ряды.append([("Все файлы", "arcs:0"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _файлы_список(chat: str, страница: int, mid, прив: dict) -> None:
    try:
        файлы = _артефакты_список(chat, прив, 100)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Список файлов", ex, f"arcs:{страница}")
        return
    if not файлы:
        текст = "<b>Файлы</b>\n\nФайлов пока нет — они появятся после первого прогона."
        разметка = kb([("◀ Отчёты", "reports"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    по = 5
    всего_стр = max(1, -(-len(файлы) // по))
    страница = max(0, min(страница, всего_стр - 1))
    кусок = файлы[страница * по:(страница + 1) * по]
    кнопки = []
    for ар in кусок:
        aid = str(ар.get("id") or "")
        а = алиас(chat, "art", aid)
        кнопки.append((f"{_сокр(ар.get('имя') or 'файл', 30)} · {_размер(ар.get('размер'))}",
                       f"ar:{а}"))
    нав = []
    if страница > 0:
        нав.append(("◀ Назад", f"arcs:{страница - 1}"))
    нав.append((f"{страница + 1}/{всего_стр}", "noop"))
    if страница < всего_стр - 1:
        нав.append(("Вперёд ▶", f"arcs:{страница + 1}"))
    текст = f"<b>Файлы · {len(файлы)}</b>"
    разметка = kb(*[[к] for к in кнопки], нав,
                  [("◀ Отчёты", "reports"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _артефакт_найти(chat: str, прив: dict, aid: str) -> dict | None:
    for ар in _артефакты_список(chat, прив, 100):
        if str(ар.get("id") or "") == aid:
            return ар
    return None


def _карточка_файла(chat: str, а: str, mid, прив: dict) -> None:
    aid = из_алиаса(chat, а, "art")
    if not aid:
        текст = "<b>Карточка устарела</b>\n\nОткройте файлы заново."
        разметка = kb([("Файлы", "arcs:0")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    try:
        ар = _артефакт_найти(chat, прив, aid)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Карточка файла", ex, f"ar:{а}")
        return
    if not ар:
        текст = "<b>Файл не найден</b>\n\nВозможно, список обновился."
        разметка = kb([("Файлы", "arcs:0"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    строки = [f"<b>{esc(_сокр(ар.get('имя') or 'файл', 160))}</b>", "",
              f"Размер: {esc(_размер(ар.get('размер')))} · {esc(ар.get('mime') or '—')}"]
    if ар.get("отдел"):
        строки.append(f"Отдел: {esc(ар.get('отдел'))}")
    if ар.get("автор"):
        строки.append(f"Автор: {esc(_сокр(ар.get('автор'), 80))}")
    if ар.get("тул"):
        строки.append(f"Тул: {esc(_сокр(ар.get('тул'), 80))}")
    if ар.get("прогон"):
        строки.append(f"Прогон: {esc(_короткий_ид(ар.get('прогон')))}")
    разметка = kb([("Скачать файл", f"af:{а}")],
                  [("◀ Файлы", "arcs:0"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _скачать_файл(chat: str, а: str, mid, прив: dict) -> None:
    aid = из_алиаса(chat, а, "art")
    if not aid:
        _карточка_файла(chat, а, mid, прив)
        return
    try:
        ар = _артефакт_найти(chat, прив, aid) or {}
        данные, ct, имя_файла = _скачать_платформа(прив, f"/api/artifacts/{aid}", chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Скачивание файла", ex, f"af:{а}")
        return
    имя = str(ар.get("имя") or имя_файла or "file.bin")
    mime = str(ct or ар.get("mime") or "")
    if len(данные) > _ПРЕДЕЛ_ФАЙЛА or not _док_mime(mime, имя):
        причина = "файл больше 20 МБ" if len(данные) > _ПРЕДЕЛ_ФАЙЛА else "тип файла не документ"
        текст = ("<b>Файл нельзя отправить в чат</b>\n\n"
                 f"{esc(_сокр(имя, 100))} — {причина}.\nОткройте его в ABOP.")
        разметка = kb([("Открыть в ABOP", ABOP_WEB, "url")],
                      [("◀ Файлы", "arcs:0"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    подпись = (f"<b>{esc(_сокр(имя, 120))}</b>\n"
               f"{esc(_размер(len(данные)))} · файл ушёл в Telegram (внешний сервис).")
    ок = send_document(chat, имя, данные, подпись,
                       kb([("◀ Файлы", "arcs:0"), ("Рабочий стол", "menu")]))
    if not ок:
        текст = ("<b>Не удалось отправить файл</b>\n\n"
                 "Telegram не принял файл. Попробуйте ещё раз или откройте его в ABOP.")
        разметка = kb([("Повторить", f"af:{а}"), ("Открыть в ABOP", ABOP_WEB, "url")],
                      [("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    текст = ("<b>Файл отправлен</b>\n\n"
             f"{esc(_сокр(имя, 120))} · {esc(_размер(len(данные)))}\nФайл в сообщении ниже.")
    разметка = kb([("◀ Файлы", "arcs:0"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _скачать_отчёт(chat: str, а: str, mid, прив: dict) -> None:
    rid = из_алиаса(chat, а, "run")
    if not rid:
        текст = "<b>Карточка устарела</b>\n\nОткройте список прогонов заново."
        разметка = kb([("Прогоны", "runs")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    инфо = {}
    try:
        т = _платформа(прив, "GET", f"/api/runs/{rid}", tg_id=chat)
        if isinstance(т, dict):
            инфо = т if not (isinstance(т.get("run"), dict) and not т.get("run_id")) else т["run"]
    except RuntimeError as ex:
        if _код_ошибки(ex) == 401:
            _ответ_ошибкой(chat, mid, "Отчёт PDF", ex)
            return
    try:
        данные, _ct, имя_файла = _скачать_платформа(прив,
                                                    f"/api/runs/{rid}/report?format=pdf", chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Отчёт PDF", ex, f"rp:{а}")
        return
    if len(данные) > _ПРЕДЕЛ_ФАЙЛА:
        текст = ("<b>Отчёт больше 20 МБ</b>\n\n"
                 "Telegram не примет такой файл. Откройте отчёт в ABOP — там его можно скачать.")
        разметка = kb([("Открыть в ABOP", ABOP_WEB, "url")],
                      [("◀ Прогоны", "runs"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    имя = имя_файла or f"отчёт-{_короткий_ид(rid)}.pdf"
    if not имя.lower().endswith(".pdf"):
        имя += ".pdf"
    агент = инфо.get("agent_name") or инфо.get("agent_id") or "прогон"
    подпись = (f"<b>Отчёт по прогону {esc(_короткий_ид(rid))}</b>\n"
               f"{esc(_сокр(агент, 80))} · {esc(дата_мск(инфо.get('created_at')) or дата_мск(time.time()))}\n"
               "Файл ушёл в Telegram (внешний сервис).")
    ок = send_document(chat, имя, данные, подпись,
                       kb([("◀ Прогоны", "runs"), ("Рабочий стол", "menu")]))
    if not ок:
        текст = ("<b>Не удалось отправить отчёт</b>\n\n"
                 "Telegram не принял файл. Попробуйте ещё раз или откройте отчёт в ABOP.")
        разметка = kb([("Повторить", f"rp:{а}"), ("Открыть в ABOP", ABOP_WEB, "url")],
                      [("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    текст = ("<b>Отчёт отправлен</b>\n\n"
             f"Прогон {esc(_короткий_ид(rid))} · файл в сообщении ниже.")
    разметка = kb([("◀ Прогоны", "runs"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


# ── права доступа ──────────────────────────────────────────────────────────────
ВИДЫ_РЕСУРСОВ = (
    ("role", "Роль"), ("dept", "Отдел"), ("system", "Система"), ("tool", "Инструмент"),
    ("models", "Модели"), ("llm_key", "Ключ LLM"), ("channel", "Канал"),
    ("mcp_client", "MCP-клиент"), ("agent", "Агент"), ("workspace", "Рабочее место"),
)
ВИД_РУС = dict(ВИДЫ_РЕСУРСОВ)
ДЕЙСТВИЯ_РУС = {"allow": "Разрешить", "read": "Читать", "write": "Изменить",
                "confirm": "Подтверждать"}
ДЕЙСТВИЯ_ПО_ВИДУ = {"system": ("read", "write", "allow"),
                    "tool": ("read", "write", "allow"),
                    "agent": ("read", "write", "allow")}
СОСТОЯНИЕ_ЗАЯВКИ = {"open": "открыта", "granted": "выдана", "denied": "отклонена",
                     "cancelled": "отменена"}
ПРЕДМЕТ_ЗАЯВКИ = {"user": "сотрудник", "agent": "агент", "dept": "отдел"}


def _действия_ресурса(вид: str, элемент: dict | None = None) -> tuple[str, ...]:
    if isinstance(элемент, dict):
        for ключ in ("actions", "ops", "действия"):
            з = элемент.get(ключ)
            if isinstance(з, list) and з:
                годные = tuple(str(x) for x in з if str(x) in ДЕЙСТВИЯ_РУС)
                if годные:
                    return годные
    return ДЕЙСТВИЯ_ПО_ВИДУ.get(вид, ("allow",))


def _права(chat: str, mid, прив: dict) -> None:
    try:
        м = _платформа(прив, "GET", "/api/rights/me", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Права доступа", ex, "rights")
        return
    м = м if isinstance(м, dict) else {}
    отделы = м.get("depts") if isinstance(м.get("depts"), list) else []
    строки = ["<b>Права доступа</b>", "",
              f"{esc(_имя(прив))} · {esc(_роль(м.get('level') or прив.get('level')))}",
              f"Отделы: {esc(', '.join(str(x) for x in отделы) or _отдел(прив.get('department')))}"]
    if м.get("ceiling"):
        строки.append(f"Потолок: {esc(_значение(м.get('ceiling'), 120))}")
    if м.get("why_level"):
        строки.append(f"Уровень: {esc(_сокр(м.get('why_level'), 160))}")
    заявок = _инт(м.get("requests_open"))
    строки.append(f"Открытых заявок: {заявок}")
    может = м.get("can") if isinstance(м.get("can"), dict) else {}
    ряды: list[list[tuple]] = []
    if может.get("request", True):
        ряды.append([("Запросить доступ", "rq:new"),
                     ("Мои заявки" + (f" · {заявок}" if заявок else ""), "rq:list")])
    if "rights_decide" in _области(прив) or может.get("grant"):
        ряды.append([("Заявки на права", "rq:adm")])
    ряды.append([("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _права_выбор_вида(chat: str, mid, прив: dict, примечание: str = "") -> None:
    строки = ["<b>Запросить доступ · что нужно?</b>", "",
              примечание or "Выберите вид ресурса — затем напишете его название или id."]
    кнопки = [(название, f"rq:k:{вид}") for вид, название in ВИДЫ_РЕСУРСОВ]
    разметка = kb(*_сетка(кнопки, 2), [("Отмена", "rights")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _права_новая(chat: str, mid, прив: dict) -> None:
    сбросить_состояние(chat)
    try:
        _платформа(прив, "GET", "/api/rights/catalog", tg_id=chat)
    except RuntimeError as ex:
        if _код_ошибки(ex) == 403:
            _права_выбор_вида(chat, mid, прив,
                              "Каталог доступен администратору, поэтому вид и id ресурса "
                              "укажете вручную.")
            return
        _ответ_ошибкой(chat, mid, "Каталог прав", ex, "rq:new")
        return
    текст = ("<b>Запросить доступ</b>\n\n"
             "Напишите название ресурса или его id — например, «реестр договоров» или "
             "«tool:...». Я поищу подходящее в каталоге платформы.")
    разметка = kb([("Отмена", "rights")])
    if mid:
        edit(chat, mid, текст, разметка)
        промпт = mid
    else:
        промпт = say(chat, текст, разметка) or 0
    поставить_состояние(chat, "rq_find", {"mid": int(промпт or 0)})


def _права_поиск_ответ(chat: str, msg: dict, прив: dict, сд: dict) -> None:
    запрос = str(msg.get("text") or "").strip()
    if not запрос:
        return
    mid = int(сд.get("mid") or 0) or None
    try:
        отв = _платформа(прив, "GET", f"/api/rights/catalog?q={quote(запрос)}", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Поиск в каталоге", ex)
        return
    items = отв.get("items") if isinstance(отв, dict) else None
    items = [x for x in (items or []) if isinstance(x, dict)]
    if not items:
        текст = ("<b>Ничего не нашлось</b>\n\n"
                 f"По запросу «{esc(_сокр(запрос, 80))}» в каталоге пусто. "
                 "Попробуйте другое слово или /cancel.")
        разметка = kb([("Отмена", "rights")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            промпт = say(chat, текст, разметка) or 0
            поставить_состояние(chat, "rq_find", {"mid": int(промпт or 0)})
        return
    первые = items[:5]
    кнопки = []
    for смещение, э in enumerate(первые):
        вид = str(э.get("kind") or "")
        название = str(э.get("name") or э.get("id") or "")
        кнопки.append((f"{ВИД_РУС.get(вид, вид)}: {_сокр(название, 24)}", f"rq:p:{смещение}"))
    строки = [f"<b>Найдено · {len(items)}</b>", ""]
    if len(items) > 5:
        строки.append("Показаны первые 5 — уточните запрос, если нужного нет.")
    разметка = kb(*[[к] for к in кнопки], [("Отмена", "rights")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
        новый_mid = mid
    else:
        новый_mid = say(chat, текст, разметка) or 0
    поставить_состояние(chat, "rq_pick", {"items": первые, "mid": int(новый_mid or 0)})


def _права_ресурс_ответ(chat: str, msg: dict, прив: dict, сд: dict) -> None:
    запрос = str(msg.get("text") or "").strip()
    if not запрос:
        return
    вид = str(сд.get("kind") or "")
    if вид not in ВИД_РУС:
        сбросить_состояние(chat)
        _права_выбор_вида(chat, int(сд.get("mid") or 0) or None, прив)
        return
    mid = int(сд.get("mid") or 0) or None
    _права_действие_шаг(chat, mid, прив, вид, запрос, запрос)


def _права_действие_шаг(chat: str, mid, прив: dict, вид: str, res_id: str,
                        res_name: str, элемент: dict | None = None) -> None:
    действия = _действия_ресурса(вид, элемент)
    назв = _сокр(res_name or res_id, 100)
    строки = ["<b>Запросить доступ</b>", "",
              f"Ресурс: {esc(ВИД_РУС.get(вид, вид))}: {esc(назв)}",
              f"id: <code>{esc(_сокр(res_id, 80))}</code>", "",
              "Что нужно делать с ресурсом?"]
    кнопки = [(ДЕЙСТВИЯ_РУС.get(а, а), f"rq:o:{а}") for а in действия]
    if mid:
        edit(chat, mid, "\n".join(строки), kb(*_сетка(кнопки, 2), [("Отмена", "rights")]))
        карт_mid = mid
    else:
        карт_mid = say(chat, "\n".join(строки),
                       kb(*_сетка(кнопки, 2), [("Отмена", "rights")])) or 0
    поставить_состояние(chat, "rq_action", {
        "res_kind": вид, "res_id": res_id, "res_name": назв,
        "действия": list(действия), "mid": int(карт_mid or 0)})


def _права_вид_выбран(chat: str, вид: str, mid, прив: dict) -> None:
    if вид not in ВИД_РУС:
        текст = "<b>Неизвестный вид ресурса</b>"
        разметка = kb([("Назад", "rq:new")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    текст = ("<b>Запросить доступ · " + esc(ВИД_РУС[вид]) + "</b>\n\n"
             "Напишите id или название ресурса — например, «Аудит» или «tool:sber».")
    разметка = kb([("Отмена", "rights")])
    if mid:
        edit(chat, mid, текст, разметка)
        промпт = mid
    else:
        промпт = say(chat, текст, разметка) or 0
    поставить_состояние(chat, "rq_id", {"kind": вид, "mid": int(промпт or 0)})


def _права_ресурс_выбран(chat: str, idx: int, mid, прив: dict) -> None:
    вид, сд = состояние(chat)
    if вид != "rq_pick":
        текст = "<b>Список устарел</b>\n\nНачните запрос заново."
        разметка = kb([("Запросить доступ", "rq:new")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    items = сд.get("items") if isinstance(сд.get("items"), list) else []
    if not (0 <= idx < len(items)) or not isinstance(items[idx], dict):
        текст = "<b>Ресурс не найден</b>\n\nНачните запрос заново."
        разметка = kb([("Запросить доступ", "rq:new")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    э = items[idx]
    res_kind = str(э.get("kind") or "")
    res_id = str(э.get("id") or "")
    res_name = str(э.get("name") or res_id)
    _права_действие_шаг(chat, mid, прив, res_kind, res_id, res_name, э)


def _права_действие_выбрано(chat: str, действие: str, mid, прив: dict) -> None:
    вид, сд = состояние(chat)
    if вид != "rq_action":
        текст = "<b>Запрос устарел</b>\n\nНачните заново."
        разметка = kb([("Запросить доступ", "rq:new")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    допустимые = сд.get("действия") if isinstance(сд.get("действия"), list) else ["allow"]
    if действие not in допустимые or действие not in ДЕЙСТВИЯ_РУС:
        действие = "allow"
    строки = ["<b>Запросить доступ · срок</b>", "",
              (f"Ресурс: {esc(ВИД_РУС.get(str(сд.get('res_kind')), str(сд.get('res_kind'))))}: "
               f"{esc(сд.get('res_name') or сд.get('res_id'))}"),
              f"Действие: {esc(ДЕЙСТВИЯ_РУС.get(действие, действие))}", "",
              "На какой срок нужен доступ?",
              "Бессрочный доступ запрашивают через администратора в ABOP."]
    разметка = kb([("30 дней", "rq:t:30"), ("90 дней", "rq:t:90")],
                  [("365 дней", "rq:t:365")], [("Отмена", "rights")])
    if mid:
        edit(chat, mid, "\n".join(строки), разметка)
        карт_mid = mid
    else:
        карт_mid = say(chat, "\n".join(строки), разметка) or 0
    поставить_состояние(chat, "rq_term", {
        **{к: сд.get(к) for к in ("res_kind", "res_id", "res_name")},
        "action": действие, "mid": int(карт_mid or 0)})


def _права_срок_выбран(chat: str, days: int, mid, прив: dict) -> None:
    вид, сд = состояние(chat)
    if вид != "rq_term":
        текст = "<b>Запрос устарел</b>\n\nНачните заново."
        разметка = kb([("Запросить доступ", "rq:new")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    if days not in (30, 90, 365):
        days = 90
    res_kind = str(сд.get("res_kind") or "")
    строки = ["<b>Запросить доступ · основание</b>", "",
              f"Ресурс: {esc(ВИД_РУС.get(res_kind, res_kind))}: {esc(сд.get('res_name') or сд.get('res_id'))}",
              (f"Действие: {esc(ДЕЙСТВИЯ_РУС.get(str(сд.get('action')), str(сд.get('action'))))} · "
               f"срок: {days} дней"), "",
              "Напишите, зачем нужен доступ — это увидит администратор."]
    разметка = kb([("Отмена", "rights")])
    if mid:
        edit(chat, mid, "\n".join(строки), разметка)
        промпт = mid
    else:
        промпт = say(chat, "\n".join(строки), разметка) or 0
    поставить_состояние(chat, "rq_basis", {
        "res_kind": res_kind, "res_id": str(сд.get("res_id") or ""),
        "res_name": str(сд.get("res_name") or ""),
        "action": str(сд.get("action") or "allow"), "days": days,
        "mid": int(промпт or 0)})


def _права_основание_ответ(chat: str, msg: dict, прив: dict, сд: dict) -> None:
    основание = str(msg.get("text") or "").strip()
    mid = int(сд.get("mid") or 0) or None
    if len(основание) < 3:
        текст = ("<b>Основание слишком короткое</b>\n\n"
                 "Напишите хотя бы пару слов: зачем нужен доступ. Или /cancel.")
        разметка = kb([("Отмена", "rights")])
        if mid:
            edit(chat, mid, текст, разметка)
        return
    res_kind = str(сд.get("res_kind") or "")
    строки = ["<b>Проверьте заявку</b>", "",
              f"Кому: {esc(_имя(прив))}",
              f"Ресурс: {esc(ВИД_РУС.get(res_kind, res_kind))}: {esc(сд.get('res_name') or сд.get('res_id'))}",
              f"Действие: {esc(ДЕЙСТВИЯ_РУС.get(str(сд.get('action')), str(сд.get('action'))))}",
              f"Срок: {сд.get('days')} дней",
              f"Основание: {esc(_сокр(основание, 220))}"]
    разметка = kb([("Отправить заявку", "rq:send"), ("Отмена", "rq:cancel")])
    Новое = {к: сд.get(к) for к in ("res_kind", "res_id", "res_name", "action", "days")}
    Новое["basis"] = основание
    if mid:
        edit(chat, mid, "\n".join(строки), разметка)
        карт_mid = mid
    else:
        карт_mid = say(chat, "\n".join(строки), разметка) or 0
    Новое["mid"] = int(карт_mid or 0)
    поставить_состояние(chat, "rq_confirm", Новое)


def _права_отправить(chat: str, mid, прив: dict) -> None:
    вид, сд = состояние(chat)
    if вид != "rq_confirm":
        текст = "<b>Заявка устарела</b>\n\nНачните запрос заново."
        разметка = kb([("Запросить доступ", "rq:new")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    тело = {"subject_kind": "user", "subject_id": str(прив.get("sub") or ""),
            "res_kind": str(сд.get("res_kind") or ""),
            "res_id": str(сд.get("res_id") or ""),
            "action": str(сд.get("action") or "allow"),
            "basis": str(сд.get("basis") or "")}
    try:
        отв = _платформа(прив, "POST", "/api/rights/requests", тело, tg_id=chat)
    except RuntimeError as ex:
        код = _код_ошибки(ex)
        if код and код not in (429, 500, 502, 503, 504):
            сбросить_состояние(chat)
            _ответ_ошибкой(chat, mid, "Отправка заявки", ex)
        else:
            _ответ_ошибкой(chat, mid, "Отправка заявки", ex, "rq:send")
        return
    сбросить_состояние(chat)
    рид = str((отв or {}).get("id") or "") if isinstance(отв, dict) else ""
    if рид:
        запомнить_срок(рид, _инт(сд.get("days"), 90))
    res_kind = str(сд.get("res_kind") or "")
    текст = ("<b>Заявка отправлена</b>\n\n"
             f"{esc(ВИД_РУС.get(res_kind, res_kind))}: {esc(сд.get('res_name') or сд.get('res_id'))}\n"
             f"Действие: {esc(ДЕЙСТВИЯ_РУС.get(str(сд.get('action')), str(сд.get('action'))))} · "
             f"срок: {сд.get('days')} дней\n\n"
             "Администратор увидит её и решит. Статус — в «Мои заявки».")
    разметка = kb([("Мои заявки", "rq:list")],
                  [("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _мои_заявки(chat: str, страница: int, mid, прив: dict) -> None:
    сбросить_состояние(chat)
    try:
        отв = _платформа(прив, "GET", "/api/rights/requests?state=&mine=true", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Мои заявки", ex, f"rq:lp:{страница}")
        return
    список = отв if isinstance(отв, list) else (
        (отв.get("requests") if isinstance(отв, dict) else None) or [])
    список = [x for x in список if isinstance(x, dict)]
    if not список:
        текст = ("<b>Мои заявки</b>\n\n"
                 "Заявок пока нет. Если нужен доступ — нажмите «Запросить доступ».")
        разметка = kb([("Запросить доступ", "rq:new")],
                      [("◀ Права", "rights"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    по = 5
    всего_стр = max(1, -(-len(список) // по))
    страница = max(0, min(страница, всего_стр - 1))
    кусок = список[страница * по:(страница + 1) * по]
    строки = ["<b>Мои заявки</b>", ""]
    кнопки = []
    for з in кусок:
        вид = str(з.get("resource_kind") or "")
        ресурс = f"{ВИД_РУС.get(вид, вид)}: {_сокр(з.get('resource_id') or '—', 30)}"
        действие = ДЕЙСТВИЯ_РУС.get(str(з.get("action") or ""), str(з.get("action") or ""))
        сост = СОСТОЯНИЕ_ЗАЯВКИ.get(str(з.get("state") or ""), str(з.get("state") or "—"))
        строка = f"• {ресурс} · {действие} · {сост}"
        if з.get("state") == "denied" and з.get("deny_reason"):
            строка += f" — {_сокр(з.get('deny_reason'), 100)}"
        строки.append(esc(строка))
        if з.get("state") == "open" and з.get("id"):
            rid = str(з.get("id"))
            кнопки.append((f"Отменить · {_сокр(ресурс, 28)}", f"rq:x:{rid}"))
    нав = []
    if страница > 0:
        нав.append(("◀ Назад", f"rq:lp:{страница - 1}"))
    нав.append((f"{страница + 1}/{всего_стр}", "noop"))
    if страница < всего_стр - 1:
        нав.append(("Вперёд ▶", f"rq:lp:{страница + 1}"))
    ряды: list[list[tuple]] = [[к] for к in кнопки]
    if нав:
        ряды.append(нав)
    ряды.append([("Запросить доступ", "rq:new")])
    ряды.append([("◀ Права", "rights"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _заявка_из_списка(список, rid: str) -> dict | None:
    for з in (список or []):
        if isinstance(з, dict) and str(з.get("id") or "") == str(rid):
            return з
    return None


def _заявка_отмена_карточка(chat: str, rid: str, mid, прив: dict) -> None:
    try:
        отв = _платформа(прив, "GET", "/api/rights/requests?state=&mine=true", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Отмена заявки", ex, f"rq:x:{rid}")
        return
    список = отв if isinstance(отв, list) else (
        (отв.get("requests") if isinstance(отв, dict) else None) or [])
    з = _заявка_из_списка(список, rid)
    if not з:
        текст = "<b>Заявка не найдена</b>\n\nВозможно, список уже обновился."
        разметка = kb([("Мои заявки", "rq:list")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    вид = str(з.get("resource_kind") or "")
    текст = ("<b>Отменить заявку?</b>\n\n"
             f"{esc(ВИД_РУС.get(вид, вид))}: {esc(_сокр(з.get('resource_id') or '—', 60))}\n"
             f"Действие: {esc(ДЕЙСТВИЯ_РУС.get(str(з.get('action') or ''), str(з.get('action') or '')))}\n\n"
             "Заявка исчезнет из очереди администратора.")
    разметка = kb([("Да, отменить", f"rq:xy:{rid}")], [("Назад", "rq:list")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _заявка_отменить(chat: str, rid: str, mid, прив: dict) -> None:
    try:
        _платформа(прив, "POST", f"/api/rights/requests/{rid}/cancel", {}, tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Отмена заявки", ex, f"rq:xy:{rid}")
        return
    текст = ("<b>Заявка отменена</b>\n\n"
             "Она больше не ждёт решения администратора.")
    разметка = kb([("Мои заявки", "rq:list"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _заявки_админ(chat: str, страница: int, mid, прив: dict) -> None:
    сбросить_состояние(chat)
    try:
        отв = _платформа(прив, "GET", "/api/rights/requests?state=open", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Заявки на права", ex, f"rdp:{страница}")
        return
    список = отв if isinstance(отв, list) else (
        (отв.get("requests") if isinstance(отв, dict) else None) or [])
    список = [x for x in список if isinstance(x, dict)]
    if not список:
        текст = "<b>Заявки на права</b>\n\nОткрытых заявок нет."
        разметка = kb([("◀ Права", "rights"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    по = 5
    всего_стр = max(1, -(-len(список) // по))
    страница = max(0, min(страница, всего_стр - 1))
    кусок = список[страница * по:(страница + 1) * по]
    строки = ["<b>Заявки на права · ждут решения</b>", "", f"Открытых: {len(список)}"]
    кнопки = []
    for з in кусок:
        вид = str(з.get("resource_kind") or "")
        ресурс = f"{ВИД_РУС.get(вид, вид)}: {_сокр(з.get('resource_id') or '—', 26)}"
        действие = ДЕЙСТВИЯ_РУС.get(str(з.get("action") or ""), str(з.get("action") or ""))
        строки.append(
            f"• {esc(дата_мск(з.get('requested_at')))} · "
            f"{esc(_сокр(з.get('requested_by') or '—', 24))} · {esc(ресурс)} · {esc(действие)}")
        if з.get("id"):
            кнопки.append((f"Заявка · {ресурс}", f"rd:{з.get('id')}"))
    нав = []
    if страница > 0:
        нав.append(("◀ Назад", f"rdp:{страница - 1}"))
    нав.append((f"{страница + 1}/{всего_стр}", "noop"))
    if страница < всего_стр - 1:
        нав.append(("Вперёд ▶", f"rdp:{страница + 1}"))
    ряды: list[list[tuple]] = [[к] for к in кнопки]
    if нав:
        ряды.append(нав)
    ряды.append([("◀ Права", "rights"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _все_заявки(chat: str, прив: dict) -> list[dict]:
    отв = _платформа(прив, "GET", "/api/rights/requests?state=", tg_id=chat)
    список = отв if isinstance(отв, list) else (
        (отв.get("requests") if isinstance(отв, dict) else None) or [])
    return [x for x in список if isinstance(x, dict)]


def _заявка_карточка(chat: str, rid: str, mid, прив: dict) -> None:
    try:
        з = _заявка_из_списка(_все_заявки(chat, прив), rid)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Карточка заявки", ex, f"rd:{rid}")
        return
    if not з:
        текст = "<b>Заявка не найдена</b>\n\nВозможно, список уже обновился."
        разметка = kb([("◀ Заявки", "rq:adm"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    вид = str(з.get("resource_kind") or "")
    действие = ДЕЙСТВИЯ_РУС.get(str(з.get("action") or ""), str(з.get("action") or ""))
    сост = str(з.get("state") or "")
    сост_рус = СОСТОЯНИЕ_ЗАЯВКИ.get(сост, сост or "—")
    sk = str(з.get("subject_kind") or "")
    строки = ["<b>Заявка на права</b>", "",
              f"Кому: {esc(ПРЕДМЕТ_ЗАЯВКИ.get(sk, sk))} {esc(_сокр(з.get('subject_id') or '—', 40))}",
              f"Ресурс: {esc(ВИД_РУС.get(вид, вид))}: {esc(_сокр(з.get('resource_id') or '—', 80))}",
              f"Действие: {esc(действие)}",
              f"Срок в заявке: {желаемый_срок(rid) or 'не указан'}",
              f"Основание: {esc(_сокр(з.get('basis') or '—', 200))}",
              (f"Подана: {esc(дата_мск(з.get('requested_at')))} · "
               f"{esc(_сокр(з.get('requested_by') or '—', 36))}"),
              f"Статус: {esc(сост_рус)}"]
    if з.get("deny_reason"):
        строки.append(f"Причина отказа: {esc(_сокр(з.get('deny_reason'), 160))}")
    if з.get("decided_at"):
        строки.append(f"Решена: {esc(дата_мск(з.get('decided_at')))}")
    ряды: list[list[tuple]] = []
    if сост == "open" and "rights_decide" in _области(прив):
        строки.append("Бессрочно и высокорисковые права — только в ABOP.")
        дни = желаемый_срок(rid)
        ряды.append([("Выдать 30 дн", f"rd:a:{rid}:30"), ("Выдать 90 дн", f"rd:a:{rid}:90")])
        ряд = [("Выдать 365 дн", f"rd:a:{rid}:365")]
        if дни and дни not in (30, 90, 365):
            ряд.append((f"Выдать {дни} дн", f"rd:a:{rid}:{дни}"))
        ряды.append(ряд)
        ряды.append([("Отклонить", f"rd:n:{rid}")])
    elif сост == "open":
        строки.append("Решать заявку может только администратор.")
    ряды.append([("◀ Заявки", "rq:adm"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _заявка_выдать(chat: str, rid: str, дни: int, mid, прив: dict) -> None:
    if дни <= 0:
        дни = 90
    try:
        з = _заявка_из_списка(_все_заявки(chat, прив), rid)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Выдача доступа", ex, f"rd:a:{rid}:{дни}")
        return
    if not з:
        текст = "<b>Заявка не найдена</b>\n\nВозможно, список уже обновился."
        разметка = kb([("◀ Заявки", "rq:adm")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    if str(з.get("state") or "") != "open":
        текст = ("<b>Заявка уже решена</b>\n\n"
                 f"Состояние: {esc(СОСТОЯНИЕ_ЗАЯВКИ.get(str(з.get('state')), str(з.get('state'))))}.")
        разметка = kb([("◀ Заявки", "rq:adm")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    тело = {"grant": {"term": {"days": дни}, "basis": str(з.get("basis") or "заявка в боте")}}
    try:
        _платформа(прив, "POST", f"/api/rights/requests/{rid}/decide", тело, tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Выдача доступа", ex, f"rd:a:{rid}:{дни}")
        return
    вид = str(з.get("resource_kind") or "")
    раздел = "·"
    текст = ("<b>Доступ выдан</b>\n\n"
             f"{esc(ВИД_РУС.get(вид, вид))}: {esc(_сокр(з.get('resource_id') or '—', 80))}\n"
             f"Кому: {esc(ПРЕДМЕТ_ЗАЯВКИ.get(str(з.get('subject_kind')), str(з.get('subject_kind'))))} "
             f"{esc(_сокр(з.get('subject_id') or '—', 36))}\n"
             f"Срок: {дни} дней {раздел} основание: {esc(_сокр(з.get('basis') or '—', 120))}")
    разметка = kb([("◀ Заявки", "rq:adm"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _заявка_отклонить_начать(chat: str, rid: str, mid, прив: dict) -> None:
    try:
        з = _заявка_из_списка(_все_заявки(chat, прив), rid)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Отклонение заявки", ex, f"rd:n:{rid}")
        return
    if not з:
        текст = "<b>Заявка не найдена</b>\n\nВозможно, список уже обновился."
        разметка = kb([("◀ Заявки", "rq:adm")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    if str(з.get("state") or "") != "open":
        текст = ("<b>Заявка уже решена</b>\n\n"
                 f"Состояние: {esc(СОСТОЯНИЕ_ЗАЯВКИ.get(str(з.get('state')), str(з.get('state'))))}.")
        разметка = kb([("◀ Заявки", "rq:adm")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    вид = str(з.get("resource_kind") or "")
    ресурс = f"{ВИД_РУС.get(вид, вид)}: {_сокр(з.get('resource_id') or '—', 80)}"
    промпт = say(chat, ("<b>Отклонить заявку</b>\n\n"
                        f"{esc(ресурс)}\n\n"
                        "Напишите причину отказа — её увидит заявитель. Или /cancel."),
                 force())
    поставить_состояние(chat, "reason", {
        "kind": "rights_deny", "id": rid, "ресурс": ресурс, "mid": int(промпт or 0)})


# ── уведомления ────────────────────────────────────────────────────────────────
ФЛАГИ_УВЕДОМЛЕНИЙ = (("dec", "decisions", "Решения"), ("runs", "runs", "Прогоны"),
                      ("rts", "rights", "Права"), ("rep", "reports", "Отчёты"),
                      ("dig", "digest", "Дайджест"))


def _карточка_уведомлений(прив: dict) -> tuple[str, dict]:
    пред = прив.get("prefs") or {}
    mode = str(пред.get("mode") or "all")
    строки = ["<b>Уведомления</b>", "", f"Режим: {esc(_режим_рус(mode))}"]
    if mode == "all":
        строки += ["", "Категории — нажмите, чтобы включить или выключить:"]
        for _, ключ, подпись in ФЛАГИ_УВЕДОМЛЕНИЙ:
            строки.append(f"{'✓' if пред.get(ключ, True) else '○'} {подпись}")
        тихо_с = str(пред.get("quiet_from") or "")
        тихо_по = str(пред.get("quiet_to") or "")
        if тихо_с and тихо_по:
            строки.append(f"Тихие часы: с {esc(тихо_с)} до {esc(тихо_по)} "
                          f"({esc(пред.get('tz') or 'Europe/Moscow')})")
        else:
            строки.append("Тихие часы: выключены")
    elif mode == "decisions":
        строки += ["", "Присылать буду только то, что ждёт вашего решения."]
    else:
        строки += ["", "Бот молчит. Вы всегда можете открыть его командой /menu."]
    ряды: list[list[tuple]] = [
        [("Всё важное", "nt:mode:all"), ("Только решения", "nt:mode:dec")],
        [("Выключить", "nt:mode:off")],
    ]
    if mode == "all":
        флаги = []
        for код, ключ, подпись in ФЛАГИ_УВЕДОМЛЕНИЙ:
            знак = "✓ " if пред.get(ключ, True) else "○ "
            флаги.append((знак + подпись, f"nt:t:{код}"))
        ряды.extend(_сетка(флаги, 2))
        тихо_с = str(пред.get("quiet_from") or "")
        тихо_по = str(пред.get("quiet_to") or "")
        т20 = "✓ " if (тихо_с, тихо_по) == ("20:00", "09:00") else ""
        т22 = "✓ " if (тихо_с, тихо_по) == ("22:00", "08:00") else ""
        тоф = "✓ " if not (тихо_с and тихо_по) else ""
        ряды.append([(т20 + "Тихие 20:00–09:00", "nt:q:20:9"),
                     (т22 + "Тихие 22:00–08:00", "nt:q:22:8")])
        ряды.append([(тоф + "Без тихих часов", "nt:q:off")])
    ряды.append([("Рабочий стол", "menu")])
    return "\n".join(строки), kb(*ряды)


def _уведомления(chat: str, mid, прив: dict) -> None:
    try:
        _обновить_из_me(chat, прив)
    except RuntimeError as ex:
        if _код_ошибки(ex) == 401:
            _ответ_ошибкой(chat, mid, "Уведомления", ex)
            return
    текст, разметка = _карточка_уведомлений(прив)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _nt_mode(chat: str, mid, прив: dict, mode: str) -> None:
    mode = {"dec": "decisions", "decisions": "decisions", "off": "off"}.get(mode, "all")
    пред = dict(прив.get("prefs") or {})
    пред["mode"] = mode
    try:
        _изменить_настройки(прив, prefs=пред)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Настройка уведомлений", ex, f"nt:mode:{mode}")
        return
    текст, разметка = _карточка_уведомлений(прив)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _nt_toggle(chat: str, mid, прив: dict, код: str) -> None:
    ключ = next((к for кк, к, _ in ФЛАГИ_УВЕДОМЛЕНИЙ if кк == код), "")
    if not ключ:
        return
    пред = dict(прив.get("prefs") or {})
    if str(пред.get("mode") or "all") != "all":
        пред["mode"] = "all"
    пред[ключ] = not bool(пред.get(ключ, True))
    try:
        _изменить_настройки(прив, prefs=пред)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Настройка уведомлений", ex, f"nt:t:{код}")
        return
    текст, разметка = _карточка_уведомлений(прив)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _nt_quiet(chat: str, mid, прив: dict, части: list[str]) -> None:
    # части = ["nt", "q", "off"] или ["nt", "q", "20", "9"]
    пред = dict(прив.get("prefs") or {})
    if len(части) >= 3 and части[2] == "off":
        пред["quiet_from"] = ""
        пред["quiet_to"] = ""
        ключ_повтора = "nt:q:off"
    else:
        try:
            с = int(части[2])
            по = int(части[3])
        except (IndexError, ValueError):
            return
        с, по = с % 24, по % 24
        пред["quiet_from"] = f"{с:02d}:00"
        пред["quiet_to"] = f"{по:02d}:00"
        ключ_повтора = f"nt:q:{с}:{по}"
    try:
        _изменить_настройки(прив, prefs=пред)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Тихие часы", ex, ключ_повтора)
        return
    текст, разметка = _карточка_уведомлений(прив)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


# ── админка: пользователи ──────────────────────────────────────────────────────
СТР_ЮЗЕРОВ = 6
РОЛИ_ФИЛЬТР = ("-",) + ROLES
_кэш_юзеров: dict = {"t": 0.0, "данные": []}
_замок_кэша_юзеров = threading.Lock()


def _сбросить_кэш_юзеров() -> None:
    with _замок_кэша_юзеров:
        _кэш_юзеров["t"] = 0.0
        _кэш_юзеров["данные"] = []


def юзеры_платформы(токен: str = "") -> list[dict]:
    сейчас = time.time()
    with _замок_кэша_юзеров:
        if _кэш_юзеров["данные"] and сейчас - _кэш_юзеров["t"] < 12.0:
            return [dict(ю) for ю in _кэш_юзеров["данные"]]
    отв = вызов("GET", "/api/admin/users", токен=токен)
    данные = [ю for ю in ((отв or {}).get("users") or []) if isinstance(ю, dict)]
    with _замок_кэша_юзеров:
        _кэш_юзеров["t"] = time.time()
        _кэш_юзеров["данные"] = данные
    return [dict(ю) for ю in данные]


def _юзеры_для(chat: str, прив: dict) -> list[dict]:
    try:
        return юзеры_платформы(str(прив.get("токен") or ""))
    except RuntimeError as ex:
        if _код_ошибки(ex) == 401 and chat:
            удалить_привязку(chat)
        raise


def отделы_из(юз: list[dict]) -> list[str]:
    вс = {(ю.get("department") or "").strip() for ю in юз}
    вс -= {"*", "—", ""}
    return sorted(вс)


def _патч(chat: str, uid: str, тело: dict, cbid, что: str, *, токен: str = "") -> bool:
    try:
        вызов("PATCH", f"/api/admin/users/{uid}", тело, токен=токен)
    except Exception as ex:  # noqa: BLE001
        answer(cbid, f"{что}: не удалось")
        текст, разметка = _ошибка_карточка(что, ex, f"u:{uid}")
        say(chat, текст, разметка)
        return False
    _сбросить_кэш_юзеров()
    return True


def _список_юзеров(chat: str, стр: int = 0, роль_i: int = 0, отд_i: int = 0,
                   mid=None, прив: dict | None = None) -> None:
    прив = прив or привязка(chat)
    if not прив:
        _объяснение_приглашения(chat, mid)
        return
    try:
        юз = _юзеры_для(chat, прив)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Список пользователей", ex, f"l:{стр}:{роль_i}:{отд_i}")
        return
    роль = РОЛИ_ФИЛЬТР[роль_i] if 0 <= роль_i < len(РОЛИ_ФИЛЬТР) else "-"
    варианты_отд = ["-"] + отделы_из(юз) + [""]
    отдел = варианты_отд[отд_i] if 0 <= отд_i < len(варианты_отд) else "-"
    ф = [ю for ю in юз
         if (роль == "-" or (ю.get("level") or "") == роль)
         and (отдел == "-" or (ю.get("department") or "").strip() == отдел)]
    всего_стр = max(1, -(-len(ф) // СТР_ЮЗЕРОВ))
    стр = max(0, min(стр, всего_стр - 1))
    кусок = ф[стр * СТР_ЮЗЕРОВ:(стр + 1) * СТР_ЮЗЕРОВ]
    кнопки = []
    for ю in кусок:
        имя = _имя(ю)
        подпись = (f"{_сокр(имя, 24)} · {_роль(ю.get('level'))} · "
                   f"{_отдел(ю.get('department'))}")
        кнопки.append((подпись, f"u:{ю.get('id')}"))
    нав = []
    if стр > 0:
        нав.append(("◀", f"l:{стр - 1}:{роль_i}:{отд_i}"))
    нав.append((f"{стр + 1}/{всего_стр}", "noop"))
    if стр < всего_стр - 1:
        нав.append(("▶", f"l:{стр + 1}:{роль_i}:{отд_i}"))
    след_роль = (роль_i + 1) % len(РОЛИ_ФИЛЬТР) if 0 <= роль_i < len(РОЛИ_ФИЛЬТР) else 0
    след_отд = (отд_i + 1) % len(варианты_отд) if 0 <= отд_i < len(варианты_отд) else 0
    метка_роли = _роль(роль) if роль != "-" else "все"
    метка_отд = _отдел(отдел) if отдел != "-" else "все"
    строки = ["<b>Пользователи</b>", "",
              f"Всего: {len(юз)} · показано: {len(ф)}",
              f"Роль: {esc(метка_роли)} · отдел: {esc(метка_отд)}"]
    if not ф:
        строки.append("Никого не нашлось — снимите фильтр.")
    разметка = kb(*[[к] for к in кнопки], нав,
                  [(f"Роль: {метка_роли} ▸", f"l:0:{след_роль}:{отд_i}"),
                   (f"Отдел: {метка_отд} ▸", f"l:0:{роль_i}:{след_отд}")],
                  [("Обновить", f"l:{стр}:{роль_i}:{отд_i}"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _карточка_юзера(chat: str, uid: str, mid, прив: dict | None = None) -> None:
    прив = прив or привязка(chat)
    if not прив:
        _объяснение_приглашения(chat, mid)
        return
    try:
        юз = _юзеры_для(chat, прив)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Карточка пользователя", ex, f"u:{uid}")
        return
    ю = next((x for x in юз if str(x.get("id") or "") == str(uid)), None)
    if not ю:
        текст = ("<b>Пользователь не найден</b>\n\nВозможно, список устарел — обновите его.")
        разметка = kb([("Обновить список", "l:0:0:0"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    отдел = (ю.get("department") or "").strip()
    вкл = bool(ю.get("enabled", True))
    тотп = bool(ю.get("totp"))
    строки = [f"<b>{esc(_сокр(_имя(ю), 120))}</b>", "",
              f"Логин: {esc(ю.get('username') or '—')}",
              f"Почта: {esc(ю.get('email') or '—')}",
              f"Роль: {esc(_роль(ю.get('level')))}",
              f"Отдел: {esc(_отдел(отдел))}",
              f"2FA: {'требуется' if тотп else 'не настроена'}",
              f"Статус: {'активен' if вкл else 'отключён'}"]
    роли_ряды = []
    for пара in (ROLES[:2], ROLES[2:]):
        роли_ряды.append([(("✓ " if (ю.get("level") or "") == р else "") + _роль(р),
                           f"ur:{uid}:{р}") for р in пара])
    варианты_отд = отделы_из(юз)
    if отдел and отдел not in варианты_отд and отдел != "*":
        варианты_отд.append(отдел)
    варианты_отд = варианты_отд[:8] + [""]
    отд_кнопки = []
    for i, о in enumerate(варианты_отд):
        метка = о or "без отдела"
        знак = " ✓" if отдел == о else ""
        отд_кнопки.append((метка + знак, f"ud:{uid}:{i}"))
    отд_ряды = _сетка(отд_кнопки, 2)
    разметка = kb(
        *роли_ряды,
        *отд_ряды,
        [("Отключить" if вкл else "Включить", f"ue:{uid}:{0 if вкл else 1}")],
        [("2FA: требовать" if not тотп else "2FA: снять", f"ut:{uid}:{0 if тотп else 1}")],
        [("Новый пароль", f"up:{uid}"), ("Сессии: выйти", f"ul:{uid}")],
        [("Пространство", f"us:{uid}"), ("Отвязать Telegram", f"uk:{uid}")],
        [("Обновить", f"u:{uid}"), ("◀ Пользователи", "l:0:0:0")],
    )
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _сменить_роль(chat: str, uid: str, роль: str, mid, прив: dict, cbid) -> None:
    if роль not in ROLES:
        answer(cbid, "Неизвестная роль")
        return
    answer(cbid, "Сохраняю…")
    if _патч(chat, uid, {"role": роль}, cbid, "Смена роли", токен=str(прив.get("токен") or "")):
        _карточка_юзера(chat, uid, mid, прив)


def _сменить_отдел(chat: str, uid: str, отд_i: int, mid, прив: dict, cbid) -> None:
    try:
        юз = _юзеры_для(chat, прив)
    except RuntimeError as ex:
        answer(cbid)
        _ответ_ошибкой(chat, mid, "Смена отдела", ex, f"u:{uid}")
        return
    прив_ю = next((x for x in юз if str(x.get("id") or "") == str(uid)), None)
    отдел_текущий = ((прив_ю or {}).get("department") or "").strip()
    варианты_отд = отделы_из(юз)
    if отдел_текущий and отдел_текущий not in варианты_отд and отдел_текущий != "*":
        варианты_отд.append(отдел_текущий)
    варианты_отд = варианты_отд[:8] + [""]
    отдел = варианты_отд[отд_i] if 0 <= отд_i < len(варианты_отд) else ""
    answer(cbid, "Сохраняю…")
    if _патч(chat, uid, {"department": отдел}, cbid, "Смена отдела",
             токен=str(прив.get("токен") or "")):
        _карточка_юзера(chat, uid, mid, прив)


def _переключить_поле(chat: str, uid: str, ключ: str, значение: int, mid, прив: dict,
                      cbid) -> None:
    тело = {ключ: bool(значение)}
    что = "Статус пользователя" if ключ == "enabled" else "2FA"
    answer(cbid, "Сохраняю…")
    if _патч(chat, uid, тело, cbid, что, токен=str(прив.get("токен") or "")):
        _карточка_юзера(chat, uid, mid, прив)


def _пароль_карточка(chat: str, uid: str, mid, прив: dict) -> None:
    текст = ("<b>Сброс пароля</b>\n\n"
             "Пароль не показывается в чате — это небезопасно. Откройте карточку сотрудника "
             "в ABOP: там можно сбросить пароль или попросить сотрудника задать его в профиле.")
    разметка = kb([("Открыть ABOP", ABOP_WEB, "url")],
                  [("◀ Карточка", f"u:{uid}")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _сессии_карточка(chat: str, uid: str, mid, прив: dict) -> None:
    try:
        _платформа(прив, "POST", f"/api/admin/users/{uid}/logout", {}, tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Отзыв сессий", ex, f"ul:{uid}")
        return
    текст = ("<b>Сессии погашены</b>\n\n"
             "Сотрудник выйдет из всех сессий — при следующем входе получит новые права.")
    разметка = kb([("◀ Карточка", f"u:{uid}"), ("Пользователи", "l:0:0:0")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _статус_пространства(п: dict) -> str:
    """Состояние воркспейса Coder словами (мост отдаёт starting/running/stopped/failed)."""
    ст = str(п.get("status") or "")
    return {"starting": "собирается — до минуты", "running": "запущено",
            "stopped": "остановлено — запускается кнопкой Start в Coder",
            "failed": "сборка не удалась — скажите администратору"}.get(ст, ст)


def _моё_пространство(chat: str, mid, прив: dict) -> None:
    """Личная карточка «Пространство»: воркспейс Coder по роли, вход через SSO-мост."""
    try:
        отв = _платформа(прив, "GET", "/api/me/space", tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Пространство", ex, "space")
        return
    п = отв if isinstance(отв, dict) else {}
    url = str(п.get("login_url") or п.get("url") or "")
    if not п.get("exists") or not url.startswith(("http://", "https://")):
        причина = str(п.get("reason") or п.get("error")
                      or "пространство ещё не создано — попробуйте ещё раз")
        текст = ("<b>Пространство</b>\n\n"
                 f"{esc(причина)}.\n\n"
                 "Тонкий клиент доступен без пространства. Войдите с логином и паролем ABOP.")
        разметка = kb([ТОНКИЙ_КЛИЕНТ], [("Повторить", "space"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    статус = _статус_пространства(п)
    строки = ["<b>Пространство</b>", "",
              f"{esc(п.get('owner') or '')}/{esc(п.get('name') or '')}" + (f" · {esc(статус)}" if статус else ""),
              f"Ссылка: {esc(url)}",
              "В пространстве: тонкий клиент ABOP и OpenCode на кредитах платформы.",
              "Вход — по логину и паролю ABOP. Без деятельности пространство останавливается через 30 минут."]
    разметка = kb([("Открыть пространство", url, "url"), ТОНКИЙ_КЛИЕНТ],
                  [("Обновить", "space"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _пространство_юзера(chat: str, uid: str, mid, прив: dict) -> None:
    """Админу: завести/проверить пространство сотрудника и показать ссылку для передачи."""
    try:
        отв = _платформа(прив, "POST", "/api/admin/spaces", {"sub": uid}, tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Пространство", ex, f"us:{uid}")
        return
    п = отв if isinstance(отв, dict) else {}
    url = str(п.get("login_url") or п.get("url") or "")
    if not п.get("exists") or not url.startswith(("http://", "https://")):
        причина = str(п.get("reason") or п.get("error") or "платформа не вернула адрес")
        текст = f"<b>Пространство не создано</b>\n\n{esc(причина)}"
        разметка = kb([("Повторить", f"us:{uid}"), ("◀ Карточка", f"u:{uid}")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    статус = _статус_пространства(п)
    строки = ["<b>Пространство</b>", "",
              f"{esc(п.get('owner') or '')}/{esc(п.get('name') or '')}" + (f" · {esc(статус)}" if статус else ""),
              f"Ссылка: {esc(url)}",
              "Передайте сотруднику: вход по его логину и паролю ABOP."]
    разметка = kb([("Открыть пространство", url, "url")],
                  [("Обновить", f"us:{uid}"), ("◀ Карточка", f"u:{uid}")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _отвязать_юзера(chat: str, uid: str, mid, прив: dict) -> None:
    try:
        отв = _платформа(прив, "PATCH", f"/api/admin/users/{uid}", {"bot_unbind": True}, tg_id=chat)
        _сбросить_кэш_юзеров()
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Отвязка Telegram", ex, f"uk:{uid}")
        return
    отв = отв if isinstance(отв, dict) else {}
    погашено = отв.get("bot_revoked")
    текст = ("<b>Telegram отвязан</b>\n\n"
             "Привязки и токен бота погашены"
             + (f": {esc(_значение(погашено))}" if погашено not in (None, "") else "")
             + ".\nПользователю понадобится новое приглашение.")
    разметка = kb([("◀ Карточка", f"u:{uid}"), ("Пользователи", "l:0:0:0")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _поиск_юзеров(chat: str, запрос: str, прив: dict) -> None:
    try:
        юз = _юзеры_для(chat, прив)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, None, "Поиск пользователей", ex, None)
        return
    иском = запрос.lower()
    найдено = [ю for ю in юз
               if иском in " ".join(str(ю.get(к) or "") for к in
                                    ("name", "username", "email", "id", "level", "department")).lower()]
    строки = [f"<b>Поиск: «{esc(_сокр(запрос, 80))}»</b>", "", f"Нашлось: {len(найдено)}"]
    if not найдено:
        строки.append("Никого не нашлось. Проверьте написание или откройте список.")
    elif len(найдено) > 6:
        строки.append("Показаны первые 6 — уточните запрос.")
    кнопки = []
    for ю in найдено[:6]:
        кнопки.append((f"{_сокр(_имя(ю), 24)} · {_роль(ю.get('level'))} · {ю.get('username') or ''}",
                       f"u:{ю.get('id')}"))
    разметка = kb(*[[к] for к in кнопки],
                  [("Пользователи", "l:0:0:0"), ("Рабочий стол", "menu")])
    say(chat, "\n".join(строки), разметка)


def _сводка(chat: str, mid, прив: dict) -> None:
    try:
        юз = _юзеры_для(chat, прив)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Сводка", ex, "stats")
        return
    по_р: dict[str, int] = {}
    по_о: dict[str, int] = {}
    for ю in юз:
        р = str(ю.get("level") or "—")
        по_р[р] = по_р.get(р, 0) + 1
        о = (ю.get("department") or "").strip() or "—"
        по_о[о] = по_о.get(о, 0) + 1
    строки = ["<b>Сводка</b>", "", f"Пользователи: {len(юз)}", ""]
    for р, n in sorted(по_р.items(), key=lambda x: -x[1]):
        строки.append(f"• {_роль(р)}: {n}")
    строки += ["", "По отделам:"]
    for о, n in sorted(по_о.items(), key=lambda x: -x[1])[:8]:
        строки.append(f"• {esc(_отдел(о))}: {n}")
    if "admin_invites" in _области(прив):
        try:
            отв = _платформа(прив, "GET", "/api/bot/invites", tg_id=chat)
            if isinstance(отв, dict):
                строки += ["", (f"Приглашения: {len(отв.get('приглашения') or [])} · "
                                f"привязки: {len(отв.get('привязки') or [])}")]
        except RuntimeError as ex:
            if _код_ошибки(ex) == 401:
                _ответ_ошибкой(chat, mid, "Сводка", ex)
                return
    разметка = kb([("Пользователи", "l:0:0:0"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


# ── админка: приглашения ───────────────────────────────────────────────────────
def _пригласить(chat: str, mid, прив: dict, цель: str) -> None:
    цель = str(цель or "").strip()
    if not цель:
        _пригласить_запрос(chat, mid, прив)
        return
    тело = {"email": цель} if "@" in цель else {"username": цель}
    try:
        отв = _платформа(прив, "POST", "/api/bot/invites", тело, tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, f"Приглашение «{цель}»", ex, "iv:new" if mid else None)
        return
    отв = отв if isinstance(отв, dict) else {}
    имя = отв.get("name") or отв.get("username") or цель
    строки = []
    if отв.get("mail_ok"):
        строки = ["<b>Приглашение отправлено</b>", "",
                  (f"{esc(_сокр(имя, 100))} · {esc(_роль(отв.get('level')))} · "
                   f"{esc(_отдел(отв.get('department')))}"),
                  esc(отв.get("email") or ""),
                  "", "Письмо ушло на почту. Ссылка действует 72 часа."]
    else:
        строки = ["<b>Приглашение создано, но письмо не ушло</b>", "",
                  f"{esc(_сокр(имя, 100))} · {esc(отв.get('email') or цель)}"]
        if отв.get("diag"):
            строки.append(f"Причина: {esc(_сокр(отв.get('diag'), 160))}")
        if отв.get("link"):
            строки += ["", "Передайте ссылку лично — она персональная и действует 72 часа:",
                       f"<code>{esc(отв.get('link'))}</code>"]
        else:
            строки.append("Ссылка недоступна — повторите приглашение позже.")
    разметка = kb([("Пригласить ещё", "iv:new"), ("Приглашения", "inv")],
                  [("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _пригласить_запрос(chat: str, mid, прив: dict) -> None:
    текст = ("<b>Приглашение в бота</b>\n\n"
             "Кому? Напишите логин или почту сотрудника — платформа найдёт его и отправит "
             "письмо со ссылкой. Или /cancel.")
    разметка = kb([("Отмена", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
        промпт = mid
    else:
        промпт = say(chat, текст, разметка) or 0
    поставить_состояние(chat, "invite_target", {"mid": int(промпт or 0)})


def _приглашения_данные(chat: str, прив: dict) -> dict:
    отв = _платформа(прив, "GET", "/api/bot/invites", tg_id=chat)
    отв = отв if isinstance(отв, dict) else {}
    return {"приглашения": [x for x in (отв.get("приглашения") or []) if isinstance(x, dict)],
            "привязки": [x for x in (отв.get("привязки") or []) if isinstance(x, dict)]}


def _приглашения(chat: str, страница: int, mid, прив: dict) -> None:
    сбросить_состояние(chat)
    try:
        д = _приглашения_данные(chat, прив)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Приглашения", ex, f"invp:{страница}")
        return
    приг = д["приглашения"]
    связ = д["привязки"]
    if not приг:
        текст = ("<b>Приглашения</b>\n\n"
                 "Приглашений пока нет. Нажмите «Пригласить» — платформа отправит сотруднику письмо.")
        разметка = kb([("Пригласить", "iv:new")],
                      [("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    по = 5
    всего_стр = max(1, -(-len(приг) // по))
    страница = max(0, min(страница, всего_стр - 1))
    кусок = приг[страница * по:(страница + 1) * по]
    строки = ["<b>Приглашения</b>", "",
              f"Всего: {len(приг)} · привязано: {len(связ)}"]
    кнопки = []
    for з in кусок:
        имя = з.get("имя") or з.get("username") or з.get("email") or "—"
        статус = str(з.get("статус") or "—")
        строки.append(f"• {esc(_сокр(имя, 40))} · {esc(статус)} · до {esc(дата_мск(з.get('истекает')))}")
        кнопки.append((f"{_сокр(имя, 22)} · {статус}", f"iv:c:{з.get('id')}"))
    нав = []
    if страница > 0:
        нав.append(("◀ Назад", f"invp:{страница - 1}"))
    нав.append((f"{страница + 1}/{всего_стр}", "noop"))
    if страница < всего_стр - 1:
        нав.append(("Вперёд ▶", f"invp:{страница + 1}"))
    ряды: list[list[tuple]] = [[к] for к in кнопки]
    ряды.append(нав)
    ряды.append([("Пригласить", "iv:new"), (f"Привязанные · {len(связ)}", "iv:b")])
    ряды.append([("Обновить", "inv"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _приглашение_карточка(chat: str, iid: str, mid, прив: dict) -> None:
    try:
        д = _приглашения_данные(chat, прив)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Приглашение", ex, f"iv:c:{iid}")
        return
    з = next((x for x in д["приглашения"] if str(x.get("id") or "") == str(iid)), None)
    if not з:
        текст = "<b>Приглашение не найдено</b>\n\nВозможно, список обновился."
        разметка = kb([("◀ Приглашения", "inv"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    имя = з.get("имя") or з.get("username") or з.get("email") or "—"
    строки = [f"<b>Приглашение · {esc(_сокр(имя, 100))}</b>", "",
              f"Логин: {esc(з.get('username') or '—')}",
              f"Почта: {esc(з.get('email') or '—')}",
              f"Роль: {esc(_роль(з.get('уровень')))} · {esc(_отдел(з.get('отдел')))}",
              f"Статус: {esc(з.get('статус') or '—')}",
              (f"Создано: {esc(дата_мск(з.get('создано')))} · "
               f"действует до: {esc(дата_мск(з.get('истекает')))}")]
    if з.get("открыто"):
        строки.append(f"Открыто: {esc(дата_мск(з.get('открыто')))}")
    if з.get("tg_username") or з.get("tg_id"):
        зн = ("@" + str(з.get("tg_username"))) if з.get("tg_username") else str(з.get("tg_id") or "")
        строки.append(f"Telegram: {esc(зн)}")
    if з.get("кем"):
        строки.append(f"Пригласил: {esc(_сокр(з.get('кем'), 80))}")
    статус = str(з.get("статус") or "")
    ряды: list[list[tuple]] = []
    цель = str(з.get("username") or з.get("email") or "")
    if цель:
        а = алиас(chat, "inv_target", цель)
        ряды.append([("Выслать заново", f"iv:re:{а}")])
    if статус in ("ждёт открытия", "открыто", "привязано"):
        ряды.append([("Отозвать", f"iv:rv:{iid}")])
    ряды.append([("◀ Приглашения", "inv"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    разметка = kb(*ряды)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _приглашение_отозвать(chat: str, iid: str, mid, прив: dict) -> None:
    try:
        _платформа(прив, "POST", f"/api/bot/invites/{iid}/revoke", {}, tg_id=chat)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Отзыв приглашения", ex, f"iv:rv:{iid}")
        return
    текст = ("<b>Приглашение отозвано</b>\n\n"
             "Если сотрудник уже был привязан, Telegram тоже отвязан — понадобится новое приглашение.")
    разметка = kb([("◀ Приглашения", "inv"), ("Рабочий стол", "menu")])
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


def _приглашение_повтор(chat: str, а: str, mid, прив: dict) -> None:
    цель = из_алиаса(chat, а, "inv_target")
    if not цель:
        текст = "<b>Ссылка устарела</b>\n\nОткройте приглашение заново и нажмите «Выслать заново»."
        разметка = kb([("◀ Приглашения", "inv")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    _пригласить(chat, mid, прив, цель)


def _привязки_список(chat: str, страница: int, mid, прив: dict) -> None:
    try:
        д = _приглашения_данные(chat, прив)
    except RuntimeError as ex:
        _ответ_ошибкой(chat, mid, "Привязанные", ex, f"iv:bp:{страница}")
        return
    связ = д["привязки"]
    if not связ:
        текст = ("<b>Привязанные</b>\n\n"
                 "Пока никто не привязал Telegram. Пригласите сотрудника — он появится здесь.")
        разметка = kb([("◀ Приглашения", "inv"), ("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
        return
    по = 5
    всего_стр = max(1, -(-len(связ) // по))
    страница = max(0, min(страница, всего_стр - 1))
    кусок = связ[страница * по:(страница + 1) * по]
    строки = [f"<b>Привязанные · {len(связ)}</b>", ""]
    for з in кусок:
        имя = з.get("имя") or з.get("username") or з.get("email") or "—"
        tg = ("@" + str(з.get("tg_username"))) if з.get("tg_username") else str(з.get("tg_id") or "—")
        строки.append(f"<b>{esc(_сокр(имя, 60))}</b> · {esc(_роль(з.get('уровень')))}")
        строки.append(f"{esc(tg)} · последнее {esc(дата_мск(з.get('последнее')))} · "
                      f"до {esc(дата_мск(з.get('истекает')))}")
    нав = []
    if страница > 0:
        нав.append(("◀ Назад", f"iv:bp:{страница - 1}"))
    нав.append((f"{страница + 1}/{всего_стр}", "noop"))
    if страница < всего_стр - 1:
        нав.append(("Вперёд ▶", f"iv:bp:{страница + 1}"))
    разметка = kb(нав, [("◀ Приглашения", "inv"), ("Рабочий стол", "menu")])
    текст = "\n".join(строки)
    if mid:
        edit(chat, mid, текст, разметка)
    else:
        say(chat, текст, разметка)


# ── команды и текст ────────────────────────────────────────────────────────────
def _команда(текст: str) -> tuple[str, str]:
    if not текст or not текст.startswith("/"):
        return "", ""
    части = текст.split(maxsplit=1)
    ком = части[0][1:].split("@", 1)[0].lower()
    арг = части[1].strip() if len(части) > 1 else ""
    return ком, арг


def _обработать_сообщение(msg: dict) -> None:
    чат_об = msg.get("chat") or {}
    if чат_об.get("type") not in (None, "private"):
        return
    от_кого = msg.get("from") or {}
    if от_кого.get("is_bot"):
        return
    chat = str(чат_об.get("id") or "")
    if not chat:
        return
    текст = str(msg.get("text") or "").strip()
    if not текст:
        прив = привязка(chat)
        _не_понял(chat) if прив else _объяснение_приглашения(chat)
        return
    прив = привязка(chat)
    ком, арг = _команда(текст)
    if ком == "start":
        _обработать_start(chat, msg)
        return
    if ком == "help":
        _помощь(chat, None, прив)
        return
    if ком == "cancel":
        сбросить_состояние(chat)
        текст_отм = "<b>Действие отменено</b>\n\nВыберите, что делать дальше."
        разметка_отм = kb([("Рабочий стол", "menu")])
        say(chat, текст_отм, разметка_отм)
        return
    if ком:
        сбросить_состояние(chat)
        if ком == "menu":
            _меню(chat, None, прив)
            return
        if not прив:
            _объяснение_приглашения(chat)
            return
        if ком == "runs":
            _прогоны(chat, None, прив)
            return
        if ком == "rights":
            _права(chat, None, прив)
            return
        if ком == "notify":
            _уведомления(chat, None, прив)
            return
        if ком == "reports":
            _отчёты(chat, None, прив)
            return
        if ком == "profile":
            _профиль(chat, None, прив)
            return
        if ком in ("term", "срок"):
            _срок_показать(chat, None, прив)
            return
        if ком == "unbind":
            _подтвердить_отвязку(chat, None, прив)
            return
        if ком in ("users", "list"):
            if "admin_users" not in _области(прив):
                _отказ_доступа(chat, None)
                return
            _список_юзеров(chat, 0, 0, 0, None, прив)
            return
        if ком == "find":
            if "admin_users" not in _области(прив):
                _отказ_доступа(chat, None)
                return
            if not арг:
                say(chat, "Напишите: <code>/find &lt;строка&gt;</code> — имя, логин, почта или отдел.")
                return
            _поиск_юзеров(chat, арг, прив)
            return
        if ком == "stats":
            if "admin_users" not in _области(прив):
                _отказ_доступа(chat, None)
                return
            _сводка(chat, None, прив)
            return
        if ком == "invite":
            if "admin_invites" not in _области(прив):
                _отказ_доступа(chat, None)
                return
            if арг:
                _пригласить(chat, None, прив, арг)
            else:
                _пригласить_запрос(chat, None, прив)
            return
        if ком == "invites":
            if "admin_invites" not in _области(прив):
                _отказ_доступа(chat, None)
                return
            _приглашения(chat, 0, None, прив)
            return
        say(chat, "Не знаю такой команды.\n\n/menu — рабочий стол, /help — подсказка.",
            kb([("Рабочий стол", "menu")]))
        return
    # не команда: состояния-мастера и свободный текст
    вид, сд = состояние(chat)
    if вид == "bind":
        _ввести_пароль(chat, msg, сд)
        return
    if not прив:
        _объяснение_приглашения(chat)
        return
    if вид == "reason":
        _ввести_причину(chat, msg, прив, сд)
        return
    if вид == "rq_find":
        _права_поиск_ответ(chat, msg, прив, сд)
        return
    if вид == "rq_id":
        _права_ресурс_ответ(chat, msg, прив, сд)
        return
    if вид == "rq_basis":
        _права_основание_ответ(chat, msg, прив, сд)
        return
    if вид == "invite_target":
        if "admin_invites" not in _области(прив):
            сбросить_состояние(chat)
            _отказ_доступа(chat, None)
            return
        сбросить_состояние(chat)
        _пригласить(chat, int(сд.get("mid") or 0) or None, прив, текст)
        return
    _не_понял(chat)


def обработать(msg: dict) -> None:
    try:
        _обработать_сообщение(msg)
    except Exception as ex:  # noqa: BLE001 — один апдейт не валит воркер
        print("[bot] сообщение:", type(ex).__name__, _очистить_токен(str(ex))[:160], flush=True)


# ── callback-кнопки ────────────────────────────────────────────────────────────
_АДМИН_ЮЗЕРЫ_ПРЕФИКСЫ = {"l", "u", "ur", "ud", "ue", "ut", "up", "ul", "uw", "uk", "stats"}
_АДМИН_ПРИГЛАШЕНИЯ_ПРЕФИКСЫ = {"inv", "invp", "iv"}


def _обработать_callback(cb: dict) -> None:
    cb_id = cb.get("id")
    _контекст_ответа.ids = set()
    данные = str(cb.get("data") or "")
    msg = cb.get("message") or {}
    чат_об = msg.get("chat") or {}
    if чат_об.get("type") not in (None, "private"):
        answer(cb_id, "Только в личном чате")
        return
    от_кого = cb.get("from") or {}
    if от_кого.get("is_bot"):
        answer(cb_id)
        return
    chat = str(чат_об.get("id") or "")
    if not chat:
        answer(cb_id)
        return
    mid = msg.get("message_id")
    первый = данные.split(":", 1)[0]
    части = данные.split(":")
    try:
        if данные == "noop":
            answer(cb_id)
            return
        if данные == "start":
            answer(cb_id)
            сбросить_состояние(chat)
            _меню(chat, mid, привязка(chat))
            return
        if данные == "help":
            answer(cb_id)
            _помощь(chat, mid, привязка(chat))
            return
        if данные == "menu":
            answer(cb_id)
            сбросить_состояние(chat)
            _меню(chat, mid, привязка(chat))
            return
        if первый == "bind":
            if данные in ("bind:resend", "bind:again"):
                вид, сд = состояние(chat)
                answer(cb_id, "Отправляю письмо…")
                if вид != "bind" or not сд.get("invite"):
                    текст = ("<b>Привязка уже не активна</b>\n\n"
                             "Откройте приглашение заново — ссылку пришлёт администратор.")
                    разметка = kb([("Помощь", "help")])
                    if mid:
                        edit(chat, mid, текст, разметка)
                    else:
                        say(chat, текст, разметка)
                    return
                _начать_привязку(chat, str(сд.get("invite")),
                                 str(сд.get("username") or ""), mid)
                return
            if данные == "bind:notme":
                answer(cb_id)
                сбросить_состояние(chat)
                текст = ("<b>Ничего вводить не нужно</b>\n\n"
                         "Ссылка не сработала или пришла не вам — просто закройте её. "
                         "Сообщите администратору: он отзовёт приглашение и выдаст новое.")
                разметка = kb([("Понятно", "start")])
                if mid:
                    edit(chat, mid, текст, разметка)
                else:
                    say(chat, текст, разметка)
                return
            answer(cb_id)
            return
        прив = привязка(chat)
        if not прив:
            answer(cb_id, "Нужно привязать бота заново")
            _объяснение_приглашения(chat, mid)
            return
        if первый in _АДМИН_ЮЗЕРЫ_ПРЕФИКСЫ and "admin_users" not in _области(прив):
            answer(cb_id, "Недоступно")
            _отказ_доступа(chat, mid)
            return
        if первый in _АДМИН_ПРИГЛАШЕНИЯ_ПРЕФИКСЫ and "admin_invites" not in _области(прив):
            answer(cb_id, "Недоступно")
            _отказ_доступа(chat, mid)
            return
        # Устаревшее состояние мастера сбрасываем при уходе на другую ветку
        вид, сд = состояние(chat)
        if вид and вид != "bind":
            сохраняем = (
                (вид == "reason" and данные.startswith("rs:"))
                or (вид.startswith("rq_") and данные.startswith(("rq:", "rd:")))
                or (вид == "invite_target" and данные.startswith("iv:"))
            )
            if not сохраняем:
                сбросить_состояние(chat)
                вид, сд = "", {}

        # ── входящие: находки ──
        if первый == "in":
            под = части[1] if len(части) > 1 else ""
            if под == "home":
                answer(cb_id)
                _входящие(chat, mid, прив)
                return
            if под == "f" and len(части) == 2:
                answer(cb_id)
                _находки_группы(chat, 0, mid, прив)
                return
            if под == "fg":
                answer(cb_id)
                _находки_группы(chat, _инт(части[2] if len(части) > 2 else 0), mid, прив)
                return
            if под == "g" and len(части) >= 3:
                answer(cb_id)
                _карточка_группы(chat, _инт(части[2]), mid, прив)
                return
            if под == "gc" and len(части) >= 3:
                answer(cb_id)
                _подтвердить_группу_карточка(chat, _инт(части[2]), mid, прив)
                return
            if под == "gn" and len(части) >= 3:
                answer(cb_id)
                if "findings_decide" not in _области(прив):
                    answer(cb_id, "Только руководитель может решать по находкам")
                    return
                _отклонить_группу(chat, _инт(части[2]), mid, прив)
                return
            if под == "gcy" and len(части) >= 3:
                if "findings_decide" not in _области(прив):
                    answer(cb_id, "Только руководитель может решать по находкам")
                    return
                answer(cb_id, "Подтверждаю…")
                _группа_подтвердить(chat, _инт(части[2]), mid, прив)
                return
            if под == "gi" and len(части) >= 4:
                answer(cb_id)
                _находки_группы_список(chat, _инт(части[2]), _инт(части[3]), mid, прив)
                return
            if под == "f" and len(части) >= 3:
                answer(cb_id)
                _карточка_находки(chat, части[2], mid, прив)
                return
            if под == "ok" and len(части) >= 3:
                if "findings_decide" not in _области(прив):
                    answer(cb_id, "Только руководитель может решать по находкам")
                    return
                answer(cb_id, "Подтверждаю…")
                _находка_подтвердить(chat, части[2], mid, прив)
                return
            if под == "no" and len(части) >= 3:
                if "findings_decide" not in _области(прив):
                    answer(cb_id, "Только руководитель может решать по находкам")
                    return
                answer(cb_id)
                _находка_отклонить_начать(chat, части[2], mid, прив)
                return
            if под == "v" and len(части) >= 3:
                if "findings_decide" not in _области(прив):
                    answer(cb_id, "Только руководитель может проверять находки")
                    return
                answer(cb_id, "Проверяю…")
                _находка_проверить(chat, части[2], mid, прив)
                return
            if под == "p":
                answer(cb_id)
                _поля_первички(chat, mid, прив)
                return
            if под == "h" or под == "hp":
                answer(cb_id)
                стр = _инт(части[2]) if под == "hp" and len(части) > 2 else 0
                _список_подтверждений(chat, стр, mid, прив)
                return
            answer(cb_id)
            return

        # ── HITL-подтверждения ──
        if первый == "h":
            if данные.startswith("h:ok:"):
                if "hitl_approve" not in _области(прив):
                    answer(cb_id, "Одобрять может только руководитель")
                    return
                answer(cb_id, "Отправляю…")
                _hitl_одобрить(chat, данные[5:], mid, прив)
                return
            if данные.startswith("h:no:"):
                if "hitl_approve" not in _области(прив):
                    answer(cb_id, "Отклонять может только руководитель")
                    return
                answer(cb_id)
                _hitl_отклонить_начать(chat, данные[5:], mid, прив)
                return
            if данные.startswith("h:more:"):
                answer(cb_id)
                _карточка_подтверждения(chat, данные[7:], mid, прив, подробно=True)
                return
            answer(cb_id)
            _карточка_подтверждения(chat, данные[2:], mid, прив, подробно=False)
            return

        # ── отказ с причиной: повтор ──
        if данные == "rs:retry":
            answer(cb_id, "Повторяю…")
            _повторить_причину(chat, mid, прив)
            return

        # ── прогоны ──
        if первый in ("rj", "rc", "rcy", "rts", "jx", "rn", "rx", "runs"):
            if первый == "runs":
                answer(cb_id)
                _прогоны(chat, mid, прив)
                return
            а = части[1] if len(части) > 1 else ""
            if первый == "rj":
                answer(cb_id)
                _карточка_задания(chat, а, mid, прив)
                return
            if первый == "rc":
                answer(cb_id)
                _остановить_карточка(chat, а, mid, прив)
                return
            if первый == "rcy":
                answer(cb_id, "Останавливаю…")
                _остановить(chat, а, mid, прив)
                return
            if первый == "rts":
                answer(cb_id, "Повторяю шаг…")
                _повторить_шаг(chat, а, mid, прив)
                return
            if первый == "jx":
                answer(cb_id)
                _объяснить_задание(chat, а, mid, прив)
                return
            if первый == "rn":
                answer(cb_id)
                _карточка_прогона(chat, а, mid, прив)
                return
            if первый == "rx":
                answer(cb_id)
                _объяснить_прогон(chat, а, mid, прив)
                return

        # ── отчёты и файлы ──
        if первый in ("reports", "arcs", "ar", "af", "rp"):
            if первый == "reports":
                answer(cb_id)
                _отчёты(chat, mid, прив)
                return
            if первый == "arcs":
                answer(cb_id)
                _файлы_список(chat, _инт(части[1] if len(части) > 1 else 0), mid, прив)
                return
            а = части[1] if len(части) > 1 else ""
            if первый == "ar":
                answer(cb_id)
                _карточка_файла(chat, а, mid, прив)
                return
            if первый == "af":
                answer(cb_id, "Готовлю файл…")
                _скачать_файл(chat, а, mid, прив)
                return
            if первый == "rp":
                answer(cb_id, "Готовлю PDF…")
                _скачать_отчёт(chat, а, mid, прив)
                return

        # ── права доступа ──
        if первый == "rights":
            answer(cb_id)
            _права(chat, mid, прив)
            return
        if первый == "rq":
            под = части[1] if len(части) > 1 else ""
            if под == "new":
                answer(cb_id)
                _права_новая(chat, mid, прив)
                return
            if под == "cancel":
                answer(cb_id)
                сбросить_состояние(chat)
                _права(chat, mid, прив)
                return
            if под == "send":
                answer(cb_id, "Отправляю…")
                _права_отправить(chat, mid, прив)
                return
            if под == "list" or под == "lp":
                answer(cb_id)
                стр = _инт(части[2]) if под == "lp" and len(части) > 2 else 0
                _мои_заявки(chat, стр, mid, прив)
                return
            if под == "adm":
                if "rights_decide" not in _области(прив):
                    answer(cb_id, "Недоступно")
                    _отказ_доступа(chat, mid)
                    return
                answer(cb_id)
                _заявки_админ(chat, 0, mid, прив)
                return
            if под == "k" and len(части) >= 3:
                answer(cb_id)
                _права_вид_выбран(chat, части[2], mid, прив)
                return
            if под == "p" and len(части) >= 3:
                answer(cb_id)
                _права_ресурс_выбран(chat, _инт(части[2]), mid, прив)
                return
            if под == "o" and len(части) >= 3:
                answer(cb_id)
                _права_действие_выбрано(chat, части[2], mid, прив)
                return
            if под == "t" and len(части) >= 3:
                answer(cb_id)
                _права_срок_выбран(chat, _инт(части[2], 90), mid, прив)
                return
            if под == "x" and len(части) >= 3:
                answer(cb_id)
                _заявка_отмена_карточка(chat, части[2], mid, прив)
                return
            if под == "xy" and len(части) >= 3:
                answer(cb_id, "Отменяю…")
                _заявка_отменить(chat, части[2], mid, прив)
                return
            answer(cb_id)
            return
        if первый == "rdp":
            if "rights_decide" not in _области(прив):
                answer(cb_id, "Недоступно")
                _отказ_доступа(chat, mid)
                return
            answer(cb_id)
            _заявки_админ(chat, _инт(части[1] if len(части) > 1 else 0), mid, прив)
            return
        if первый == "rd":
            if "rights_decide" not in _области(прив):
                answer(cb_id, "Недоступно")
                _отказ_доступа(chat, mid)
                return
            под = части[1] if len(части) > 1 else ""
            if под == "a" and len(части) >= 4:
                answer(cb_id, "Выдаю…")
                _заявка_выдать(chat, части[2], _инт(части[3], 90), mid, прив)
                return
            if под == "n" and len(части) >= 3:
                answer(cb_id)
                _заявка_отклонить_начать(chat, части[2], mid, прив)
                return
            if len(части) >= 2:
                answer(cb_id)
                _заявка_карточка(chat, части[1], mid, прив)
                return
            answer(cb_id)
            return

        # ── уведомления ──
        if первый == "notify":
            answer(cb_id)
            _уведомления(chat, mid, прив)
            return
        if первый == "nt":
            под = части[1] if len(части) > 1 else ""
            if под == "mode" and len(части) >= 3:
                answer(cb_id)
                _nt_mode(chat, mid, прив, части[2])
                return
            if под == "t" and len(части) >= 3:
                answer(cb_id)
                _nt_toggle(chat, mid, прив, части[2])
                return
            if под == "q":
                answer(cb_id)
                _nt_quiet(chat, mid, прив, части)
                return
            answer(cb_id)
            return

        # ── онбординг ──
        if первый == "ob":
            под = части[1] if len(части) > 1 else ""
            if под == "pwd":
                answer(cb_id)
                _ob_pwd(chat, mid, прив)
                return
            if под == "2fa":
                answer(cb_id)
                _ob_2fa(chat, mid, прив)
                return
            if под == "notify":
                answer(cb_id)
                _ob_notify(chat, mid, прив)
                return
            if под == "m" and len(части) >= 3:
                answer(cb_id)
                _ob_mode(chat, mid, прив, части[2])
                return
            if под in ("skip", "done"):
                answer(cb_id)
                _ob_finish(chat, mid, прив)
                return
            if под == "back":
                answer(cb_id)
                if (прив.get("onboarding") or {}).get("done"):
                    _рабочий_стол(chat, mid, прив)
                else:
                    _онбординг(chat, mid, прив)
                return
            answer(cb_id)
            return

        # ── профиль, срок привязки и отвязка ──
        if первый == "profile":
            answer(cb_id)
            _профиль(chat, mid, прив)
            return
        if первый == "term" and len(части) == 2:
            answer(cb_id, "Продлеваю…")
            _срок_выбран(chat, _инт(части[1]), mid, прив)
            return
        if данные == "term":
            answer(cb_id)
            _срок_показать(chat, mid, прив)
            return
        if первый == "space":
            answer(cb_id)
            _моё_пространство(chat, mid, прив)
            return
        if первый == "unbind":
            answer(cb_id)
            _подтвердить_отвязку(chat, mid, прив)
            return
        if первый == "ub":
            if данные == "ub:y":
                answer(cb_id, "Отвязываю…")
                _отвязать(chat, mid, прив)
                return
            answer(cb_id)
            return

        # ── админка: пользователи ──
        if первый == "l":
            answer(cb_id)
            стр = _инт(части[1] if len(части) > 1 else 0)
            if len(части) > 3 and части[2] in ("-", ""):
                роль_i, отд_i = 0, 0
            elif len(части) > 3 and части[3] == "-":
                роль_i = (РОЛИ_ФИЛЬТР.index(части[2]) if части[2] in РОЛИ_ФИЛЬТР else 0)
                отд_i = 0
            else:
                роль_i = _инт(части[2] if len(части) > 2 else 0)
                отд_i = _инт(части[3] if len(части) > 3 else 0)
            _список_юзеров(chat, стр, роль_i, отд_i, mid, прив)
            return
        if первый == "u" and len(части) >= 2:
            answer(cb_id)
            _карточка_юзера(chat, части[1], mid, прив)
            return
        if первый == "ur" and len(части) >= 3:
            _сменить_роль(chat, части[1], части[2], mid, прив, cb_id)
            return
        if первый == "ud" and len(части) >= 3:
            _сменить_отдел(chat, части[1], _инт(части[2]), mid, прив, cb_id)
            return
        if первый in ("ue", "ut") and len(части) >= 3:
            ключ = "enabled" if первый == "ue" else "totp"
            _переключить_поле(chat, части[1], ключ, _инт(части[2]), mid, прив, cb_id)
            return
        if первый == "up" and len(части) >= 2:
            answer(cb_id)
            _пароль_карточка(chat, части[1], mid, прив)
            return
        if первый == "ul" and len(части) >= 2:
            answer(cb_id, "Гашу сессии…")
            _сессии_карточка(chat, части[1], mid, прив)
            return
        if первый == "us" and len(части) >= 2:
            answer(cb_id, "Проверяю пространство…")
            _пространство_юзера(chat, части[1], mid, прив)
            return
        if первый == "uk" and len(части) >= 2:
            answer(cb_id, "Отвязываю…")
            _отвязать_юзера(chat, части[1], mid, прив)
            return
        if первый == "stats":
            answer(cb_id)
            _сводка(chat, mid, прив)
            return

        # ── админка: приглашения ──
        if первый in ("inv", "invp", "iv"):
            if первый == "inv":
                answer(cb_id)
                _приглашения(chat, 0, mid, прив)
                return
            if первый == "invp":
                answer(cb_id)
                _приглашения(chat, _инт(части[1] if len(части) > 1 else 0), mid, прив)
                return
            под = части[1] if len(части) > 1 else ""
            if под == "new":
                answer(cb_id)
                _пригласить_запрос(chat, mid, прив)
                return
            if под == "c" and len(части) >= 3:
                answer(cb_id)
                _приглашение_карточка(chat, части[2], mid, прив)
                return
            if под == "rv" and len(части) >= 3:
                answer(cb_id, "Отзываю…")
                _приглашение_отозвать(chat, части[2], mid, прив)
                return
            if под == "re" and len(части) >= 3:
                answer(cb_id, "Отправляю…")
                _приглашение_повтор(chat, части[2], mid, прив)
                return
            if под == "b":
                answer(cb_id)
                _привязки_список(chat, 0, mid, прив)
                return
            if под == "bp":
                answer(cb_id)
                _привязки_список(chat, _инт(части[2] if len(части) > 2 else 0), mid, прив)
                return
            answer(cb_id)
            return

        answer(cb_id, "Кнопка устарела")
        текст = "<b>Кнопка устарела</b>\n\nОткройте рабочий стол — там актуальные действия."
        разметка = kb([("Рабочий стол", "menu")])
        if mid:
            edit(chat, mid, текст, разметка)
        else:
            say(chat, текст, разметка)
    except RuntimeError as ex:
        if _код_ошибки(ex) == 401 and chat:
            удалить_привязку(chat)
        _ответ_ошибкой(chat, mid, "Действие", ex)
    except Exception as ex:  # noqa: BLE001 — один апдейт не валит воркер
        print("[bot] callback:", type(ex).__name__, _очистить_токен(str(ex))[:160], flush=True)
        answer(cb_id, "Что-то пошло не так")
        try:
            текст = ("<b>Что-то пошло не так</b>\n\n"
                     "Попробуйте ещё раз или откройте рабочий стол.")
            разметка = kb([("Рабочий стол", "menu")])
            if mid:
                edit(chat, mid, текст, разметка)
            else:
                say(chat, текст, разметка)
        except Exception:  # noqa: BLE001, S110 — карточка ошибки не должна ронять воркер
            pass


def обработать_callback(cb: dict) -> None:
    _обработать_callback(cb)


# ── воркеры и длинный опрос ────────────────────────────────────────────────────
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
    assert _token, "нужен ABOP_BOT_TOKEN (env-файл)"
    if not BOT_SECRET:
        print("[bot] ВНИМАНИЕ: не задан ABOP_BOT_SECRET — новые привязки работать не будут",
              flush=True)
    каталог = os.path.dirname(DB)
    if каталог:
        os.makedirs(каталог, exist_ok=True)
    db()                                   # схема создаётся при старте
    _ключ_шифра()                          # проверить/предупредить о ключе шифрования
    _настроить_сеть_telegram()
    for номер in range(ОБРАБОТЧИКОВ):
        очередь_воркера: queue.Queue = queue.Queue()
        _очереди_воркеров.append(очередь_воркера)
        threading.Thread(target=_воркер, args=(очередь_воркера,),
                         name=f"бот-воркер-{номер + 1}", daemon=True).start()
    threading.Thread(target=_цикл_напоминаний, name="бот-напоминания", daemon=True).start()
    print(f"[bot] старт: платформа={ABOP}, tg-ip={_tg_ip or 'dns'}, "
          f"воркеров={ОБРАБОТЧИКОВ}", flush=True)
    _цикл_опроса()


if __name__ == "__main__":
    main()

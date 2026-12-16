# -*- coding: utf-8 -*-
"""Кнопочный бот онбординга (ops/onboarding_bot/bot.py v2): полный круг заявки.

Telegram и платформа подменяются (журнал вызовов), SMTP нет — письма тоже
фиктивные. Проверяется поведение: флоу /start → кнопка → поля → код → карточка
→ submit; админ выдаёт кнопку роли; пароль уходит в личку, НО не в письмо;
не-админ не видит очередь; отклонение кнопкой.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops" / "onboarding_bot"))

import bot as b  # noqa: E402


ЮЗЕРЫ = [  # 7 штук: 2 страницы по 6, разнобой ролей/отделов
    {"id": f"uid-{i}", "username": f"user{i}", "email": f"user{i}@firma.ru",
     "name": f"Сотрудник {i}", "enabled": True, "totp": i == 7,
     "level": уровень, "department": отл}
    for i, (уровень, отл) in enumerate([
        ("analyst", "audit"), ("analyst", "finance"), ("analyst", ""),
        ("analyst", "audit"), ("manager", "finance"), ("manager", ""),
        ("admin", "audit"),
    ], start=1)
]


class ФейкПлатформа:
    вызовы: list = []

    def call(self, method, path, body=None):
        self.вызовы.append((method, path, body))
        if method == "GET" and path == "/api/admin/users":
            return {"users": [dict(ю) for ю in ЮЗЕРЫ]}
        if path == "/api/families":
            return {"families": ["audit", "finance"]}
        if path == "/api/admin/workspaces":        # воркспейс Codex (демо R-05)
            return {"uid": (body or {}).get("uid"), "url": "http://5.129.192.63:9100/",
                    "login": "ws", "password": "ab12cd34ef56", "port": 9100, "exists": False}
        return {"password": "ПАРОЛЬ-ХХХ"}

    def отделы(self):
        return ["audit", "finance"]


@pytest.fixture
def бот(tmp_path, monkeypatch):
    посланные: list[dict] = []          # sendMessage: chat_id/text/reply_markup
    ответы: list[dict] = []             # answerCallbackQuery
    письма: list[tuple] = []
    monkeypatch.setattr(b, "DB", str(tmp_path / "bot.db"))
    monkeypatch.setattr(b, "ADMINS", {"1"})
    monkeypatch.setattr(b, "ПЛАТФОРМА", ФейкПлатформа())
    ФейкПлатформа.вызовы = []

    def фейк_tg(method, **kw):
        if method == "sendMessage":
            посланные.append(kw)
        elif method == "answerCallbackQuery":
            ответы.append(kw)
        return {"ok": True}

    monkeypatch.setattr(b, "tg", фейк_tg)
    monkeypatch.setattr(b, "код_письмо",
                        lambda кому, код: письма.append(("код", кому, код)))
    monkeypatch.setattr(b, "доступ_письмо",
                        lambda кому, лог, отл: письма.append(("доступ", кому, лог, отл)))
    return {"посланные": посланные, "ответы": ответы, "письма": письма}


def msg(текст, кто="1"):
    return {"chat": {"id": кто}, "from": {"id": кто, "username": "u" + кто}, "text": текст}


def cb(data, кто="1"):
    return {"id": "cb-" + data, "from": {"id": кто, "username": "u" + кто},
            "message": {"chat": {"id": кто}}, "data": data}


def посл(бот, i=-1):
    return бот["посланные"][i]


def кнопки(сообщение):
    """callback_data всех inline-кнопок сообщения."""
    к = (сообщение.get("reply_markup") or {}).get("inline_keyboard") or []
    return [б["callback_data"] for строка in к for б in строка]


def лейблы(сообщение):
    """Надписи всех inline-кнопок сообщения (пагинация «2/2» и т.п.)."""
    к = (сообщение.get("reply_markup") or {}).get("inline_keyboard") or []
    return [б["text"] for строка in к for б in строка]


def подать_заявку(бот, кто="2", почта="ivan@firma.ru", отдел="audit"):
    """Юзер проходит заявку до конца кнопками (без админских веток)."""
    b.обработать(msg("/start", кто))
    b.обработать_callback(cb("go", кто))
    b.обработать(msg("Иван Петров", кто))
    b.обработать(msg(почта, кто))
    з = b.заявка_по(кто)
    b.обработать(msg(з["code"], кто))
    b.обработать_callback(cb("skip", кто))
    b.обработать_callback(cb("d:" + отдел, кто))
    b.обработать_callback(cb("submit", кто))
    return b.заявка_по(кто)


def test_полный_круг_кнопками(бот):
    """Заявка: кнопка → поля → код → карточка → submit; выдача кнопкой роли."""
    b.обработать(msg("/start", "2"))
    assert "доступ к платформе" in посл(бот)["text"]
    assert "go" in кнопки(посл(бот))

    b.обработать_callback(cb("go", "2"))
    assert "1/4" in посл(бот)["text"] and посл(бот)["reply_markup"]["force_reply"]

    b.обработать(msg("Имябезфамилии", "2"))               # валидация: без пробела
    assert "ФИО — полностью" in посл(бот)["text"]
    b.обработать(msg("Иван Петров", "2"))
    assert "2/4" in посл(бот)["text"]

    b.обработать(msg("не-почта", "2"))
    assert "не похоже на почту" in посл(бот)["text"]
    b.обработать(msg("ivan@firma.ru", "2"))
    assert бот["письма"][-1][0] == "код" and бот["письма"][-1][1] == "ivan@firma.ru"
    assert "resend" in кнопки(посл(бот))
    з = b.заявка_по("2")
    assert з["code"] and len(з["code"]) == 6 and з["code"].isdigit()

    b.обработать(msg(з["code"], "2"))
    assert "3/4" in посл(бот)["text"] and "skip" in кнопки(посл(бот))
    b.обработать_callback(cb("skip", "2"))
    assert "4/4" in посл(бот)["text"] and "d:audit" in кнопки(посл(бот))
    b.обработать_callback(cb("d:audit", "2"))
    assert "Проверьте заявку" in посл(бот)["text"] and "submit" in кнопки(посл(бот))
    assert "edit:fio" in кнопки(посл(бот))                # карточка с правкой полей

    b.обработать_callback(cb("submit", "2"))
    assert "Заявка отправлена" in посл(бот)["text"]
    assert b.заявка_по("2")["state"] == "done"

    # админ: очередь кнопкой, заявка карточкой с ролями
    b.обработать_callback(cb("queue", "1"))
    assert "#1 · Иван Петров" in посл(бот)["text"]
    assert "grant:1:analyst" in кнопки(посл(бот)) and "deny:1" in кнопки(посл(бот))

    b.обработать_callback(cb("grant:1:analyst", "1"))
    метод, путь, тело = ФейкПлатформа.вызовы[-1]
    assert (метод, путь) == ("POST", "/api/admin/users")
    assert тело["email"] == "ivan@firma.ru" and тело["role"] == "analyst"
    assert b.заявка_по("2") is None                        # заявка закрыта
    # пароль — в личку заявителю, в доступ-письме его НЕТ
    в_личку = [m for m in бот["посланные"] if "ПАРОЛЬ-ХХХ" in m["text"]]
    assert в_личку and в_личку[-1]["chat_id"] == "2"
    доступ = [п for п in бот["письма"] if п[0] == "доступ"]
    assert доступ and "ПАРОЛЬ-ХХХ" not in str(доступ)


def test_не_админ_не_видит_очередь(бот):
    b.обработать_callback(cb("queue", "2"))
    assert бот["ответы"] and "администратору" in бот["ответы"][-1]["text"]
    assert not [m for m in бот["посланные"] if "Заявки" in m["text"]]


def test_текстовый_канал_жив(бот):
    """Запасной канал: /pend текстом показывает ту же очередь."""
    подать_заявку(бот)
    b.обработать(msg("/pend", "1"))
    assert "#1 · Иван Петров" in посл(бот)["text"]


def test_отклонение_кнопкой(бот):
    з = подать_заявку(бот)
    b.обработать_callback(cb("queue", "1"))
    b.обработать_callback(cb(f"deny:{з['id']}", "1"))
    assert b.заявка_по("2") is None
    в_личку = [m for m in бот["посланные"] if m["chat_id"] == "2"]
    assert в_личку and "отклонили" in в_личку[-1]["text"]


def test_повторный_код_и_истёкший(бот):
    b.обработать(msg("/start", "2"))
    b.обработать_callback(cb("go", "2"))
    b.обработать(msg("Иван Петров", "2"))
    b.обработать(msg("ivan@firma.ru", "2"))
    з = b.заявка_по("2")
    старый = з["code"]
    b.обработать_callback(cb("resend", "2"))
    assert бот["письма"][-1][0] == "код"
    assert b.заявка_по("2")["code"] != старый
    with b.db() as con:                                   # код старше 30 минут
        con.execute("UPDATE requests SET created=? WHERE id=?", (time.time() - 3700, з["id"]))
    b.обработать(msg(старый, "2"))
    assert "не совпал или истёк" in посл(бот)["text"]


def test_сбой_платформы_не_молчит(бот):
    подать_заявку(бот)

    class Отказ:
        def call(self, *a, **kw):
            raise RuntimeError("платформа 409: email занят")

        def отделы(self):
            return []

    b.ПЛАТФОРМА = Отказ()
    b.обработать_callback(cb("queue", "1"))
    b.обработать_callback(cb("grant:1:analyst", "1"))
    assert any("отказала" in m["text"] for m in бот["посланные"])
    assert b.заявка_по("2") is not None                    # заявка не потерялась


# ── v3: пользователи платформы (/list, карточка, управление) ───────────────────


def test_старт_админа_панель(бот):
    b.обработать(msg("/start", "1"))
    assert "панель онбординга" in посл(бот)["text"]
    assert {"l:0:-:-", "queue", "stats"} <= set(кнопки(посл(бот)))


def test_лист_пагинация_и_фильтры(бот):
    b.обработать(msg("/list", "1"))
    assert "👥 Пользователи · 7" in посл(бот)["text"]
    assert "u:uid-1" in кнопки(посл(бот)) and "l:1:-:-" in кнопки(посл(бот))

    b.обработать_callback(cb("l:1:-:-", "1"))              # страница 2
    assert "u:uid-7" in кнопки(посл(бот)) and "2/2" in лейблы(посл(бот))
    assert "l:0:-:-" in кнопки(посл(бот))                   # назад

    b.обработать_callback(cb("l:0:analyst:-", "1"))         # фильтр роли
    assert "Пользователи · 4" in посл(бот)["text"]
    assert "u:uid-5" not in кнопки(посл(бот))

    b.обработать_callback(cb("l:0:analyst:audit", "1"))     # фильтр отдела
    assert "Пользователи · 2" in посл(бот)["text"]

    b.обработать_callback(cb("home", "1"))                  # назад к панели
    assert "панель онбординга" in посл(бот)["text"]


def test_карточка_и_смена_роли_отдела(бот):
    b.обработать_callback(cb("u:uid-2", "1"))
    к = кнопки(посл(бот))
    assert "Сотрудник 2" in посл(бот)["text"] and "finance" in посл(бот)["text"]
    assert {"ur:uid-2:manager", "ud:uid-2:audit", "ue:uid-2:0",
            "up:uid-2", "ul:uid-2"} <= set(к)

    b.обработать_callback(cb("ur:uid-2:admin", "1"))
    патчи = [в[:3] for в in ФейкПлатформа.вызовы if в[0] == "PATCH"]
    assert ("PATCH", "/api/admin/users/uid-2", {"role": "admin"}) in патчи
    assert "Сотрудник 2" in посл(бот)["text"]               # карточка перерисована

    b.обработать_callback(cb("ud:uid-2:", "1"))             # «без отдела»
    assert ("PATCH", "/api/admin/users/uid-2", {"department": ""}) in \
        [в[:3] for в in ФейкПлатформа.вызовы if в[0] == "PATCH"]

    b.обработать_callback(cb("ue:uid-2:0", "1"))            # отключить
    assert ("PATCH", "/api/admin/users/uid-2", {"enabled": False}) in \
        [в[:3] for в in ФейкПлатформа.вызовы if в[0] == "PATCH"]

    b.обработать_callback(cb("ul:uid-2", "1"))              # сессии
    assert ("POST", "/api/admin/users/uid-2/logout", {}) in \
        [в[:3] for в in ФейкПлатформа.вызовы]
    assert "погашены" in посл(бот)["text"]


def test_воркспейс_кнопкой_карточки(бот):
    """«⌨ Воркспейс» в карточке юзера: поднимает контейнер Codex через платформу
    и отдаёт админу ссылку+пароль для передачи юзеру (демо R-05, вторник 22.12)."""
    b.обработать_callback(cb("u:uid-2", "1"))
    assert "uw:uid-2" in кнопки(посл(бот))

    b.обработать_callback(cb("uw:uid-2", "1"))
    assert ("POST", "/api/admin/workspaces", {"uid": "uid-2"}) in \
        [в[:3] for в in ФейкПлатформа.вызовы]
    текст = посл(бот)["text"]
    assert "http://5.129.192.63:9100/" in текст and "ab12cd34ef56" in текст
    assert "Пароль" in текст and "не нужен" in текст         # вход паролем code-server


def test_воркспейс_отказ_фабрики_сообщается(бот):
    class Отказ:
        def call(self, *a, **kw):
            raise RuntimeError("фабрика 502: docker недоступен")

    b.ПЛАТФОРМА = Отказ()
    b.обработать_callback(cb("uw:uid-1", "1"))
    assert "не поднялся" in посл(бот)["text"]


def test_новый_пароль_в_чат_админа(бот):
    b.обработать_callback(cb("up:uid-1", "1"))
    вызов = next(в for в in ФейкПлатформа.вызовы
                 if в[:2] == ("POST", "/api/admin/users/uid-1/password"))
    pw = вызов[2]["password"]
    assert len(pw) == 20
    в_личку = [m for m in бот["посланные"] if pw in m["text"]]
    assert в_личку and в_личку[-1]["chat_id"] == "1"        # только админу
    assert "user1" in в_личку[-1]["text"]


def test_двухфактор_и_поиск(бот):
    b.обработать_callback(cb("u:uid-1", "1"))
    assert "2FA нет" in посл(бот)["text"] and "ut:uid-1:1" in кнопки(посл(бот))

    b.обработать_callback(cb("ut:uid-1:1", "1"))
    assert ("PATCH", "/api/admin/users/uid-1", {"totp": True}) in \
        [в[:3] for в in ФейкПлатформа.вызовы if в[0] == "PATCH"]

    b.обработать_callback(cb("u:uid-7", "1"))
    assert "2FA требуется" in посл(бот)["text"] and "ut:uid-7:0" in кнопки(посл(бот))

    b.обработать(msg("/find сотрудник 2", "1"))            # одно совпадение → карточка
    assert "Сотрудник 2" in посл(бот)["text"]
    b.обработать(msg("/find user", "1"))                    # много → список кнопками
    assert "🔍 Нашёл 7" in посл(бот)["text"] and "u:uid-3" in кнопки(посл(бот))
    b.обработать(msg("/find", "1"))                         # пустой запрос
    assert "Формат" in посл(бот)["text"]
    b.обработать(msg("/find неттакого", "1"))
    assert "Не нашёл" in посл(бот)["text"]
    бот["посланные"].clear()                                # не-админ: тишина
    b.обработать(msg("/find user", "2"))
    assert not [m for m in бот["посланные"] if "🔍" in m["text"]]


def test_сводка_и_не_админ_лист(бот):
    подать_заявку(бот)
    b.обработать(msg("/stats", "1"))
    assert "📊 Сводка" in посл(бот)["text"]
    assert "analyst: 4" in посл(бот)["text"] and "audit: 3" in посл(бот)["text"]
    assert "Заявки в ожидании: 1" in посл(бот)["text"]

    b.обработать_callback(cb("l:0:-:-", "2"))               # не-админ кнопкой
    assert "администратору" in бот["ответы"][-1]["text"]
    assert not [m for m in бот["посланные"] if "👥 Пользователи" in m["text"]]
    b.обработать(msg("/list", "2"))                          # не-админ текстом
    assert not [m for m in бот["посланные"] if "👥 Пользователи" in m["text"]]

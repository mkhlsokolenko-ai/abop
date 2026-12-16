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


class ФейкПлатформа:
    вызовы: list = []

    def call(self, method, path, body=None):
        self.вызовы.append((method, path, body))
        if path == "/api/families":
            return {"families": ["audit", "finance"]}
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
    assert бот["ответы"] and "администратора" in бот["ответы"][-1]["text"]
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

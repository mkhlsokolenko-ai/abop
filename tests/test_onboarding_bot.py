# -*- coding: utf-8 -*-
"""Бот онбординга: заявка → код на почту → апрув админом → доступы (машина состояний).

Сеть подменяется целиком: Telegram (отправленные сообщения), платформа (выданные доступы)
и SMTP (письма) — фейки с журналом. Проверяется ФЛОУ, а не Telegram: правильный порядок
вопросов, код не возвращается в чат, пароль уходит заявителю в личку и НЕ уезжает письмом
(письмо без пароля — пароль живёт только в ТГ и в Keycloak).
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import types

import pytest

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))

_spec = importlib.util.spec_from_file_location(
    "onboarding_bot", КОРЕНЬ / "ops" / "onboarding_bot" / "bot.py")


@pytest.fixture
def бот(tmp_path, monkeypatch):
    m = importlib.util.module_from_spec(_spec)
    sys.modules["onboarding_bot"] = m
    _spec.loader.exec_module(m)
    monkeypatch.setattr(m, "DB", str(tmp_path / "bot.db"))
    monkeypatch.setattr(m, "ADMINS", {"100"})

    отправлены: list[tuple] = []          # (chat, текст)
    письма: list[tuple] = []              # (почта, тема/код)
    доступы: list[dict] = []              # тела POST /api/admin/users
    m._token = "tok"

    def _tg(method, **kw):
        отправлены.append((str(kw.get("chat_id")), str(kw.get("text") or "")))
        return {"ok": True}

    class _Плат:
        def call(self, method, path, body=None):
            if path == "/api/families":
                return {"families": ["audit", "finance"]}
            доступы.append(body or {})
            return {"ok": True, "id": "u1", "username": (body or {}).get("username"),
                    "password": "GenPwd12345", "generated": True}

    monkeypatch.setattr(m.httpx, "post", lambda *a, **k: types.SimpleNamespace(
        status_code=200, json=lambda: {}, text=""))
    monkeypatch.setattr(m, "tg", _tg)
    monkeypatch.setattr(m, "ПЛАТФОРМА", _Плат())

    monkeypatch.setattr(m, "код_письмо", lambda п, к: письма.append((п, к)))
    monkeypatch.setattr(m, "доступ_письмо", lambda п, л, о: письма.append((п, "доступ")))
    return {"m": m, "сообщения": отправлены, "письма": письма, "доступы": доступы}


def _msg(бот, текст, chat="200", tid="200"):
    бот["m"].обработать({"chat": {"id": chat}, "from": {"id": tid, "username": "u"},
                          "text": текст})


def _код_из(письма) -> str:
    return письма[-1][1]


def test_заявка_полный_круг(бот):
    _msg(бот, "/start")
    _msg(бот, "Иван Грозный")
    _msg(бот, "ivan@firma.ru")
    код = _код_из(бот["письма"])
    _msg(бот, "000000")
    assert "не совпал" in бот["сообщения"][-1][1]
    _msg(бот, код)
    assert "подтверждена" in бот["сообщения"][-1][1]
    _msg(бот, "+7 999 111-22-33")
    _msg(бот, "audit")
    assert "ждёт подтверждения" in бот["сообщения"][-1][1]


def test_пароль_в_личку_но_не_в_письмо(бот):
    _msg(бот, "/start"); _msg(бот, "Иван Грозный"); _msg(бот, "ivan@firma.ru")
    _msg(бот, _код_из(бот["письма"])); _msg(бот, "/skip"); _msg(бот, "/skip")
    _msg(бот, "/grant 1 analyst", chat="100", tid="100")
    выдано = бот["доступы"][-1]
    assert выдано["username"] == "ivan@firma.ru" and выдано["role"] == "analyst"
    assert выдано["firstName"] == "Иван" and выдано["lastName"] == "Грозный"
    личка = [т for c, т in бот["сообщения"] if c == "200" and "GenPwd12345" in т]
    assert личка, "пароль должен прийти в личку"
    assert not any("GenPwd12345" in str(x) for x in бот["письма"])


def test_неверная_почта_не_уходит_дальше(бот):
    _msg(бот, "/start"); _msg(бот, "Иван Грозный"); _msg(бот, "не-почта")
    assert "не похоже на почту" in бот["сообщения"][-1][1]
    assert бот["письма"] == []


def test_админ_видит_очередь(бот):
    _msg(бот, "/start"); _msg(бот, "Иван Грозный"); _msg(бот, "ivan@firma.ru")
    _msg(бот, _код_из(бот["письма"])); _msg(бот, "/skip"); _msg(бот, "/skip")
    _msg(бот, "/pend", chat="100", tid="100")
    assert "#1" in бот["сообщения"][-1][1] and "ivan@firma.ru" in бот["сообщения"][-1][1]


def test_не_админ_не_видит_очередь(бот):
    _msg(бот, "/pend")
    assert "Начните с /start" in бот["сообщения"][-1][1]

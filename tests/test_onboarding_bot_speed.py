# -*- coding: utf-8 -*-
"""Скорость бота онбординга: сеть Telegram (IPv4/keep-alive), один ответ на
callback, кэш пользователей, живучесть воркеров."""
from __future__ import annotations

import queue
import socket
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops" / "onboarding_bot"))

import bot as b  # noqa: E402


def test_ipv4_патч_отдаёт_выбранный_адрес(monkeypatch):
    monkeypatch.setattr(b, "_tg_ip", "149.154.167.220")
    monkeypatch.setattr(b, "_патч_addrinfo", False)
    исходный = socket.getaddrinfo
    try:
        b._патч_getaddrinfo()
        адреса = socket.getaddrinfo(b.TG_ХОСТ, 443)
        assert адреса and all(a[0] == socket.AF_INET for a in адреса)
        assert адреса[0][4][0] == "149.154.167.220"
    finally:
        socket.getaddrinfo = исходный
        b._патч_addrinfo = False


def test_tg_клиент_один_на_процесс(monkeypatch):
    monkeypatch.setattr(b, "_настроить_сеть_telegram", lambda *a, **k: None)
    monkeypatch.setattr(b, "_клиент_tg", None)
    try:
        первый = b._tg_клиент()
        assert b._tg_клиент() is первый
        первый.close()
    finally:
        b._клиент_tg = None


def test_answer_один_на_callback(monkeypatch):
    вызовы: list[tuple] = []
    monkeypatch.setattr(b, "tg", lambda method, **kw: вызовы.append((method, kw)) or {"ok": True})
    monkeypatch.setattr(b._контекст_ответа, "ids", set(), raising=False)
    b.answer("cb-1", "первый")
    b.answer("cb-1", "второй")
    assert len(вызовы) == 1
    assert вызовы[0][1]["text"] == "первый"


class _СчётчикПлатформа:
    def __init__(self) -> None:
        self.gets = 0

    def call(self, method, path, body=None):
        if method == "GET" and path == "/api/admin/users":
            self.gets += 1
            return {"users": [{"id": "u1", "username": "user1"}]}
        return {}


def test_кэш_пользователей_и_сброс(monkeypatch, tmp_path):
    фейк = _СчётчикПлатформа()
    monkeypatch.setattr(b, "ПЛАТФОРМА", фейк)
    monkeypatch.setattr(b, "DB", str(tmp_path / "bot.db"))
    monkeypatch.setattr(b, "_кэш_юзеров", {"t": 0.0, "данные": []})
    assert b.юзеры_платформы()[0]["id"] == "u1"
    assert b.юзеры_платформы()[0]["id"] == "u1"
    assert фейк.gets == 1
    assert b._патч("1", "u1", {"role": "manager"}, None, "Смена роли")
    b.юзеры_платформы()
    assert фейк.gets == 2


def test_воркер_переживает_ошибку_апдейта(monkeypatch):
    обработано: list[int] = []

    def обработка(обновление):
        обработано.append(обновление["update_id"])
        if обновление["update_id"] == 1:
            raise RuntimeError("сбой одного апдейта")

    monkeypatch.setattr(b, "_обработать_апдейт", обработка)
    очерёдность: queue.Queue = queue.Queue()
    поток = threading.Thread(target=b._воркер, args=(очерёдность,), daemon=True)
    поток.start()
    очерёдность.put({"update_id": 1})
    очерёдность.put({"update_id": 2})
    очерёдность.join()
    assert обработано == [1, 2]


def test_маршрут_чата_стабилен(monkeypatch):
    monkeypatch.setattr(b, "_очереди_воркеров",
                        [queue.Queue() for _ in range(b.ОБРАБОТЧИКОВ)])
    assert b._маршрут("777") is b._маршрут("777")
    assert b._чат_апдейта({"callback_query": {"message": {"chat": {"id": 42}}}}) == "42"

# -*- coding: utf-8 -*-
"""Экран отдела на Верстаке из десктопа (P1-9): та же страница webapp/verstak, отданная сайдкаром.

Стык, который никто не сверял бы сам: страница живёт на origin сайдкара (127.0.0.1), значит
ВСЁ, что она зовёт, обязано существовать у сайдкара — статику /verstak/* и четыре ручки
данных. Токен прикладывает сайдкар: у страницы на этом origin нет JWT в localStorage, вход
уже сделан в оболочке (см. tests/test_desktop_methodology_routes.py — тот же класс дыры 404).
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ / "desktop"))          # сайдкар импортируется как пакет `sidecar`
ПУЛЬТ = io.open(КОРЕНЬ / "desktop" / "ui" / "modules" / "agents" / "panel.js", encoding="utf-8").read()


def _клиент():
    from fastapi.testclient import TestClient
    from sidecar import app as сайдкар
    return TestClient(сайдкар.app)      # без `with`: startup (модули/синк UI) здесь не нужен


def test_пульт_открывает_экран_через_сайдкар():
    """Дверь десктопа — та же страница, что в вебе: iframe на origin сайдкара, а не копия
    разметки. Раскладка живёт данными и меняется на сервере без релиза .exe."""
    assert 'id="vstBtn"' in ПУЛЬТ, "на пульте нет двери на экран отдела"
    assert "ctx.base}/verstak/otdel.html?отдел=" in ПУЛЬТ, "экран не идёт через сайдкар-прокси"


def test_экран_отдела_проксируется_под_токеном_сайдкара(monkeypatch):
    from sidecar import abop_client

    seen = {}

    def fake(method, path, body=None, timeout=120):
        seen.clear()
        seen.update(method=method, path=path, body=body)
        return {"отдел": "finance", "раскладка": {"колонки": []}, "данные": {}}

    monkeypatch.setattr(abop_client, "_req", fake)
    r = _клиент().get("/api/departments/finance/screen")
    assert r.status_code == 200 and r.json()["отдел"] == "finance"
    assert seen["method"] == "GET" and seen["path"] == "/api/departments/finance/screen"


def test_поручение_и_письмо_проксируются(monkeypatch):
    from sidecar import abop_client

    seen = {}

    def fake(method, path, body=None, timeout=120):
        seen.clear()
        seen.update(method=method, path=path, body=body)
        return {"ok": True}

    monkeypatch.setattr(abop_client, "_req", fake)
    c = _клиент()
    assert c.post("/api/departments/finance/tasks", json={"текст": "собрать справку"}).status_code == 200
    assert seen["method"] == "POST" and seen["path"] == "/api/departments/finance/tasks"
    assert c.get("/api/hitl/hitl-1").status_code == 200
    assert seen["path"] == "/api/hitl/hitl-1"
    assert c.post("/api/hitl/hitl-1/approve", json={"decision": "approve"}).status_code == 200
    assert seen["method"] == "POST" and seen["path"] == "/api/hitl/hitl-1/approve"


def test_отказ_сервера_приходит_кодом_а_не_500(monkeypatch):
    from sidecar import abop_client

    def refuse(method, path, body=None, timeout=120):
        raise abop_client.AbopError(403, "отдел другого отдела")

    monkeypatch.setattr(abop_client, "_req", refuse)
    r = _клиент().get("/api/departments/finance/screen")
    assert r.status_code == 403, "отказ ABOP должен прийти своим кодом, а не 500"


class _Ответ:
    def __init__(self, тело: bytes):
        self._тело = тело

    def read(self) -> bytes:
        return self._тело


class _Открыто:
    def __init__(self, тело: bytes, url: str):
        self.тело, self.url = тело, url

    def __enter__(self):
        return _Ответ(self.тело)

    def __exit__(self, *a):
        return False


def test_статика_верстака_отдаётся_с_abop(monkeypatch):
    from sidecar import app as сайдкар, config as conf

    захвачено = {}

    def фейк(req, timeout):
        захвачено["url"] = req.full_url
        return _Открыто(b"/*vk*/", req.full_url)

    monkeypatch.setattr(conf, "открыть", фейк)
    r = _клиент().get("/verstak/blocks.css")
    assert r.status_code == 200 and r.text == "/*vk*/"
    assert r.headers["content-type"].startswith("text/css")
    assert захвачено["url"].endswith("/verstak/blocks.css")


def test_статика_не_выпускает_путь_наружу():
    from fastapi import HTTPException
    from sidecar import app as сайдкар

    try:
        сайдкар.verstak_static("../секрет/файл")
        raise AssertionError("путь с «..» обязан получить 404")
    except HTTPException as e:
        assert e.status_code == 404

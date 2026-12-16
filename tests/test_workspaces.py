# -*- coding: utf-8 -*-
"""Воркспейсы Codex (демо-контур R-05): ручки-мост к фабрике fabric-gateway.

Фейк фабрики подменяет httpx.AsyncClient — проверяем договор платформы, а не сеть:
гейт support+, честное «не настроено» (200/501 с причиной, а не пустой список),
валидация uid, прокидывание доступа {url, login, password} и ошибок фабрики.
"""
from __future__ import annotations

import jwt as _jwt
import pytest


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        yield c


def _токен(роли: list[str]) -> str:
    return _jwt.encode({"sub": "u-тест", "preferred_username": "u.тест",
                        "realm_access": {"roles": роли}, "department": "audit"},
                       "test", algorithm="HS256")


@pytest.fixture()
def настроено(monkeypatch):
    """Env фабрики на время теста: глобальные на импорте не протекают (канон test_scim)."""
    monkeypatch.setenv("ABOP_WS_FACTORY", "http://127.0.0.1:8795")
    monkeypatch.setenv("ABOP_WS_FACTORY_TOKEN", "фабричный-секрет")
    from server.routes import workspaces  # noqa: F401 — сайд-эффект: модуль читает env при импорте
    вызвано: list[tuple[str, str, dict | None, dict]] = []
    ответы: dict[tuple[str, str], tuple[int, dict]] = {}

    class ФейкResp:
        def __init__(self, code: int, тело: dict):
            self.status_code, self._тело = code, тело

        def json(self):
            return self._тело

        @property
        def text(self):
            return str(self._тело)

    class ФейкКлиент:
        def __init__(self, timeout=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def request(self, method: str, url: str, *, headers=None, json=None):
            path = url.replace("http://127.0.0.1:8795", "")
            вызвано.append((method, path, json, dict(headers or {})))
            code, тело = ответы.get((method, path), (200, {}))
            return ФейкResp(code, тело)

    monkeypatch.setattr("httpx.AsyncClient", ФейкКлиент)
    return type("Фабрика", (), {"вызвано": вызвано, "ответы": ответы})()


def test_список_без_конфигурации_честно_говорит(client, monkeypatch):
    monkeypatch.delenv("ABOP_WS_FACTORY", raising=False)
    monkeypatch.delenv("ABOP_WS_FACTORY_TOKEN", raising=False)
    r = client.get("/api/admin/workspaces", headers={"Authorization": "Bearer " + _токен(["admin"])})
    assert r.status_code == 200
    тело = r.json()
    assert тело["items"] == [] and тело["configured"] is False and тело["reason"]


def test_создание_без_конфигурации_501(client, monkeypatch):
    monkeypatch.delenv("ABOP_WS_FACTORY", raising=False)
    r = client.post("/api/admin/workspaces", json={"uid": "abc"},
                    headers={"Authorization": "Bearer " + _токен(["admin"])})
    assert r.status_code == 501


def test_не_поддержка_отказано(client, настроено):
    r = client.get("/api/admin/workspaces", headers={"Authorization": "Bearer " + _токен(["viewer"])})
    assert r.status_code == 403


def test_список_прокидывает_фабрику(client, настроено):
    настроено.ответы[("GET", "/ws")] = (200, {"items": [{"uid": "dima", "port": 9100}]})
    r = client.get("/api/admin/workspaces", headers={"Authorization": "Bearer " + _токен(["support"])})
    assert r.status_code == 200 and r.json()["items"][0]["uid"] == "dima"


def test_создание_отдаёт_доступ_и_несёт_секрет(client, настроено):
    настроено.ответы[("POST", "/ws")] = (200, {"uid": "dima", "port": 9100,
                                               "url": "http://5.129.192.63:9100/",
                                               "login": "ws", "password": "ab12cd", "exists": False})
    r = client.post("/api/admin/workspaces", json={"uid": "dima"},
                    headers={"Authorization": "Bearer " + _токен(["support"])})
    assert r.status_code == 200
    тело = r.json()
    assert тело["url"].endswith(":9100/") and тело["password"] == "ab12cd"
    method, path, json_, headers = настроено.вызвано[-1]
    assert (method, path, json_) == ("POST", "/ws", {"uid": "dima"})
    assert headers["X-Factory-Token"] == "фабричный-секрет"


def test_кривой_uid_400(client, настроено):
    r = client.post("/api/admin/workspaces", json={"uid": "НЕ_ТАК"},
                    headers={"Authorization": "Bearer " + _токен(["admin"])})
    assert r.status_code == 400


def test_сбой_фабрики_502_с_её_текстом(client, настроено):
    настроено.ответы[("POST", "/ws")] = (502, {"error": "лимит воркспейсов (20)"})
    r = client.post("/api/admin/workspaces", json={"uid": "dima"},
                    headers={"Authorization": "Bearer " + _токен(["admin"])})
    assert r.status_code == 502 and "лимит" in r.json()["detail"]


def test_удаление_зовёт_фабрику(client, настроено):
    настроено.ответы[("DELETE", "/ws/dima")] = (200, {"ok": True})
    r = client.delete("/api/admin/workspaces/dima",
                      headers={"Authorization": "Bearer " + _токен(["support"])})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert настроено.вызвано[-1][0] == "DELETE"

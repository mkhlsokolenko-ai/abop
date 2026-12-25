# -*- coding: utf-8 -*-
"""Пространства сотрудников (воркспейсы Coder, слово владельца 25.12): роль → шаблон `manager`,
обеспечение через SSO-мост Coder — идемпотентно, фон после активации, сбой моста не бросает.

Мост подменяем фейком (coder_spaces._мост) — проверяем договор платформы, а не сеть (канон
test_workspaces): роль решает шаблон, честное «не настроено», причина сбоя в карточке и в сторе.
"""
from __future__ import annotations

import asyncio
import re

import jwt as _jwt
import pytest


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        yield c


def _токен(роли: list[str], sub: str = "u-space", **ещё) -> str:
    claims = {"sub": sub, "preferred_username": "u.space", "realm_access": {"roles": роли},
              "department": "audit"}
    claims.update(ещё)
    return _jwt.encode(claims, "test", algorithm="HS256")


УСПЕХ = {"owner": "p-petrov", "name": "manager", "id": "ws-1", "template": "manager",
         "ttl_ms": 1800000, "url": "http://5.129.192.63:7080/@p-petrov/manager",
         "login_url": "http://5.129.192.63:7081/?next=/@p-petrov/manager", "status": "starting"}


@pytest.fixture()
def мост(monkeypatch):
    """Env моста + фейк моста на время теста (env на импорте не протекает — канон test_scim)."""
    from server import coder_spaces as cs
    monkeypatch.setenv("ABOP_CODER_SSO_URL", "http://127.0.0.1:7081")
    monkeypatch.setenv("ABOP_CODER_SSO_TOKEN", "мостовой-секрет")
    monkeypatch.setattr(cs, "_МЕМ_ПРОСТРАНСТВА", {})
    оригинал = cs._мост
    вызовы: list[dict] = []
    ответ: dict = {"code": 200, "body": dict(УСПЕХ)}

    async def фейк(тело):
        вызовы.append(dict(тело))
        if isinstance(ответ["body"], Exception):
            raise ответ["body"]
        return ответ["code"], dict(ответ["body"])

    monkeypatch.setattr(cs, "_мост", фейк)
    return type("Мост", (), {"вызовы": вызовы, "ответ": ответ, "оригинал": оригинал})()


# ── стор и роль ─────────────────────────────────────────────────────────────────────────────────
def test_роль_решает_шаблон():
    from server import coder_spaces as cs
    assert cs.шаблон_для("manager") == "manager" and cs.шаблон_для(" Admin ") == "manager"
    assert cs.шаблон_для("support") == "manager"
    assert cs.шаблон_для("analyst") == "" and cs.шаблон_для(None) == ""
    assert cs.АВТОСТОП_МС == 30 * 60 * 1000


def test_обеспечить_через_мост_идемпотентно(мост):
    from server import coder_spaces as cs

    async def поток():
        out = await cs.обеспечить("sp-1", "p.petrov@example.org", "manager")
        assert out["exists"] and out["configured"] and out["status"] == "starting"
        assert out["url"] == УСПЕХ["url"] and out["login_url"] == УСПЕХ["login_url"]
        assert out["sub"] == "sp-1" and out["owner"] == "p-petrov"
        з = await cs._найти("sp-1")
        assert (з["url"], з["login_url"], з["status"], з["error"]) == (УСПЕХ["url"], УСПЕХ["login_url"], "starting", "")
        await cs.обеспечить("sp-1", "p.petrov@example.org", "manager")   # второй раз — тот же вопрос
        return out

    out = asyncio.run(поток())
    assert мост.вызовы == [{"email": "p.petrov@example.org", "template": "manager",
                            "name": "manager", "ttl_ms": cs.АВТОСТОП_МС}] * 2
    assert out["error"] == ""


def test_аналитику_пространства_нет_и_мост_не_спрашивают(мост):
    from server import coder_spaces as cs

    async def поток():
        out = await cs.обеспечить("sp-2", "a@example.org", "analyst")
        assert not out["exists"] and "manager и выше" in out["reason"]
        assert not мост.вызовы and await cs._найти("sp-2") is None

    asyncio.run(поток())


def test_без_настройки_честно_говорит(мост, monkeypatch):
    from server import coder_spaces as cs
    monkeypatch.delenv("ABOP_CODER_SSO_TOKEN")

    async def поток():
        out = await cs.обеспечить("sp-3", "p@example.org", "manager")
        assert out["configured"] is False and not out["exists"] and "не настроены" in out["reason"]
        assert not мост.вызовы and await cs._найти("sp-3") is None

    asyncio.run(поток())


@pytest.mark.parametrize("сбой,ожидание", [
    ({"code": 409, "body": {"error": "пользователь Coder создан не мостом"}},
     "пользователь Coder создан не мостом"),
    ({"code": 502, "body": {"error": "Coder: шаблон не найден", "detail": "templates/manager: 404"}},
     "Coder: шаблон не найден: templates/manager: 404"),
    ({"code": 500, "body": {}}, "HTTP 500"),
    ({"code": 0, "body": RuntimeError("connection refused")},
     "мост Coder недоступен: RuntimeError"),
])
def test_сбой_моста_не_бросает_и_хранит_причину(мост, сбой, ожидание):
    from server import coder_spaces as cs
    мост.ответ.update(сбой)

    async def поток():
        out = await cs.обеспечить("sp-4", "p@example.org", "manager")
        assert not out["exists"] and out["configured"] and out["error"]
        assert out["reason"].startswith("Пространство пока не готово: ")
        з = await cs._найти("sp-4")
        assert з["error"] == ожидание and з["url"] == "" and з["template"] == "manager"

    asyncio.run(поток())


def test_сбой_после_успеха_не_теряет_адрес(мост):
    from server import coder_spaces as cs

    async def поток():
        было = await cs.обеспечить("sp-5", "p@example.org", "manager")
        assert было["exists"]
        мост.ответ.update({"code": 503, "body": {"error": "Coder недоступен"}})
        out = await cs.обеспечить("sp-5", "p@example.org", "manager")
        assert out["exists"] and out["url"] == было["url"] and out["login_url"] == было["login_url"]
        assert out["error"] == "Coder недоступен" and "Coder недоступен" in out["reason"]
        з = await cs._найти("sp-5")
        assert з["url"] == было["url"] and з["error"] == "Coder недоступен" and з["status"] == ""

    asyncio.run(поток())


def test_фон_после_активации_не_бросает(мост, monkeypatch):
    from server import coder_spaces as cs

    async def поток():
        cs.обеспечить_фоном("sp-6", "p@example.org", "manager")
        await asyncio.gather(*cs._ФОНОВЫЕ)
        assert len(мост.вызовы) == 1 and (await cs._найти("sp-6"))["url"] == УСПЕХ["url"]

        async def взрыв(*a):
            raise RuntimeError("внезапно")

        monkeypatch.setattr(cs, "обеспечить", взрыв)
        cs.обеспечить_фоном("sp-7", "p@example.org", "manager")
        await asyncio.gather(*cs._ФОНОВЫЕ)
        assert not cs._ФОНОВЫЕ

    asyncio.run(поток())


def test_мост_зовётся_по_договору(monkeypatch):
    """Настоящий _мост: POST {URL}/provision, секрет в X-SSO-Token, не-JSON → ошибка текстом."""
    from server import coder_spaces as cs
    monkeypatch.setenv("ABOP_CODER_SSO_URL", "http://127.0.0.1:7081/")
    monkeypatch.setenv("ABOP_CODER_SSO_TOKEN", "мостовой-секрет")
    вызвано: list[tuple] = []

    class ФейкResp:
        def __init__(self, code, тело, текст=""):
            self.status_code, self._тело, self.text = code, тело, текст

        def json(self):
            if isinstance(self._тело, Exception):
                raise self._тело
            return self._тело

    class ФейкКлиент:
        def __init__(self, timeout=None):
            assert timeout == 30

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, *, json=None, headers=None):
            вызвано.append((url, json, dict(headers or {})))
            return ФейкResp(200, dict(УСПЕХ))

    monkeypatch.setattr("httpx.AsyncClient", ФейкКлиент)

    async def поток():
        st, data = await cs._мост({"email": "p@example.org", "template": "manager"})
        assert st == 200 and data["url"] == УСПЕХ["url"]
        monkeypatch.setattr(ФейкКлиент, "post", lambda self, url, **kw: _не_json())
        st, data = await cs._мост({"email": "p@example.org"})
        assert st == 502 and data == {"error": "<html>bad gateway</html>"[:200]}

    async def _не_json():
        return ФейкResp(502, ValueError("no json"), "<html>bad gateway</html>")

    asyncio.run(поток())
    assert вызвано[0] == ("http://127.0.0.1:7081/provision", {"email": "p@example.org", "template": "manager"},
                          {"X-SSO-Token": "мостовой-секрет"})


# ── ручки ───────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture()
def kc(monkeypatch):
    """Фейковый Keycloak: карточка пользователя и роли (почту realm abop в токен не кладёт)."""
    from server import kc_admin
    люди = {"uid-1": {"email": "ivan@example.org", "roles": ["manager"]},
            "uid-2": {"email": "", "roles": ["manager"]}}

    async def call(method, path, json=None, params=None):
        м = re.search(r"/users/([A-Za-z0-9-]+)(/role-mappings/realm)?$", path)
        if method == "GET" and м and м[1] in люди:
            чел = люди[м[1]]
            if м[2]:
                return kc_admin.Resp(200, [{"name": x} for x in чел["roles"]])
            return kc_admin.Resp(200, {"id": м[1], "email": чел["email"]})
        return kc_admin.Resp(404, {})

    monkeypatch.setattr(kc_admin, "call", call)
    return люди


def test_своя_карточка_заводит_пространство(client, мост, kc):
    h = {"Authorization": "Bearer " + _токен(["manager"], email="p.petrov@example.org")}
    r = client.get("/api/me/space", headers=h)
    assert r.status_code == 200
    тело = r.json()
    assert тело["exists"] and тело["configured"] and тело["url"] == УСПЕХ["url"]
    assert тело["login_url"] == УСПЕХ["login_url"] and тело["status"] == "starting"
    assert мост.вызовы[0]["email"] == "p.petrov@example.org" and мост.вызовы[0]["template"] == "manager"


def test_своя_карточка_без_почты_в_токене_берёт_её_в_keycloak(client, мост, kc):
    # в токене почты нет (грабля realm abop) — sub uid-1: почта и роль из Keycloak
    r = client.get("/api/me/space", headers={"Authorization": "Bearer " + _токен([], sub="uid-1")})
    assert r.status_code == 200 and r.json()["exists"]
    assert мост.вызовы[-1]["email"] == "ivan@example.org"
    # аналитику — причина, мост не спрашивают
    r = client.get("/api/me/space", headers={"Authorization": "Bearer " + _токен(["analyst"], email="a@example.org")})
    assert r.status_code == 200
    assert not r.json()["exists"] and "manager и выше" in r.json()["reason"]
    assert len(мост.вызовы) == 1


def test_своя_карточка_без_почты_везде_422(client, мост, kc):
    r = client.get("/api/me/space", headers={"Authorization": "Bearer " + _токен([], sub="uid-2")})
    assert r.status_code == 422 and "email" in r.json()["detail"]
    assert not мост.вызовы


def test_пути_пространств_в_правилах_бота():
    # бот ходит своим токеном: без правила область не найдётся и deps даст 403 (fail-closed)
    from server import bot_links
    assert bot_links.область_запроса("GET", "/api/me/space") == "me"
    assert bot_links.область_запроса("POST", "/api/admin/spaces") == "admin_users"


def test_админ_заводит_пространство_сотруднику(client, мост, kc):
    h = {"Authorization": "Bearer " + _токен(["support"], sub="u-admin")}
    r = client.post("/api/admin/spaces", json={"sub": "uid-1"}, headers=h)
    assert r.status_code == 200 and r.json()["exists"] and r.json()["url"] == УСПЕХ["url"]
    assert мост.вызовы[-1]["email"] == "ivan@example.org"
    # аудит написан
    from server import audit_store
    события = [x for x in asyncio.run(audit_store.list_events(500)) if x.get("action") == "admin.spaces"]
    assert события[0]["target"] == "uid-1" and события[0]["detail"]["exists"] is True   # свежие сверху
    # менеджер не админ: 403, мост не спрашивают
    r = client.post("/api/admin/spaces", json={"sub": "uid-1"},
                    headers={"Authorization": "Bearer " + _токен(["manager"], sub="u-manager")})
    assert r.status_code == 403
    assert len(мост.вызовы) == 1
    # неизвестный/кривой sub — 400/502, не падение
    r = client.post("/api/admin/spaces", json={"sub": "НЕ_ТАК"}, headers=h)
    assert r.status_code == 400
    r = client.post("/api/admin/spaces", json={"sub": "uid-none"}, headers=h)
    assert r.status_code == 502
    assert len(мост.вызовы) == 1

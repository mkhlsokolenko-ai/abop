# -*- coding: utf-8 -*-
"""§5.11 «Доступ»: сессии, смена своего пароля, 2FA и срок жизни входа.

Сетевой слой Keycloak — одна функция `kc_admin.call` (канон SCIM-тестов): фейк с тем же
контрактом. Смена пароля ходит в Account REST токеном человека — httpx подменён
классом-фейком: до Keycloak тесты не ходят, проверяются ручки и переводы статусов.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import jwt as _jwt
import pytest
from fastapi.testclient import TestClient

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN",
           "DATABASE_URL", "ABOP_PG_DSN", "KEYCLOAK_ADMIN_BASE"):
    os.environ.pop(_k, None)
os.environ.setdefault("ABOP_RUN_WORKERS", "0")
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["KEYCLOAK_ISSUER"] = "http://kc.local/realms/abop"

from server import kc_admin  # noqa: E402

SUB = "dev"          # dev-auth: sub фиксирован, все пути фейка — через него


class ФейкКК:
    """Admin REST ровно для §5.11: сессии, креды, required-action, realm, logout."""

    def __init__(self) -> None:
        self.лог: list[tuple] = []
        self.realm = {"ssoSessionIdleTimeout": 604800}
        self.sessions = [
            {"id": "s1", "ipAddress": "10.0.0.5", "start": 1733900000, "lastAccess": 1733900500,
             "clients": ["abop-web"]},
            {"id": "s2", "ipAddress": "192.168.1.9", "start": 1733900100, "lastAccess": 1733900600,
             "clients": ["abop-web", "account-console"]},
        ]
        self.credentials = [{"type": "password"}, {"type": "otp", "userLabel": "телефон"}]
        self.required = {"alias": "CONFIGURE_TOTP", "name": "Configure OTP",
                         "providerId": "CONFIGURE_TOTP", "enabled": True,
                         "defaultAction": False, "priority": 20}

    async def call(self, method: str, path: str, *, json=None, params=None,
                   _retry: bool = True) -> kc_admin.Resp:
        self.лог.append((method, path, json))
        p = path.replace(f"/admin/realms/abop", "")
        if p == f"/users/{SUB}/sessions":
            return kc_admin.Resp(200, list(self.sessions))
        if p == f"/users/{SUB}/credentials":
            return kc_admin.Resp(200, list(self.credentials))
        if p == "/authentication/required-actions/CONFIGURE_TOTP":
            if method == "GET":
                return kc_admin.Resp(200, dict(self.required))
            if method == "PUT":
                self.required.update(json or {})
                return kc_admin.Resp(204, None)
        if p in ("", "/"):
            if method == "GET":
                return kc_admin.Resp(200, dict(self.realm))
            if method == "PUT":
                self.realm.update(json or {})
                return kc_admin.Resp(204, None)
        if p.endswith("/logout"):
            return kc_admin.Resp(204, None)          # и свой (dev), и чужой (карточка юзера)
        if p.startswith("/users/"):
            return kc_admin.Resp(200, {"id": p.split("/")[-1], "username": "tester",
                                       "enabled": True})
        return kc_admin.Resp(404, {})


@pytest.fixture(scope="module")
def client():
    from server import web_api
    with TestClient(web_api.app) as c:
        yield c


@pytest.fixture()
def kc(monkeypatch):
    monkeypatch.setenv("KC_ADMIN_PASS", "admin-secret")
    fake = ФейкКК()
    monkeypatch.setattr(kc_admin, "call", fake.call)
    return fake


def _токен(роли: list[str], отдел: str = "audit") -> str:
    return _jwt.encode({"sub": "u-тест", "preferred_username": "u.тест",
                        "realm_access": {"roles": роли}, "department": отдел},
                       "test", algorithm="HS256")


def _менеджер() -> dict:
    return {"Authorization": "Bearer " + _токен(["manager"])}


def test_сводка_без_моста_честно_про_dev(client, monkeypatch):
    """Нет KC_ADMIN_PASS — `kc: false`, а не пустой список сессий: режим разработки
    отличается от «сессий нет», и вкладка обязана это говорить."""
    monkeypatch.delenv("KC_ADMIN_PASS", raising=False)
    r = client.get("/api/me/access")
    assert r.status_code == 200
    тело = r.json()
    assert тело["kc"] is False and тело["sessions"] == []
    assert тело["twofa"] == {"on": False, "enforced": False}


def test_сводка_собирает_сессии_2fa_и_срок(client, kc):
    r = client.get("/api/me/access")
    assert r.status_code == 200, r.text
    тело = r.json()
    assert тело["kc"] is True and тело["kc_error"] == ""
    assert len(тело["sessions"]) == 2
    assert тело["sessions"][1]["clients"] == "abop-web, account-console"
    assert тело["twofa"] == {"on": True, "enforced": False}, "otp-кред есть, обязания нет"
    assert тело["session_life"] == "7 дн"
    assert "/account" in тело["account_url"]


def test_сводка_не_прячет_отказ_keycloak(client, kc, monkeypatch):
    """Мост ответил 502 — вкладка получает kc_error словами, а не «пусто»."""
    async def сломанный(method, path, **kw):
        return kc_admin.Resp(502, {"error": "net"})
    monkeypatch.setattr(kc_admin, "call", сломанный)
    тело = client.get("/api/me/access").json()
    assert тело["kc_error"] and "HTTP" in тело["kc_error"]


def test_отзыв_своих_сессий(client, kc):
    r = client.post("/api/me/sessions/revoke")
    assert r.status_code == 200
    assert ("POST", f"/admin/realms/abop/users/{SUB}/logout", None) in kc.лог


def test_отзыв_сессий_другого_админом(client, kc):
    """Карточка «Пользователи»: logout юзера — админ; учётка не трогается."""
    r = client.post("/api/admin/users/u7/logout")
    assert r.status_code == 200, r.text
    assert ("POST", "/admin/realms/abop/users/u7/logout", None) in kc.лог


def test_профиль_имя_пишется_в_свой_sub(client, kc):
    """POST /api/me/profile: имя/фамилия уходят в СВОЙ профиль Keycloak (sub из токена),
    пусто — 422 до сети, длинно — 422."""
    assert client.post("/api/me/profile", json={"firstName": "", "lastName": ""}).status_code == 422
    assert client.post("/api/me/profile",
                       json={"firstName": "И" * 61}).status_code == 422
    r = client.post("/api/me/profile", json={"firstName": "Иван", "lastName": "Грозный"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Иван Грозный"
    put = [x for x in kc.лог if x[0] == "PUT" and "/users/" in x[1]][-1]
    assert put[1].endswith(f"/users/{SUB}")          # свой sub, не чужой
    assert put[2]["firstName"] == "Иван" and put[2]["lastName"] == "Грозный"


def test_смена_пароля_проверки_до_сети(client, kc):
    assert client.post("/api/me/password", json={"current": "x", "next": "123"}).status_code == 422
    assert client.post("/api/me/password", json={"current": "", "next": "12345678"}).status_code == 422


def test_смена_пароля_через_account_api(client, kc, monkeypatch):
    """Токен человека уходит в Account REST; KC не принял старый — 422 словами;
    принял — ок. ABOP пароль не видит: в теле запроса он был, в журнале — нет."""
    import httpx

    посланные: list[tuple[str, dict, dict]] = []
    код = {"n": 204}

    class _Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, data=None):
            посланные.append((url, json or {}, headers or {}))
            return type("R", (), {"status_code": код["n"]})()

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    Bearer = _менеджер()
    ok = client.post("/api/me/password", json={"current": "старый", "next": "новыйпароль"},
                     headers=Bearer)
    assert ok.status_code == 200, ok.text
    url, тело, шапка = посланные[-1]
    assert url.endswith("/account/credentials/password")
    assert тело["currentPassword"] == "старый" and тело["confirmPassword"] == "новыйпароль"
    assert шапка["Authorization"].startswith("Bearer ")

    код["n"] = 400
    отказ = client.post("/api/me/password", json={"current": "неверный", "next": "новыйпароль"},
                        headers=Bearer)
    assert отказ.status_code == 422, "KC 400 — словами, без сырого тела"


def test_смена_пароля_без_токена_честный_503(client, kc):
    """Dev-вход (Authorization нет) — пароль менять негде: 503, а не выдуманный успех."""
    r = client.post("/api/me/password", json={"current": "a", "next": "новыйпароль"})
    assert r.status_code == 503


def test_2fa_политика_только_админ(client, kc):
    r = client.put("/api/admin/access/2fa", json={"enforced": True}, headers=_менеджер())
    assert r.status_code == 403
    r = client.put("/api/admin/access/2fa", json={"enforced": True})
    assert r.status_code == 200 and r.json()["enforced"] is True
    assert kc.required["defaultAction"] is True
    assert kc.required["alias"] == "CONFIGURE_TOTP", "PUT обязан нести alias — KC стирает поля иначе"


def test_selMember_не_падает_на_пустой_семье():
    """Сторож хвоста v9: семья без members раньше валила renderVals селектора
    участников (`{members:[]}.members[0].title` — undefined.title). Терминнар обязан
    падать до `||{}`, а не после. Вкладка «Доступ» соседствует с Конвертом — падение
    renderVals гасит и её."""
    import io
    шаблон = io.open(КОРЕНЬ / "webapp" / "src" / "template.html", encoding="utf-8").read()
    i = шаблон.index("selMember:")
    строка = шаблон[i:шаблон.index("\n", i)]
    assert ".members||[])[0]||{}" in строка, строка
    assert "members[0].title" not in строка.replace("members||[])[0]||{}", "")


def test_срок_жизни_только_из_селекта(client, kc):
    assert client.put("/api/admin/access/token-life", json={"hours": 0}).status_code == 422
    assert client.put("/api/admin/access/token-life", json={"hours": 999}).status_code == 422
    r = client.put("/api/admin/access/token-life", json={"hours": 1})
    assert r.status_code == 200 and r.json()["label"] == "1 ч"
    assert kc.realm["ssoSessionIdleTimeout"] == 3600
    r = client.put("/api/admin/access/token-life", json={"hours": 168}, headers=_менеджер())
    assert r.status_code == 403, "срок жизни входа — политика среды, не менеджера отдела"

# -*- coding: utf-8 -*-
"""SCIM 2.0 (P1-4): провизионирование людей и отделов из IdP без живого Keycloak.

Сетевой слой Keycloak — одна функция `kc_admin.call`; тест подменяет её фейком с тем же
контрактом. Проверяется перевод SCIM ↔ Keycloak: создание, фильтр, PATCH активности и отдела,
членство в группах-уровнях, удаление, а также ручки админки для первичной настройки.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN",
           "DATABASE_URL", "ABOP_PG_DSN", "KEYCLOAK_ADMIN_BASE"):
    os.environ.pop(_k, None)
os.environ.setdefault("ABOP_RUN_WORKERS", "0")
os.environ["ABOP_DEV_AUTH"] = "1"

from server import kc_admin  # noqa: E402
from server.rbac_map import УРОВНИ  # noqa: E402

ЗАГОЛОВОК = {"Authorization": "Bearer scim-secret"}


class ФейкKeycloak:
    """Минимальный Admin REST: пользователи, роли-уровни и членство в них."""

    def __init__(self) -> None:
        self.пользователи: dict[str, dict] = {}
        self.роли = {имя: {"id": "role-" + имя, "name": имя} for имя in УРОВНИ}
        self.членство: dict[str, set[str]] = {имя: set() for имя in УРОВНИ}
        self._seq = 0

    def добавить(self, username: str, roles: list[str] | None = None, **поля) -> str:
        self._seq += 1
        uid = f"u{self._seq}"
        self.пользователи[uid] = {"id": uid, "username": username, "enabled": True,
                                  "firstName": "", "lastName": "", "email": "",
                                  "attributes": {}, **поля}
        for r in roles or []:
            self.членство[r].add(uid)
        return uid

    def роли_людей(self, uid: str) -> list[str]:
        return [r for r in УРОВНИ if uid in self.членство[r]]

    async def call(self, method: str, path: str, *, json=None, params=None,
                   _retry: bool = True) -> kc_admin.Resp:
        p = path.replace("/admin/realms/abop", "")
        if method == "GET" and p == "/users":
            if params and params.get("username"):
                return kc_admin.Resp(200, [u for u in self.пользователи.values()
                                           if u["username"] == params["username"]])
            return kc_admin.Resp(200, list(self.пользователи.values()))
        if method == "POST" and p == "/users":
            if any(u["username"] == (json or {}).get("username") for u in self.пользователи.values()):
                return kc_admin.Resp(409, {"errorMessage": "exists"})
            self._seq += 1
            uid = f"u{self._seq}"
            u = dict(json or {})
            u["id"] = uid
            u.setdefault("enabled", True)
            u.setdefault("attributes", {})
            self.пользователи[uid] = u
            return kc_admin.Resp(201, None, {"Location": f"http://kc.local/admin/realms/abop/users/{uid}"})
        m = re.match(r"^/users/([^/]+)$", p)
        if m:
            uid = m.group(1)
            if uid not in self.пользователи:
                return kc_admin.Resp(404, {})
            if method == "GET":
                return kc_admin.Resp(200, self.пользователи[uid])
            if method == "PUT":
                self.пользователи[uid] = {**self.пользователи[uid], **(json or {})}
                return kc_admin.Resp(204, None)
            if method == "DELETE":
                self.пользователи.pop(uid, None)
                for s in self.членство.values():
                    s.discard(uid)
                return kc_admin.Resp(204, None)
        m = re.match(r"^/users/([^/]+)/role-mappings/realm$", p)
        if m:
            uid = m.group(1)
            if method == "GET":
                return kc_admin.Resp(200, [self.роли[r] for r in self.роли_людей(uid)])
            имена = [x.get("name") for x in (json or [])]
            for имя in имена:
                if method == "POST":
                    self.членство[имя].add(uid)
                elif method == "DELETE":
                    self.членство[имя].discard(uid)
            return kc_admin.Resp(204, None)
        m = re.match(r"^/users/([^/]+)/reset-password$", p)
        if m and method == "PUT":
            uid = m.group(1)
            if uid not in self.пользователи:
                return kc_admin.Resp(404, {})
            self.пользователи[uid]["пароль"] = (json or {}).get("value")
            self.пользователи[uid]["пароль_временный"] = (json or {}).get("temporary")
            return kc_admin.Resp(204, None)
        m = re.match(r"^/users/([^/]+)/logout$", p)
        if m and method == "POST":
            uid = m.group(1)
            if uid not in self.пользователи:
                return kc_admin.Resp(404, {})
            self.выходов = getattr(self, "выходов", 0) + 1
            return kc_admin.Resp(204, None)
        m = re.match(r"^/roles/([^/]+)$", p)
        if m:
            return kc_admin.Resp(200, self.роли[m.group(1)]) if m.group(1) in self.роли \
                else kc_admin.Resp(404, {})
        m = re.match(r"^/roles/([^/]+)/users$", p)
        if m:
            имя = m.group(1)
            return kc_admin.Resp(200, [self.пользователи[u] for u in self.членство.get(имя, set())])
        return kc_admin.Resp(404, {"error": f"fake: no route {method} {path}"})


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        yield c


@pytest.fixture()
def kc(monkeypatch):
    """Фейковый Keycloak + env только на время теста: глобальные переменные на импорте
    модуля протекали бы в соседние файлы (collection импортирует все тесты до запуска)."""
    monkeypatch.setenv("KEYCLOAK_ISSUER", "http://kc.local/realms/abop")
    monkeypatch.setenv("KC_ADMIN_PASS", "admin-secret")
    monkeypatch.setenv("SCIM_TOKEN", "scim-secret")
    fake = ФейкKeycloak()
    monkeypatch.setattr(kc_admin, "call", fake.call)
    return fake


def тест_тело(**kw) -> dict:
    body = {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
            "userName": "ivan", "name": {"givenName": "Иван", "familyName": "Петров"},
            "emails": [{"value": "ivan@example.ru", "primary": True}], "active": True}
    body.update(kw)
    return body


def test_без_токена_401(client, kc):
    r = client.get("/scim/v2/Users")
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/scim+json")
    assert r.json()["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]


def test_неверный_токен_401(client, kc):
    r = client.get("/scim/v2/Users", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_service_provider_config(client, kc):
    r = client.get("/scim/v2/ServiceProviderConfig", headers=ЗАГОЛОВОК)
    assert r.status_code == 200
    assert r.json()["patch"]["supported"] is True


def test_создание_пользователя_с_отделом_и_ролью(client, kc):
    тело = тест_тело(groups=[{"value": "manager"}], externalId="1c-77",
                     **{"urn:ietf:params:scim:schemas:extension:enterprise:2.0:User":
                        {"department": "finance"}})
    r = client.post("/scim/v2/Users", json=тело, headers=ЗАГОЛОВОК)
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    assert r.headers["Location"].endswith(f"/scim/v2/Users/{uid}")
    assert kc.пользователи[uid]["attributes"] == {"department": ["finance"], "externalId": ["1c-77"]}
    assert kc.роли_людей(uid) == ["manager"]
    assert r.json()["externalId"] == "1c-77"
    assert r.json()["urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"]["department"] == "finance"


def test_создание_дубля_409(client, kc):
    kc.добавить("ivan")
    r = client.post("/scim/v2/Users", json=тест_тело(), headers=ЗАГОЛОВОК)
    assert r.status_code == 409
    assert r.json()["scimType"] == "uniqueness"


def test_список_пагинация_и_фильтр(client, kc):
    kc.добавить("anna", roles=["analyst"])
    kc.добавить("ivan", roles=["support"])
    kc.добавить("olga", roles=["analyst"])
    r = client.get('/scim/v2/Users?filter=userName eq "ivan"', headers=ЗАГОЛОВОК)
    assert r.status_code == 200, r.text
    assert r.json()["totalResults"] == 1
    assert r.json()["Resources"][0]["userName"] == "ivan"
    assert r.json()["Resources"][0]["groups"][0]["value"] == "support"

    страница = client.get("/scim/v2/Users?startIndex=2&count=1", headers=ЗАГОЛОВОК).json()
    assert страница["totalResults"] == 3 and страница["itemsPerPage"] == 1
    assert страница["Resources"][0]["userName"] == "ivan"       # сортировка по userName


def test_фильтр_по_отделу(client, kc):
    kc.добавить("anna", attributes={"department": ["finance"]})
    kc.добавить("olga", attributes={"department": ["audit"]})
    r = client.get("/scim/v2/Users?filter=department eq %22finance%22", headers=ЗАГОЛОВОК)
    assert [x["userName"] for x in r.json()["Resources"]] == ["anna"]


def test_patch_активность_и_отдел(client, kc):
    uid = kc.добавить("ivan")
    тело = {"schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"], "Operations": [
        {"op": "replace", "path": "active", "value": False},
        {"op": "replace", "path": "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:department",
         "value": "audit"},
    ]}
    r = client.patch(f"/scim/v2/Users/{uid}", json=тело, headers=ЗАГОЛОВОК)
    assert r.status_code == 200, r.text
    assert kc.пользователи[uid]["enabled"] is False
    assert kc.пользователи[uid]["attributes"]["department"] == ["audit"]


def test_смена_роли_отдела_или_отключения_закрывает_сессии(client, kc):
    """Шаг 5 плана прав: права человека меняются из кадровой системы — живые сессии гасят (logout в
    Keycloak + эпоха в rights_subjects). Правка почты или имени сессий не трогает."""
    uid = kc.добавить("ivan", roles=["analyst"], attributes={"department": ["audit"]})
    отдел = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User:department"

    def patch(*ops):
        return client.patch(f"/scim/v2/Users/{uid}", json={"Operations": list(ops)}, headers=ЗАГОЛОВОК)

    r = patch({"op": "replace", "path": "emails", "value": [{"value": "new@example.ru"}]},
              {"op": "replace", "path": "name.givenname", "value": "Иван"})
    assert r.status_code == 200, r.text
    assert getattr(kc, "выходов", 0) == 0
    r = patch({"op": "replace", "path": отдел, "value": "finance"})
    assert r.status_code == 200 and kc.выходов == 1
    r = patch({"op": "replace", "path": "groups", "value": [{"display": "manager"}]})
    assert r.status_code == 200 and kc.выходов == 2
    r = patch({"op": "replace", "path": "active", "value": False})
    assert r.status_code == 200 and kc.выходов == 3


def test_patch_членство_в_группах(client, kc):
    uid = kc.добавить("ivan", roles=["analyst"])
    тело = {"Operations": [
        {"op": "add", "path": "groups", "value": [{"value": "manager"}]},
        {"op": "remove", "path": "groups", "value": [{"value": "analyst"}]},
    ]}
    r = client.patch(f"/scim/v2/Users/{uid}", json=тело, headers=ЗАГОЛОВОК)
    assert r.status_code == 200, r.text
    assert kc.роли_людей(uid) == ["manager"]


def test_put_полная_замена(client, kc):
    uid = kc.добавить("ivan", roles=["analyst"])
    тело = тест_тело(userName="ivan2", active=False, groups=[{"value": "support"}])
    r = client.put(f"/scim/v2/Users/{uid}", json=тело, headers=ЗАГОЛОВОК)
    assert r.status_code == 200, r.text
    assert kc.пользователи[uid]["username"] == "ivan2"
    assert kc.пользователи[uid]["enabled"] is False
    assert kc.роли_людей(uid) == ["support"]


def test_удаление(client, kc):
    uid = kc.добавить("ivan")
    assert client.delete(f"/scim/v2/Users/{uid}", headers=ЗАГОЛОВОК).status_code == 204
    assert uid not in kc.пользователи
    assert client.delete(f"/scim/v2/Users/{uid}", headers=ЗАГОЛОВОК).status_code == 404


def test_группы_это_уровни_и_членство(client, kc):
    uid = kc.добавить("ivan")
    r = client.get("/scim/v2/Groups", headers=ЗАГОЛОВОК)
    assert [g["id"] for g in r.json()["Resources"]] == list(УРОВНИ)
    r = client.patch("/scim/v2/Groups/support",
                     json={"Operations": [{"op": "add", "path": "members",
                                           "value": [{"value": uid}]}]}, headers=ЗАГОЛОВОК)
    assert r.status_code == 200, r.text
    assert kc.роли_людей(uid) == ["support"]
    assert [m["value"] for m in r.json()["members"]] == [uid]
    # Новые роли не создаются: уровни заданы кодом.
    assert client.post("/scim/v2/Groups", json={"displayName": "x"},
                       headers=ЗАГОЛОВОК).status_code == 501


def test_приглашение_при_создании(client, kc, monkeypatch):
    from server.routes import bot
    calls = []

    async def invite(uid, email, actor):
        assert not kc.пользователи[uid]["enabled"]
        calls.append((uid, kc.роли_людей(uid)))
        if len(calls) == 2:
            raise RuntimeError('недоступно')
        return {'mail_ok': True, 'id': 'inv-1'}

    monkeypatch.setattr(bot, 'пригласить_нового', invite)
    body = {'username': 'pilot', 'role': 'manager', 'invite_bot': True}
    assert client.post('/api/admin/users', json=body).status_code == 422
    body['email'] = 'pilot@example.org'
    assert client.post('/api/admin/users', json={**body, 'active': False}).status_code == 422
    created = client.post('/api/admin/users', json=body).json()
    assert created['bot_invite'] == {'mail_ok': True, 'id': 'inv-1'}
    assert calls == [(created['id'], ['manager'])]
    body.update(username='pilot2', email='pilot2@example.org')
    partial = client.post('/api/admin/users', json=body).json()
    assert partial['ok'] and partial['password'] and partial['bot_invite'] == {'mail_ok': False}
    assert len(calls) == 2


@pytest.mark.parametrize('изменение', ['', 'email', 'отзыв', 'сбой'])
def test_активация_кодом(client, kc, monkeypatch, изменение):
    from server.routes import bot
    from server import bot_links as links
    from server import coder_spaces
    письма, пространства = [], []

    async def send(to, subject, html):
        письма.append(html)
        return True, ''

    async def обеспечить(sub, email, уровень):
        пространства.append((sub, email, уровень))
        return {'exists': True, 'configured': True}

    monkeypatch.setattr(bot.mail, 'отправить', send)
    monkeypatch.setattr(coder_spaces, 'обеспечить', обеспечить)
    monkeypatch.setattr(bot, '_СЕКРЕТ', 'test-bot')
    monkeypatch.setattr(links, '_есть_pg', lambda: False)
    for key in ('_МЕМ_ПРИГЛАШЕНИЯ', '_МЕМ_ПРИВЯЗКИ', '_МЕМ_ТОКЕНЫ'):
        monkeypatch.setattr(links, key, {})
    user = client.post('/api/admin/users', json={'username': 'pilot', 'role': 'manager',
                       'email': 'pilot@example.org', 'invite_bot': True}).json()
    uid = user['id']
    assert user['bot_invite']['mail_ok'] and not kc.пользователи[uid]['enabled']
    assert user['password'] not in письма[0]
    url = '/api/bot/invites/' + re.search(r'start=([\w-]+)', письма[0])[1]
    headers = {'X-Bot-Secret': 'test-bot'}
    data = {'tg_id': '108'}
    assert client.post(url + '/begin', json=data, headers=headers).json()['ok']
    data['password'] = 'wrong'
    assert not client.post(url + '/verify', json=data, headers=headers).json()['ok']
    assert not kc.пользователи[uid]['enabled']
    data['password'] = re.search(r'>([A-Z0-9]{5}-[A-Z0-9]{5})<', письма[1])[1]
    if изменение == 'email':
        kc.пользователи[uid]['email'] = 'other@example.org'
    elif изменение == 'отзыв':
        assert client.post('/api/bot/invites/' + user['bot_invite']['id'] + '/revoke').is_success
    elif изменение == 'сбой':
        original = kc.call

        async def fail(method, *args, **kwargs):
            if method == 'PUT':
                return kc_admin.Resp(503, {})
            return await original(method, *args, **kwargs)

        monkeypatch.setattr(kc_admin, 'call', fail)
    result = client.post(url + '/verify', json=data, headers=headers).json()
    assert kc.пользователи[uid]['enabled'] == (not изменение)
    if изменение:
        assert not result['ok'] and 'token' not in result
        assert not any(not x['revoked'] for x in links._МЕМ_ПРИВЯЗКИ.values())
    else:
        assert result['activated'] and result['user']['sub'] == uid
    # пространство менеджера заводится фоном после активации — и только после неё
    for _ in range(100):
        if пространства or изменение:
            break
        time.sleep(0.02)
    assert пространства == ([] if изменение else [(uid, 'pilot@example.org', 'manager')])
    assert not client.post(url + '/verify', json=data, headers=headers).json()['ok']


def test_админка_заводит_и_правит_пользователя(client, kc):
    r = client.post("/api/admin/users", json={"username": "petr", "email": "petr@example.ru",
                                              "name": "Пётр Сидоров", "department": "finance",
                                              "role": "manager"})
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    assert kc.пользователи[uid]["attributes"]["department"] == ["finance"]
    assert kc.роли_людей(uid) == ["manager"]
    # Пароль не передан — сервер сгенерировал действующий и вернул один раз (в БД его нет);
    # НЕ временный: password grant с required action не пускает, смена — в профиле платформы
    пароль = r.json()["password"]
    assert r.json()["generated"] is True
    assert len(пароль) == 12 and пароль.isalnum()
    assert kc.пользователи[uid]["credentials"][0]["value"] == пароль
    assert kc.пользователи[uid]["credentials"][0]["temporary"] is False

    r = client.patch(f"/api/admin/users/{uid}",
                     json={"role": "support", "enabled": False, "department": "audit"})
    assert r.status_code == 200, r.text
    assert kc.пользователи[uid]["enabled"] is False
    assert kc.пользователи[uid]["attributes"]["department"] == ["audit"]
    assert kc.роли_людей(uid) == ["support"]
    # Шаг 5 плана прав: смена роли/отдела и отключение закрывают сессии и без кнопки logout
    assert r.json()["sessions_closed"] is True and kc.выходов == 1


def test_админка_правка_чужой_ролью_ниже(client, kc):
    from server.deps import user as user_dep
    from server import web_api
    uid = kc.добавить("ivan")
    web_api.app.dependency_overrides[user_dep] = lambda: {"sub": "m", "name": "mgr",
                                                          "level": "manager", "roles": ["manager"],
                                                          "department": "finance"}
    try:
        r = client.patch(f"/api/admin/users/{uid}", json={"role": "admin"})
    finally:
        web_api.app.dependency_overrides.pop(user_dep, None)
    assert r.status_code == 403
    assert kc.роли_людей(uid) == []


def test_админка_сброс_пароля_и_применение_сразу(client, kc):
    """Сброс пароля: значение живёт только в Keycloak, в ответ/аудит не попадает. Смена прав с
    logout=true гасит сессии — права применяются следующим входом, а не «когда-нибудь»."""
    uid = kc.добавить("olga")
    r = client.post(f"/api/admin/users/{uid}/password", json={"password": "korotko"})
    assert r.status_code == 422
    r = client.post(f"/api/admin/users/{uid}/password", json={"password": "NovyiParol2026"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["temporary"] is False  # умолчание — действующий (password grant пустит сразу)
    assert "password" not in json.dumps(j) and "NovyiParol" not in json.dumps(j)
    assert kc.пользователи[uid]["пароль"] == "NovyiParol2026"
    assert kc.пользователи[uid]["пароль_временный"] is False

    r = client.post(f"/api/admin/users/{uid}/password",
                    json={"password": "Vremennyy2026", "temporary": True})
    assert r.status_code == 200 and r.json()["temporary"] is True
    assert kc.пользователи[uid]["пароль_временный"] is True

    kc.выходов = 0
    r = client.patch(f"/api/admin/users/{uid}", json={"department": "audit", "logout": True})
    assert r.status_code == 200, r.text
    assert r.json()["rights_changed"] is True
    assert r.json()["sessions_killed"] is True and r.json()["sessions_closed"] is True
    # Шаг 5 плана прав: смена отдела сама закрывает сессии (крючок прав), кнопка logout гасит ещё раз
    assert kc.выходов == 2

    r = client.patch(f"/api/admin/users/{uid}", json={"enabled": False})
    assert r.json()["rights_changed"] is False
    assert r.json()["sessions_killed"] is False
    assert r.json()["sessions_closed"] is True and kc.выходов == 3   # отключение = отзыв: сессии гаснут

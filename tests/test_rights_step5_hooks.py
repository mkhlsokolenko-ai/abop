# -*- coding: utf-8 -*-
"""Шаг 5 плана прав (docs/ACCESS_RIGHTS_IMPL_PLAN.md §5): крючки «отзыв одним действием», закрытие сессий
при смене роли/отдела, уборка срока. Память — всегда."""

import asyncio
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"

from server import admin_store, audit_store, channel_tokens, config, kc_admin, llm_keys, mcp_registry, tenancy  # noqa: E402
from server.rights import hooks, store, sweeper, subjects  # noqa: E402
from server.routes import mcp_gateways  # noqa: E402

ADMIN = {"sub": "adm", "name": "admin", "roles": ["admin"], "level": "admin", "department": "*"}
U1 = {"sub": "u1", "name": "Михаил", "roles": ["analyst"], "level": "analyst", "department": "Аудит"}
U2 = {"sub": "u2", "name": "Другой", "roles": ["analyst"], "level": "analyst", "department": "Аудит"}
SERVICES: dict[str, dict] = {}
ОТЗЫВЫ: list = []       # (client_id, причина) — что дошло до Keycloak через client_revoke


def run(coro):
    return asyncio.run(coro)


def _a(value):
    async def _coro():
        return value
    return _coro()


def _клиент(**kw) -> dict:
    base = {"id": "svc-1", "client_id": "ci", "username": "service-account-mcp-ci", "enabled": True,
            "roles": ["analyst"], "level": "analyst", "dept_id": "audit", "created_by": "Михаил",
            "created_by_sub": "u1", "until": ""}
    return {**base, **kw}


def _токен(ид: str, sub: str) -> None:
    channel_tokens._МЕМ_ТОКЕНЫ["h-" + ид] = {"id": ид, "channel": "telegram", "external_id": "1" + ид,
                                             "sub": sub, "tenant": tenancy.текущий(), "revoked": False}


async def _revoke(cid, body=None, u=None):
    ОТЗЫВЫ.append((cid, (body or {}).get("reason")))
    return {"ok": True, "client_id": cid, "enabled": False}


def _pg_dsn(request, value):
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", value)
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))


@pytest.fixture
def env(request, monkeypatch):
    _pg_dsn(request, "")
    admin_store._MEM.clear()
    audit_store._MEM.clear()
    store._MEM.clear()
    store.clear_cache()
    llm_keys._MEM.clear()
    channel_tokens._МЕМ_ТОКЕНЫ.clear()
    mcp_registry._MEM.clear()
    mcp_registry._CACHE.clear()
    for sid in ("erp-tools", "docs"):
        mcp_registry._MEM[sid] = {"id": sid, "status": "approved", "scope": ["audit"], "title": sid,
                                  "tools": [{"name": "search"}]}
    run(mcp_registry.обновить_кэш())
    SERVICES.clear()
    ОТЗЫВЫ.clear()
    monkeypatch.setattr(subjects, "services", lambda: _a([dict(x) for x in SERVICES.values()]))
    monkeypatch.setattr(mcp_gateways, "client_revoke", _revoke)


async def _строку(**kw) -> dict:
    base = dict(subject_kind="user", subject_id="u1", resource_kind="tool", resource_id="erp-tools",
                action="read", source="admin", granted_by="adm", basis="служебная записка",
                till=date.today() + timedelta(days=30))
    base.update(kw)
    return await store.add_grant(**base)


def test_отзыв_по_сторам_гасит_ключи_каналы_и_клиенты_субъекта(env):
    свои = [run(llm_keys.выдать(U1, "рабочий", 100)), run(llm_keys.выдать(U1, "второй", None))]
    чужой = run(llm_keys.выдать(U2, "чужой", 100))
    _токен("t1", "u1")
    _токен("t2", "u1")
    _токен("t3", "u2")
    SERVICES["svc-1"] = _клиент()
    SERVICES["svc-2"] = _клиент(id="svc-2", client_id="ci2", created_by_sub="u2")

    out = run(hooks.revoke_stores("user", {"id": "u1"}, by=ADMIN, reason="уволен"))

    assert out == {"llm_keys": 2, "channel_tokens": 2, "mcp_clients": 1}
    assert ОТЗЫВЫ == [("ci", "уволен")]                        # чужой клиент не тронут
    assert all(not run(llm_keys.найти(k["id"]))["active"] for k in свои)
    assert run(llm_keys.найти(чужой["id"]))["active"]          # чужой ключ жив
    assert run(channel_tokens.мои("u1")) == [] and len(run(channel_tokens.мои("u2"))) == 1


def test_погашенное_раньше_не_считается_а_упавший_клиент_не_останавливает_отзыв(env, monkeypatch):
    k = run(llm_keys.выдать(U1, "рабочий", 100))
    run(llm_keys.отозвать(k["id"], ADMIN))
    SERVICES["svc-broken"] = _клиент(id="svc-broken", client_id="broken", created_by_sub="u1")
    SERVICES["svc-1"] = _клиент()

    async def _иногда_ломается(cid, body=None, u=None):
        if cid == "broken":
            raise RuntimeError("Keycloak: 502")
        return await _revoke(cid, body, u)

    monkeypatch.setattr(mcp_gateways, "client_revoke", _иногда_ломается)
    out = run(hooks.revoke_stores("user", {"id": "u1"}, by=ADMIN, reason="тест"))
    assert out == {"llm_keys": 0, "channel_tokens": 0, "mcp_clients": 1}
    assert ОТЗЫВЫ == [("ci", "тест")]


def test_упавший_стор_не_останавливает_отзыв(env, monkeypatch):
    _токен("t1", "u1")
    SERVICES["svc-1"] = _клиент()

    async def _сломан():
        raise RuntimeError("llm_keys недоступен")

    monkeypatch.setattr(llm_keys, "_все", _сломан)
    out = run(hooks.revoke_stores("user", {"id": "u1"}, by=ADMIN, reason="тест"))
    assert out == {"llm_keys": "error", "channel_tokens": 1, "mcp_clients": 1}


def test_отзыв_сервисного_аккаунта_отключает_сам_клиент(env):
    out = run(hooks.revoke_stores("service", _клиент(), by=ADMIN, reason="проект закрыт"))
    assert out == {"mcp_client": 1}
    assert ОТЗЫВЫ == [("ci", "проект закрыт")]


def test_смена_роли_или_отдела_закрывает_сессии(env, monkeypatch):
    звоны: list = []

    async def _call(method, path, **kw):
        звоны.append((method, path))
        return type("R", (), {"status": 204})()

    monkeypatch.setattr(kc_admin, "configured", lambda: True)
    monkeypatch.setattr(kc_admin, "call", _call)
    было = {"roles": ["manager"], "department": "audit", "enabled": True}
    то_же = {"roles": ["manager"], "department": "audit", "enabled": True, "email": "new@x"}
    assert hooks.identity_changed(было, то_же) == []
    assert hooks.identity_changed(было, {"roles": ["analyst"], "department": "audit", "enabled": True}) == ["roles"]
    assert hooks.identity_changed(было, {"roles": ["manager"], "department": "finance", "enabled": False}) \
        == ["department", "enabled"]

    assert run(hooks.on_identity_change("u1", было, {"roles": ["manager"], "department": "finance",
                                                     "enabled": True}, by="admin")) == ["department"]
    assert звоны == [("POST", f"/admin/realms/{kc_admin.realm()}/users/u1/logout")]
    audit = run(store.list_audit())
    assert [a["action"] for a in audit] == ["session_close"] and audit[0]["after"] == {"changed": ["department"]}
    # роли те же — сессии не трогаем
    assert run(hooks.on_identity_change("u1", было, то_же, by="admin")) == []
    assert len(звоны) == 1


def test_уборка_срока_гасит_только_просроченное(env):
    просроч = run(_строку(till=date.today() - timedelta(days=1)))
    действует = run(_строку(resource_id="docs"))
    бессрочно = run(_строку(resource_kind="role", resource_id="manager", till=None, never=True))

    assert run(sweeper.раз(today=date.today())) == 1
    assert [g["id"] for g in run(store.list_grants(subject_kind="user", state="expired"))] == [просроч["id"]]
    assert {g["id"] for g in run(store.list_grants(subject_kind="user", state="active"))} \
        == {действует["id"], бессрочно["id"]}
    assert run(store.list_audit())[0]["action"] == "expire"      # журнал — свежие сверху
    assert run(sweeper.раз(today=date.today())) == 0      # второй проход — пусто

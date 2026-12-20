# -*- coding: utf-8 -*-
"""Шаг 4 плана прав, G8 (docs/ACCESS_RIGHTS_IMPL_PLAN.md §9): headless-клиент MCP — сервис-аккаунт
с правами не выше создателя и потолка отдела; проверка и в tools/list, и в tools/call; отзыв
действует на открытой сессии; токен `mcp-*` — только для шлюза отдела. Память — всегда."""

import asyncio
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

fastmcp = pytest.importorskip("fastmcp", reason="шлюзы собираются только с fastmcp")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ.setdefault("ABOP_RUN_WORKERS", "0")
os.environ["ABOP_DEV_AUTH"] = "1"

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from server import admin_store, agent_store, audit_store, config, deps, mcp_registry, mcp_server  # noqa: E402
from server.rights import gates, routes, store, subjects  # noqa: E402

NOW = {"since": "2026-12-19T12:00:00+00:00"}

PEOPLE = {
    "own": {"id": "own", "username": "own", "name": "Михаил", "enabled": True, "roles": ["analyst"],
            "level": "analyst", "dept_id": "audit", "department": "Аудит"},
    "adm": {"id": "adm", "username": "adm", "name": "admin", "enabled": True, "roles": ["admin"],
            "level": "admin", "dept_id": "*", "department": "—"},
}
DEPTS = [{"id": "audit", "title": "Аудит"}, {"id": "finance", "title": "Финансы"}]
SERVICES: dict[str, dict] = {}     # записи сервис-аккаунтов в «realm» теста

ADMIN = {"sub": "adm", "name": "admin", "roles": ["admin"], "level": "admin", "department": "*"}
MANAGER = {"sub": "m1", "name": "manager", "roles": ["manager"], "level": "manager", "department": "audit"}
ANALYST = {"sub": "own", "name": "analyst", "roles": ["analyst"], "level": "analyst", "department": "audit"}
КЛИЕНТ = {"service": "ci", "sub": "svc-1", "name": "service-account-mcp-ci", "level": "analyst",
          "roles": ["analyst"], "department": "audit"}
ШЛЮЗ = {"id": "gw-1", "name": "рабочий", "department": "audit", "tier": "M"}
СЕРВЕРЫ = [
    {"id": "erp-tools", "status": "approved", "scope": ["audit"], "title": "ERP",
     "tools": [{"name": "search"}, {"name": "проводка"}]},
    {"id": "docs", "status": "approved", "scope": [], "title": "Документы", "tools": [{"name": "get"}]},
]


def run(coro):
    return asyncio.run(coro)


def _a(value):
    async def _coro():
        return value
    return _coro()


def _клиент(**kw) -> dict:
    """Запись сервис-аккаунта в realm — как её отдаёт `subjects.services()`."""
    base = {"id": "svc-1", "client_id": "ci", "username": "service-account-mcp-ci", "name": "ci", "enabled": True,
            "roles": ["analyst"], "level": "analyst", "dept_id": "audit", "department": "Аудит",
            "created_by": "admin", "created_by_sub": "adm", "until": ""}
    return {**base, **kw}


def _pg_dsn(request, value):
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", value)
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))


@pytest.fixture
def env(request, monkeypatch):
    _pg_dsn(request, "")
    admin_store._MEM.clear()     # режимы гейтов — app_config: чужой тест мог оставить «shadow»
    agent_store._MEM.clear()
    audit_store._MEM.clear()
    store._MEM.clear()
    store.clear_cache()
    gates.reset_cache()
    gates._tasks.clear()
    mcp_server._ПОДПРИЛ.clear()
    mcp_server._СТЕКИ.clear()
    mcp_server._ЖУРНАЛ.clear()
    mcp_registry._MEM.clear()
    mcp_registry._CACHE.clear()
    for с in СЕРВЕРЫ:
        mcp_registry._MEM[с["id"]] = dict(с)
    run(mcp_registry.обновить_кэш())
    SERVICES.clear()

    async def _user(uid):
        return PEOPLE.get(uid)

    async def _service(uid):
        return dict(SERVICES[uid]) if uid in SERVICES else None

    async def _department(fid):
        return next((d for d in DEPTS if d["id"] == fid), None)

    monkeypatch.setattr(subjects, "user", _user)
    monkeypatch.setattr(subjects, "users", lambda: _a([dict(p) for p in PEOPLE.values()]))
    monkeypatch.setattr(subjects, "services", lambda: _a([dict(x) for x in SERVICES.values()]))
    monkeypatch.setattr(subjects, "service", _service)
    monkeypatch.setattr(subjects, "departments", lambda: _a([dict(d) for d in DEPTS]))
    monkeypatch.setattr(subjects, "department", _department)
    monkeypatch.setattr(subjects, "agents", lambda q="", limit=500: _a([]))
    # реестры «что подключено» — каталог карточки прав; Keycloak — только список клиентов
    monkeypatch.setattr(routes.systems_store, "all", lambda: _a([{"id": "1c", "note": "1С"}]))
    monkeypatch.setattr(routes.mcp_registry, "all", lambda: _a([{"id": "mirau", "title": "МИРАУ", "status": "approved",
                                                                 "tools": [{"name": "calc"}]}]))
    monkeypatch.setattr(routes.llm_keys, "_все", lambda: _a([]))
    monkeypatch.setattr(routes.channel_tokens, "действующие", lambda *, отдел="": _a([]))

    async def kc_call(method, path, **kw):
        return type("Resp", (), {"status": 200, "body": [], "headers": {}})()

    monkeypatch.setattr(routes.kc_admin, "call", kc_call)
    monkeypatch.setattr(routes.kc_admin, "configured", lambda: True)
    yield
    SERVICES.clear()


async def _settle():
    """Дождаться записей, пущенных гейтами не дожидаясь: asyncio.run отменит их при выходе."""
    while gates._tasks:
        await asyncio.gather(*list(gates._tasks), return_exceptions=True)


async def _modes(**raw):
    """{гейт: режим} → app_config в виде, в котором его пишет set_mode."""
    admin_store._MEM.clear()
    value = {name: {"mode": mode, **NOW, "by": "adm"} for name, mode in raw.items()}
    await admin_store.save(gates.KEY, value, editor="adm")
    gates.reset_cache()
    return await gates.modes()


async def _добавить(**kw) -> dict:
    """Строка прав: по умолчанию потолок отдела — erp-tools для Аудита; личная строка (source=admin) — со сроком."""
    base = dict(subject_kind="dept", subject_id="audit", resource_kind="tool", resource_id="erp-tools",
                action="read", source="migration", granted_by="migration")
    base.update(kw)
    if base["source"] == "admin" and not base.get("till") and not base.get("never"):
        base["till"] = date.today() + timedelta(days=30)
    return await store.add_grant(**base)


def _строку(**kw) -> dict:
    return run(_добавить(**kw))


async def _сессия(шлюз: dict):
    """«Открытая сессия»: шлюз собран один раз — тулы те же, вызывающий и его права читаются на каждый вызов."""
    mcp = mcp_server.собрать_шлюз(шлюз)
    return (await mcp.get_tool("mcp_servers")).fn, (await mcp.get_tool("mcp_tool")).fn


def _клиент_зовёт(monkeypatch) -> list:
    звоны: list = []

    async def _фейк(полное, args, *, family="", actor=""):
        звоны.append(полное)
        return '{"ok": true}'

    monkeypatch.setattr("server.mcp_client.вызвать_по_имени", _фейк)
    monkeypatch.setattr(mcp_server, "_кто", lambda: dict(КЛИЕНТ))
    return звоны


async def _id(список) -> list:
    return [с["id"] for с in json.loads(await список(None))]


# ── эффект сервис-аккаунта ─────────────────────────────────────────────────────────────────────

def test_эффект_клиента_отдел_уровень_и_звено_создатель(env):
    SERVICES["svc-1"] = _клиент()
    eff = run(gates.service_effect(SERVICES["svc-1"]))
    assert (eff.kind, eff.depts, eff.level, eff.admin) == ("service", ["audit"], "analyst", False)
    _строку()
    _строку(subject_id="finance", resource_id="docs")
    eff = run(gates.service_effect(SERVICES["svc-1"]))
    # потолок отдела; создатель-admin не сужает (у него есть всё, хотя его карта — только строки org)
    assert ("tool", "erp-tools") in eff.res and ("tool", "docs") not in eff.res
    # создатель не admin: уровень не выше его; строка клиента не даёт того, чего нет у создателя
    # (docs — Финансам: вне потолка Аудита, личной строкой не поднять)
    SERVICES["svc-1"]["created_by_sub"] = "own"
    _строку(subject_kind="service", subject_id="svc-1", resource_id="docs", action="read",
            source="admin", basis="приказ", granted_by="adm")
    _строку(subject_kind="service", subject_id="svc-1", resource_kind="role", resource_id="manager", action="allow",
            source="admin", basis="приказ", granted_by="adm")
    store.clear_cache()
    eff = run(gates.service_effect(SERVICES["svc-1"]))
    assert ("tool", "erp-tools") in eff.res and ("tool", "docs") not in eff.res
    assert any(w.get("layer") == "owner" for w in eff.res[("tool", "erp-tools")]["why"])
    assert eff.level == "analyst", "строка менеджера не поднимает клиента выше создателя-аналитика"
    # у человека тот же расчёт, что в запросе
    own = run(gates.caller_effect(ANALYST))
    assert own.kind == "user" and ("tool", "erp-tools") in own.res and ("tool", "docs") not in own.res


def test_без_записи_отдела_срока_или_создателя_эффекта_нет(env):
    вчера = (date.today() - timedelta(days=1)).isoformat()
    for что in ({"enabled": False}, {"until": вчера}, {"dept_id": ""}, {"dept_id": "*"},
                {"created_by_sub": "нет-такого"}, {"created_by_sub": ""}):
        SERVICES["svc-1"] = _клиент(**что)
        assert run(gates.service_effect(SERVICES["svc-1"])) is None, что
    assert run(gates.service_effect(None)) is None
    # роли создателя до 19.12 (admin целиком) читаются как верхняя ступень ниже admin
    SERVICES["svc-1"] = _клиент(level="admin", roles=["admin"])
    eff = run(gates.service_effect(SERVICES["svc-1"]))
    assert eff is not None and eff.level == "support" and not eff.admin


# ── шлюз: список и вызов ────────────────────────────────────────────────────────────────────────

def test_enforce_клиент_не_видит_чужого_каталога(env, monkeypatch):
    """Приёмка G8: и в tools/list, и в tools/call — строка права на сервер; тул вне сужения отрезан."""
    SERVICES["svc-1"] = _клиент()
    звоны = _клиент_зовёт(monkeypatch)
    _строку()
    _строку(subject_id="finance", resource_id="docs")

    async def сценарий():
        await _modes(mcp="enforce")
        список, вызов = await _сессия(ШЛЮЗ)
        карточки = json.loads(await список(None))
        assert [с["id"] for с in карточки] == ["erp-tools"] and карточки[0]["tools"] == ["search", "проводка"]
        чужой = json.loads(await вызов({"сервер": "docs", "тул": "get"}))
        assert "по правам доступа" in чужой["error"] and чужой["code"] == "no_grant"
        своё = json.loads(await вызов({"сервер": "erp-tools", "тул": "search"}))
        assert своё == {"ok": True} and звоны == ["mcp:erp-tools:search"]
        # сужение тула строкой самого клиента: в списке только search, вызов «проводки» — вне сужения
        await _добавить(subject_kind="service", subject_id="svc-1", action="read", scope={"list": ["search"]},
                        source="admin", basis="приказ", granted_by="adm")
        assert await _id(список) == ["erp-tools"]
        assert json.loads(await список(None))[0]["tools"] == ["search"]
        вне = json.loads(await вызов({"сервер": "erp-tools", "тул": "проводка"}))
        assert вне["code"] == "narrowed_out"
        assert json.loads(await вызов({"сервер": "erp-tools", "тул": "search"})) == {"ok": True}
        await _settle()
    run(сценарий())
    assert len(звоны) == 2
    журнал = mcp_server.журнал_шлюза("gw-1")
    отказы = [з for з in журнал if not з["ok"]]
    assert {з["tool"] for з in отказы} == {"get", "проводка"} and all("права доступа" in з["note"] for з in отказы)
    denied = [a for a in run(store.list_audit()) if a["action"] == "gate_deny"]
    # список отказов не пишет, вызов — пишет: по строке на отказавший вызов
    assert sorted((a["subject_kind"], a["subject_id"], a["resource_id"]) for a in denied) == [
        ("service", "svc-1", "docs"), ("service", "svc-1", "erp-tools")]
    assert not run(store.shadow_rows("default", gate="mcp")), "enforce в тень не пишет"


def test_тень_клиента_пишет_расхождение_и_наружу_отдаёт_прежнее(env, monkeypatch):
    SERVICES["svc-1"] = _клиент()
    звоны = _клиент_зовёт(monkeypatch)

    async def сценарий():
        await _modes(mcp="shadow")
        список, вызов = await _сессия(ШЛЮЗ)
        assert await _id(список) == ["erp-tools", "docs"]            # прежний ответ: отдел + реестр
        assert json.loads(await вызов({"сервер": "docs", "тул": "get"})) == {"ok": True}
        await _settle()
    run(сценарий())
    assert звоны == ["mcp:docs:get"]
    ряды = run(store.shadow_rows("default", gate="mcp"))
    assert {("docs", True, False, "no_grant")} <= {(r["resource_id"], r["legacy"], r["verdict"], r["code"]) for r in ряды}
    assert all(r["subject_kind"] == "service" and r["subject_id"] == "svc-1" for r in ряды)
    assert not [a for a in run(store.list_audit()) if a["action"] == "gate_deny"]


def test_выключенный_гейт_ничего_не_считает(env, monkeypatch):
    SERVICES["svc-1"] = _клиент()
    звоны = _клиент_зовёт(monkeypatch)

    async def сценарий():
        await _modes(mcp="off")
        список, вызов = await _сессия(ШЛЮЗ)
        assert await _id(список) == ["erp-tools", "docs"]            # ни одной строки прав — как раньше
        assert json.loads(await вызов({"сервер": "docs", "тул": "get"})) == {"ok": True}
        await _settle()
    run(сценарий())
    assert звоны == ["mcp:docs:get"]
    assert not run(store.shadow_rows("default", gate="mcp")) and not run(store.list_audit())


def test_отзыв_действует_на_открытой_сессии(env, monkeypatch):
    """Сессия не кэширует права: отзыв строки и отключение аккаунта закрывают её с ближайшего вызова."""
    SERVICES["svc-1"] = _клиент()
    звоны = _клиент_зовёт(monkeypatch)
    _строку()
    g = _строку(subject_kind="org", subject_id="", resource_id="docs")     # docs — всем отделам

    async def сценарий():
        await _modes(mcp="enforce")
        список, вызов = await _сессия(ШЛЮЗ)
        assert await _id(список) == ["erp-tools", "docs"]
        assert json.loads(await вызов({"сервер": "docs", "тул": "get"})) == {"ok": True}
        await store.revoke(grant_id=g["id"], by="adm", reason="сервер снят с утверждения")
        store.clear_cache()
        assert await _id(список) == ["erp-tools"]
        assert json.loads(await вызов({"сервер": "docs", "тул": "get"}))["code"] == "no_grant"
        # отключение аккаунта в realm — та же сессия закрыта независимо от режима гейта
        SERVICES["svc-1"]["enabled"] = False
        assert "отключён" in json.loads(await список(None))["error"]
        assert "отключён" in json.loads(await вызов({"сервер": "erp-tools", "тул": "search"}))["error"]
        SERVICES["svc-1"].update(enabled=True, until=(date.today() - timedelta(days=1)).isoformat())
        assert "срок" in json.loads(await вызов({"сервер": "erp-tools", "тул": "search"}))["error"]
        await _settle()
    run(сценарий())
    assert звоны == ["mcp:docs:get"]


def test_человек_в_шлюзе_под_тем_же_гейтом(env, monkeypatch):
    """Гейт один для людей и клиентов: менеджер Аудита видит свой отдел, чужой — нет."""
    _строку()
    _строку(subject_id="finance", resource_id="docs")
    звоны: list = []

    async def _фейк(полное, args, *, family="", actor=""):
        звоны.append(полное)
        return '{"ok": true}'

    monkeypatch.setattr("server.mcp_client.вызвать_по_имени", _фейк)
    monkeypatch.setattr(mcp_server, "_кто", lambda: dict(MANAGER))

    async def сценарий():
        await _modes(mcp="enforce")
        список, вызов = await _сессия(ШЛЮЗ)
        assert await _id(список) == ["erp-tools"]
        assert json.loads(await вызов({"сервер": "docs", "тул": "get"}))["code"] == "no_grant"
        assert json.loads(await вызов({"сервер": "erp-tools", "тул": "search"})) == {"ok": True}
        await _settle()
    run(сценарий())
    assert звоны == ["mcp:erp-tools:search"]
    denied = [a for a in run(store.list_audit()) if a["action"] == "gate_deny"]
    assert [(a["subject_kind"], a["subject_id"]) for a in denied] == [("user", "m1")]


def test_токен_клиента_только_для_шлюза_отдела():
    """Токен `mcp-*` — вход в один endpoint: `/mcp/{id}`; остальная платформа его не узнаёт."""

    class _R:
        def __init__(self, path):
            self.url = type("U", (), {"path": path})()

    идент = deps._identity({"sub": "svc-1", "preferred_username": "service-account-mcp-ci",
                            "realm_access": {"roles": ["analyst"]}})
    assert идент["service"] == "mcp-ci"                              # clientId клиента
    for путь in ("/api/x", "/api/mcp/gateways", "/mcp", "/mcp/"):
        with pytest.raises(HTTPException) as ex:
            deps._клиент_только_шлюз(_R(путь), dict(идент))
        assert ex.value.status_code == 403, путь
    assert deps._клиент_только_шлюз(_R("/mcp/gw-1"), dict(идент))["service"] == "mcp-ci"
    луда = deps._identity({"sub": "l", "preferred_username": "service-account-luda-seam"})
    assert луда["service"] == "luda-seam"
    assert deps._клиент_только_шлюз(_R("/api/x"), dict(луда))["service"] == "luda-seam"   # прежний шов не задет
    человек = deps._identity({"sub": "own", "preferred_username": "own"})
    assert not человек["service"] and deps._клиент_только_шлюз(_R("/api/x"), dict(человек))["sub"] == "own"


# ── витрина прав: сервис-аккаунт — третий вид субъекта ─────────────────────────────────────────

def _client(current: dict) -> TestClient:
    app = FastAPI()
    app.include_router(routes.router)
    from server.deps import user
    app.dependency_overrides[user] = lambda: current
    return TestClient(app)


def test_сервис_аккаунт_в_витрине_прав_карточке_и_строках(env):
    SERVICES["svc-1"] = _клиент(until=(date.today() + timedelta(days=30)).isoformat())
    c = _client(ADMIN)
    r = c.get("/api/rights/subjects?kind=service").json()
    assert [(x["id"], x["client_id"], x["level"], x["dept"], x["owner"], x["personal"]) for x in r["items"]] == [
        ("svc-1", "ci", "analyst", "Аудит", "admin", 0)]
    assert r["items"][0]["till"] == SERVICES["svc-1"]["until"] and r["configured"] is True
    assert _client(ANALYST).get("/api/rights/subjects?kind=service").status_code == 403
    assert _client(ADMIN).get("/api/rights/subjects?kind=nope").status_code == 422
    card = c.get("/api/rights/subjects/service/svc-1").json()
    assert card["kind"] == "service" and card["can"] == {"edit": "full", "request": False}
    assert (card["head"]["level"], card["head"]["owner"], card["head"]["until"], card["head"]["depts"]) == (
        "analyst", "admin", SERVICES["svc-1"]["until"], ["audit"])
    assert card["secs"][0]["rows"][0]["sub"] == "роль сервис-аккаунта"
    assert "Аудит" in card["lead"]
    # создатель не admin: карточку читает, строки не пишет
    SERVICES["svc-1"]["created_by_sub"] = "m1"
    own = _client(MANAGER).get("/api/rights/subjects/service/svc-1").json()
    assert own["can"] == {"edit": "none", "request": False}
    assert _client(MANAGER).put("/api/rights/subjects/service/svc-1",
                                json={"rows": [{"id": "tool:mirau", "st": "off"}]}).status_code == 403
    assert _client(ANALYST).get("/api/rights/subjects/service/svc-1").status_code == 403
    # admin выдаёт клиенту строку — те же гранты, subject_kind = service
    rv = c.put("/api/rights/subjects/service/svc-1",
               json={"rows": [{"id": "tool:mirau", "st": "on", "op": "read", "till": {"days": 30}}], "basis": "приказ 7"})
    assert rv.status_code == 200 and rv.json()["notes"] == ["выдано: МИРАУ"]
    rows = run(store.list_grants(subject_kind="service", subject_id="svc-1", state="active"))
    assert [(g["resource_kind"], g["resource_id"]) for g in rows] == [("tool", "mirau")]
    assert c.get("/api/rights/subjects?kind=service").json()["items"][0]["personal"] == 1
    SERVICES["svc-1"].update(created_by_sub="adm")
    # отзыв всего: строки сняты, эпоха сессий сдвинута
    rr = c.post("/api/rights/subjects/service/svc-1/revoke-all", json={"reason": "клиент выведен"})
    assert rr.status_code == 200 and rr.json()["revoked"] == 1
    assert not run(store.list_grants(subject_kind="service", subject_id="svc-1", state="active"))
    assert any(a["action"] == "revoke_all" and a["subject_kind"] == "service" and a["subject_id"] == "svc-1"
               for a in run(store.list_audit()))
    assert c.get("/api/rights/subjects/service/нет").status_code == 404

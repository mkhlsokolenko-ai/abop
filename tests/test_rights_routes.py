"""Ручки `/api/rights/*` (шаг 3 плана прав): стор в памяти без Postgres, Keycloak и сторы
субъектов — фейки. Резолвер настоящий: карточка и «почему есть доступ» считаются по тем же строкам."""

import asyncio
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config
from server.deps import user
from server.rights import routes, store, subjects

ADMIN = {"sub": "adm", "name": "admin", "roles": ["admin"], "level": "admin", "department": "*"}
SUPPORT = {"sub": "sup", "name": "support", "roles": ["support"], "level": "support", "department": "*"}
MANAGER = {"sub": "m1", "name": "manager", "roles": ["manager"], "level": "manager", "department": "audit"}
ANALYST = {"sub": "u1", "name": "analyst", "roles": ["analyst"], "level": "analyst", "department": "audit"}

PEOPLE = [
    {"id": "u1", "username": "u1", "email": "u1@x", "name": "Аналитик Один", "enabled": True,
     "roles": ["analyst"], "level": "analyst", "dept_id": "audit", "department": "audit"},
    {"id": "m1", "username": "m1", "email": None, "name": "Менеджер", "enabled": True,
     "roles": ["manager"], "level": "manager", "dept_id": "audit", "department": "audit"},
    {"id": "x1", "username": "x1", "email": None, "name": "Редтим Финансов", "enabled": False,
     "roles": ["analyst", "redteam"], "level": "analyst", "dept_id": "finance", "department": "finance"},
]
AGENTS = [
    {"id": "ag1", "name": "Аудитор 1С", "family": "audit", "status": "active", "version": 3,
     "autonomy_max": "A2", "created_by": "m1", "role": "исполнитель", "source": "contract", "engine": "internal"},
    {"id": "ag2", "name": "Чужой агент", "family": "finance", "status": "active", "version": 1,
     "autonomy_max": "A1", "created_by": "x1", "role": "исполнитель", "source": "contract", "engine": "internal"},
]
DEPTS = [{"id": "audit", "title": "Аудит", "mission": "", "kind": "biz", "builtin": True, "members": {}},
         {"id": "finance", "title": "Финансы", "mission": "", "kind": "biz", "builtin": True, "members": {}}]


def run(coro):
    return asyncio.run(coro)


def _pg_dsn(request, value):
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", value)
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))


@pytest.fixture
def env(request, monkeypatch):
    _pg_dsn(request, "")
    store._MEM.clear()
    store.clear_cache()
    subjects._КЭШ.update(ts=0.0, users=[])
    monkeypatch.setattr(subjects, "users", lambda: _a([dict(p) for p in PEOPLE]))
    monkeypatch.setattr(subjects, "agents", lambda q="", limit=500: _a([dict(a) for a in AGENTS]))
    monkeypatch.setattr(subjects, "agent", lambda aid: _a(next((dict(a) for a in AGENTS if a["id"] == aid), None)))
    monkeypatch.setattr(subjects, "departments", lambda: _a([dict(d) for d in DEPTS]))
    monkeypatch.setattr(routes.systems_store, "all", lambda: _a([{"id": "1c", "note": "1С"}, {"id": "crm", "note": "CRM"}]))
    # реестры «что подключено»: утверждённый сервер (ресурс) и черновик (не ресурс), ключ, привязка канала, клиент mcp-
    monkeypatch.setattr(routes.mcp_registry, "all", lambda: _a([
        {"id": "mirau", "title": "МИРАУ", "status": "approved", "tools": [{"name": "calc"}, {"name": "plan"}]},
        {"id": "draft1", "title": "Черновик", "status": "draft", "tools": []}]))
    monkeypatch.setattr(routes.llm_keys, "_все", lambda: _a([{"id": "k1", "name": "Отдел", "active": True, "last_used_at": "2026-12-18 10:00:00"}]))
    monkeypatch.setattr(routes.channel_tokens, "действующие", lambda *, отдел="": _a([{"id": "t1", "канал": "telegram"}]))
    calls: list = []

    async def kc_call(method, path, **kw):
        calls.append((method, path))
        body = [{"clientId": "mcp-luda", "enabled": True}, {"clientId": "abop-web", "enabled": True}] if path.endswith("/clients") else None
        return type("Resp", (), {"status": 200 if body is not None else 204, "body": body, "headers": {}})()

    monkeypatch.setattr(routes.kc_admin, "call", kc_call)
    monkeypatch.setattr(routes.kc_admin, "configured", lambda: True)
    return calls


def _a(value):
    async def _coro():
        return value
    return _coro()


def _client(current: dict) -> TestClient:
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[user] = lambda: current
    return TestClient(app)


def _grant(**kw) -> dict:
    base = dict(subject_kind="user", subject_id="u1", resource_kind="system", resource_id="1c", action="read",
                source="admin", basis="приказ", granted_by="adm", till=date.today() + timedelta(days=30))
    base.update(kw)
    return run(store.add_grant(**base))


def _ceiling(**kw) -> dict:
    base = dict(subject_kind="dept", subject_id="audit", resource_kind="role", resource_id="manager",
                action="allow", source="migration", granted_by="migration")
    base.update(kw)
    return run(store.add_grant(**base))


def _row(card: dict, rid: str) -> dict:
    return next(r for s in card["secs"] for r in s["rows"] if r["id"] == rid)


def _code(r):
    return (r.json().get("detail") or {}).get("code")


# ── чтение ────────────────────────────────────────────────────────────────────────────────────

def test_раздел_читают_support_и_аналитик_только_о_себе(env):
    assert _client(ANALYST).get("/api/rights/subjects").status_code == 403
    assert _client(ANALYST).get("/api/rights/audit").json()["detail"]["code"] == "forbidden"
    assert _client(SUPPORT).get("/api/rights/subjects").status_code == 200
    mine = _client(ANALYST).get("/api/rights/subjects/user/u1")
    assert mine.status_code == 200 and mine.json()["can"] == {"edit": "self", "request": True}
    assert _client(ANALYST).get("/api/rights/subjects/user/m1").status_code == 403
    own = _client(MANAGER).get("/api/rights/subjects/agent/ag1")
    assert own.status_code == 200 and own.json()["can"]["edit"] == "limited"
    assert _client(MANAGER).get("/api/rights/subjects/agent/ag2").status_code == 403
    assert _client(ADMIN).get("/api/rights/subjects/user/нет").status_code == 404
    assert _client(ADMIN).get("/api/rights/subjects?kind=role").status_code == 422


def test_список_пользователей_с_личными_строками_и_поиском(env):
    _grant()
    r = _client(SUPPORT).get("/api/rights/subjects?kind=user").json()
    u1 = next(x for x in r["items"] if x["id"] == "u1")
    assert u1["personal"] == 1 and u1["till"] and u1["dept"] == "Аудит" and u1["level"] == "analyst"
    assert r["configured"] is True and r["revision"] == 1
    assert [x["id"] for x in _client(SUPPORT).get("/api/rights/subjects?kind=user&q=редтим").json()["items"]] == ["x1"]
    ag = _client(SUPPORT).get("/api/rights/subjects?kind=agent").json()["items"]
    assert {a["dept"] for a in ag} == {"Аудит", "Финансы"}


def test_карточка_наследование_потолок_и_замки(env):
    _ceiling()
    _ceiling(resource_kind="system", resource_id="1c", action="write")
    run(store.add_grant(subject_kind="org", subject_id="", resource_kind="models", resource_id="",
                        action="allow", source="migration", granted_by="migration", scope={"list": ["a", "b"]}))
    card = _client(ADMIN).get("/api/rights/subjects/user/u1").json()
    assert [s["id"] for s in card["secs"]] == [s[0] for s in routes.SECS]
    assert card["head"]["level"] == "analyst" and card["head"]["ceiling"] == "manager"
    assert "Аудит" in card["lead"] and "≤ manager" in card["lead"]
    assert _row(card, "system:1c")["st"] == "inh" and _row(card, "system:1c")["op"] == "write"
    assert _row(card, "models:")["st"] == "inh" and _row(card, "models:")["segs"] == ["a", "b"]
    assert _row(card, "role:analyst")["st"] == "inh"
    assert _row(card, "role:manager")["lock"] is False and _row(card, "role:support")["lock"] is True
    assert _row(card, "role:admin")["lock"] is True
    assert _row(card, "dept:audit")["st"] == "inh" and _row(card, "dept:finance")["st"] == "off"
    assert card["can"] == {"edit": "full", "request": False}
    me = _client(ANALYST).get("/api/rights/me").json()
    assert me["level"] == "analyst" and me["depts"] == ["audit"] and me["can"] == {"read": False, "grant": False, "request": True}
    assert any(r["kind"] == "system" and r["id"] == "1c" for r in me["res"])


def test_почему_есть_доступ_и_журнал(env):
    _ceiling(resource_kind="system", resource_id="1c", action="write")
    _grant()
    v = _client(SUPPORT).get("/api/rights/check?subject=u1&kind=user&res_kind=system&res_id=1c&action=read").json()
    assert v["allow"] is True and v["code"] == "ok" and v["why"] and v["level"] == "analyst"
    # личная строка «чтение» сужает унаследованную «изменение»: выше своей строки не прыгнешь
    w = _client(SUPPORT).get("/api/rights/check?subject=u1&kind=user&res_kind=system&res_id=1c&action=write").json()
    assert w["allow"] is False and w["code"] == "no_grant"
    assert _client(SUPPORT).get("/api/rights/check?subject=u1&kind=user&res_kind=system&res_id=crm&action=read").json()["code"] == "no_grant"
    assert _client(SUPPORT).get("/api/rights/check?subject=x1&kind=user&res_kind=system&res_id=1c&action=read").json()["allow"] is False
    assert _client(ANALYST).get("/api/rights/check?subject=x1&kind=user&res_kind=system&res_id=1c").status_code == 403
    assert _client(ANALYST).get("/api/rights/check?subject=u1&kind=user&res_kind=system&res_id=1c").status_code == 200
    audit = _client(SUPPORT).get("/api/rights/audit?subject=u1").json()
    assert [a["action"] for a in audit] == ["grant"] and audit[0]["actor_sub"] == "adm"
    assert _client(ANALYST).get("/api/rights/audit").status_code == 403


# ── запись ────────────────────────────────────────────────────────────────────────────────────

def test_пакет_строк_срок_основание_ревизия(env):
    _ceiling()
    c = _client(ADMIN)
    assert _code(c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "role:manager", "st": "on", "till": 30}]})) == "basis_required"
    assert _code(c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "role:manager", "st": "on"}], "basis": "приказ"})) == "term_required"
    assert _code(c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "nope:x", "st": "on", "till": 7}], "basis": "п"})) == "bad_request"
    r = c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "role:manager", "st": "on", "till": 30}],
                                                     "basis": "приказ 7"}, headers={"If-Match": "0"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "revision_conflict"
    r = c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "role:manager", "st": "on", "till": 30}],
                                                     "basis": "приказ 7"}, headers={"If-Match": str(store._MEM["default"]["revision"])})
    assert r.status_code == 200 and r.json()["notes"] == ["выдано: manager"]
    g = run(store.list_grants(subject_kind="user", subject_id="u1"))
    assert len(g) == 1 and g[0]["till"] == (date.today() + timedelta(days=30)).isoformat() and g[0]["basis"] == "приказ 7"
    card = r.json()["card"]
    assert _row(card, "role:manager")["st"] == "on" and card["head"]["level"] == "manager"
    assert card["revision"] == r.json()["revision"]
    assert c.put("/api/rights/subjects/user/u1", json={"rows": []}).status_code == 200
    assert _client(ADMIN).get("/api/rights/subjects/user/u1").json()["head"]["level"] == "manager"


def test_выше_потолка_лимит_ролей_и_замок_через_заявку(env):
    _ceiling()
    c = _client(ADMIN)
    put = lambda rows: c.put("/api/rights/subjects/user/u1", json={"rows": rows, "basis": "решение"})
    assert _code(put([{"id": "role:support", "st": "on", "till": 7}])) == "exceeds_ceiling"
    assert _code(put([{"id": "role:admin", "st": "on", "till": 7}])) == "exceeds_ceiling"
    assert put([{"id": "role:auditor", "st": "on", "till": 7}, {"id": "role:viewer", "st": "on", "till": 7}]).status_code == 200
    assert _code(put([{"id": "role:redteam", "st": "on", "till": 7}])) == "limit_reached"
    assert put([{"id": "role:redteam", "st": "on", "till": 7, "dept": "finance"}]).status_code == 200
    card = c.get("/api/rights/subjects/user/u1").json()
    assert _row(card, "role:redteam")["dept"] == "finance" and set(card["head"]["depts"]) == {"audit", "finance"}
    assert put([{"id": "role:viewer", "st": "off"}]).status_code == 200
    assert _row(c.get("/api/rights/subjects/user/u1").json(), "role:viewer")["st"] == "off"


def test_менеджер_сужает_своего_агента_не_выше_потолка(env):
    _ceiling(resource_kind="system", resource_id="1c", action="write")
    m = _client(MANAGER)
    assert _code(m.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "system:1c", "st": "on", "till": 7}], "basis": "п"})) == "forbidden"
    assert m.put("/api/rights/subjects/agent/ag2", json={"rows": [{"id": "system:1c", "st": "on", "till": 7}], "basis": "п"}).status_code == 403
    assert _code(m.put("/api/rights/subjects/agent/ag1", json={"rows": [{"id": "role:manager", "st": "on", "till": 7}], "basis": "п"})) == "forbidden"
    assert _code(m.put("/api/rights/subjects/agent/ag1", json={"rows": [{"id": "system:crm", "st": "on", "till": 7}], "basis": "п"})) == "forbidden"
    assert _code(m.put("/api/rights/subjects/agent/ag1", json={"rows": [{"id": "system:1c", "st": "on", "op": "confirm", "till": 7}], "basis": "п"})) == "forbidden"
    r = m.put("/api/rights/subjects/agent/ag1", json={"rows": [{"id": "system:1c", "st": "on", "op": "read", "till": 7}], "basis": "сужаю"})
    assert r.status_code == 200 and _row(r.json()["card"], "system:1c")["st"] == "on"
    g = run(store.list_grants(subject_kind="agent", subject_id="ag1"))[0]
    assert g["action"] == "read" and g["granted_by"] == "m1"
    assert _client(ANALYST).put("/api/rights/subjects/agent/ag1", json={"rows": [{"id": "system:1c", "st": "on", "till": 7}], "basis": "п"}).status_code == 403


def test_сузить_модели_наследующей_строки_без_срока_и_основания(env):
    """D1 (мокап «Права агента», m2): пересечение со списком выше ничего не выдаёт — без срока и без основания;
    выдача (весь список, любая другая строка «вкл») как раньше — основание и срок обязательны."""
    _ceiling()
    for kind, sid, act, sc in (("org", "", "allow", {}), ("dept", "audit", "narrow", {"list": ["a", "b", "c"]})):   # потолок: org → отдел
        run(store.add_grant(subject_kind=kind, subject_id=sid, resource_kind="models", resource_id="", action=act,
                            scope=sc, source="migration", granted_by="migration"))
    c, m = _client(ADMIN), _client(MANAGER)
    assert _row(c.get("/api/rights/subjects/agent/ag1").json(), "models:")["st"] == "inh"
    r = c.put("/api/rights/subjects/agent/ag1", json={"rows": [{"id": "models:", "st": "on", "seg": ["a", "b"]}]})
    assert r.status_code == 200 and r.json()["notes"] == ["сужено: Модели"]
    g = run(store.list_grants(subject_kind="agent", subject_id="ag1"))[0]
    assert (g["action"], g["scope"], g["till"], g["never"], g["basis"]) == ("narrow", {"list": ["a", "b"]}, None, True, "сужение: пересечение со списком выше")
    row = _row(r.json()["card"], "models:")
    assert (row["st"], row["seg"], row["never"], row["till"]) == ("on", ["a", "b"], True, None)
    assert _code(c.put("/api/rights/subjects/agent/ag1", json={"rows": [{"id": "models:", "st": "on", "seg": ["a", "b", "c"]}]})) == "basis_required"
    r = m.put("/api/rights/subjects/agent/ag1", json={"rows": [{"id": "models:", "st": "on", "seg": ["b"]}]})
    assert r.status_code == 200, r.text
    assert run(store.list_grants(subject_kind="agent", subject_id="ag1"))[0]["scope"] == {"list": ["b"]}   # изменено, не выдано
    assert m.put("/api/rights/subjects/agent/ag2", json={"rows": [{"id": "models:", "st": "on", "seg": ["b"]}]}).status_code == 403


def test_строка_выключить_отзывает_свою_и_запрещает_унаследованную(env):
    _ceiling(resource_kind="system", resource_id="1c", action="write")
    _ceiling(resource_kind="system", resource_id="crm", action="read")
    c = _client(ADMIN)
    check = lambda res: c.get(f"/api/rights/check?subject=u1&kind=user&res_kind=system&res_id={res}&action=read").json()
    _grant(action="write")
    assert c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "system:1c", "st": "off"}], "basis": "конец проекта"}).status_code == 200
    assert run(store.list_grants(subject_kind="user", subject_id="u1", resource_kind="system"))[0]["state"] == "revoked"
    assert check("1c")["allow"] is True  # своя строка снята — осталось наследование
    assert c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "system:crm", "st": "off", "till": 7}], "basis": "конец"}).status_code == 200
    assert check("crm")["allow"] is False and check("crm")["code"] == "denied"
    # повторное «выключить» уже запрещённого — отзыв своей строки-запрета, срок не нужен
    assert c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "system:crm", "st": "off"}], "basis": "конец"}).json()["notes"] == ["отозвано: CRM"]
    assert check("crm")["allow"] is True
    # выключить то, чего нет ни своей строкой, ни в наследстве — пусто
    assert c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "tool:mirau", "st": "off"}], "basis": "нет строки"}).json()["notes"] == []


def test_заявка_подать_решить_отказать_отменить(env):
    _ceiling(resource_kind="system", resource_id="crm", action="write")
    u, a = _client(ANALYST), _client(ADMIN)
    req = {"subject_kind": "user", "subject_id": "u1", "res_kind": "system", "res_id": "crm", "action": "write", "basis": "проект"}
    assert _code(u.post("/api/rights/requests", json={**req, "subject_id": "m1"})) == "forbidden"
    assert _code(u.post("/api/rights/requests", json={**req, "basis": ""})) == "basis_required"
    assert _code(u.post("/api/rights/requests", json={**req, "res_kind": "wing"})) == "bad_request"
    r1 = u.post("/api/rights/requests", json=req).json()
    assert r1["state"] == "open" and r1["requested_by"] == "u1"
    assert len(u.get("/api/rights/requests?mine=1").json()) == 1
    assert _client(MANAGER).get("/api/rights/requests").status_code == 403
    assert len(a.get("/api/rights/requests").json()) == 1
    assert len(a.get("/api/rights/subjects/user/u1").json()["requests"]) == 1
    assert _code(a.post(f"/api/rights/requests/{r1['id']}/decide", json={"deny": {}})) == "basis_required"
    assert a.post(f"/api/rights/requests/{r1['id']}/decide", json={"deny": {"reason": "рано"}}).json()["state"] == "denied"
    assert a.post(f"/api/rights/requests/{r1['id']}/decide", json={"deny": {"reason": "ещё"}}).status_code == 409
    assert _client(MANAGER).post(f"/api/rights/requests/{r1['id']}/cancel").status_code == 403
    assert u.post(f"/api/rights/requests/{r1['id']}/cancel").status_code == 409
    r2 = u.post("/api/rights/requests", json=req).json()
    assert u.post(f"/api/rights/requests/{r2['id']}/cancel").json()["state"] == "cancelled"
    r3 = u.post("/api/rights/requests", json=req).json()
    assert _code(a.post(f"/api/rights/requests/{r3['id']}/decide", json={"grant": {"term": 7}})) == "basis_required"
    assert _client(MANAGER).post(f"/api/rights/requests/{r3['id']}/decide", json={"grant": {"term": 7, "basis": "ок"}}).status_code == 403
    done = a.post(f"/api/rights/requests/{r3['id']}/decide", json={"grant": {"term": 7, "basis": "согласовано"}}).json()
    g = run(store.list_grants(subject_kind="user", subject_id="u1", state="active"))[0]
    assert done["state"] == "granted" and done["grant_id"] == g["id"]
    assert g["source"] == "request" and g["request_id"] == r3["id"] and g["action"] == "write" and g["basis"] == "согласовано"
    assert _client(SUPPORT).get("/api/rights/check?subject=u1&kind=user&res_kind=system&res_id=crm&action=write").json()["allow"] is True
    own = _client(MANAGER).post("/api/rights/requests", json={"subject_kind": "agent", "subject_id": "ag1", "res_kind": "system",
                                                              "res_id": "crm", "action": "write", "basis": "нужно"})
    assert own.status_code == 200
    assert _client(MANAGER).post("/api/rights/requests", json={"subject_kind": "agent", "subject_id": "ag2", "res_kind": "system",
                                                               "res_id": "crm", "action": "write", "basis": "нет"}).status_code == 403


def test_отозвать_всё_сессии_и_одну_строку(env):
    g1, g2 = _grant(), _grant(resource_kind="llm_key", resource_id="vk-1", action="allow", scope={"limit": 10})
    c, m = _client(ADMIN), _client(MANAGER)
    assert _code(c.post("/api/rights/subjects/user/u1/revoke-all", json={"reason": " "})) == "basis_required"
    assert m.post("/api/rights/subjects/user/u1/revoke-all", json={"reason": "уволен"}).status_code == 403
    u = _client(ANALYST)
    u.post("/api/rights/requests", json={"subject_kind": "user", "subject_id": "u1", "res_kind": "system", "res_id": "crm", "action": "read", "basis": "п"})
    r = c.post("/api/rights/subjects/user/u1/revoke-all", json={"reason": "уволен"})
    assert r.json()["revoked"] == 2 and r.json()["sessions_closed"] is True
    assert all(g["state"] == "revoked" for g in run(store.list_grants(subject_kind="user", subject_id="u1")))
    assert run(store.list_requests(subject_kind="user", subject_id="u1"))[0]["state"] == "cancelled"
    assert run(store.epoch_of(kind="user", subject_id="u1")) is not None
    assert ("POST", "/admin/realms/abop/users/u1/logout") in env
    assert run(store.list_audit())[0]["action"] == "revoke_all"
    assert _client(MANAGER).post("/api/rights/subjects/user/u1/sessions").status_code == 403
    assert c.post("/api/rights/subjects/user/u1/sessions").json() == {"ok": True, "sessions_closed": True}
    g3 = _grant()
    assert _code(c.post(f"/api/rights/grants/{g3['id']}/revoke", json={"reason": ""})) == "basis_required"
    assert c.post(f"/api/rights/grants/{g3['id']}/revoke", json={"reason": "ошибка"}).json()["state"] == "revoked"
    assert c.post(f"/api/rights/grants/{g3['id']}/revoke", json={"reason": "ещё"}).status_code == 404


def test_выдать_напрямую_и_сузить_не_трогая_срок(env):
    _grant()
    c = _client(ADMIN)
    assert _code(c.post("/api/rights/grants", json={"subject_kind": "user", "subject_id": "u1", "res_kind": "system", "res_id": "crm", "term": 7})) == "basis_required"
    assert _client(MANAGER).post("/api/rights/grants", json={"subject_kind": "user", "subject_id": "u1", "res_kind": "system", "res_id": "crm", "term": 7, "basis": "п"}).status_code == 403
    g = c.post("/api/rights/grants", json={"subject_kind": "user", "subject_id": "u1", "res_kind": "models", "res_id": "",
                                           "action": "narrow", "term": "2027-01-15", "basis": "п", "scope": {"list": ["a"]}}).json()
    assert g["till"] == "2027-01-15" and g["action"] == "narrow"
    assert c.post("/api/rights/grants", json={"subject_kind": "user", "subject_id": "нет", "res_kind": "system", "res_id": "crm", "term": 7, "basis": "п"}).status_code == 404
    first = run(store.list_grants(subject_kind="user", subject_id="u1", resource_kind="system"))[0]
    new = c.patch(f"/api/rights/grants/{first['id']}", json={"action": "narrow", "scope": {"list": []}, "basis": "сужаю"}).json()
    assert new["action"] == "narrow" and new["till"] == first["till"]
    assert _client(SUPPORT).get("/api/rights/check?subject=u1&kind=user&res_kind=system&res_id=1c&action=read").json()["allow"] is False
    assert c.patch("/api/rights/grants/grant-нет", json={"action": "read"}).status_code == 404
    assert _client(MANAGER).patch(f"/api/rights/grants/{first['id']}", json={"action": "read"}).status_code == 403


def test_потолок_отдела(env):
    c = _client(ADMIN)
    assert _client(SUPPORT).put("/api/rights/departments/audit/ceiling", json={"rows": []}).status_code == 403
    assert c.put("/api/rights/departments/nope/ceiling", json={"rows": []}).status_code == 404
    assert _code(c.put("/api/rights/departments/audit/ceiling", json={"rows": [{"id": "role:support", "st": "on", "till": "never"}]})) == "basis_required"
    r = c.put("/api/rights/departments/audit/ceiling", json={"rows": [{"id": "role:support", "st": "on", "till": "never"},
                                                                      {"id": "system:1c", "st": "on", "op": "write", "till": "never"}],
                                                             "basis": "решение по отделу"})
    assert r.json()["ok"] is True and r.json()["notes"] == ["в потолок: support", "в потолок: 1С"]
    d = c.get("/api/rights/departments/audit").json()
    assert d["ceiling"] == "support" and {x["id"] for x in d["rows"]} == {"system:1c", "role:support"}
    assert [p["id"] for p in d["people"]] == ["u1", "m1"] and [a["id"] for a in d["agents"]] == ["ag1"]
    # вкладка «Настроить»: лестница без admin, весь каталог строками «в потолке / не в потолке» по своим разделам
    # (инструменты · системы · подключения · клиенты — слово владельца 19.12), сам отдел в «Доступ» не входит
    assert d["levels"] == ["analyst", "manager", "support"]
    secs = {s["id"]: s for s in d["secs"]}
    assert list(secs) == ["tools", "systems", "links", "clients", "models", "who"] and [r["res"] for r in secs["who"]["rows"]] == ["finance"]
    row = next(r for r in secs["systems"]["rows"] if r["id"] == "system:1c")
    assert row["st"] == "on" and row["op"] == "write" and row["never"] is True
    assert all(r["st"] == "off" and not r["lock"] and not r["why"] for r in secs["systems"]["rows"] if r["id"] != "system:1c")
    assert [r["id"] for r in secs["tools"]["rows"]] == ["tool:mirau"] and [r["id"] for r in secs["clients"]["rows"]] == ["mcp_client:mcp-luda"]
    assert [r["id"] for r in secs["links"]["rows"]] == ["channel:telegram", "llm_key:k1"]   # черновик реестра — не ресурс
    assert d["live"] == {"systems": 2, "servers": 1, "tools": 2, "keys": [1, 0], "channels": {"telegram": 1}, "clients": [1, 0], "workspaces": 0}
    assert c.put("/api/rights/departments/audit/ceiling", json={"rows": [{"id": "role:manager", "st": "on", "till": "never"}], "basis": "ниже"}).status_code == 200
    assert c.get("/api/rights/departments/audit").json()["ceiling"] == "manager"
    assert c.put("/api/rights/departments/audit/ceiling", json={"rows": [{"id": "system:1c", "st": "off"}], "basis": "снято"}).json()["notes"] == ["снято: 1С"]
    assert [x["id"] for x in c.get("/api/rights/departments/audit").json()["rows"]] == ["role:manager"]
    assert _code(c.put("/api/rights/departments/audit/ceiling", json={"rows": [{"id": "role:redteam", "st": "on", "till": "never"}], "basis": "п"})) == "bad_request"
    lst = c.get("/api/rights/subjects?kind=dept").json()["items"]
    assert next(x for x in lst if x["id"] == "audit")["ceiling"] == "manager"


def test_каталог(env):
    cat = _client(SUPPORT).get("/api/rights/catalog").json()["items"]
    kinds = {c["kind"] for c in cat}
    assert {"role", "dept", "system", "tool", "llm_key", "channel", "mcp_client", "models"} <= kinds
    assert "agent" not in kinds, "агент — субъект прав, а не ресурс: в каталоге выдачи его быть не должно"
    assert [c["id"] for c in cat if c["kind"] == "tool"] == ["mirau"], "черновик сервера — не ресурс"
    tool = next(c for c in cat if c["kind"] == "tool")
    assert tool["live"] == {"on": True, "txt": "утверждён · 2 инструмента"}
    assert next(c for c in cat if c["kind"] == "system" and c["id"] == "crm")["live"]["txt"] == "rest · всем"
    assert {c["id"] for c in cat if c["kind"] == "role"} >= {"analyst", "manager", "support", "admin", "auditor", "redteam"}
    assert [c["id"] for c in _client(SUPPORT).get("/api/rights/catalog?kind=dept").json()["items"]] == ["audit", "finance"]
    assert _client(ANALYST).get("/api/rights/catalog").status_code == 403


def test_настроить_живой_опрос_и_без_агентов(env, monkeypatch):
    # при открытии шторки сервер спрашивает реестры, что есть и что подключено; строка-«агент» в потолке
    # (историческая) карточку не роняет и в разделы не попадает
    _ceiling(resource_kind="agent", resource_id="ag1")
    d = _client(ADMIN).get("/api/rights/departments/audit").json()
    assert all(r.get("kind") != "agent" for s in d["secs"] for r in s["rows"])
    card = _client(ADMIN).get("/api/rights/subjects/agent/ag1").json()
    assert [s["id"] for s in card["secs"]] == [s[0] for s in routes.SECS]
    assert card["live"]["servers"] == 1 and card["live"]["keys"] == [1, 0] and card["live"]["channels"] == {"telegram": 1}
    assert all(r.get("kind") != "agent" for s in card["secs"] for r in s["rows"])
    # клиенты MCP — только mcp-*: посторонний клиент realm в каталог не попадает
    assert [c["id"] for c in _client(SUPPORT).get("/api/rights/catalog?kind=mcp_client").json()["items"]] == ["mcp-luda"]
    # одно короткое имя у двух систем («клиент реестра») — различаются полной заметкой
    monkeypatch.setattr(routes.systems_store, "all", lambda: _a([
        {"id": "c1", "note": "клиент реестра: Жигулёва А. → остатки"}, {"id": "c2", "note": "клиент реестра: МАЙ ДЕНТАЛ → остатки"}]))
    names = [c["name"] for c in _client(SUPPORT).get("/api/rights/catalog?kind=system").json()["items"]]
    assert names == ["клиент реестра: Жигулёва А. → остатки", "клиент реестра: МАЙ ДЕНТАЛ → остатки"]


def test_разделы_настроить_по_видам():
    # слово владельца 19.12: инструменты, системы, подключения, клиенты — каждый своим разделом; агентов здесь нет
    assert [s[0] for s in routes.SECS] == ["inh", "tools", "systems", "links", "clients", "models", "extra", "who"]
    assert {"Инструменты", "Системы", "Подключения", "Клиенты"} <= {s[1] for s in routes.SECS}
    assert "agent" not in {k for v in routes.SEC_KINDS.values() for k in v} and routes.HIDDEN_KINDS == ("agent",)
    assert routes._коротко("Трекер задач (аналог Jira) → issue. Хедер. /issues.json") == "Трекер задач (аналог Jira)"
    # правило имени: самый ранний разделитель, ≥ 3 знаков, скобки сбалансированы (прода 19.12: «Canonical store /
    # агенты / контрак», «1С:…», «No-code БД (как база 1С: …)», «Почта → …»)
    assert routes._коротко("Canonical store / агенты / контракты / прогоны (persist)") == "Canonical store"
    assert routes._коротко("1С:Бухгалтерия (снимок, учебная)") == "1С:Бухгалтерия (снимок, учебная)"
    assert routes._коротко("No-code БД/таблицы (как база 1С: invoices/payments/vendors)") == "No-code БД/таблицы (как база 1С: invoices/payments/vendors)"
    assert routes._коротко("Почта → email. /api/v1/messages (без auth). SMTP :1025") == "Почта"
    assert routes._коротко("ERP Dolibarr 24: счета, платежи, контрагенты") == "ERP Dolibarr 24"
    assert (routes._n(1, "инструмент", "инструмента", "инструментов"), routes._n(2, "инструмент", "инструмента", "инструментов"),
            routes._n(11, "инструмент", "инструмента", "инструментов")) == ("1 инструмент", "2 инструмента", "11 инструментов")


# ── шаг 2 плана прав: реестр отдела — руководитель, статус, кадровый ключ ──────────────────────

def _registry(monkeypatch, **fields) -> list:
    """Отделы фикстуры с полями реестра (`fields`: fid → {head_sub, status, hr_key}); запись реестра —
    в журнал [(fid, {поля})], который и возвращается."""
    depts = [{**d, "head_sub": None, "status": "active", "hr_key": None, **fields.get(d["id"], {})} for d in DEPTS]
    monkeypatch.setattr(subjects, "departments", lambda: _a([dict(d) for d in depts]))
    saved: list = []

    async def _set(fid, **f):
        saved.append((fid, f))
        return next((d for d in depts if d["id"] == fid), None)
    monkeypatch.setattr(subjects, "set_registry", _set)
    return saved


def _audit(action: str) -> dict:
    return next(a for a in run(store.list_audit()) if a["action"] == action)


def test_карточка_отдела_несёт_реестр(env, monkeypatch):
    _registry(monkeypatch, audit={"head_sub": "m1", "hr_key": "Аудит"}, finance={"head_sub": "ghost", "status": "archived"})
    d = _client(SUPPORT).get("/api/rights/departments/audit").json()
    assert d["head"] == {"id": "m1", "name": "Менеджер", "username": "m1", "email": None, "level": "manager", "enabled": True}
    assert (d["head_sub"], d["status"], d["hr_key"]) == ("m1", "active", "Аудит")
    # руководитель не найден в realm — head пустой, sub на месте: карточка не рассыпается
    f = _client(SUPPORT).get("/api/rights/departments/finance").json()
    assert f["head"] is None and f["head_sub"] == "ghost" and f["status"] == "archived"
    rows = _client(SUPPORT).get("/api/rights/subjects?kind=dept").json()["items"]
    assert [(r["id"], r["head"], r["status"]) for r in rows] == [("audit", "Менеджер", "active"), ("finance", "не найден", "archived")]
    assert _client(MANAGER).get("/api/rights/me").json()["head_of"] == ["audit"]
    assert _client(ANALYST).get("/api/rights/me").json()["head_of"] == []


def test_patch_реестр_отдела_только_admin(env, monkeypatch):
    saved = _registry(monkeypatch)
    c = _client(ADMIN)
    assert _client(SUPPORT).patch("/api/rights/departments/audit", json={"status": "archived"}).status_code == 403
    assert c.patch("/api/rights/departments/nope", json={"status": "archived"}).status_code == 404
    rev = str(run(store.revision()))
    r = c.patch("/api/rights/departments/audit", json={"head_sub": "m1", "hr_key": "Аудит", "basis": "приказ 7"},
                headers={"If-Match": rev})
    assert r.status_code == 200 and r.json()["changed"] == ["head_sub", "hr_key"] and r.json()["status"] == "active"
    assert saved == [("audit", {"head_sub": "m1", "hr_key": "Аудит"})]
    a = _audit("dept_edit")
    assert (a["subject_kind"], a["subject_id"], a["actor_sub"], a["reason"]) == ("dept", "audit", "adm", "приказ 7")
    assert (a["before"], a["after"]) == ({"head_sub": None, "status": "active", "hr_key": None},
                                         {"head_sub": "m1", "status": "active", "hr_key": "Аудит"})
    # ничего не передано из полей — ни записи, ни журнала; устаревшая ревизия — 409
    assert c.patch("/api/rights/departments/audit", json={"basis": "п"}).json()["changed"] == []
    assert _code(c.patch("/api/rights/departments/audit", json={"status": "archived"}, headers={"If-Match": "1"})) == "revision_conflict"
    assert len([x for x in run(store.list_audit()) if x["action"] == "dept_edit"]) == 1
    # валидация: неизвестный и выключенный руководитель, статус, чужой кадр. ключ; null очищает
    assert _code(c.patch("/api/rights/departments/audit", json={"head_sub": "nobody"})) == "not_found"
    assert _code(c.patch("/api/rights/departments/audit", json={"head_sub": "x1"})) == "bad_request"
    assert _code(c.patch("/api/rights/departments/audit", json={"status": "closed"})) == "bad_request"
    assert _code(c.patch("/api/rights/departments/audit", json={"status": None})) == "bad_request"
    assert _code(c.patch("/api/rights/departments/audit", json={"hr_key": 7})) == "bad_request"
    _registry(monkeypatch, finance={"hr_key": "Финансы"})
    assert _code(c.patch("/api/rights/departments/audit", json={"hr_key": "Финансы"})) == "hr_key_taken"
    assert saved == [("audit", {"head_sub": "m1", "hr_key": "Аудит"})]
    # null очищает: меняются только переданные поля, и пишутся только изменившиеся
    saved2 = _registry(monkeypatch, finance={"head_sub": "x1", "hr_key": "Финансы"})
    r = c.patch("/api/rights/departments/finance", json={"head_sub": None, "hr_key": "  "})
    assert r.json()["changed"] == ["head_sub", "hr_key"] and saved2 == [("finance", {"head_sub": None, "hr_key": None})]


def test_отдел_в_архиве(env, monkeypatch):
    _registry(monkeypatch, finance={"status": "archived"})
    c = _client(ADMIN)
    rev = str(run(store.revision()))
    assert _code(c.put("/api/rights/departments/finance/ceiling", json={"rows": []})) == "dept_archived"
    # новые строки через архив — не заводятся: прямая выдача, строка субъекта, заявка, решение
    grant = {"subject_kind": "user", "subject_id": "u1", "res_kind": "dept", "res_id": "finance", "action": "read",
             "term": "never", "basis": "п"}
    assert _code(c.post("/api/rights/grants", json=grant)) == "dept_archived"
    assert _code(c.post("/api/rights/grants", json={**grant, "subject_kind": "dept", "subject_id": "finance",
                                                    "res_kind": "system", "res_id": "1c"})) == "dept_archived"
    assert _code(c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "dept:finance", "st": "on", "till": "never"}],
                                                            "basis": "п"}, headers={"If-Match": rev})) == "dept_archived"
    assert _code(c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "role:viewer", "st": "on", "dept": "finance",
                                                                      "till": "never"}], "basis": "п"},
                      headers={"If-Match": rev})) == "dept_archived"
    req = {"subject_kind": "user", "subject_id": "u1", "res_kind": "dept", "res_id": "finance", "action": "read", "basis": "п"}
    assert _code(_client(ANALYST).post("/api/rights/requests", json=req)) == "dept_archived"
    assert not run(store.list_grants(subject_id="u1", resource_kind="dept"))
    # заявка, поданная до архива: выдать по ней нельзя (422), отказать — можно
    _registry(monkeypatch)
    rid = _client(ANALYST).post("/api/rights/requests", json=req).json()["id"]
    _registry(monkeypatch, finance={"status": "archived"})
    assert _code(c.post(f"/api/rights/requests/{rid}/decide", json={"grant": {"term": "never", "basis": "п"}})) == "dept_archived"
    assert c.post(f"/api/rights/requests/{rid}/decide", json={"deny": {"reason": "отдел закрыт"}}).json()["state"] == "denied"
    # действующий отдел принимает как раньше
    _registry(monkeypatch)
    assert c.post("/api/rights/grants", json=grant).json()["resource_id"] == "finance"


def test_письмо_руководителю_о_потолке(env, monkeypatch):
    sent: list = []

    async def _отправить(кому, тема, тело):
        sent.append((кому, тема, тело))
        return True, ""
    monkeypatch.setattr(routes.mail, "отправить", _отправить)
    row = {"id": "system:1c", "st": "on", "op": "read", "till": "2027-12-31"}
    c = _client(ADMIN)
    # руководителя нет — письма нет; пустой пакет — письма нет
    _registry(monkeypatch)
    assert c.put("/api/rights/departments/audit/ceiling", json={"rows": [], "basis": "п"}).json()["mailed"] is False
    c.put("/api/rights/departments/audit/ceiling", json={"rows": [row], "basis": "приказ"}).json()["mailed"] is False
    assert sent == []
    # руководитель без почты — письма нет
    _registry(monkeypatch, audit={"head_sub": "m1"})
    assert c.put("/api/rights/departments/audit/ceiling", json={"rows": [row], "basis": "приказ"}).json()["mailed"] is False
    assert sent == []
    # решение владельца 18.12 (№3–4): руководителю — письмо об изменении потолка
    _registry(monkeypatch, audit={"head_sub": "u1"})
    r = c.put("/api/rights/departments/audit/ceiling", json={"rows": [row], "basis": "приказ"})
    assert r.json()["mailed"] is True and len(sent) == 1
    assert sent[0][0] == "u1@x" and "Аудит" in sent[0][1] and "admin" in sent[0][2] and "1С" in sent[0][2]

"""Гейты прав и тень (шаг 1 плана, docs/ACCESS_RIGHTS_IMPL_PLAN.md §4): стор и app_config в памяти
без Postgres, резолвер настоящий. Гейты deps (`require_level`, `can_see_family`) — через эффект,
посчитанный `prepare(u)` в задаче запроса; ручки `/api/rights/gates` — через TestClient."""

import asyncio
import time
import types
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from server import access, admin_store, config, deps
from server.deps import user
from server.rights import gates, routes, store

ADMIN = {"sub": "adm", "name": "admin", "roles": ["admin"], "level": "admin", "department": "*"}
SUPPORT = {"sub": "sup", "name": "support", "roles": ["support"], "level": "support", "department": "*"}
MANAGER = {"sub": "m1", "name": "manager", "roles": ["manager"], "level": "manager", "department": "audit"}
ANALYST = {"sub": "u1", "name": "analyst", "roles": ["analyst"], "level": "analyst", "department": "audit"}
NO_DEPT = {"sub": "u2", "name": "без отдела", "roles": ["analyst"], "level": "analyst", "department": "*"}

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


async def _settle():
    """Дождаться записей, пущенных гейтами не дожидаясь: asyncio.run отменит их при выходе."""
    while gates._tasks:
        await asyncio.gather(*list(gates._tasks), return_exceptions=True)


def _pg_dsn(request, value):
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", value)
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))


@pytest.fixture
def env(request):
    _pg_dsn(request, "")
    admin_store._MEM.clear()
    store._MEM.clear()
    store.clear_cache()
    gates.reset_cache()
    gates._tasks.clear()


async def _modes(**raw):
    """{гейт: режим} → app_config в виде, в котором его пишет set_mode."""
    value = {name: mode if isinstance(mode, dict) else {"mode": mode, "since": NOW.isoformat(), "by": "adm"}
             for name, mode in raw.items()}
    await admin_store.save(gates.KEY, value, editor="adm")
    gates.reset_cache()
    return await gates.modes()


def _rows(gate=""):
    return run(store.shadow_rows("default", gate=gate))


def _wait(gate=""):
    for _ in range(60):
        rows = _rows(gate)
        if rows:
            return rows
        time.sleep(0.05)
    return _rows(gate)


def _client(current: dict) -> TestClient:
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[user] = lambda: current
    return TestClient(app)


def _code(r):
    return (r.json().get("detail") or {}).get("code")


def _refused(minimum_user: dict, minimum: str) -> Exception:
    with pytest.raises(Exception) as отказ:
        deps.require_level(minimum_user, minimum)
    return отказ.value


# ── режимы и точка гейта ─────────────────────────────────────────────────────────────────────

def test_без_режимов_гейты_живут_legacy_и_ничего_не_считают(env):
    assert run(gates.modes()) == {name: "off" for name in gates.GATES} and len(gates.GATES) == 11
    assert deps.can_see_family(NO_DEPT, "finance") is True          # старое: «нет отдела → все»
    assert deps.уровень_не_ниже(ANALYST, "manager") is False
    отказ = _refused(ANALYST, "manager")
    assert getattr(отказ, "status_code", None) == 403 and "гейт" not in str(отказ.detail)
    assert run(gates.prepare(NO_DEPT)) == NO_DEPT and gates.effect() is None   # все off — эффект не считают
    assert deps.can_see_family(NO_DEPT, "finance") is True and _rows() == []


def test_тень_считает_но_наружу_отдаёт_старое_и_пишет_только_расхождение(env):
    async def go():
        await _modes(dept="shadow")
        await gates.prepare(NO_DEPT)
        assert gates.effect().depts == []
        assert deps.can_see_family(NO_DEPT, "finance") is True
        assert deps.can_see_family(NO_DEPT, "finance") is True       # дубль за 10 минут — одна строка
        await gates.prepare(ANALYST)                                 # совпавшие вердикты — строк нет
        assert deps.can_see_family(ANALYST, "audit") is True
        assert deps.can_see_family(ANALYST, "finance") is False
        assert access.can_reach_family("audit", "audit") is True and access.can_reach_family("audit", "erp") is False
        await _settle()
    run(go())
    assert [(r["tenant"], r["gate"], r["subject_kind"], r["subject_id"], r["dept_id"], r["resource_kind"],
             r["resource_id"], r["action"], r["legacy"], r["verdict"], r["code"]) for r in _rows("dept")] == [
        ("default", "dept", "user", "u2", None, "dept", "finance", "read", True, False, "no_dept")]


def test_тень_пишется_и_на_машине_с_малым_monotonic(env, monkeypatch):
    """Грабля CI 19.12: свежеподнятый runner живёт меньше DEDUPE секунд, и дубль «ключа нет → 0» гасил
    всю тень (4 теста красные только на CI). Часы гейтов подменяем, системные не трогаем."""
    monkeypatch.setattr(gates, "time", types.SimpleNamespace(monotonic=lambda: 42.0))

    async def go():
        await _modes(dept="shadow")
        await gates.prepare(NO_DEPT)
        assert deps.can_see_family(NO_DEPT, "finance") is True
        assert deps.can_see_family(NO_DEPT, "finance") is True       # дубль за 10 минут — одна строка
        await _settle()
    run(go())
    assert [(r["subject_id"], r["code"]) for r in _rows("dept")] == [("u2", "no_dept")]


def test_enforce_меняет_вердикт_и_пишет_отказ_в_аудит(env):
    async def go():
        await _modes(dept="enforce", level="enforce")
        await gates.prepare(NO_DEPT)
        assert deps.can_see_family(NO_DEPT, "finance") is False      # fail-closed: без отдела — ничего
        await gates.prepare(ADMIN)
        assert deps.can_see_family(ADMIN, "finance") is True         # admin — суперпользователь
        await gates.prepare(ANALYST)
        assert deps.can_see_family(ANALYST, "audit") is True
        отказ = _refused(ANALYST, "manager")
        assert getattr(отказ, "status_code", None) == 403 and "гейт level: no_grant" in str(отказ.detail)
        await gates.prepare(MANAGER)
        assert deps.уровень_не_ниже(MANAGER, "manager") is True
        assert deps.уровень_не_ниже(MANAGER, "support") is False
        await _settle()
    run(go())
    assert _rows() == []                                              # enforce — не тень
    denials = {(a["gate"], a["subject_id"]): a for a in run(store.list_audit()) if a["action"] == "gate_deny"}
    assert set(denials) == {("dept", "u2"), ("level", "u1")}         # предикат с прежним отказом — не событие
    assert denials["dept", "u2"]["before"] == {"legacy": True}
    assert denials["dept", "u2"]["after"] == {"allow": False, "code": "no_dept"}
    assert denials["level", "u1"]["actor_sub"] == "u1" and denials["level", "u1"]["resource_id"] == "manager"


def test_enforce_уровень_берёт_выданную_роль_а_тень_показывает_разрыв(env):
    run(store.add_grant(subject_kind="user", subject_id="u1", resource_kind="role", resource_id="manager",
                        action="allow", source="admin", basis="приказ 1", granted_by="adm",
                        till=date.today() + timedelta(days=30)))

    async def go(mode):
        await _modes(level=mode)
        await gates.prepare(ANALYST)
        assert deps.уровень_не_ниже(ANALYST, "manager") is (mode == "enforce")
        await _settle()
    run(go("shadow"))
    assert [(r["legacy"], r["verdict"], r["code"], r["resource_id"]) for r in _rows("level")] == [
        (False, True, "ok", "manager")]
    run(go("enforce"))
    assert len(_rows("level")) == 1                                   # enforce ничего в тень не пишет
    assert [a["action"] for a in run(store.list_audit()) if a["action"] == "gate_deny"] == []   # стало больше


def test_без_эффекта_запроса_гейт_живет_legacy_даже_в_enforce(env):
    run(_modes(level="enforce", dept="enforce", system="enforce"))   # воркер, CLI: prepare не звали
    assert deps.can_see_family(NO_DEPT, "finance") is True
    assert deps.уровень_не_ниже(ANALYST, "manager") is False
    assert access.can_reach_system("audit", {"id": "1c", "scope": []}) == (True, "публичная (scope пуст)")
    assert _rows() == [] and run(store.list_audit()) == []


def test_эффект_привязан_к_задаче_запроса_и_не_утекает_в_фон(env):
    async def go():
        await _modes(dept="enforce")
        await gates.prepare(NO_DEPT)
        seen = {}

        async def фон():                     # воркер/фоновая задача: контекст копируется, эффект — нет
            seen["eff"] = gates.effect()
            seen["see"] = deps.can_see_family(NO_DEPT, "finance")
        await asyncio.create_task(фон())
        assert seen == {"eff": None, "see": True}
        assert gates.effect() is not None and deps.can_see_family(NO_DEPT, "finance") is False
        await _settle()
    run(go())


def test_синхронная_ручка_за_промежуточным_слоем_видит_эффект_и_пишет_тень(env):
    run(_modes(dept="shadow"))
    app = FastAPI()

    class Слой(BaseHTTPMiddleware):         # приложение идёт дочерней задачей — эффект должен её пережить
        async def dispatch(self, request, call_next):
            return await call_next(request)

    app.add_middleware(Слой)

    async def me():
        return await gates.prepare(NO_DEPT)

    @app.get("/probe")
    def probe(u: dict = Depends(user)):     # sync → пула потоков: контекст скопирован, цикла своего нет
        return {"see": deps.can_see_family(NO_DEPT, "finance"), "eff": gates.effect() is not None}

    @app.get("/probe-async")
    async def probe_async(u: dict = Depends(user)):
        return {"see": deps.can_see_family(NO_DEPT, "finance"), "eff": gates.effect() is not None}

    app.dependency_overrides[user] = me
    with TestClient(app) as c:
        assert c.get("/probe").json() == {"see": True, "eff": True}
        assert c.get("/probe-async").json() == {"see": True, "eff": True}
        rows = _wait("dept")
    assert [(r["subject_id"], r["legacy"], r["verdict"], r["code"]) for r in rows] == [("u2", True, False, "no_dept")]


def test_гейт_систем_только_тень_и_только_при_расхождении(env):
    run(store.add_grant(subject_kind="dept", subject_id="audit", resource_kind="system", resource_id="1c",
                        action="allow", source="migration", granted_by="sweeper"))      # потолок отдела
    for sid in ("1c", "sap"):
        run(store.add_grant(subject_kind="user", subject_id="u1", resource_kind="system", resource_id=sid,
                            action="read", source="admin", basis=f"приказ {sid}", granted_by="adm",
                            till=date.today() + timedelta(days=30)))                    # sap — выше потолка

    async def go():
        await _modes(system="shadow")
        await gates.prepare(ANALYST)
        for sid in ("1c", "crm", "sap"):
            assert access.can_reach_system("audit", {"id": sid, "scope": []}) == (True, "публичная (scope пуст)")
        assert access.can_reach_system("audit", {"id": "erp", "scope": ["finance"]})[0] is False
        await _settle()
    run(go())
    # расхождения — только публичные системы без действующего права: старое «все», новое no_grant;
    # выданное выше потолка — ceiling. Выданное в пределах потолка и закрытая с обеих сторон совпали
    assert [(r["resource_id"], r["legacy"], r["verdict"], r["code"]) for r in _rows("system")] == [
        ("sap", True, False, "ceiling"), ("crm", True, False, "no_grant")]


# ── ручки ────────────────────────────────────────────────────────────────────────────────────

def test_режимы_читают_support_и_аналитик_не_читает(env):
    r = _client(SUPPORT).get("/api/rights/gates")
    assert r.status_code == 200
    body = r.json()
    assert [(g["name"], g["mode"], g["can_enforce"]) for g in body["gates"]] == [
        ("level", "off", False), ("dept", "off", False), ("system", "off", False),
        ("run_start", "off", False), ("run", "off", False), ("schedule", "off", False), ("mcp", "off", False),
        ("models", "off", False), ("registry", "off", False), ("workspace", "off", False), ("keys", "off", False)]
    assert body["recent"] == [] and body["pruned"] == 0
    assert body["gates"][0]["why"] == ["гейт ещё не был в тени: сначала shadow"]
    assert body["gates"][0]["since"] is None and body["gates"][0]["diverged_30"] == 0
    assert "до шага 4" in body["gates"][2]["why"][0]
    r = _client(ANALYST).get("/api/rights/gates")
    assert r.status_code == 403 and _code(r) == "forbidden"


def test_режим_меняет_только_admin_и_не_напрямую_в_enforce(env):
    c = _client(MANAGER)
    assert _code(c.post("/api/rights/gates/level", json={"mode": "shadow"})) == "forbidden"
    a = _client(ADMIN)
    assert _code(a.post("/api/rights/gates/nope", json={"mode": "shadow"})) == "unknown_gate"
    assert _code(a.post("/api/rights/gates/level", json={"mode": "loud"})) == "bad_mode"
    r = a.post("/api/rights/gates/level", json={"mode": "enforce"})
    assert r.status_code == 409 and _code(r) == "shadow_not_clean"
    assert run(gates.modes())["level"] == "off"
    r = a.post("/api/rights/gates/level", json={"mode": "shadow"})
    assert r.status_code == 200 and r.json()["gate"] == {"name": "level", "mode": "shadow", "was": "off",
                                                         "by": "adm", "since": r.json()["gate"]["since"]}
    again = a.post("/api/rights/gates/level", json={"mode": "shadow"})
    assert again.status_code == 200 and again.json()["gate"]["since"] == r.json()["gate"]["since"]  # тот же режим
    assert run(gates.modes())["level"] == "shadow"
    assert [(x["action"], x["gate"], x["before"], x["after"]) for x in run(store.list_audit())] == [
        ("gate_switch", "level", {"mode": "off"}, {"mode": "shadow"})]


def test_enforce_после_чистых_дней_тени_и_обратно_всегда(env):
    old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    run(_modes(dept={"mode": "shadow", "since": old, "by": "adm"}))
    a = _client(ADMIN)
    r = a.post("/api/rights/gates/dept", json={"mode": "enforce"})
    assert r.status_code == 200 and r.json()["gate"] == {"name": "dept", "mode": "enforce", "was": "shadow",
                                                         "by": "adm", "since": old}      # начало тени держится
    assert run(gates.modes())["dept"] == "enforce"
    back = a.post("/api/rights/gates/dept", json={"mode": "shadow"})                    # рубильник — всегда
    assert back.status_code == 200 and back.json()["gate"]["was"] == "enforce"
    r = a.post("/api/rights/gates/dept", json={"mode": "off"})
    assert r.status_code == 200 and "since" not in r.json()["gate"]
    assert "since" not in run(gates.raw_modes())["dept"]
    d = next(g for g in _client(SUPPORT).get("/api/rights/gates").json()["gates"] if g["name"] == "dept")
    assert d["mode"] == "off" and d["since"] is None and d["can_enforce"] is False
    assert [(x["before"], x["after"]) for x in run(store.list_audit()) if x["action"] == "gate_switch"] == [
        ({"mode": "shadow"}, {"mode": "off"}), ({"mode": "enforce"}, {"mode": "shadow"}),
        ({"mode": "shadow"}, {"mode": "enforce"})]


def test_гейт_систем_в_enforce_не_включить_до_шага_4(env):
    old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    run(_modes(system={"mode": "shadow", "since": old, "by": "adm"}))
    r = _client(ADMIN).post("/api/rights/gates/system", json={"mode": "enforce"})
    assert r.status_code == 409 and _code(r) == "shadow_not_clean" and "до шага 4" in r.json()["detail"]["why"][0]
    assert run(gates.modes())["system"] == "shadow"


def test_enforce_сразу_по_слову_владельца_только_с_force_и_с_пометкой(env):
    a = _client(ADMIN)
    assert _code(a.post("/api/rights/gates/level", json={"mode": "enforce", "force": "yes"})) == "shadow_not_clean"
    r = a.post("/api/rights/gates/level", json={"mode": "enforce", "force": True})
    assert r.status_code == 200 and r.json()["gate"]["forced"] is True
    assert run(gates.raw_modes())["level"]["forced"] is True and run(gates.modes())["level"] == "enforce"
    d = _client(ADMIN).post("/api/rights/gates/dept", json={"mode": "enforce", "force": True}).json()["gate"]
    assert d["was"] == "off" and d["forced"] is True
    s = _client(ADMIN).post("/api/rights/gates/system", json={"mode": "enforce", "force": True})
    assert s.status_code == 409 and "до шага 4" in s.json()["detail"]["why"][0]     # силой — тоже нет
    assert _code(_client(MANAGER).post("/api/rights/gates/dept", json={"mode": "shadow"})) == "forbidden"
    body = _client(SUPPORT).get("/api/rights/gates").json()
    assert [(g["name"], g["mode"], g["forced"]) for g in body["gates"]] == [
        ("level", "enforce", True), ("dept", "enforce", True), ("system", "off", False),
        ("run_start", "off", False), ("run", "off", False), ("schedule", "off", False), ("mcp", "off", False),
        ("models", "off", False), ("registry", "off", False), ("workspace", "off", False), ("keys", "off", False)]
    assert [(x["gate"], x["before"], x["after"], x["reason"]) for x in run(store.list_audit())] == [
        ("dept", {"mode": "off"}, {"mode": "enforce", "forced": True}, "сразу, без чистых дней тени — по слову владельца"),
        ("level", {"mode": "off"}, {"mode": "enforce", "forced": True}, "сразу, без чистых дней тени — по слову владельца")]


def test_расхождения_закрывают_дорогу_в_enforce_и_попадают_в_отчёт(env):
    old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    run(_modes(dept={"mode": "shadow", "since": old, "by": "adm"}))
    run(store.shadow_add(gate="dept", subject_id="u2", resource_kind="dept", resource_id="finance",
                         action="read", legacy=True, verdict=False, code="no_dept", revision=0))
    for days in (20, 40):
        run(store.shadow_add(gate="level", subject_id="u9", resource_kind="role", resource_id="manager",
                             action="allow", legacy=True, verdict=False, code="no_grant", revision=0,
                             ts=datetime.now(timezone.utc) - timedelta(days=days)))
    r = _client(ADMIN).post("/api/rights/gates/dept", json={"mode": "enforce"})
    assert r.status_code == 409 and "расхождений с начала тени: 1" in " ".join(r.json()["detail"]["why"])
    body = _client(SUPPORT).get("/api/rights/gates").json()
    d = next(g for g in body["gates"] if g["name"] == "dept")
    assert d["diverged_7"] == 1 and d["diverged_30"] == 1 and d["can_enforce"] is False
    assert d["days_in_shadow"] >= 7.9
    lv = next(g for g in body["gates"] if g["name"] == "level")
    assert lv["diverged_7"] == 0 and lv["diverged_30"] == 1 and lv["can_enforce"] is False
    assert body["pruned"] == 1                                   # старше 30 дней — убрано
    assert sorted((x["gate"], x["resource_id"], x["code"]) for x in body["recent"]) == [
        ("dept", "finance", "no_dept"), ("level", "manager", "no_grant")]

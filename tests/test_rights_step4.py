# -*- coding: utf-8 -*-
"""Шаг 4 плана прав «Агенты» (docs/ACCESS_RIGHTS_IMPL_PLAN.md §9): устойчивый владелец версии агента
(`created_by_sub`), инициатор (sub) у всех источников прогона, гейты вне запроса G4/G5/G7.
Память — всегда; PG — при `ABOP_TEST_PG_DSN`."""

import asyncio
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))   # `ape` импортирует `checks` по имени, а не пакетом
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ.setdefault("ABOP_RUN_WORKERS", "0")
os.environ["ABOP_DEV_AUTH"] = "1"

from server import admin_store, agent_store, audit_store, config, run_queue, run_exec, tenancy, trigger_store, triggers  # noqa: E402
from server.rights import gates, subjects, store  # noqa: E402

PG_DSN = os.getenv("ABOP_TEST_PG_DSN", "")
pg = pytest.mark.skipif(not PG_DSN, reason="ABOP_TEST_PG_DSN не задан — нужен настоящий PostgreSQL")
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
G = {"nodes": [], "edges": []}

# «realm» теста: люди, которых возвращает subjects.user (вместо админ-API Keycloak)
PEOPLE = {
    "own": {"id": "own", "username": "own", "name": "Михаил", "enabled": True, "roles": ["analyst"],
            "level": "analyst", "dept_id": "audit", "department": "Аудит"},
    "m1": {"id": "m1", "username": "m1", "name": "Менеджер", "enabled": True, "roles": ["manager"],
           "level": "manager", "dept_id": "finance", "department": "Финансы"},
    "adm": {"id": "adm", "username": "adm", "name": "admin", "enabled": True, "roles": ["admin"],
            "level": "admin", "dept_id": "*", "department": "—"},
}


def run(coro):
    return asyncio.run(coro)


def _pg_dsn(request, value):
    """settings — frozen dataclass: pg_dsn лежит в экземпляре (как в test_rights_store)."""
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", value)
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))


@pytest.fixture
def env(request, monkeypatch):
    _pg_dsn(request, "")
    admin_store._MEM.clear()     # режимы гейтов — app_config: чужой тест мог оставить «shadow»
    agent_store._MEM.clear()
    audit_store._MEM.clear()
    trigger_store._MEM_FIRES.clear()
    run_queue._MEM.clear()
    triggers._PAUSED_NOTED.clear()
    store._MEM.clear()
    store.clear_cache()
    gates.reset_cache()
    gates._tasks.clear()

    async def _user(uid):
        return PEOPLE.get(uid)

    monkeypatch.setattr(subjects, "user", _user)
    yield
    agent_store._MEM.clear()


async def _settle():
    """Дождаться записей, пущенных гейтами не дожидаясь: asyncio.run отменит их при выходе."""
    while gates._tasks:
        await asyncio.gather(*list(gates._tasks), return_exceptions=True)


async def _modes(**raw):
    """{гейт: режим} → app_config в виде, в котором его пишет set_mode."""
    from server import admin_store
    admin_store._MEM.clear()
    value = {name: {"mode": mode, "since": NOW.isoformat(), "by": "adm"} for name, mode in raw.items()}
    await admin_store.save(gates.KEY, value, editor="adm")
    gates.reset_cache()
    return await gates.modes()


def _rows(gate=""):
    return run(store.shadow_rows("default", gate=gate))


async def _agent_async(audit_id="ag", family="finance", sub="own", created_by="Михаил"):
    """Агент через стор: владелец — `sub` (у заведённых до 19.12 — пусто, владелец по имени)."""
    return await agent_store.save(name="Агент " + audit_id, audit_id=audit_id, version=1, graph=G, autonomy_max="A1",
                                  created_by=created_by, created_by_sub=sub, family=family, role="")


def _agent(audit_id="ag", family="finance", sub="own", created_by="Михаил"):
    return run(_agent_async(audit_id, family, sub, created_by))


async def _fire_async(agent, actor_sub="", trig_type="schedule"):
    trig = {"id": "t1", "trig": {"type": trig_type, "cron": "0 9 * * *"}}
    return await triggers.fire(agent, trig, "тест", actor_sub=actor_sub)


def _fire(agent, actor_sub=""):
    return run(_fire_async(agent, actor_sub))


class _Bus:
    async def publish_request(self, *a, **kw):
        return None


def _capture_enqueue(monkeypatch):
    put = []

    async def _enqueue(**kw):
        job = {"id": "job-" + str(len(put) + 1), **kw}
        put.append(kw)
        return job

    monkeypatch.setattr(run_queue, "enqueue", _enqueue)
    monkeypatch.setattr("server.run_bus.bus", lambda: _Bus())
    return put


# ── владелец версии агента ─────────────────────────────────────────────────────────────────────

def test_владелец_версии_хранится_по_sub_и_не_меняется_чужой_правкой(env):
    a = run(agent_store.save_draft(name="А", audit_id="s4", graph=G, autonomy_max="A1",
                                   created_by="Михаил", created_by_sub="sub-m"))
    assert a["created_by_sub"] == "sub-m"
    b = run(agent_store.save_draft(name="А", audit_id="s4", graph=G, autonomy_max="A1",
                                   created_by="Дмитрий", created_by_sub="sub-d"))
    assert (b["id"], b["created_by_sub"]) == (a["id"], "sub-m"), "правка чужого draft'а владельца не меняет"
    # новая версия без явного владельца — пусто; владелец агента всё равно создатель первой версии
    c = run(agent_store.save(name="А", audit_id="s4", version=2, graph=G, autonomy_max="A1", created_by="Дмитрий"))
    assert c["created_by_sub"] == "" and run(agent_store.owner_sub("s4")) == "sub-m"
    assert run(agent_store.owner_sub("s4", "запасной")) == "sub-m" and run(agent_store.owner_sub("нет-такого", "x")) == "x"
    assert run(agent_store.get(a["id"]))["created_by_sub"] == "sub-m"
    assert {x["created_by_sub"] for x in run(agent_store.list_for(None))} == {"sub-m", ""}


def test_пустой_владелец_версии_до_19_12_заполняется_при_первом_сохранении(env):
    a = run(agent_store.save(name="Старый", audit_id="old", version=1, graph=G, autonomy_max="A1", created_by="Михаил"))
    assert a["created_by_sub"] == ""
    b = run(agent_store.save_draft(name="Старый", audit_id="old", graph=G, autonomy_max="A1",
                                   created_by="Дмитрий", created_by_sub="sub-d"))
    assert (b["id"], b["created_by_sub"]) == (a["id"], "sub-d")


def test_владелец_по_sub_у_старых_версий_ищется_по_имени_в_realm(env):
    old = _agent(audit_id="old", sub="")
    assert run(subjects.owner_sub_of(old)) == ""            # realm недоступен (админ-API не настроен) — пусто
    people = list(PEOPLE.values())
    assert subjects.owner_of("Михаил", people, "own")["id"] == "own"   # sub важнее имени
    assert subjects.owner_of("никто", people, "m1")["id"] == "m1"
    assert subjects.owner_of("Дмитрий", people) is None               # по имени не совпало
    assert subjects.owner_of("Михаил", [dict(PEOPLE["m1"], name="Михаил")])["id"] == "m1"


@pg
@pytest.mark.usefixtures("pg_")
def test_pg_владелец_версии():
    """Схему гонять на настоящем PG: `ALTER … ADD COLUMN IF NOT EXISTS` и UPSERT draft'а
    (грабля 19.12: схема без PG-тестов роняла прод)."""

    def run_pg(body):
        from server import db
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

        async def go():
            pool = await db.init_pool()
            try:
                await agent_store.init()
                await agent_store.init()  # идемпотентно: повторный ALTER не падает
                await body(pool)
            finally:
                await db.close_pool()
        asyncio.run(go())

    async def body(pool):
        async with pool.connection() as c:
            await c.execute("DELETE FROM agent_versions WHERE contract_audit_id LIKE 's4-%'")
            cur = await c.execute("SELECT data_type FROM information_schema.columns "
                                  "WHERE table_name='agent_versions' AND column_name='created_by_sub'")
            assert (await cur.fetchone())[0] == "text"
        a = await agent_store.save(name="А", audit_id="s4-pg", version=1, graph=G, autonomy_max="A1",
                                   created_by="Михаил")                       # версия «до 19.12»
        b = await agent_store.save_draft(name="А", audit_id="s4-pg", graph=G, autonomy_max="A1",
                                         created_by="Дмитрий", created_by_sub="sub-d")
        assert (b["id"], b["created_by_sub"]) == (a["id"], "sub-d"), "пустой владелец заполняется"
        c2 = await agent_store.save_draft(name="А", audit_id="s4-pg", graph=G, autonomy_max="A1",
                                          created_by="Михаил", created_by_sub="sub-m")
        assert c2["created_by_sub"] == "sub-d", "заполненный владелец не перезаписывается"
        v2 = await agent_store.save(name="А", audit_id="s4-pg", version=2, graph=G, autonomy_max="A1",
                                    created_by="Дмитрий", created_by_sub=await agent_store.owner_sub("s4-pg"))
        assert v2["created_by_sub"] == "sub-d"
        assert (await agent_store.get(a["id"]))["created_by_sub"] == "sub-d"
        assert {x["created_by_sub"] for x in await agent_store.list_for(None, limit=500)
                if x["contract_audit_id"] == "s4-pg"} == {"sub-d"}
        async with pool.connection() as c:
            await c.execute("DELETE FROM agent_versions WHERE contract_audit_id LIKE 's4-%'")
    run_pg(body)


# ── гейты вне запроса и источники прогона ──────────────────────────────────────────────────────

def test_гейты_выключены_расписание_идёт_от_владельца_и_ничего_не_считает(env, monkeypatch):
    put = _capture_enqueue(monkeypatch)
    assert run(gates.modes()) == {n: "off" for n in gates.GATES} and len(gates.GATES) == 11
    agent = _agent()
    assert (run(gates.run_allowed("run", "u1", agent)).allow, run(gates.run_allowed("run", "", agent)).verdict) == (True, None)
    assert _fire(agent)["status"] == "fired"
    assert put[0]["payload"]["actor_sub"] == "own" and put[0]["payload"]["actor_sub"] != agent["created_by"]
    assert _fire(agent, actor_sub="m1")["status"] == "fired" and put[1]["payload"]["actor_sub"] == "m1"
    assert _rows() == []


def test_тень_пишет_расхождения_и_не_мешает_прогону(env):
    async def go():
        await _modes(run_start="shadow", run="shadow", schedule="shadow")
        agent = await _agent_async()
        assert (await gates.run_allowed("run", "own", agent)).allow is True       # владелец из другого отдела
        assert (await gates.run_allowed("run", "", agent)).allow is True          # без инициатора
        assert (await gates.run_allowed("run_start", "m1", agent)).verdict is None  # совпало — строки нет
        assert (await gates.run_allowed("run", "adm", agent)).verdict is None
        await _settle()
    run(go())
    assert [(r["gate"], r["subject_id"], r["resource_id"], r["legacy"], r["verdict"], r["code"]) for r in _rows()] == [
        ("run", "", "finance", True, False, "no_grant"), ("run", "own", "finance", True, False, "no_dept")]   # новые первыми


def test_enforce_лишённый_владелец_ставит_расписание_на_паузу(env, monkeypatch):
    put = _capture_enqueue(monkeypatch)

    async def go():
        await _modes(schedule="enforce")
        agent = await _agent_async()
        PEOPLE["own"]["enabled"] = False
        assert (await gates.run_allowed("schedule", "own", agent)).verdict.code == "no_grant"
        assert (await _fire_async(agent))["status"] == "skipped"
        assert (await _fire_async(agent))["status"] == "skipped"   # тикает дальше — аудит о паузе не плодится
        await _settle()
    try:
        run(go())
    finally:
        PEOPLE["own"]["enabled"] = True
    assert put == []
    assert [f["status"] for f in run(trigger_store.list_fires(limit=10))] == ["skipped", "skipped"]
    paused = [e for e in run(audit_store.list_events(50)) if e.get("action") == "trigger.paused_owner"]
    assert len(paused) == 1 and paused[0]["target"] == "ag.v1"


def test_enforce_ручной_запуск_идёт_от_человека_а_не_владельца(env, monkeypatch):
    put = _capture_enqueue(monkeypatch)

    async def go():
        await _modes(schedule="enforce", run_start="enforce")
        agent = await _agent_async()
        PEOPLE["own"]["enabled"] = False
        assert (await _fire_async(agent, actor_sub="m1"))["status"] == "fired" and put[0]["payload"]["actor_sub"] == "m1"
        assert (await _fire_async(agent, actor_sub="own"))["status"] == "skipped"   # выключен — ему запуск закрыт
        await _settle()
    try:
        run(go())
    finally:
        PEOPLE["own"]["enabled"] = True
    assert len(put) == 1
    assert [e for e in run(audit_store.list_events(50)) if e.get("action") == "trigger.paused_owner"] == []


def test_enforce_личный_агент_только_у_владельца_и_admin(env):
    async def go():
        await _modes(run="enforce")
        mine = await _agent_async(audit_id="me", family="", sub="own")
        assert (await gates.run_allowed("run", "own", mine)).allow is True
        assert (await gates.run_allowed("run", "m1", mine)).verdict.code == "no_grant"
        assert (await gates.run_allowed("run", "adm", mine)).allow is True
        assert (await gates.run_allowed("run", "", mine)).verdict.code == "no_grant"
        чужой = await _agent_async(audit_id="old", family="", sub="")   # личный агент «до 19.12» без владельца
        assert (await gates.run_allowed("run", "own", чужой)).verdict.code == "no_grant"
        assert (await gates.run_allowed("run", "m1", await _agent_async())).allow is True   # менеджер отдела агента
        await _settle()
    run(go())
    denied = [e for e in run(store.list_audit("default", 50)) if e["action"] == "gate_deny"]
    assert len(denied) == 3 and {e["subject_id"] for e in denied} == {"m1", "", "own"}


@pytest.fixture
def pg_(request):
    _pg_dsn(request, PG_DSN)
    agent_store._MEM.clear()
    yield
    agent_store._MEM.clear()


def test_воркер_в_enforce_отказывает_на_исполнении(env):
    async def go():
        await _modes(run="enforce")
    run(go())
    agent = _agent()

    async def deny():
        with pytest.raises(RuntimeError, match="гейт run"):
            await run_exec.execute_agent_run(agent, {"intake": {"autonomy_ceiling": "A3"}, "bundle": {}}, "Михаил",
                                                started_by_sub="own")
    run(deny())


def test_очередь_кладёт_sub_инициатора_в_payload_одним_ключом(env):
    j = run(run_queue.enqueue(agent_id="a", actor="имя", payload={"actor_sub": None}, actor_sub=" sub-1 "))
    assert j["payload"]["actor_sub"] == "sub-1"
    j = run(run_queue.enqueue(agent_id="a", actor="имя", payload={"actor_sub": "sub-2"}))
    assert j["payload"]["actor_sub"] == "sub-2"
    j = run(run_queue.enqueue(agent_id="a", actor="имя", payload={}))
    assert j["payload"]["actor_sub"] == ""

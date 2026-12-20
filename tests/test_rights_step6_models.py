# -*- coding: utf-8 -*-
"""Шаг 6 плана прав (docs/ACCESS_RIGHTS_IMPL_PLAN.md §9, п. 6): G3 «модели» — allowlist моделей шлюза LLM
по виду `models` эффекта (`gates.models_gate`); старая политика `llm_policy` — то, с чем сравнивает тень.
Стор и app_config в памяти, резолвер настоящий."""

import asyncio
from datetime import datetime, timezone

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from server import admin_store, config, llm_policy
from server.deps import user
from server.rights import gates, resolver, store, subjects

ADMIN = {"sub": "adm", "name": "admin", "roles": ["admin"], "level": "admin", "department": "*"}
MANAGER = {"sub": "m1", "name": "manager", "roles": ["manager"], "level": "manager", "department": "audit"}
ANALYST = {"sub": "u1", "name": "analyst", "roles": ["analyst"], "level": "analyst", "department": "audit"}
NO_DEPT = {"sub": "u2", "name": "без отдела", "roles": ["analyst"], "level": "analyst", "department": "*"}

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


def _a(value):
    async def _coro():
        return value
    return _coro()


async def _settle():
    """Дождаться записей, пущенных гейтами не дожидаясь: asyncio.run отменит их при выходе."""
    while gates._tasks:
        await asyncio.gather(*list(gates._tasks), return_exceptions=True)


@pytest.fixture
def env(request):
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", "")
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))
    admin_store._MEM.clear()
    store._MEM.clear()
    store.clear_cache()
    gates.reset_cache()
    gates._tasks.clear()

    def _финал():                                   # режим гейта не протекает в соседние тесты
        admin_store._MEM.pop(gates.KEY, None)
        store._MEM.clear()
        store.clear_cache()
        gates.reset_cache()
    request.addfinalizer(_финал)


async def _modes(models):
    """Режим гейта `models` → app_config в виде, в котором его пишет set_mode (enforce — без чистых дней)."""
    value = models if isinstance(models, dict) else {"mode": models, "since": NOW.isoformat(), "by": "adm"}
    await admin_store.save(gates.KEY, {"models": value}, editor="adm")
    gates.reset_cache()
    return await gates.modes()


async def _политика(**тело) -> None:
    """Старая политика инсталляции (`llmModelPolicy`)."""
    тело.setdefault("failClosed", False)
    await admin_store.save(llm_policy.КЛЮЧ_КОНФИГА, тело, editor="adm")


async def _строку(kind: str, sid: str, lst=None, action: str = "allow", **kw) -> dict:
    """Строка вида `models`: `narrow` — сужение слоя, `allow` со списком — выдача в пределах потолка,
    без списка — всё вида; `deny` — ничего."""
    return await store.add_grant(subject_kind=kind, subject_id=sid, resource_kind="models", resource_id="",
                                 action=action, scope={"list": lst} if lst is not None else {}, source="admin",
                                 granted_by="adm", basis="тест", never=True, **kw)


async def _эффект() -> resolver.Effect:
    return await store.effective(kind="user", subject_id="u1", dept_ids=["audit"], roles=["analyst"],
                                 base_level="analyst")


def _тень():
    return sorted((r["subject_id"], r["resource_id"], r["legacy"], r["verdict"], r["code"])
                  for r in run(store.shadow_rows("default", gate="models")))


def _app(current: dict) -> TestClient:
    """Запрос с настоящей врезкой `prepare` (как в `deps.user`): эффект привязан к задаче запроса."""
    app = FastAPI()

    async def _prepared(u: dict = Depends(user)) -> dict:
        return await gates.prepare(u)

    @app.get("/allow")
    async def allow(u: dict = Depends(_prepared)) -> dict:
        return {"allow": await llm_policy.разрешённые(u=u)}

    @app.get("/витрина")
    async def витрина(u: dict = Depends(_prepared)) -> list:
        return await llm_policy.видимый_каскад(u, ["a", "b", "c"])

    app.dependency_overrides[user] = lambda: current
    return TestClient(app)


# ── лестница режимов ───────────────────────────────────────────────────────────────────────────

def test_выключен_или_эффекта_нет_живёт_старая_политика(env):
    run(_политика(default=["a", "b"]))
    run(_строку("org", "", ["c"]))
    assert run(llm_policy.разрешённые(u=ANALYST)) == ["a", "b"]            # off: права не читаются
    run(_modes("shadow"))
    assert run(llm_policy.разрешённые()) == ["a", "b"]                     # ни человека, ни ключа — эффекта нет
    assert run(llm_policy.разрешённые(ключ={"department": "audit"})) == ["a", "b"]   # ключ без владельца
    assert _тень() == []


def test_тень_пишет_расхождение_по_модели_и_наружу_отдаёт_старое(env):
    run(_политика(default=["a", "b", "c"], departments={"audit": ["a", "b"]}))
    run(_строку("org", "", ["c", "d"]))

    async def go():
        await _modes("shadow")
        await gates.prepare(ANALYST)
        assert gates.models_allow(gates.effect()) == ["c", "d"]
        assert await llm_policy.разрешённые(u=ANALYST) == ["a", "b"]       # как было: глобал ∩ отдел
        assert await llm_policy.разрешённые(u=ANALYST) == ["a", "b"]       # дубль за 10 минут — те же строки
        await gates.prepare(NO_DEPT)
        assert await llm_policy.разрешённые(u=NO_DEPT) == ["a", "b", "c"]
        await _settle()
    run(go())
    assert _тень() == [
        ("u1", "a", True, False, "narrowed_out"), ("u1", "b", True, False, "narrowed_out"),
        ("u1", "c", False, True, "ok"), ("u1", "d", False, True, "ok"),
        ("u2", "a", True, False, "narrowed_out"), ("u2", "b", True, False, "narrowed_out"),
        ("u2", "d", False, True, "ok")]
    assert [x for x in run(store.list_audit()) if x["action"] != "grant"] == []   # тень в аудит не пишет


def test_enforce_отдаёт_список_прав_а_отнятое_пишет_в_аудит(env):
    run(_политика(default=["a", "b", "c"]))
    run(_строку("org", "", ["c", "d"]))

    async def go():
        await _modes("enforce")
        await gates.prepare(ANALYST)
        assert await llm_policy.разрешённые(u=ANALYST) == ["c", "d"]
        await gates.prepare(ADMIN)
        assert await llm_policy.разрешённые(u=ADMIN) is None              # admin — без ограничений
        await _settle()
    run(go())
    assert sorted((x["action"], x["subject_id"], x["resource_kind"], x["resource_id"], x["before"],
                   x["after"], x["gate"]) for x in run(store.list_audit()) if x["action"] == "gate_deny") == [
        ("gate_deny", "u1", "models", "a", {"legacy": True}, {"allow": False, "code": "narrowed_out"}, "models"),
        ("gate_deny", "u1", "models", "b", {"legacy": True}, {"allow": False, "code": "narrowed_out"}, "models")]
    assert _тень() == []                                                 # enforce — тень не пишется


def test_в_запросе_модели_сужаются_тем_списком_что_у_чата(env):
    run(_политика(default=["a", "b", "c"]))
    run(_строку("org", "", ["c", "d"]))
    run(_modes("enforce"))
    c = _app(ANALYST)
    assert c.get("/allow").json() == {"allow": ["c", "d"]}
    assert c.get("/витрина").json() == ["c"]                             # каскад ∩ allowlist — как ответит чат
    assert _app(NO_DEPT).get("/allow").json() == {"allow": ["c", "d"]}


# ── что значит строка ──────────────────────────────────────────────────────────────────────────

def test_строка_без_списка_запрет_пустой_список_и_отсутствие_строки(env):
    async def go():
        await _modes("shadow")
        await gates.prepare(ANALYST)
        eff = gates.effect()
        # старой политики нет (пустой список ≠ «запретить всё»): строки нет — моделей нет
        assert gates.models_gate(None, eff=eff) is None and gates.models_allow(eff) == []
        assert resolver.check(eff, "allow", "models", "").code == "no_grant"
        await _settle()
        # строка без списка — всё вида; сужение до пустого — запрет; deny — запрет
        await _строку("org", "", None)
        assert gates.models_allow(await _эффект()) is None                 # эффект считан заново: ревизия изменилась
        await _строку("dept", "audit", [], action="narrow")
        eff = await _эффект()
        assert gates.models_allow(eff) == [] and resolver.check(eff, "allow", "models", "").code == "narrowed_out"
        await _строку("dept", "audit", None, action="deny")
        eff = await _эффект()
        assert gates.models_allow(eff) == [] and resolver.check(eff, "allow", "models", "").code == "denied"
    run(go())
    assert _тень() == [("u1", "-", True, False, "no_grant")]              # одна строка: старое «всё», новое — ничего


def test_каскад_организация_отдел_роль_субъект(env):
    run(_строку("org", "", ["a", "b", "c"]))
    run(_строку("dept", "audit", ["a", "b"], action="narrow"))
    run(_строку("role", "manager", ["a"], action="narrow", dept_id="audit"))
    run(_строку("user", "u1", ["b"], action="narrow"))
    run(_строку("dept", "erp", None, action="deny"))                      # отдел без моделей — deny на отделе

    async def go():
        await _modes("enforce")
        for кто, ожидание in ((NO_DEPT, ["a", "b", "c"]), (ANALYST, ["b"]), (MANAGER, ["a"]),
                              (MANAGER | {"department": "erp"}, []), (ADMIN, None)):
            await gates.prepare(кто)
            assert await llm_policy.разрешённые(u=кто) == ожидание, кто["sub"] + кто["department"]
    run(go())


def test_внешний_ключ_живёт_правами_владельца(env, monkeypatch):
    run(_политика(default=["a", "b", "c"]))
    run(_строку("org", "", ["b", "c"]))
    run(_строку("user", "u1", ["c"], action="narrow"))
    monkeypatch.setattr(subjects, "user", lambda sb: _a(
        {"id": "u1", "enabled": True, "dept_id": "audit", "roles": ["analyst"], "level": "analyst"}
        if sb == "u1" else None))
    run(_modes("enforce"))
    assert run(llm_policy.разрешённые(ключ={"sub": "u1", "department": "audit", "allowed_models": None})) == ["c"]
    assert run(llm_policy.разрешённые(ключ={"sub": "u1", "allowed_models": ["b", "c"]})) == ["c"]   # список ключа — та же лестница
    assert run(llm_policy.разрешённые(ключ={"sub": "nobody", "department": "audit"})) == ["a", "b", "c"]   # нет владельца — legacy

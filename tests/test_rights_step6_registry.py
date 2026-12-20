# -*- coding: utf-8 -*-
"""Шаг 6 плана прав (G11, docs/ACCESS_RIGHTS_IMPL_PLAN.md §4): решение и чтение находки реестра — тому, кто в
отделе записи. `decide-batch` и решение по одной проверяли только уровень manager: чужие ID решались.
Стор и app_config в памяти, реестр и прогон — фейки."""

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))   # routes/inbox импортирует cli.ape

from server import admin_store, config, findings_registry as реестр, run_store
from server.rights import gates, store
from server.routes import inbox

ADMIN = {"sub": "adm", "name": "admin", "roles": ["admin"], "level": "admin", "department": "*"}
MANAGER = {"sub": "m1", "name": "manager", "roles": ["manager"], "level": "manager", "department": "audit"}
NO_DEPT = {"sub": "m2", "name": "без отдела", "roles": ["manager"], "level": "manager", "department": "*"}
ANALYST = {"sub": "u1", "name": "analyst", "roles": ["analyst"], "level": "analyst", "department": "audit"}

ЗАПИСИ = [
    {"id": "f-своё", "отдел": "audit", "прогон": "r1", "состояние": "найдено"},
    {"id": "f-чужое", "отдел": "erp", "прогон": "r2", "состояние": "найдено"},
    {"id": "f-чужое-подтв", "отдел": "erp", "прогон": "r2", "состояние": "подтверждено"},
    {"id": "f-старое", "прогон": "r3", "состояние": "найдено"},      # до 02.12: без поля — отдел из прогона
    {"id": "f-сирота", "прогон": "r-ушёл", "состояние": "найдено"},   # прогон ушёл — отдела не видно
]
ПРОГОНЫ = [{"id": "r1", "family": "audit"}, {"id": "r2", "family": "erp"}, {"id": "r3", "family": "audit"}]
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


async def _settle():
    """Дождаться записей, пущенных гейтами не дожидаясь: asyncio.run отменит их при выходе."""
    while gates._tasks:
        await asyncio.gather(*list(gates._tasks), return_exceptions=True)


@pytest.fixture
def env(request, monkeypatch):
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
    решено: list = []

    async def _runs(agent_id=None, limit=100):
        return [dict(r) for r in ПРОГОНЫ]

    def _пакетом(ids, *, состояние, кем, почему="", до=""):
        решено.extend(ids)
        return {"решено": list(ids), "не_найдено": [], "всего": len(ids), "пропущено": 0}

    def _решение(ид, **kw):
        if ид not in {z["id"] for z in ЗАПИСИ}:
            return {}                                                  # как реестр: неизвестного id нет
        решено.append(ид)
        return {"id": ид}

    monkeypatch.setattr(run_store, "list_runs", _runs)
    monkeypatch.setattr(реестр, "список", lambda *a, **kw: [dict(z) for z in ЗАПИСИ])
    monkeypatch.setattr(реестр, "решение_пакетом", _пакетом)
    monkeypatch.setattr(реестр, "решение", _решение)
    monkeypatch.setattr(реестр, "сводка", lambda *a, **kw: {})
    return решено


async def _modes(registry):
    """Режим гейта `registry` → app_config в виде, в котором его пишет set_mode."""
    value = registry if isinstance(registry, dict) else {"mode": registry, "since": NOW.isoformat(), "by": "adm"}
    await admin_store.save(gates.KEY, {"registry": value}, editor="adm")
    gates.reset_cache()
    return await gates.modes()


def _тень():
    return sorted((r["subject_id"], r["resource_id"], r["action"], r["legacy"], r["verdict"], r["code"])
                  for r in run(store.shadow_rows("default", gate="registry")))


async def _пакет(u: dict, ids: list[str]) -> dict:
    await gates.prepare(u)                        # эффект запроса — как в deps.user
    return await inbox.findings_decide_batch({"ids": ids, "состояние": "подтверждено"}, u)


def test_выключен_решает_как_прежде_кто_угодно_с_уровнем(env):
    run(_modes("off"))
    assert run(_пакет(MANAGER, ["f-своё", "f-чужое"]))["всего"] == 2
    assert run(_пакет(NO_DEPT, ["f-сирота"]))["решено"] == ["f-сирота"]
    with pytest.raises(HTTPException) as отказ:
        run(_пакет(ANALYST, ["f-своё"]))
    assert отказ.value.status_code == 403                                # уровень — как прежде, гейт ни при чём
    assert env == ["f-своё", "f-чужое", "f-сирота"] and _тень() == []


def test_тень_считает_ровно_чужие_и_наружу_отдаёт_прежнее(env):
    async def go():
        await _modes("shadow")
        assert (await _пакет(MANAGER, ["f-своё", "f-чужое"]))["всего"] == 2   # как прежде
        await _пакет(MANAGER, ["f-старое"])                                 # отдел из прогона — свой, строки нет
        await _пакет(MANAGER, ["f-чужое"])                                  # дубль за 10 минут — одна строка
        await _пакет(MANAGER, ["f-сирота"])                                 # отдела не видно — только admin
        await _пакет(NO_DEPT, ["f-своё"])
        await _пакет(ADMIN, ["f-своё", "f-чужое", "f-сирота"])
        await _settle()
    run(go())
    assert env == ["f-своё", "f-чужое", "f-старое", "f-чужое", "f-сирота", "f-своё", "f-своё", "f-чужое", "f-сирота"]
    assert _тень() == [
        ("m1", "-", "write", True, False, "no_dept"), ("m1", "erp", "write", True, False, "no_dept"),
        ("m2", "audit", "write", True, False, "no_dept")]
    assert [x for x in run(store.list_audit()) if x["action"] != "grant"] == []


def test_enforce_чужие_отказ_с_перечнем_пакет_целиком(env):
    async def go():
        await _modes("enforce")
        with pytest.raises(HTTPException) as отказ:
            await _пакет(MANAGER, ["f-своё", "f-чужое", "f-чужое-подтв", "нет-такой"])
        assert (отказ.value.status_code, отказ.value.detail) == (
            403, "решение по чужим отделам (2): f-чужое, f-чужое-подтв — решает отдел записи или admin")
        assert env == []                                                   # своё не решается без чужого
        assert (await _пакет(MANAGER, ["f-своё", "f-старое", "нет-такой"]))["всего"] == 3   # неизвестный id — как прежде
        assert (await _пакет(ADMIN, ["f-чужое", "f-сирота"]))["всего"] == 2
        await _settle()
    run(go())
    assert env == ["f-своё", "f-старое", "нет-такой", "f-чужое", "f-сирота"]
    assert sorted((x["action"], x["subject_id"], x["resource_id"], x["gate"]) for x in run(store.list_audit())
                  if x["action"] == "gate_deny") == [
        ("gate_deny", "m1", "erp", "registry"), ("gate_deny", "m1", "erp", "registry")]
    assert _тень() == []


def test_enforce_одиночное_решение_чтение_и_проверка_тем_же_гейтом(env):
    async def go():
        await _modes("enforce")
        await gates.prepare(MANAGER)
        assert (await inbox.findings_decide("f-своё", {"состояние": "отклонено"}, MANAGER))["ok"] is True
        for вызов in (lambda: inbox.findings_decide("f-чужое", {"состояние": "отклонено"}, MANAGER),
                      lambda: inbox.findings_card("f-чужое", MANAGER),
                      lambda: inbox.findings_verify("f-чужое-подтв", MANAGER)):    # до вычитки клиента дело не доходит
            with pytest.raises(HTTPException) as отказ:
                await вызов()
            assert отказ.value.status_code == 403 and "чуж" in отказ.value.detail
        await gates.prepare(ADMIN)
        assert (await inbox.findings_card("f-чужое", ADMIN))["finding"]["id"] == "f-чужое"
        await gates.prepare(MANAGER)
        with pytest.raises(HTTPException) as отказ:
            await inbox.findings_decide("нет-такой", {"состояние": "отклонено"}, MANAGER)
        assert отказ.value.status_code == 404                                # неизвестное — как прежде, не 403
        await _settle()
    run(go())
    assert env == ["f-своё"]

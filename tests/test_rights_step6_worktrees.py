# -*- coding: utf-8 -*-
"""Шаг 6 плана прав (G10, docs/ACCESS_RIGHTS_IMPL_PLAN.md §4): рабочая копия отдела — по эффекту. Прежде список
видели все manager+ (область «*»), а слить или закрыть копию «общий» мог любой manager. Стор в памяти, стор копий,
HITL и аудит — фейки."""

import asyncio
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from server import admin_store, audit_store, config, hitl_store, worktrees
from server.rights import gates, store
from server.routes import worktrees as маршруты

ADMIN = {"sub": "adm", "name": "admin", "roles": ["admin"], "level": "admin", "department": "*"}
MANAGER = {"sub": "m1", "name": "manager", "roles": ["manager"], "level": "manager", "department": "audit"}
NO_DEPT = {"sub": "m2", "name": "без отдела", "roles": ["manager"], "level": "manager", "department": "*"}

КОПИИ = [{"id": "w-свой", "отдел": "audit", "статус": "открыта", "ветка": "b1", "база": "main", "репо": "r"},
         {"id": "w-общий", "отдел": "общий", "статус": "открыта", "ветка": "b2", "база": "main", "репо": "r"},
         {"id": "w-чужой", "отдел": "erp", "статус": "открыта", "ветка": "b3", "база": "main", "репо": "r"}]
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
    журнал: dict = {"списки": [], "hitl": [], "закрыто": []}

    async def _список(отдел: str = "") -> list[dict]:
        журнал["списки"].append(отдел)
        return [dict(в) for в in КОПИИ if отдел == "*" or str(в["отдел"]) in (отдел, "общий")]

    async def _get(wid: str) -> dict | None:
        return next((dict(в) for в in КОПИИ if в["id"] == wid), None)

    async def _diff(wid: str) -> str:
        return ""

    async def _create(**kw) -> dict:
        журнал["hitl"].append(kw["family"])
        return {"id": "h1"}

    async def _закрыть(wid: str, причина: str = "") -> dict:
        журнал["закрыто"].append(wid)
        return {**КОПИИ[0], "id": wid, "статус": "закрыта"}

    async def _record(*a, **kw) -> None:
        return None

    monkeypatch.setattr(worktrees, "список", _список)
    monkeypatch.setattr(worktrees, "get", _get)
    monkeypatch.setattr(worktrees, "diff", _diff)
    monkeypatch.setattr(worktrees, "закрыть", _закрыть)
    monkeypatch.setattr(hitl_store, "create", _create)
    monkeypatch.setattr(audit_store, "record", _record)
    return журнал


async def _modes(workspace):
    """Режим гейта `workspace` → app_config в виде, в котором его пишет set_mode."""
    value = workspace if isinstance(workspace, dict) else {"mode": workspace, "since": NOW.isoformat(), "by": "adm"}
    await admin_store.save(gates.KEY, {"workspace": value}, editor="adm")
    gates.reset_cache()
    return await gates.modes()


def _тень():
    return sorted((r["subject_id"], r["resource_id"], r["action"], r["legacy"], r["verdict"], r["code"])
                  for r in run(store.shadow_rows("default", gate="workspace")))


async def _запрос(u: dict):
    await gates.prepare(u)                        # эффект запроса — как в deps.user


async def _отказ(корутина) -> HTTPException:
    """В той же задаче, что эффект: привязка гейта — к задаче запроса."""
    with pytest.raises(HTTPException) as отказ:
        await корутина
    return отказ.value


def test_выключен_как_прежде_менеджер_видит_всё_и_трогает_общее(env):
    run(_modes("off"))

    async def go():
        await _запрос(MANAGER)
        assert len((await маршруты.worktrees_list(u=MANAGER))["worktrees"]) == 3
        assert (await маршруты.worktree_merge_request("w-общий", u=MANAGER))["hitl"] == "h1"
        with pytest.raises(HTTPException) as отказ:
            await маршруты.worktree_merge_request("w-чужой", u=MANAGER)
        assert отказ.value.status_code == 403                       # чужой отдел — как прежде
    run(go())
    assert env == {"списки": ["*"], "hitl": ["общий"], "закрыто": []} and _тень() == []


def test_тень_считает_всё_и_общее_и_наружу_отдаёт_прежде(env):
    async def go():
        await _modes("shadow")
        await _запрос(MANAGER)
        assert len((await маршруты.worktrees_list(u=MANAGER))["worktrees"]) == 3      # «*» — как прежде
        await маршруты.worktrees_list(u=MANAGER)                                       # дубль — одна строка
        assert (await маршруты.worktree_merge_request("w-общий", u=MANAGER))["hitl"] == "h1"
        assert (await маршруты.worktree_close("w-общий", u=MANAGER))["статус"] == "закрыта"
        with pytest.raises(HTTPException):
            await маршруты.worktree_merge_request("w-чужой", u=MANAGER)                # совпавшие — без строки
        await _запрос(NO_DEPT)
        await маршруты.worktrees_list(u=NO_DEPT)
        await _запрос(ADMIN)
        await маршруты.worktrees_list(u=ADMIN)
        await маршруты.worktree_merge_request("w-чужой", u=ADMIN)
        await _settle()
    run(go())
    assert env["списки"] == ["*", "*", "*", "*"]
    assert _тень() == [
        ("m1", "*", "read", True, False, "no_dept"), ("m1", "общий", "write", True, False, "no_dept"),
        ("m2", "*", "read", True, False, "no_dept")]
    assert [x for x in run(store.list_audit()) if x["action"] != "grant"] == []


def test_enforce_менеджер_видит_свой_отдел_общее_трогает_только_admin(env):
    async def go():
        await _modes("enforce")
        await _запрос(MANAGER)
        ответ = await маршруты.worktrees_list(u=MANAGER)
        assert [в["id"] for в in ответ["worktrees"]] == ["w-свой", "w-общий"] and env["списки"] == ["audit"]
        assert (await маршруты.worktree_merge_request("w-свой", u=MANAGER))["hitl"] == "h1"
        for вызов in (lambda: маршруты.worktree_merge_request("w-общий", u=MANAGER),
                      lambda: маршруты.worktree_close("w-общий", u=MANAGER),
                      lambda: маршруты.worktree_merge_request("w-чужой", u=MANAGER)):
            assert (await _отказ(вызов())).status_code == 403
        await _запрос(ADMIN)
        assert len((await маршруты.worktrees_list(u=ADMIN))["worktrees"]) == 3 and env["списки"][-1] == "*"
        assert (await маршруты.worktree_merge_request("w-общий", u=ADMIN))["hitl"] == "h1"
        await _settle()
    run(go())
    assert sorted((x["subject_id"], x["resource_id"]) for x in run(store.list_audit()) if x["action"] == "gate_deny") == [
        ("m1", "*"), ("m1", "общий"), ("m1", "общий")]
    assert _тень() == []

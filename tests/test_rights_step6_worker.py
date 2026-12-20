# -*- coding: utf-8 -*-
"""Шаг 6 плана прав (docs/ACCESS_RIGHTS_IMPL_PLAN.md §9, п. 6), остаток G3: каскад моделей в воркере прогонов.
Прежде модельной политики у прогона не было; теперь `gates.run_models_filter` заводит на прогон фильтр по
правам инициатора, а `clients.chat` применяет его к готовой цепи каждого вызова (навыки через chat_fn, арбитр,
семантический выбор): тень — строка на модель вне allowlist, enforce — модель выпадает из цепи, вымершая цепь —
LLMPolicyError. Гейт off — фильтра нет, вызовы как прежде. Стор в памяти, HTTP подменён."""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))     # run_exec → cli.ape → checks

from server import admin_store, clients, config, run_exec  # noqa: E402
from server.rights import gates, store, subjects  # noqa: E402

MANAGER = {"id": "m1", "dept_id": "audit", "roles": ["manager"], "level": "manager", "enabled": True}
ОТВЕТ = {"choices": [{"message": {"content": "ответ"}, "finish_reason": "stop"}],
         "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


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
def env(request, monkeypatch):
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", "")
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))
    admin_store._MEM.clear()
    store._MEM.clear()
    store.clear_cache()
    gates.reset_cache()
    gates._tasks.clear()
    monkeypatch.setattr(subjects, "user", lambda sb: _a(dict(MANAGER) if sb == "m1" else None))

    def _финал():                                   # режим гейта не протекает в соседние тесты
        admin_store._MEM.pop(gates.KEY, None)
        store._MEM.clear()
        store.clear_cache()
        gates.reset_cache()
    request.addfinalizer(_финал)


async def _modes(models):
    value = models if isinstance(models, dict) else {"mode": models, "since": "2026-12-20T12:00:00+00:00", "by": "adm"}
    await admin_store.save(gates.KEY, {"models": value}, editor="adm")
    gates.reset_cache()
    return await gates.modes()


async def _строку(lst=None, action: str = "allow") -> dict:
    """Строка вида `models` на арендатора (потолок вида): со списком — allowlist, без списка — всё вида."""
    return await store.add_grant(subject_kind="org", subject_id="", resource_kind="models", resource_id="",
                                 action=action, scope={"list": lst} if lst is not None else {}, source="admin",
                                 granted_by="adm", basis="тест", never=True)


async def _фильтр(sub: str = "m1"):
    return await gates.run_models_filter(sub)


def _тень():
    return sorted((r["subject_id"], r["resource_id"], r["legacy"], r["verdict"], r["code"])
                  for r in run(store.shadow_rows("default", gate="models")))


def _отказы():
    return sorted((x["resource_id"], x["reason"]) for x in run(store.list_audit()) if x["action"] == "gate_deny")


# ── фильтр прогона ─────────────────────────────────────────────────────────────────────────────

def test_off_фильтра_нет_цепь_не_трогается(env):
    async def go():
        await _modes("off")
        assert await _фильтр() is None
        assert clients._под_фильтром(["a", "b"]) == ["a", "b"]
    run(go())


def test_тень_пишет_модель_вне_списка_и_цепь_не_трогает(env):
    async def go():
        await _modes("shadow")
        await _строку(["b", "c"])
        f = await _фильтр()
        assert f(["a", "b", "c"]) == ["a", "b", "c"]
        assert f(["a", "d"]) == ["a", "d"]            # та же модель во втором вызове — строка одна
        await _settle()
    run(go())
    assert _тень() == [("m1", "a", True, False, "narrowed_out"), ("m1", "d", True, False, "narrowed_out")]


def test_enforce_сужает_цепь_аудит_по_разу_на_модель(env):
    async def go():
        await _modes("enforce")
        await _строку(["b", "c"])
        f = await _фильтр()
        assert f(["a", "b", "c"]) == ["b", "c"]
        assert f(["a", "x"]) == []                    # вымершая цепь — clients откажет вызов
        await _settle()
    run(go())
    assert _отказы() == [("a", "narrowed_out"), ("x", "narrowed_out")]
    assert _тень() == []


def test_нет_строки_админ_запрет_без_инициатора(env, monkeypatch):
    async def go():
        await _modes("shadow")
        assert (await _фильтр())(["a"]) == ["a"]       # строки нет — моделей нет (строка тени, в enforce — пусто)
        await _строку(None)                            # строка без списка — всё вида
        assert await _фильтр() is None
        monkeypatch.setattr(subjects, "user", lambda sb: _a({"id": "adm", "dept_id": "*", "roles": ["admin"],
                                                             "level": "admin", "enabled": True}))
        assert await _фильтр("adm") is None            # admin — без ограничений
        assert await _фильтр("") is None and await _фильтр("нет-такого") is None
        await _settle()
    run(go())
    assert _тень() == [("m1", "a", True, False, "no_grant")]


# ── clients: фильтр применяется к готовой цепи ─────────────────────────────────────────────────

def _мок_чата(monkeypatch, зов: list):
    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return ОТВЕТ

    class _Cli:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            зов.append(json["model"])
            return _Resp()

    monkeypatch.setattr(clients, "_PROFILE_TS", 1.0)
    monkeypatch.setattr(clients.httpx, "AsyncClient", _Cli)
    monkeypatch.setattr(clients, "_admission", lambda: asyncio.Semaphore(4))
    monkeypatch.setattr(clients, "_route", lambda m: ("http://llm.test/v1", "k", m))
    from server import model_pools
    monkeypatch.setattr(model_pools, "_COOLDOWN", {})


def test_chat_под_фильтром_прогона_зовёт_дозволенное_пустая_цепь_отказ(env, monkeypatch):
    зов: list = []
    _мок_чата(monkeypatch, зов)

    async def go():
        await _modes("enforce")
        await _строку(["b"])
        сообщ = [{"role": "user", "content": "привет"}]
        with clients.каскад_под_фильтром(await _фильтр()):
            assert (await clients.chat(сообщ, cascade=["a", "b"]))["model"] == "b" and зов == ["b"]
            with pytest.raises(clients.LLMPolicyError, match="ни одна модель"):
                await clients.chat(сообщ, model="a")
            куски = [x async for x in clients.chat_stream(сообщ, model="a")]
            assert list(куски[0]) == ["error"] and "ни одна модель" in куски[0]["error"]
            assert зов == ["b"]                                # запретное до провайдера не доехало
        assert clients._ФИЛЬТР_КАСКАДА.get() is None           # после прогона — как прежде
        assert (await clients.chat(сообщ, cascade=["a"]))["model"] == "a"
        await _settle()
    run(go())
    assert _отказы() == [("a", "narrowed_out")]                # три отказа — одна строка аудита


def test_прогон_заводит_фильтр_инициатора_и_снимает_его(env, monkeypatch):
    внутри: list = []

    async def _span(agent, contract, started_by, **kw):
        внутри.append(clients._ФИЛЬТР_КАСКАДА.get())
        return {"ok": True}

    monkeypatch.setattr(run_exec, "_execute_agent_run_span", _span)

    async def go():
        await _modes("shadow")
        await _строку(["b"])
        агент = {"id": "ag", "family": ""}
        assert await run_exec.execute_agent_run(агент, {}, "dev", started_by_sub="m1") == {"ok": True}
        assert callable(внутри[0]) and внутри[0](["a", "b"]) == ["a", "b"]
        await run_exec.execute_agent_run(агент, {}, "dev")             # без инициатора — фильтра нет
        assert внутри[1] is None
        assert clients._ФИЛЬТР_КАСКАДА.get() is None
        await _modes("off")
        await run_exec.execute_agent_run(агент, {}, "dev", started_by_sub="m1")
        assert внутри == [внутри[0], None, None]
        await _settle()
    run(go())

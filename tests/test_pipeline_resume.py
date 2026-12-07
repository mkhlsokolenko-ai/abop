# -*- coding: utf-8 -*-
"""P2-10: конвейер переживает смерть воркера и не повторяет завершённые фазы.

Приёмка: убийство процесса на середине цепочки возобновляет её с последнего
завершённого шага. Механизм уже в коде (checkpoint JSONB + requeue_stale +
стартовая уборка, FR-5/FR-11); здесь он закреплён тестом, чтобы не регрессил:
шаги до точки смерти обязаны остаться сделанными и НЕ исполниться заново.

Смерть воркера моделируется протухшим heartbeat (воркер мёртв — его
heartbeat-задача мёртва вместе с ним; PG остаётся источником правды). В
мем-фолбэке без PG задание умирает вместе с процессом — это ограничение
dev-режима, не прод: проверяем путь с БД-состоянием.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"

from server import web_api  # noqa: E402  (импорт после env: без PG/Keycloak)


@pytest.fixture()
def очередь():
    from server import run_queue
    run_queue._MEM.clear()
    yield run_queue
    run_queue._MEM.clear()


async def _стаб_исполнения(вызовы: list):
    """execute_agent_run на стабах: считает, ЧЬИ агенты исполнялись, и выдаёт результат шага."""
    async def _exec(agent, contract, actor, **kw):
        вызовы.append(agent["id"])
        return {"result": {"findings": [], "findings_summary": {"total": 0}, "delivery": [],
                           "verdict": {}, "trace_id": ""},
                "saved": {"id": f"run-{agent['id']}-{len(вызовы)}",
                          "run_metrics": {"cost": {"input_tokens": 1, "output_tokens": 1}}}}
    return _exec


async def _стаб_хранилищ(monkeypatch, цепочка: dict) -> None:
    """Агенты/цепочка/контракты/журнал — на стабах: тест про очередь, не про LLM."""
    from server import agent_store, audit_store, contract_store, pipeline_store
    агенты: dict = {}

    async def _агент(aid):
        return агенты.setdefault(aid, {"id": aid, "name": "агент " + str(aid)})

    async def _цепочка(pid):
        return цепочка if pid == цепочка.get("id") else None

    async def _контракт(aid):
        return None

    async def _журнал(*a, **kw):
        return None

    monkeypatch.setattr(agent_store, "get", _агент)
    monkeypatch.setattr(pipeline_store, "get", _цепочка)
    monkeypatch.setattr(contract_store, "get", _контракт)
    monkeypatch.setattr(audit_store, "record", _журнал)


async def _убить_воркера(очередь, job_id: str) -> int:
    """Смерть: heartbeat протух сильнее STALE_AFTER — задание вернётся в очередь."""
    j = очередь._MEM[job_id]
    было = j["heartbeat_at"]
    j["heartbeat_at"] = (очередь._now()
                         - _dt.timedelta(seconds=очередь.STALE_AFTER + 60)).isoformat()
    assert было, "воркер не успел отметиться — тест гонит не тот сценарий"
    return await очередь.requeue_stale()


ЛИНЕЙНАЯ = {"id": "pl-test", "name": "линейная", "steps": [
    {"id": "s1", "agent_id": "a1"},
    {"id": "s2", "agent_id": "a2"},
    {"id": "s3", "agent_id": "a3"},
]}

ГРАФ = {"id": "pl-graph", "name": "граф", "steps": [
    {"id": "s1", "agent_id": "a1"},
    {"id": "s2", "agent_id": "a2", "after": ["s1"]},
    {"id": "s3", "agent_id": "a3", "after": ["s1"]},
    {"id": "s4", "agent_id": "a4", "join": {"policy": "all", "from": ["s2", "s3"]},
     "after": ["s2", "s3"]},
]}


def _чекпойнт_после_первого_шага(шаг: dict) -> dict:
    """Состояние, в котором смерть застаёт конвейер: шаг 1 сделан, чекпойнт записан."""
    return {"step": 1, "steps_total": 3, "prev_ctx": "результат первого шага",
            "prev_src": {"шаг": "s1", "агент": "a1", "прогон": "run-a1-до-смерти"},
            "steps": [{"agent_id": "a1", "agent_name": "агент a1", "run_id": "run-a1-до-смерти",
                       "deliver": "chat", "tokens": 2, "summary": [], "findings": [],
                       "findings_total": 0, "investigations_total": 0, "delivery": [],
                       "verdict": {}, "trace_id": ""}]}


def test_линейная_цепочка_продолжается_без_повторов(очередь, monkeypatch):
    """Шаг 1 сделан до смерти — после возобновления исполняются только шаги 2 и 3."""
    вызовы: list = []

    async def сценарий():
        await _стаб_хранилищ(monkeypatch, ЛИНЕЙНАЯ)
        исполнение = await _стаб_исполнения(вызовы)
        monkeypatch.setattr(web_api, "execute_agent_run", исполнение)
        job = await очередь.enqueue(agent_id="a1", actor="u1", kind="pipeline",
                                    payload={"pid": "pl-test", "name": "линейная", "context": "задача"})
        взял = await очередь.claim("w1")
        assert взял and взял["id"] == job["id"]
        await очередь.set_checkpoint(job["id"], _чекпойнт_после_первого_шага(ЛИНЕЙНАЯ["steps"][0]))
        # смерть воркера: heartbeat протух, задание возвращается в очередь с чекпоинтом
        n = await _убить_воркера(очередь, job["id"])
        assert n == 1, "протухшее задание не вернулось в очередь"
        заново = await очередь.claim("w2")
        assert заново and заново["id"] == job["id"]
        assert (заново.get("checkpoint") or {}).get("step") == 1, "чекпоинт потерян при смерти"
        # контекст воркера (фенсинг попыток FR-5): как в worker_loop
        ток_w = очередь.CURRENT_WORKER.set("w2")
        ток_d = очередь.CURRENT_DISPATCH.set(заново.get("dispatch_id"))
        try:
            out = await web_api._handle_job(заново)
            await очередь.finish(job["id"], out.get("run_id"), out.get("checkpoint"))
        finally:
            очередь.CURRENT_WORKER.reset(ток_w)
            очередь.CURRENT_DISPATCH.reset(ток_d)
        return await очередь.get(job["id"])

    итог = asyncio.run(сценарий())
    assert вызовы == ["a2", "a3"], f"повторены или потеряны шаги: {вызовы}"
    assert итог["status"] == "done"
    steps = (итог.get("checkpoint") or {}).get("steps") or []
    assert [s.get("agent_id") for s in steps] == ["a1", "a2", "a3"]
    assert steps[0]["run_id"] == "run-a1-до-смерти", "завершённая фаза исполнена заново"


def test_граф_цепочка_продолжается_без_повторов(очередь, monkeypatch):
    """Волна с s1 сделана до смерти — после возобновления идут только s2/s3/s4, s1 не повторяется."""
    вызовы: list = []

    async def сценарий():
        await _стаб_хранилищ(monkeypatch, ГРАФ)
        исполнение = await _стаб_исполнения(вызовы)
        monkeypatch.setattr(web_api, "execute_agent_run", исполнение)
        job = await очередь.enqueue(agent_id="a1", actor="u1", kind="pipeline",
                                    payload={"pid": "pl-graph", "name": "граф", "context": "задача"})
        взял = await очередь.claim("w1")
        assert взял and взял["id"] == job["id"]
        # смерть после первой волны: s1 сделан, его результат лежит в чекпойнте
        await очередь.set_checkpoint(job["id"], {
            "steps": [{"id": "s1", "agent_id": "a1", "agent_name": "агент a1",
                       "run_id": "run-a1-до-смерти", "deliver": "chat", "tokens": 2, "data": {}}],
            "results": {"s1": {"data": {}, "agent_name": "агент a1", "run_id": "run-a1-до-смерти"}},
            "steps_total": 4, "steps_done": 1})
        n = await _убить_воркера(очередь, job["id"])
        assert n == 1
        заново = await очередь.claim("w2")
        assert заново and заново["id"] == job["id"]
        ток_w = очередь.CURRENT_WORKER.set("w2")
        ток_d = очередь.CURRENT_DISPATCH.set(заново.get("dispatch_id"))
        try:
            out = await web_api._handle_job(заново)
            await очередь.finish(job["id"], out.get("run_id"), out.get("checkpoint"))
        finally:
            очередь.CURRENT_WORKER.reset(ток_w)
            очередь.CURRENT_DISPATCH.reset(ток_d)
        return await очередь.get(job["id"])

    итог = asyncio.run(сценарий())
    # s4 — узел слияния: сводит ветви, агента не запускает (execute_agent_run не звался)
    assert sorted(вызовы) == ["a2", "a3"], f"повторены или потеряны шаги: {вызовы}"
    assert итог["status"] == "done"
    steps = (итог.get("checkpoint") or {}).get("steps") or []
    assert [s.get("id") for s in steps] == ["s1", "s2", "s3", "s4"]
    assert steps[0]["run_id"] == "run-a1-до-смерти", "завершённая фаза исполнена заново"
    assert steps[3].get("join") is True and steps[3].get("policy") == "all"


def test_дважды_убитый_конвейер_не_крутится_вечно(очередь, monkeypatch):
    """Ограничение честное: после второй смерти попытки исчерпаны — failed, не вечный цикл.

    Конвейер возобновляется, но не бесконечно: зависшее навсегда задание блокировало бы
    лимит ABOP_USER_CONCURRENT своего автора. Порог — MAX_ATTEMPTS попыток."""
    вызовы: list = []

    async def сценарий():
        await _стаб_хранилищ(monkeypatch, ЛИНЕЙНАЯ)
        исполнение = await _стаб_исполнения(вызовы)
        monkeypatch.setattr(web_api, "execute_agent_run", исполнение)
        job = await очередь.enqueue(agent_id="a1", actor="u1", kind="pipeline",
                                    payload={"pid": "pl-test", "name": "линейная", "context": ""})
        await очередь.claim("w1")
        await очередь.set_checkpoint(job["id"], _чекпойнт_после_первого_шага(ЛИНЕЙНАЯ["steps"][0]))
        await _убить_воркера(очередь, job["id"])
        await очередь.claim("w2")                       # вторая попытка
        await _убить_воркера(очередь, job["id"])        # и снова смерть
        return await очередь.get(job["id"])

    итог = asyncio.run(сценарий())
    assert итог["status"] == "failed", "вторая смерть должна закрыть задание, а не крутить его вечно"

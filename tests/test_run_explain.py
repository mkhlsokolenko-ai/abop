# -*- coding: utf-8 -*-
"""P0-5 (05.12): объяснение прогона — правило, кандидаты, что ждёт человека, шаг.

Проверяем честность: причина называется из живых сторов (заявка, статус, код отказа),
а не додумывается; отсутствие следа подбора так и называется.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def _чисто(monkeypatch):
    import server.approval_store as ap
    import server.run_queue as rq
    rq._MEM.clear()
    rq._MEM_DISPATCHES.clear()
    monkeypatch.setattr(rq, "FENCING", False)   # объяснение проверяем без гонки попыток
    if hasattr(ap, "_MEM"):
        ap._MEM.clear()
    return rq, ap


def test_очередь_называет_правило_и_место(monkeypatch):
    rq, _ = _чисто(monkeypatch)
    from server import run_explain

    async def m():
        j = await rq.enqueue(agent_id="a1", actor="u1", payload={"источник": "подзадача отдела «audit»"},
                             priority=7)
        out = await run_explain.объяснить_задание(j["id"])
        assert out["правило"]["источник"] == "подзадача отдела «audit»"
        assert out["правило"]["класс"] == "отдел"
        assert "место" in out["следующий_шаг"]
        assert out["кандидаты"]["отклонены"] == [] and out["кандидаты"]["почему_пусто"]
    asyncio.run(m())


def test_ждущее_задание_ведёт_в_заявку(monkeypatch):
    rq, ap = _чисто(monkeypatch)
    from server import run_explain

    async def m():
        j = await rq.enqueue(agent_id="a1", actor="u1", payload={"источник": "прогон отдела"}, priority=3)
        await rq.await_hitl(j["id"], {"шаг": 1})
        з = await ap.создать(job_id=j["id"], kind="subtask", subject="Утвердить письмо клиенту",
                             кем="система")
        out = await run_explain.объяснить_задание(j["id"])
        assert out["статус"] == "awaiting_hitl"
        assert out["ждёт_человека"][0]["id"] == з["approval_id"]
        assert "ждёт ответа человека" in out["следующий_шаг"]
        assert out["ждёт_человека"][0]["ответить"].endswith("/answer")
    asyncio.run(m())


def test_отказ_называет_код_и_повторяемость(monkeypatch):
    rq, _ = _чисто(monkeypatch)
    from server import run_explain
    from server import failure_codes

    async def m():
        j = await rq.enqueue(agent_id="a1", actor="u1", payload={}, priority=5)
        rq._MEM[j["id"]].update({"status": "running", "locked_by": "w1"})  # фенсинг выключен в тесте
        await rq.fail(j["id"], "502 Bad Gateway: upstream", requeue=False)
        out = await run_explain.объяснить_задание(j["id"])
        код = rq._MEM[j["id"]].get("failure_code") or "unknown"
        assert код in out["следующий_шаг"]
        assert ("не повторяется" in out["следующий_шаг"]) == (not failure_codes.retriable(код))
    asyncio.run(m())


def test_след_подбора_показывается_как_есть(monkeypatch):
    rq, _ = _чисто(monkeypatch)
    from server import run_explain

    async def m():
        j = await rq.enqueue(agent_id="a1", actor="u1", priority=5, payload={
            "explain": {"выбран": {"агент": "Аналитик БФТ"}, "отклонены": [{"агент": "Менеджер", "счёт": 0.41}],
                        "почему": ["умение решает, похожесть ранжирует"]}})
        out = await run_explain.объяснить_задание(j["id"])
        assert out["кандидаты"]["выбран"]["агент"] == "Аналитик БФТ"
        assert out["кандидаты"]["отклонены"][0]["агент"] == "Менеджер"
    asyncio.run(m())


def test_прогон_с_триггером_и_стоимостью():
    from server import run_explain, run_store
    run_store._MEM.clear()
    try:
        async def m():
            saved = await run_store.save({"agent_id": "a1", "trigger": {"type": "event", "title": "событие redmine"},
                                          "explain": {"почему": ["правило события"]},
                                          "run_metrics": {"cost": {"rub": 1.25}}})
            out = await run_explain.объяснить_прогон(saved["id"])
            assert out["правило"]["источник"] == "событие redmine"
            assert out["стоимость"]["rub"] == 1.25
            assert out["кандидаты"]["почему"] == ["правило события"]
            assert out["следующий_шаг"] == "прогон завершён"
        asyncio.run(m())
    finally:
        run_store._MEM.clear()

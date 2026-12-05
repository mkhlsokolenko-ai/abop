# -*- coding: utf-8 -*-
"""FR-5 (ADR-089): фенсинг попыток taskId+dispatchId.

Гонка, ради которой это написано: задание уходит в requeue (heartbeat протух),
второй воркер берёт новую попытку — а первый «оживает» и докладывает завершение.
Без фенсинга его UPDATE закрывал ЧУЖУЮ попытку: подзадача отдела выполнилась по
старому прогону, а деньги проводились по новому. Здесь попытка — отдельная сущность
(dispatch), и завершение засчитывается только паре задание+попытка.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def _вкл(monkeypatch):
    import server.run_queue as rq
    monkeypatch.setattr(rq, "FENCING", True)
    rq._MEM.clear()
    rq._MEM_DISPATCHES.clear()
    return rq


def _положить(rq, jid="job-r", actor="u1"):
    rq._MEM[jid] = {"id": jid, "kind": "run", "agent_id": "a", "actor": actor, "dedupe_key": None,
                    "payload": {"user_context": ""}, "checkpoint": None, "status": "queued",
                    "priority": 5, "attempts": 0, "locked_by": None, "heartbeat_at": None,
                    "cancel_requested": False, "run_id": None, "error": None, "group_id": None,
                    "created_at": "2026-11-29T00:00:00+00:00", "started_at": None, "finished_at": None}


async def _claim(rq, worker):
    j = await rq.claim(worker)
    rq.CURRENT_WORKER.set(worker)
    rq.CURRENT_DISPATCH.set((j or {}).get("dispatch_id"))
    return j


def test_валидное_завершение_принимается(monkeypatch):
    rq = _вкл(monkeypatch)
    _положить(rq)

    async def m():
        j = await _claim(rq, "w1")
        assert j.get("dispatch_id"), "claim не выдал попытку"
        await rq.finish(j["id"], "run-1", None)
        assert rq._MEM["job-r"]["status"] == "done"
        d = rq._MEM_DISPATCHES[j["dispatch_id"]]
        assert d["status"] == "settled"
    asyncio.run(m())


def test_гонка_requeue_опоздавший_воркер_не_закрывает_чужое(monkeypatch):
    """Сердце FR-5: попытка w1 протухла → stop_unknown → задание ушло w2;
    поздний finish от w1 — в журнал разногласий, задание живёт своей новой попыткой."""
    rq = _вкл(monkeypatch)
    _положить(rq)

    async def m():
        j1 = await _claim(rq, "w1")
        # имитируем протухание: heartbeat старше STALE_AFTER
        rq._MEM["job-r"]["heartbeat_at"] = "2026-11-01T00:00:00+00:00"
        n = await rq.requeue_stale()
        assert n == 1, "зависшее задание не переложено"
        assert rq._MEM_DISPATCHES[j1["dispatch_id"]]["status"] == "stop_unknown"
        # второй воркер забирает новую попытку
        rq.CURRENT_DISPATCH.set(None)
        j2 = await _claim(rq, "w2")
        assert j2["dispatch_id"] != j1["dispatch_id"]
        # ОПОЗДАВШИЙ w1 докладывает завершение своей попыткой
        rq.CURRENT_WORKER.set("w1")
        rq.CURRENT_DISPATCH.set(j1["dispatch_id"])
        await rq.finish("job-r", "run-stale", None)
        assert rq._MEM["job-r"]["status"] == "running", "устаревший повтор закрыл чужую попытку"
        assert rq._MEM["job-r"]["locked_by"] == "w2"
        # и валидное завершение w2 всё ещё работает
        rq.CURRENT_WORKER.set("w2")
        rq.CURRENT_DISPATCH.set(j2["dispatch_id"])
        await rq.finish("job-r", "run-2", None)
        assert rq._MEM["job-r"]["status"] == "done"
    asyncio.run(m())


def test_двойное_завершение_одной_попытки_отвергается(monkeypatch):
    rq = _вкл(monkeypatch)
    _положить(rq)

    async def m():
        j = await _claim(rq, "w1")
        await rq.finish(j["id"], "run-1", None)
        assert rq._MEM["job-r"]["status"] == "done"
        await rq.finish(j["id"], "run-1-dub", None)   # дубль-клик / повторная доставка
        assert rq._MEM["job-r"]["run_id"] == "run-1", "дубль перезаписал результат"
    asyncio.run(m())


def test_отмена_бросает_попытку(monkeypatch):
    rq = _вкл(monkeypatch)
    _положить(rq, "job-c")

    async def m():
        j = await _claim(rq, "w1")
        rq._MEM["job-c"]["status"] = "awaiting_hitl"   # отмена возможна из ожидания
        await rq.cancel("job-c", admin=True)
        assert rq._MEM_DISPATCHES[j["dispatch_id"]]["status"] == "abandoned"
    asyncio.run(m())


def test_флаг_выключен_поведение_не_меняется(monkeypatch):
    """Без ABOP_DISPATCH_FENCING — прежний путь: попыток нет, finish работает как раньше."""
    rq = _вкл(monkeypatch)
    monkeypatch.setattr(rq, "FENCING", False)
    _положить(rq)

    async def m():
        j = await rq.claim("w1")
        assert not j.get("dispatch_id") and not rq._MEM_DISPATCHES
        await rq.finish(j["id"], "run-x", None)
        assert rq._MEM["job-r"]["status"] == "done"
    asyncio.run(m())


def test_фенсинг_включён_по_умолчанию():
    """P0-1 (05.12): чистая установка не должна зависеть от ручного флага.
    Выключение — осознанный ABOP_DISPATCH_FENCING=0, не тишина по умолчанию."""
    код = (КОРЕНЬ / "server" / "run_queue.py").read_text(encoding="utf-8")
    assert 'os.getenv("ABOP_DISPATCH_FENCING", "1")' in код
    assert "make_interval(secs =>" in код and "make_interval(seqs =>" not in код


def test_задание_без_dispatch_закрывается_только_своим_воркером(monkeypatch):
    """Задание взято до включения фенсинга (dispatch не записан): завершение принимается
    от владельца и НЕ принимается от чужого воркера — иначе опоздавший закрыл бы чужое."""
    rq = _вкл(monkeypatch)
    _положить(rq)

    async def m():
        # захват «старым воркером»: dispatch нет
        rq._MEM["job-r"].update({"status": "running", "locked_by": "w1", "attempts": 1})
        rq.CURRENT_WORKER.set("w2")
        rq.CURRENT_DISPATCH.set(None)
        await rq.finish("job-r", "run-чужой", None)
        assert rq._MEM["job-r"]["status"] == "running", "чужой воркер закрыл задание без dispatch"
        rq.CURRENT_WORKER.set("w1")
        await rq.finish("job-r", "run-свой", None)
        assert rq._MEM["job-r"]["status"] == "done" and rq._MEM["job-r"]["run_id"] == "run-свой"
    asyncio.run(m())


def test_преамбула_попытки_видна_в_контексте():
    """PRD FR-5: воркер получает идентификаторы попытки и границы действий."""
    import server.run_queue as rq
    pre = rq.преамбула_попытки({"id": "job-p", "attempts": 2}, "dsp-abc")
    assert "dsp-abc" in pre and "job-p" in pre and "попытка 2" in pre
    assert "действий сверх задачи не предпринимай" in pre.lower() or "не предпринимай" in pre

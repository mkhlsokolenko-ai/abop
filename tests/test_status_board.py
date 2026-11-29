# -*- coding: utf-8 -*-
"""FR-1 (ADR-092): статусная доска — единый агрегат «нужен человек».

Три канала (десктоп/веб/бот) прежде собирали статус каждый сам; здесь — одна
ручка. Правило FR-1: «ждёт человека» = видимый запрос (заявка/возврат/эскалация),
не эвристика.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def test_доска_считает_заявки_возвраты_и_работу(monkeypatch):
    from server import approval_store, dept_tasks, run_queue, status_board

    async def _заявки(только):
        return [{"approval_id": "APR-1", "job_id": "job-1", "subtask_id": "s1",
                 "subject": "проводка док. № 412", "expires_at": "2026-11-29T14:30:00+00:00"}]

    ЗАДАЧИ = [{"id": "t1", "отдел": "finance", "текст": "сверка", "статус": "в работе",
               "создал": "x", "подзадач": 2, "по_статусу": {}, "created_at": "2026-11-29"}]

    async def _задачи_отдела(fam, limit=50):
        return ЗАДАЧИ if fam == "finance" else []

    async def _подзадачи(tid):
        return [{"id": "s1", "task_id": "t1", "вид": "Ранжирование", "навык": "n",
                 "агент": "a", "прогон": "job-1", "попытка": 1, "статус": "возврат",
                 "причины": ["выход не структурирован"]},
                {"id": "s2", "task_id": "t1", "вид": "Первопричины", "навык": "n2",
                 "агент": "a", "прогон": "job-2", "попытка": 2, "статус": "эскалация",
                 "причины": ["попытки исчерпаны"]}]

    async def _джобы(actor=None, limit=50):
        return [{"id": "job-1", "agent_id": "svershik.v4", "status": "running",
                 "finished_at": None, "failure_code": ""},
                {"id": "job-9", "agent_id": "auditor.v13", "status": "queued",
                 "finished_at": None, "failure_code": ""}]

    monkeypatch.setattr(approval_store, "список", _заявки)
    monkeypatch.setattr(dept_tasks, "задачи_отдела", _задачи_отдела)
    monkeypatch.setattr(dept_tasks, "подзадачи", _подзадачи)
    monkeypatch.setattr(run_queue, "list_jobs", _джобы)

    д = asyncio.run(status_board.собрать())
    # заявка (по job-1 → подзадача s1 → finance) + возврат s1 + эскалация s2 = 3 в finance
    assert д["нужен_человек"]["всего"] == 3, д["нужен_человек"]
    assert д["нужен_человек"]["по_отделам"].get("finance") == 3
    что = sorted(x["что"] for x in д["нужен_человек"]["детали"])
    assert any("заявка" in x for x in что) and any("возврат" in x for x in что) \
        and any("эскалация" in x for x in что), что
    assert д["работает"]["всего"] == 2
    assert д["работает"]["по_агентам"].get("svershik.v4") == 1
    assert "FR-1" in д["правило"]


def test_эвристика_не_считается_ожиданием(monkeypatch):
    """«Ждёт человека» — только видимый запрос. Выполненная подзадача и задание
    в работе НЕ попадают в нужный-человеку, сколько бы их ни было."""
    from server import approval_store, dept_tasks, run_queue, status_board

    async def _пусто(*a, **kw):
        return []

    async def _подзадачи(tid):
        return [{"id": "s9", "task_id": "t9", "вид": "в", "навык": "n", "агент": "a",
                 "прогон": "job-9", "попытка": 1, "статус": "выполнено", "причины": []}]

    async def _задачи_отдела(fam, limit=50):
        return [{"id": "t9", "отдел": "audit", "текст": "x", "статус": "в работе",
                 "создал": "x", "подзадач": 1, "по_статусу": {}, "created_at": "2026-11-29"}] if fam == "audit" else []

    async def _джобы(actor=None, limit=50):
        return [{"id": "job-9", "agent_id": "a", "status": "running",
                 "finished_at": None, "failure_code": ""}]

    monkeypatch.setattr(approval_store, "список", _пусто)
    monkeypatch.setattr(dept_tasks, "задачи_отдела", _задачи_отдела)
    monkeypatch.setattr(dept_tasks, "подзадачи", _подзадачи)
    monkeypatch.setattr(run_queue, "list_jobs", _джобы)
    д = asyncio.run(status_board.собрать())
    assert д["нужен_человек"]["всего"] == 0, "выполненное/работающее попало в «нужен человек»"
    assert д["работает"]["всего"] == 1

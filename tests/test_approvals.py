# -*- coding: utf-8 -*-
"""FR-2 + FR-3 (ADR-086/087): событийная DoD-проверка и заявки со сроком.

Две беды, ради которых это написано:
1. Статус подзадачи двигался только открытием карточки задачи — задание завершалось
   ночью, а подзадача до утра висела «в очереди», и пульт врал (FR-2).
2. HITL-заявка не имела ни срока, ни защиты от дубля: могла висеть вечно, а второй
   клик в другом канале становился вторым решением; подзадачи отделов заявок не
   имели вовсе (FR-3).
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def test_первый_ответ_побеждает():
    """Два ответа по одной заявке: побеждает первый, второй получает None — не отказ
    тем же исходом, не переворот решения."""
    from server import approval_store
    з = asyncio.run(approval_store.создать(job_id="job-1", subtask_id="sub-1",
                                           kind="subtask", subject="проводка", кем="тест",
                                           ttl=3600, payload={}))
    первый = asyncio.run(approval_store.ответить(з["approval_id"], "approve", "Иванова"))
    assert первый and первый.get("answer") == "approve"
    второй = asyncio.run(approval_store.ответить(з["approval_id"], "deny", "Петров"))
    assert второй is None, "второй ответ повлиял на решение — дубль не защищён"
    третий = asyncio.run(approval_store.ответить(з["approval_id"], "approve", "Сидоров"))
    assert третий is None


def test_создание_идемпотентно():
    """Повторное событие ожидания не плодит вторую очередь по тому же заданию."""
    from server import approval_store
    a = asyncio.run(approval_store.создать(job_id="job-2", kind="subtask", subject="x", кем="т"))
    b = asyncio.run(approval_store.создать(job_id="job-2", kind="subtask", subject="x", кем="т"))
    assert a["approval_id"] == b["approval_id"], "одному заданию — одна открытая заявка"


def test_просрочка_отменяет_подзадачу_и_не_трогает_действие(monkeypatch):
    """Истёкшая заявка: подзадача отменена с причиной, действие осталось заблокировано
    (в причине сказано прямо), новая заявка — возможна."""
    from server import approval_store, dept_tasks
    обновлено: list[tuple] = []

    async def _обнов(sid, **поля):
        обновлено.append((sid, поля.get("статус"), поля.get("причины")))
        return {"id": sid, **поля}

    async def _rec(*a, **kw):
        pass

    # monkeypatch, не прямое присваивание: иначе мок утекает в соседние тесты набора
    # (поймано полным прогоном: tenancy/orchestrator падали только после approvals)
    monkeypatch.setattr(dept_tasks, "обновить_подзадачу", _обнов)
    monkeypatch.setattr(approval_store.audit_store, "record", _rec)
    з = asyncio.run(approval_store.создать(job_id="job-3", subtask_id="sub-3",
                                           kind="subtask", subject="y", кем="т", ttl=1))
    import time as _t
    _t.sleep(1.2)
    вышли = asyncio.run(approval_store.закрыть_просроченные())
    assert any(x["approval_id"] == з["approval_id"] for x in вышли), "истёкшая не закрылась"
    assert обновлено and обновлено[0][0] == "sub-3" and обновлено[0][1] == "отменена"
    причины = " ".join(str(п) for п in (обновлено[0][2] or []))
    assert "истёк" in причины and "заблокированным" in причины, "причина не называет судьбу действия"


def test_событие_завершения_двигает_дод_сразу(monkeypatch):
    """FR-2: on_done воркера находит подзадачу по прогону и проверяет её DoD немедленно."""
    from server import supervisor
    проверено: list[str] = []

    async def _по_прогону(job_id):
        return [{"id": "sub-9", "task_id": "t", "вид": "в", "критерии": [], "навык": "n",
                 "агент": "a", "прогон": job_id, "попытка": 1, "статус": "в очереди", "причины": []}]

    async def _проверить(под):
        проверено.append(под["id"])
        return dict(под, статус="выполнено")

    monkeypatch.setattr(supervisor.dept_tasks, "подзадачи_по_прогону", _по_прогону)
    monkeypatch.setattr(supervisor, "проверить_подзадачу", _проверить)
    asyncio.run(supervisor.событие_завершения({"id": "job-9"}))
    assert проверено == ["sub-9"], "DoD не проверен по событию завершения"


def test_событие_ожидания_открывает_заявку(monkeypatch):
    """FR-3 интеграция: задание встало на HITL — у подзадачи появилась заявка со сроком."""
    from server import approval_store, supervisor

    async def _по_прогону(job_id):
        return [{"id": "sub-10", "task_id": "t", "вид": "Ранжирование", "критерии": [],
                 "навык": "n", "агент": "a", "прогон": job_id, "попытка": 1,
                 "статус": "в очереди", "причины": []}]

    monkeypatch.setattr(supervisor.dept_tasks, "подзадачи_по_прогону", _по_прогону)
    asyncio.run(supervisor.событие_ожидания({"id": "job-10"}))
    открытые = asyncio.run(approval_store.список(True))
    assert any(з["job_id"] == "job-10" and з["subtask_id"] == "sub-10" for з in открытые), \
        "заявка со сроком не открыта по событию ожидания"

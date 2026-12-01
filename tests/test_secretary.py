# -*- coding: utf-8 -*-
"""«Меморандум секретаря» (бэклог S–M, 01.12): карточка эскалации отдела одним документом.

Главные гарантии: секретарь ничего не решает и не добавляет своего мнения — только читает
живые сторы; каждая строка «против» несёт источник (меморандум без источника — то же
галлюцинирование, за которое аудитор штрафует агентов); «за» — молчание наблюдателей;
вердикт детерминирован наполнением (конфликт > против > за); чужой отдел — 403.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

АНАЛИТ = {"sub": "u2", "name": "аналитик", "roles": ["analyst"], "level": "analyst",
          "department": "finance"}


def _стабы(monkeypatch, *, ncr=(), расхождения=(), записи=(), подзадачи=(), заявки=(), ика=74.4):
    """Все источники наблюдателей — по сценарию теста. `записи` — записи доски СЫРЫЕ:
    споры доска выводит сама (contradictions), стаб скармливает ей вход, как живой стор."""
    from server import approval_store, blackboard, dept_tasks, ika, methodology, ncr_store

    async def _ncr(отдел, статус="открыто"):
        return list(ncr)

    async def _сверка(отдел):
        return {"расхождения": list(расхождения)}

    async def _load(scope, include_stale=False, слой=""):
        return list(записи)

    async def _ика(family, дней=30):
        return {"ика": ика}

    async def _задачи_отдела(отдел, limit=100):
        return [{"id": "t1", "отдел": отдел}] if подзадачи else []

    async def _подзадачи(tid):
        return list(подзадачи)

    async def _заявки(открытые):
        return list(заявки)

    monkeypatch.setattr(ncr_store, "список", _ncr)
    monkeypatch.setattr(methodology, "сверка_отдела", _сверка)
    monkeypatch.setattr(blackboard, "load", _load)
    monkeypatch.setattr(ika, "ика", _ика)
    monkeypatch.setattr(dept_tasks, "задачи_отдела", _задачи_отдела)
    monkeypatch.setattr(dept_tasks, "подзадачи", _подзадачи)
    monkeypatch.setattr(approval_store, "список", _заявки)


def test_против_несёт_источник_а_молчание_это_за(monkeypatch):
    from server import secretary
    _стабы(monkeypatch,
           ncr=[{"тип": "семантика", "предмет": "r9|семантика",
                 "что_нарушено": "вывод расходится с исходными данными доски",
                 "источник": "доска run-r9; сверка моделью test-model", "тяжесть": "высокая"}],
           расхождения=[{"тип": "не_соответствует", "пункт": "[1][01][001]",
                         "причина": "регламент требует «да», конфигурация — «нет»"}])
    м = asyncio.run(secretary.меморандум("audit"))
    assert м["вердикт"] == "против", "есть несоответствия — документ не может быть «за»"
    ауд = [x for x in м["против"] if x["кто"] == "аудитор качества"]
    мет = [x for x in м["против"] if x["кто"] == "методолог"]
    assert ауд and "доска run-r9" in ауд[0]["источник"], "строка «против» без источника — голословна"
    assert мет and "[1][01][001]" in мет[0]["источник"]
    assert not [x for x in м["за"] if x["кто"] in ("аудитор качества", "методолог")], (
        "наблюдатель сказал «против» — его молчание не может быть «за» в том же документе")
    assert м["за"] and м["за"][0]["кто"] == "доска", "доска молчит — это «за»"


def test_конфликт_сильнее_против(monkeypatch):
    from server import secretary
    # две ветви положили разное под одним ключом — доска обязана вывести спор сама
    _стабы(monkeypatch,
           ncr=[{"тип": "формат", "что_нарушено": "выход не структурирован", "источник": "x"}],
           записи=[{"key": "сверка-1с", "value": {"счёт": "4021", "сумма": "0"}, "author": "ветвь-1"},
                   {"key": "сверка-1с", "value": {"счёт": "4021", "сумма": "62400"}, "author": "ветвь-2"}])
    м = asyncio.run(secretary.меморандум("finance"))
    assert м["вердикт"] == "конфликт"
    с = м["конфликт"][0]
    assert с["ключ"] == "сверка-1с" and "сумма" in с["поля"], "спор обязан назвать поле расхождения"
    assert sorted(с["авторы"]) == ["ветвь-1", "ветвь-2"], "спор без спорщиков — не спор"


def test_тишина_наблюдателей_это_за_и_решать_вам_из_эскалаций(monkeypatch):
    from server import secretary
    _стабы(monkeypatch,
           подзадачи=[{"id": "p1", "task_id": "t1", "статус": "эскалация", "вид": "проверка счёта",
                       "причины": ["нет исполнителя с навыком"], "прогон": "r5"}],
           заявки=[{"approval_id": "a1", "subject": "провести документ", "job_id": "r5"}])
    м = asyncio.run(secretary.меморандум("finance"))
    assert м["вердикт"] == "за" and len(м["за"]) == 3, "все наблюдатели молчат — «за» от каждого"
    assert {ж["что"] for ж in м["решать_вам"]} == {"эскалация", "заявка подтверждения"}, (
        "эскалация подзадачи и заявка отдела обязаны попасть в «решать вам»")


def test_заявка_чужого_отдела_не_попадает_в_меморандум(monkeypatch):
    """Заявка приписывается отделу через подзадачу её прогона: подзадачи нет — заявка
    ничья, попадать в меморандум отдела она не может."""
    from server import secretary
    _стабы(monkeypatch, подзадачи=[{"id": "p1", "task_id": "t1", "статус": "выполнено"}],
           заявки=[{"approval_id": "a1", "subject": "чужая заявка", "job_id": "r99"}])
    м = asyncio.run(secretary.меморандум("finance"))
    assert м["решать_вам"] == []


def test_ручка_чужой_отдел_403(monkeypatch):
    import pytest
    from fastapi import HTTPException
    from server import secretary as _S   # локальный import ручки берёт атрибут пакета — патчим его
    from server.routes import departments as D

    async def _никогда(*a, **kw):
        raise AssertionError("чужой отдел не должен был читаться")

    monkeypatch.setattr("server.secretary",
                        type("S", (), {"меморандум": staticmethod(_никогда)}))
    with pytest.raises(HTTPException) as ex:
        asyncio.run(D.dept_memorandum("audit", АНАЛИТ))   # аналитик finance
    assert ex.value.status_code == 403

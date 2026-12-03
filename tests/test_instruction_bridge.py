# -*- coding: utf-8 -*-
"""Мост методолог→супервайзер (саморекурсия, шаги 5–8): правка инструкции агента из заявки
патруля «назначение» — детерминированный дифф, HITL-применение, guard осцилляции по ИКА.

Три вещи, которые обязаны быть верными:
1. warn добавляет недостающие навыки роли, crit приводит граф к роли целиком — ничего не
   выдумывается, дифф читается из вердикта аудита назначения;
2. применение = новая версия агента через врата назначения, прежняя в Лимбе — атрибуция
   «супервайзер · подтвердил: человек» сохранена;
3. две применённые правки без роста ИКА — третья не делается, эскалация человеку.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def _агент(graph: dict, family: str = "audit", role: str = "auditor") -> dict:
    return {"id": "t.v1", "name": "тест", "contract_audit_id": "t", "status": "deployed",
            "autonomy_max": "A1", "graph": graph, "family": family, "role": role,
            "transitions": [], "source": "authored"}


def test_дифф_warn_добавляет_недостающие():
    """warn «не хватает навыков роли»: правка — только добавление, чужие узлы не трогаем."""
    from server import instruction
    агент = _агент({"nodes": [{"id": "n-a", "kind": "skill", "skill": "a"}],
                    "edges": [{"from": "n-a", "to": "n-a"}]})
    вердикт = {"серьёзность": "warn", "отсутствуют": ["b"], "лишние": []}
    правка = asyncio.run(instruction.дифф_назначения(агент, вердикт))
    assert правка, "warn с недостающими навыками обязан дать правку"
    assert правка["дифф"]["добавлены"] == ["b"] and правка["дифф"]["убраны"] == []
    навыки = {n["skill"] for n in правка["граф"]["nodes"]}
    assert навыки == {"a", "b"}, "исходные узлы сохранены, недостающие добавлены"
    assert правка["граф"]["edges"], "рёбра между живыми узлами сохранены"


def test_дифф_crit_приводит_к_роли():
    """crit «агент делает чужую работу»: граф = объявленная роль целиком, чужие навыки убраны."""
    from server import instruction
    агент = _агент({"nodes": [{"id": "n-x", "kind": "skill", "skill": "x"},
                              {"id": "n-y", "kind": "skill", "skill": "y"}],
                    "edges": [{"from": "n-x", "to": "n-y"}]})
    вердикт = {"серьёзность": "crit", "отсутствуют": ["a", "b"], "лишние": ["x", "y"]}
    правка = asyncio.run(instruction.дифф_назначения(агент, вердикт))
    assert правка, "crit обязан давать правку к объявленной роли"
    навыки = {n["skill"] for n in правка["граф"]["nodes"]}
    assert навыки == {"a", "b"}, "чужая работа из графа ушла"
    assert правка["дифф"]["убраны"] == ["x", "y"] and правка["дифф"]["добавлены"] == ["a", "b"]
    assert not правка["граф"]["edges"], "рёбра в удалённые узлы не переживают правку"


def test_дифф_ok_и_пустой_вердикт_не_правятся():
    """ok не правится; warn без недостающих и вердикт без эталона роли — None, заявку читает человек."""
    from server import instruction
    агент = _агент({"nodes": [], "edges": []})
    assert asyncio.run(instruction.дифф_назначения(агент, {"серьёзность": "ok"})) is None
    assert asyncio.run(instruction.дифф_назначения(
        агент, {"серьёзность": "warn", "отсутствуют": [], "лишние": ["x"]})) is None
    assert asyncio.run(instruction.дифф_назначения(
        агент, {"серьёзность": "crit", "отсутствуют": [], "лишние": []})) is None


def test_применение_версия_лимб_и_закрытие_заявки(monkeypatch):
    """Применение подтверждённой правки: новая версия deployed, прежняя retired, атрибуция
    сохранена, HITL-заявка закрыта approve. Врата назначения: crit-результат правки — отказ."""
    from server import agent_store, approval_store, assignment_audit, instruction, ika

    async def _ика(family, дней=30):
        return {"ика": None}

    monkeypatch.setattr(ika, "ика", _ика)

    async def _мок_проверка(graph, family, role):
        return {"ok": True, "серьёзность": "ok", "причина": "", "отсутствуют": [], "лишние": []}

    monkeypatch.setattr(assignment_audit, "проверка", _мок_проверка)
    граф = {"nodes": [{"id": "n-a", "kind": "skill", "skill": "a"}], "edges": []}
    агент = asyncio.run(agent_store.save(
        name="тест", audit_id="apply-case", version=1, graph=граф, autonomy_max="A1",
        created_by="тест", family="audit", role="auditor", source="authored"))
    asyncio.run(agent_store.set_status(агент["id"], "deployed"))

    новый_граф = {"nodes": граф["nodes"] + [{"id": "n-b", "kind": "skill", "skill": "b"}],
                  "edges": []}
    правка = asyncio.run(instruction.создать(
        отдел="audit", агент=агент["id"], причина="не хватает навыков роли",
        дифф={"добавлены": ["b"], "убраны": []}, граф=новый_граф, кем="супервайзер · мост"))
    assert правка["статус"] == "ждёт подтверждения" and правка["approval_id"]

    итог = asyncio.run(instruction.применить(правка["id"], "Иванова"))
    assert итог.get("применено"), итог
    новая = asyncio.run(agent_store.get(итог["новая_версия"]))
    старая = asyncio.run(agent_store.get(агент["id"]))
    assert новая["status"] == "deployed" and новая["version"] == 2
    assert "подтвердил: Иванова" in новая["created_by"], "атрибуция подтверждения потеряна"
    assert старая["status"] == "retired", "прежняя версия должна уйти в Лимб"
    з = [з for з in asyncio.run(approval_store.список(False)) if з["approval_id"] == правка["approval_id"]][0]
    assert з["status"] == "answered" and з["answer"] == "approve"
    повтор = asyncio.run(instruction.применить(правка["id"], "Петров"))
    assert not повтор.get("применено"), "вторая попытка применить решённую правку"


def test_guard_осцилляции_две_правки_без_роста(monkeypatch):
    """Две применённые правки, ИКА не вырос — стоп; вырос или нечем мерить — едем дальше."""
    from server import instruction, ika

    def _ика(значение):
        async def _м(family, дней=30):
            return {"ика": значение}
        return _м

    # две применённые правки одного агента с ика_до=80
    for i, eid in enumerate(("ins-g1", "ins-g2")):
        instruction._MEM.append({
            "id": eid, "отдел": "audit", "агент": "ag-g", "заявка_тип": "назначение",
            "причина": "x", "дифф": {}, "граф_новый": {}, "статус": "применена",
            "версия": i + 1, "ика_до": 80.0, "approval_id": "", "created_by": "тест",
            "created_at": "2026-12-02T10:0%d:00" % i, "answered_by": "т", "answered_at": None})
    monkeypatch.setattr(ika, "ика", _ика(75.0))
    стоп = asyncio.run(instruction.осцилляция("ag-g", "audit"))
    assert стоп["стоп"], "две правки без роста ИКА обязаны останавливать третью"
    monkeypatch.setattr(ika, "ика", _ика(85.0))
    дальше = asyncio.run(instruction.осцилляция("ag-g", "audit"))
    assert not дальше["стоп"]
    monkeypatch.setattr(ika, "ика", _ика(None))
    слепо = asyncio.run(instruction.осцилляция("ag-g", "audit"))
    assert not слепо["стоп"], "ИКА нет — осцилляцию не видно, отдел не теряет право на починку"


def test_решено_по_заявке_применяет_и_отклоняет(monkeypatch):
    """Продолжение ответа HITL (kind=instruction): approve разворачивает новую версию,
    deny оставляет агента как есть; посторонний approval_id — честное «правки нет»."""
    from server import agent_store, approval_store, assignment_audit, instruction, ika

    async def _ика(family, дней=30):
        return {"ика": None}

    async def _проверка(graph, family, role):
        return {"ok": True, "серьёзность": "ok", "причина": "", "отсутствуют": [], "лишние": []}

    monkeypatch.setattr(ika, "ика", _ика)
    monkeypatch.setattr(assignment_audit, "проверка", _проверка)
    граф = {"nodes": [{"id": "n-a", "kind": "skill", "skill": "a"}], "edges": []}
    агент = asyncio.run(agent_store.save(
        name="решено", audit_id="decide-case", version=1, graph=граф, autonomy_max="A1",
        created_by="тест", family="audit", role="auditor", source="authored"))
    asyncio.run(agent_store.set_status(агент["id"], "deployed"))
    правка = asyncio.run(instruction.создать(
        отдел="audit", агент=агент["id"], причина="тест продолжения",
        дифф={"добавлены": ["b"], "убраны": []},
        граф={"nodes": граф["nodes"] + [{"id": "n-b", "kind": "skill", "skill": "b"}], "edges": []},
        кем="супервайзер · мост"))

    итог = asyncio.run(instruction.решено(правка["approval_id"], "deny", "Иванова"))
    assert итог.get("отклонено"), итог
    after = asyncio.run(instruction.взять(правка["id"]))
    assert after["статус"] == "отклонена"
    живой = asyncio.run(agent_store.get(агент["id"]))
    assert живой["status"] == "deployed" and живой["version"] == 1, "deny не трогает агента"

    чужое = asyncio.run(instruction.решено("APR-неттакого", "approve", "Иванова"))
    assert чужое.get("почему"), "посторонний approval_id обязан честно сказать «правки нет»"


def test_мост_из_патруля_в_правки(monkeypatch):
    """Мост: заявка патруля «назначение» становится правкой супервайзера с HITL-заявкой;
    дедуп не плодит вторую очередь на того же агента; прочие типы заявок не трогаются."""
    from server import agent_store, assignment_audit, ika, methodology, supervisor

    async def _ика(family, дней=30):
        return {"ика": None}

    monkeypatch.setattr(ika, "ика", _ика)

    граф = {"nodes": [{"id": "n-x", "kind": "skill", "skill": "x"}], "edges": []}
    агент = asyncio.run(agent_store.save(
        name="мост", audit_id="bridge-case", version=1, graph=граф, autonomy_max="A1",
        created_by="тест", family="audit", role="auditor", source="authored"))
    asyncio.run(agent_store.set_status(агент["id"], "deployed"))

    async def _патруль(отделы=None):
        return {"заявки": [
            {"тип": "назначение", "агент": агент["id"], "серьёзность": "warn",
             "причина": "не хватает навыков роли"},
            {"тип": "качество", "причина": "открытый NCR"},],
            "счёт": {"назначение": 1, "качество": 1}, "всего": 2}

    async def _проверка(graph, family, role):
        return {"ok": False, "серьёзность": "warn", "причина": "не хватает навыков роли: b",
                "отсутствуют": ["b"], "лишние": []}

    async def _суп(отдел, actor="система"):
        return {"id": "sup-mock", "name": "Супервайзер отдела"}

    monkeypatch.setattr(methodology, "патруль", _патруль)
    monkeypatch.setattr(assignment_audit, "проверка", _проверка)
    monkeypatch.setattr(supervisor, "супервайзер_отдела", _суп)

    итог = asyncio.run(methodology.мост(actor="тест"))
    assert len(итог["создано"]) == 1, "заявка назначения обязана стать правкой"
    assert not итог["остановлено_guard"] and len(итог["пропущено"]) == 0
    правка = итог["создано"][0]
    assert правка["агент"] == агент["id"] and правка["дифф"]["добавлены"] == ["b"]

    повтор = asyncio.run(methodology.мост(actor="тест"))
    assert len(повтор["создано"]) == 1 and повтор["создано"][0]["дубликат"], \
        "повторный мост не плодит вторую очередь на того же агента"


def test_дифф_ростера_объявляет_роль_по_живому_графу():
    """Автохилл «роль не объявлена в ростере»: навыки роли = навыки живого графа агента,
    не копия похожей чужой роли. Без навыков или без имени роли — None, заявку читает человек."""
    from server import instruction
    агент = _агент({"nodes": [{"id": "n-a", "kind": "skill", "skill": "a"},
                              {"id": "n-b", "kind": "skill", "skill": "b"}], "edges": []},
                   role="auditor-1c")
    вердикт = {"серьёзность": "warn", "отсутствуют": [], "лишние": [],
               "фактическая_семья": "finance", "фактическая_роль": "auditor-1c",
               "причина": "роль «auditor-1c» отдела «audit» в ростере не объявлена"}
    правка = asyncio.run(instruction.дифф_ростера(агент, вердикт))
    assert правка and правка["дифф"]["ростер"] == {"auditor-1c": ["a", "b"]}, \
        "навыки объявляемой роли — из графа агента, в стабильном порядке"
    assert правка["граф"] == {}, "граф агента ростер-правка не меняет"
    пустой = _агент({"nodes": [], "edges": []}, role="")
    assert asyncio.run(instruction.дифф_ростера(пустой, вердикт)) is None


def test_применение_ростер_правки_объявляет_роль(monkeypatch):
    """Применение ростер-правки: роль появляется в members семьи, соседние роли не тронуты,
    заявка HITL закрыта approve, агент не тронут (версия/статус на месте)."""
    from server import agent_store, families_store, instruction, ika

    async def _ика(family, дней=30):
        return {"ика": None}

    monkeypatch.setattr(ika, "ика", _ика)
    asyncio.run(families_store.save("audit", {"title": "Аудит", "kind": "business",
                                              "members": {"auditor": ["Аудитор", ["a"]]}},
                                    editor="тест"))
    граф = {"nodes": [{"id": "n-x", "kind": "skill", "skill": "x"}], "edges": []}
    агент = asyncio.run(agent_store.save(
        name="ростер", audit_id="roster-case", version=7, graph=граф, autonomy_max="A1",
        created_by="тест", family="audit", role="auditor-1c", source="authored"))
    asyncio.run(agent_store.set_status(агент["id"], "deployed"))

    правка = asyncio.run(instruction.создать(
        отдел="audit", агент=агент["id"], причина="роль не объявлена в ростере отдела",
        дифф={"ростер": {"auditor-1c": ["x"]}}, граф={}, кем="супервайзер · мост",
        заявка_тип="ростер"))
    assert правка["approval_id"], "ростер-правка обязана идти через HITL"

    итог = asyncio.run(instruction.применить(правка["id"], "Иванова"))
    assert итог.get("применено"), итог
    fam = asyncio.run(families_store.get("audit"))
    assert fam["members"]["auditor-1c"][1] == ["x"], "роль объявлена в ростере"
    assert fam["members"]["auditor"] == ["Аудитор", ["a"]], "соседние роли не тронуты"
    живой = asyncio.run(agent_store.get(агент["id"]))
    assert живой["status"] == "deployed" and живой["version"] == 7, \
        "ростер-правка не трогает агента и его версии"
    после = asyncio.run(instruction.взять(правка["id"]))
    assert после["статус"] == "применена" and после["answered_by"] == "Иванова"
    снова = asyncio.run(instruction.применить(правка["id"], "Петров"))
    assert not снова.get("применено"), "вторая попытка применить решённую правку"


def test_мост_необъявленная_роль_даёт_ростер_правку(monkeypatch):
    """Мост: вердикт «роль не объявлена в ростере своей семьи» (warn без отсутствующих,
    с фактической семьёй) больше не пропуск — строится ростер-правка с HITL-заявкой."""
    from server import agent_store, assignment_audit, ika, methodology, supervisor

    async def _ика(family, дней=30):
        return {"ика": None}

    monkeypatch.setattr(ika, "ика", _ика)

    граф = {"nodes": [{"id": "n-x", "kind": "skill", "skill": "x"}], "edges": []}
    агент = asyncio.run(agent_store.save(
        name="необъявленная роль", audit_id="roster-bridge", version=13, graph=граф,
        autonomy_max="A1", created_by="тест", family="audit", role="auditor-1c",
        source="authored"))
    asyncio.run(agent_store.set_status(агент["id"], "deployed"))

    async def _патруль(отделы=None):
        return {"заявки": [{"тип": "назначение", "агент": агент["id"],
                            "серьёзность": "warn", "причина": "роль не объявлена"}],
                "счёт": {"назначение": 1}, "всего": 1}

    async def _проверка(graph, family, role):
        return {"ok": False, "серьёзность": "warn", "причина": "роль не объявлена",
                "отсутствуют": [], "лишние": [], "фактическая_семья": "finance",
                "фактическая_роль": "auditor-1c"}

    async def _суп(отдел, actor="система"):
        return {"id": "sup-mock", "name": "Супервайзер отдела"}

    monkeypatch.setattr(methodology, "патруль", _патруль)
    monkeypatch.setattr(assignment_audit, "проверка", _проверка)
    monkeypatch.setattr(supervisor, "супервайзер_отдела", _суп)

    итог = asyncio.run(methodology.мост(actor="тест"))
    assert len(итог["создано"]) == 1 and not итог["пропущено"], итог
    правка = итог["создано"][0]
    assert правка["дифф"]["ростер"] == {"auditor-1c": ["x"]}, \
        "навыки роли — из живого графа агента"

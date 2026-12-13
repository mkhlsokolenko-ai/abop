# -*- coding: utf-8 -*-
"""П5 «методолог-цикл»: до правки правила видны ЗАВИСИМЫЕ, откат несёт основание.

Версии, конверт правил прогона и сухой прогон уже живут (rules_store, run_exec, dryrun).
Здесь — два недостающих звена: реверс-лукап «кто применяет набор» (навыки по data-need,
агенты по узлам-источникам, рецепты, которые кормят предмет) и причина отката в аудите.
Пустой список зависимых — честный ответ: правило никто не кормит, и это первый вопрос
к правке, а не её повод.
"""
from __future__ import annotations

import asyncio
import pathlib
import sys

import pytest

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

from cli import ape  # noqa: E402  (тот же модуль, что у routes: from cli import ape)
from server.routes import rules as routes  # noqa: E402

МГР = {"name": "методолог", "sub": "m1", "department": "*", "level": "manager"}


@pytest.fixture()
def стенд(monkeypatch):
    агенты = [{
        "id": "ag-bank", "name": "Агент банковских выписок", "family": "finance",
        "graph": {"nodes": [
            {"id": "s1", "kind": "source", "entity": "bank_statement"},
            {"id": "s2", "kind": "source", "entity": "transaction"}]},
    }, {
        "id": "ag-audit", "name": "Сверщик", "family": "finance",
        "graph": {"nodes": [{"id": "s3", "kind": "source", "entity": "doc1c"}]},
    }]

    async def _агенты(*a, **k):
        return агенты

    monkeypatch.setattr("server.agent_store.list_for", _агенты)

    рецепты = [
        {"id": "oddc_bank", "entity": "bank_statement", "adapter": "bank", "system_id": ""},
        {"id": "oddc_transactions", "entity": "transaction", "adapter": "json", "system_id": ""},
    ]
    monkeypatch.setattr(ape, "data_recipes_cards", lambda: рецепты)
    return monkeypatch


def _зависимые(rid):
    return asyncio.run(routes.rule_dependents(rid, "", МГР))


def test_зависимые_банка_навыки_агенты_рецепты(стенд):
    """Набор bank-base: предмет bank_statement — его читает агент выписок и кормит рецепт."""
    з = _зависимые("bank-base")
    assert з["предмет"] == "bank_statement"
    агенты = {а["id"] for а in з["агенты"]}
    assert агенты == {"ag-bank"}, "агент по узлу-источнику сущности"
    assert {р["рецепт"] for р in з["рецепты"]} == {"oddc_bank"}, "рецепт, кормящий предмет"
    # скилл читает сущность? у демо-скиллов data-need описан в коде — просто не падаем:
    assert isinstance(з["навыки"], list) and з["итог"] >= 1


def test_зависимые_чужого_предмета_пусты_но_честны(стенд):
    з = _зависимые("audit1c-nsi")          # предмет ref1c: ни агент, ни рецепт его не читают
    assert з["агенты"] == [] and з["рецепты"] == []


def test_зависимые_несуществующего_набора_не_падают(стенд):
    з = _зависимые("нет-такого-набора")
    assert з["предмет"] == "" and з["итог"] == 0


@pytest.fixture(autouse=True)
def _аудит(monkeypatch):
    записано = []

    async def _rec(кто, что, объект, детали=None, **kw):
        записано.append((что, объект, детали or {}))

    monkeypatch.setattr("server.audit_store.record", _rec)
    return записано


@pytest.fixture()
def правка():
    """Правка набора в общем разрезе — чтобы было что снимать."""
    набор = ape.набор_из_пакета("audit1c-nsi")
    asyncio.run(routes.rule_save("audit1c-nsi", {"family": "", "набор": набор}, МГР))
    return набор


def test_откат_несёт_основание_в_аудите(стенд, _аудит, правка):
    """П5: причина отката — единственный след «почему вернулись», истории тел нет."""
    r = asyncio.run(routes.rule_revert(
        "audit1c-nsi", {"family": "", "причина": "правило D1 ловит легитимные ВГО"}, u=МГР))
    assert r["снято"]
    запись = next(з for з in _аудит if з[0] == "data.rules.revert")
    assert запись[2]["причина"] == "правило D1 ловит легитимные ВГО"
    assert "снято" in запись[2] and запись[2]["семья"] == "общий"


def test_откат_без_причины_честно_говорит_не_названа(стенд, _аудит, правка):
    asyncio.run(routes.rule_revert("audit1c-nsi", {"family": ""}, u=МГР))
    запись = next(з for з in _аудит if з[0] == "data.rules.revert")
    assert запись[2]["причина"] == "не названа"

# -*- coding: utf-8 -*-
"""F10 «Недостаточно данных»: честный отказ ≠ тишина.

Правило объявляет «исход: нельзя_проверить» и «нужен» (что запросить и у кого) — движок
переносит их в находку, раннер метит её видом «нельзя_проверить» и считает отдельно от
расхождений, а прогон превращает отказ в ЗАЯВКУ «запрос материала» (канал material, контур
HITL тот же). Отказ без «нужен» не проходит статическую проверку набора: «не знаем, чего
просить» — это дыра, а не отказ. Повторный прогон не плодит вторую заявку на то же
недостающее.
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import sys

import pytest

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

import ape  # noqa: E402
import checks  # noqa: E402
from server import hitl_store  # noqa: E402
from server.run_exec import _material_requests  # noqa: E402

ПРАВИЛА = КОРЕНЬ / "verticals" / "finance" / "rules"
ДЕМО = КОРЕНЬ / "demo" / "oddc"


def _набор():
    return json.loads((ПРАВИЛА / "bank-base.json").read_text(encoding="utf-8"))


def _выписка(сальдо_нач=None, сальдо_кон=None):
    return {"id": "x1", "счёт": "1", "период_начало": "2026-09-01",
            "период_конец": "2026-09-30", "сальдо_нач": сальдо_нач, "сальдо_кон": сальдо_кон,
            "строки": [{"дата": "2026-09-05", "сумма": 10.0, "вид": "поступление",
                        "контрагент": "ООО «Ветер»", "назначение": "х", "документ": "ПП-1"}]}


def test_правило_отказа_несёт_исход_и_нужен():
    набор = _набор()
    b4 = next(п for п in набор["правила"] if п["код"] == "B4")
    находки = checks.проверить([_выписка(None, None)], набор, {})
    отказ = [н for н in находки if н["код"] == "B4"]
    assert отказ, "выписка без сальдо обязана дать отказ B4"
    н = отказ[0]
    assert н["исход"] == "нельзя_проверить"
    assert н["нужен"]["у_кого"] == "банк-клиент" and н["нужен"]["что"]
    assert not [н for н in находки if н["код"] == "B2"], "пока остатков нет, итог не сверяется"


def test_отказ_без_нужен_не_проходит_статпроверку():
    набор = _набор()
    дыра = next(п for п in набор["правила"] if п["код"] == "B4")
    дыра = dict(дыра)
    дыра.pop("нужен")
    ошибки = checks.проверить_набор({"предмет": "bank_statement", "правила": [дыра]})
    assert any("нужен" in о for о in ошибки), ошибки
    assert checks.проверить_набор(_набор()) == []


@pytest.fixture()
def банк_стенд():
    выписки = ape._adapter_bank({"path": str(ДЕМО / "bank")}) + [_выписка(None, None)]
    данные = {
        "bank_statement": выписки,
        "transaction": json.loads((ДЕМО / "transactions.json").read_text(encoding="utf-8")),
        "cash_balance": json.loads((ДЕМО / "balances.json").read_text(encoding="utf-8")),
    }
    было = ape.data_query
    ape.data_query = lambda entity, *a, **k: данные.get(entity, [])
    yield данные
    ape.data_query = было


def test_раннер_считает_отказы_отдельно_от_расхождений(банк_стенд):
    ответ = ape.проверки_банка("")
    к = ответ["контроль"]
    assert к["выписок"] == 4
    assert к["нельзя_проверить"] == 1, "выписка без сальдо — один честный отказ"
    отказ = [н for н in ответ["находки"] if н["вид"] == "нельзя_проверить"]
    assert len(отказ) == 1 and отказ[0]["код"] == "B4"
    assert отказ[0]["нужен"]["что"]
    расхождения = [н for н in ответ["находки"] if н["вид"] == "сверка_банка"]
    assert расхождения, "посевные расхождения демо никуда не делись"


@pytest.fixture(autouse=True)
def чистая_очередь():
    asyncio.run(hitl_store.purge(False))
    yield
    asyncio.run(hitl_store.purge(False))


def _отказ_находка():
    return {"код": "B4", "вид": "нельзя_проверить", "название": "Сальдо выписки не заявлено",
            "нужен": {"что": "полная выписка банка за период", "у_кого": "банк-клиент"}}


def test_отказ_рождает_заявку_запроса_материала():
    создано = asyncio.run(_material_requests(
        [_отказ_находка(), {"код": "B1", "вид": "сверка_банка", "название": "дубль"}],
        агент="ag1", семья="finance", клиент="ООО «Ромашка»", прогон="r9"))
    assert len(создано) == 1, "заявку рождает только отказ, не расхождение"
    item = создано[0]
    assert item["channel"] == "material" and item["node"] == "material:B4"
    assert item["title"].startswith("Запрос материала: полная выписка")
    заявка = asyncio.run(hitl_store.get(item["id"]))
    пз = заявка["payload"]
    assert пз["kind"] == "material" and пз["у_кого"] == "банк-клиент"
    assert пз["клиент"] == "ООО «Ромашка»" and "не хватает" in пз["html"]


def test_повторный_прогон_не_плодит_заявку_на_то_же():
    asyncio.run(_material_requests([_отказ_находка()], агент="ag1", семья="finance",
                                   клиент="Р", прогон="r9"))
    снова = asyncio.run(_material_requests([_отказ_находка()], агент="ag1", семья="finance",
                                           клиент="Р", прогон="r10"))
    assert снова == [], "прошлая заявка ещё ждёт — второй на то же недостающее быть не должно"
    решённые = asyncio.run(hitl_store.list_pending())
    assert len(решённые) == 1


def test_approve_материала_помечает_запрошенным_без_доставки():
    """Решение material-заявки — не отправка: фиксируем, что запрос ушёл руками."""
    from server.routes.hitl import hitl_approve
    item = asyncio.run(_material_requests([_отказ_находка()], агент="ag1", семья="finance",
                                          клиент="Р", прогон="r9"))[0]
    ответ = asyncio.run(hitl_approve(
        item["id"], {"decision": "approve"},
        {"name": "тест", "sub": "t1", "department": "*", "level": "manager"}))
    assert ответ.status_code == 200
    заявка = asyncio.run(hitl_store.get(item["id"]))
    assert заявка["state"] == "approved"
    пз = заявка["payload"]
    assert пз.get("result_state") == "requested" and пз.get("запрошено") is True
    assert "запрошен" in str(ответ.body, "utf-8")

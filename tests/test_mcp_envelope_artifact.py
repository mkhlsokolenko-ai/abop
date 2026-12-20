# -*- coding: utf-8 -*-
"""Конверт MCP-сервера расчётов (mira-calc): полный расчёт — артефактом, модели — конверт.

Сервер отдаёт и текст (конверт в лимите ABOP), и structuredContent с ключом `detail` — полный
расчёт на десятки знаков. Прежний разбор (`mcp_client._ответ`) брал структурные данные и резал
их на 4000: модель видела JSON посреди. Теперь detail уходит артефактом Data Plane (id переживает
лимит наблюдения), а наблюдение получает компактный конверт со ссылкой. Сервера без конверта
читаются как раньше. Все зависимости подменены — сеть не нужна.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import pathlib
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import artifacts, mcp_client, mcp_registry, skill_tools  # noqa: E402

ВЫЗОВ = "mcp:mira-calc:unit_economics"
КОНВЕРТ = {"model_version": "2026.10-unified", "tool": "unit_economics", "ref": None,
           "warnings": ["модель: churn ниже 2%"], "assumptions_used": ["wacc 0.25"],
           "result": {"npv": 261223901, "currency": "RUB"}}
ДЕТАЛЬ = {"monthly": [{"m": i, "revenue": 1000 * i} for i in range(1, 61)], "pl_full": [{"year": i} for i in range(1, 6)]}


class _Клиент:
    def __init__(self, res):
        self._res = res
        self.вызовы = []

    async def call_tool(self, имя, args):
        self.вызовы.append((имя, args))
        return self._res


def _ответ(конверт=КОНВЕРТ, деталь=ДЕТАЛЬ):
    """CallToolResult так, как его собирает fastmcp: .data — structuredContent, .content — блоки."""
    данные = dict(конверт)
    if деталь is not None:
        данные["detail"] = деталь
    return SimpleNamespace(data=данные, content=[SimpleNamespace(type="text", text=json.dumps(конверт, ensure_ascii=False))])


def _поставить(monkeypatch, res):
    сохранено = []

    def сохранить(файлы, *, отдел, тул, прогон, actor=""):
        сохранено.append({"файлы": файлы, "отдел": отдел, "тул": тул, "прогон": прогон, "actor": actor})
        return {"артефакты": [{"id": "арт-" + имя.split("-")[0], "имя": имя, "mime": "application/json",
                              "размер": 10, "отдел": отдел, "тул": тул, "прогон": прогон, "автор": actor}
                             for имя in файлы], "потеряны": []}

    @asynccontextmanager
    async def клиент(url, token, timeout):
        yield _Клиент(res)

    monkeypatch.setattr(mcp_client, "_клиент", клиент)
    monkeypatch.setattr(artifacts, "сохранить", сохранить)
    return сохранено


def _реестр(семья):
    mcp_registry._MEM.clear()
    mcp_registry._CACHE.clear()
    mcp_registry._MEM["mira-calc"] = {"id": "mira-calc", "name": "mira-calc", "url": "http://mira/mcp",
                                      "status": "approved", "scope": ["product"], "auth_ref": ""}
    asyncio.run(mcp_registry.обновить_кэш())


def test_detail_уходит_артефактом_а_наблюдение_получает_конверт_со_ссылкой(monkeypatch):
    _реестр("product")
    сохранено = _поставить(monkeypatch, _ответ())
    out = asyncio.run(skill_tools._mcp_call(
        "pm-unit-economics", ВЫЗОВ, {"row": {"price": 1}}, actor="qa", safety={}, family="product", trace_id="run-1"))
    наблюдение = json.loads(out)
    assert "detail" not in наблюдение and len(out) <= 4000
    assert наблюдение["result"] == КОНВЕРТ["result"] and наблюдение["tool"] == "unit_economics"
    ссылка = наблюдение["артефакты"][0]
    assert ссылка["имя"] == "unit_economics-detail.json" and ссылка["id"].startswith("арт-")
    (запись,) = сохранено
    assert запись["отдел"] == "product" and запись["тул"] == ВЫЗОВ and запись["прогон"] == "run-1" and запись["actor"] == "qa"
    (имя, b64), = запись["файлы"].items()
    assert имя == "unit_economics-detail.json"
    assert json.loads(base64.b64decode(b64).decode("utf-8")) == ДЕТАЛЬ


def test_без_detail_сервер_читается_как_прежде(monkeypatch):
    _реестр("product")
    сохранено = _поставить(monkeypatch, _ответ(деталь=None))
    out = asyncio.run(skill_tools._mcp_call("pm-unit-economics", ВЫЗОВ, {}, actor="qa", safety={}, family="product"))
    assert out == mcp_client._ответ(_ответ(деталь=None))
    assert not сохранено


def test_без_detail_конверт_расчёта_всё_равно_попадает_в_журнал(monkeypatch):
    """initiative_score и prioritize mira-calc присылают расчёт без detail: конверт — сам structuredContent.
    Прогон 20.12 a08146: расчёт дошёл, записи Data Plane не было — журнал шага остался без конверта."""
    _реестр("product")
    _поставить(monkeypatch, _ответ(деталь=None))

    async def конверт_после(res=None):
        skill_tools._КОНВЕРТ.set({})                 # как tool_loop перед каждым вызовом
        if res is None:                              # чтение внутри задачи: снаружи contextvars не видно
            await skill_tools._mcp_call("idea-scorer", ВЫЗОВ, {}, actor="qa", safety={}, family="product")
        else:
            await skill_tools._mcp_конверт(res, тул=ВЫЗОВ, семья="product", прогон="", actor="qa")
        return dict(skill_tools._КОНВЕРТ.get())

    конверт = asyncio.run(конверт_после())
    assert конверт["result"] == КОНВЕРТ["result"] and конверт["tool"] == "unit_economics"
    не_расчёт = SimpleNamespace(data={"b": 2, "a": 1}, content=[SimpleNamespace(text="x")])
    assert asyncio.run(конверт_после(не_расчёт)) == {}


def test_мелкий_detail_остаётся_в_наблюдении(monkeypatch):
    _реестр("product")
    сохранено = _поставить(monkeypatch, _ответ(деталь="помесячной модели нет"))
    out = json.loads(asyncio.run(skill_tools._mcp_call("x", ВЫЗОВ, {}, actor="qa", safety={}, family="product")))
    assert out["detail"] == "помесячной модели нет" and "артефакты" not in out
    assert not сохранено


def test_отказ_и_чужой_отдел_проходят_текстом_без_артефакта(monkeypatch):
    _реестр("product")
    сохранено = _поставить(monkeypatch, _ответ())
    отказ = asyncio.run(skill_tools._mcp_call("x", ВЫЗОВ, {}, actor="qa", safety={}, family="finance"))
    assert "недоступен" in отказ and not сохранено
    нет_такого = asyncio.run(skill_tools._mcp_call("x", "mcp:нет-такого:тул", {}, actor="qa", safety={}, family="product"))
    assert "недоступен" in нет_такого and not сохранено


def test_ответ_без_конверта_не_трогает_структурные_данные():
    res = SimpleNamespace(data={"b": 2, "a": 1}, content=[SimpleNamespace(text="x")])
    assert mcp_client._ответ(res) == '{"b": 2, "a": 1}'


@pytest.mark.parametrize("сырой", [False, True])
def test_вызвать_по_имени_сырой_возвращает_объект(monkeypatch, сырой):
    _реестр("product")
    res = _ответ()
    _поставить(monkeypatch, res)

    async def идти():
        return await mcp_client.вызвать_по_имени(ВЫЗОВ, {}, family="product", actor="qa", сырой=сырой)

    out = asyncio.run(идти())
    if сырой:
        assert out is res and "detail" in out.data
    else:
        assert isinstance(out, str) and "detail" not in out and '"npv"' in out

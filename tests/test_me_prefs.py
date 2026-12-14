# -*- coding: utf-8 -*-
"""Личные списки десктопа на сервере (14.12, слово владельца: «localStorage → PG»).

Сторожатся обещания: ручки /api/me/prefs принимают только известные ключи wire113
(whitelist, а не склад отзывов), объём ≤ 256 КБ, чтение/запись — roundtrip, чужие
записи не видны (изоляция по sub). Без PG — память процесса: стенд/CI, честная
деградация как у остальных сторов.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from fastapi import HTTPException  # noqa: E402

from server import prefs_store  # noqa: E402
from server.routes import identity  # noqa: E402

Я = {"name": "аналитик", "level": "analyst", "department": "audit", "sub": "u-me"}
ОН = {"name": "коллега", "level": "analyst", "department": "audit", "sub": "u-other"}


@pytest.fixture(autouse=True)
def _чисто():
    prefs_store._ПАМЯТЬ.clear()
    yield
    prefs_store._ПАМЯТЬ.clear()


def test_roundtrip_и_изоляция():
    """Записал — прочитал свои; чужой суб своих не видит."""
    asyncio.run(identity.my_prefs_put(
        {"key": "abop113.stars", "value": ["run-1", "run-2"]}, Я))
    asyncio.run(identity.my_prefs_put(
        {"key": "abop113.tpl", "value": [{"q": "проверь", "ag": "Аудитор", "an": ""}]}, Я))
    мои = asyncio.run(identity.my_prefs(Я))
    assert мои["prefs"]["abop113.stars"] == ["run-1", "run-2"]
    assert мои["prefs"]["abop113.tpl"][0]["q"] == "проверь"
    assert asyncio.run(identity.my_prefs(ОН))["prefs"] == {}


def test_ключи_только_из_белого_списка():
    """Произвольный ключ — 422: таблица личных списков, а не склад любого мусора."""
    with pytest.raises(HTTPException) as e:
        asyncio.run(identity.my_prefs_put({"key": "произвольный.мусор", "value": 1}, Я))
    assert e.value.status_code == 422
    with pytest.raises(HTTPException):
        asyncio.run(identity.my_prefs_put({"key": "abop113.evil", "value": 1}, Я))
    assert asyncio.run(identity.my_prefs(Я))["prefs"] == {}


def test_объём_отвергается():
    """Больше 256 КБ — 422: личные списки растут медленно, потолок обязателен."""
    with pytest.raises(HTTPException) as e:
        asyncio.run(identity.my_prefs_put(
            {"key": "abop113.projects", "value": {"list": ["х" * 300000]}}, Я))
    assert e.value.status_code == 422
    # на грани — проходит
    asyncio.run(identity.my_prefs_put(
        {"key": "abop113.projects", "value": {"list": ["x" * 1000]}}, Я))
    assert asyncio.run(identity.my_prefs(Я))["prefs"]["abop113.projects"]["list"][0] == "x" * 1000


def test_перезапись_того_же_ключа():
    """Upsert: звезда снялась — сервер хранит новое значение, а не копию истории."""
    asyncio.run(identity.my_prefs_put({"key": "abop113.stars", "value": ["r1"]}, Я))
    asyncio.run(identity.my_prefs_put({"key": "abop113.stars", "value": []}, Я))
    assert asyncio.run(identity.my_prefs(Я))["prefs"]["abop113.stars"] == []


def test_store_без_pg_память_и_объём():
    """Стор сам по себе: без PG живёт в памяти; объём_значения считает байты честно."""
    assert prefs_store._has_pg() is False
    asyncio.run(prefs_store.записать("u-x", "abop113.filter", {"q": "инн", "t": 0}))
    assert asyncio.run(prefs_store.все("u-x"))["abop113.filter"]["q"] == "инн"
    assert asyncio.run(prefs_store.все("")) == {}
    asyncio.run(prefs_store.записать("u-x", "не-в-белом", 1))     # тихо игнорируется
    assert "не-в-белом" not in asyncio.run(prefs_store.все("u-x"))
    assert prefs_store.объём_значения({"a": "текст"}) == len('{"a": "текст"}'.encode("utf-8"))
    assert prefs_store.объём_значения(object()) > prefs_store._МАКС_БАЙТ   # несериализуемое — «бесконечность»

# -*- coding: utf-8 -*-
"""Личная квота для десктопа: GET /api/me/quota (14.12, хвост мокапа без кода).

Сторожатся обещания: лимиты — из llm_limits (скоупы user/dept/global, soft/hard/окно);
«потрачено» честно из прогонов (llm_spend_log юзер-скоупа не пишет — только key/pool);
global без «потрачено» и с пометкой; без PG/лимитов — «назначено: false», и десктоп
держит честную строку «квоту назначает администратор в вебе».
"""
from __future__ import annotations

import asyncio
import datetime as _dt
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

from server import model_pools, run_store  # noqa: E402
from server.routes import identity  # noqa: E402

Я = {"name": "аналитик", "level": "analyst", "department": "audit", "sub": "u-me"}


def _прогон(кем="аналитик", руб=10.0, ago=0, агент="ag-audit-1"):
    создан = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(seconds=ago)).isoformat()
    return {"id": "r", "agent_id": агент, "started_by": кем, "created_at": создан,
            "cost": {"rub": руб}}


@pytest.fixture(autouse=True)
def _чисто(monkeypatch):
    async def _лимиты(kind: str, id_: str):
        # _uid_of даёт name (не sub) — фейк отвечает любому имени пользователя
        if kind == "user":
            return {"soft_rub": 100.0, "hard_rub": 400.0, "window_sec": 86400}
        if kind == "dept" and id_ == "audit":
            return {"soft_rub": 500.0, "hard_rub": None, "window_sec": 604800}
        if kind == "global":
            return {"soft_rub": None, "hard_rub": 5000.0, "window_sec": 2592000}
        return None
    monkeypatch.setattr(model_pools, "лимиты_скоупа", _лимиты)
    # отдел виден всем в тесте — ABAC не предмет этой проверки
    monkeypatch.setattr(identity, "can_see_family", lambda u, family: True)
    yield


def _прогоны(список):
    async def _list_runs(limit=500):
        return список
    return _list_runs


def test_скоупы_и_потрачено(monkeypatch):
    """Три ряда: личный, отдела, установки; потрачено — только свои прогоны в окне."""
    прогоны = [
        _прогон(кем="аналитик", руб=10.0, ago=60),          # мой, в окне
        _прогон(кем="аналитик", руб=5.0, ago=3 * 86400),    # мой, но за пределами суток
        _прогон(кем="u-me", руб=7.5, ago=60),               # мой по sub, не по name
        _прогон(кем="коллега", руб=100.0, ago=60),          # чужой
    ]
    monkeypatch.setattr(run_store, "list_runs", _прогоны(прогоны))
    d = asyncio.run(identity.my_quota(Я))
    assert d["назначено"] is True
    ряды = {р["скоуп"]: р for р in d["лимиты"]}
    assert ряды["user"]["soft_₽"] == 100.0 and ряды["user"]["hard_₽"] == 400.0
    assert ряды["user"]["потрачено_₽"] == 17.5      # 10 + 7.5; старое и чужое не в счёте
    assert ряды["dept"]["окно_с"] == 604800
    assert ряды["dept"]["потрачено_₽"] == 122.5     # все прогоны отдела за неделю
    assert ряды["global"]["потрачено_₽"] is None    # сумма по установке — не здесь
    assert "администратор" in ряды["global"]["пометка"]
    assert d["мой_расход_₽"] == 17.5


def test_без_лимитов_не_назначено(monkeypatch):
    """Лимитов нет → назначено: false — десктоп остаётся на честной строке, не на нуле."""
    async def _пусто(kind: str, id_: str):
        return None
    monkeypatch.setattr(model_pools, "лимиты_скоупа", _пусто)
    monkeypatch.setattr(run_store, "list_runs", _прогоны([_прогон(руб=3.0)]))
    d = asyncio.run(identity.my_quota(Я))
    assert d["назначено"] is False and d["лимиты"] == []
    assert d["мой_расход_₽"] == 3.0


def test_отдел_звёзд_не_попадает_в_скоупы(monkeypatch):
    """department «*» — админ без отдела: ряда dept не будет, личный остаётся."""
    monkeypatch.setattr(run_store, "list_runs", _прогоны([]))
    админ = {**Я, "name": "админ", "department": "*"}
    d = asyncio.run(identity.my_quota(админ))
    ряды = [р["скоуп"] for р in d["лимиты"]]
    assert "dept" not in ряды and "user" in ряды and "global" in ряды

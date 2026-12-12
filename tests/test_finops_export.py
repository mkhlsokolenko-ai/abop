# -*- coding: utf-8 -*-
"""P1-5 FinOps-выгрузка: месячный CSV по отделам, агентам, провайдерам и моделям.

Проверяется то, ради чего отчёт существует: разрезы сходятся с итогом, ABAC не даёт
скачать чужой отдел, формат открывается Excel (BOM + `;`), период по умолчанию — текущий
месяц, а реестр провайдеров подписывает «ключ» расхода.
"""
from __future__ import annotations

import csv
import io
import os
import sys
from datetime import date
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        yield c


def _строка(agent_id: str, family: str, rub: float, model: str, tcache: int = 0) -> dict:
    return {"id": "r-" + agent_id, "agent_id": agent_id, "family": family,
            "created_at": "2026-12-02T10:00:00+00:00", "started_by": "demo",
            "cost": {"rub": rub, "input_tokens": 1000, "output_tokens": 500, "calls": 2,
                     "cache_read_tokens": tcache,
                     "by_model": {model: {"rub": rub, "input_tokens": 1000,
                                          "output_tokens": 500, "calls": 2,
                                          "cache_read_tokens": tcache}}}}


@pytest.fixture()
def строки(monkeypatch):
    from server import run_store
    данные = [_строка("a1", "finance", 100.0, "deepseek-v4-pro", tcache=600),
              _строка("a2", "audit", 50.0, "qwen3-30b-a3b")]
    вызовы: dict = {}

    async def фейк(since: str, until: str, limit: int = 200000):
        вызовы.update(since=since, until=until)
        return данные

    async def агент(aid):
        return {"a1": {"name": "Советник", "family": "finance"},
                "a2": {"name": "Аудитор", "family": "audit"}}.get(aid, {})

    from server.routes import finops
    monkeypatch.setattr(run_store, "стоимости_за_период", фейк)
    monkeypatch.setattr(finops.agent_store, "get", агент)
    monkeypatch.setattr(finops.providers_store, "найти_модель",
                        lambda m: {"id": "deepseek", "name": "DeepSeek"}
                        if m == "deepseek-v4-pro" else None)
    return вызовы


def _таблица(r) -> list[list[str]]:
    текст = r.content.decode("utf-8")
    assert текст.startswith("﻿"), "нет BOM — Excel прочитает кириллицу мусором"
    return list(csv.reader(io.StringIO(текст.lstrip("﻿")), delimiter=";"))


def _разрезы(таблица: list[list[str]], разрез: str) -> list[list[str]]:
    return [x for x in таблица[1:] if x[0] == разрез]


def test_разрезы_сходятся_с_итогом(client, строки):
    r = client.get("/api/billing/export.csv?from=2026-12-01&to=2026-12-31")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert "abop-finops-20261201-20261231.csv" in r.headers["content-disposition"]
    assert r.headers["X-ABOP-Period"] == "2026-12-01..2026-12-31"

    т = _таблица(r)
    assert т[0][:3] == ["разрез", "ключ", "отдел"]
    assert {x[0] for x in т[1:]} == {"отдел", "агент", "провайдер", "модель", "итого"}
    assert sum(float(x[13]) for x in _разрезы(т, "отдел")) == pytest.approx(150.0)
    assert sum(float(x[13]) for x in _разрезы(т, "агент")) == pytest.approx(150.0)
    # Модели и провайдеры — только те, что есть в by_model; модель без реестра идёт под «—».
    assert sum(float(x[13]) for x in _разрезы(т, "модель")) == pytest.approx(150.0)
    assert sum(float(x[13]) for x in _разрезы(т, "провайдер")) == pytest.approx(150.0)
    assert [x[1] for x in _разрезы(т, "провайдер")] == ["DeepSeek", "—"]
    итог = _разрезы(т, "итого")[0]
    assert итог[13] == "150.0000" and итог[14] == "100.0"
    assert (строки["since"], строки["until"]) == ("2026-12-01", "2026-12-31")


def test_провайдер_подписан_из_реестра(client, строки):
    т = _таблица(client.get("/api/billing/export.csv?from=2026-12-01&to=2026-12-31"))
    модель = [x for x in _разрезы(т, "модель") if x[1] == "deepseek-v4-pro"][0]
    assert модель[4] == "DeepSeek"
    провайдер = [x for x in _разрезы(т, "провайдер") if x[1] == "DeepSeek"][0]
    assert float(провайдер[13]) == pytest.approx(100.0)


def test_abac_чужой_отдел_не_выгружается(client, строки):
    from server import web_api
    from server.deps import user as user_dep
    web_api.app.dependency_overrides[user_dep] = lambda: {
        "sub": "m", "name": "mgr", "level": "manager", "roles": ["manager"],
        "department": "finance"}
    try:
        т = _таблица(client.get("/api/billing/export.csv?from=2026-12-01&to=2026-12-31"))
    finally:
        web_api.app.dependency_overrides.pop(user_dep, None)
    assert [x[1] for x in _разрезы(т, "отдел")] == ["finance"]
    assert _разрезы(т, "итого")[0][13] == "100.0000"


def test_аналитику_скачивание_запрещено(client, строки):
    from server import web_api
    from server.deps import user as user_dep
    web_api.app.dependency_overrides[user_dep] = lambda: {
        "sub": "a", "name": "analyst", "level": "analyst", "roles": ["analyst"],
        "department": "finance"}
    try:
        assert client.get("/api/billing/export.csv").status_code == 403
    finally:
        web_api.app.dependency_overrides.pop(user_dep, None)


def test_период_по_умолчанию_текущий_месяц(client, строки):
    client.get("/api/billing/export.csv")
    сегодня = date.today()
    assert строки["until"] == сегодня.isoformat()
    assert строки["since"] == сегодня.replace(day=1).isoformat()


def test_плохие_даты_отвергаются(client, строки):
    assert client.get("/api/billing/export.csv?from=2026-12-31&to=2026-12-01").status_code == 422
    assert client.get("/api/billing/export.csv?from=31.12.2026").status_code == 422

# -*- coding: utf-8 -*-
"""ADR-091: реестр LLM-провайдеров — любая модель по API-ключу.

Маршрут модели был жёстким: local/* → свой бокс, остальное → RouteAI. Реестр делает
источник моделей данными: провайдер = base_url + ключ + модели с ценами; приоритет —
порядок в реестре; цены сразу кормят FR-7. Ключи в API — маской.
"""
from __future__ import annotations

import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def _реестр(записи: list[dict]):
    from server import providers_store as ps
    ps._MEM = записи
    return ps


def test_точное_имя_модели_идёт_к_своему_провайдеру():
    ps = _реестр([
        {"id": "anthropic", "name": "Anthropic", "base_url": "https://api.anthropic.com/v1",
         "api_key": "sk-ant-1234567890", "enabled": True,
         "models": [{"id": "claude-opus-4-8", "input_rub": 450, "output_rub": 2250}]},
        {"id": "moonshot", "name": "Kimi", "base_url": "https://api.moonshot.cn/v1",
         "api_key": "sk-kim", "enabled": True,
         "models": [{"id": "kimi-k2", "input_rub": 20, "output_rub": 80}]},
    ])
    п = ps.найти_модель("claude-opus-4-8")
    assert п and п["base_url"].endswith("anthropic.com/v1") and п["real_model"] == "claude-opus-4-8"
    п = ps.найти_модель("kimi-k2")
    assert п and "moonshot" in п["base_url"]


def test_префикс_провайдера_перебивает_точные_имена():
    """«moonshot/claude-opus-4-8» — осознанный выбор провайдера, даже если имя модели
    числится за другим. Префикс сильнее списка: им человек говорит «хочу вот через этого»."""
    ps = _реестр([
        {"id": "anthropic", "base_url": "https://api.anthropic.com/v1", "api_key": "k1",
         "enabled": True, "models": [{"id": "claude-opus-4-8"}]},
        {"id": "moonshot", "base_url": "https://api.moonshot.cn/v1", "api_key": "k2",
         "enabled": True, "models": []},
    ])
    п = ps.найти_модель("moonshot/claude-opus-4-8")
    assert п and "moonshot" in п["base_url"] and п["real_model"] == "claude-opus-4-8"


def test_выключенный_провайдер_невидим():
    ps = _реестр([{"id": "glm", "base_url": "https://open.bigmodel.cn/api/paas/v4",
                   "api_key": "k", "enabled": False,
                   "models": [{"id": "glm-5.3"}]}])
    assert ps.найти_модель("glm-5.3") is None


def test_цены_из_реестра_кормят_f7():
    ps = _реестр([{"id": "anthropic", "base_url": "https://x", "api_key": "k", "enabled": True,
                   "models": [{"id": "claude-opus-4-8", "input_rub": 450, "output_rub": 2250}]}])
    from server import pricing
    assert pricing.cost_rub("claude-opus-4-8", 1_000_000, 1_000_000) == 2700.0
    # модели нет в реестре — тариф из таблицы кода, как раньше
    assert pricing.cost_rub("qwen/qwen3-30b-a3b-instruct-2507", 1_000_000, 0) == 18.0


def test_цены_находят_модель_с_префиксом_провайдера():
    """Журнал пишет «deepseek/deepseek-v4-pro», реестр хранит «deepseek-v4-pro» — тариф один."""
    ps = _реестр([{"id": "routeai", "base_url": "https://x", "api_key": "k", "enabled": True,
                   "models": [{"id": "deepseek-v4-pro", "input_rub": 39, "output_rub": 78}]}])
    assert ps.цены("deepseek-v4-pro") == (39.0, 78.0)
    assert ps.цены("deepseek/deepseek-v4-pro") == (39.0, 78.0)
    assert ps.цены("deepseek-v4-flash") is None


def test_маршрут_в_clients_смотрит_реестр_перед_routeai(monkeypatch):
    from server import clients, providers_store as ps
    ps._MEM = [{"id": "moonshot", "name": "Kimi", "base_url": "https://api.moonshot.cn/v1",
                "api_key": "sk-kimi-real", "enabled": True,
                "models": [{"id": "kimi-k2"}]}]
    base, key, real = clients._route("kimi-k2")
    assert "moonshot" in base and key == "sk-kimi-real" and real == "kimi-k2"
    # незнакомая модель — RouteAI, как прежде
    base, key, real = clients._route("deepseek/deepseek-v4-flash")
    assert "routeai" in base or base == clients.settings.routeai_base_url


def test_ключ_маскируется_и_маска_не_перезаписывает():
    from server.providers_store import маска, маскирован
    assert маска("sk-ant-1234567890abcdef") == "sk-a***cdef"
    assert маскирован("sk-a***cdef") and not маскирован("sk-fresh-key")


def test_test_ручка_не_верит_http200_с_ошибкой_в_теле(monkeypatch):
    """z.ai отвечает 200 с {"code":500,"msg":"404"} — доступность это список моделей,
    а не статус-строка: провайдер обязан показаться недоступным и с причиной."""
    import asyncio
    import httpx
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from server.deps import user
    from server.routes import admin as мод

    class Отв:
        status_code = 200
        text = '{"code": 500, "msg": "404 NOT_FOUND", "success": false}'

        def json(self):
            return {"code": 500, "msg": "404 NOT_FOUND", "success": False}

    class Клиент:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None):
            return Отв()

    monkeypatch.setattr(httpx, "AsyncClient", Клиент)
    app = FastAPI()
    app.include_router(мод.router)
    app.dependency_overrides[user] = lambda: {
        "sub": "u1", "name": "т", "level": "manager", "department": "*", "roles": ["manager"]}
    к = TestClient(app)
    j = к.post("/api/admin/providers/test",
               json={"base_url": "https://api.z.ai/api/anthropic", "api_key": "x"}).json()
    assert j["доступен"] is False
    assert "ошибкой в теле" in (j.get("причина") or "")

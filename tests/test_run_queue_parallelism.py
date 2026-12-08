# -*- coding: utf-8 -*-
"""P2-8: лимит параллельности НА ИНСТАЛЛЯЦИЮ (настройка админки → env → 0).

Смысл: сверх лимита задания НЕ берутся воркерами — остаются `queued` (ждут слота), а не падают.
Значение админки перебивает env; действует без рестарта (кэш сбрасывается ручкой/тестом).
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"


@pytest.fixture()
def очередь():
    from server import admin_store, run_queue
    run_queue._MEM.clear()
    run_queue._MEM_DISPATCHES.clear()
    admin_store._MEM.clear()          # настройка runConcurrency не течёт между тестами
    run_queue._INSTALL_LIMIT_CACHE.update({"value": None, "ts": 0.0})
    yield run_queue
    run_queue._MEM.clear()
    run_queue._MEM_DISPATCHES.clear()
    admin_store._MEM.clear()
    run_queue._INSTALL_LIMIT_CACHE.update({"value": None, "ts": 0.0})


def _положить(очередь, actor):
    return asyncio.run(очередь.enqueue(agent_id="a1", actor=actor, payload={}, priority=5))


def test_сверх_лимита_ждут_в_очереди_а_не_падают(очередь, monkeypatch):
    monkeypatch.setenv("ABOP_RUN_CONCURRENCY", "2")
    monkeypatch.setattr(очередь, "USER_CONCURRENT", 5)   # изолируем лимит инсталляции
    a = _положить(очередь, "u1")
    b = _положить(очередь, "u2")
    c = _положить(очередь, "u3")
    первый = asyncio.run(очередь.claim("w1"))
    второй = asyncio.run(очередь.claim("w2"))
    assert первый and второй, "первые два слота заняты"
    assert asyncio.run(очередь.claim("w3")) is None, "третий ждёт: лимит 2"
    # задание не «упало» — оно в очереди и станет следующим после освобождения слота
    assert asyncio.run(очередь.get(c["id"]))["status"] == "queued"
    # завершение засчитывается только владельцу живой попытки — как в воркере: контекст диспатча
    ток = очередь.CURRENT_DISPATCH.set(первый["dispatch_id"])
    очередь.CURRENT_WORKER.set("w1")
    try:
        asyncio.run(очередь.finish(первый["id"], "run-1"))
    finally:
        очередь.CURRENT_DISPATCH.reset(ток)
    третий = asyncio.run(очередь.claim("w4"))
    assert третий and третий["id"] == c["id"], "освободился слот — ждущее задание взято"
    assert a and b


def test_настройка_перебивает_env(очередь, monkeypatch):
    from server import admin_store
    monkeypatch.setenv("ABOP_RUN_CONCURRENCY", "3")
    monkeypatch.setattr(очередь, "USER_CONCURRENT", 5)
    asyncio.run(admin_store.save(очередь.INSTALL_CONCURRENCY_KEY, 1, editor="тест"))
    очередь.инвалидация_лимита()
    assert asyncio.run(очередь.install_concurrency()) == 1, "настройка админки старше env"
    _положить(очередь, "u1")
    _положить(очередь, "u2")
    assert asyncio.run(очередь.claim("w1"))
    assert asyncio.run(очередь.claim("w2")) is None, "действует лимит 1, а не env 3"


def test_ноль_без_дополнительного_лимита(очередь, monkeypatch):
    monkeypatch.setenv("ABOP_RUN_CONCURRENCY", "0")
    monkeypatch.setattr(очередь, "USER_CONCURRENT", 5)
    для = [_положить(очередь, f"u{i}") for i in range(3)]
    взятые = [asyncio.run(очередь.claim(f"w{i}")) for i in range(3)]
    assert all(взятые), "0 — дополнительного лимита нет (верхняя граница — пул воркеров)"
    assert len(для) == 3


def test_кэш_и_инвалидация(очередь, monkeypatch):
    from server import admin_store
    monkeypatch.setenv("ABOP_RUN_CONCURRENCY", "2")
    assert asyncio.run(очередь.install_concurrency()) == 2
    asyncio.run(admin_store.save(очередь.INSTALL_CONCURRENCY_KEY, 5, editor="тест"))
    assert asyncio.run(очередь.install_concurrency()) == 2, "кэш 15 с — старое значение ещё действует"
    очередь.инвалидация_лимита()
    assert asyncio.run(очередь.install_concurrency()) == 5, "после сброса — новое значение без рестарта"


def test_ручка_ставит_и_читает_лимит():
    from fastapi.testclient import TestClient
    from server import admin_store, web_api
    os.environ.setdefault("ABOP_RUN_WORKERS", "0")
    asyncio.run(admin_store.save("runConcurrency", 0, editor="тест"))
    with TestClient(web_api.app) as c:
        r = c.get("/api/admin/parallelism")
        assert r.status_code == 200, r.text
        assert r.json()["параллельно"] == 0
        r = c.post("/api/admin/parallelism", json={"параллельно": 3})
        assert r.status_code == 200, r.text
        assert r.json()["параллельно"] == 3, "ручка применяет значение сразу"
        r = c.post("/api/admin/parallelism", json={"параллельно": 999})
        assert r.status_code == 200 and r.json()["параллельно"] == 64, "подрезание до 64"
        r = c.post("/api/admin/parallelism", json={})
        assert r.status_code == 422


def test_ручка_acp_отдаёт_параметры_движка(monkeypatch):
    """Этап 4б: GET /api/admin/acp — только чтение env движка (команда без секретов, таймауты);
    manager+ как у прочих настроек; значения из env, а не выдуманные."""
    from fastapi.testclient import TestClient
    from server import web_api
    for k in ("ABOP_ACP_COMMAND", "ABOP_ACP_PERMISSION_TIMEOUT", "ABOP_ACP_LLM_TIMEOUT", "ABOP_ACP_TIMEOUT"):
        os.environ.pop(k, None)
    with TestClient(web_api.app) as c:
        пусто = c.get("/api/admin/acp")
        assert пусто.status_code == 200 and пусто.json()["включён"] is False
        assert пусто.json()["таймаут_разрешений"] == 300 and пусто.json()["таймаут_модели"] == 120
    monkeypatch.setenv("ABOP_ACP_COMMAND", "python /app/scripts/acp_llm_engine.py")
    monkeypatch.setenv("ABOP_ACP_PERMISSION_TIMEOUT", "77")
    monkeypatch.setenv("ABOP_ACP_LLM_TIMEOUT", "55")
    with TestClient(web_api.app) as c:
        r = c.get("/api/admin/acp")
        assert r.status_code == 200
        j = r.json()
        assert j["включён"] is True and "acp_llm_engine.py" in j["команда"]
        assert j["таймаут_разрешений"] == 77 and j["таймаут_модели"] == 55

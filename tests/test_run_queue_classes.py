# -*- coding: utf-8 -*-
"""Приоритетные классы и лимиты по отделам очереди прогонов (§9 DEPLOY).

Лестница классов фиксирована (1 интерактив / 3 hitl / 5 ручной / 7 отдел): произвольный int
из запроса ломал бы политику «человек раньше крона». Лимит ABOP_FAMILY_CONCURRENT считает
живые задания семьи; цепочки (без семьи) лимитом не считаются.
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
    from server import run_queue
    run_queue._MEM.clear()
    yield run_queue
    run_queue._MEM.clear()


async def _положить(очередь, **kw):
    kw.setdefault("agent_id", "a1")
    kw.setdefault("actor", "u-" + str(kw.get("family", "")) + str(kw.get("priority", 5)))
    kw.setdefault("payload", {})
    return await очередь.enqueue(**kw)


def test_произвольный_приоритет_отклонён(очередь):
    for плохой in (0, 2, 4, 6, 8, 10, -1):
        with pytest.raises(ValueError):
            asyncio.run(_положить(очередь, priority=плохой))
    for класс in очередь.PRIORITY_CLASSES:
        j = asyncio.run(_положить(очередь, priority=класс))
        assert j["priority"] == класс


def test_класс_важнее_очереди_по_времени(очередь):
    asyncio.run(_положить(очередь, actor="фоновик", priority=7, family="audit"))
    asyncio.run(_положить(очередь, actor="человек", priority=3, family="audit"))
    j = asyncio.run(очередь.claim("w1"))
    assert j and j["priority"] == 3, "hitl-продолжение встаёт вперёд фоновой работы отдела"


def test_лимит_отдела_держит_семью_но_не_чужих(очередь, monkeypatch):
    monkeypatch.setattr(очередь, "FAMILY_CONCURRENT", 1)
    asyncio.run(_положить(очередь, actor="u1", family="audit"))
    asyncio.run(_положить(очередь, actor="u2", family="audit"))
    asyncio.run(_положить(очередь, actor="u3", family="finance"))
    первый = asyncio.run(очередь.claim("w1"))
    assert первый and первый["family"] == "audit"
    второй = asyncio.run(очередь.claim("w2"))
    assert второй and второй["family"] == "finance", "другой отдел не ждёт чужой лимит"
    assert asyncio.run(очередь.claim("w3")) is None, "вторая работа отдела ждёт слота семьи"


def test_без_семьи_лимит_не_считается(очередь, monkeypatch):
    monkeypatch.setattr(очередь, "FAMILY_CONCURRENT", 1)
    asyncio.run(_положить(очередь, actor="u1", family=""))
    asyncio.run(_положить(очередь, actor="u2", family=""))
    j1 = asyncio.run(очередь.claim("w1"))
    j2 = asyncio.run(очередь.claim("w2"))
    assert j1 and j2, "цепочки без отдела не упираются в чужой лимит"


def test_лимит_ноль_выключен(очередь, monkeypatch):
    monkeypatch.setattr(очередь, "FAMILY_CONCURRENT", 0)
    for i in range(3):
        asyncio.run(_положить(очередь, actor=f"u{i}", family="audit"))
    взятые = [asyncio.run(очередь.claim(f"w{i}")) for i in range(3)]
    assert all(взятые), "ABOP_FAMILY_CONCURRENT=0 — лимита нет"


def test_ручка_бракует_чужой_класс():
    from fastapi.testclient import TestClient
    from server import agent_store, web_api
    os.environ.setdefault("ABOP_RUN_WORKERS", "0")
    with TestClient(web_api.app) as c:
        # агент нужен настоящий: ручка валидирует его раньше приоритета
        ag = asyncio.run(agent_store.save(name="тест-классы", audit_id="тест-классы", version=1,
                                          graph={"nodes": [], "edges": []}, autonomy_max="L1", family="audit"))
        r = c.post("/api/runs", json={"agent_id": ag["id"], "async": True, "priority": 6})
        assert r.status_code == 400 and "priority" in r.text, \
            "произвольный int из запроса — 400 с названием поля, а не тихая нормализация"

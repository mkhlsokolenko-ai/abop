# -*- coding: utf-8 -*-
"""P2-1: гибирнация (снятие) заданий и возобновление — только по eligibility.

Приёмка: агент снимается и возобновляется только без незакрытого Dispatch (FR-5),
живых субагентов группы и активного HITL. Снятое (hibernated) не берётся воркером,
не держит дедюп, но остаётся видно человеку; будит возобновление — снова по eligibility.
Мем-фолбэк без PG: как у очереди — слой правды один, контракт тот же.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import resume_store, run_queue, web_api  # noqa: E402


@pytest.fixture()
def очередь():
    run_queue._MEM.clear()
    run_queue._MEM_DISPATCHES.clear()
    resume_store._MEM.clear()
    yield run_queue
    run_queue._MEM.clear()
    run_queue._MEM_DISPATCHES.clear()
    resume_store._MEM.clear()


def _положить(очередь, actor="u1", **kw):
    return asyncio.run(очередь.enqueue(agent_id=kw.pop("agent_id", "a1"), actor=actor, payload={}, **kw))


def test_снятие_и_будёж(очередь):
    j = _положить(очередь)
    res = asyncio.run(resume_store.гибернация(j["id"], actor="u1"))
    assert res["снято"], res
    assert asyncio.run(очередь.get(j["id"]))["status"] == "hibernated"
    assert asyncio.run(очередь.claim("w1")) is None, "снятое не берётся воркером"
    mine = asyncio.run(очередь.list_jobs(actor="u1", limit=10))
    assert any(x["id"] == j["id"] for x in mine), "спящее видно человеку — его можно разбудить"
    res2 = asyncio.run(resume_store.возобновление(j["id"], actor="u1"))
    assert res2["разбужено"], res2
    assert asyncio.run(очередь.get(j["id"]))["status"] == "queued"
    взят = asyncio.run(очередь.claim("w2"))
    assert взят and взят["id"] == j["id"] and взят["attempts"] == 1, "после будёжа задание исполняется"


def test_дедюп_не_держит_спящее(очередь):
    j = _положить(очередь, dedupe_key="dk-1")
    assert asyncio.run(resume_store.гибернация(j["id"], actor="u1"))["снято"]
    assert asyncio.run(очередь.find_active("dk-1")) is None, "спящее не блокирует дедюп"
    j2 = _положить(очередь, dedupe_key="dk-1")
    assert j2["id"] != j["id"], "новое задание с тем же ключом кладётся"


def test_живое_не_снимается(очередь):
    j = _положить(очередь)
    взят = asyncio.run(очередь.claim("w1"))
    assert взят and взят["id"] == j["id"]
    res = asyncio.run(resume_store.гибернация(j["id"], actor="u1"))
    assert not res["снято"] and res["статус"] == "running" and res["почему"], res
    assert asyncio.run(очередь.get(j["id"]))["status"] == "running"


def test_hitl_не_снимается(очередь):
    j = _положить(очередь)
    asyncio.run(очередь.await_hitl(j["id"], {"hitl_ids": ["h1"]}))
    res = asyncio.run(resume_store.гибернация(j["id"], actor="u1"))
    assert not res["снято"]
    assert any("HITL" in п for п in res["почему"]), res["почему"]
    assert asyncio.run(очередь.get(j["id"]))["status"] == "awaiting_hitl"


def test_живые_субагенты_блокируют(очередь):
    a = _положить(очередь, actor="u1", group_id="g1", agent_id="a1")
    b = _положить(очередь, actor="u1", group_id="g1", agent_id="a2")
    res = asyncio.run(resume_store.гибернация(a["id"], actor="u1"))
    assert not res["снято"]
    assert any("субагент" in п for п in res["почему"]), res["почему"]
    assert asyncio.run(очередь.get(b["id"]))["status"] == "queued", "очередь группы нетронута"


def test_незакрытый_диспатч_блокирует(очередь):
    # гонка реальной жизни: задание вернулось в queued (requeue), а его диспатч ещё active —
    # eligibility обязан отказать: снятие/возобновление закроет чужую попытку (FR-5)
    j = _положить(очередь)
    run_queue._MEM_DISPATCHES["d-x"] = {"dispatch_id": "d-x", "job_id": j["id"], "worker_id": "w-dead",
                                        "attempt_no": 1, "started_at": "", "finished_at": None,
                                        "status": "active", "note": ""}
    res = asyncio.run(resume_store.гибернация(j["id"], actor="u1"))
    assert not res["снято"]
    assert any("незакрыт" in п for п in res["почему"]), res["почему"]
    assert asyncio.run(очередь.get(j["id"]))["status"] == "queued"


def test_чужое_задание_отказ(очередь):
    j = _положить(очередь, actor="u1")
    res = asyncio.run(resume_store.гибернация(j["id"], actor="u2"))
    assert not res["снято"] and res["почему"] == ["чужое задание"]
    res2 = asyncio.run(resume_store.гибернация(j["id"], actor="u2", admin=True))
    assert res2["снято"], "админу можно"


def test_спящее_не_будится_при_живых_субагентах(очередь):
    a = _положить(очередь, actor="u1", group_id="g1", agent_id="a1")
    assert asyncio.run(resume_store.гибернация(a["id"], actor="u1"))["снято"], "одиночное снимается"
    b = _положить(очередь, actor="u1", group_id="g1", agent_id="a2")
    res = asyncio.run(resume_store.возобновление(a["id"], actor="u1"))
    assert not res["разбужено"]
    assert any("субагент" in п for п in res["почему"]), res["почему"]
    assert asyncio.run(очередь.get(a["id"]))["status"] == "hibernated"
    assert b


def test_ручки_гибернации_http():
    run_queue._MEM.clear()
    run_queue._MEM_DISPATCHES.clear()
    resume_store._MEM.clear()
    j = asyncio.run(run_queue.enqueue(agent_id="a1", actor="dev", payload={}))
    client = TestClient(web_api.app)
    r1 = client.post(f"/api/runs/jobs/{j['id']}/hibernate")
    assert r1.status_code == 200, r1.text
    assert r1.json()["снято"]
    r2 = client.post(f"/api/runs/jobs/{j['id']}/resume")
    assert r2.status_code == 200, r2.text
    assert r2.json()["разбужено"]
    r3 = client.post("/api/runs/jobs/нет-такого/hibernate")
    assert r3.status_code == 404
    run_queue._MEM.clear()
    run_queue._MEM_DISPATCHES.clear()
    resume_store._MEM.clear()

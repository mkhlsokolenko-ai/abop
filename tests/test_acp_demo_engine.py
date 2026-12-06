# -*- coding: utf-8 -*-
"""Демо-движок ACP (scripts/acp_demo_engine.py): настоящий подпроцесс, не фейк.

Сторожатся обещания демо: полный RPC-цикл (initialize → session/new → session/prompt
с fs/write, fs/read, usage_update) сходится в {saved, result}; артефакт report.txt
уезжает отделу; cost из usage_update пишется с валютой; отмена оператора — session/cancel;
запрос разрешения (ABOP_DEMO_ACP_ASK) становится заявкой HITL и решает движение."""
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

from server import engine_acp  # noqa: E402

КОМАНДА = [sys.executable, str(КОРЕНЬ / "scripts" / "acp_demo_engine.py")]
АГЕНТ = {"id": "demo.v1", "name": "Демо ACP", "family": "finance",
         "graph": {"nodes": [], "edges": [], "engine": "acp"}}


@pytest.fixture()
def живой_движок(monkeypatch):
    """Настоящий подпроцесс демо-движка; короткий таймаут прогона."""
    monkeypatch.setattr(engine_acp, "команда", lambda: list(КОМАНДА))
    monkeypatch.setattr(engine_acp, "таймаут_прогона", lambda: 60.0)
    from server import run_store
    run_store._MEM.clear()
    return None


@pytest.fixture()
def решение(monkeypatch):
    from server import hitl_store
    hitl_store._MEM.clear()
    state = {"как": "approved"}

    async def _get(item_id):
        item = hitl_store._MEM.get(item_id) or {}
        if item:
            item["state"] = state["как"]
        return item

    monkeypatch.setattr(hitl_store, "get", _get)
    yield state
    hitl_store._MEM.clear()


def test_полный_цикл_настоящим_подпроцессом(живой_движок):
    async def прогнать():
        return await engine_acp.execute(dict(АГЕНТ), {"section": "S1"}, "qa",
                                        user_context="проверь мост демо-движком")
    out = asyncio.run(прогнать())

    assert out["result"]["engine"] == "acp"
    assert out["result"]["acp"]["stop_reason"] == "end_turn"
    assert "report.txt" in out["result"]["acp"]["вывод"]
    имена = [a["имя"] for a in out["result"]["acp"]["артефакты"]]
    assert "report.txt" in имена, "файл демо-движка обязан уехать в артефакты"
    cost = out["result"]["run_metrics"]["cost"]
    assert cost["валюта"] == "USD" and cost["сумма"] == 0.15
    assert cost["rub"] == 0.0, "не-RUB не выдумывается в рубли"
    assert cost["input_tokens"] > 0, "usage_update приехал в метрики"


def test_отмена_оператора_останавливает_демо(живой_движок, monkeypatch):
    from server import run_queue
    monkeypatch.setattr(run_queue, "cancel_requested", lambda job_id: True)

    async def прогнать():
        return await engine_acp.execute(dict(АГЕНТ), {}, "qa",
                                        user_context="отмена", job_id="job-demo")
    out = asyncio.run(прогнать())
    assert out["result"]["acp"]["stop_reason"] == "cancelled"


def test_запрос_разрешения_через_hitl(живой_движок, решение, monkeypatch):
    """ABOP_DEMO_ACP_ASK: движок спрашивает — мост делает заявку, человек разрешает."""
    monkeypatch.setenv("ABOP_DEMO_ACP_ASK", "1")
    from server import hitl_store

    async def прогнать():
        return await engine_acp.execute(dict(АГЕНТ), {}, "qa", user_context="спроси и сделай")
    out = asyncio.run(прогнать())

    заявки = [i for i in hitl_store._MEM.values() if i.get("channel") == "acp"]
    assert заявки, "разрешение демо-движка обязано стать заявкой HITL"
    assert out["result"]["acp"]["stop_reason"] == "end_turn", "allow — движение продолжилось"
    assert [a["имя"] for a in out["result"]["acp"]["артефакты"]], "файл записан после allow"


def test_отказ_человека_останавливает_движок(живой_движок, решение, monkeypatch):
    monkeypatch.setenv("ABOP_DEMO_ACP_ASK", "1")
    решение["как"] = "rejected"

    async def прогнать():
        return await engine_acp.execute(dict(АГЕНТ), {}, "qa", user_context="спроси и откажись")
    out = asyncio.run(прогнать())
    assert out["result"]["acp"]["stop_reason"] == "refusal", "человек сказал нет — движок встал"
    assert not out["result"]["acp"]["артефакты"], "без allow файлы не пишутся"

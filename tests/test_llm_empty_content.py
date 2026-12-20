# -*- coding: utf-8 -*-
"""Пустой content reasoning-модели (весь бюджет ушёл на «мышление») — уход к следующей модели каскада
с событием llm.cascade_fallback и без cooldown: до 20.12 уход был молчаливым, шаг инструментов оказывался
на flash без следа в журнале."""
import asyncio

from server import clients, model_pools, observability as obs

ТЕЛО = {
    "a": {"choices": [{"message": {"content": ""}, "finish_reason": "length"}],
          "usage": {"prompt_tokens": 10, "completion_tokens": 400}},
    "b": {"choices": [{"message": {"content": "ок"}, "finish_reason": "stop"}],
          "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
}


def test_пустой_content_уходит_по_каскаду_и_пишется_в_журнал(monkeypatch):
    события, зов = [], []

    class _Resp:
        def __init__(self, body):
            self._body = body

        def raise_for_status(self):
            pass

        def json(self):
            return self._body

    class _Cli:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            зов.append(json["model"])
            return _Resp(ТЕЛО[json["model"]])

    monkeypatch.setattr(obs, "log_event", lambda level, event, **fields: события.append((level, event, fields)))
    monkeypatch.setattr(clients, "_PROFILE_TS", 1.0)
    monkeypatch.setattr(clients.httpx, "AsyncClient", _Cli)
    monkeypatch.setattr(clients, "_admission", lambda: asyncio.Semaphore(4))
    monkeypatch.setattr(clients, "_route", lambda m: ("http://llm.test/v1", "k", m))
    monkeypatch.setattr(model_pools, "_COOLDOWN", {})

    r = asyncio.run(clients.chat([{"role": "user", "content": "привет"}], cascade=["a", "b"], max_tokens=400))
    assert (r["model"], r["text"], r["finish_reason"]) == ("b", "ок", "stop") and зов == ["a", "b"]
    уход = [s for s in события if s[1] == "llm.cascade_fallback"]
    assert len(уход) == 1 and уход[0][0] == "warning"
    assert уход[0][2]["model"] == "a" and уход[0][2]["base_url"] == "http://llm.test/v1"
    assert "empty content" in уход[0][2]["error"] and "max_tokens=400" in уход[0][2]["error"]
    assert model_pools._COOLDOWN == {}                            # бюджет лечится бюджетом, не отстоем


def test_все_модели_пустые_честный_отказ_с_причиной(monkeypatch):
    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return ТЕЛО["a"]

    class _Cli:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            return _Resp()

    monkeypatch.setattr(clients, "_PROFILE_TS", 1.0)
    monkeypatch.setattr(clients.httpx, "AsyncClient", _Cli)
    monkeypatch.setattr(clients, "_admission", lambda: asyncio.Semaphore(4))
    monkeypatch.setattr(clients, "_route", lambda m: ("http://llm.test/v1", "k", m))
    monkeypatch.setattr(model_pools, "_COOLDOWN", {})

    try:
        asyncio.run(clients.chat([{"role": "user", "content": "привет"}], cascade=["a"], max_tokens=400))
        raised = ""
    except RuntimeError as ex:
        raised = str(ex)
    assert "недоступны" in raised and "пустой content" in raised and "max_tokens=400" in raised

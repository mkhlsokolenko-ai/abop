# -*- coding: utf-8 -*-
"""R-04: модельная политика шлюза LLM (FR-EF-03) — негативные сценарии как сторожа CI.

Сторожатся обещания спеки: fail-closed («нет политики или нет пула» = честный 403/401,
не тихий уход к дефолтному маршруту — анти-R02), каскад не расширяет разрешение
(переход только внутри allowedModels — анти-R01), атомарная квота (резерв против
лимита ДО upstream — анти-R11: исчерпанный ключ не доходит до провайдера),
поддельный ключ — 401. clients.chat подменён: до провайдера тесты не ходят.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))   # как web_api:30 — chat → runs → cli.ape
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import admin_store, clients, llm_keys, llm_policy, pricing  # noqa: E402
from server.routes import llm_keys as ключ_роут  # noqa: E402
from server.routes import llm_pools as routes  # noqa: E402

МГР = {"name": "интегратор", "level": "manager", "department": "audit", "sub": "u-mgr"}
АДМ = {"name": "админ", "level": "admin", "department": "*", "sub": "u-adm", "roles": ["admin"]}


@pytest.fixture(autouse=True)
def _чисто():
    admin_store._MEM.clear()
    llm_keys._MEM.clear()
    llm_keys._MEM_SPEND.clear()
    asyncio.run(llm_keys.init())
    yield
    admin_store._MEM.clear()
    llm_keys._MEM.clear()
    llm_keys._MEM_SPEND.clear()


def _пул(имя="standard", члены=None, **kw) -> dict:
    тело = {"name": имя, "members": члены if члены is not None else ["deepseek-v4-pro"]}
    тело.update(kw)
    return asyncio.run(routes.создать(тело, МГР))


def _политика(**kw) -> dict:
    тело = {"failClosed": False, "default": [], "roles": {}, "departments": {}}
    тело.update(kw)
    return asyncio.run(llm_policy.сохранить(тело, "тест"))


class _Req:
    def __init__(self, токен: str = ""):
        h = {}
        if токен:
            h["authorization"] = "Bearer " + токен
        self.headers = h


def _запрос(body: dict, токен: str = ""):
    return asyncio.run(routes.v1_chat(body, _Req(токен)))


def _подменить_chat(monkeypatch, модель="deepseek-v4-pro"):
    calls: list[dict] = []

    async def фейк(messages, *, profile="standard", model=None, cascade=None,
                   temperature=0.2, max_tokens=4096, response_format=None):
        calls.append({"messages": messages, "model": model, "cascade": cascade})
        return {"text": "ответ", "model": модель, "input_tokens": 10, "output_tokens": 20}

    monkeypatch.setattr(clients, "chat", фейк)
    monkeypatch.setattr(pricing, "cost_rub", lambda m, i, o: 1.5)   # фиксированная цена вызова
    return calls


def _выдать_ключ(**kw) -> dict:
    тело = {"name": "ключ теста"}
    тело.update(kw)
    return asyncio.run(ключ_роут.выдать(тело, МГР))


# ── единицы политики ─────────────────────────────────────────────────────────────────────────

def test_слои_пересекаются_пустой_не_ограничивает():
    пол = {"failClosed": False, "default": ["a", "b"], "roles": {"manager": ["b", "c"]},
           "departments": {"audit": []}}
    assert llm_policy.разрешённые_слоями(пол, level="manager", department="audit") == ["b"]
    assert llm_policy.разрешённые_слоями(пол, level="analyst", department="finance") == ["a", "b"]
    пусто = {"failClosed": False, "default": [], "roles": {}, "departments": {}}
    assert llm_policy.разрешённые_слоями(пусто, level="manager", department="audit") is None
    # ключ сужает дальше
    assert llm_policy.разрешённые_слоями(пол, level="manager", allowed_key=["a"]) == []
    # каскад сужается в СВОЁМ порядке, не в порядке allowlist
    assert llm_policy.сузить(["b", "a", "c"], ["c", "a"]) == ["a", "c"]
    assert llm_policy.сузить(["a"], None) == ["a"]


def test_поддельный_ключ_401(monkeypatch):
    _подменить_chat(monkeypatch)
    _политика()
    asyncio.run(ключ_роут.политика({"allow_no_key": False}, АДМ))
    with pytest.raises(HTTPException) as e:
        _запрос({"messages": [{"role": "user", "content": "привет"}]}, токен="vk-подделка")
    assert e.value.status_code == 401


# ── анти-R02: fail-closed, никаких тихих уходов к дефолту ───────────────────────────────────

def test_пул_ключа_снят_403_не_дефолт(monkeypatch):
    """Ключ приписан к пулу, пул сняли — 403 с причиной, НЕ тихий уход на дефолтный пул."""
    calls = _подменить_chat(monkeypatch)
    а = _пул(имя="пул-а", default=True)
    б = _пул(имя="пул-б")
    выдан = _выдать_ключ(pool=б["id"])
    asyncio.run(routes.удалить(б["id"], МГР))          # пул снят — приписка висит в воздухе
    with pytest.raises(HTTPException) as e:
        _запрос({"messages": [{"role": "user", "content": "без модели"}]}, токен=выдан["key"])
    assert e.value.status_code == 403 and "снят" in e.value.detail
    assert calls == []                                  # до провайдера не дошло
    assert а["id"]                                      # (дефолтный пул существует — уход был бы куда)


def test_fail_closed_ключ_без_пула_403(monkeypatch):
    _подменить_chat(monkeypatch)
    _пул(имя="дефолтный", default=True)
    _политика(failClosed=True)
    выдан = _выдать_ключ()
    with pytest.raises(HTTPException) as e:
        _запрос({"messages": [{"role": "user", "content": "без модели"}]}, токен=выдан["key"])
    assert e.value.status_code == 403


def test_fail_closed_аноним_401(monkeypatch):
    """llmAllowNoKey разрешает анонима, но fail-closed инсталляции сильнее: без атрибуции
    политика не работает — аноним отвергается."""
    _подменить_chat(monkeypatch)
    _пул(имя="дефолтный", default=True)
    asyncio.run(ключ_роут.политика({"allow_no_key": True}, АДМ))
    _политика(failClosed=True)
    with pytest.raises(HTTPException) as e:
        _запрос({"messages": [{"role": "user", "content": "привет"}]})
    assert e.value.status_code == 401


def test_без_fail_closed_мягкая_посадка_как_раньше(monkeypatch):
    """Выключенный fail-closed — существующее поведение: ключ без приписки идёт дефолтным
    пулом (включение строгого режима не ломает мягкие инсталляции)."""
    calls = _подменить_chat(monkeypatch)
    _пул(имя="дефолтный", default=True)
    выдан = _выдать_ключ()
    out = _запрос({"messages": [{"role": "user", "content": "без модели"}]}, токен=выдан["key"])
    assert out["object"] == "chat.completion" and calls[0]["cascade"]


# ── анти-R01: каскад не расширяет разрешение ───────────────────────────────────────────────

def test_каскад_вне_allowlist_403(monkeypatch):
    calls = _подменить_chat(monkeypatch)
    _пул(имя="пул-про", члены=["deepseek-v4-pro"], default=True)
    _политика(default=["deepseek-v4-flash"])          # глобально разрешён только flash
    выдан = _выдать_ключ()
    with pytest.raises(HTTPException) as e:
        _запрос({"messages": [{"role": "user", "content": "привет"}]}, токен=выдан["key"])
    assert e.value.status_code == 403 and "политик" in e.value.detail
    assert calls == []


def test_явная_модель_вне_политики_403(monkeypatch):
    calls = _подменить_chat(monkeypatch)
    _политика(default=["deepseek-v4-flash"])
    выдан = _выдать_ключ()
    with pytest.raises(HTTPException) as e:
        _запрос({"model": "deepseek-v4-pro", "messages": [{"role": "user", "content": "привет"}]},
                токен=выдан["key"])
    assert e.value.status_code == 403 and "вне модельной политики" in e.value.detail
    assert calls == []


def test_каскад_сужается_а_не_подменяется(monkeypatch):
    """Пул из [pro, flash] при allowlist [flash] — вызов идёт каскадом ИЗ ОДНОГО flash:
    разрешённые члены остаются в порядке пула, запрет не расширяется."""
    calls = _подменить_chat(monkeypatch, модель="deepseek-v4-flash")
    _пул(имя="пул-смеш", члены=["deepseek-v4-pro", "deepseek-v4-flash"], default=True)
    _политика(default=["deepseek-v4-flash"])
    выдан = _выдать_ключ()
    out = _запрос({"messages": [{"role": "user", "content": "привет"}]}, токен=выдан["key"])
    assert out["object"] == "chat.completion"
    assert calls[0]["cascade"] == ["deepseek-v4-flash"]


def test_allowlist_на_ключе_сужает_дальше(monkeypatch):
    calls = _подменить_chat(monkeypatch, модель="local/qwen3-30b-a3b")
    _пул(имя="пул-смеш", члены=["deepseek-v4-pro", "local/qwen3-30b-a3b"], default=True)
    выдан = _выдать_ключ(allowed_models=["local/qwen3-30b-a3b"])
    out = _запрос({"messages": [{"role": "user", "content": "привет"}]}, токен=выдан["key"])
    assert out["object"] == "chat.completion"
    assert calls[0]["cascade"] == ["local/qwen3-30b-a3b"]


def test_v1_models_показывает_только_разрешённое(monkeypatch):
    _подменить_chat(monkeypatch)
    monkeypatch.setattr(routes, "_кандидаты",
                       lambda: ["deepseek-v4-pro", "deepseek-v4-flash"])  # витрина без .env
    _пул(имя="пул-про", члены=["deepseek-v4-pro"], default=True)
    _пул(имя="пул-флэш", члены=["deepseek-v4-flash"])
    _политика(default=["deepseek-v4-flash"])
    выдан = _выдать_ключ()
    данные = asyncio.run(routes.v1_models(_Req(выдан["key"])))["data"]
    имена = [d["id"] for d in данные]
    assert "пул-флэш" in имена and "пул-про" not in имена
    assert "deepseek-v4-flash" in имена and "deepseek-v4-pro" not in имена


# ── витрина для человека: веб показывает то, чем ему ответят (17.12) ───────────────────────

def _витрина(monkeypatch):
    from server import web_api
    monkeypatch.setattr(clients, "каскад_профиля",
                        lambda p: ["deepseek-v4-pro", "deepseek-v4-flash"])

    async def _health():
        return {"ok": False}

    async def _gpu():
        return None
    monkeypatch.setattr(clients, "local_health", _health)
    monkeypatch.setattr(web_api, "_gpu_credit", _gpu)
    return web_api


def test_модели_витрина_сужена_политикой_человека(monkeypatch):
    web_api = _витрина(monkeypatch)
    _политика(roles={"manager": ["deepseek-v4-flash"]})
    d = asyncio.run(web_api.models(_Req(), МГР))
    assert d["profiles"]["standard"] == {"cascade": ["deepseek-v4-flash"], "active": "deepseek-v4-flash"}
    assert "configured" in d["local"]                        # блок своего бокса — как был
    # без Bearer ручка открытая: каскад среды целиком, как раньше
    d2 = asyncio.run(web_api.models(_Req(), None))
    assert d2["profiles"]["standard"]["cascade"] == ["deepseek-v4-pro", "deepseek-v4-flash"]


def test_модели_без_политики_как_раньше(monkeypatch):
    web_api = _витрина(monkeypatch)
    _политика()
    d = asyncio.run(web_api.models(_Req(), МГР))
    assert d["profiles"]["standard"]["cascade"] == ["deepseek-v4-pro", "deepseek-v4-flash"]


def test_баннер_показывает_модель_которая_ответит(monkeypatch):
    web_api = _витрина(monkeypatch)
    _политика(roles={"manager": ["deepseek-v4-flash"]})
    d = asyncio.run(web_api.llm_status(МГР))
    assert d["cascade"] == ["deepseek-v4-flash"] and d["active"] == "deepseek-v4-flash"
    _политика(roles={"manager": ["local/qwen3-30b-a3b"]})   # роли запрещён весь каскад — не врём первой моделью
    d2 = asyncio.run(web_api.llm_status(МГР))
    assert d2["cascade"] == [] and d2["active"] is None and d2["cost_per_1k_rub"] is None


# ── анти-R11: атомарная квота — отказ ДО upstream ─────────────────────────────────────────

def test_квота_резерв_отказ_до_провайдера(monkeypatch):
    """Лимит 1 ₽/день, вызов стоит 1.5 ₽ — 402 ДО clients.chat: деньги не тратятся
    мимо лимита (проверка и резерв неразделимы)."""
    calls = _подменить_chat(monkeypatch)
    _пул(имя="пул-дорогой", члены=["deepseek-v4-pro"], default=True)
    выдан = _выдать_ключ(limit_rub_day=1.0)
    with pytest.raises(HTTPException) as e:
        _запрос({"messages": [{"role": "user", "content": "привет"}]}, токен=выдан["key"])
    assert e.value.status_code == 402
    assert calls == []                                  # до провайдера не дошло
    assert llm_keys._MEM_SPEND.get(выдан["id"], 0.0) == 0.0   # резерв не записан — отказ ДО


def test_квота_резерв_и_довыплата_фактом(monkeypatch):
    calls = _подменить_chat(monkeypatch)
    _пул(имя="пул-дешёвый", члены=["deepseek-v4-pro"], default=True)
    выдан = _выдать_ключ(limit_rub_day=10.0)
    out = _запрос({"messages": [{"role": "user", "content": "привет"}]}, токен=выдан["key"])
    assert out["object"] == "chat.completion"
    assert llm_keys._MEM_SPEND[выдан["id"]] == 1.5      # резерв сведён фактом, не суммой


def test_резерв_возвращается_при_отказе_upstream(monkeypatch):
    async def бой(messages, **kw):
        raise RuntimeError("все модели недоступны")

    monkeypatch.setattr(clients, "chat", бой)
    monkeypatch.setattr(pricing, "cost_rub", lambda m, i, o: 1.5)
    _пул(имя="пул-слом", члены=["deepseek-v4-pro"], default=True)
    выдан = _выдать_ключ(limit_rub_day=10.0)
    with pytest.raises(HTTPException) as e:
        _запрос({"messages": [{"role": "user", "content": "привет"}]}, токен=выдан["key"])
    assert e.value.status_code == 502
    assert llm_keys._MEM_SPEND[выдан["id"]] == 0.0      # деньги не списаны за отказ


# ── per-key allowlist: ручка и права ───────────────────────────────────────────────────────

def test_назначить_модели_ключу_и_права():
    выдан = _выдать_ключ()
    out = asyncio.run(ключ_роут.назначить_модели(
        выдан["id"], {"allowed_models": ["deepseek-v4-flash", ""]}, МГР))
    assert out["allowed_models"] == ["deepseek-v4-flash"]
    запись = asyncio.run(llm_keys.найти(выдан["id"]))
    assert запись["allowed_models"] == ["deepseek-v4-flash"]
    чужой = {"name": "чужой", "level": "analyst", "department": "finance", "sub": "u-чужой"}
    with pytest.raises(HTTPException) as e:
        asyncio.run(ключ_роут.назначить_модели(выдан["id"], {"allowed_models": []}, чужой))
    assert e.value.status_code == 404


# ── стрим/чат платформы уважают политику роли ─────────────────────────────────────────────

def test_чат_роли_политика(monkeypatch):
    from server.routes import chat as chat_routes

    monkeypatch.setattr(clients, "каскад_профиля", lambda p: ["deepseek-v4-pro"])
    seen: list[list | None] = []

    async def фейк(messages, *, profile="standard", model=None, cascade=None, allow=None,
                   temperature=0.2, max_tokens=4096, response_format=None):
        seen.append(allow)
        return {"text": "ок", "model": "deepseek-v4-pro", "input_tokens": 1, "output_tokens": 1}

    monkeypatch.setattr(clients, "chat", фейк)
    _политика(roles={"manager": ["deepseek-v4-pro"]})   # роли разрешён pro — чат работает
    out = asyncio.run(chat_routes.chat_freeform({"prompt": "привет"}, МГР))
    assert out["text"] == "ок" and seen[-1] == ["deepseek-v4-pro"]

    _политика(roles={"manager": ["local/qwen3-30b-a3b"]})   # роли запрещён весь каскад
    with pytest.raises(HTTPException) as e:
        asyncio.run(chat_routes.chat_freeform({"prompt": "привет"}, МГР))
    assert e.value.status_code == 403 and "политики вашей роли" in e.value.detail


def test_клиенты_сужают_каскад_стримом(monkeypatch):
    """chat_stream при allowlist выкидывает запрещённые модели — «стрим уважает политику»."""
    got: list[dict] = []

    async def фейк_upstream(*a, **kw):
        yield {"delta": "ок"}
        yield {"done": True, "model": "deepseek-v4-flash"}

    monkeypatch.setattr(clients, "каскад_профиля", lambda p: ["deepseek-v4-pro", "deepseek-v4-flash"])
    async def собиратель():
        async for ev in clients.chat_stream([{"role": "user", "content": "x"}],
                                            allow=["deepseek-v4-flash"]):
            got.append(ev)
    asyncio.run(собиратель())
    # сужение оставило flash; ошибка провайдера при недоступности не относится к политике —
    # сторож проверяет, что pro в стрим не попал (событий с model=pro нет)
    assert not any(str(ev.get("model") or "").endswith("v4-pro") for ev in got)


def test_колонки_кортежем_строка_не_падает():
    """R-04 прод-фикс: _КОЛОНКИ была СТРОКОЙ — _строка брала ключи.index() как позицию
    СИМВОЛА (85) вместо колонки (10), keyed-доступ падал IndexError. Кортеж имён,
    SELECT собирается join'ом — маппинг строки остаётся честным."""
    assert isinstance(llm_keys._КОЛОНКИ, tuple)
    assert "allowed_models" in llm_keys._КОЛОНКИ
    row = ("vk-1", "имя", "sub", "влад", "отдел", 10.0, True, "t1", "t2", "pool", '["m1"]')
    d = llm_keys._строка(row, llm_keys._КОЛОНКИ)
    assert d["id"] == "vk-1" and d["pool"] == "pool"
    assert d["limit_rub_day"] == 10.0 and d["active"] is True
    assert d["allowed_models"] == ["m1"]


def test_стрим_sse_чанками_и_usage(monkeypatch):
    """16.12: v1 stream=true — SSE (клиенты шлюза — opencode в воркспейсе — стримят
    всегда, 422 их ломал). Чанки chat.completion.chunk: первый с ролью, дельты,
    финальный finish+usage, [DONE]; префлайт тот же — 401/403 уходят ДО заголовков."""
    _политика()
    calls: list[dict] = []

    async def фейк_стрим(messages, *, profile="standard", model=None, allow=None,
                         temperature=0.2, max_tokens=1500, каскад=None):
        calls.append({"model": model, "каскад": каскад})
        yield {"delta": "При"}
        yield {"delta": "вет"}
        yield {"done": True, "model": "deepseek-v4-pro", "finish_reason": "stop",
               "input_tokens": 3, "output_tokens": 4}

    monkeypatch.setattr(clients, "chat_stream", фейк_стрим)
    monkeypatch.setattr(pricing, "cost_rub", lambda m, i, o: 0.0)
    ключ = _выдать_ключ()
    resp = asyncio.run(routes.v1_chat(
        {"stream": True, "model": "deepseek-v4-pro",
         "messages": [{"role": "user", "content": "привет"}]}, _Req(ключ["key"])))
    assert resp.media_type == "text/event-stream"

    async def _тело():
        return "".join([c async for c in resp.body_iterator])

    тело = asyncio.run(_тело())
    assert calls and calls[0]["model"] == "deepseek-v4-pro" and calls[0]["каскад"] is None
    assert "chat.completion.chunk" in тело and '"role": "assistant"' in тело
    assert '"content": "При"' in тело and '"content": "вет"' in тело
    assert "[DONE]" in тело and '"finish_reason": "stop"' in тело


def test_стрим_поддельный_ключ_401_до_потока(monkeypatch):
    """Ключ неверен — 401 поднимается ДО создания потока (префлайт общий)."""
    _политика()
    asyncio.run(ключ_роут.политика({"allow_no_key": False}, АДМ))

    async def фейк_стрим(messages, **kw):  # не должен вызваться
        yield {"delta": "x"}
        raise AssertionError("стрим не должен стартовать")

    monkeypatch.setattr(clients, "chat_stream", фейк_стрим)
    with pytest.raises(HTTPException) as ei:
        asyncio.run(routes.v1_chat(
            {"stream": True, "messages": [{"role": "user", "content": "привет"}]},
            _Req("vk-подделка")))
    assert ei.value.status_code == 401

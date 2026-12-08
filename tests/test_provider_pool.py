# -*- coding: utf-8 -*-
"""P2-7: пул учёток провайдера — ротация и продление входа.

Пул держит N учёток и переключает запросы прозрачно для агента: отказ ключа/квоты
одной учётки не рвёт запрос — та же модель пробует следующую (клиенты не знают о
пуле). Ротация round-robin размазывает нагрузку; отказавшая учётка уходит в
cooldown по типу ошибки (FR-7). Учёток нет — ключ провайдера единственным
участником, мир до пула.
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

from server import clients, providers_store as ps, web_api  # noqa: E402


@pytest.fixture(autouse=True)
def реестр():
    ps._MEM = [{
        "id": "moonshot", "name": "Kimi", "base_url": "https://api.moonshot.cn/v1",
        "api_key": "sk-prov-key", "enabled": True,
        "models": [{"id": "kimi-k2"}],
        "accounts": [
            {"id": "a1", "api_key": "sk-acc-1", "enabled": True, "note": ""},
            {"id": "a2", "api_key": "sk-acc-2", "enabled": True, "note": ""},
        ],
    }]
    ps._ACCT_COOLDOWN.clear()
    ps._RR.clear()
    yield ps
    ps._MEM = []
    ps._ACCT_COOLDOWN.clear()
    ps._RR.clear()


# ── пул_модели: состав и порядок ────────────────────────────────────────────────────────────
def test_пул_из_учёток_и_ключ_провайдера_как_фолбэк():
    пул = ps.пул_модели("kimi-k2")
    assert пул and пул["base_url"].endswith("moonshot.cn/v1") and пул["real_model"] == "kimi-k2"
    assert [к["key"] for к in пул["ключи"]] == ["sk-acc-1", "sk-acc-2"]
    assert [к["acct"] for к in пул["ключи"]] == ["moonshot/a1", "moonshot/a2"]
    # учёток нет — ключ провайдера единственным участником (мир до пула)
    ps._MEM[0]["accounts"] = []
    пул = ps.пул_модели("kimi-k2")
    assert [к["key"] for к in пул["ключи"]] == ["sk-prov-key"]
    assert пул["ключи"][0]["acct"] == "moonshot/-"
    # не из реестра — пул не участвует, живёт прежний маршрут
    assert ps.пул_модели("local/qwen") is None


def test_выключенная_учётка_не_в_пуле():
    ps._MEM[0]["accounts"][1]["enabled"] = False
    пул = ps.пул_модели("kimi-k2")
    assert [к["key"] for к in пул["ключи"]] == ["sk-acc-1"]


def test_ротация_round_robin_размазывает():
    первый = ps.пул_модели("kimi-k2")["ключи"][0]["key"]
    второй = ps.пул_модели("kimi-k2")["ключи"][0]["key"]
    третий = ps.пул_модели("kimi-k2")["ключи"][0]["key"]
    assert {первый, второй} == {"sk-acc-1", "sk-acc-2"}, "два вызова — две разные учётки"
    assert третий in {"sk-acc-1", "sk-acc-2"}


def test_остывшая_учётка_выпадает_из_пула():
    ps.за_ошибку_учётки("moonshot/a1", "provider_auth")
    пул = ps.пул_модели("kimi-k2")
    assert [к["key"] for к in пул["ключи"]] == ["sk-acc-2"], "ключ отвергнут — учётка надолго"


# ── chat: отказ учётки не рвёт запрос ───────────────────────────────────────────────────────
class _Resp:
    def __init__(self, тело):
        self._тело = тело

    def raise_for_status(self):
        pass

    def json(self):
        return self._тело


def _мок_чат(monkeypatch, ответы: dict, жур: list):
    """answers: ключ → тело ответа ИЛИ текст исключения (raise). жур: увиденные ключи."""
    class _Cli:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            ключ = (headers or {}).get("Authorization", "").removeprefix("Bearer ")
            жур.append(ключ)
            res = ответы.get(ключ)
            if isinstance(res, Exception):
                raise res
            return _Resp(res)

    monkeypatch.setattr(clients, "_PROFILE_TS", 1.0)
    monkeypatch.setattr(clients.httpx, "AsyncClient", _Cli)
    monkeypatch.setattr(clients, "_admission", lambda: asyncio.Semaphore(4))
    from server import model_pools
    monkeypatch.setattr(model_pools, "_COOLDOWN", {})


ОК = {"choices": [{"message": {"content": "ответ"}, "finish_reason": "stop"}],
      "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


def test_401_учётки_переключает_на_следующую(monkeypatch):
    жур = []
    _мок_чат(monkeypatch, {"sk-acc-1": RuntimeError("401 Unauthorized"),
                           "sk-acc-2": ОК}, жур)
    r = asyncio.run(clients.chat([{"role": "user", "content": "привет"}], model="kimi-k2"))
    assert r["text"] == "ответ"
    assert жур == ["sk-acc-1", "sk-acc-2"], "та же модель, другой ключ — агент не заметил"
    assert ps.учётка_в_cooldown("moonshot/a1"), "отвергнутый ключ остыл надолго"


def test_все_учётки_мертвы_каскад_честно_падает(monkeypatch):
    жур = []
    _мок_чат(monkeypatch, {"sk-acc-1": RuntimeError("401 Unauthorized"),
                           "sk-acc-2": RuntimeError("401 Unauthorized")}, жур)
    with pytest.raises(RuntimeError, match="Все модели каскада"):
        asyncio.run(clients.chat([{"role": "user", "content": "привет"}], model="kimi-k2"))
    assert жур == ["sk-acc-1", "sk-acc-2"]


def test_таймаут_не_лечится_сменой_учётки(monkeypatch):
    """Ключ ни при чём — смена лица бессмысленна (FR-7): сразу к следующей модели."""
    жур = []
    _мок_чат(monkeypatch, {"sk-acc-1": RuntimeError("timeout: ReadTimeout"),
                           "sk-acc-2": ОК}, жур)
    with pytest.raises(RuntimeError, match="Все модели каскада"):
        asyncio.run(clients.chat([{"role": "user", "content": "привет"}], model="kimi-k2"))
    assert жур == ["sk-acc-1"], "второй ключ по таймауту не трогаем"


def test_без_учёток_ключ_провайдера_работает_как_раньше(monkeypatch):
    ps._MEM[0]["accounts"] = []
    жур = []
    _мок_чат(monkeypatch, {"sk-prov-key": ОК}, жур)
    r = asyncio.run(clients.chat([{"role": "user", "content": "привет"}], model="kimi-k2"))
    assert r["text"] == "ответ" and жур == ["sk-prov-key"]


# ── chat_stream: переключение до первого токена ─────────────────────────────────────────────
class _StreamResp:
    def __init__(self, строки):
        self._строки = строки

    def raise_for_status(self):
        pass

    async def aiter_lines(self):
        for s in self._строки:
            yield s


class _StreamCtx:
    def __init__(self, r):
        self._r = r

    async def __aenter__(self):
        return self._r

    async def __aexit__(self, *a):
        return False


def _мок_стрим(monkeypatch, ответы: dict, жур: list):
    class _Cli:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, метод, url, headers=None, json=None):
            ключ = (headers or {}).get("Authorization", "").removeprefix("Bearer ")
            жур.append(ключ)
            res = ответы.get(ключ)
            if isinstance(res, Exception):
                raise res
            return _StreamCtx(_StreamResp(res))

    monkeypatch.setattr(clients.httpx, "AsyncClient", _Cli)
    monkeypatch.setattr(clients, "_admission", lambda: asyncio.Semaphore(4))


def _собрать_стрим(ответы, жур):
    out = []
    async def _тик():
        async for ч in clients.chat_stream([{"role": "user", "content": "привет"}], model="kimi-k2"):
            out.append(ч)
    asyncio.run(_тик())
    return out


def test_стрим_переключает_учётку_до_первого_токена(monkeypatch):
    жур = []
    чанки = ["data: " + __import__("json").dumps(
        {"choices": [{"delta": {"content": "при"}, "finish_reason": None}]})]
    _мок_стрим(monkeypatch, {"sk-acc-1": RuntimeError("429 rate limit"),
                             "sk-acc-2": чанки + ["data: [DONE]"]}, жур)
    out = _собрать_стрим(None, жур)
    assert [ч for ч in out if "delta" in ч] == [{"delta": "при"}]
    assert out[-1]["done"] and out[-1]["model"] == "kimi-k2"
    assert жур == ["sk-acc-1", "sk-acc-2"]


def test_стрим_середина_ответа_не_переключается(monkeypatch):
    """Дельты уже у клиента: смена учётки посреди ответа склеила бы два ответа (ADR-097)."""
    жур = []
    j = __import__("json")
    чанки = ["data: " + j.dumps({"choices": [{"delta": {"content": "по"}, "finish_reason": None}]}),
             "data: " + j.dumps({"choices": [{"delta": {"content": "лу"}, "finish_reason": None}]}),
             "data: boom"]
    _мок_стрим(monkeypatch, {"sk-acc-1": чанки, "sk-acc-2": чанки}, жур)
    out = _собрать_стрим(None, жур)
    assert жур == ["sk-acc-1"], "повторного захода с другим ключом нет"
    assert [ч for ч in out if "delta" in ч] == [{"delta": "по"}, {"delta": "лу"}]


# ── ручки пула ──────────────────────────────────────────────────────────────────────────────
def test_ручки_учёток_админ(monkeypatch):
    async def _сохранить(pid, тело, кем="dev"):
        assert pid == "moonshot"
        return {"id": тело.get("id") or "acct-1", "provider_id": pid}

    async def _удалить(pid, aid):
        assert (pid, aid) == ("moonshot", "acct-1")

    monkeypatch.setattr(ps, "учётка_сохранить", _сохранить)
    monkeypatch.setattr(ps, "учётка_удалить", _удалить)
    client = TestClient(web_api.app)
    r = client.post("/api/admin/providers/moonshot/accounts", json={"api_key": "sk-new"})
    assert r.status_code == 200 and r.json()["ок"] and r.json()["id"] == "acct-1", r.text
    r2 = client.post("/api/admin/providers/moonshot/accounts/acct-1",
                     json={"api_key": "***", "enabled": False})
    assert r2.status_code == 200, r2.text
    r3 = client.delete("/api/admin/providers/moonshot/accounts/acct-1")
    assert r3.status_code == 200, r3.text
    # без ключа учётку не заводят: пустой ключ — не операция, а ошибка ввода
    r4 = client.post("/api/admin/providers/moonshot/accounts", json={"api_key": ""})
    assert r4.status_code == 422


def test_список_для_api_маскирует_ключи_учёток():
    async def _тик():
        return await ps.список_для_api()
    out = asyncio.run(_тик())
    п = [x for x in out if x["id"] == "moonshot"][0]
    ключи = [а["ключ"] for а in п["учётки"]]
    assert all("***" in к for к in ключи) and "sk-acc-1" not in str(out)

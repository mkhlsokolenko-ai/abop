# -*- coding: utf-8 -*-
"""§5.6+§5.8: пулы моделей и внешний OpenAI-эндпоинт LLM.

Сторожатся обещания: пул — упорядоченный каскад с балансировкой/фейловером и дневным
лимитом; дефолтный пул ровно один (переносится, не снимается); локальный контур —
только local/-модели; эндпоинт авторизуется вирт-ключом (Bearer vk-…), без ключа — 401
если политика запретила; исчерпание ключа — 402 до вызова; стрим — SSE (16.12); ответ —
OpenAI-формат с настоящим usage; списание ₽ идёт ключу и пулу. clients.chat подменён —
до провайдера тесты не ходят, проверяется маршрут (cascade=члены пула).
"""
from __future__ import annotations

import asyncio
import hashlib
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

from server import clients, llm_keys, pricing  # noqa: E402
from server.routes import llm_pools as routes  # noqa: E402

МГР = {"name": "интегратор", "level": "manager", "department": "audit", "sub": "u-mgr"}
АДМ = {"name": "админ", "level": "admin", "department": "*", "sub": "u-adm", "roles": ["admin"]}
АНЛ = {"name": "аналитик", "level": "analyst", "department": "audit", "sub": "u-anl"}


@pytest.fixture(autouse=True)
def _чисто():
    from server import admin_store
    admin_store._MEM.clear()
    llm_keys._MEM.clear()
    llm_keys._MEM_SPEND.clear()
    asyncio.run(llm_keys.init())
    yield
    admin_store._MEM.clear()
    llm_keys._MEM.clear()
    llm_keys._MEM_SPEND.clear()


def _пул(имя="standard", члены=None, u=МГР, **kw) -> dict:
    тело = {"name": имя, "members": члены if члены is not None else ["deepseek-v4-pro", "local/qwen3-30b-a3b"]}
    тело.update(kw)
    return asyncio.run(routes.создать(тело, u))


class _Req:
    def __init__(self, токен: str = ""):
        h = {}
        if токен:
            h["authorization"] = "Bearer " + токен
        self.headers = h


def _запрос(body: dict, токен: str = ""):
    return asyncio.run(routes.v1_chat(body, _Req(токен)))


def _подменить_chat(monkeypatch, text="ответ", модель="deepseek-v4-pro", вход=10, выход=20):
    calls: list[dict] = []

    async def фейк(messages, *, profile="standard", model=None, cascade=None,
                   temperature=0.2, max_tokens=4096, response_format=None):
        calls.append({"messages": messages, "model": model, "cascade": cascade,
                      "temperature": temperature, "max_tokens": max_tokens})
        return {"text": text, "model": модель, "input_tokens": вход, "output_tokens": выход}

    monkeypatch.setattr(clients, "chat", фейк)
    monkeypatch.setattr(pricing, "cost_rub", lambda m, i, o: 1.5)   # фиксированная цена вызова
    return calls


# ── CRUD пулов ────────────────────────────────────────────────────────────────────────────────

def test_жизненный_цикл_и_каскад():
    п = _пул(scope=["audit", "finance"], limit_rub_day=100)
    assert п["id"].startswith("pool-") and п["members"] == ["deepseek-v4-pro", "local/qwen3-30b-a3b"]
    assert п["failover"] is True and п["strategy"] == "priority"
    список = asyncio.run(routes.список(АНЛ))
    assert список["pools"][0]["id"] == п["id"]
    assert all(isinstance(m, str) and m for m in список["candidates"])   # env-каскад/реестр машины
    # правка: каскад и параметры
    прав = asyncio.run(routes.править(п["id"], {"name": "standard", "members": ["local/qwen3-30b-a3b"],
                                                "strategy": "round", "failover": False, "local": True}, МГР))
    assert прав["members"] == ["local/qwen3-30b-a3b"] and прав["failover"] is False
    assert asyncio.run(routes.удалить(п["id"], МГР))["ok"] is True
    assert not (asyncio.run(routes.список(АДМ)))["pools"]


def test_валидация_и_права():
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as ex:      # analyst не создаёт пулы
        _пул(u=АНЛ)
    assert ex.value.status_code == 403
    _пул(имя="основной")
    with pytest.raises(HTTPException) as ex:
        _пул(имя="ОСНОВНОЙ")                     # регистронезависимый дубль
    assert ex.value.status_code == 409
    with pytest.raises(HTTPException) as ex:
        _пул(имя="пустой", члены=[])
    assert ex.value.status_code == 422
    with pytest.raises(HTTPException) as ex:      # локальный контур — только local/
        _пул(имя="периметр", члены=["deepseek-v4-pro"], local=True)
    assert ex.value.status_code == 422
    with pytest.raises(HTTPException) as ex:
        _пул(имя="хитрый", strategy="random")
    assert ex.value.status_code == 422


def test_дефолт_один_и_не_снимается():
    from fastapi import HTTPException
    а = _пул(имя="пул-а", default=True)
    б = _пул(имя="пул-б", default=True)
    пулы = {p["name"]: p for p in asyncio.run(routes.список(АДМ))["pools"]}
    assert пулы["пул-а"]["default"] is False and пулы["пул-б"]["default"] is True   # перенос
    with pytest.raises(HTTPException) as ex:
        asyncio.run(routes.удалить(б["id"], МГР))
    assert ex.value.status_code == 422
    # дефолт переносится правкой, тогда старый можно снять
    asyncio.run(routes.править(а["id"], {"name": "пул-а", "members": ["local/qwen3-30b-a3b"], "default": True}, МГР))
    assert asyncio.run(routes.удалить(б["id"], МГР))["ok"] is True


def test_роутинг():
    from fastapi import HTTPException
    лёг = _пул(имя="лёгкий", члены=["deepseek-v4-flash"])
    слож = _пул(имя="сложный", члены=["deepseek-v4-pro"])
    with pytest.raises(HTTPException) as ex:      # роутинг — админ
        asyncio.run(routes.роутинг({"on": True, "fast": лёг["id"]}, МГР))
    assert ex.value.status_code == 403
    роут = asyncio.run(routes.роутинг({"on": True, "fast": лёг["id"], "complex": слож["id"]}, АДМ))
    assert роут == {"on": True, "fast": лёг["id"], "complex": слож["id"]}
    with pytest.raises(HTTPException) as ex:      # несуществующий пул
        asyncio.run(routes.роутинг({"fast": "pool-nope"}, АДМ))
    assert ex.value.status_code == 422
    assert (asyncio.run(routes.список(АДМ)))["routing"]["fast"] == лёг["id"]


def test_каскад_пула_ротация_и_фейловер():
    п = {"members": ["a", "b", "c"], "strategy": "round", "failover": True}
    к1 = routes._каскад_пула(п)
    assert set(к1) == {"a", "b", "c"}             # ротация — тот же состав, старт сдвинут
    assert routes._каскад_пула({"members": ["a", "b"], "failover": False}) == ["a"]
    assert routes._каскад_пула({"members": ["a"]}) == ["a"]


# ── §5.8: внешний эндпоинт ────────────────────────────────────────────────────────────────────

def test_эндпоинт_без_ключа_по_политике(monkeypatch):
    from server import admin_store
    from fastapi import HTTPException
    _подменить_chat(monkeypatch)
    asyncio.run(admin_store.save("llmAllowNoKey", False, editor="тест"))   # запрет
    with pytest.raises(HTTPException) as ex:
        _запрос({"messages": [{"role": "user", "content": "привет"}]})
    assert ex.value.status_code == 401
    asyncio.run(admin_store.save("llmAllowNoKey", True, editor="тест"))    # разрешили — запрос идёт
    assert _запрос({"messages": [{"role": "user", "content": "привет"}]})["object"] == "chat.completion"


def test_эндпоинт_по_имени_пула(monkeypatch):
    вызовы = _подменить_chat(monkeypatch, text="привет из каскада", вход=3, выход=7)
    _пул(имя="standard", члены=["deepseek-v4-pro", "local/qwen3-30b-a3b"])
    out = _запрос({"messages": [{"role": "user", "content": "вопрос"}], "model": "standard"})
    assert вызовы[0]["cascade"] == ["deepseek-v4-pro", "local/qwen3-30b-a3b"]
    assert вызовы[0]["model"] is None              # каскад есть — модель задаёт он
    assert out["id"].startswith("chatcmpl-")
    assert out["choices"][0]["message"]["content"] == "привет из каскада"
    assert out["choices"][0]["finish_reason"] == "stop"
    assert out["usage"] == {"prompt_tokens": 3, "completion_tokens": 7, "total_tokens": 10,
                            # ₽ в ответе (Д8): клиент шлюза показывает «сколько стоило» без биллинга
                            "cost_rub": 1.5}
    assert out["model"] == "standard"


def test_эндпоинт_auto_по_роутингу(monkeypatch):
    вызовы = _подменить_chat(monkeypatch)
    лёг = _пул(имя="лёгкий", члены=["deepseek-v4-flash"])
    слож = _пул(имя="сложный", члены=["deepseek-v4-pro"], default=True)
    asyncio.run(routes.роутинг({"on": True, "fast": лёг["id"], "complex": слож["id"]}, АДМ))
    _запрос({"messages": [{"role": "user", "content": "короткий вопрос"}], "model": "auto"})
    assert вызовы[-1]["cascade"] == ["deepseek-v4-flash"]        # до 6 000 символов — лёгкое
    _запрос({"messages": [{"role": "user", "content": "длинный " * 1000}], "model": "auto"})
    assert вызовы[-1]["cascade"] == ["deepseek-v4-pro"]          # свыше — сложное
    # роутинг выключен — «auto» падает в дефолтный
    asyncio.run(routes.роутинг({"on": False}, АДМ))
    _запрос({"messages": [{"role": "user", "content": "короткий"}], "model": "auto"})
    assert вызовы[-1]["cascade"] == ["deepseek-v4-pro"]


def test_эндпоинт_точная_модель(monkeypatch):
    вызовы = _подменить_chat(monkeypatch, модель="deepseek-v4-flash")
    out = _запрос({"messages": [{"role": "user", "content": "вопрос"}], "model": "deepseek-v4-flash",
                   "temperature": 0.5, "max_tokens": 100})
    assert вызовы[0]["cascade"] is None and вызовы[0]["model"] == "deepseek-v4-flash"
    assert вызовы[0]["temperature"] == 0.5 and вызовы[0]["max_tokens"] == 100
    assert out["model"] == "deepseek-v4-flash"


def test_ключ_атрибция_и_лимит(monkeypatch):
    вызовы = _подменить_chat(monkeypatch)
    _пул(имя="standard", члены=["deepseek-v4-pro"])
    # R-04: квота атомарна — резерв ДО вызова, поэтому лимит даём с запасом под один
    # вызов (1.5 ₽): первый проходит, второй бьёт об резерв и получает 402 ДО upstream.
    выдан = asyncio.run(llm_keys.выдать(МГР, "ключ пилота", 2.0, ""))
    токен = выдан["key"]
    out = _запрос({"messages": [{"role": "user", "content": "вопрос"}], "model": "standard"}, токен=токен)
    assert out["usage"]["total_tokens"] == 30
    assert asyncio.run(llm_keys.потрачено_за_день(выдан["id"])) == 1.5   # списано ключу
    rec = asyncio.run(llm_keys.найти(выдан["id"]))
    assert rec["last_used_at"]                                       # использование отмечено
    # лимит исчерпан → 402 до вызова модели
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as ex:
        _запрос({"messages": [{"role": "user", "content": "ещё"}], "model": "standard"}, токен=токен)
    assert ex.value.status_code == 402
    assert len(вызовы) == 1


def test_ключ_приписан_к_пулу(monkeypatch):
    from fastapi import HTTPException
    _подменить_chat(monkeypatch)
    а = _пул(имя="пул-а", члены=["deepseek-v4-pro"])
    б = _пул(имя="пул-б", члены=["deepseek-v4-flash"])
    выдан = asyncio.run(llm_keys.выдать(МГР, "ключ пула", None, б["id"]))
    out = _запрос({"messages": [{"role": "user", "content": "без модели"}]}, токен=выдан["key"])
    assert out["model"] == "пул-б"                                        # ключ ведёт в свой пул
    with pytest.raises(HTTPException) as ex:                          # а явный чужой пул — 403
        _запрос({"messages": [{"role": "user", "content": "в пул а"}], "model": "пул-а"}, токен=выдан["key"])
    assert ex.value.status_code == 403


def test_стрим_sse_и_пустые_сообщения(monkeypatch):
    """16.12: stream=true больше НЕ 422 — SSE-чанки (клиенты шлюза стримят всегда);
    пустые сообщения — по-прежнему честный 422 (префлайт общий у стрима/нестрима)."""
    from fastapi import HTTPException
    from server import clients as _clients

    async def фейк_стрим(messages, **kw):
        yield {"delta": "ок"}
        yield {"done": True, "model": "deepseek-v4-pro", "input_tokens": 1, "output_tokens": 1}

    monkeypatch.setattr(_clients, "chat_stream", фейк_стрим)
    resp = _запрос({"messages": [{"role": "user", "content": "x"}], "stream": True})
    assert resp.media_type == "text/event-stream"
    with pytest.raises(HTTPException) as ex:
        _запрос({"messages": []})
    assert ex.value.status_code == 422


def test_v1_models():
    _пул(имя="standard", члены=["deepseek-v4-pro"])
    data = asyncio.run(routes.v1_models(_Req()))["data"]
    имена = {m["id"] for m in data}
    assert "standard" in имена
    assert all(m["object"] == "model" for m in data)
    owned = {m["id"]: m["owned_by"] for m in data}
    assert owned["standard"] == "abop-pool"


# ── llm_keys: вход по хэшу и перевод на пул ───────────────────────────────────────────────────

def test_найти_по_хэшу():
    выдан = asyncio.run(llm_keys.выдать(МГР, "ключ", None, ""))
    хэш = hashlib.sha256(выдан["key"].encode("utf-8")).hexdigest()
    найден = asyncio.run(llm_keys.найти_по_хэшу(хэш))
    assert найден and найден["id"] == выдан["id"]
    asyncio.run(llm_keys.отозвать(выдан["id"], МГР))
    assert asyncio.run(llm_keys.найти_по_хэшу(хэш)) is None       # отозванный не входит
    assert asyncio.run(llm_keys.найти_по_хэшу("не-хэш")) is None


def test_перевести_на_пул():
    п = _пул(имя="standard", члены=["deepseek-v4-pro"])
    выдан = asyncio.run(llm_keys.выдать(МГР, "ключ", None, ""))
    assert asyncio.run(llm_keys.перевести_на_пул(выдан["id"], п["id"], МГР)) is True
    assert asyncio.run(llm_keys.найти(выдан["id"]))["pool"] == п["id"]
    assert asyncio.run(llm_keys.перевести_на_пул(выдан["id"], "", АНЛ)) is False   # чужой не переводит
    assert asyncio.run(llm_keys.перевести_на_пул(выдан["id"], "", АДМ)) is True    # админ — любой
    assert asyncio.run(llm_keys.найти(выдан["id"]))["pool"] == ""


# ── срез-2 + маршрут прогонов (11.12, «полный пункт 2») ──────────────────────────────────────

def test_список_помечает_мои_пулы():
    """Витрина полная (маршрут среды), но на каждом пуле «могу»: чужой по scope пул
    фронт в выпадающем списке ключа не покажет — данных для этого фронт сам не собирает."""
    _пул(имя="широкий", scope=[])
    _пул(имя="казначейский", scope=["finance"])
    lst = asyncio.run(routes.список(АНЛ))
    по_имени = {p["name"]: p for p in lst["pools"]}
    assert по_имени["широкий"]["могу"] is True, "scope пуст — выдан всем"
    assert по_имени["казначейский"]["могу"] is False, "audit не должен видеть пул finance своим"
    assert asyncio.run(routes.список(АДМ))["pools"][0]["могу"] is True, "админ — любой пул"


def test_маршрут_прогонов_дефолт_профили_и_перевод():
    """Дефолт — profiles (выкат не меняет маршрут прогонов); перевод на пул — только
    админом, на существующий пул; снятие пула возвращает каскад к профилям, а не в воздух."""
    from fastapi import HTTPException
    from server import admin_store, model_pools

    assert asyncio.run(model_pools.маршрут_прогонов()) == {"mode": "profiles", "pool": ""}
    assert asyncio.run(model_pools.каскад_маршрута_прогонов()) is None

    п = _пул(имя="маршрутный", члены=["kimi-k3", "glm-5.3"])
    with pytest.raises(HTTPException) as err:
        asyncio.run(routes.маршрут_прогонов_put({"mode": "pool", "pool": п["id"]}, МГР))
    assert err.value.status_code == 403, "меняет LLM-маршрут прогонов только админ"

    out = asyncio.run(routes.маршрут_прогонов_put({"mode": "pool", "pool": п["id"]}, АДМ))
    assert out == {"mode": "pool", "pool": п["id"]}
    каскад = asyncio.run(model_pools.каскад_маршрута_прогонов())
    assert каскад == п["members"], "прогонам достаётся тот же порядок, что на экране"

    with pytest.raises(HTTPException) as err:
        asyncio.run(routes.маршрут_прогонов_put({"mode": "pool", "pool": "pool-нет"}, АДМ))
    assert err.value.status_code == 404

    admin_store._MEM.pop("llmPools", None)                       # пул сняли с реестра
    assert asyncio.run(model_pools.каскад_маршрута_прогонов()) is None, "мёртвая ссылка — к профилям"

    back = asyncio.run(routes.маршрут_прогонов_put({"mode": "profiles", "pool": ""}, АДМ))
    assert back["mode"] == "profiles" and back["pool"] == ""


def test_каскад_пула_одно_место_для_эндпоинта_и_прогонов():
    """Ровно тот же порядок у v1-эндпоинта и у прогонов: одна функция, а не две копии —
    иначе «тот же пул» на экране и в прогоне тихо расходятся."""
    from server import model_pools as mp
    assert mp.каскад_пула({"members": ["a", "b"], "failover": False}) == ["a"]
    assert mp.каскад_пула({"members": ["a", "b"]}) == ["a", "b"]
    assert mp.каскад_пула({}) == []
    import server.routes.llm_pools as rp
    assert rp._каскад_пула({"members": ["a", "b"], "failover": False}) == ["a"], \
        "v1-эндпоинт обязан звать общий каскад (model_pools), не свою копию"


def test_прогон_берёт_каскад_маршрута_а_не_профиля():
    """Сторож по коду: run_exec подставляет каскад маршрута прогонов в chat_fn — если
    обёртку снесут, прогоны молча вернутся на профили, и это не увидит никто."""
    из_api = (КОРЕНЬ / "server" / "run_exec.py").read_text(encoding="utf-8")
    assert "каскад_маршрута_прогонов()" in из_api, "прогон не читает маршрут"
    assert "chat_fn=_chat_прогон" in из_api, "каскад не доехал до вызовов навыков"
    из_runner = (КОРЕНЬ / "server" / "runner.py").read_text(encoding="utf-8")
    assert 'chat_fn(messages=' in из_runner, "скиллы зовут chat_fn kwargs — обёртка должна подменять cascade"

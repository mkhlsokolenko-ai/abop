# -*- coding: utf-8 -*-
"""§5.7: виртуальные ключи LLM — атрибуция и дневной бюджет прогонов.

Три правила, ради которых модуль вообще существует:

1. **Строка ключа показывается один раз.** Сервер хранит хэш (канон `channel_tokens`): ответ
   выдачи содержит строку, реестр — никогда. «Вспомнить ключ» не существует как операция —
   отозвать и завести новый.
2. **402 до очереди.** Исчерпанный дневной лимит останавливает запуск на ручке, а не в
   воркере: решение тратить дальше принимает владелец лимита, и отказ он должен увидеть в
   ответе запуска, а не в статусе задания.
3. **Политика «без ключа» — дефолт «разрешено».** Иначе выкат фичи сломал бы существующие
   запуски. Запрет — осознанное действие админа (422 словами, до очереди).

Списание идёт после `run_store.save` в живом прогоне; кэш-хит не списывает — там копия со
СТАРОЙ ценой, второй учёт исказил бы дневной лимит. Это сторожится структурой кода ниже.
"""
from __future__ import annotations

import asyncio
import io
import os
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
for _k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ.setdefault("ABOP_RUN_WORKERS", "0")
os.environ["ABOP_DEV_AUTH"] = "1"

ИСХОДНИК_RUN = io.open(КОРЕНЬ / "server" / "run_exec.py", encoding="utf-8").read()
ИСХОДНИК_ACP = io.open(КОРЕНЬ / "server" / "engine_acp.py", encoding="utf-8").read()


@pytest.fixture(scope="module")
def client():
    from server import web_api
    with TestClient(web_api.app) as c:
        yield c


@pytest.fixture(autouse=True)
def _чистый_реестр():
    """Ключи и траты — в памяти процесса (PG в тестах нет), политика — не записана."""
    from server import admin_store, llm_keys
    llm_keys._MEM.clear()
    llm_keys._MEM_SPEND.clear()
    admin_store._MEM.pop("llmAllowNoKey", None)
    yield
    llm_keys._MEM.clear()
    llm_keys._MEM_SPEND.clear()
    admin_store._MEM.pop("llmAllowNoKey", None)


def test_выдача_реестр_и_строка_один_раз(client):
    """Строка живёт только в ответе POST — реестр отдаёт хэш-несущий id и траты, не строку."""
    r = client.post("/api/llm/keys", json={"name": "пилот 1С", "limit_rub_day": 50})
    assert r.status_code == 200, r.text
    выдан = r.json()
    assert str(выдан.get("key") or "").startswith("vk-"), "строка ключа не выдана"
    lst = client.get("/api/llm/keys").json()
    assert lst["allow_no_key"] is True, "дефолт политики — разрешать: выкат не ломает запуски"
    mine = [k for k in lst["keys"] if k["id"] == выдан["id"]]
    assert mine and mine[0]["mine"] is True
    assert "key" not in mine[0] and "key_hash" not in mine[0], "строка/хэш утекли в реестр"
    assert mine[0]["limit_rub_day"] == 50 and mine[0]["потрачено_за_день"] == 0
    assert mine[0]["active"] is True


def test_траты_и_исчерпание_окном_суток(client):
    """Лимит считается по журналу трат: исчерпание — ≥ лимита, без лимита — не исчерпан."""
    from server import llm_keys
    выдан = client.post("/api/llm/keys", json={"name": "к", "limit_rub_day": 10}).json()
    asyncio.run(llm_keys.списать(выдан["id"], 4.5, "run-1"))
    asyncio.run(llm_keys.списать(выдан["id"], 5.5, "run-2"))
    rec = asyncio.run(llm_keys.найти(выдан["id"]))
    assert asyncio.run(llm_keys.исчерпан(rec)) is True
    lst = client.get("/api/llm/keys").json()
    assert [k for k in lst["keys"] if k["id"] == выдан["id"]][0]["потрачено_за_день"] == 10
    без_лимита = client.post("/api/llm/keys", json={"name": "б"}).json()
    asyncio.run(llm_keys.списать(без_лимита["id"], 1000, "run-3"))
    rec2 = asyncio.run(llm_keys.найти(без_лимита["id"]))
    assert asyncio.run(llm_keys.исчерпан(rec2)) is False, "нет лимита — нечему исчерпаться"


def test_отзыв_гасит_запуски_и_оставляет_траты(client):
    from server import llm_keys
    выдан = client.post("/api/llm/keys", json={"name": "к", "limit_rub_day": 10}).json()
    asyncio.run(llm_keys.списать(выдан["id"], 7, "run-1"))
    r = client.post(f"/api/llm/keys/{выдан['id']}/revoke")
    assert r.status_code == 200 and r.json()["ok"] is True
    u = {"sub": "dev", "name": "dev", "level": "admin", "department": "*"}
    assert asyncio.run(llm_keys.доступен(выдан["id"], u)) is None, "отозванный ключ пускает прогоны"
    assert llm_keys._MEM_SPEND.get(выдан["id"]) == 7, "отзыв стёр журнал трат"
    r404 = client.post(f"/api/llm/keys/{выдан['id']}/revoke")
    assert r404.status_code == 404, "повторный отзыв — не ok, а «уже отозван»"


def _подменить_агента(monkeypatch):
    """Запуск не дойдёт до очереди (отказ гейта), но всё до гейта должно пройти честно."""
    from server import agent_store
    from server.routes import runs as модуль_runs

    async def _агент(ид):
        return {"id": "a1", "name": "тест", "contract_audit_id": "", "family": "finance"} if ид == "a1" else None

    async def _нет_предмета(*a, **k):
        return None

    monkeypatch.setattr(agent_store, "get", _агент)
    monkeypatch.setattr(модуль_runs, "_не_назван_предмет", _нет_предмета)


def test_гейт_исчерпанного_402_до_очереди(client, monkeypatch):
    """402 в ответе запуска, не в статусе задания: владелец лимита решает сразу."""
    from server import llm_keys
    _подменить_агента(monkeypatch)
    выдан = client.post("/api/llm/keys", json={"name": "к", "limit_rub_day": 10}).json()
    llm_keys._MEM_SPEND[выдан["id"]] = 10.0
    r = client.post("/api/runs", json={"agent_id": "a1", "key": выдан["id"]})
    assert r.status_code == 402
    assert "исчерпан" in r.json()["detail"]


def test_гейт_чужого_и_отозванного_404(client, monkeypatch):
    """Ключ не существует/отозван/чужой — один и тот же отказ словами, без разницы причин."""
    _подменить_агента(monkeypatch)
    r = client.post("/api/runs", json={"agent_id": "a1", "key": "vk-неттакого"})
    assert r.status_code == 404 and "вирт-ключ" in r.json()["detail"]
    выдан = client.post("/api/llm/keys", json={"name": "к"}).json()
    client.post(f"/api/llm/keys/{выдан['id']}/revoke")
    r2 = client.post("/api/runs", json={"agent_id": "a1", "key": выдан["id"]})
    assert r2.status_code == 404 and "вирт-ключ" in r2.json()["detail"]


def test_политика_запрещает_запуск_без_ключа(client, monkeypatch):
    """Запрет — осознанное действие админа: 422 словами до очереди, дефолт — разрешено."""
    _подменить_агента(monkeypatch)
    ok = client.post("/api/runs", json={"agent_id": "a1"})   # политика не задана — запуск идёт дальше
    assert ok.status_code != 422 or "виртуального ключа" not in ok.json().get("detail", "")
    r = client.post("/api/llm/keys/policy", json={"allow_no_key": False})
    assert r.status_code == 200 and r.json()["allow_no_key"] is False
    r2 = client.post("/api/runs", json={"agent_id": "a1"})
    assert r2.status_code == 422 and "виртуального ключа" in r2.json()["detail"]
    client.post("/api/llm/keys/policy", json={"allow_no_key": True})   # вернуть дефолт: тесты дальше чистят
    assert client.get("/api/llm/keys").json()["allow_no_key"] is True


def test_analyst_ключ_не_выдаёт_и_не_меняет_политику():
    """Выдача — manager+, политика — admin: аналитику обе мутации закрыты."""
    from server.deps import user
    from server.routes import llm_keys as модуль

    ТЕКУЩИЙ = {"sub": "a1", "name": "аналит", "level": "analyst", "department": "finance"}
    app = FastAPI()
    app.include_router(модуль.router)
    app.dependency_overrides[user] = lambda: ТЕКУЩИЙ
    with TestClient(app) as c:
        r = c.post("/api/llm/keys", json={"name": "к"})
        assert r.status_code == 403
        r2 = c.post("/api/llm/keys/policy", json={"allow_no_key": False})
        assert r2.status_code == 403


def test_видимость_abac_свои_отдел_всё():
    """Свои — всем; отдел — менеджеру; всё — админу. Строка ключа не показывается никому."""
    from server import llm_keys
    asyncio.run(llm_keys.выдать({"sub": "u1", "name": "Оля", "department": "finance"}, "мой", 10))
    asyncio.run(llm_keys.выдать({"sub": "u2", "name": "Петя", "department": "finance"}, "коллега", None))
    asyncio.run(llm_keys.выдать({"sub": "u3", "name": "Зина", "department": "audit"}, "чужой", None))

    def ids(u):
        return sorted(k["id"] for k in asyncio.run(llm_keys.видимые(u)))

    свои = ids({"sub": "u1", "level": "analyst", "department": "finance"})
    отдел = ids({"sub": "шеф", "level": "manager", "department": "finance"})
    всё = ids({"sub": "админ", "level": "admin", "department": "*"})
    assert len(свои) == 1, "аналитист видит чужие ключи"
    assert len(отдел) == 2, "менеджер отдела не видит ключи отдела"
    assert len(всё) == 3, "админ видит не все ключи"
    for k in asyncio.run(llm_keys.видимые({"sub": "u1", "level": "analyst", "department": "finance"})):
        assert "key" not in k and "key_hash" not in k


def test_списание_стоит_после_save_и_не_в_кэш_хите():
    """Кэш-хит сохраняет копию со СТАРОЙ ценой — списание там удвоило бы дневной лимит.
    Точка списания обязана идти после run_store.save живого прогона в обоих движках."""
    i = ИСХОДНИК_RUN.index("llm.key.charge_failed")
    участок = ИСХОДНИК_RUN[max(0, i - 900):i]
    assert "saved = await run_store.save(result)" in участок, "списание до сохранения прогона"
    # списывающий вызов в run_exec ровно один — у живого прогона; кэш-хит-ветка (save копии
    # до "run.cache_hit" + return) его не содержит
    assert ИСХОДНИК_RUN.count("await _lk.списать") == 1, "списание появилось ещё раз — проверить кэш-хит"
    j = ИСХОДНИК_ACP.index("acp.key_charge_failed")
    assert "saved = await run_store.save(result)" in ИСХОДНИК_ACP[max(0, j - 900):j], "ACP списывает до сохранения"
    assert ИСХОДНИК_ACP.count("await _lk.списать") == 1, "ACP списывает больше одного раза"


def test_ключ_едет_в_очередь_и_в_воркер():
    """Конвейер не должен потерять ключ между ручкой и исполнителем: payload enqueue →
    _handle_job → execute_agent_run. Сторож по коду — потерю не покажет живой прогон."""
    из_runs = io.open(КОРЕНЬ / "server" / "routes" / "runs.py", encoding="utf-8").read()
    из_api = io.open(КОРЕНЬ / "server" / "web_api.py", encoding="utf-8").read()
    assert '"llm_key": _key or None' in из_runs, "run_start не кладёт ключ в задание очереди"
    assert 'llm_key=_key or None' in из_runs, "синхронный запуск не передаёт ключ"
    assert 'llm_key=str(p.get("llm_key") or "")' in из_api, "воркер не читает ключ из задания"


# ── срез-2 §5.6 (11.12): выдача пулов отделам — гейт на ключах ───────────────────────────────

def _токен(отдел: str, роли: list[str]) -> str:
    """JWT без JWKS-верификации (стенд): единственная разница между людьми — отдел и уровень."""
    import jwt
    return jwt.encode({"sub": "u-" + отдел, "preferred_username": "u." + отдел,
                       "realm_access": {"roles": роли}, "department": отдел},
                      "test", algorithm="HS256")


def _шапка(отдел: str, роли: list[str]) -> dict:
    return {"Authorization": "Bearer " + _токен(отдел, роли)}


@pytest.fixture()
def _пулы_отделов():
    """Два пула: «широкий» (scope пуст — всем) и «казначейский» (только finance)."""
    from server import admin_store
    admin_store._MEM.pop("llmPools", None)
    пулы = [{"id": "pool-ff", "name": "широкий", "members": ["m1"], "scope": [], "default": True},
            {"id": "pool-fi", "name": "казначейский", "members": ["m2"], "scope": ["finance"]}]
    asyncio.run(admin_store.save("llmPools", пулы, editor="test"))
    yield пулы
    admin_store._MEM.pop("llmPools", None)


def test_ключ_только_на_пул_своего_отдела(client, _пулы_отделов):
    """Гейт срез-2: менеджер audit НЕ заводит ключ на пул finance — 403 словами;
    широкий пул (scope пуст) и свой — можно. Выдано — выдано: гейт не ретроактивен."""
    чужой = client.post("/api/llm/keys", json={"name": "аудит", "pool": "pool-fi"},
                        headers=_шапка("audit", ["manager"]))
    assert чужой.status_code == 403, "ключ на чужой пул выдан"
    assert "отдел" in чужой.json()["detail"]

    свой = client.post("/api/llm/keys", json={"name": "финанс", "pool": "pool-fi"},
                       headers=_шапка("finance", ["manager"]))
    assert свой.status_code == 200, свой.text

    общий = client.post("/api/llm/keys", json={"name": "широк", "pool": "pool-ff"},
                        headers=_шапка("audit", ["manager"]))
    assert общий.status_code == 200, общий.text

    нет = client.post("/api/llm/keys", json={"name": "х", "pool": "pool-нет"},
                      headers=_шапка("audit", ["manager"]))
    assert нет.status_code == 404, "несуществующий пул должен зваться 404, а не молча игнорироваться"


def test_перевод_ключа_не_обходит_гейт(client, _пулы_отделов):
    """Перевод на чужой пул — тот же 403: иначе выдача отделами обходится переводом.
    Админ переводит любой пул — политика среды в его руках."""
    выдан = client.post("/api/llm/keys", json={"name": "ключ"},
                        headers=_шапка("audit", ["manager"])).json()
    обход = client.post(f"/api/llm/keys/{выдан['id']}/pool", json={"pool": "pool-fi"},
                        headers=_шапка("audit", ["manager"]))
    assert обход.status_code == 403, "перевод на чужой пул прошёл"

    админ = client.post(f"/api/llm/keys/{выдан['id']}/pool", json={"pool": "pool-fi"})
    assert админ.status_code == 200, админ.text

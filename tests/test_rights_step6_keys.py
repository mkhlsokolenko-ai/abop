# -*- coding: utf-8 -*-
"""Шаг 6 плана прав (G9, docs/ACCESS_RIGHTS_IMPL_PLAN.md §4–5): ключ LLM выдаётся только со сроком
(лестница 7·30·90·180·365 или дата до года); срок лежит на ключе и гасит его по прошествии. Прежде срока
не было вовсе. Стор ключей, прав и аудит — в памяти."""

import asyncio
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from server import admin_store, audit_store, config, llm_keys
from server.rights import gates, store, terms
from server.routes import llm_keys as маршруты

MANAGER = {"sub": "m1", "name": "manager", "roles": ["manager"], "level": "manager", "department": "audit"}


def run(coro):
    return asyncio.run(coro)


async def _settle():
    """Дождаться записей, пущенных гейтами не дожидаясь: asyncio.run отменит их при выходе."""
    while gates._tasks:
        await asyncio.gather(*list(gates._tasks), return_exceptions=True)


@pytest.fixture
def аудит(request, monkeypatch):
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", "")
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))
    admin_store._MEM.clear()
    store._MEM.clear()
    store.clear_cache()
    gates.reset_cache()
    gates._tasks.clear()

    def _финал():                                   # режим гейта не протекает в соседние тесты
        admin_store._MEM.pop(gates.KEY, None)
        store._MEM.clear()
        store.clear_cache()
        gates.reset_cache()
    request.addfinalizer(_финал)
    llm_keys._MEM.clear()
    llm_keys._MEM_SPEND.clear()
    записи: list = []
    async def _record(*a, **kw):
        записи.append(a)
    monkeypatch.setattr(audit_store, "record", _record)
    return записи


async def _modes(keys):
    """Режим гейта `keys` → app_config в виде, в котором его пишет set_mode."""
    value = keys if isinstance(keys, dict) else {"mode": keys, "since": "2026-12-20T12:00:00+00:00", "by": "adm"}
    await admin_store.save(gates.KEY, {"keys": value}, editor="adm")
    gates.reset_cache()
    return await gates.modes()


def _тень():
    return sorted((r["subject_id"], r["resource_kind"], r["resource_id"], r["action"], r["legacy"],
                   r["verdict"], r["code"]) for r in run(store.shadow_rows("default", gate="keys")))


async def _выдать(u: dict, body: dict) -> dict:
    await gates.prepare(u)                        # эффект запроса — как в deps.user
    return await маршруты.выдать(body, u)


def test_off_без_срока_как_прежде_указанный_срок_лежит_на_ключе_и_гасит_его(аудит):
    async def go():
        без = await _выдать(MANAGER, {"name": "без срока", "limit_rub_day": 100})
        assert без["till"] == "" and без["key"].startswith("vk-")
        срочный = await _выдать(MANAGER, {"name": "пилот", "term": {"days": 30}})
        assert срочный["till"] == (date.today() + timedelta(days=30)).isoformat()
        хэш = llm_keys._хэш(срочный["key"])
        assert (await llm_keys.найти_по_хэшу(хэш))["id"] == срочный["id"] and await llm_keys.доступен(срочный["id"], MANAGER)
        llm_keys._MEM[срочный["id"]]["till"] = (date.today() - timedelta(days=1)).isoformat()
        assert await llm_keys.найти_по_хэшу(хэш) is None            # истёк — как отозванный
        assert await llm_keys.доступен(срочный["id"], MANAGER) is None
        видимые = {k["id"]: k["истёк"] for k in await llm_keys.видимые(MANAGER)}
        assert видимые == {без["id"]: False, срочный["id"]: True}
        assert [з[3]["срок"] for з in аудит] == ["без срока", срочный["till"]]
        await _settle()
    run(go())
    assert _тень() == []


def test_тень_считает_выдачи_без_срока_и_отдаёт_ключ_как_прежде(аудит):
    async def go():
        await _modes("shadow")
        assert (await _выдать(MANAGER, {"name": "без срока"}))["till"] == ""
        assert (await _выдать(MANAGER, {"name": "без срока"}))["till"] == ""      # дубль за 10 минут — одна строка
        assert (await _выдать(MANAGER, {"name": "второй"}))["till"] == ""
        assert (await _выдать(MANAGER, {"name": "пилот", "term": {"days": 90}}))["till"] != ""   # со сроком — строки нет
        await _settle()
    run(go())
    assert _тень() == [("m1", "llm_key", "без срока", "issue", True, False, "term_required"),
                       ("m1", "llm_key", "второй", "issue", True, False, "term_required")]
    assert [x for x in run(store.list_audit()) if x["action"] == "gate_deny"] == []


def test_enforce_без_срока_отказ_422_со_сроком_выдаётся(аудит):
    async def go():
        await _modes("enforce")
        отказа = {}
        for тело in ({"name": "без срока"}, {"name": "без срока", "term": {}}, {"name": "без срока", "term": None}):
            with pytest.raises(HTTPException) as отказ:
                await _выдать(MANAGER, тело)
            assert (отказ.value.status_code, отказ.value.detail.startswith("term_required")) == (422, True)
            отказа[тело["name"]] = отказ.value.detail
        with pytest.raises(HTTPException):                    # без эффекта (стор не готов) срок всё равно обязателен
            await маршруты.выдать({"name": "ещё"}, MANAGER)
        for тело, код in (({"name": "навсегда", "term": {"never": True}}, "term_too_long"),
                          ({"name": "долго", "term": {"days": 400}}, "term_too_long"),
                          ({"name": "было", "term": {"date": "2020-01-01"}}, "term_invalid"),
                          ({"name": "непонятно", "term": "soon"}, "term_invalid")):
            with pytest.raises(HTTPException) as отказ:
                await _выдать(MANAGER, тело)
            assert (отказ.value.status_code, отказ.value.detail[:len(код)]) == (422, код)
        до = (date.today() + timedelta(days=365)).isoformat()
        ключ = await _выдать(MANAGER, {"name": "пилот", "term": {"date": до}})
        assert ключ["till"] == до and len(llm_keys._MEM) == 1  # отказы ключей не заводят
        await _settle()
    run(go())
    отказы = [x for x in run(store.list_audit()) if x["action"] == "gate_deny"]
    assert sorted((x["gate"], x["resource_kind"], x["resource_id"], x["reason"]) for x in отказы) == [
        ("keys", "llm_key", "без срока", "term_required")] * 3 + [("keys", "llm_key", "ещё", "term_required")]
    assert _тень() == []


def test_срок_лестница_дата_бессрочно_и_отсутствие():
    сегодня = date.today()
    for тело, дней in (({"term": {"days": 7}}, 7), ({"days": 30}, 30), ({"term": "90"}, 90), ({"till": "180"}, 180)):
        assert terms.parse(тело) == ((сегодня + timedelta(days=дней)).isoformat(), False)
    assert terms.parse({"term": {"date": (сегодня + timedelta(days=10)).isoformat()}})[0] == \
        (сегодня + timedelta(days=10)).isoformat()
    assert terms.parse({}) == (None, False) and terms.parse({"term": {"days": 0}}) == (None, False)
    assert terms.parse({"term": {"never": True}}, never=True) == (None, True)
    assert terms.parse({"term": "never"}, never=True) == (None, True)
    for тело, код in (({"term": {"never": True}}, "term_too_long"), ({"term": {"days": 400}}, "term_too_long"),
                      ({"term": {"date": "2020-01-01"}}, "term_invalid"), ({"term": "soon"}, "term_invalid"),
                      ({"term": {"days": 0.5}}, "term_invalid"), ({"term": True}, "term_too_long")):
        with pytest.raises(terms.TermError) as ош:
            terms.parse(тело)
        assert ош.value.code == код, тело


def test_токен_канала_тем_же_гейтом_отказ_не_сжигает_код(аудит, monkeypatch):
    """Привязка мессенджера (обмен кода зовёт бот): срок на токене, истёкший — как отозванный; тень и аудит
    пишутся на владельца кода, отказ в enforce оставляет код живым — повтор со сроком вяжет."""
    from server import channel_tokens as ct
    from server.rights import subjects
    from server.routes import channels as маршрут
    monkeypatch.setattr(маршрут, "_СЕКРЕТ", "secret-for-test")

    async def _user(sb):
        return {"id": "m1", "dept_id": "audit", "roles": ["manager"], "level": "manager", "enabled": True}
    monkeypatch.setattr(subjects, "user", _user)
    ct._МЕМ_КОДЫ.clear()
    ct._МЕМ_ТОКЕНЫ.clear()

    async def обменять(код, **тело):
        return await маршрут.обменять_код("telegram", {"code": код, "external_id": "1", **тело}, object(),
                                          "secret-for-test")

    async def go():
        await _modes("off")
        без = await обменять((await ct.выдать_код(MANAGER))["код"])
        assert без["ok"] and без["till"] == ""                                   # как прежде: без срока
        срочный = await обменять((await ct.выдать_код(MANAGER))["код"], term={"days": 30})
        assert срочный["till"] == (date.today() + timedelta(days=30)).isoformat()
        ct._МЕМ_ТОКЕНЫ[ct._хэш(срочный["токен"])]["till"] = (date.today() - timedelta(days=1)).isoformat()
        assert ct.личность_по_токену(срочный["токен"]) is None                    # истёк — как отозванный
        assert ct.личность_по_токену(без["токен"])["sub"] == "m1" and (await ct.мои("m1"))[0]["срок"] == ""
        assert (await ct.действующие())[0]["id"] == без["id"]                     # истёкшая из ленты ушла
        await _modes("shadow")
        await обменять((await ct.выдать_код(MANAGER))["код"])
        await _settle()
        await _modes("enforce")
        код = (await ct.выдать_код(MANAGER))["код"]
        with pytest.raises(HTTPException) as отказ:
            await обменять(код)
        assert (отказ.value.status_code, отказ.value.detail.startswith("term_required")) == (422, True)
        assert await ct.владелец_кода(код, "telegram") == "m1"                    # код не сгорел
        вяжется = await обменять(код, term={"days": 180})
        assert вяжется["ok"] and вяжется["till"] == (date.today() + timedelta(days=180)).isoformat()
        with pytest.raises(HTTPException) as отказ:
            await обменять((await ct.выдать_код(MANAGER))["код"], term="never")
        assert отказ.value.detail.startswith("term_too_long")
        await _settle()
    run(go())
    assert _тень() == [("m1", "channel_token", "telegram", "issue", True, False, "term_required")]
    отказы = [x for x in run(store.list_audit()) if x["action"] == "gate_deny"]
    assert [(x["gate"], x["resource_kind"], x["subject_id"], x["reason"]) for x in отказы] == [
        ("keys", "channel_token", "m1", "term_required")]

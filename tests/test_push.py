# -*- coding: utf-8 -*-
"""Web Push тонкого клиента (слои 2–3 уведомлений, 20.12): подписки, VAPID, доставка, поводы.

Границы, которые охраняет тест: подписка личная (чужая не видна и не удаляется), ключи
проверяются до записи, протухшая подписка (404/410) снимается, у человека не копится больше
десяти подписок, а уведомления о заявке HITL и о прогоне уходят правильному адресату.
"""
from __future__ import annotations

import asyncio
import pathlib
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

from server import admin_store, push_send, push_store, run_queue, tenancy  # noqa: E402
from server.deps import user  # noqa: E402
from server.routes import push as маршруты  # noqa: E402

ВХОД = {"sub": "sub-ivan", "name": "ivan", "level": "manager", "department": "*"}
ДРУГОЙ = {"sub": "sub-petr", "name": "petr", "level": "manager", "department": "*"}
ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc123"
КЛЮЧИ = {"p256dh": "B" * 87, "auth": "a" * 22}


@pytest.fixture(autouse=True)
def чисто(monkeypatch):
    monkeypatch.setattr(push_store, "_has_pg", lambda: False)
    push_store._ПАМЯТЬ.clear()
    push_send._КЭШ.clear()
    admin_store._MEM.clear()
    tenancy.установить(tenancy.ПО_УМОЛЧАНИЮ)
    yield
    push_store._ПАМЯТЬ.clear()
    push_send._КЭШ.clear()
    admin_store._MEM.clear()
    tenancy.установить(tenancy.ПО_УМОЛЧАНИЮ)


@pytest.fixture()
def клиент():
    app = FastAPI()
    app.include_router(маршруты.router)
    app.dependency_overrides[user] = lambda: dict(ВХОД)
    return TestClient(app)


def _ключи():
    asyncio.run(push_send.init())


def test_vapid_генерируется_и_сохраняется():
    _ключи()
    assert push_send.включён()
    assert 80 <= len(push_send.публичный()) <= 90      # X962 uncompressed 65 Б → 87 симв. b64url
    assert admin_store._MEM.get("pushVapid", {}).get("value", {}).get("private")
    # повторный init берёт ту же пару из app_config, а не генерирует новую
    ключ = push_send.публичный()
    asyncio.run(push_send.init())
    assert push_send.публичный() == ключ


def test_ключ_подписка_и_чужой_не_трогает(клиент):
    _ключи()
    к = клиент.get("/api/me/push/key").json()
    assert к["enabled"] is True and к["subscriptions"] == 0 and len(к["key"]) >= 80
    р = клиент.post("/api/me/push/subscription", json={
        "endpoint": ENDPOINT, "keys": КЛЮЧИ, "ua": "тест"})
    assert р.status_code == 200 and р.json()["subscriptions"] == 1
    assert клиент.get("/api/me/push/key").json()["subscriptions"] == 1
    # другой человек: подписки не видит и удалить не может
    клиент.app.dependency_overrides[user] = lambda: dict(ДРУГОЙ)
    assert клиент.get("/api/me/push/key").json()["subscriptions"] == 0
    assert клиент.delete("/api/me/push/subscription", params={"endpoint": ENDPOINT}).status_code == 404
    # свой — удаляет
    клиент.app.dependency_overrides[user] = lambda: dict(ВХОД)
    assert клиент.delete("/api/me/push/subscription", params={"endpoint": ENDPOINT}).status_code == 200
    assert клиент.get("/api/me/push/key").json()["subscriptions"] == 0


def test_проверка_входа_подписки(клиент):
    _ключи()
    assert клиент.post("/api/me/push/subscription", json={
        "endpoint": "http://fcm.local/x", "keys": КЛЮЧИ}).status_code == 422
    assert клиент.post("/api/me/push/subscription", json={
        "endpoint": ENDPOINT, "keys": {"p256dh": "коротко", "auth": "a" * 22}}).status_code == 422
    assert клиент.post("/api/me/push/subscription", json={
        "endpoint": ENDPOINT, "keys": {"p256dh": "B" * 87, "auth": ""}}).status_code == 422


def test_проверка_без_подписок_ноль(клиент):
    _ключи()
    р = клиент.post("/api/me/push/test")
    assert р.status_code == 200 and р.json() == {"отправлено": 0, "ошибок": 0}
    push_send._КЭШ.clear()
    assert клиент.post("/api/me/push/test").status_code == 503


def test_лимит_подписок_на_человека():
    async def _много():
        for i in range(12):
            await push_store.сохранить(user_sub="sub-ivan", user_name="ivan", tenant="default",
                                       endpoint=f"https://push.example/{i}", p256dh="B" * 87,
                                       auth="a" * 22)
        return await push_store.подписки("default", ["sub-ivan"])
    assert len(asyncio.run(_много())) == push_store.МАКС_ПОДПИСОК


def test_доставка_и_снятие_протухшей(monkeypatch):
    _ключи()

    async def _подготовить():
        await push_store.сохранить(user_sub="sub-ivan", user_name="ivan", tenant="default",
                                   endpoint="https://push.example/ok", p256dh="B" * 87, auth="a" * 22)
        await push_store.сохранить(user_sub="sub-ivan", user_name="ivan", tenant="default",
                                   endpoint="https://push.example/тухлая", p256dh="B" * 87, auth="a" * 22)

    asyncio.run(_подготовить())
    коды = {"https://push.example/ok": None, "https://push.example/тухлая": 410}

    async def _доставить(подписка, данные):
        assert '"title"' in данные and "go:runs" in данные
        return коды[подписка["endpoint"]]

    monkeypatch.setattr(push_send, "_доставить", _доставить)
    итог = asyncio.run(push_send.уведомить(["ivan"], tenant="default", заголовок="Т",
                                            тело="Тело", go="go:runs"))
    assert итог == {"отправлено": 1, "ошибок": 1}
    остались = asyncio.run(push_store.подписки("default", ["sub-ivan"]))
    assert [п["endpoint"] for п in остались] == ["https://push.example/ok"]
    # чужой арендатор подписок не получает
    assert asyncio.run(push_store.подписки("other", ["sub-ivan"])) == []


def test_заявка_hitl_будит_push(monkeypatch):
    from server import hitl_store
    зов = []
    monkeypatch.setattr(push_send, "уведомить_фоном", lambda ток, **к: зов.append((ток, к)))
    item = asyncio.run(hitl_store.create(
        run_id="r1", agent_id="audit-1", family="audit", node="n", title="Отправить письмо?",
        channel="email", to_addr="a@b.ru", payload={}, requested_by="ivan", addressed_to="petr"))
    assert зов == [(["petr"], {"tenant": "default", "заголовок": "Нужно решение",
                               "тело": "Отправить письмо?", "go": "go:decisions",
                               "вид": "решение", "тег": item["id"]})]
    зов.clear()
    asyncio.run(hitl_store.create(
        run_id="r2", agent_id="audit-1", family="audit", node="n", title="Без адресата",
        channel="email", to_addr="a@b.ru", payload={}, requested_by="ivan"))
    assert зов[0][0] == ["ivan"]


def test_прогон_будит_push(monkeypatch):
    зов = []
    monkeypatch.setattr(push_send, "уведомить_фоном", lambda ток, **к: зов.append((ток, к)))
    job = {"id": "job-1", "agent_id": "audit-1", "actor": "ivan",
           "payload": {"tenant": "default", "actor_sub": "sub-ivan", "agent_name": "Аудитор"}}
    run_queue._уведомить_о_прогоне(job, "done")
    run_queue._уведомить_о_прогоне(job, "failed", "ValueError: сломалось")
    assert зов[0][0] == ["sub-ivan", "ivan"]
    assert зов[0][1]["заголовок"] == "Прогон завершён" and зов[0][1]["go"] == "go:runs"
    assert зов[1][1]["заголовок"] == "Прогон не удался" and "сломалось" in зов[1][1]["тело"]
    assert зов[0][1]["тег"] == "job-job-1"
    зов.clear()
    run_queue._уведомить_о_прогоне({"id": "j", "agent_id": "a", "actor": "", "payload": {}}, "done")
    assert зов == []


def test_клиент_и_воркер_на_месте():
    sw = (КОРЕНЬ / "desktop" / "ui" / "sw.js").read_text(encoding="utf-8")
    assert 'addEventListener("push"' in sw and 'addEventListener("notificationclick"' in sw
    assert "showNotification" in sw and "openWindow" in sw
    wire = (КОРЕНЬ / "desktop" / "ui" / "core" / "wire113.js").read_text(encoding="utf-8")
    for кусок in ("/api/me/push/key", "/api/me/push/subscription", "/api/me/push/test",
                  "/desktop-ui/sw.js", "pushВключить13", "notif13"):
        assert кусок in wire, кусок
    докер = (КОРЕНЬ / "Dockerfile.webapi").read_text(encoding="utf-8")
    assert "pywebpush" in докер

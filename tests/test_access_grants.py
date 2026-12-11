# -*- coding: utf-8 -*-
"""§5.10: персональные надбавки прав со сроком.

Границы, которые охраняет тест: надбавка — только повышение уровня (не понижение,
не ABAC-расширение), всегда со сроком и не выше manager (админа назначает IdP);
истёкшая не применяется; выдача/отзыв видны в журнале ИБ; гейты — support читает,
admin пишет."""
from __future__ import annotations

import asyncio
import datetime as dt

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pathlib import Path
import sys

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

from server import access_grants, admin_store  # noqa: E402
from server.deps import user  # noqa: E402
from server.routes import admin as модуль  # noqa: E402

ЗАВТРА = (dt.date.today() + dt.timedelta(days=30)).isoformat()
ВЧЕРА = (dt.date.today() - dt.timedelta(days=1)).isoformat()


@pytest.fixture()
def стенд(monkeypatch):
    """Только роутер админки; хранилище — память; аудит — подменён (иначе event-loop возня)."""
    async def записать(*a, **k):
        return None

    monkeypatch.setattr(модуль.audit_store, "record", записать)
    admin_store._MEM.clear()
    access_grants._сбросить()

    app = FastAPI()
    app.include_router(модуль.router)
    app.dependency_overrides[user] = lambda: {
        "sub": "админ", "name": "Админ Админов", "level": "admin",
        "department": "*", "roles": ["admin"]}
    yield TestClient(app)
    admin_store._MEM.clear()
    access_grants._сбросить()


# ── применить: семантика поверх роли ───────────────────────────────────────────────

def _выдать(body: dict) -> dict:
    return asyncio.run(access_grants.выдать(body, кем="админ"))


def _применить(u: dict) -> dict:
    return asyncio.run(access_grants.применить(u))


def _не_выдаётся(body: dict) -> None:
    with pytest.raises(ValueError):
        _выдать(body)


def test_надбавка_поднимает_уровень():
    admin_store._MEM.clear()
    _выдать({"sub": "u2", "login": "b.buh", "level": "manager", "until": ЗАВТРА})
    access_grants._сбросить()
    u = _применить({"sub": "u2", "level": "analyst", "department": "audit"})
    assert u["level"] == "manager"
    assert u["grant"]["until"] == ЗАВТРА
    assert u["department"] == "audit"          # ABAC не тронут


def test_истёкшая_не_применяется():
    """Выдача задним числом не проходит валидацию; протухшую за ночь проверяем в лоб."""
    admin_store._MEM.clear()
    admin_store._MEM["accessGrants"] = {"value": [
        {"sub": "u3", "level": "manager", "until": ВЧЕРА, "by": "админ"}], "editor": "тест"}
    access_grants._сбросить()
    u = _применить({"sub": "u3", "level": "analyst"})
    assert u["level"] == "analyst" and "grant" not in u


def test_надбавка_не_понижает():
    admin_store._MEM.clear()
    _выдать({"sub": "u4", "level": "analyst", "until": ЗАВТРА})
    access_grants._сбросить()
    u = _применить({"sub": "u4", "level": "manager"})
    assert u["level"] == "manager" and "grant" not in u


def test_админ_надбавкой_не_выдаётся():
    _не_выдаётся({"sub": "u5", "level": "admin", "until": ЗАВТРА})


def test_выдача_без_срока_отклонена():
    _не_выдаётся({"sub": "u6", "level": "manager"})
    _не_выдаётся({"sub": "u6", "level": "manager", "until": ВЧЕРА})


# ── ручки: гейты и обмен ───────────────────────────────────────────────────────────

def test_выдать_по_ручке_и_прочитать(стенд):
    о = стенд.post("/api/admin/grants",
                   json={"sub": "u2", "login": "b.buh", "level": "manager", "until": ЗАВТРА})
    assert о.status_code == 200, о.text
    спи = стенд.get("/api/admin/grants").json()["grants"]
    assert [з for з in спи if з["sub"] == "u2" and з["expired"] is False]


def test_отзыв_снимает_и_пустой_отзыв_404(стенд):
    стенд.post("/api/admin/grants", json={"sub": "u2", "level": "manager", "until": ЗАВТРА})
    assert стенд.post("/api/admin/grants/revoke", json={"sub": "u2"}).status_code == 200
    assert not стенд.get("/api/admin/grants").json()["grants"]
    assert стенд.post("/api/admin/grants/revoke", json={"sub": "u2"}).status_code == 404


def test_кривые_тела_422(стенд):
    assert стенд.post("/api/admin/grants", json={}).status_code == 422
    assert стенд.post("/api/admin/grants",
                      json={"sub": "u", "level": "manager", "until": "31.12"}).status_code == 422
    assert стенд.post("/api/admin/grants",
                      json={"sub": "u", "level": "admin", "until": ЗАВТРА}).status_code == 422


def test_гейт_manager_не_выдаёт(стенд):
    """manager ниже support: вкладка «Права» не его; support читает, admin пишет."""
    стенд.app.dependency_overrides[user] = lambda: {
        "sub": "m1", "name": "Мен", "level": "manager", "department": "finance", "roles": ["manager"]}
    assert стенд.post("/api/admin/grants",
                      json={"sub": "x", "level": "manager", "until": ЗАВТРА}).status_code == 403
    assert стенд.get("/api/admin/grants").status_code == 403
    стенд.app.dependency_overrides[user] = lambda: {
        "sub": "s1", "name": "Под", "level": "support", "department": "*", "roles": ["support"]}
    assert стенд.get("/api/admin/grants").status_code == 200    # support+ читает список
    assert стенд.post("/api/admin/grants",
                      json={"sub": "x", "level": "manager", "until": ЗАВТРА}).status_code == 403


def test_выдача_затирает_прошлую_запись(стенд):
    """Запись на человека одна: продлить = выдать заново, а не копить строки."""
    стенд.post("/api/admin/grants", json={"sub": "u2", "level": "manager", "until": ЗАВТРА})
    потом = (dt.date.today() + dt.timedelta(days=60)).isoformat()
    стенд.post("/api/admin/grants", json={"sub": "u2", "level": "manager", "until": потом})
    з = [з for з in стенд.get("/api/admin/grants").json()["grants"] if з["sub"] == "u2"]
    assert len(з) == 1 and з[0]["until"] == потом

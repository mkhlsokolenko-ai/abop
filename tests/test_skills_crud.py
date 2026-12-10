# -*- coding: utf-8 -*-
"""§5.15: жизненный цикл пользовательского навыка — создать в UI, найти в списке, удалить.

Каталог навыков ведёт методолог в репозитории skills/ (.md в образе): правка описания из UI —
оверлей в Postgres, но НЕ удаление. createSkill раньше жил только в памяти вкладки: POST на новый
sid падал 404, и после перезагрузки навык исчезал. Теперь новый sid — карточка целиком в PG
(маркер patch.custom), с ней же работает DELETE.

Граница, которую охраняет этот тест: из интерфейса можно удалить ТОЛЬКО пользовательский навык;
каталоговый — 409 «ведёт методолог», чужой/несуществующий — 404.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

from cli import ape  # noqa: E402
from server import skill_store  # noqa: E402
from server.deps import user  # noqa: E402
from server.routes import skills as модуль  # noqa: E402


@pytest.fixture()
def стенд(monkeypatch):
    """Только роутер навыков; хранилище — фолбэк в память (без DSN), телеметрия и шина подменены."""
    async def пусто(*a, **k):
        return {}

    async def записать(*a, **k):
        return None

    monkeypatch.setattr(модуль.agent_store, "skill_usage", пусто)
    monkeypatch.setattr(модуль.cachebus, "notify", пусто)
    monkeypatch.setattr(модуль.audit_store, "record", записать)

    app = FastAPI()
    app.include_router(модуль.router)
    app.dependency_overrides[user] = lambda: {
        "sub": "u1", "name": "тест", "level": "admin", "department": "*", "roles": ["admin"]}
    yield TestClient(app)
    skill_store._MEM.clear()


def test_новый_навык_создаётся_и_виден_в_списке(стенд):
    кли = стенд
    о = кли.post("/api/skills/custom-test-alpha", json={"title": "Разметка сканов"})
    assert о.status_code == 200, о.text
    карточка = о.json()
    assert карточка["custom"] is True
    assert карточка["title"] == "Разметка сканов"

    спи = кли.get("/api/skills").json()
    mine = [c for c in спи["skills"] if c["id"] == "custom-test-alpha"]
    assert len(mine) == 1 and mine[0]["custom"] is True, "новый навык не приехал в списке"

    деталь = кли.get("/api/skills/custom-test-alpha").json()
    assert деталь["custom"] is True and деталь["body"] == ""


def test_удаление_пользовательского_навыка(стенд):
    кли = стенд
    кли.post("/api/skills/custom-test-beta", json={"title": "Черновик"})
    о = кли.delete("/api/skills/custom-test-beta")
    assert о.status_code == 200, о.text
    assert о.json() == {"deleted": "custom-test-beta"}
    assert кли.get("/api/skills/custom-test-beta").status_code == 404
    спи = кли.get("/api/skills").json()
    assert not [c for c in спи["skills"] if c["id"] == "custom-test-beta"]


def test_каталоговый_навык_не_удаляется_из_интерфейса(стенд):
    """Навык .md в образе ведёт методолог — из UI только правки описания и источников."""
    кли = стенд
    sid = sorted(ape.SKILLS)[0]
    о = кли.delete("/api/skills/" + sid)
    assert о.status_code == 409
    assert "методолог" in о.json()["detail"]


def test_чужой_sid_не_удаляется(стенд):
    кли = стенд
    о = кли.delete("/api/skills/custom-test-nope")
    assert о.status_code == 404


def test_вход_нового_навыка_проверяется(стенд):
    кли = стенд
    # id не по формату — не создаём невидимых карточек с кривыми ключами
    assert кли.post("/api/skills/Плохой ID!", json={"title": "x"}).status_code == 422
    # новому навыку нужно название — иначе в списке появится безымянная карточка
    assert кли.post("/api/skills/custom-test-gamma", json={}).status_code == 422
    # второго шанса нет: без title и без сохранённой карточки — отказ
    assert кли.post("/api/skills/custom-test-gamma", json={"short": "только описание"}).status_code == 422
    assert кли.get("/api/skills/custom-test-gamma").status_code == 404

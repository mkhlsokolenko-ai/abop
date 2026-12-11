# -*- coding: utf-8 -*-
"""§5.15-ио: обмен навыками с внешним миром — выгрузка SKILL.md и импорт внешнего
скилла (url/вставка) с LLM-доработкой профиля standard.

Границы, которые охраняет тест: формат выгрузки совместим с внешними скиллами
(frontmatter + тело); импорт с занятым каталогом id — 409; доработка LLM —
транзитная (молчаливого «заведём как есть» не бывает: 502 словами); гейт —
manager+ (analyst только читает)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

from server import skill_store  # noqa: E402
from server.deps import user  # noqa: E402
from server.routes import skills as модуль  # noqa: E402


@pytest.fixture()
def стенд(monkeypatch):
    """Только роутер навыков; хранилище — память (без DSN), телеметрия/шина/LLM подменены."""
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


СКИЛЛ = """---
name: external-writer
description: Writes structured docs. Use when a document draft is needed.
---

# External Writer

Some intro.

## Method
1. Read input.
2. Draft sections.
"""


def test_экспорт_каталогового_навыка_это_SKILL_md(стенд):
    о = стенд.get("/api/skills/adr-writer/export")
    assert о.status_code == 200, о.text
    assert о.headers["content-type"].startswith("text/markdown")
    assert "attachment" in о.headers.get("content-disposition", "")
    assert о.text.startswith("---") and "name: adr-writer" in о.text[:200]


def test_экспорт_пользовательского_навыка_собирается_из_правок(стенд):
    стенд.post("/api/skills/custom-exp", json={"title": "Мой навык", "short": "описание",
                                               "dod": "готово когда сошлось"})
    о = стенд.get("/api/skills/custom-exp/export")
    assert о.status_code == 200, о.text
    assert "name: custom-exp" in о.text and "Мой навык" in о.text
    assert "## Definition of Done" in о.text and "готово когда сошлось" in о.text


def test_экспорт_чужой_семьи_403(стенд, monkeypatch):
    """ABAC выгрузки = ABAC чтения: навык чужой семьи не выгружается."""
    стенд.post("/api/skills/custom-sec", json={"title": "Секретный", "families": ["finance"]})
    monkeypatch.setitem(стенд.app.dependency_overrides, user,
                        lambda: {"sub": "u2", "name": "аудитор", "level": "manager",
                                 "department": "audit", "roles": ["manager"]})
    о = стенд.get("/api/skills/custom-sec/export")
    assert о.status_code == 403


def test_импорт_вставки_без_llm(стенд):
    о = стенд.post("/api/skills/import", json={"md": СКИЛЛ, "polish": False})
    assert о.status_code == 200, о.text
    j = о.json()
    assert j["id"] == "external-writer" and j["custom"] is True
    assert j["imported_from"] == "вставка" and j["polished"] is False
    assert "Draft sections" in (j.get("method") or "")
    # в списке навык появился как пользовательский
    спи = стенд.get("/api/skills").json()
    assert [c for c in спи["skills"] if c["id"] == "external-writer"]


def test_импорт_id_занят_каталогом_409(стенд):
    о = стенд.post("/api/skills/import",
                   json={"md": СКИЛЛ.replace("external-writer", "adr-writer"), "polish": False})
    assert о.status_code == 409
    assert "каталог" in о.json()["detail"]


def test_импорт_пусто_и_кривой_url_422(стенд):
    assert стенд.post("/api/skills/import", json={}).status_code == 422
    assert стенд.post("/api/skills/import", json={"url": "ftp://x"}).status_code == 422
    assert стенд.post("/api/skills/import",
                      json={"url": "http://localhost/secret"}).status_code == 422


def test_импорт_с_llm_доработкой(стенд, monkeypatch):
    async def чат(*a, **k):
        return {"text": '{"title": "Писатель", "short": "пишет доки, когда нужен черновик", '
                        '"when": "когда нужен черновик", "method": "1. прочитать ввод\\n2. набросать", '
                        '"dod": "разделы сошлись", "anti": "не выдумывать факты"}'}

    from server import clients
    monkeypatch.setattr(clients, "chat", чат)
    о = стенд.post("/api/skills/import", json={"md": СКИЛЛ, "polish": True})
    assert о.status_code == 200, о.text
    j = о.json()
    assert j["polished"] is True and j["title"] == "Писатель"
    assert "прочитать ввод" in (j.get("method") or "")


def test_импорт_llm_упала_502_и_навык_не_завёлся(стенд, monkeypatch):
    """Просили доработку — без ответа модели импорт НЕ заводится «как есть»."""
    async def чат(*a, **k):
        raise RuntimeError("каскад недоступен")

    from server import clients
    monkeypatch.setattr(clients, "chat", чат)
    о = стенд.post("/api/skills/import", json={"md": СКИЛЛ, "polish": True})
    assert о.status_code == 502
    спи = стенд.get("/api/skills").json()
    assert not [c for c in спи["skills"] if c["id"] == "external-writer"]


def test_импорт_llm_ответила_не_json_502(стенд, monkeypatch):
    async def чат(*a, **k):
        return {"text": "вот доработанный навык, без JSON"}

    from server import clients
    monkeypatch.setattr(clients, "chat", чат)
    assert стенд.post("/api/skills/import", json={"md": СКИЛЛ, "polish": True}).status_code == 502


def test_импорт_по_url_качает(monkeypatch, стенд):
    class R:
        status_code = 200
        text = СКИЛЛ
        content = СКИЛЛ.encode()

    class Клиент:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            assert url == "https://example.com/skills/writer/SKILL.md"
            return R()

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", Клиент)
    о = стенд.post("/api/skills/import",
                   json={"url": "https://example.com/skills/writer/SKILL.md", "polish": False})
    assert о.status_code == 200, о.text
    assert о.json()["imported_from"] == "https://example.com/skills/writer/SKILL.md"


def test_импорт_гейт_manager(стенд, monkeypatch):
    """analyst — только чтение: импорт чужого скилла в каталог ему не положен."""
    monkeypatch.setitem(стенд.app.dependency_overrides, user,
                        lambda: {"sub": "u2", "name": "аналитик", "level": "analyst",
                                 "department": "audit", "roles": ["analyst"]})
    assert стенд.post("/api/skills/import", json={"md": СКИЛЛ}).status_code == 403

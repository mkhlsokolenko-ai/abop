# -*- coding: utf-8 -*-
"""Тулы отдела для человека (ADR-101, срез 2): /api/tools и /api/tools/{id}/run.

Стенд — мини-приложение с одним роутером и подменённым user (без Keycloak): здесь
проверяется не авторизация, а механика — гейт отдела («чужой тул не существует»),
вход+файлы в вызвать_эфемерно, файлы результата → артефакты. Docker не нужен —
исполнение подменяем, ядро его уже закрыто тестами department_tools/sandbox.
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

from server.deps import user  # noqa: E402
from server.routes import tools as модуль  # noqa: E402


def _b64(текст: str) -> str:
    return base64.b64encode(текст.encode("utf-8")).decode()


def _стенд(monkeypatch, отдел="audit", исполнение=None):
    from server import dataplane_records as dr
    from server import department_tools as dt
    dr._сброс_для_тестов()
    monkeypatch.setattr(dt, "записи", lambda: [
        {"id": "ocr-скан", "название": "OCR", "отдел": "общий", "описание": "сканы"},
        {"id": "секретный", "название": "Секрет", "отдел": "finance", "описание": "чужой"},
    ])

    def фейк(тул, args):
        if исполнение is not None:
            return исполнение(тул, args)
        return {"ок": True}

    monkeypatch.setattr(dt, "вызвать_эфемерно", фейк)
    app = FastAPI()
    app.include_router(модуль.router)
    app.dependency_overrides[user] = lambda: {
        "sub": "u1", "name": "тест", "level": "viewer", "department": отдел, "roles": []}
    return TestClient(app)


def test_каталог_свои_и_общие_чужие_не_утекают(monkeypatch):
    cli = _стенд(monkeypatch, отдел="audit")
    ids = [t["id"] for t in cli.get("/api/tools").json()["tools"]]
    assert ids == ["ocr-скан"], "общий виден, чужой отдел не существует"
    cli = _стенд(monkeypatch, отдел="finance")
    ids = [t["id"] for t in cli.get("/api/tools").json()["tools"]]
    assert set(ids) == {"ocr-скан", "секретный"}


def test_запуск_передаёт_вход_и_файлы_ядру(monkeypatch):
    """Файлы уезжают в ядро ключом `файлы` — как у навыка и MCP: контракт один."""
    поймано = {}

    def исполнение(тул, args):
        поймано.update(args)
        return {"тексты": {"скан.png": "привет"}}

    cli = _стенд(monkeypatch, исполнение=исполнение)
    r = cli.post("/api/tools/ocr-скан/run", json={
        "вход": {"lang": "rus"}, "файлы": {"скан.png": _b64("x")}}).json()
    assert r["ok"] and r["результат"] == {"тексты": {"скан.png": "привет"}}
    assert поймано["lang"] == "rus" and поймано["файлы"] == {"скан.png": _b64("x")}


def test_файлы_результата_становятся_артефактами(monkeypatch):
    def исполнение(тул, args):
        return {"конвертировано": {"з.md": "out/з.html"},
                "файлы": {"заметка.html": _b64("<h1>привет</h1>")}}

    cli = _стенд(monkeypatch, исполнение=исполнение)
    r = cli.post("/api/tools/ocr-скан/run", json={"вход": {}}).json()
    assert "файлы" not in r["результат"], "байты не едут в ответ, только карточки"
    [к] = r["артефакты"]
    assert к["имя"] == "заметка.html" and к["тул"] == "ocr-скан" and к["отдел"] == "audit"
    from server import artifacts
    целиком = artifacts.получить(к["id"])
    assert base64.b64decode(целиком["b64"]).decode("utf-8") == "<h1>привет</h1>"
    assert целиком["автор"] == "тест"


def test_чужой_тул_404_не_запрещён_а_не_существует(monkeypatch):
    cli = _стенд(monkeypatch, отдел="audit")
    r = cli.post("/api/tools/секретный/run", json={"вход": {}})
    assert r.status_code == 404


def test_отказ_среды_данными_а_не_500(monkeypatch):
    def исполнение(тул, args):
        raise RuntimeError("среда не готова: runner недоступен")

    cli = _стенд(monkeypatch, исполнение=исполнение)
    r = cli.post("/api/tools/ocr-скан/run", json={"вход": {}}).json()
    assert r["ok"] is False and "runner" in r["ошибка"] and r["артефакты"] == []

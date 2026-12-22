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


def _стенд(monkeypatch, отдел="audit", исполнение=None, уровень="viewer"):
    from server import audit_store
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

    async def _тихо(*a, **k):  # журнал аудита — не про него тест
        return None

    monkeypatch.setattr(audit_store, "record", _тихо)
    app = FastAPI()
    app.include_router(модуль.router)
    app.dependency_overrides[user] = lambda: {
        "sub": "u1", "name": "тест", "level": уровень, "department": отдел, "roles": []}
    return TestClient(app)


def test_каталог_свои_и_общие_чужие_не_утекают(monkeypatch):
    cli = _стенд(monkeypatch, отдел="audit")
    из = lambda cli: [t["id"] for t in cli.get("/api/tools").json()["tools"] if t["источник"] == "реестр"]
    ids = из(cli)
    assert ids == ["ocr-скан"], "общий виден, чужой отдел не существует"
    cli = _стенд(monkeypatch, отдел="finance")
    ids = из(cli)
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


def test_каталог_несёт_тир1_и_запуск_считает_без_песочницы(monkeypatch):
    """Тир 1 (calc, dates, convert, validate, text) виден в «Инструментах» любой семьи и
    исполняется в процессе — без реестра, docker и внутренних полей промпта."""
    cli = _стенд(monkeypatch, отдел="audit")
    карточки = cli.get("/api/tools").json()["tools"]
    тир1 = [t for t in карточки if t["источник"] == "ядро"]
    assert {t["id"] for t in тир1} == {"calc", "dates", "convert", "validate", "text",
        "wiki", "geo", "domain", "speller", "macro", "moex", "sci", "crypto", "github", "rss", "qr", "ip_info", "weather"}
    for т in тир1:
        assert all(п in т for п in ("название", "описание", "контракт", "иконка", "args_schema", "чат", "артефакты"))
        assert "sid" not in т and "промпт" not in т and т["чат"] is True
    r = cli.post("/api/tools/calc/run", json={"вход": {"выражение": "2 + 2"}}).json()
    assert r["ok"] is True and r["артефакты"] == [] and "4" in r["результат"]["текст"]


def test_отказ_среды_данными_а_не_500(monkeypatch):
    def исполнение(тул, args):
        raise RuntimeError("среда не готова: runner недоступен")

    cli = _стенд(monkeypatch, исполнение=исполнение)
    r = cli.post("/api/tools/ocr-скан/run", json={"вход": {}}).json()
    assert r["ok"] is False and "runner" in r["ошибка"] and r["артефакты"] == []


# ---- §5.9 «＋ Завести инструмент»: POST /api/tools, рукописный тул методолога ----

def _подменить_append(monkeypatch):
    from server import dataplane_records as dr
    поймано = []
    monkeypatch.setattr(dr, "append",
                        lambda entity, recs, **k: поймано.append((entity, recs)) or len(recs))
    return поймано


def test_заведение_пишет_рукописную_запись_тула(monkeypatch):
    """Manager своего отдела: запись сущности «тул» через append БЕЗ reset —
    сид каталога (recipe «каталог-тулов») рукописные записи не трогает."""
    поймано = _подменить_append(monkeypatch)
    cli = _стенд(monkeypatch, уровень="manager")
    r = cli.post("/api/tools", json={
        "id": "handmade", "название": "Рукописный", "образ": "abop-toolbox-8:1",
        "отдел": "audit", "контракт": "вход → JSON", "описание": "из модалки"})
    assert r.status_code == 200, r.text
    assert r.json()["виден"] == "отделу audit"
    [(сущность, записи)] = поймано
    assert сущность == "тул" and len(записи) == 1
    rec = записи[0]
    assert rec["id"] == "handmade" and rec["автор"] == "тест"
    assert rec["команда"] == ["python", "/tool.py"] and rec["таймаут"] == 120
    assert "сеть" not in rec, "без доменов egress закрыт по умолчанию"


def test_домены_открывают_egress_осознанно(monkeypatch):
    поймано = _подменить_append(monkeypatch)
    cli = _стенд(monkeypatch, уровень="admin", отдел="management")
    r = cli.post("/api/tools", json={
        "id": "web", "название": "Веб", "образ": "abop-toolbox-9:1",
        "отдел": "общий", "домены": ["api.nalog.ru"]})
    assert r.status_code == 200 and r.json()["виден"] == "всем отделам"
    rec = поймано[0][1][0]
    assert rec["сеть"] is True and rec["домены"] == ["api.nalog.ru"]


def test_дубль_409_без_образа_422_плохой_id_422(monkeypatch):
    _подменить_append(monkeypatch)
    cli = _стенд(monkeypatch, уровень="manager")
    assert cli.post("/api/tools", json={
        "id": "ocr-скан", "название": "OCR2", "образ": "x:1"}).status_code == 409
    assert cli.post("/api/tools", json={
        "id": "норм", "название": "X", "образ": " "}).status_code == 422
    assert cli.post("/api/tools", json={
        "id": "Плохой ID", "название": "X", "образ": "x:1"}).status_code == 422
    assert cli.post("/api/tools", json={
        "id": "норм", "название": "", "образ": "x:1"}).status_code == 422


def test_уровни_manager_свой_отдел_иначе_403(monkeypatch):
    """Конверт отдела изнутри не расширяется: аналитик и общий отдел — 403,
    admin может общий (сид семей тот же принцип)."""
    _подменить_append(monkeypatch)
    аналитик = _стенд(monkeypatch, уровень="analyst")
    assert аналитик.post("/api/tools", json={
        "id": "x1", "название": "X", "образ": "x:1", "отдел": "audit"}).status_code == 403
    менеджер = _стенд(monkeypatch, уровень="manager")
    assert менеджер.post("/api/tools", json={
        "id": "x2", "название": "X", "образ": "x:1", "отдел": "общий"}).status_code == 403
    assert менеджер.post("/api/tools", json={
        "id": "x3", "название": "X", "образ": "x:1", "отдел": "finance"}).status_code == 403
    босс = _стенд(monkeypatch, уровень="admin", отдел="*")
    assert босс.post("/api/tools", json={
        "id": "x4", "название": "X", "образ": "x:1", "отдел": "общий"}).status_code == 200


# ---- встройка по шаблону (решение владельца 12.12): /api/tools/templates[/{tpl}] ----

def test_шаблоны_в_каталоге(monkeypatch):
    cli = _стенд(monkeypatch)
    ш = next(x for x in cli.get("/api/tools/templates").json()["шаблоны"]
             if x["шаблон"] == "outline")
    assert {t["id"] for t in ш["тулы"]} == {"outline_search", "outline_doc"}
    assert ш["настройки"]["отдел"] == "общий" and "предел" in ш["настройки"]


def test_встройка_по_шаблону_пишет_записи_с_настройками(monkeypatch):
    """Append сущности «тул» БЕЗ reset: повторная встройка — новые версии тех же id,
    сид каталога (recipe «каталог-тулов») записи не трогает."""
    поймано = _подменить_append(monkeypatch)
    cli = _стенд(monkeypatch, уровень="manager")     # отдел audit
    r = cli.post("/api/tools/templates/outline", json={"настройки": {"предел": 5}})
    assert r.status_code == 200, r.text
    assert r.json()["виден"] == "отделу audit"
    [(сущность, ряд)] = поймано
    assert сущность == "тул" and len(ряд) == 2
    поиск = next(x for x in ряд if x["операция"] == "поиск")
    assert поиск["тип"] == "встроенный" and поиск["вид"] == "outline"
    assert поиск["отдел"] == "audit" and поиск["предел"] == 5 and поиск["автор"] == "тест"
    assert [t["id"] for t in r.json()["встроено"]] == ["outline_search", "outline_doc"]


def test_встройка_предел_зажимается_и_тело_плоское(monkeypatch):
    поймано = _подменить_append(monkeypatch)
    cli = _стенд(monkeypatch, уровень="manager")
    r = cli.post("/api/tools/templates/outline", json={"предел": 999})   # без «настройки»
    assert r.status_code == 200 and поймано[0][1][0]["предел"] == 20


def test_встройка_права_и_неизвестный_шаблон(monkeypatch):
    _подменить_append(monkeypatch)
    аналитик = _стенд(monkeypatch, уровень="analyst")
    assert аналитик.post("/api/tools/templates/outline", json={}).status_code == 403
    менеджер = _стенд(monkeypatch, уровень="manager")
    assert менеджер.post("/api/tools/templates/outline",
                         json={"настройки": {"отдел": "общий"}}).status_code == 403
    assert менеджер.post("/api/tools/templates/чужой", json={}).status_code == 404
    босс = _стенд(monkeypatch, уровень="admin", отдел="*")
    assert босс.post("/api/tools/templates/outline",
                     json={"настройки": {"отдел": "общий"}}).status_code == 200


def test_отключение_тула_версией_записи(monkeypatch):
    """DELETE = append той же записи с «отключен»: true (Data Plane append-only,
    физического удаления нет); из тулы_для тул исчезает."""
    поймано = _подменить_append(monkeypatch)
    from server import department_tools as dt
    cli = _стенд(monkeypatch, уровень="manager")     # отдел audit
    monkeypatch.setattr(dt, "записи", lambda: [
        {"id": "мой-тул", "название": "Мой", "отдел": "audit", "тип": "встроенный"}])
    r = cli.delete("/api/tools/мой-тул")
    assert r.status_code == 200 and r.json()["отключён"] == "мой-тул"
    [(сущность, ряд)] = поймано
    assert сущность == "тул" and ряд[0]["отключен"] is True
    assert ряд[0]["название"] == "Мой" and ряд[0]["id"] == "мой-тул"


def test_отключение_права_чужой_404_общий_403_уже_выключен_404(monkeypatch):
    """Чужой тул для не-admin НЕ СУЩЕСТВУЕТ (404, не 403); общий виден всем, но отключать
    его — admin; уже отключённый — 404, повторного «отключения отключённого» нет."""
    _подменить_append(monkeypatch)
    from server import department_tools as dt
    monkeypatch.setattr(dt, "записи", lambda: [
        {"id": "ocr-скан", "название": "OCR", "отдел": "общий"},
        {"id": "секретный", "название": "Секрет", "отдел": "finance"},
        {"id": "мёртвый", "название": "Мёртвый", "отдел": "audit", "отключен": True}])
    менеджер = _стенд(monkeypatch, уровень="manager", отдел="audit")
    assert менеджер.delete("/api/tools/секретный").status_code == 404
    assert менеджер.delete("/api/tools/ocr-скан").status_code == 403
    assert менеджер.delete("/api/tools/мёртвый").status_code == 404
    assert менеджер.delete("/api/tools/нету").status_code == 404
    босс = _стенд(monkeypatch, уровень="admin", отдел="*")
    assert босс.delete("/api/tools/ocr-скан").status_code == 200
    assert босс.delete("/api/tools/секретный").status_code == 200

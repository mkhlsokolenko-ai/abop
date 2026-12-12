# -*- coding: utf-8 -*-
"""Витрина источников первички (F05): перечень — из реестра систем и рецептов приёма.

Три утверждения, без которых витрина превращается в удобную неправду:

* **источники — данные, а не роспись в коде.** Система попадает в витрину по признаку
  «первичка» реестра (ADR-079), канал приёма — по рецепту шага 0 с объявленным полем
  «источник». Списка «банк-API/почта/папка» в коде нет: новый банк — запись в реестр,
  не релиз;
* **пробел виден.** Система без коннектора и рецепта показывается с «коннектора нет»,
  а не исчезает — иначе отсутствие приёма выглядит как отсутствие источника, и чинить
  нечего;
* **креды — словом.** `auth_ref` наружу уходит именем переменной («переменная X»),
  значения секрета нет нигде в ответе.
"""
from __future__ import annotations

import os
import pathlib
import sys

import pytest

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
os.environ.setdefault("ABOP_DEV_AUTH", "1")
os.environ.setdefault("ABOP_RUN_WORKERS", "0")

ШАБЛОН = (КОРЕНЬ / "webapp" / "src" / "template.html").read_text(encoding="utf-8")

СИСТЕМЫ = [
    {"id": "mailpit", "kind": "rest", "base_url": "http://mail:8025", "auth_ref": "",
     "egress": "external", "role": "оба", "scope": [], "первичка": True,
     "note": "Почта → email. SMTP :1025"},
    {"id": "bank-alpha", "kind": "rest", "base_url": "https://bank.example/api",
     "auth_ref": "BANK_ALPHA_TOKEN", "egress": "external", "role": "источник",
     "scope": ["finance"], "первичка": True, "note": "банк-API выписок"},
    {"id": "redmine", "kind": "rest", "base_url": "http://rm:3000", "auth_ref": "X",
     "egress": "external", "role": "оба", "scope": [], "первичка": False,
     "note": "трекер задач — не первичка"},
]

КАРТОЧКИ = [
    {"id": "finance_inbox", "title": "finance_inbox", "adapter": "inbox",
     "entity": "primary_doc", "target": "/app/inbox", "status": "опубликован",
     "ok": True, "system_id": "", "depts": []},
    {"id": "finance_parse", "title": "finance_parse", "adapter": "pervichka",
     "entity": "primary_doc", "target": "", "status": "опубликован",
     "ok": True, "system_id": "", "depts": []},
    {"id": "bank_alpha_pull", "title": "bank_alpha_pull", "adapter": "http",
     "entity": "primary_doc", "target": "https://bank.example/api/statement",
     "status": "черновик", "ok": False, "system_id": "bank-alpha", "depts": []},
]

РЕЦЕПТЫ = {
    "finance_inbox": {"recipe": "finance_inbox", "entity": "primary_doc",
                      "source": {"kind": "inbox", "path": "/app/inbox",
                                 "источник": "папка", "организация": ""}},
    # ступень разбора: поле «источник» пусто — это не канал приёма
    "finance_parse": {"recipe": "finance_parse", "entity": "primary_doc",
                      "source": {"kind": "pervichka"}},
    "bank_alpha_pull": {"recipe": "bank_alpha_pull", "entity": "primary_doc",
                        "system_id": "bank-alpha",
                        "source": {"kind": "http", "url": "https://bank.example/api/statement",
                                   "источник": "банк-API"}},
}

КОННЕКТОРЫ = [
    {"id": "c1", "title": "Почта (mailpit)", "adapter": "mailpit",
     "target": "http://mail:8025/api/v1/messages", "system_id": "mailpit"},
]


@pytest.fixture()
def клиент():
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        yield c


@pytest.fixture()
def витрина(monkeypatch):
    from server.routes import pervichka as маршруты

    async def _все_системы():
        return [dict(с) for с in СИСТЕМЫ]

    monkeypatch.setattr(маршруты.systems_store, "all", _все_системы)
    monkeypatch.setattr(маршруты.ape, "data_recipes_cards",
                        lambda: [dict(к) for к in КАРТОЧКИ])
    monkeypatch.setattr(маршруты.ape, "data_load_recipe",
                        lambda имя: dict(РЕЦЕПТЫ[имя]))
    monkeypatch.setattr(маршруты.ape, "data_connectors",
                        lambda: [dict(к) for к in КОННЕКТОРЫ])


def test_перечень_из_данных_а_не_из_росписи(клиент, витрина):
    """redmine в витрине нет (не «первичка»), ступень разбора не выдаёт себя за приём."""
    тело = клиент.get("/api/pervichka/sources").json()
    assert {с["система"] for с in тело["системы"]} == {"mailpit", "bank-alpha"}
    assert {п["рецепт"] for п in тело["приём"]} == {"finance_inbox", "bank_alpha_pull"}
    каналы = {п["рецепт"]: п["канал"] for п in тело["приём"]}
    assert каналы["finance_inbox"] == "папка" and каналы["bank_alpha_pull"] == "банк-API"


def test_почта_показана_коннектором_и_пробел_виден(клиент, витрина):
    """Подключение видно по коннектору/рецепту; система без того и другого — не молчит."""
    тело = клиент.get("/api/pervichka/sources").json()
    по_системам = {с["система"]: с for с in тело["системы"]}
    почта = по_системам["mailpit"]
    assert почта["подключён"] and почта["коннекторы"][0]["title"] == "Почта (mailpit)"
    банк = по_системам["bank-alpha"]
    assert банк["подключён"] and банк["рецепты"] == ["bank_alpha_pull"]
    assert тело["контроль"]["не_подключено"] == 0


def test_не_подключённая_система_видна_как_пробел(клиент, витрина, monkeypatch):
    from server.routes import pervichka as маршруты
    monkeypatch.setattr(маршруты.ape, "data_connectors", lambda: [])

    тело = клиент.get("/api/pervichka/sources").json()
    почта = next(с for с in тело["системы"] if с["система"] == "mailpit")
    assert not почта["подключён"] and почта["коннекторы"] == []
    assert тело["контроль"]["не_подключено"] == 1


def test_креды_наружу_словом_а_не_значением(клиент, витрина):
    """auth_ref — имя переменной; значение секрета в ответе отсутствует."""
    тело = клиент.get("/api/pervichka/sources")
    банк = next(с for с in тело.json()["системы"] if с["система"] == "bank-alpha")
    assert банк["ключ"] == "переменная BANK_ALPHA_TOKEN"
    # сырая карточка системы (с полем auth_ref) наружу не уходит — только слово «ключ»
    assert '"auth_ref"' not in тело.text


def test_почему_пусто_и_чат_всегда_честны(клиент, monkeypatch):
    from server.routes import pervichka as маршруты

    async def _пусто():
        return []

    monkeypatch.setattr(маршруты.systems_store, "all", _пусто)
    monkeypatch.setattr(маршруты.ape, "data_recipes_cards", lambda: [])
    monkeypatch.setattr(маршруты.ape, "data_connectors", lambda: [])
    monkeypatch.setattr(маршруты.ape, "data_load_recipe", lambda имя: ({}))

    тело = клиент.get("/api/pervichka/sources").json()
    assert тело["контроль"]["почему_пусто"], "пустая витрина обязана сказать почему"
    assert "чат" in тело["контроль"]["почему_пусто"], "чат работает и без подключений"
    # встроенный канал: та же env-переменная и тот же предел, что у приёма из чата
    assert тело["чат"]["канал"] == "чат" and тело["чат"]["предел_мб"] == 25
    assert тело["чат"]["папка"] == os.getenv("ABOP_CHAT_INTAKE_DIR", "/app/inbox/chat")


def test_abac_строка_отдаётся_из_того_же_гейта():
    """allowed считается systems_store.allowed_for — той же функцией, что гейтит доступ."""
    from server.systems_store import allowed_for

    банк = {"scope": ["finance"]}
    assert allowed_for(банк, "finance") and not allowed_for(банк, "audit")
    assert allowed_for({"scope": []}, "audit"), "пустой scope — всем"


# ── Интерфейс: «Данные» → таб «Коннекторы» ───────────────────────────────────────────────────

def test_экран_данных_рисует_витрину_источников():
    """Блок живёт в табе «Коннекторы» экрана «Данные» (F05: «Данные» — коннекторы)."""
    assert "/api/pervichka/sources" in ШАБЛОН, "экран не читает ручку витрины"
    блок = ШАБЛОН[ШАБЛОН.index("источники первички — из реестра"):][:3400]
    assert "pervSrcRows" in блок, "строки витрины не приходят в разметку"
    assert 'value="{{ pervWhyEmpty }}"' in блок, "пустое состояние не сказано словами"


def test_строки_витрины_собираются_из_ответа_а_не_придумываются():
    """Список строк строится из ответа ручки (приём/системы/чат), без перечня в коде."""
    сборка = ШАБЛОН[ШАБЛОН.index("pervSrcRows: (function()"):][:1400]
    assert "d['приём']" in сборка and "d['системы']" in сборка, "строки не из ответа ручки"
    assert "коннектора нет" in сборка, "пробел не назван словами"
    assert "'в реестре · приёма нет'" in сборка


def test_реестр_систем_помечает_первичку():
    """Витрина «Доступ» показывает признак — иначе флаг виден только через API."""
    assert "x['первичка'] ? ' · первичка'" in ШАБЛОН

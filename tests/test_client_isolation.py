# -*- coding: utf-8 -*-
"""F39: межклиентская изоляция — негативные тесты и витрина матрицы доступа.

Бэклог-аудит 12.11 назвал F39 «отдельного кода почти не нужно»: ABAC/tenancy живут,
спрашивается подтверждение. Эти тесты — то самое подтверждение, и проверяют они НЕГАТИВ:
чужое не читается, а не «своё работает». Три шва:

* **гейт данных прогона** (`_gate_agent_data`): сущность, питаемая рецептом чужой системы,
  закрывается ДО исполнения — агент не получает данные клиента, чей scope не его;
* **находки** (данные клиента в чистом виде) не видны соседнему арендатору;
* **матрица доступа** строится из тех же scope, что читает гейт, и отдаётся только support+.

Чего эти тесты НЕ закрывают (названо и лежит решением владельца): hitl/chat/board лежат
в таблицах без колонки tenant — на одноарендаторном проде это невидимо, на втором
арендаторе это утечка. Сюда не чинится: смена схемы — не «подтверждение изоляции».
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import sys

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
for k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from server import access, audit_store, dataplane_records, dataplane_store  # noqa: E402
from server import findings_registry, systems_store, tenancy  # noqa: E402
from server.routes import registry  # noqa: E402


def прогнать(корутина):
    return asyncio.new_event_loop().run_until_complete(корутина)


@pytest.fixture(autouse=True)
def чисто():
    # Чистим СВОЙ прогон, но возвращаем чужое: полный сьют полагается на накопленное соседями
    # (поймано им же: снесённый systems_store с «redmine» ронял правку шаблона с delivery
    # в test_smoke_api — 422 «система доставки неизвестна»).
    было_систем = dict(systems_store._MEM)
    было_рецептов = dict(dataplane_store._MEM_RECIPES)
    dataplane_records._сброс_для_тестов()
    systems_store._MEM.clear()
    dataplane_store._MEM_RECIPES.clear()
    audit_store._MEM.clear()
    yield
    systems_store._MEM.clear()
    systems_store._MEM.update(было_систем)
    dataplane_store._MEM_RECIPES.clear()
    dataplane_store._MEM_RECIPES.update(было_рецептов)


def _клиентская_база(ид: str, scope: list) -> None:
    """Система реестра — так её заводит реестр клиентов (clients.py): scope = семьи, чьи агенты
    работают с данными этого клиента."""
    прогнать(systems_store.save(ид, {"kind": "rest", "base_url": "http://" + ид,
                                     "egress": "external", "scope": scope}, editor="тест"))


# ── гейт данных прогона: чужой клиент закрыт ДО исполнения ────────────────────────────────────

def test_гейт_закрывает_сущность_чужого_клиента(monkeypatch):
    """Агент финансов тянет навыком сущность, которую питает база аудита — сущность блокируется,
    отказ попадает в аудит ИБ. Это тот шов, где «не тот клиент» становится утечкой, а не пустым
    ответом."""
    _клиентская_база("base-audit", ["audit"])
    прогнать(dataplane_store.save_recipe("r_docs", {"recipe": "r_docs", "entity": "doc1c",
                                                    "system_id": "base-audit"}))
    monkeypatch.setattr("cli.ape.skill_datasources_resolved",
                        lambda sid: [{"entity": "doc1c"}])
    from server import run_exec
    агент = {"graph": {"nodes": [{"kind": "skill", "skill": "sverka"}]}}

    blocked, denied = прогнать(run_exec._gate_agent_data(агент, "finance", "агент-финансов"))
    assert "doc1c" in blocked, "сущность чужого клиента прошла гейт данных"
    assert denied and denied[0]["systems"] == ["base-audit"]
    события = прогнать(audit_store.list_events(limit=50))
    отказы = [e for e in события if e.get("action") == "access.deny"]
    assert отказы and отказы[0].get("target") == "base-audit", "отказ гейта не записан в аудит ИБ"


def test_свой_клиент_и_вендор_гейт_проходят(monkeypatch):
    """Та же сущность открыта семье из scope и вендорской поддержке — гейт режет по области,
    а не всё подряд."""
    _клиентская_база("base-audit", ["audit"])
    прогнать(dataplane_store.save_recipe("r_docs", {"recipe": "r_docs", "entity": "doc1c",
                                                    "system_id": "base-audit"}))
    monkeypatch.setattr("cli.ape.skill_datasources_resolved",
                        lambda sid: [{"entity": "doc1c"}])
    from server import run_exec
    агент = {"graph": {"nodes": [{"kind": "skill", "skill": "sverka"}]}}
    for область in ("audit", "*"):
        blocked, _ = прогнать(run_exec._gate_agent_data(агент, область, "кто-то"))
        assert "doc1c" not in blocked, f"область {область} зря закрыта"


def test_публичная_система_не_гейтится():
    """Пустой scope — система объявлена всем: гейт не должен закрывать общее (НСИ, Outline)."""
    ok, причина = access.can_reach_system("finance", {"id": "outline", "scope": []})
    assert ok and "публичная" in причина
    ok, причина = access.can_reach_system("finance", {"id": "x", "scope": ["audit"]})
    assert not ok and "вне scope" in причина


# ── находки: данные клиента не видны соседнему арендатору ─────────────────────────────────────

def test_находки_клиента_не_видны_соседу():
    """Находка — это документы и суммы компании. Арендатор-сосед не видит ни списка, ни разрезов."""
    with tenancy.с_арендатором("acme"):
        findings_registry.обновить([{"код": "B1", "предмет": "док-1", "серьёзность": "средняя"}],
                                   проект="сверка", организация="ООО Лютик")
        assert len(findings_registry.список()) == 1
    with tenancy.с_арендатором("beta"):
        assert findings_registry.список() == [], "сосед видит находки чужой компании"
        св = findings_registry.сводка()
        assert not (св.get("разрезы") or {}).get("организации"), "разрезы утекли соседу"
    with tenancy.с_арендатором("acme"):
        assert len(findings_registry.список()) == 1, "своё пропало"


def test_две_организации_одного_арендатора_не_слипаются():
    """Внутри арендатора клиентов различает организация (ADR-069): у аутсорсера их сотни,
    и расхождение B1 двух компаний — это две находки, а не одна."""
    findings_registry.обновить([{"код": "B1", "предмет": "док-1"}], проект="сверка",
                               организация="ООО Лютик")
    findings_registry.обновить([{"код": "B1", "предмет": "док-1"}], проект="сверка",
                               организация="ООО Фиалка")
    assert len(findings_registry.список()) == 2


# ── витрина матрицы доступа ───────────────────────────────────────────────────────────────────

async def _семьи():
    return {"audit", "finance"}


def test_матрица_строится_из_тех_же_scope_что_гейт(monkeypatch):
    """Витрина обязана показывать то, что решает гейт: строка «финансы → база аудита закрыта»
    видна ДО того, как это найдёт заказчик."""
    _клиентская_база("base-audit", ["audit"])
    _клиентская_база("outline", [])          # публичная
    monkeypatch.setattr("server.families_store.ids", _семьи)
    итог = прогнать(registry.access_matrix(u={"name": "иб", "sub": "s", "level": "support"}))
    строки = {с["область"]: с for с in итог["matrix"]}
    assert set(строки) == {"*", "audit", "finance"}
    закрыто = {я["система"] for я in строки["finance"]["закрыто"]}
    assert "base-audit" in закрыто and "outline" not in закрыто
    assert "base-audit" not in {я["система"] for я in строки["finance"]["доступно"]}
    assert not строки["audit"]["закрыто"], "своё показано закрытым"
    assert not строки["*"]["закрыто"], "вендорская область закрыта"
    assert итог["контроль"]["полностью_открытых_систем"] == 1


def test_матрица_не_для_каждого():
    """Матрица показывает ВСЕ области — это ИБ-обзор; менеджеру отдела она не отдаётся."""
    for уровень in ("manager", "analyst"):
        with pytest.raises(HTTPException) as e:
            прогнать(registry.access_matrix(u={"name": "м", "sub": "m", "level": уровень}))
        assert e.value.status_code == 403, уровень

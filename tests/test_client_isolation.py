# -*- coding: utf-8 -*-
"""F39: межклиентская изоляция — негативные тесты и витрина матрицы доступа.

Бэклог-аудит 12.11 назвал F39 «отдельного кода почти не нужно»: ABAC/tenancy живут,
спрашивается подтверждение. Эти тесты — то самое подтверждение, и проверяют они НЕГАТИВ:
чужое не читается, а не «своё работает». Три шва:

* **гейт данных прогона** (`_gate_agent_data`): сущность, питаемая рецептом чужой системы,
  закрывается ДО исполнения — агент не получает данные клиента, чей scope не его;
* **находки** (данные клиента в чистом виде) не видны соседнему арендатору;
* **матрица доступа** строится из тех же scope, что читает гейт, и отдаётся только support+.

Решение владельца 12.12: дыра hitl/chat/board (таблицы без tenant — очередь HITL показывала
заявки всех арендаторов, а approve чужого id менял его состояние) закрыта схемой и швом.
Тесты ниже закрывают именно её — тоже негативом: чужое не читается и не меняется, а фон
(сроки/уборка/шина) находит соседа по самой записи, не по контексту запроса.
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
from server import blackboard, chat_store, hitl_store  # noqa: E402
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
    было_hitl = dict(hitl_store._MEM)
    было_board = dict(blackboard._MEM)
    было_chat = dict(chat_store._MEM_THREADS)
    было_msgs = {k: list(v) for k, v in chat_store._MEM_MSGS.items()}
    dataplane_records._сброс_для_тестов()
    systems_store._MEM.clear()
    dataplane_store._MEM_RECIPES.clear()
    audit_store._MEM.clear()
    hitl_store._MEM.clear()
    blackboard._MEM.clear()
    chat_store._MEM_THREADS.clear()
    chat_store._MEM_MSGS.clear()
    yield
    systems_store._MEM.clear()
    systems_store._MEM.update(было_систем)
    dataplane_store._MEM_RECIPES.clear()
    dataplane_store._MEM_RECIPES.update(было_рецептов)
    hitl_store._MEM.clear()
    hitl_store._MEM.update(было_hitl)
    blackboard._MEM.clear()
    blackboard._MEM.update(было_board)
    chat_store._MEM_THREADS.clear()
    chat_store._MEM_THREADS.update(было_chat)
    chat_store._MEM_MSGS.clear()
    chat_store._MEM_MSGS.update(было_msgs)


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


# ── hitl/chat/board: таблицы получили tenant (решение владельца 12.12) ───────────────────────

def test_очередь_hitl_не_показывает_соседа():
    """Очередь HITL — витрина «что ждёт решения»: чужие заявки там не видны, approve чужого id
    не меняет его состояние, а сброс очереди (демо) не трогает соседа."""
    from server import hitl_store
    with tenancy.с_арендатором("acme"):
        it = прогнать(hitl_store.create(
            run_id="r1", agent_id="a1", family="finance", node="out", title="Письмо",
            channel="smtp", to_addr="x@y.ru", payload={"черновик": "текст"},
            requested_by="оператор"))
    with tenancy.с_арендатором("beta"):
        assert прогнать(hitl_store.list_pending()) == [], "сосед видит чужую очередь"
        assert прогнать(hitl_store.get(it["id"])) is None, "сосед читает чужую заявку"
        прогнать(hitl_store.decide(it["id"], "approved", "сосед", ""))
        assert прогнать(hitl_store.purge()) == 0, "сброс демо снёс чужую очередь"
    with tenancy.с_арендатором("acme"):
        pend = прогнать(hitl_store.list_pending())
        assert len(pend) == 1 and pend[0]["id"] == it["id"], "своё пропало"
        прогнать(hitl_store.decide(it["id"], "rejected", "оператор", "не согласен"))
        assert прогнать(hitl_store.get(it["id"]))["state"] == "rejected"
        hist = прогнать(hitl_store.решённые())
        assert len(hist) == 1 and hist[0]["state"] == "rejected", "лента контроля без истории"


def test_фон_hitl_обходит_арендаторов_по_записям():
    """Фоновым проходам контекст запроса не приезжает: уборка и сроки идут по списку
    арендаторов из самой таблицы — без этого черновики соседа жили бы вечно."""
    from server import hitl_store
    прогнать(hitl_store.create(run_id="r", agent_id="a", family="f", node="n", title="t",
                               channel="c", to_addr="", payload={"живёт_с": 1.0},
                               requested_by="x"))
    with tenancy.с_арендатором("beta"):
        прогнать(hitl_store.create(run_id="r2", agent_id="a", family="f", node="n", title="t",
                                   channel="c", to_addr="", payload={"живёт_с": 1.0},
                                   requested_by="x"))
    assert set(прогнать(hitl_store.аренаторы())) >= {"default", "beta"}
    убрано = 0
    for tid in прогнать(hitl_store.аренаторы()):
        with tenancy.с_арендатором(tid):
            убрано += прогнать(hitl_store.просрочить_черновики(старше_сек=0))
    assert убрано == 2, "уборка отметила не всех арендаторов"


def test_шина_находит_заявку_соседа_и_пишет_от_его_имени():
    """Ответ коннектора приходит без контекста арендатора: заявка решается по command_id,
    а запись результата идёт от её арендатора — иначе карточка соседа навсегда «в доставке»."""
    from server import hitl_store
    with tenancy.с_арендатором("beta"):
        it = прогнать(hitl_store.create(
            run_id="r", agent_id="a", family="f", node="n", title="t", channel="smtp",
            to_addr="x@y.ru", payload={}, requested_by="x"))
        прогнать(hitl_store.update_payload(it["id"], {"command_id": "cmd-7"}))
    # контекст шины — никакого (default): заявки beta не видны в чужом контексте…
    assert прогнать(hitl_store.ждущие_с_payload()) == []
    # …но по уникальному command_id шина её находит и пишет от её арендатора
    found = прогнать(hitl_store.find_by_command("cmd-7"))
    assert found and found["id"] == it["id"], "шина не нашла заявку соседа"
    with tenancy.с_арендатором("beta"):
        з = {з2["id"]: з2 for з2 in прогнать(hitl_store.ждущие_с_payload())}[it["id"]]
        assert (з["payload"] or {}).get("command_id") == "cmd-7"


def test_доска_отдела_не_слипается_между_арендаторами():
    """Области fam-*/usr-* у двух компаний называются одинаково: сосед не читает чужие
    факты, и запись соседа не затирает мою под тем же (область, ключ, автор)."""
    from server import blackboard as bb
    bb._MEM.clear()
    with tenancy.с_арендатором("acme"):
        прогнать(bb.put_fact("fam-finance", "выручка", 100, author="агент", слой="validated"))
    with tenancy.с_арендатором("beta"):
        assert прогнать(bb.load("fam-finance")) == [], "сосед читает чужую доску"
        assert прогнать(bb.переиспользование("выручка", ["finance"])) == {}, "переиспользован чужой факт"
        прогнать(bb.put_fact("fam-finance", "выручка", 200, author="агент", слой="validated"))
    with tenancy.с_арендатором("acme"):
        rows = прогнать(bb.load("fam-finance"))
        assert len(rows) == 1 and rows[0]["value"] == 100, "своё затёрто соседом"
        прогнать(bb.drop_fact("fam-finance", "выручка"))
    with tenancy.с_арендатором("beta"):
        assert len(прогнать(bb.load("fam-finance"))) == 1, "соседа снесло чужим drop"


def test_история_чата_закрыта_вторым_замком():
    """Переписка — личная, ключ владения sub. Тенант — второй замок: даже совпавший sub
    двух реалмов не открывает чужую историю."""
    from server import chat_store
    chat_store._MEM_THREADS.clear()
    chat_store._MEM_MSGS.clear()
    with tenancy.с_арендатором("acme"):
        t = прогнать(chat_store.create("user-1", title="Рабочий"))
        прогнать(chat_store.add("user-1", t["id"], "user", "привет"))
    with tenancy.с_арендатором("beta"):
        assert прогнать(chat_store.threads("user-1")) == [], "сосед видит чужие чаты"
        assert not прогнать(chat_store.owns("user-1", t["id"])), "владение открыто соседу"
        assert прогнать(chat_store.messages("user-1", t["id"])) == [], "сосед читает чужую переписку"
        assert прогнать(chat_store.delete("user-1", t["id"])) is False, "сосед удалил чужой чат"
    with tenancy.с_арендатором("acme"):
        assert len(прогнать(chat_store.threads("user-1"))) == 1, "своё пропало"
        assert len(прогнать(chat_store.messages("user-1", t["id"]))) == 1

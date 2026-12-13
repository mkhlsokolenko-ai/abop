# -*- coding: utf-8 -*-
"""Д4 «Доставка: статусная машина + связь с внешним объектом».

Приёмка фокус-плана: разрыв связи ПОСЛЕ создания задачи в Redmine → после восстановления
одна задача, одна рабочая ссылка, понятный статус. Три механизма держат её на стороне ABOP:

1. **dedup_key в конверте команды** — устойчивый отпечаток содержания: републикация (DLQ,
   повторный прогон) даёт тот же ключ, и коннектор обязан сходиться к одному объекту;
2. **статусная машина словами** — подготовлено → согласовано → отправлено (результат
   уточняется) → создано / не создано: карточка никогда не молчит о «где мой документ»;
3. **сверка состояния ДО повтора** — повтор при готовом результате отказывает с результатом
   и ссылкой; команда в полёте — тоже (дубль не создаём).

Исполнение ключа коннектором — его сторона контракта abop.command/1.0; здесь тесты шва.
"""
from __future__ import annotations

import asyncio
import pathlib
import sys

import pytest

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

from server import hitl_store, run_bus  # noqa: E402
from server.routes.bus import _сверка_повтора  # noqa: E402
from server.routes.hitl import _статус_доставки  # noqa: E402


@pytest.fixture(autouse=True)
def чистая_очередь():
    asyncio.run(hitl_store.purge(False))
    yield
    asyncio.run(hitl_store.purge(False))


# ── dedup_key ───────────────────────────────────────────────────────────────────────────────

def test_dedup_key_устойчив_к_порядку_и_сопровождению():
    а = run_bus.dedup_key("redmine", "issue.create", {"subject": "Портфель", "body": "текст"})
    б = run_bus.dedup_key("redmine", "issue.create", {"body": "текст", "subject": "Портфель"})
    assert а == б, "порядок ключей JSON — не содержание команды"
    в = run_bus.dedup_key("redmine", "issue.create", {"subject": "Портфель", "body": "другой"})
    assert а != в, "смена содержания — новая команда, а не дубль"


def test_publish_command_несёт_dedup_key():
    res = asyncio.run(run_bus.publish_command("redmine", "issue.create", {"subject": "s"},
                                              actor="тест", trace_id="t1"))
    cmd = res["command"]
    assert cmd["dedup_key"] == run_bus.dedup_key("redmine", "issue.create", {"subject": "s"})
    res2 = asyncio.run(run_bus.publish_command("redmine", "issue.create", {"subject": "s"},
                                               actor="другой", trace_id="t2"))
    assert res2["command"]["dedup_key"] == cmd["dedup_key"], (
        "перенос и другое сопровождение — та же команда, тот же внешний объект")
    assert res2["command"]["id"] != cmd["id"], "id свежий (redelivery не съест дедуп по id)"


# ── статусная машина ────────────────────────────────────────────────────────────────────────

def _команда(result_state="", state="approved", **поля):
    payload = {"kind": "command", "command_id": "cmd-1", **поля}
    if result_state:
        payload["result_state"] = result_state
    return {"id": "h1", "state": state, "payload": payload}


def test_статусы_доставки_словами():
    assert "подготовлено" in _статус_доставки(_команда(state="pending"))
    с = _статус_доставки(_команда(result_state="sent", dedup_key="abc"))
    assert "результат уточняется" in с and "abc" in с, "в полёте — говорим это, не молчим"
    г = _статус_доставки(_команда(result_state="done", result={"url": "http://r/77"}))
    assert "создано" in г and "http://r/77" in г
    д = _статус_доставки(_команда(result_state="failed", result={"error": "403"}))
    assert "не создано" in д and "403" in д


def test_не_команды_статусом_доставки_не_занимаются():
    assert _статус_доставки({"id": "x", "state": "pending", "payload": {"kind": "report"}}) == ""


# ── сверка состояния до повтора ─────────────────────────────────────────────────────────────

def _заявка_команды(**поля):
    payload = {"kind": "command", "command_id": "cmd-1", **поля}
    return asyncio.run(hitl_store.create(
        run_id="r1", agent_id="a1", family="finance", node="tpl:x", title="Задача",
        channel="command", to_addr="redmine/issue.create", payload=payload,
        requested_by="тест"))


def test_повтор_при_готовом_результате_отказывает_с_результатом():
    from fastapi import HTTPException
    _заявка_команды(result_state="done", result={"url": "http://redmine/77", "id": 77})
    with pytest.raises(HTTPException) as ex:
        asyncio.run(_сверка_повтора({"id": "cmd-1"}))
    assert ex.value.status_code == 409 and "http://redmine/77" in ex.value.detail


def test_повтор_при_команде_в_полёте_ждёт():
    import time
    from fastapi import HTTPException
    _заявка_команды(result_state="sent", sent_ms=int(time.time() * 1000) - 60_000)
    with pytest.raises(HTTPException) as ex:
        asyncio.run(_сверка_повтора({"id": "cmd-1"}))
    assert ex.value.status_code == 409 and "результат уточняется" in ex.value.detail


def test_повтор_при_давнем_полёте_или_отказе_проходит():
    import time
    _заявка_команды(result_state="sent", sent_ms=int(time.time() * 1000) - 60 * 60 * 1000)
    asyncio.run(_сверка_повтора({"id": "cmd-1"}))   # час в полёте — повтор оправдан
    _заявка2 = _заявка_команды()                    # fresh id: failed → повтор оправдан
    asyncio.run(hitl_store.update_payload(_заявка2["id"], {"result_state": "failed"}))
    asyncio.run(_сверка_повтора({"id": "cmd-1"}))
    asyncio.run(_сверка_повтора({"id": "неизвестная"}))  # заявки нет — повтор свободен

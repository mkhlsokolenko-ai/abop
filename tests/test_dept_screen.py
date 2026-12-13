# -*- coding: utf-8 -*-
"""Данные рабочего экрана отдела (webapp/verstak/otdel.html) — только живые сторы, без образца.

Смысл сторожа: экран показывает числа отдела, а не демо-цифры. Пусто — пусто с причиной;
блок без источника (трекер, портфель, календарь) честно уходит в `не_подключено`, а не
рисует правдоподобные нули.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ.setdefault("ABOP_RUN_WORKERS", "0")
os.environ["ABOP_DEV_AUTH"] = "1"


def test_пустой_отдел_не_выдумывает_чисел():
    import asyncio
    from server import dept_screen

    п = asyncio.run(dept_screen.собрать("screen-test-empty"))
    assert п["данные"]["полоса"]["ика"]["число"] == "—"
    assert "не покрыт" in п["данные"]["полоса"]["ика"]["пояснение"]
    assert п["данные"]["поручения"]["строки"] == []
    assert п["данные"]["письма"]["письма"] == []
    # блоки без источника не притворяются пустыми данными
    assert set(п["не_подключено"]) >= {"сегодня", "график", "портфель", "справка"}
    assert "график" not in п["данные"]


def test_поручения_берутся_из_задач_отдела():
    import asyncio
    from server import dept_screen, dept_tasks

    async def поток():
        з = await dept_tasks.создать_задачу("screen-test-tasks", "Собрать справку по монтажу", {}, "тестер")
        под = await dept_tasks.создать_подзадачу(з["id"], "справка", ["есть даты"], "manager-report")
        await dept_tasks.обновить_подзадачу(под["id"], статус="эскалация")
        return await dept_screen.собрать("screen-test-tasks")

    п = asyncio.run(поток())
    строки = п["данные"]["поручения"]["строки"]
    assert len(строки) == 1 and "Собрать справку" in строки[0]["что"]
    assert "эскалаций 1" in строки[0]["источник"] and строки[0]["состояние"] == "стоит"
    ждут = next(ч for ч in п["данные"]["полоса"]["числа"] if ч["подпись"] == "ждут человека")
    assert ждут["значение"] == "1"


def test_письма_берутся_из_очереди_hitl_по_отделу():
    import asyncio
    from server import dept_screen, hitl_store

    async def поток():
        await hitl_store.create(run_id="run-screen-test", agent_id="a1", family="screen-test-mail",
                                node="out", title="Письмо подрядчику", channel="email",
                                to_addr="postav@example.ru", payload={"черновик": "текст"},
                                requested_by="тестер")
        await hitl_store.create(run_id="run-screen-test2", agent_id="a2", family="screen-test-other",
                                node="out", title="Отчёт другому отделу", channel="email",
                                to_addr="other@example.ru", payload={}, requested_by="тестер")
        return await dept_screen.собрать("screen-test-mail")

    п = asyncio.run(поток())
    письма = п["данные"]["письма"]["письма"]
    assert [п_["адрес"] for п_ in письма] == ["postav@example.ru"]
    assert письма[0]["заявка"].startswith("hitl-")
    assert п["данные"]["письма"]["заголовок"].endswith("1")


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        yield c


def test_маршрут_экрана_отдаёт_форму(client):
    r = client.get("/api/departments/management/screen")
    assert r.status_code == 200
    j = r.json()
    assert j["отдел"] == "management" and "данные" in j and "не_подключено" in j
    assert "полоса" in j["данные"] and "поручения" in j["данные"]


def test_экран_ходит_в_живой_эндпоинт_и_честно_падает_на_образец():
    страница = (КОРЕНЬ / "webapp" / "verstak" / "otdel.html").read_text(encoding="utf-8")
    assert "/api/departments/" in страница and "/screen" in страница, "экран не читает живой эндпоинт"
    assert "не_подключено" in страница, "экран не рисует честные «не подключено»"
    assert "на экране образец" in страница, "при отказе сервера экран не признаётся, что это образец"
    assert "/api/hitl/" in страница and "/approve" in страница, "письмо не проходит через превью HITL"


# ── P1-9: раскладка — данные, один маршрут на любой отдел ─────────────────────────────────────

def _секции(пакет: dict) -> set:
    раскладка = пакет.get("раскладка") or {}
    ряды = [с for с in (раскладка.get("ряды") or [])]
    колонки = [с for кол in (раскладка.get("колонки") or []) for с in (кол or [])]
    return {с.get("секция") for с in ряды + колонки}


def test_два_отдела_разные_раскладки_одним_кодом():
    """Критерий P1-9: management получает «менеджмент» (портфель/график/утро), расчётный
    отдел — «расчётный» (пул: находки/клиенты/отчёты), и все секции второго живые — кроме
    витрины ЭДО (перенос мокапа v11.3.2): слот входящих документов осознанно ждёт ящик,
    причина и адресат решения («креды решает владелец») видны на экране словами.
    Раскладку собирает один и тот же код — раскладка_отдела, а не две страницы."""
    import asyncio
    from server import dept_screen

    async def поток():
        return await dept_screen.собрать("management"), await dept_screen.собрать("finance")

    м, р = asyncio.run(поток())
    assert м["раскладка"] and р["раскладка"], "экран не отдал раскладку"
    assert _секции(м) != _секции(р), "management и finance получили одну раскладку — карта видов не работает"
    assert "портфель" in _секции(м) and "портфель" not in _секции(р)
    assert {"находки", "клиенты", "прогоны"} <= _секции(р), "пул без потока находок/клиентов/отчётов"
    assert not (_секции(р) & set(р["не_подключено"]) - {"эдо"}), (
        "у расчётного вида есть секции без источника — раскладка обещает больше, чем живёт")


def test_профиль_места_перебивает_вид_раскладки():
    """Отдел называет раскладку профилем места: именем из реестра или своей структурой.
    Неизвестное имя — не тихий путь к умолчанию вида, а умолчание вида (страница рисует)."""
    from server import dept_screen

    по_имени = dept_screen.раскладка_отдела({"id": "finance", "профиль_места": {"раскладка": "менеджмент"}})
    assert по_имени == (dept_screen._раскладки() or {}).get("менеджмент"), "имя раскладки не подхвачено"
    своя = {"ряды": [{"секция": "полоса", "заголовок": "x", "блоки": []}], "колонки": []}
    assert dept_screen.раскладка_отдела({"id": "x", "профиль_места": {"раскладка": своя}}) == своя
    assert dept_screen.раскладка_отдела({"id": "x", "профиль_места": {"раскладка": "нет такой"}}) == (
        (dept_screen._раскладки() or {}).get("расчётный")), "неизвестное имя не свалилось на вид отдела"


def test_маршрут_отдаёт_раскладку_экрана(client):
    r = client.get("/api/departments/management/screen")
    assert r.status_code == 200
    j = r.json()
    assert j.get("раскладка", {}).get("колонки"), "экран не отдал раскладку данными"
    # витрина лент едет тем же ответом: dev-аноним уровня admin видит кнопку «настроить»
    assert j.get("права", {}).get("ленты") is True
    assert isinstance(j.get("коннекторы"), dict) and isinstance(j.get("профиль_места"), dict)

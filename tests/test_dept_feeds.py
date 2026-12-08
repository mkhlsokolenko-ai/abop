# -*- coding: utf-8 -*-
"""Читающие коннекторы экрана отдела (ADR-104): трекер/график/портфель/почта — только GET.

Сторож держит три вещи: (1) живые ленты становятся данными блоков, а отказ — причиной
словами в `не_подключено`, экран не падает; (2) ABAC и ключи проверяются ДО похода в
сеть — отдел вне scope не отправляет запрос вовсе; (3) кэш не долбит чужой сервис на
каждый рефреш экрана. Числа не выдумываются: прогноз/резерв — прочерки до расчёта пути.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import sys
from pathlib import Path

import httpx
import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN",
           "REDMINE_API_KEY", "OPENPROJECT_TOKEN"):
    os.environ.pop(_k, None)
os.environ.setdefault("ABOP_RUN_WORKERS", "0")
os.environ["ABOP_DEV_AUTH"] = "1"


@pytest.fixture(autouse=True)
def _чистый_кэш():
    from server import dept_feeds
    dept_feeds.сброс_кэша()
    yield
    dept_feeds.сброс_кэша()


def _системы(заменитель, **карточки):
    """Подмена реестра систем: карточка по id; None — системы нет."""
    async def get(sid: str):
        return карточки.get(sid)
    заменитель.setattr("server.systems_store.get", get)


def _клиент(заменитель, ответы: dict, журнал: list):
    """Подмена http-слоя: фрагмент URL → ответ (dict) или исключение; вызовы записываются."""
    async def _get(url: str, headers: dict):
        журнал.append(url)
        ответ = next((v for фрагмент, v in ответы.items() if фрагмент in url), None)
        if isinstance(ответ, Exception):
            raise ответ
        if ответ is None:
            raise httpx.ConnectError("не тот адрес")
        return ответ
    заменитель.setattr("server.dept_feeds._get", _get)


def _семья(заменитель, fid: str, коннекторы: dict):
    """Семья с профилем места (коннекторы) вместо настоящей families_store."""
    class _Fake:
        async def get(self, _fid):
            return {"id": fid, "title": fid, "mission": "", "members": {},
                    "профиль_места": {"коннекторы": коннекторы}}
    заменитель.setattr("server.dept_screen.families_store", _Fake())


def _экран(dept_screen, fid: str) -> dict:
    return asyncio.run(dept_screen.собрать(fid))


def _карточка(sid="redmine", base="http://tracker", auth="REDMINE_API_KEY", scope=None):
    return {"id": sid, "kind": "rest", "base_url": base, "auth_ref": auth,
            "scope": scope or [], "role": "источник", "egress": "external"}


ОТВЕТ_РЕДМАЙН = {"issues": [
    {"id": 101, "subject": "Уточнить даты монтажа", "status": {"name": "В работе"},
     "assigned_to": {"name": "Пётр Менеджеров"}, "due_date": "2026-11-01"},
    {"id": 102, "subject": "Сверить план с фактом", "status": {"name": "Новая"},
     "assigned_to": {}, "due_date": str(dt.date.today() + dt.timedelta(days=10))},
    {"id": 103, "subject": "Без срока", "status": {"name": "Новая"}, "assigned_to": {}},
]}
ОТВЕТ_КАРТА = {"_embedded": {"elements": [
    {"id": 1, "subject": "Монтаж линии", "dueDate": str(dt.date.today() + dt.timedelta(days=20)),
     "_links": {"type": {"title": "Milestone"}}},
    {"id": 2, "subject": "Пусконаладка", "dueDate": str(dt.date.today() - dt.timedelta(days=1)),
     "_links": {"type": {"title": "Milestone"}}},
    {"id": 3, "subject": "Задача без вехи", "dueDate": str(dt.date.today()),
     "_links": {"type": {"title": "Task"}}},
]}}
ОТВЕТ_ПРОЕКТЫ = {"_embedded": {"elements": [{"id": 7, "name": "Реконструкция цеха"}]}}
ОТВЕТ_ПАКЕТЫ = {"_embedded": {"elements": [
    {"id": 1, "subject": "Монтаж линии", "dueDate": str(dt.date.today() + dt.timedelta(days=20)),
     "_links": {"type": {"title": "Milestone"}, "project": {"href": "/api/v3/projects/7"}}},
    {"id": 3, "subject": "Задача", "_links": {"type": {"title": "Task"}, "project": {"href": "/api/v3/projects/7"}}},
]}}
_ЧАС = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
ОТВЕТ_ПОЧТА = {"messages": [
    {"ID": "m1", "Subject": "Даты монтажа от SteelFab", "Created": _ЧАС.isoformat(),
     "To": [{"Address": "pm@demo.local"}], "From": {"Address": "postav@steelfab.ru"}},
    {"ID": "m2", "Subject": "Чужое письмо", "Created": _ЧАС.isoformat(),
     "To": [{"Address": "other@demo.local"}], "From": {"Address": "x@y.ru"}},
]}


def test_экран_несёт_витрину_лент(monkeypatch):
    """Экран отдаёт витрине настроек (строка «ленты» + кнопка «настроить») всё одним
    ответом: текущие коннекторы, профиль места целиком (форма шлёт его обратно, не стирая
    место) и право менять ленты — manager+, как PUT профиля места."""
    from server import dept_screen
    _семья(monkeypatch, "feeds-vitrine", {"redmine": {"проект": "rek-2026"},
                                          "openproject": {"проект": "prj-2451"}})
    _системы(monkeypatch, redmine=None, openproject=None, mailpit=None)
    _клиент(monkeypatch, {}, [])

    п = asyncio.run(dept_screen.собрать("feeds-vitrine", {"level": "manager"}))
    assert п["коннекторы"] == {"redmine": {"проект": "rek-2026"},
                               "openproject": {"проект": "prj-2451"}}
    assert п["профиль_места"]["коннекторы"] == п["коннекторы"], \
        "профиль места едет целиком: витрина обязана вернуть его тем же, иначе PUT сотрёт место"
    assert п["права"]["ленты"] is True

    assert asyncio.run(dept_screen.собрать("feeds-vitrine", {"level": "analyst"}))["права"]["ленты"] is False
    assert asyncio.run(dept_screen.собрать("feeds-vitrine"))["права"]["ленты"] is False


def test_трекер_живой_поручения_и_просрочка(monkeypatch):
    from server import dept_screen
    _семья(monkeypatch, "feeds-tasks", {"redmine": {"проект": "rek-2026"}})
    _системы(monkeypatch, redmine=_карточка(), openproject=None, mailpit=None)
    журнал: list = []
    _клиент(monkeypatch, {"issues.json": ОТВЕТ_РЕДМАЙН}, журнал)
    monkeypatch.setenv("REDMINE_API_KEY", "ключ-трекера")

    п = _экран(dept_screen, "feeds-tasks")
    строки = п["данные"]["поручения"]["строки"]
    # просрочка сверху: срок «было 01.11», источник и исполнитель из трекера
    assert строки[0]["что"] == "Уточнить даты монтажа"
    assert строки[0]["состояние"] == "просрочено" and строки[0]["срок"].startswith("было ")
    assert "Redmine #101" in строки[0]["источник"] and строки[0]["кто"] == "Пётр Менеджеров"
    без_срока = next(с for с in строки if с["что"] == "Без срока")
    assert без_срока["срок"] == "—" and без_срока["кто"] == "—"
    числа = {ч["подпись"]: ч for ч in п["данные"]["полоса"]["числа"]}
    assert числа["просрочено в трекере"]["значение"] == "1"
    assert числа["просрочено в трекере"]["тон"] == "критично"
    assert числа["поручений в работе"]["значение"] == "3"
    assert "rek-2026" in журнал[0] and "issues.json" in журнал[0]


def test_график_и_портфель_из_openproject(monkeypatch):
    from server import dept_screen
    _семья(monkeypatch, "feeds-graph", {"openproject": {"проект": "prj-2451"}})
    _системы(monkeypatch, redmine=None,
             openproject=_карточка("openproject", "http://op", "OPENPROJECT_TOKEN"), mailpit=None)
    журнал: list = []
    _клиент(monkeypatch, {"prj-2451/work_packages": ОТВЕТ_КАРТА,   # график: проект отдела
                          "/api/v3/work_packages": ОТВЕТ_ПАКЕТЫ,   # портфель: все пакеты
                          "/api/v3/projects?": ОТВЕТ_ПРОЕКТЫ}, журнал)
    monkeypatch.setenv("OPENPROJECT_TOKEN", "ключ-карты")

    п = _экран(dept_screen, "feeds-graph")
    гр = п["данные"]["график"]
    # вехи-типа две, просроченная сверху; Task с датой — не веха
    assert [в["имя"] for в in гр["вехи"]] == ["Пусконаладка", "Монтаж линии"]
    assert гр["вехи"][0]["тон"] == "внимание"
    assert all(в["прогноз"] == "—" and в["резерв"] == "—" for в in гр["вехи"])
    assert "prj-2451" in гр["заголовок"] and "расчёт пути" in гр["примечание"]
    assert "график" not in п["не_подключено"]

    пф = п["данные"]["портфель"]
    assert [к["имя"] for к in пф["проекты"]] == ["Реконструкция цеха"]
    assert "задач 2" in пф["проекты"][0]["факты"] and "вех 1" in пф["проекты"][0]["факты"]
    assert "портфель" not in п["не_подключено"]


def test_почта_дайджест_отдела(monkeypatch):
    from server import dept_screen
    _семья(monkeypatch, "feeds-mail", {"почта": {"ящик": "pm@demo.local"}})
    _системы(monkeypatch, redmine=None, openproject=None, mailpit=_карточка("mailpit", "http://mp", ""))
    журнал: list = []
    _клиент(monkeypatch, {"/messages": ОТВЕТ_ПОЧТА}, журнал)

    п = _экран(dept_screen, "feeds-mail")
    утро = п["данные"]["утро"]
    assert "сегодня ·" in утро["заголовок"] and утро["события"] == []
    дг = утро["дайджест"]
    assert дг["писем"] == "1" and "Даты монтажа" in дг["текст"]   # чужое письмо не считается
    assert дг["задач"] == "—" and "календарь не подключён" in дг["текст"]
    assert "сегодня" not in п["не_подключено"]
    assert "график" in п["не_подключено"]      # график не настроен — честный пропуск


def test_abac_и_ключ_проверяются_до_сети(monkeypatch):
    from server import dept_screen, dept_feeds
    _семья(monkeypatch, "feeds-abac", {"redmine": {"проект": "rek-2026"}})
    _системы(monkeypatch, redmine=_карточка(scope=["finance"]), openproject=None, mailpit=None)
    журнал: list = []
    _клиент(monkeypatch, {"issues.json": ОТВЕТ_РЕДМАЙН}, журнал)
    monkeypatch.setenv("REDMINE_API_KEY", "ключ-трекера")

    п = _экран(dept_screen, "feeds-abac")
    assert журнал == [], "отдел вне scope ходил в сеть"
    assert "вне области" in п["не_подключено"]["поручения"]

    monkeypatch.delenv("REDMINE_API_KEY")
    _системы(monkeypatch, redmine=_карточка(), openproject=None, mailpit=None)
    ленты = asyncio.run(dept_feeds.ленты("feeds-abac-ключ", {"redmine": {"проект": "x"}}))
    assert "нет ключа" in ленты["трекер"]["причина"]
    assert журнал == []

    _клиент(monkeypatch, {"issues.json": httpx.ConnectError("нет связи")}, журнал)
    monkeypatch.setenv("REDMINE_API_KEY", "ключ-трекера")
    dept_feeds.сброс_кэша()
    ленты = asyncio.run(dept_feeds.ленты("feeds-abac-ключ", {"redmine": {"проект": "x"}}))
    assert "недоступен" in ленты["трекер"]["причина"] and len(журнал) == 1


def test_отказ_ленты_виден_на_экране(monkeypatch):
    from server import dept_screen
    _семья(monkeypatch, "feeds-fail", {"redmine": {"проект": "rek-2026"}})
    _системы(monkeypatch, redmine=_карточка(), openproject=None, mailpit=None)
    журнал: list = []
    _клиент(monkeypatch, {"issues.json": httpx.ConnectError("трекер лежит")}, журнал)
    monkeypatch.setenv("REDMINE_API_KEY", "ключ")

    п = _экран(dept_screen, "feeds-fail")
    assert "трекер молчит" in п["данные"]["поручения"]["заголовок"]
    assert "недоступен" in п["не_подключено"]["поручения"]
    assert п["данные"]["поручения"]["строки"] == []        # локальные задачи нетронуты
    assert "просрочено в трекере" not in {ч["подпись"] for ч in п["данные"]["полоса"]["числа"]}


def test_ключ_из_менеджера_секретов(monkeypatch):
    """Прод: ключей в env webapi нет — они в KV `abop/connectors` (тот же путь, что у
    коннектор-воркера). Лестница: env сильнее (локальная отладка), нет нигде — слова."""
    from server import dept_feeds
    _системы(monkeypatch, redmine=_карточка(), openproject=None, mailpit=None)
    monkeypatch.setenv("ABOP_SECRETS_BACKEND", "vault")
    monkeypatch.setattr(dept_feeds, "_менеджер_секретов",
                        lambda имя: {"REDMINE_API_KEY": "из-менеджера"}.get(имя, ""))
    журнал: list = []
    _клиент(monkeypatch, {"issues.json": ОТВЕТ_РЕДМАЙН}, журнал)

    ленты = asyncio.run(dept_feeds.ленты("feeds-vault", {"redmine": {"проект": "rek-2026"}}))
    assert "строки" in ленты["трекер"] and журнал, "ключ из менеджера не подхватился"

    monkeypatch.setattr(dept_feeds, "_менеджер_секретов", lambda имя: "")
    dept_feeds.сброс_кэша()
    ленты = asyncio.run(dept_feeds.ленты("feeds-vault", {"redmine": {"проект": "rek-2026"}}))
    assert "нет ключа" in ленты["трекер"]["причина"]


def test_кэш_не_долбит_сервис(monkeypatch):
    from server import dept_screen, dept_feeds
    _семья(monkeypatch, "feeds-cache", {"redmine": {"проект": "rek-2026"}})
    _системы(monkeypatch, redmine=_карточка(), openproject=None, mailpit=None)
    журнал: list = []
    _клиент(monkeypatch, {"issues.json": ОТВЕТ_РЕДМАЙН}, журнал)
    monkeypatch.setenv("REDMINE_API_KEY", "ключ-трекера")

    _экран(dept_screen, "feeds-cache")
    _экран(dept_screen, "feeds-cache")
    assert len([u for u in журнал if "issues.json" in u]) == 1, "второй рефреш снова ходил в трекер"
    dept_feeds.сброс_кэша()
    _экран(dept_screen, "feeds-cache")
    assert len([u for u in журнал if "issues.json" in u]) == 2


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        yield c


def test_workspace_сохраняет_коннекторы(client, monkeypatch):
    from server import families_store
    asyncio.run(families_store.save("feeds-ws", {"title": "ленты"}))
    тела = {"профиль": {"раскладка": "менеджмент",
                        "коннекторы": {"redmine": {"проект": "rek-2026"},
                                       "почта": {"ящик": "pm@demo.local"}}}}
    r = client.put("/api/families/feeds-ws/workspace", json=тела)
    assert r.status_code == 200, r.text
    assert r.json()["профиль"]["коннекторы"] == тела["профиль"]["коннекторы"]

    # мусор не теряется молча, а отторгается: неизвестная система, лишнее поле, не объект
    monkeypatch.setattr("server.routes.families.families_store", _FakeFam())
    for мусор in ({"коннекторы": {"yougile": {"проект": "x"}}},
                  {"коннекторы": {"redmine": {"срок": "x"}}},
                  {"коннекторы": {"redmine": "rek"}},
                  {"коннекторы": 5},
                  {"раскладка": "менеджмент", "коннекторы": {"почта": {}}}):
        r = client.put("/api/families/feeds-ws2/workspace", json={"профиль": мусор})
        assert r.status_code == 422, (мусор, r.text)


class _FakeFam:
    """PUT с валидным профилем не пишет в настоящую families_store."""

    async def get(self, fid):
        return {"id": fid, "title": fid}

    async def save(self, fid, spec, editor="dev", builtin=False):
        return spec

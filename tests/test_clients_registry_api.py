# -*- coding: utf-8 -*-
"""Заведение клиента из интерфейса: что обязано отказать, и чего нельзя отдавать наружу.

У аутсорсера сотни обслуживаемых компаний, и подключение клиента должно быть строкой данных, а не
работой с доступом к серверу. Карточка это уже умела, но заводилась только засевом по SSH.

Два правила здесь взяты из провалов 09.11.2026, а не из вкусовщины:

1. **Организация выбирается из базы, а не набирается.** Прогон делит данные по этому полю; имя,
   набранное руками, разойдётся с данными на один символ, и расчёт даст ноль документов — молча.
   Именно так и вышло, когда я заводил второго клиента вручную.
2. **Пароль не возвращается наружу никогда.** Он уходит в файл-секрет установки, а в карточке
   живёт только путь. Переменная среды не годится: её читают при старте процесса, и заведение
   клиента требовало бы пересоздания контейнера.
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

from cli import ape  # noqa: E402
from server import audit_store  # noqa: E402
from server.deps import user  # noqa: E402
from server.routes import clients as модуль  # noqa: E402

ИСХОДНИК = io.open(КОРЕНЬ / "server" / "routes" / "clients.py", encoding="utf-8").read()

БАЗА = "https://app.example/a/sbp/777001"
ОРГ = "ООО Ромашка"


@pytest.fixture()
def стенд(tmp_path, monkeypatch):
    """Приложение только с роутером клиентов, пустой реестр и подставная 1С.

    Проверка связи подменяется целиком: наружу ходить тесту нельзя, а предмет проверки здесь —
    поведение ручки, а не коннектор (у него свои тесты).
    """
    источник = tmp_path / "клиенты.json"
    рецепт = {"recipe": "reestr_klientov", "entity": "клиент",
              "source": {"kind": "json", "path": str(источник), "root": "items"},
              "map": {}, "emit": {"schema": "клиент"}}
    monkeypatch.setattr(ape, "data_recipes", lambda *a, **k: ["reestr_klientov"])
    monkeypatch.setattr(ape, "data_load_recipe", lambda имя: dict(рецепт))
    monkeypatch.setattr(ape, "CFG_DIR", str(tmp_path))
    прогоны = []
    monkeypatch.setattr(ape, "data_run",
                        lambda имя, reset=False, пар=None: (прогоны.append(имя),
                                                            ("клиент", 1, 0, 0))[1])

    def реестр(только_активные=True):
        if not источник.is_file():
            return []
        строки = json.loads(источник.read_text(encoding="utf-8")).get("items") or []
        if только_активные:
            строки = [к for к in строки if str(к.get("состояние") or "активен") != "выключен"]
        return строки

    monkeypatch.setattr(ape, "клиенты", реестр)
    monkeypatch.setattr(ape, "карточка_клиента",
                        lambda ид: next((к for к in реестр(False)
                                         if str(к.get("id")) == str(ид)), {}))
    monkeypatch.setattr(ape, "наборы_прогона", lambda: {
        "база": {"проверки": [1, 2, 3]},
        "рознь": {"схема": "розничная", "проверки": [1, 2]}})
    monkeypatch.setattr(ape, "проверить_доступ_1с", lambda адрес, пароль, логин="odata.user": (
        {"ок": True, "организации": [{"название": ОРГ, "инн": "7700000001"}],
         "объём": {"контрагентов": 12}, "система": ape.система_базы(адрес)}
        if пароль == "верный" else {"ок": False, "почему": "пароль служебного пользователя не принят (HTTP 401)"}))

    async def записать(*a, **k):
        return None

    monkeypatch.setattr(audit_store, "record", записать)

    app = FastAPI()
    app.include_router(модуль.router)
    app.dependency_overrides[user] = lambda: {
        "sub": "u1", "name": "дима", "level": "admin", "department": "*", "roles": ["admin"]}
    return TestClient(app), источник, прогоны


def test_пустой_реестр_говорит_словами(стенд):
    кли, _, _ = стенд
    о = кли.get("/api/clients").json()
    assert о["clients"] == []
    assert "ни одного клиента" in о["контроль"]["почему_пусто"]
    # Схемы учёта приходят из наборов правил, а не списком в коде.
    схемы = {с["схема"]: с for с in о["схемы"]}
    assert "" in схемы and схемы[""]["правил"] == 3, о["схемы"]
    assert схемы["розничная"]["правил"] == 2


def test_без_проверки_связи_клиент_не_заводится(стенд):
    """Карточка с неверным паролем хуже отсутствующей: прогон упадёт позже и далеко от человека."""
    кли, источник, _ = стенд
    о = кли.post("/api/clients", json={"адрес": БАЗА, "пароль": "неверный", "организация": ОРГ})
    assert о.status_code == 400
    assert "не принят" in о.json()["detail"]
    assert not источник.is_file(), "карточка записана, хотя связи нет"


def test_организация_принимается_только_из_базы(стенд):
    """Опечатка в названии даёт ноль документов в расчёте — молча. Поэтому отказ."""
    кли, _, _ = стенд
    о = кли.post("/api/clients", json={"адрес": БАЗА, "пароль": "верный",
                                       "организация": "ООО Ромашкa"})  # латинская «a»
    assert о.status_code == 422
    assert "в этой базе нет" in о.json()["detail"]


def test_схема_учёта_только_объявленная(стенд):
    кли, _, _ = стенд
    о = кли.post("/api/clients", json={"адрес": БАЗА, "пароль": "верный", "организация": ОРГ,
                                       "схема_учёта": "оптовая"})
    assert о.status_code == 422
    assert "не объявлена" in о.json()["detail"]


def test_клиент_заводится_и_пароль_не_выходит_наружу(стенд):
    кли, источник, прогоны = стенд
    о = кли.post("/api/clients", json={"адрес": БАЗА, "пароль": "верный", "организация": ОРГ,
                                       "период_с": "2026-01-01", "период_по": "2026-11-09",
                                       "схема_учёта": "розничная"})
    assert о.status_code == 200, о.text
    тело = о.json()
    assert "верный" not in json.dumps(тело, ensure_ascii=False), "пароль вернулся наружу"
    карточка = тело["client"]
    assert карточка["организация"] == ОРГ
    assert карточка["система"] == ape.система_базы(БАЗА)
    assert карточка["секрет"] == "файл"
    assert "секрет_файл" not in карточка, "путь к секрету наружу не отдаём"
    # Карточка попала в ИСТОЧНИК реестра, и её опубликовал обычный прогон рецепта.
    строки = json.loads(источник.read_text(encoding="utf-8"))["items"]
    assert len(строки) == 1 and строки[0]["организация"] == ОРГ
    assert прогоны == ["reestr_klientov"], "реестр опубликован не рецептом"
    # Секрет лежит файлом, и в карточке только путь.
    assert строки[0]["секрет_файл"] and Path(строки[0]["секрет_файл"]).is_file()
    assert io.open(строки[0]["секрет_файл"], encoding="utf-8").read() == "верный"
    assert "пароль" not in строки[0]


def test_список_не_отдаёт_указатель_на_секрет(стенд):
    кли, _, _ = стенд
    кли.post("/api/clients", json={"адрес": БАЗА, "пароль": "верный", "организация": ОРГ})
    о = кли.get("/api/clients").json()["clients"][0]
    assert о["секрет"] == "файл"
    for поле in ("секрет_файл", "секрет_env", "пароль"):
        assert поле not in о, поле


def test_инн_приходит_из_базы_а_не_спрашивается_у_человека(стенд):
    """Карточка v9 показывает «ИНН 77…» — источник тот же, что у организации: сама база."""
    кли, _, _ = стенд
    кли.post("/api/clients", json={"адрес": БАЗА, "пароль": "верный", "организация": ОРГ})
    о = кли.get("/api/clients").json()["clients"][0]
    assert о["инн"] == "7700000001"


def test_карточка_показывает_время_последней_перечитки(стенд, monkeypatch):
    """«вычитка 10:42» на карточке — из журнала аудита (client.refresh), а не догадка."""
    кли, источник, _ = стенд
    кли.post("/api/clients", json={"адрес": БАЗА, "пароль": "верный", "организация": ОРГ})
    ид = json.loads(источник.read_text(encoding="utf-8"))["items"][0]["id"]

    async def события(limit=100):
        # журнал хранит свежие сверху: вторая перечитка — первая в списке
        return [{"id": 2, "ts": "2026-12-09T14:55:29", "action": "client.refresh", "target": ид,
                 "detail": {}, "severity": "info"},
                {"id": 1, "ts": "2026-12-08T10:42:00", "action": "client.refresh", "target": ид,
                 "detail": {}, "severity": "info"}]

    monkeypatch.setattr(audit_store, "list_events", события)
    карточка = кли.get("/api/clients?все=1").json()["clients"][0]
    assert карточка["обновлён_с"] == "2026-12-09T14:55:29", "показано не последнее событие"


def test_выключен_с_берёт_последнее_выключение(стенд, monkeypatch):
    """Клиента выключали дважды: на карточке — время последнего выключения, а не первого."""
    кли, источник, _ = стенд
    кли.post("/api/clients", json={"адрес": БАЗА, "пароль": "верный", "организация": ОРГ})
    ид = json.loads(источник.read_text(encoding="utf-8"))["items"][0]["id"]

    async def события(limit=100):
        return [{"id": 3, "ts": "2026-12-09T09:00:00", "action": "client.state", "target": ид,
                 "detail": {"состояние": "выключен"}, "severity": "info"},
                {"id": 2, "ts": "2026-12-07T08:00:00", "action": "client.state", "target": ид,
                 "detail": {"состояние": "выключен"}, "severity": "info"},
                {"id": 1, "ts": "2026-12-06T07:00:00", "action": "client.state", "target": ид,
                 "detail": {"состояние": "активен"}, "severity": "info"}]

    monkeypatch.setattr(audit_store, "list_events", события)
    карточка = кли.get("/api/clients?все=1").json()["clients"][0]
    assert карточка["выключен_с"] == "2026-12-09T09:00:00"


def test_правка_карточки_без_пароля_не_требует_его_заново(стенд, monkeypatch):
    """Карточку правят чаще, чем меняют пароль. Пересылать секрет ради смены периода — лишний
    повод его потерять."""
    кли, источник, _ = стенд
    кли.post("/api/clients", json={"адрес": БАЗА, "пароль": "верный", "организация": ОРГ})
    ид = json.loads(источник.read_text(encoding="utf-8"))["items"][0]["id"]
    о = кли.post("/api/clients", json={"id": ид, "адрес": БАЗА, "организация": ОРГ,
                                       "период_по": "2026-12-31"})
    assert о.status_code == 200, о.text
    assert о.json()["client"]["период_по"] == "2026-12-31"


def test_выключение_вместо_удаления(стенд):
    """Прогоны и находки — история клиента: удалять её вместе с карточкой нельзя."""
    кли, источник, _ = стенд
    кли.post("/api/clients", json={"адрес": БАЗА, "пароль": "верный", "организация": ОРГ})
    ид = json.loads(источник.read_text(encoding="utf-8"))["items"][0]["id"]
    assert кли.post("/api/clients/%s/state" % ид, json={"состояние": "никак"}).status_code == 422
    о = кли.post("/api/clients/%s/state" % ид, json={"состояние": "выключен"})
    assert о.status_code == 200 and о.json()["client"]["состояние"] == "выключен"
    assert кли.get("/api/clients").json()["clients"] == [], "выключенный остался в активных"
    assert len(кли.get("/api/clients?все=1").json()["clients"]) == 1
    # Запись никуда не делась — она в источнике реестра.
    assert len(json.loads(источник.read_text(encoding="utf-8"))["items"]) == 1


def test_в_коде_ручек_нет_имени_рецепта_и_пути_файла(стенд):
    """Код знает СУЩНОСТЬ, а какой рецепт её приносит и из какого файла — данные. Иначе
    переименование рецепта у заказчика ломало бы заведение клиента."""
    assert "klienty_reestr" not in ИСХОДНИК
    assert "клиенты.json" not in ИСХОДНИК
    assert "рецепт_реестра_клиентов" in ИСХОДНИК


def test_мутации_закрыты_от_аналитика(стенд):
    """Заведение клиента — не чтение: analyst не должен уметь подключить чужую базу."""
    for имя in ("client_save", "client_probe", "client_refresh", "client_state"):
        место = ИСХОДНИК.index("async def " + имя)
        тело = ИСХОДНИК[место:место + 700]
        assert 'require_level(u, "manager")' in тело, имя

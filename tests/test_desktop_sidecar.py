# -*- coding: utf-8 -*-
"""Тесты сайдкара десктопа (CI): честная деградация при недоступном ABOP.

Локальный сайдкар обязан оставаться живым, когда сервер недоступен, и честно сообщать об этом:
приложение работает (история чата, настройки), а запуск агентов — нет. Клиент рисует это индикатором
в шапке, а не пустыми панелями.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

DESKTOP = pathlib.Path(__file__).resolve().parents[1] / "desktop"
sys.path.insert(0, str(DESKTOP))


@pytest.fixture()
def sidecar():
    sc = pytest.importorskip("sidecar.app", reason="сайдкар десктопа недоступен")
    from sidecar import abop_client, auth
    orig, orig_token = abop_client.health, auth.token
    # Вход в ABOP тесту не нужен, а настоящий `auth.token()` при просроченном токене уходит в сеть за
    # обновлением: на машине разработчика, где десктопом пользовались, каждый запрос тогда занимает
    # секунды — и проверка кэша пинга начинает зависеть от сети, а не от кэша.
    auth.token = lambda: None
    yield sc, abop_client
    abop_client.health, auth.token = orig, orig_token
    sc._ABOP_PING.update({"at": 0.0, "ok": False, "error": ""})


def test_health_reports_abop_outage_honestly(sidecar):
    sc, abop_client = sidecar
    from fastapi.testclient import TestClient

    def boom():
        raise abop_client.AbopError(0, "ConnectionRefused: сервер недоступен")

    abop_client.health = boom
    sc._ABOP_PING.update({"at": 0.0})
    c = TestClient(sc.app)
    h = c.get("/api/health").json()
    assert h["ok"] is True                      # приложение живо — локальные функции доступны
    assert h["abop"] is False and h["abop_error"]   # но сервер недоступен, и причина названа
    assert h["abop_url"]                        # UI показывает, куда именно нет связи

    abop_client.health = lambda: {"ok": True}
    sc._ABOP_PING.update({"at": 0.0})           # TTL кэша истёк
    h2 = c.get("/api/health").json()
    assert h2["abop"] is True and not h2["abop_error"]


def test_health_caches_ping(sidecar):
    """Пинг сервера кэшируется: UI опрашивает состояние часто, сервер не должен получать шквал запросов."""
    sc, abop_client = sidecar
    from fastapi.testclient import TestClient

    calls = {"n": 0}

    def counted():
        calls["n"] += 1
        return {"ok": True}

    abop_client.health = counted
    sc._ABOP_PING.update({"at": 0.0})
    c = TestClient(sc.app)
    for _ in range(5):
        assert c.get("/api/health").json()["abop"] is True
    assert calls["n"] == 1, "пять опросов состояния — один запрос к серверу"

    # Истёк TTL — спрашиваем заново: кэш обязан протухать, иначе UI не заметит, что связь вернулась.
    sc._ABOP_PING.update({"at": 0.0})
    assert c.get("/api/health").json()["abop"] is True
    assert calls["n"] == 2


def test_sidecar_proxies_departments_endpoints(sidecar):
    """Шаг 3 «Отделов»: карточка отдела (ИКА + аудит назначения) и срез «Решений» по отделу
    проходят через сайдкар тем же тонким прокси. Панель чисел не считает — только показывает."""
    sc, abop_client = sidecar
    from fastapi.testclient import TestClient

    sent = {}

    def _ика(fid, дней=30):
        sent["ika"] = (fid, дней)
        return {"семья": fid, "ика": 74.4}

    def _аудит():
        sent["audit"] = True
        return {"строки": [{"id": "x.v1", "family": "audit", "серьёзность": "crit"}]}

    def _находки(project="", process="", organisation="", отдел="", состояние="найдено"):
        sent["findings"] = отдел
        sent["состояние"] = состояние   # 1.0.44: список принятых для петли доведения
        return {"findings": [], "сводка": {"всего": 0}}

    abop_client.family_ika = _ика
    abop_client.assignment_audit = _аудит
    abop_client.findings_open = _находки

    # Модули монтируются на startup-событии: без контекст-менеджера ручки модулей отсутствуют.
    with TestClient(sc.app) as c:
        р1 = c.get("/api/modules/agents/families/ika?family=finance&дней=30").json()
        assert р1["ика"] == 74.4 and sent["ika"] == ("finance", 30)
        р2 = c.get("/api/modules/agents/assignment-audit").json()
        assert р2["строки"][0]["серьёзность"] == "crit"
        р3 = c.get("/api/modules/decisions/findings?отдел=finance").json()
        assert sent["findings"] == "finance"
        assert "findings" in р3


def test_sidecar_findings_canon_and_mark(sidecar):
    """Волна «делай что осталось»: модуль «Находки» отдаёт нормы канона (список + норма
    целиком) и принимает разметку пакетом → decide-batch реестра. Ошибка сервера приходит
    данными с его статусом (403/404), а не молчанием."""
    sc, abop_client = sidecar
    from fastapi.testclient import TestClient

    sent = {}

    def _нормы():
        return {"нормы": [{"ключ": "1[01][001]", "title": "ФСБУ 4/2023", "version": 13,
                           "fetched_at": "2026-12-14T09:32:00", "ревизий": 2}]}

    def _норма(key):
        sent["норма"] = key
        return {"ключ": key, "title": "ФСБУ 4/2023", "version": 13, "текст": "срез",
                "ревизии": [{"version": 13}, {"version": 12}], "дифф": "- п.1 + п.2"}

    def _разметка(ids, состояние="", почему="", до=""):
        sent["mark"] = (ids, состояние, почему, до)
        return {"обновлено": len(ids), "пропущено": 0}

    def _нет_права():
        raise abop_client.AbopError(403, "нужен уровень менеджера")

    abop_client.canon_list = _нормы
    abop_client.canon_get = _норма
    abop_client.findings_decide_batch = _разметка

    with TestClient(sc.app) as c:
        список = c.get("/api/modules/findings/canon").json()
        assert список["ok"] is True and список["нормы"][0]["ключ"] == "1[01][001]"
        норма = c.get("/api/modules/findings/canon/1%5B01%5D%5B001%5D").json()
        assert sent["норма"] == "1[01][001]" and норма["дифф"] == "- п.1 + п.2"
        р = c.post("/api/modules/findings/mark", json={"ids": ["f1", "f2"],
                     "состояние": "подтверждено", "почему": "сверено", "до": ""}).json()
        assert р["ok"] is True and р["обновлено"] == 2
        assert sent["mark"] == (["f1", "f2"], "подтверждено", "сверено", "")

        # 403 сервера — данными с его статусом: UI скажет «нет права», а не «пусто»
        abop_client.canon_list = _нет_права
        отказ = c.get("/api/modules/findings/canon")
        assert отказ.status_code == 403 and отказ.json()["ok"] is False

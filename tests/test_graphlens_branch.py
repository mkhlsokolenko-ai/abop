# -*- coding: utf-8 -*-
"""Д2 GraphLens: условие на холсте — исполняемая развилка, а не разметка.

Граф с условием на ребре превращается в цепочку с предикатами шагов (`when` в
server/pipeline_graph.py): один и тот же граф даёт разные выборки шагов — задача с находками
идёт в обе ветви, задача без — только в обязательную. Состояние задания возвращается на холст:
статусы, причины пропуска, короткие значения.
"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

import pytest

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ / "desktop"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from sidecar import abop_client, config  # noqa: E402
from sidecar.modules.graphlens import module as gl  # noqa: E402


@pytest.fixture()
def api(tmp_path, monkeypatch):
    """Модуль на отдельной базе и с подменённым шлюзом ABOP: сетевых вызовов в тесте нет."""
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "graphlens.db")
    from sidecar import db as sc_db
    sc_db.init()
    calls: list[dict] = []

    def _req(method, path, body=None, timeout=120):
        calls.append({"method": method, "path": path, "body": body})
        if path == "/api/pipelines":
            return {"id": "pl_test"}
        if path.endswith("/run?async=1"):
            return {"job_id": "j_test", "status": "queued"}
        raise AssertionError("неожиданный запрос к ABOP: " + str(path))

    fake = SimpleNamespace(_req=_req, run_job=lambda jid: {}, run_async=lambda **kw: pytest.fail("прямой прогон тут не ждётся"),
                           AbopError=abop_client.AbopError)
    monkeypatch.setattr(gl, "abop", fake)
    app = FastAPI()
    app.include_router(gl.router, prefix="/api/modules/graphlens")
    yield TestClient(app), fake, calls


def _граф(c, nodes, edges):
    r = c.post("/api/modules/graphlens/graphs", json={"name": "Тест", "nodes": nodes, "edges": edges})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_условие_ребра_становится_when_шага(api):
    c, _, calls = api
    nodes = [{"id": 1, "kind": "agent", "label": "Первый", "agent_id": "ag1"},
             {"id": 2, "kind": "agent", "label": "Ветка А", "agent_id": "ag2"},
             {"id": 3, "kind": "agent", "label": "Ветка Б", "agent_id": "ag3"}]
    edges = [[1, 2], [1, 3, {"has": "находки"}]]
    gid = _граф(c, nodes, edges)
    r = c.post("/api/modules/graphlens/run", json={"id": gid, "task": "сверка"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] and body["kind"] == "pipeline"
    steps = next(x["body"]["steps"] for x in calls if x["path"] == "/api/pipelines")
    by_id = {s["id"]: s for s in steps}
    assert by_id["n1"]["agent_id"] == "ag1" and not by_id["n1"].get("after")
    assert by_id["n2"]["after"] == ["n1"] and not by_id["n2"].get("when"), "обязательная ветвь не обязана иметь условие"
    assert by_id["n3"]["after"] == ["n1"]
    # путь условия ОТНОСИТЕЛЬНЫЙ на холсте становится абсолютным от шага-источника
    assert by_id["n3"]["when"] == {"has": "n1.находки"}
    assert body["map"] == {"1": "n1", "2": "n2", "3": "n3"}, "карта узел→шаг не вернулась на холст"


def test_условие_через_декоративный_узел_читает_агента_выше(api):
    """Условие, поставленное за узлом «условие», читает результат агента ВЫШЕ по потоку —
    иначе декоративный источник давал бы пустоту, и ветвь гасла всегда."""
    c, _, calls = api
    nodes = [{"id": 1, "kind": "agent", "label": "Первый", "agent_id": "ag1"},
             {"id": 4, "kind": "cond", "label": "условие"},
             {"id": 2, "kind": "agent", "label": "Ветка", "agent_id": "ag2"}]
    edges = [[1, 4], [4, 2, {"eq": {"path": "вердикт.успеваем", "value": "нет"}}]]
    gid = _граф(c, nodes, edges)
    r = c.post("/api/modules/graphlens/run", json={"id": gid, "task": "сверка"})
    assert r.status_code == 200, r.text
    steps = next(x["body"]["steps"] for x in calls if x["path"] == "/api/pipelines")
    by_id = {s["id"]: s for s in steps}
    assert by_id["n2"]["when"] == {"eq": {"path": "n1.вердикт.успеваем", "value": "нет"}}


def test_один_граф_две_выборки(api):
    """Приёмка Д2: один граф — две выборки. Один и тот же граф при разных прогонах даёт
    разные наборы шагов, и оба состояния честно возвращаются на холст."""
    c, fake, _ = api
    gid = _граф(c, [{"id": 1, "kind": "agent", "label": "Первый", "agent_id": "ag1"},
                    {"id": 2, "kind": "agent", "label": "Ветка Б", "agent_id": "ag2"}],
                [[1, 2, {"has": "находки"}]])
    c.post("/api/modules/graphlens/run", json={"id": gid, "task": "без находок"})
    # первый прогон: условие не выполнено — ветвь пропущена с причиной
    fake.run_job = lambda jid: {"status": "done", "kind": "pipeline", "steps": [
        {"id": "n1", "agent_id": "ag1", "run_id": "r1", "data": {"находки": []}},
        {"id": "n2", "agent_id": "ag2", "skipped": True, "reason": "условие не выполнено: «n1.находки» пусто"}]}
    r1 = c.get("/api/modules/graphlens/job/j_test").json()
    s1 = {s["step"]: s for s in r1["steps"]}
    assert s1["n1"]["статус"] == "готово" and s1["n1"]["значения"] == {"находки": "пусто"}
    assert s1["n2"]["статус"] == "пропущен" and "пусто" in s1["n2"]["причина"]
    # второй прогон того же графа: находки есть — обе ветви исполнились
    fake.run_job = lambda jid: {"status": "done", "kind": "pipeline", "steps": [
        {"id": "n1", "agent_id": "ag1", "run_id": "r2", "data": {"находки": [1, 2, 3]}},
        {"id": "n2", "agent_id": "ag2", "agent_name": "Ветка Б", "run_id": "r3", "data": {"сведено": [1, 2]}}]}
    r2 = c.get("/api/modules/graphlens/job/j_test").json()
    s2 = {s["step"]: s for s in r2["steps"]}
    assert s2["n1"]["статус"] == "готово" and s2["n1"]["значения"] == {"находки": "3 шт."}
    assert s2["n2"]["статус"] == "готово" and s2["n2"]["прогон"] == "r3"
    assert r1["status"] == r2["status"] == "done", "один граф, а выборки шагов разные"


def test_шаги_ошибки_и_слияния_называются_словами(api):
    """Ошибка ветви и узел слияния приходят на холст словами, а не внутренним форматом."""
    c, fake, _ = api
    fake.run_job = lambda jid: {"status": "done", "kind": "pipeline", "steps": [
        {"id": "n1", "agent_id": "ag1", "error": "агент не отвечает", "skipped": True},
        {"id": "n2", "join": True, "policy": "all", "note": "сведены ветви: n1"}]}
    r = c.get("/api/modules/graphlens/job/j_test").json()
    s = {x["step"]: x for x in r["steps"]}
    assert s["n1"]["статус"] == "ошибка" and "не отвечает" in s["n1"]["причина"]
    assert s["n2"]["статус"] == "готово" and s["n2"]["слияние"] == "сведены ветви: n1"


def test_проверка_ловит_сломанные_условия(api):
    c, _, _ = api
    nodes = [{"id": 1, "kind": "agent", "label": "Первый", "agent_id": "ag1"},
             {"id": 2, "kind": "agent", "label": "Ветка", "agent_id": "ag2"},
             {"id": 3, "kind": "input", "label": "вход"},
             {"id": 4, "kind": "wait", "label": "ожидание"}]
    broken = [
        ([1, 2, {"неизвестное": 1}], "неизвестное условие"),
        ([1, 2, {"has": ""}], "не указано поле"),
        ([1, 2, {"eq": {"value": "да"}}], "поле и значение"),
        ([1, 2, {"min_count": {"path": "находки", "n": "много"}}], "должно быть числом"),
        ([1, 4, {"has": "находки"}], "декоративный узел"),
        ([3, 2, {"has": "находки"}], "читать нечего"),
    ]
    for edge, ждём in broken:
        r = c.post("/api/modules/graphlens/check", json={"name": "Т", "nodes": nodes, "edges": [edge]})
        assert r.status_code == 200, r.text
        assert not r.json()["ok"], f"сломанное условие {edge} прошло проверку"
        assert any(ждём in i for i in r.json()["issues"]), (edge, r.json()["issues"])
    # рабочее условие вопросов не задаёт и считается в ответе (без изолированных узлов проверки)
    r = c.post("/api/modules/graphlens/check", json={"name": "Т", "nodes": nodes[:2],
                                                     "edges": [[1, 2, {"has": "находки"}]]})
    assert r.json()["ok"] and r.json()["conditions"] == 1


def test_два_условия_одного_вида_в_один_шаг(api):
    """Сервер проверяет по одному ключу каждого вида: два «has» в один узел тихо потеряли бы
    одно из условий — проверка обязана отказать до запуска."""
    c, _, _ = api
    nodes = [{"id": 1, "kind": "agent", "label": "Первый", "agent_id": "ag1"},
             {"id": 2, "kind": "agent", "label": "Второй", "agent_id": "ag2"},
             {"id": 3, "kind": "agent", "label": "Третий", "agent_id": "ag3"}]
    r = c.post("/api/modules/graphlens/check", json={"name": "Т", "nodes": nodes,
                                                     "edges": [[1, 2, {"has": "находки"}],
                                                               [1, 2, {"has": "прочее"}]]})
    assert not r.json()["ok"]
    assert any("по два условия" in i for i in r.json()["issues"])


def test_условия_в_ответе_запуска_переживают_форматы_рёбер(api):
    """Ребро приходит и парой, и тройкой, и объектом — все три вида читаются одинаково."""
    c, _, calls = api
    nodes = [{"id": 1, "kind": "agent", "label": "Первый", "agent_id": "ag1"},
             {"id": 2, "kind": "agent", "label": "Ветка", "agent_id": "ag2"}]
    for edge in ([1, 2, {"has": "находки"}], {"a": 1, "b": 2, "when": {"has": "находки"}}):
        calls.clear()
        gid = _граф(c, nodes, [edge])
        r = c.post("/api/modules/graphlens/run", json={"id": gid, "task": "сверка"})
        assert r.status_code == 200, r.text
        steps = next(x["body"]["steps"] for x in calls if x["path"] == "/api/pipelines")
        assert steps[1]["when"] == {"has": "n1.находки"}, edge

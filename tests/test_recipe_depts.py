# -*- coding: utf-8 -*-
"""§5.2 рецепты×отделы: назначение рецепта отделам — сохранение и возврат.

Чипы «отделы ▾» на карточке рецепта (v9, экран «Данные») раньше не имели ручки: PUT не было,
назначение жило только в мокапе. Ручка меняет ТОЛЬКО depts — остальной рецепт не пересобирается
из формы, иначе правка назначений откатывала бы несохранённый черновик редактора.
"""
from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import os  # noqa: E402

for k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from server import web_api  # noqa: E402

CLIENT = TestClient(web_api.app)

SPEC = {"recipe": "dept_probe", "source": {"kind": "csv", "target": "tests/fixtures/audit1c_dump.json"},
        "entity": "doc1c", "map_rows": [{"field": "номер", "spec": "col:номер"}],
        "depts": ["audit", "finance"]}


def _создать():
    CLIENT.delete("/api/data/recipes/dept_probe")
    r = CLIENT.post("/api/data/recipes", json=SPEC)
    assert r.status_code == 200, r.text
    return r.json()


def test_depts_сохраняются_вместе_с_рецептом():
    r = _создать()
    assert r.get("depts") == ["audit", "finance"]


def test_карточки_отдают_depts():
    _создать()
    cards = CLIENT.get("/api/data/recipes").json()["recipes"]
    mine = [c for c in cards if c["id"] == "dept_probe"]
    assert mine and mine[0]["depts"] == ["audit", "finance"]


def test_назначение_меняет_только_depts():
    _создать()
    r = CLIENT.post("/api/data/recipes/dept_probe/depts", json={"depts": ["", "audit", "audit", "research"]})
    assert r.status_code == 200
    assert r.json()["depts"] == ["audit", "research"]  # пустые и дубли отфильтрованы
    full = CLIENT.get("/api/data/recipes/dept_probe").json()
    assert full["entity"] == "doc1c"  # остальной рецепт не тронут
    assert full["depts"] == ["audit", "research"]


def test_назначение_несуществующему_рецепту_404():
    r = CLIENT.post("/api/data/recipes/нет_такого/depts", json={"depts": ["audit"]})
    assert r.status_code == 404

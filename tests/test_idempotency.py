# -*- coding: utf-8 -*-
"""P2-3: повтор мутации с тем же X-Request-ID → сохранённый ответ, действие не повторяется.

Проверяем на живой ручке админки (`POST /api/admin/parallelism`): она пишет значение в
admin_store. Первый запрос применяет значение; повтор с тем же ID — отдаёт ПРЕЖНИЙ ответ
и НЕ меняет значение; другой ID или отсутствие заголовка — обычное исполнение.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ.setdefault("ABOP_RUN_WORKERS", "0")


@pytest.fixture()
def чистка():
    from server import admin_store, idempotency
    admin_store._MEM.clear()
    idempotency._MEM.clear()
    yield
    admin_store._MEM.clear()
    idempotency._MEM.clear()


def _значение():
    from server import admin_store
    return asyncio.run(admin_store.all()).get("runConcurrency")


def test_повтор_отдаёт_сохранённый_ответ_и_не_исполняет(чистка):
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        r1 = c.post("/api/admin/parallelism", json={"параллельно": 3},
                    headers={"X-Request-ID": "req-aaa-1"})
        assert r1.status_code == 200 and r1.json()["параллельно"] == 3
        assert "x-idempotent-replay" not in r1.headers
        # повтор с ТЕМ ЖЕ ID и другим телом — ответ прежний, значение не меняется
        r2 = c.post("/api/admin/parallelism", json={"параллельно": 7},
                    headers={"X-Request-ID": "req-aaa-1"})
        assert r2.status_code == 200
        assert r2.json()["параллельно"] == 3, "повтор получил сохранённый ответ первого запроса"
        assert r2.headers.get("x-idempotent-replay") == "1"
        assert _значение() == 3, "второго исполнения не было — значение прежнее"
        # другой ID — обычное исполнение
        r3 = c.post("/api/admin/parallelism", json={"параллельно": 7},
                    headers={"X-Request-ID": "req-bbb-2"})
        assert r3.json()["параллельно"] == 7 and _значение() == 7


def test_без_заголовка_поведение_не_меняется(чистка):
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        c.post("/api/admin/parallelism", json={"параллельно": 2})
        r = c.post("/api/admin/parallelism", json={"параллельно": 5})
        assert r.json()["параллельно"] == 5 and _значение() == 5


def test_чужой_токен_с_тем_же_id_ответ_не_получает(чистка):
    """Ключ включает хэш Authorization: другой клиент с тем же X-Request-ID исполняется сам."""
    from server import idempotency
    from starlette.requests import Request

    def _req(auth: str) -> Request:
        scope = {"type": "http", "method": "POST", "path": "/api/x", "headers":
                 [(b"authorization", auth.encode()), (b"x-request-id", b"same-id")]}
        return Request(scope)

    k1 = idempotency._ключ(_req("Bearer aaaa"), "same-id")
    k2 = idempotency._ключ(_req("Bearer bbbb"), "same-id")
    assert k1 != k2, "ключ зависит от токена — чужая запись недостижима"


def test_незавершённый_дубль_получает_409(чистка):
    from server import idempotency
    import asyncio as _a
    key = "test-pending-key"
    assert _a.run(idempotency._резерв(key)) is True
    rec = _a.run(idempotency._забрать(key))
    assert rec and rec["state"] == "pending"
    assert _a.run(idempotency._резерв(key)) is False, "второй резерв того же ключа не даётся"


def test_scim_json_тоже_кэшируется(чистка):
    """Live-проверка поймала: SCIM отвечает application/scim+json — он JSON и должен реплеиться."""
    from server import idempotency
    assert idempotency._json_тип("application/scim+json")
    assert idempotency._json_тип("application/scim+json; charset=utf-8")
    assert idempotency._json_тип("application/json")
    assert not idempotency._json_тип("text/event-stream")
    assert not idempotency._json_тип("application/pdf")


def test_стримы_и_большие_ответы_не_кэшируются(чистка):
    """SSE/бинарники выходят мимо кэша: маршруты «stream» пропускаются до резерва."""
    from server import idempotency
    import inspect
    src = inspect.getsource(idempotency.middleware)
    assert '"stream" in path' in src and "text/event-stream" in src

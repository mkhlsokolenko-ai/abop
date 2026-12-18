# -*- coding: utf-8 -*-
"""/openapi.json собирается целиком — схема это контракт для внешних агентов и тонкого клиента.

15–18.12 ручка падала PydanticUserError: возвращаемый тип, импортированный внутри самой функции
(`-> "StreamingResponse"` при `from __future__ import annotations`), не разрешался по глобалям
модуля и уезжал в response_model нерешённым ForwardRef. Здесь — вся схема и сторож на класс ошибки.
Подъём приложения — как в `test_smoke_api.py`: in-process, без Postgres и Keycloak."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ.setdefault("ABOP_RUN_WORKERS", "0")
os.environ["ABOP_DEV_AUTH"] = "1"


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        yield c


def test_openapi_builds(client):
    r = client.get("/openapi.json")
    assert r.status_code == 200
    assert "/api/health" in r.json()["paths"]


def test_return_type_is_resolved_on_every_route(client):
    from fastapi.routing import APIRoute
    for маршрут in client.app.routes:
        if isinstance(маршрут, APIRoute):
            assert "ForwardRef" not in repr(маршрут.response_model), маршрут.path

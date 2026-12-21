# -*- coding: utf-8 -*-
"""Верхний рейл: версия настоящая (из /api/health), а не мокапная «11.3.2».

Слово владельца 21.12: «поправь в верхнем рейле версии в десктопе и в тонком клиенте сейчас
не правда написана». В приложении версию отдаёт сайдкар (config.APP_VERSION от app.getVersion),
в тонком клиенте в вебе — платформа из desktop/package.json.
"""
import json
from pathlib import Path

from fastapi.testclient import TestClient

КОРЕНЬ = Path(__file__).resolve().parents[1]


def test_health_отдаёт_версию_десктопа():
    from server import web_api
    v = json.loads((КОРЕНЬ / "desktop" / "package.json").read_text("utf-8"))["version"]
    with TestClient(web_api.app) as c:
        r = c.get("/api/health")
    assert r.status_code == 200
    assert r.json().get("version") == v


def test_рейл_не_держит_мокапную_версию():
    boot = (КОРЕНЬ / "desktop" / "ui" / "core" / "boot113.js").read_text("utf-8")
    wire = (КОРЕНЬ / "desktop" / "ui" / "core" / "wire113.js").read_text("utf-8")
    assert "textContent='11.3.2'" not in boot
    assert "Desktop v11.3.2'" not in boot
    assert 'api("/api/health")' in wire and "setVer13" in wire


def test_образ_держит_версию_десктопа():
    df = (КОРЕНЬ / "Dockerfile.webapi").read_text("utf-8")
    assert "COPY desktop/package.json ./desktop/package.json" in df

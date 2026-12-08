# -*- coding: utf-8 -*-
"""P2-5: миграционный онбординг клиента — воспроизводимость без памяти оператора.

Инвентарь собирает ХЕЛПЕР из живого ABOP (реестр систем, отделы); redaction
обезличивает ИНН/СНИЛС/почты/телефоны ДО модели; суждения моделью сохраняются
версией к инвентарю. Тот же инвентарь — те же входные данные модели (детерминизм
redaction), оригиналы идентификаторов не покидают периметр.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import onboarding_store, redaction, web_api  # noqa: E402


@pytest.fixture(autouse=True)
def чисто():
    onboarding_store._MEM.clear()
    onboarding_store._MEM_J.clear()
    yield
    onboarding_store._MEM.clear()
    onboarding_store._MEM_J.clear()


# ── redaction: детерминизм и карта ──────────────────────────────────────────────────────────
def test_инн_почта_телефон_обезличены_карта_обратима():
    т = "Контрагент ИНН 7707083893, бухгалтер boss@firma.ru, тел +7 495 123 45 67"
    об, карта = redaction.обезличить(т)
    assert "7707083893" not in об and "boss@firma.ru" not in об and "+7 495 123 45 67" not in об
    assert "[ИНН-1]" in об and "[EMAIL-1]" in об and "[ТЕЛ-1]" in об
    assert карта["[ИНН-1]"] == "7707083893" and карта["[EMAIL-1]"] == "boss@firma.ru"
    # обратимость: по карте оператор восстановит оригинал у себя
    for пл, ориг in карта.items():
        об = об.replace(пл, ориг)
    assert об == т


def test_redaction_детерминирован():
    т = "ИНН 7707083893 и 7707083893 — один и тот же; СНИЛС 112-233-445 95 другой"
    об1, _ = redaction.обезличить(т)
    об2, _ = redaction.обезличить(т)
    assert об1 == об2, "миграция воспроизводима: тот же вход — тот же выход"
    assert об1.count("[ИНН-1]") == 2, "повтор значения — один плейсхолдер, не два"


def test_карта_не_идёт_в_модель():
    """Суждение гоняется по обезличенному тексту: в промпт карта не попадает."""
    перехвачено: list[str] = []

    async def _chat(messages, **kw):
        перехвачено.append(str(messages[0]["content"]))
        return {"text": '{"вертикали": [], "навыки": []}', "model": "test"}

    from server import clients as cl
    orig = cl.chat
    cl.chat = _chat
    try:
        итог = asyncio.run(onboarding_store.суждение({
            "id": "inv-1", "inventory": {"системы": [{"id": "s1", "заметка": "ИНН 7707083893"}]}}))
    finally:
        cl.chat = orig
    assert "7707083893" not in перехвачено[0], "оригинал не покинул периметр"
    assert "[ИНН-1]" in перехвачено[0]
    assert isinstance(итог["суждения"], dict) and "карта" not in итог


# ── хранилище: версии и хелпер ──────────────────────────────────────────────────────────────
def test_инвентарь_версиями_не_затирается():
    р1 = asyncio.run(onboarding_store.сохранить_инвентарь("Ромашка", {"системы": []}))
    р2 = asyncio.run(onboarding_store.сохранить_инвентарь("Ромашка", {"системы": [{"id": "s1"}]}))
    assert р1["version"] == 1 and р2["version"] == 2
    последний = asyncio.run(onboarding_store.последний("Ромашка"))
    assert последний["id"] == р2["id"] and последний["inventory"]["системы"][0]["id"] == "s1"
    старый = asyncio.run(onboarding_store.получить_инвентарь(р1["id"]))
    assert старый["inventory"]["системы"] == [], "история версий живёт"


def test_хелпер_тянет_из_живого_реестра():
    from server import systems_store, families_store
    systems_store._MEM["s1"] = {"id": "s1", "kind": "rest", "base_url": "http://x", "brokers": [],
                                "topics": [], "auth_ref": "", "tenant": "", "egress": "internal",
                                "note": "Redmine", "editor": "", "updated_at": None, "scope": [],
                                "role": "источник"}
    families_store._MEM["f1"] = {"id": "audit", "name": "Аудит"}
    try:
        инв = asyncio.run(onboarding_store.инвентаризовать())
    finally:
        systems_store._MEM.pop("s1", None)
        families_store._MEM.pop("f1", None)
    assert any(с["id"] == "s1" and с["роль"] == "источник" for с in инв["системы"])
    assert any(о["id"] == "audit" for о in инв["отделы"])


def test_суждения_версионно_висят_на_инвентаре():
    async def _chat(messages, **kw):
        return {"text": '{"вертикали": ["audit"], "навыки": ["odds"]}', "model": "m1"}

    from server import clients as cl
    orig = cl.chat
    cl.chat = _chat
    try:
        р = asyncio.run(onboarding_store.сохранить_инвентарь("Ромашка", {"системы": []}))
        итог = asyncio.run(onboarding_store.суждение(р))
    finally:
        cl.chat = orig
    assert итог["суждения"]["вертикали"] == ["audit"]
    список = asyncio.run(onboarding_store.суждения_по_идентификатору(р["id"]))
    assert список and список[0]["суждения"]["навыки"] == ["odds"]


# ── ручки ──────────────────────────────────────────────────────────────────────────────────
def test_ручки_онбординга():
    async def _chat(messages, **kw):
        return {"text": '{"следующее_действие": "подключить Redmine"}', "model": "m1"}

    from server import clients as cl
    orig = cl.chat
    cl.chat = _chat
    client = TestClient(web_api.app)
    try:
        r = client.post("/api/onboarding/inventory", json={"клиент": "Ромашка"})
        assert r.status_code == 200 and r.json()["черновик_хелпером"], r.text
        инв_id = r.json()["id"]
        r2 = client.get("/api/onboarding/inventory?клиент=Ромашка")
        assert r2.status_code == 200 and r2.json()["инвентарь"]["id"] == инв_id, r2.text
        r3 = client.post("/api/onboarding/assess", json={"клиент": "Ромашка"})
        assert r3.status_code == 200, r3.text
        assert r3.json()["суждения"]["следующее_действие"] == "подключить Redmine"
        r4 = client.post("/api/onboarding/redact", json={"текст": "ИНН 7707083893"})
        assert r4.status_code == 200 and "7707083893" not in r4.json()["текст"], r4.text
        assert r4.json()["карта"]["[ИНН-1]"] == "7707083893"
        r5 = client.post("/api/onboarding/assess", json={"клиент": "нет-такого"})
        assert r5.status_code == 404
        r6 = client.post("/api/onboarding/inventory", json={})
        assert r6.status_code == 422
    finally:
        cl.chat = orig

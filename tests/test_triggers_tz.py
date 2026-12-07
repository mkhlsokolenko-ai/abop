# -*- coding: utf-8 -*-
"""P2-9: таймзона расписаний + история фаеров.

Cron-время («06:00», «0 6 * * 1-5») — человеческое время в таймзоне (настройка админки →
env ABOP_SCHEDULER_TZ → UTC); интервальные `*/N` от зоны не зависят. История — журнал
trigger_fires с фильтрами по агенту/триггеру (ручка /api/triggers/history).
"""
from __future__ import annotations

import datetime as dt
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"

UTC = dt.timezone.utc


@pytest.fixture()
def чистка():
    from server import admin_store, trigger_store, triggers
    admin_store._MEM.clear()
    trigger_store._MEM_FIRES.clear()
    triggers.инвалидация_tz()
    yield
    admin_store._MEM.clear()
    trigger_store._MEM_FIRES.clear()
    triggers.инвалидация_tz()


def test_шесть_утра_по_москве_это_три_утра_utc(чистка):
    from server import triggers
    три_утра = dt.datetime(2026, 12, 7, 3, 0, tzinfo=UTC)     # 06:00 МСК — момент расписания
    шесть_утра = dt.datetime(2026, 12, 7, 6, 0, tzinfo=UTC)   # 09:00 МСК — позже
    assert triggers.cron_due("06:00", три_утра, None, "Europe/Moscow") is True, \
        "06:00 МСК = 03:00 UTC — расписание срабатывает"
    assert triggers.cron_due("06:00", шесть_утра, None, "Europe/Moscow") is True, \
        "догон: без последнего фаера пропущенное время срабатывает первым тиком (как в UTC-логике)"
    assert triggers.cron_due("06:00", шесть_утра, три_утра, "Europe/Moscow") is False, \
        "уже фаернули в 06:00 МСК — второй раз в тот же день не срабатывает"
    assert triggers.cron_due("06:00", три_утра, None, None) is False, \
        "в 03:00 UTC без зоны до 06:00 UTC ещё рано — target не наступил"



def test_без_таймзоны_прежнее_поведение_utc(чистка):
    from server import triggers
    шесть_утра = dt.datetime(2026, 12, 7, 6, 0, tzinfo=UTC)
    assert triggers.cron_due("06:00", шесть_утра, None) is True
    assert triggers.cron_due("06:00", шесть_утра, шесть_утра, None) is False, \
        "уже фаернули в 06:00 — второй раз в ту же минуту нельзя"


def test_интервал_от_зоны_не_зависит(чистка):
    from server import triggers
    now = dt.datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    старый = now - dt.timedelta(minutes=5)
    assert triggers.cron_due("*/5", now, старый, "Europe/Moscow") is True
    assert triggers.cron_due("*/5", now, now - dt.timedelta(minutes=2), "Asia/Novosibirsk") is False


def test_настройка_таймзоны_старше_env(чистка, monkeypatch):
    import asyncio
    from server import admin_store, triggers
    monkeypatch.setenv("ABOP_SCHEDULER_TZ", "UTC")
    asyncio.run(admin_store.save("schedulerTz", "Europe/Moscow", editor="тест"))
    triggers.инвалидация_tz()
    assert asyncio.run(triggers.scheduler_tz()) == "Europe/Moscow"
    # кэш держит 30 с, сброс — мгновенно
    asyncio.run(admin_store.save("schedulerTz", "Asia/Yekaterinburg", editor="тест"))
    assert asyncio.run(triggers.scheduler_tz()) == "Europe/Moscow"
    triggers.инвалидация_tz()
    assert asyncio.run(triggers.scheduler_tz()) == "Asia/Yekaterinburg"


def test_неизвестная_зона_честно_падает_в_utc(чистка):
    from server import triggers
    assert triggers.zone("Марс/Олимп").key == "UTC"


def test_история_фаеров_фильтруется(чистка):
    import asyncio
    from server import trigger_store
    asyncio.run(trigger_store.record_fire("a1", "trg-1", "schedule", "job-1", "fired"))
    asyncio.run(trigger_store.record_fire("a1", "trg-2", "schedule", "job-2", "fired"))
    asyncio.run(trigger_store.record_fire("a2", "trg-1", "schedule", None, "skipped", "не было доступа"))
    assert len(asyncio.run(trigger_store.list_fires())) == 3
    свои = asyncio.run(trigger_store.list_fires(agent_id="a1", trigger_id="trg-1"))
    assert len(свои) == 1 and свои[0]["run_id"] == "job-1"
    assert len(asyncio.run(trigger_store.list_fires(agent_id="a2"))) == 1


def test_ручки_таймзоны_и_истории(чистка):
    from fastapi.testclient import TestClient
    from server import web_api
    os.environ.setdefault("ABOP_RUN_WORKERS", "0")
    with TestClient(web_api.app) as c:
        r = c.get("/api/admin/scheduler-tz")
        assert r.status_code == 200 and "таймзона" in r.json()
        r = c.post("/api/admin/scheduler-tz", json={"таймзона": "Europe/Moscow"})
        assert r.status_code == 200 and r.json()["таймзона"] == "Europe/Moscow"
        r = c.post("/api/admin/scheduler-tz", json={"таймзона": "Марс/Олимп"})
        assert r.status_code == 422, "опечатка в зоне — отказ, а не молчаливый UTC"
        r = c.get("/api/triggers/history?limit=5")
        assert r.status_code == 200 and "history" in r.json()

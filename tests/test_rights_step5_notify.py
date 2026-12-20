# -*- coding: utf-8 -*-
"""Шаг 5 плана прав (docs/ACCESS_RIGHTS_IMPL_PLAN.md §5, «Уведомления»): аутбокс `rights_notify` —
кому, что, создано, отправлено. Стор в памяти, Keycloak и сторы субъектов — фейки."""

import asyncio
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"

from server import bot_links, config, tenancy  # noqa: E402
from server.deps import user  # noqa: E402
from server.rights import notify, routes, store, subjects, sweeper  # noqa: E402

ADMIN = {"sub": "adm", "name": "Админ", "roles": ["admin"], "level": "admin", "department": "*"}
ANALYST = {"sub": "u1", "name": "Аналитик Один", "roles": ["analyst"], "level": "analyst", "department": "audit"}
PEOPLE = [
    {"id": "adm", "username": "adm", "email": None, "name": "Админ", "enabled": True, "roles": ["admin"],
     "level": "admin", "dept_id": "*", "department": "*"},
    {"id": "adm2", "username": "adm2", "email": None, "name": "Выключенный админ", "enabled": False, "roles": ["admin"],
     "level": "admin", "dept_id": "*", "department": "*"},
    {"id": "u1", "username": "u1", "email": "u1@x", "name": "Аналитик Один", "enabled": True, "roles": ["analyst"],
     "level": "analyst", "dept_id": "audit", "department": "audit"},
    {"id": "m1", "username": "m1", "email": None, "name": "Менеджер", "enabled": True, "roles": ["manager"],
     "level": "manager", "dept_id": "audit", "department": "audit"},
]
AGENTS = [{"id": "ag1", "name": "Аудитор 1С", "family": "audit", "status": "active", "version": 3,
           "autonomy_max": "A2", "created_by": "m1", "role": "исполнитель", "source": "contract"}]
DEPTS = [{"id": "audit", "title": "Аудит", "mission": "", "kind": "biz", "builtin": True, "members": {}}]
PREFS: dict = {}       # bot_id → подписки привязки; нет ключа — привязки нет


def run(coro):
    return asyncio.run(coro)


def _a(value):
    async def _coro():
        return value
    return _coro()


@pytest.fixture
def env(request, monkeypatch):
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", "")
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))
    store._MEM.clear()
    store.clear_cache()
    PREFS.clear()
    subjects._КЭШ.update(ts=0.0, users=[])
    monkeypatch.setattr(subjects, "users", lambda: _a([dict(p) for p in PEOPLE]))
    monkeypatch.setattr(subjects, "agents", lambda q="", limit=500: _a([dict(a) for a in AGENTS]))
    monkeypatch.setattr(subjects, "agent", lambda aid: _a(next((dict(a) for a in AGENTS if a["id"] == aid), None)))
    monkeypatch.setattr(subjects, "departments", lambda: _a([dict(d) for d in DEPTS]))
    monkeypatch.setattr(routes.systems_store, "all", lambda: _a([{"id": "1c", "note": "1С"}]))
    monkeypatch.setattr(routes.mcp_registry, "all", lambda: _a([
        {"id": "erp-tools", "title": "ERP", "status": "approved", "tools": [{"name": "search"}]}]))
    monkeypatch.setattr(routes.kc_admin, "configured", lambda: False)
    monkeypatch.setattr(routes.bot_links, "настройки",
                        lambda ид, тен: _a({"prefs": dict(PREFS[ид])} if ид in PREFS else None))


def _client(current: dict) -> TestClient:
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[user] = lambda: current
    return TestClient(app)


def _bot(sub: str, bot_id: str = "b1") -> dict:
    return {**ANALYST, "sub": sub, "bot": True, "bot_id": bot_id, "tenant": tenancy.текущий()}


def _rows(to_sub: str = "") -> list[dict]:
    """Весь аутбокс (память) в порядке записи; `to_sub` — только адресата."""
    return [r for t in store._MEM.values() for r in t.get("notify", []) if not to_sub or r["to_sub"] == to_sub]


async def _строку(**kw) -> dict:
    base = dict(subject_kind="user", subject_id="u1", resource_kind="tool", resource_id="erp-tools",
                action="read", source="admin", granted_by="adm", basis="служебная записка",
                till=date.today() + timedelta(days=30))
    base.update(kw)
    return await store.add_grant(**base)


def _заявку(c: TestClient, **kw) -> dict:
    body = {"subject_kind": "user", "subject_id": "u1", "res_kind": "tool", "res_id": "erp-tools",
            "action": "write", "basis": "проект"}
    body.update(kw)
    r = c.post("/api/rights/requests", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_заявка_подана_уведомляет_действующих_админов_кроме_подавшего(env):
    req = {"id": "req-1", "subject_kind": "user", "subject_id": "u1", "resource_kind": "tool",
           "resource_id": "erp-tools", "action": "write", "requested_by": "u1", "basis": "проект"}
    assert run(notify.request_open(req, "Аналитик Один", people=PEOPLE)) == 1     # adm2 выключен
    assert run(notify.request_open(req, "Аналитик Один", people=PEOPLE)) == 0     # dedup: вторая запись та же
    row = _rows()[0]
    assert (row["to_sub"], row["event"], row["flag"], row["dedup"]) == ("adm", "request_open", "decisions", "request_open:req-1")
    assert "заявка req-1 от Аналитик Один — инструмент erp-tools (write) себе. Основание: проект." in row["text"]
    assert row["payload"] == {"request_id": "req-1"} and row["sent_at"] is None
    # admin заявляет о себе — другие админы получают, сам заявитель нет
    себе = {**req, "id": "req-2", "subject_id": "adm", "requested_by": "adm"}
    assert run(notify.request_open(себе, "Админ", people=PEOPLE)) == 0
    assert run(notify.request_open({**req, "id": "req-3", "subject_kind": "agent", "subject_id": "ag1"},
                                   "Менеджер", people=PEOPLE)) == 1
    assert _rows()[-1]["text"].startswith("ABOP: заявка req-3 от Менеджер — инструмент erp-tools (write) агенту ag1.")


def test_заявка_решена_уведомляет_подавшего(env):
    c = _client(ANALYST)
    req = _заявку(c)
    assert [r["to_sub"] for r in _rows()] == ["adm"]
    r = _client(ADMIN).post(f"/api/rights/requests/{req['id']}/decide", json={"grant": {"term": 30, "basis": "нужно"}})
    assert r.status_code == 200, r.text
    row = _rows("u1")[-1]
    assert (row["event"], row["flag"], row["dedup"]) == ("request_decided", "decisions", f"request_decided:{req['id']}")
    assert row["text"] == (f"ABOP: заявка {req['id']} выдана — инструмент erp-tools (write), "
                           f"до {(date.today() + timedelta(days=30)).strftime('%d.%m.%Y')}.")
    assert row["payload"] == {"request_id": req["id"], "state": "granted"}
    # бессрочно, отказ, отмена
    req2 = _заявку(c)
    _client(ADMIN).post(f"/api/rights/requests/{req2['id']}/decide", json={"grant": {"term": "never", "basis": "нужно"}})
    assert _rows("u1")[-1]["text"].endswith("(write), бессрочно.")
    req3 = _заявку(c)
    _client(ADMIN).post(f"/api/rights/requests/{req3['id']}/decide", json={"deny": {"reason": "рано"}})
    assert _rows("u1")[-1]["text"] == f"ABOP: заявка {req3['id']} отклонена (Админ). Причина: рано."
    n = len(_rows("u1"))
    req4 = _заявку(c)
    assert c.post(f"/api/rights/requests/{req4['id']}/cancel").status_code == 200
    assert len(_rows("u1")) == n                                   # отмена подавшим — без уведомления


def test_отзыв_уведомляет_человека_владельца_агента_и_никого_у_отдела(env):
    c = _client(ADMIN)
    своё = run(_строку())
    чужое = run(_строку(subject_kind="agent", subject_id="ag1"))
    отдела = run(_строку(subject_kind="dept", subject_id="audit", action="allow"))
    for g in (своё, чужое, отдела):
        assert c.post(f"/api/rights/grants/{g['id']}/revoke", json={"reason": "проект закрыт"}).status_code == 200
    rows = _rows()
    assert [(r["to_sub"], r["event"], r["dedup"]) for r in rows] == [
        ("u1", "revoked", f"revoked:{своё['id']}"), ("m1", "revoked", f"revoked:{чужое['id']}")]
    assert rows[0]["text"] == "ABOP: право отозвано (Админ) — инструмент erp-tools (read). Причина: проект закрыт."
    # строку выключили пакетом строк — то же уведомление, с основанием пакета
    g = run(_строку(resource_id="1c", resource_kind="system", action="read"))
    r = c.put("/api/rights/subjects/user/u1", json={"rows": [{"id": "system:1c", "st": "off"}], "basis": "больше не нужно"})
    assert r.status_code == 200, r.text
    assert _rows("u1")[-1]["dedup"] == f"revoked:{g['id']}" and _rows("u1")[-1]["text"].endswith("Причина: больше не нужно.")
    # «Отозвать доступ» — одно уведомление на всё
    run(_строку())
    n = len(_rows("u1"))
    r = c.post("/api/rights/subjects/user/u1/revoke-all", json={"reason": "уволен"})
    assert r.status_code == 200 and r.json()["revoked"] == 1
    new = _rows("u1")[n:]
    assert len(new) == 1 and new[0]["event"] == "revoked" and new[0]["payload"] == {"reason": "уволен", "count": 1}
    assert new[0]["text"] == "ABOP: все права отозваны (Админ) — 1 стр. Причина: уволен."


def test_срок_кончается_раз_на_строку_истёкший_тоже_сообщается(env):
    скоро = run(_строку(till=date.today() + timedelta(days=3)))
    далеко = run(_строку(resource_id="1c", resource_kind="system", till=date.today() + timedelta(days=8)))
    вчера = run(_строку(resource_id="docs", till=date.today() - timedelta(days=1)))
    бессрочно = run(_строку(resource_kind="role", resource_id="manager", till=None, never=True))
    today = date.today()

    assert run(sweeper.раз(today=today)) == 1
    assert run(sweeper.раз(today=today)) == 0                         # второй проход — повторов нет
    rows = _rows("u1")
    assert [(r["event"], r["dedup"]) for r in rows] == [
        ("expiring", f"expiring:{скоро['id']}"), ("expired", f"expired:{вчера['id']}")]
    assert rows[0]["text"] == (f"ABOP: срок права истекает {(today + timedelta(days=3)).strftime('%d.%m.%Y')} (через 3 дн.) — "
                               "инструмент erp-tools (read). Продление — заявка админу.")
    assert rows[1]["text"] == (f"ABOP: срок права истёк {(today - timedelta(days=1)).strftime('%d.%m.%Y')} — "
                               "инструмент docs (read) больше не действует.")
    assert {g["id"] for g in run(store.list_grants(state="active"))} == {скоро["id"], далеко["id"], бессрочно["id"]}


def test_мои_уведомления_по_подпискам_и_отметка_только_своих(env):
    run(notify.revoked_all("user", "u1", 2, "тест", "Админ"))
    run(notify.revoked_all("agent", "ag1", 1, "тест", "Админ"))       # адресат — m1
    req = {"id": "req-9", "subject_kind": "user", "subject_id": "u1", "resource_kind": "tool", "resource_id": "erp-tools",
           "action": "write", "requested_by": "m1", "basis": ""}
    run(notify.request_decided(req, {"state": "granted", "grant_id": run(_строку(subject_id="m1"))["id"]}, "Админ"))
    mine = [r["id"] for r in _rows("m1")]
    u1_revoked = _rows("u1")[0]["id"]
    r = _client(ANALYST).get("/api/me/notify").json()["items"]        # человек (веб, десктоп) — всё своё
    assert [x["id"] for x in r] == [u1_revoked] and r[0]["event"] == "revoked"

    # бот без привязки — ничего; mode off — ничего
    PREFS.clear()
    assert _client(_bot("u1")).get("/api/me/notify").json()["items"] == []
    PREFS["b1"] = {"mode": "off"}
    assert _client(_bot("u1")).get("/api/me/notify").json()["items"] == []
    # decisions — только заявки, даже при правах
    PREFS["b1"] = {"mode": "decisions", "rights": True}
    PREFS["b2"] = {"mode": "decisions"}
    assert [x["event"] for x in _client(_bot("u1")).get("/api/me/notify").json()["items"]] == []
    assert [x["event"] for x in _client(_bot("m1", "b2")).get("/api/me/notify").json()["items"]] == ["request_decided"]
    # all — по флагам: rights выключен → отзыв не приходит
    PREFS["b1"] = {"mode": "all", "decisions": True, "rights": False}
    assert _client(_bot("u1")).get("/api/me/notify").json()["items"] == []
    PREFS["b1"] = {"mode": "all", "decisions": True, "rights": True}
    assert [x["id"] for x in _client(_bot("u1")).get("/api/me/notify").json()["items"]] == [u1_revoked]

    # отметка — только своя строка; повторно — 0; limit жмётся в [1, 200]
    assert _client(ANALYST).post("/api/me/notify/sent", json={"ids": [u1_revoked, mine[0]]}).json() == {"ok": True, "marked": 1}
    assert _client(ANALYST).post("/api/me/notify/sent", json={"ids": [u1_revoked]}).json()["marked"] == 0
    assert _client(ANALYST).get("/api/me/notify").json()["items"] == []
    assert len(_client({**ANALYST, "sub": "m1"}).get("/api/me/notify?limit=1").json()["items"]) == 1
    assert bot_links.область_запроса("GET", "/api/me/notify") == "notify"
    assert bot_links.область_запроса("POST", "/api/me/notify/sent") == "notify"
    assert bot_links.область_запроса("DELETE", "/api/me/notify") is None


def test_уборка_аутбокса_снимает_старое(env):
    first = run(notify.revoked_all("user", "u1", 1, "тест", "Админ"))
    assert first == 1
    box = store._MEM[tenancy.текущий()]["notify"]
    old = date.today() - timedelta(days=31)
    for r in box:
        r["created"] = f"{old.isoformat()}T00:00:00+00:00"
    assert run(store.notify_prune()) == 1 and _rows() == []

# -*- coding: utf-8 -*-
"""Снимок прав (шаг 2 плана, cli/rights_snapshot.py): что из старого мира становится строками migration,
а что уходит только в разведку. Сторы подменены памятью, Keycloak выключен — клиенты не опрашиваются."""
import asyncio
import sys
from datetime import date
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

import rights_snapshot as snap  # noqa: E402
from server import kc_admin, llm_policy, mcp_registry, systems_store, admin_store, llm_keys  # noqa: E402
from server.rights import resolver, store, subjects  # noqa: E402

TODAY = date(2026, 12, 19)
DEPTS = [
    {"id": "finance", "title": "Финансы", "status": "active", "head_sub": "u2", "hr_key": "FIN", "builtin": False},
    {"id": "audit", "title": "Аудит", "status": "active", "head_sub": None, "hr_key": None, "builtin": False},
    {"id": "old", "title": "Бывший", "status": "archived", "head_sub": None, "hr_key": None, "builtin": False},
]
PEOPLE = [  # level — из roles, как у subjects.users
    {"id": "adm", "username": "adm", "name": "Админ", "enabled": True, "roles": ["admin"], "level": "admin", "dept_id": "finance"},
    {"id": "u1", "username": "boss", "name": "Босс", "enabled": True, "roles": ["manager"], "level": "manager", "dept_id": "finance"},
    {"id": "u2", "username": "fin", "name": "Фин", "enabled": True, "roles": ["analyst"], "level": "analyst", "dept_id": "finance"},
    {"id": "u3", "username": "sup", "name": "Сап", "enabled": True, "roles": ["support"], "level": "support", "dept_id": "finance"},
    {"id": "u4", "username": "free", "name": "Свободный", "enabled": True, "roles": ["analyst"], "level": "analyst", "dept_id": ""},
    {"id": "u5", "username": "hr", "name": "Кадры", "enabled": True, "roles": ["analyst"], "level": "analyst", "dept_id": "FIN"},
    {"id": "u6", "username": "off", "name": "Выключенный", "enabled": False, "roles": ["analyst"], "level": "analyst", "dept_id": ""},
]
POLICY = {"failClosed": False, "default": ["deepseek", "glm"], "roles": {"manager": ["glm"]},
          "departments": {"finance": ["glm", "deepseek-pro"], "audit": ["glm"]}}


def _ok(v):
    async def go(*a, **k):
        return [dict(x) for x in v] if isinstance(v, list) else v
    return go


def _world(monkeypatch, *, support=True):
    people = [p for p in PEOPLE if support or p["id"] != "u3"]
    monkeypatch.setattr(subjects, "users", _ok(people))
    monkeypatch.setattr(subjects, "departments", _ok(DEPTS))
    monkeypatch.setattr(subjects, "agents", _ok([
        {"id": "a1", "name": "Агент финансов", "family": "finance"},
        {"id": "a2", "name": "Без семьи", "family": ""},
        {"id": "a3", "name": "Чужая семья", "family": "nope"}]))
    monkeypatch.setattr(systems_store, "all", _ok([
        {"id": "s3", "note": "S3", "scope": []},
        {"id": "redmine", "note": "Трекер", "scope": ["finance", "audit"]},
        {"id": "dolibarr", "note": "ERP", "scope": ["finance"]},
        {"id": "gitea", "note": "Git", "scope": ["old"]}]))
    monkeypatch.setattr(mcp_registry, "all", _ok([
        {"id": "calc", "title": "Калькулятор", "status": "approved", "scope": [], "tools": [{"name": "calc"}]},
        {"id": "finmcp", "title": "Финансы MCP", "status": "approved", "scope": ["finance"], "tools": [{"name": "rate"}]},
        {"id": "draft", "title": "Черновик", "status": "draft", "scope": [], "tools": []}]))
    monkeypatch.setattr(llm_policy, "политика", _ok(POLICY))
    monkeypatch.setattr(admin_store, "all", _ok({
        "accessGrants": [{"sub": "u2", "level": "manager", "until": "2099-01-01", "by": "adm"},
                         {"sub": "u4", "level": "support", "until": "2020-01-01", "by": "adm"}],
        "mcpGateways": [{"id": "gw-fin", "department": "finance", "tools_mode": "selected", "tools": [{"server": "calc", "tool": "calc"}]}]}))
    monkeypatch.setattr(llm_keys, "_все", _ok([
        {"id": "k1", "name": "Ключ отдела", "sub": "u1", "owner_name": "Босс", "department": "finance", "limit_rub_day": 500,
         "active": True, "created_at": "2026-12-01", "last_used_at": "2026-12-18", "pool": "", "allowed_models": []}]))
    monkeypatch.setattr(kc_admin, "configured", lambda: False)
    store._MEM.clear()
    store._CACHE.clear()


def _build():
    return asyncio.run(snap.build(today=TODAY))


def _key(rep):
    return {(r["subject_kind"], r["subject_id"], r["resource_kind"], r["resource_id"]): r for r in rep["rows"]}


def test_потолки_отделов_из_старого_мира(monkeypatch):
    _world(monkeypatch)
    rows = _key(_build())
    assert ("org", "", "system", "s3") in rows and ("org", "", "tool", "calc") in rows, "публичное — строкой org"
    assert rows[("org", "", "models", "")]["scope"] == {"list": ["deepseek", "glm"]} and rows[("org", "", "models", "")]["action"] == "allow"
    assert rows[("role", "manager", "models", "")]["scope"] == {"list": ["glm"]}, "слой roles — строкой роли"
    assert ("org", "", "system", "redmine") not in rows and ("org", "", "tool", "finmcp") not in rows and ("org", "", "tool", "draft") not in rows
    assert rows[("dept", "finance", "role", "support")]["action"] == "allow", "потолок не ниже сквозного support, пока он в списке отдела"
    assert {k[3] for k in rows if k[:3] == ("dept", "finance", "system")} == {"redmine", "dolibarr"}
    assert {k[3] for k in rows if k[:3] == ("dept", "finance", "tool")} == {"finmcp"}
    assert rows[("dept", "finance", "models", "")]["scope"] == {"list": ["glm", "deepseek-pro"]}
    assert {k[3] for k in rows if k[:3] == ("dept", "audit", "system")} == {"redmine"} and rows[("dept", "audit", "models", "")]["scope"] == {"list": ["glm"]}
    assert ("dept", "audit", "role", "support") in rows and ("dept", "audit", "role", "analyst") not in rows
    assert not [k for k in rows if k[1] == "old"], "отдел в архиве — без строк"
    for r in rows.values():
        if r["subject_kind"] != "user" or r["resource_kind"] == "dept":
            assert r["basis"] == "снимок 2026-12-19" and r["never"] and r["till"] is None


def test_потолок_по_членам_без_сквозных(monkeypatch):
    _world(monkeypatch, support=False)
    rep = _build()
    rows = _key(rep)
    assert rows[("dept", "finance", "role", "manager")]["action"] == "allow", "manager и надбавка u2; admin не считается"
    assert ("dept", "audit", "role", "manager") not in rows, "без членов — потолок уровня не пишем"
    assert rep["depts"]["finance"]["members"] == 2 and not rep["depts"]["finance"]["via_roaming"]


def test_звезда_не_переносится_явным_списком(monkeypatch):
    _world(monkeypatch)
    rep = _build()
    rows = _key(rep)
    for sub in ("u3", "u4"):
        mine = [r for r in rep["rows"] if (r["subject_kind"], r["subject_id"], r["resource_kind"]) == ("user", sub, "dept")]
        assert {r["resource_id"] for r in mine} == {"finance", "audit"} and all(r["scope"] == {"was_wildcard": True} for r in mine)
    assert not [r for r in rep["rows"] if r["subject_kind"] == "user" and r["subject_id"] in ("adm", "u1", "u5", "u6")], \
        "admin — суперпользователь, члены отдела — в токене, выключенные и чужой отдел — без строк"
    g = rows[("user", "u2", "role", "manager")]
    assert g["till"] == "2099-01-01" and g["never"] is False and g["basis"] == "перенос accessGrants (выдал adm)"
    assert ("user", "u4", "role", "support") not in rows, "истёкшая надбавка — только в разведку"


def test_разведка_отдельными_списками(monkeypatch):
    _world(monkeypatch)
    rec = _build()["recon"]
    assert {x["sub"]: x["kind"] for x in rec["people_no_dept"]} == {"u3": "support", "u4": "no_dept"}
    assert [(x["sub"], x["hint"]) for x in rec["people_unknown_dept"]] == [("u5", "кадровый ключ отдела «Финансы»")]
    assert [x["id"] for x in rec["families_no_hr"]] == ["audit"] and [x["id"] for x in rec["families_no_head"]] == ["audit"]
    assert [(x["id"], x["hint"]) for x in rec["agents"]] == [("a2", "без семьи"), ("a3", "семьи нет в реестре")]
    assert [(x["sub"], x["why"]) for x in rec["grants_expired"]] == [("u4", "истекла")]
    assert [x["id"] for x in rec["keys"]] == ["k1"] and rec["keys"][0]["active"] and rec["keys"][0]["last_used_at"] == "2026-12-18"
    assert [(x["id"], x["tools"]) for x in rec["gateways_selected"]] == [("gw-fin", 1)]
    assert [x["level"] for x in rec["people_disabled"]] == ["analyst"] and rec["clients"] == []


def test_apply_пишет_один_раз_и_резолвер_соглашается_со_старым(monkeypatch):
    _world(monkeypatch)
    rep = _build()
    assert asyncio.run(snap.apply(rep, allow_memory=True)) == {"written": rep["counts"]["new"]}
    again = _build()
    assert again["counts"]["new"] == 0 and again["counts"]["wildcard_users"] == 0, "повторный запуск ничего не дублирует"
    assert asyncio.run(snap.apply(again, allow_memory=True)) == {"written": 0}
    grants = asyncio.run(store.list_grants(state="active"))
    assert {g["source"] for g in grants} == {"migration"} and {g["granted_by"] for g in grants} == {"migration"}
    assert {a["actor_sub"] for a in asyncio.run(store.list_audit()) if a["action"] == "grant"} == {"migration"}

    sup = resolver.effective(grants, kind="user", subject_id="u3", dept_ids=[], roles=["support"], base_level="support", today=TODAY)
    assert set(sup.depts) == {"finance", "audit"} and sup.level == "support", "сквозной support не клиппится"
    assert resolver.check(sup, "read", "system", "dolibarr").allow and resolver.check(sup, "read", "system", "s3").allow
    assert not resolver.check(sup, "read", "system", "gitea").allow, "система архивного отдела — за потолком"
    assert resolver.check(sup, "allow", "models", "", item="glm").allow and not resolver.check(sup, "allow", "models", "", item="deepseek").allow
    fin = resolver.effective(grants, kind="user", subject_id="u2", dept_ids=["finance"], roles=["analyst"], base_level="analyst", today=TODAY)
    assert fin.level == "manager" and "manager" in fin.roles, "надбавка перенесена строкой и действует в пределах потолка"
    assert resolver.check(fin, "read", "system", "redmine").allow and resolver.check(fin, "read", "tool", "finmcp").allow
    assert resolver.check(fin, "read", "tool", "calc").allow, "org наследуется отделом целиком"
    # по моделям старый мир и новый говорят одно и то же для каждой пары (уровень, отдел) без личных строк
    for lv in ("analyst", "manager", "support"):
        for d in ("finance", "audit", "*"):
            old = llm_policy.разрешённые_слоями(POLICY, level=lv, department=d)
            eff = resolver.effective(grants, kind="user", subject_id="x", dept_ids=[d] if d != "*" else [], roles=[lv], base_level=lv, today=TODAY)
            got = eff.res.get(("models", ""))
            assert (got is None) if old is None else (got is not None and set(got["scope"]["list"]) == set(old)), (lv, d, old, got)


def test_без_политики_моделей_общая_строка_не_сужает(monkeypatch):
    _world(monkeypatch)
    monkeypatch.setattr(llm_policy, "политика", _ok({"failClosed": False, "default": [], "roles": {}, "departments": {}}))
    rows = _key(_build())
    row = rows[("org", "", "models", "")]
    assert row["scope"] == {} and "разрешено всё" in row["note"]
    assert not [k for k in rows if k[2] == "models" and k[0] in ("dept", "role")]
    asyncio.run(snap.apply({"rows": [row]}, allow_memory=True))
    eff = resolver.effective(asyncio.run(store.list_grants(state="active")), kind="user", subject_id="x",
                             dept_ids=["finance"], roles=["analyst"], base_level="analyst", today=TODAY)
    assert resolver.check(eff, "allow", "models", "", item="любая-модель").allow


def test_отчёт_читаем_и_не_роняет(monkeypatch):
    _world(monkeypatch)
    md = snap.markdown(_build())
    assert md.startswith("# Снимок прав — 2026-12-19") and "dry-run, ничего не записано" in md
    assert "| Финансы `finance` | support (сквозные support; члены: manager) | 2 | redmine, dolibarr | finmcp | glm, deepseek-pro |" in md
    assert "support, сквозной: Сап (sup) — уровень support; новых строк dept: 2" in md and "без отдела: Свободный (free) — уровень analyst" in md
    assert "**admin у headless-клиента" not in md and "Ключи LLM — 1" in md and "gw-fin" in md and "утверждено 2 из 3" in md


def test_headless_клиенты_читаются_с_ролями_и_пометкой(monkeypatch):
    # «клиенты с чужими ролями» не имеет права молчать из-за дышащего IdP: «нет» и «не прочиталось» — разные пометки
    import types

    async def call(method, path, *, json=None, params=None):
        if path.endswith("/clients"):
            return types.SimpleNamespace(status=200, body=[
                {"id": "c1", "clientId": "abop-web", "serviceAccountsEnabled": False},
                {"id": "c2", "clientId": "luda-seam", "serviceAccountsEnabled": True, "enabled": True},
                {"id": "c3", "clientId": "mcp-boss", "serviceAccountsEnabled": True, "enabled": False}])
        if path.endswith("/clients/c2/service-account-user"):
            return types.SimpleNamespace(status=200, body={"id": "sa2"})
        if path.endswith("/clients/c3/service-account-user"):
            return types.SimpleNamespace(status=200, body={"id": "sa3"})
        if path.endswith("/users/sa2/role-mappings/realm"):
            return types.SimpleNamespace(status=200, body=[{"name": "manager"}, {"name": "default-roles-abop"}])
        return types.SimpleNamespace(status=200, body=[{"name": "admin"}])
    _world(monkeypatch)
    monkeypatch.setattr(kc_admin, "configured", lambda: True)
    monkeypatch.setattr(kc_admin, "call", call)
    asyncio.run(store.add_grant(subject_kind="user", subject_id="(3c00b446,service-account-luda-seam)", resource_kind="dept",
                                resource_id="finance", action="allow", source="migration", granted_by="migration", never=True,
                                scope={"was_wildcard": True}))
    cl = asyncio.run(snap.clients())
    assert [c["client_id"] for c in cl[0]] == ["luda-seam", "mcp-boss"] and cl[1] == "клиентов в realm 3, с сервис-аккаунтом 2"
    assert cl[0][0]["roles"] == ["manager"] and cl[0][0]["level"] == "manager" and cl[0][1]["level"] == "admin"
    rec = _build()["recon"]
    assert [(x["client_id"], x["list"], x["subject"]) for x in rec["clients"]] == [
        ("luda-seam", 1, "(3c00b446,service-account-luda-seam)"), ("mcp-boss", 0, "")]
    assert rec["clients"][1]["flag"].startswith("admin у headless-клиента") and not rec["clients"][0]["flag"]
    assert rec["clients_note"] == "клиентов в realm 3, с сервис-аккаунтом 2"

    async def broken(*a, **k):
        raise RuntimeError("IdP дышит")
    monkeypatch.setattr(kc_admin, "call", broken)
    assert asyncio.run(snap.clients()) == ([], "Keycloak не ответил: клиенты не прочитались")
    monkeypatch.setattr(kc_admin, "configured", lambda: False)
    assert asyncio.run(snap.clients()) == ([], "Keycloak не настроен: клиенты не опрошены")

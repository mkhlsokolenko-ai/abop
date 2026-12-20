"""Fail-closed по техсписку (решение 17.12, переход после снимка 20.12): без отдела — только общее
уровня организации, без семьи — ни одной системы; констант «нет атрибута → все» в ABAC-путях нет.
Сторожатся: личность без department (не '*' ), legacy-вердикты G2 и системы/шлюзы, токены каналов."""

import asyncio

from server import access, channel_tokens as ct, deps, mcp_registry, systems_store
from server.rights import gates


def _legacy(monkeypatch):
    """Гейты в off: наружу живёт старый вердикт (его и проверяем)."""
    monkeypatch.setattr(gates, "_cache", {"ts": None, "raw": {}, "modes": {}})


def _claim(roles, dept=None):
    c = {"sub": "u1", "preferred_username": "u1", "realm_access": {"roles": roles}}
    if dept is not None:
        c["department"] = dept
    return deps._identity(c)


def test_личность_без_отдела_не_сквозная():
    assert _claim(["analyst"])["department"] == ""
    assert _claim(["manager"])["department"] == ""
    assert _claim(["analyst"], "")["department"] == ""


def test_support_не_суперпользователь_отдел_из_токена():
    """Раньше support получал область «*»; в fail-closed сквозной доступ — только admin."""
    assert _claim(["support"])["department"] == ""
    assert _claim(["support"], "audit")["department"] == "audit"


def test_admin_без_отдела_видит_всё():
    assert _claim(["admin"])["department"] == "*"


def test_g2_legacy_без_отдела_отказывает(monkeypatch):
    _legacy(monkeypatch)
    assert deps.can_see_family({"department": ""}, "finance") is False
    assert deps.can_see_family({"department": None}, "finance") is False
    assert deps.can_see_family({"sub": "u1"}, "finance") is False
    assert deps.can_see_family({"department": "finance"}, "finance") is True
    assert deps.can_see_family({"department": "*"}, "finance") is True
    assert access.can_reach_family("", "finance") is False
    assert access.can_reach_family(None, "finance") is False
    assert access.can_reach_family("finance", "finance") is True
    assert access.can_reach_family("*", "finance") is True


def test_scope_key_без_отдела_и_семьи_пуст():
    assert access.scope_key(department="") == ""
    assert access.scope_key(family="") == ""
    assert access.scope_key() == ""
    assert access.scope_key(department=None, family=None) == ""
    assert access.scope_key(department="*") == "*"
    assert access.scope_key(family="finance") == "finance"


def test_системы_без_отдела_только_общее():
    общая = {"id": "s1", "scope": []}
    чужая = {"id": "s2", "scope": ["finance"]}
    assert systems_store.allowed_for(общая, "") is True
    assert systems_store.allowed_for(общая, None) is True
    assert systems_store.allowed_for(чужая, "") is False
    assert systems_store.allowed_for(чужая, None) is False
    assert systems_store.allowed_for(чужая, "audit") is False
    assert systems_store.allowed_for(чужая, "finance") is True
    assert systems_store.allowed_for(чужая, "*") is True


def test_mcp_шлюз_без_отдела_только_общие():
    общий = {"id": "m1", "scope": []}
    чужой = {"id": "m2", "scope": ["finance"]}
    assert mcp_registry._ключ_видимости(общий, "") is True
    assert mcp_registry._ключ_видимости(чужой, "") is False
    assert mcp_registry._ключ_видимости(чужой, None) is False
    assert mcp_registry._ключ_видимости(чужой, "finance") is True
    assert mcp_registry._ключ_видимости(чужой, "*") is True


def test_токен_канала_без_отдела_не_сквозной(monkeypatch):
    monkeypatch.setattr(ct, "_есть_pg", lambda: False)
    ct._МЕМ_КОДЫ.clear()
    ct._МЕМ_ТОКЕНЫ.clear()
    к = asyncio.run(ct.выдать_код({"sub": "u-no-dept", "name": "Без отдела"}))
    ток = asyncio.run(ct.обменять_код(к["код"], "telegram", "10001"))
    л = ct.личность_по_токену(ток["токен"])
    assert л["department"] == "", "токен канала без отдела не должен получать область «*»"
    assert л["level"] == "analyst"


def _две_привязки(monkeypatch):
    """Привязки двух людей: без отдела и отдела finance. Возвращает id токенов."""
    monkeypatch.setattr(ct, "_есть_pg", lambda: False)
    ct._МЕМ_КОДЫ.clear()
    ct._МЕМ_ТОКЕНЫ.clear()
    к1 = asyncio.run(ct.выдать_код({"sub": "u-common", "name": "Общий"}))
    т1 = asyncio.run(ct.обменять_код(к1["код"], "telegram", "20001"))
    к2 = asyncio.run(ct.выдать_код({"sub": "u-fin", "name": "Финансы", "department": "finance"}))
    т2 = asyncio.run(ct.обменять_код(к2["код"], "telegram", "20002"))
    return т1["id"], т2["id"]


def test_токены_канала_область_отдела_строгая(monkeypatch):
    """G12: «нет отдела» больше не «все». `отдел=""` — только люди без отдела (общее),
    `*` (admin) — все, свой отдел — только свой."""
    общий, фин = _две_привязки(monkeypatch)
    assert {з["id"] for з in asyncio.run(ct.действующие(отдел=""))} == {общий}
    assert {з["id"] for з in asyncio.run(ct.действующие(отдел="finance"))} == {фин}
    assert {з["id"] for з in asyncio.run(ct.действующие(отдел="audit"))} == set()
    assert {з["id"] for з in asyncio.run(ct.действующие(отдел="*"))} == {общий, фин}
    assert asyncio.run(ct.снять(фин, отдел="")) is None, "без отдела чужую привязку не снять"
    assert asyncio.run(ct.снять(фин, отдел="finance")) is not None
    assert asyncio.run(ct.снять(общий, отдел="")) is not None


def test_рабочее_место_без_отдела_не_полный_рейл(monkeypatch):
    """G12: пустой/неизвестный отдел — не «полный рейл»; полный рейл только у admin."""
    import pathlib, sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "cli"))
    from server.routes import families
    assert asyncio.run(families.me_workspace({"department": ""}))["полный_рейл"] is False
    assert asyncio.run(families.me_workspace({}))["полный_рейл"] is False
    assert asyncio.run(families.me_workspace({"department": "*"}))["полный_рейл"] is True
    async def _нет(fid):
        return None
    monkeypatch.setattr(families.families_store, "get", _нет)
    рез = asyncio.run(families.me_workspace({"department": "нет-такой"}))
    assert рез["полный_рейл"] is False and "не найден" in рез["почему"]


def test_карта_процесса_без_отдела_не_вся(monkeypatch):
    """G12: без area и без отдела карта читается как общее (`""`), а не как «*»."""
    from types import SimpleNamespace
    from server import process_store
    from server.routes import process as pr
    звано = {}

    async def proj(область, layer="as-is"):
        звано["область"] = область
        return {"tree": None}

    async def pres(область):
        return []

    monkeypatch.setattr(process_store, "projection", proj)
    monkeypatch.setattr(process_store, "presence_of", pres)
    asyncio.run(pr.process_map(SimpleNamespace(headers={}), "as-is", None, {"department": ""}))
    assert звано["область"] == ""


def test_ворота_шлюза_fail_closed():
    """G12: шлюз без отдела — только admin; «*» — общий; свой отдел — свой."""
    from server import mcp_server
    в = mcp_server._ворота_шлюза
    assert в({"department": ""}, {"department": ""}) != ""
    assert в({"department": ""}, {"department": "finance"}) != ""
    assert в({"department": ""}, {"department": "*"}) == ""
    assert в({"department": "*"}, {"department": ""}) == ""
    assert в({"department": "finance"}, {"department": "finance"}) == ""
    assert в({"department": "finance"}, {"department": ""}) != ""
    assert в({"department": "finance"}, {"department": "audit"}) != ""
    assert в({"department": "finance"}, {"department": "*"}) == ""


def test_шлюз_менеджера_только_свой_отдел():
    """G12: manager без отдела шлюз не заводит (422); общий «*» и чужой отдел — 403."""
    from fastapi import HTTPException
    import pytest
    from server import admin_store
    from server.routes import mcp_gateways as gw
    admin_store._MEM.clear()
    with pytest.raises(HTTPException) as ex:
        asyncio.run(gw.gateway_create({"name": "без отдела", "department": ""},
                                      {"name": "м", "level": "manager", "department": ""}, None))
    assert ex.value.status_code == 422
    with pytest.raises(HTTPException) as ex2:
        asyncio.run(gw.gateway_create({"name": "общий", "department": "*"},
                                      {"name": "м", "level": "manager", "department": "audit"}, None))
    assert ex2.value.status_code == 403
    # свой отдел менеджеру можно; шлюз уходит в стор
    итог = asyncio.run(gw.gateway_create({"name": "свой отдел", "department": "audit"},
                                         {"name": "м", "level": "manager", "department": "audit"}, None))
    assert итог["gateway"]["department"] == "audit"
    admin_store._MEM.clear()

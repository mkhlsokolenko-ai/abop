# -*- coding: utf-8 -*-
"""§5.12–5.13: шлюзы MCP и OAuth-клиенты.

Сторожатся обещания: шлюз отдела монтируется живьём и снимается живьём; manager
заводит только для своего отдела; тир S — честный отказ на вызове, не молчаливое
понижение; у шлюза нет своей поверхности данных (только прокси к реестру);
секрет клиента и токен показываются один раз. Keycloak не трогается — kc_admin.call
подменён фейком с тем же контрактом (канон test_mcp_registry).
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

fastmcp = pytest.importorskip("fastmcp", reason="шлюзы собираются только с fastmcp")

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import admin_store, mcp_server  # noqa: E402
from server.routes import mcp_gateways as routes  # noqa: E402

МГР = {"name": "интегратор", "level": "manager", "department": "audit"}
АДМ = {"name": "админ", "level": "admin", "department": "*", "roles": ["admin"]}
АНЛ = {"name": "аналитик", "level": "analyst", "department": "audit"}


@pytest.fixture(autouse=True)
def _чисто(monkeypatch):
    from server.rights import subjects
    subjects._КЭШ.update(ts=0.0, users=[], services=[])     # realm предыдущего теста не подтекает
    admin_store._MEM.clear()
    mcp_server._ПОДПРИЛ.clear()
    mcp_server._СТЕКИ.clear()
    старое = os.environ.pop("ABOP_MCP", None)
    monkeypatch.setattr(os, "environ", os.environ.copy())
    yield
    os.environ.pop("ABOP_MCP", None)
    if старое:
        os.environ["ABOP_MCP"] = старое
    admin_store._MEM.clear()
    mcp_server._ПОДПРИЛ.clear()
    mcp_server._СТЕКИ.clear()
    subjects._КЭШ.update(ts=0.0, users=[], services=[])


def _создать(имя="шлюз чтения", отдел="audit", тир="S", u=МГР, **kw) -> dict:
    class _R:   # request.app не нужен: монтирование в ручке — через живое приложение (тест ниже)
        app = None
    тело = {"name": имя, "department": отдел, "tier": тир}
    тело.update(kw)
    return asyncio.run(routes.gateway_create(тело, u, _R()))


def test_жизненный_цикл_шлюза():
    ш = _создать()
    assert ш["gateway"]["id"].startswith("gw-")
    assert ш["gateway"]["tier"] == "S" and ш["gateway"]["department"] == "audit"
    снова = asyncio.run(routes.gateways(МГР))
    assert len(снова["gateways"]) == 1 and снова["settings"]["default_tier"] == "M"
    assert asyncio.run(routes.gateway_delete(ш["gateway"]["id"], МГР, None))["ok"] is True
    assert not asyncio.run(routes.gateways(МГР))["gateways"]


def test_manager_не_заводит_чужой_отдел():
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as ex:
        _создать(отдел="finance")
    assert ex.value.status_code == 403
    # analyst вообще не проходит гейт
    with pytest.raises(HTTPException):
        _создать(u=АНЛ)


def test_имя_уникально_и_корректно():
    from fastapi import HTTPException
    _создать(имя="шлюз чтения")
    with pytest.raises(HTTPException) as ex:
        _создать(имя="ШЛЮЗ ЧТЕНИЯ")   # регистронезависимый дубль
    assert ex.value.status_code == 409
    with pytest.raises(HTTPException) as ex2:
        _создать(имя="x")
    assert ex2.value.status_code == 422


def test_видимость_по_отделу():
    _создать(имя="один", отдел="audit")
    _создать(имя="общий", отдел="*", u=АДМ)
    ряды_аналитика = asyncio.run(routes.gateways(АНЛ))["gateways"]
    assert {ш["name"] for ш in ряды_аналитика} == {"один", "общий"}   # чужой finance не заводили, но
    ряды_менеджера = asyncio.run(routes.gateways(МГР))["gateways"]
    assert len(ряды_менеджера) == 2   # manager видит все


def test_настройки_витрины():
    изм = asyncio.run(routes.gw_settings({"default_tier": "S", "catalog": False}, АДМ))
    assert изм["default_tier"] == "S" and изм["catalog"] is False
    тек = asyncio.run(routes.gateways(АДМ))["settings"]
    assert тек["default_tier"] == "S" and тек["catalog"] is False
    # новый шлюз без тира берёт дефолт витрины
    ш = _создать(имя="по умолчанию", тир="")
    assert ш["gateway"]["tier"] == "S"


async def _тул(шлюз: dict, имя: str, args: dict | None):
    mcp = mcp_server.собрать_шлюз(шлюз)
    т = await mcp.get_tool(имя)
    return await т.fn(args)


def _фейковый_кто(u: dict, monkeypatch):
    monkeypatch.setattr(mcp_server, "_кто", lambda: u)


def test_тулы_шлюза_строят_по_гейтам(monkeypatch):
    _фейковый_кто(МГР, monkeypatch)
    шлюз = {"id": "gw-1", "name": "чтение", "department": "audit", "tier": "S"}
    # тир S: вызов запрещён честным текстом — до какого-либо выхода в сеть
    ответ = asyncio.run(_тул(шлюз, "mcp_tool", {"сервер": "erp-tools", "тул": "search"}))
    assert "тир S" in ответ and "запрещены" in ответ
    # чужой отдел: отказ на входе, без перечисления серверов
    _фейковый_кто({"name": "финансист", "level": "analyst", "department": "finance"}, monkeypatch)
    отказ = asyncio.run(_тул(шлюз, "mcp_servers", None))
    assert "finance" not in отказ.lower() or "ваш отдел" in отказ
    assert "шлюз отдела" in отказ
    # вызов без аргументов подсказывает форму
    _фейковый_кто(МГР, monkeypatch)
    подсказка = asyncio.run(_тул({"id": "gw-2", "name": "m", "department": "audit", "tier": "M"},
                                 "mcp_tool", {}))
    assert "сервер" in подсказка


def test_вызов_идёт_через_mcp_client_с_теми_же_гейтами(monkeypatch):
    """Шлюз — тонкий прокси: вызов обязан уходить в mcp_client.вызвать_по_имени, а не
    вторым путём. Второй путь к серверу = второй набор проверок = расхождение."""
    зовомо: list[tuple] = []

    async def _фейк(полное, args, *, family="", actor=""):
        зовомо.append((полное, family, actor))
        return '{"ok": true}'

    monkeypatch.setattr("server.mcp_client.вызвать_по_имени", _фейк)
    _фейковый_кто(МГР, monkeypatch)
    шлюз = {"id": "gw-3", "name": "рабочий", "department": "audit", "tier": "M"}
    asyncio.run(_тул(шлюз, "mcp_tool", {"сервер": "erp-tools", "тул": "search", "вход": {"q": "1"}}))
    assert зовомо == [("mcp:erp-tools:search", "audit", "интегратор")]


def test_монт_и_снятие_живьём():
    os.environ["ABOP_MCP"] = "1"
    from starlette.applications import Starlette
    app = Starlette()
    шлюз = {"id": "gw-live", "name": "живой", "department": "audit", "tier": "M"}
    assert asyncio.run(mcp_server.смонтировать_шлюз(app, шлюз)) is True
    пути = [getattr(r, "path", "") for r in app.router.routes]
    assert "/mcp/gw-live" in пути
    asyncio.run(mcp_server.размонтировать_шлюз(app, "gw-live"))
    пути = [getattr(r, "path", "") for r in app.router.routes]
    assert "/mcp/gw-live" not in пути
    assert "gw-live" not in mcp_server._СТЕКИ


def test_подъём_на_старте_из_стора(monkeypatch):
    os.environ["ABOP_MCP"] = "1"
    admin_store._MEM["mcpGateways"] = {"value": [
        {"id": "gw-a", "name": "а", "department": "audit", "tier": "M"},
        {"id": "gw-b", "name": "б", "department": "finance", "tier": "S"}]}
    from starlette.applications import Starlette
    app = Starlette()
    assert asyncio.run(routes.поднять_все(app)) == 2
    assert set(mcp_server._ПОДПРИЛ) == {"gw-a", "gw-b"}
    # выключенный MCP ничего не поднимает
    os.environ.pop("ABOP_MCP", None)
    app2 = Starlette()
    assert asyncio.run(routes.поднять_все(app2)) == 0


# ── OAuth-клиенты: kc_admin подменён фейком, сеть не трогается ────────────────────────────

class ФейкКК:
    """Контракт kc_admin.call: (method, path, ...) → Resp(status, body, headers). Realm в памяти:
    клиенты с сервис-аккаунтом (пользователь `service-account-<clientId>`, атрибуты), люди, роли
    лестницы. `сломать` — шаг настройки, который должен не удаться (откат клиента)."""
    ЛЕСТНИЦА = ("analyst", "manager", "support", "admin")

    def __init__(self):
        self.зовомо: list[tuple] = []
        self.клиенты: list[dict] = []
        self.юзеры: list[dict] = [{"id": "u-адм", "username": "admin", "enabled": True, "attributes": {}}]
        self.роли_юзера: dict[str, list] = {}
        self.сломать = ""

    def сервис(self, cid: str) -> dict | None:
        return next((u for u in self.юзеры if u.get("username") == "service-account-" + cid), None)

    async def call(self, method, path, *, json=None, params=None, _retry=True):
        from server import kc_admin
        self.зовомо.append((method, path, json))
        if path.endswith("/clients") and method == "GET":
            return kc_admin.Resp(200, [c for c in self.клиенты
                                       if not (params or {}).get("clientId") or c["clientId"] == params["clientId"]])
        if path.endswith("/clients") and method == "POST":
            self.клиенты.append({"clientId": json["clientId"], "enabled": True, "id": "uuid-" + json["clientId"]})
            if json.get("serviceAccountsEnabled"):
                self.юзеры.append({"id": "uuid-сервис-" + json["clientId"],
                                   "username": "service-account-" + json["clientId"], "enabled": True, "attributes": {}})
            return kc_admin.Resp(201, None)
        if method == "DELETE" and "/clients/" in path:
            self.клиенты = [c for c in self.клиенты if not path.endswith("/clients/" + c["id"])]
            return kc_admin.Resp(204, None)
        if "/protocol-mappers/models" in path:
            return kc_admin.Resp(500, None) if self.сломать == "маппер" else kc_admin.Resp(201, None)
        if "/service-account-user" in path:
            kid = path.split("/clients/")[1].split("/")[0]
            u = self.сервис(next((c["clientId"] for c in self.клиенты if c["id"] == kid), "-"))
            return kc_admin.Resp(200, {"id": u["id"]} if u else {})
        if path.endswith("/client-secret"):
            return kc_admin.Resp(200, {"value": "секрет-хранимый"})
        if path.endswith("/roles"):
            return kc_admin.Resp(200, [{"name": x} for x in self.ЛЕСТНИЦА if not (self.сломать == "роли" and x != "manager")])
        if path.endswith("/role-mappings/realm"):
            uid = path.split("/users/")[1].split("/")[0]
            if method == "GET":
                return kc_admin.Resp(200, [{"name": r} for r in self.роли_юзера.get(uid, [])])
            self.роли_юзера.setdefault(uid, []).extend(x["name"] for x in json)
            return kc_admin.Resp(204, None)
        if path.endswith("/users") and method == "GET":
            return kc_admin.Resp(200, [dict(u) for u in self.юзеры])
        if "/users/" in path:
            u = next((x for x in self.юзеры if x["id"] == path.split("/users/")[1].split("/")[0]), None)
            if u is None:
                return kc_admin.Resp(404, None)
            if method == "GET":
                return kc_admin.Resp(200, dict(u))
            if method == "PUT":
                u.update(json)
                return kc_admin.Resp(204, None)
        return kc_admin.Resp(404, None)


def _kc(monkeypatch, отделы=("audit", "finance")) -> ФейкКК:
    """Keycloak подменён фейком с тем же контрактом; реестр отделов — два отдела."""
    from server.rights import subjects
    os.environ["KC_ADMIN_PASS"] = "test"
    monkeypatch.setattr("server.kc_admin.configured", lambda: True)
    monkeypatch.setattr("server.kc_admin.realm", lambda: "abop")
    monkeypatch.setattr("server.kc_admin.base", lambda: "http://kc")
    фейк = ФейкКК()
    monkeypatch.setattr("server.kc_admin.call", фейк.call)

    async def _отдел(fid):
        return {"id": fid, "title": fid} if fid in отделы else None

    monkeypatch.setattr(subjects, "department", _отдел)
    return фейк


_АДМ = {**АДМ, "sub": "u-адм"}
_ЗАКАЗ = {"name": "ci-bot", "department": "audit", "level": "analyst", "days": 30}


def test_клиент_сервисный_аккаунт_отдел_уровень_срок(monkeypatch):
    """G8: клиент — сервис-аккаунт с отделом-владельцем, одной ступенью лестницы не выше создателя
    (никогда admin) и сроком до года; роли создателя больше не копируются — прежде клиент уезжал
    из ручки с admin и областью «*»."""
    from datetime import date, timedelta

    from fastapi import HTTPException

    from server.rights import subjects
    фейк = _kc(monkeypatch)
    with pytest.raises(HTTPException) as ex:     # у admin область «*»: отдел он называет явно
        asyncio.run(routes.client_create({"name": "ci-bot", "days": 30, "level": "analyst"}, _АДМ))
    assert ex.value.status_code == 422
    for тело in ({"name": "ci-bot", "department": "audit", "days": 30, "level": "admin"},    # не admin
                 {"name": "ci-bot", "department": "audit", "level": "analyst"},               # срок обязателен
                 {"name": "ci-bot", "department": "audit", "level": "analyst", "days": 366},   # ≤ года
                 {"name": "ci-bot", "department": "*", "level": "analyst", "days": 30},
                 {"name": "ci-bot", "department": "no-such", "level": "analyst", "days": 30}):
        with pytest.raises(HTTPException) as ex:
            asyncio.run(routes.client_create(тело, _АДМ))
        assert ex.value.status_code == 422, тело
    with pytest.raises(HTTPException) as ex:     # заводит только admin
        asyncio.run(routes.client_create(_ЗАКАЗ, {**МГР, "sub": "u-мгр"}))
    assert ex.value.status_code == 403
    assert not фейк.клиенты, "при отказе до Keycloak в realm ничего не пишется"

    out = asyncio.run(routes.client_create(_ЗАКАЗ, _АДМ))
    до = (date.today() + timedelta(days=30)).isoformat()
    assert out["client_id"] == "mcp-ci-bot" and out["secret"].startswith("sk-")
    assert (out["department"], out["level"], out["till"]) == ("audit", "analyst", до)
    акк = фейк.сервис("mcp-ci-bot")
    атр = акк["attributes"]
    assert (атр["department"], атр["until"], атр["created_by_sub"]) == (["audit"], [до], ["u-адм"])
    assert фейк.роли_юзера[акк["id"]] == ["analyst"], "роль создателя (admin) сервис-аккаунту не копируется"
    assert any("/protocol-mappers/models" in з[1] for з in фейк.зовомо), "маппер отдела не создан"
    # витрина клиентов: отдел, уровень и срок читаются из realm сразу (кэш сброшен)
    ряды = asyncio.run(routes.clients(МГР))["clients"]
    assert [(р["client_id"], р["department"], р["level"], р["till"]) for р in ряды] == [("mcp-ci-bot", "audit", "analyst", до)]
    # субъект вида service — отдельный список; в людях сервис-аккаунтов нет
    svc = asyncio.run(subjects.services())
    assert [s["client_id"] for s in svc] == ["mcp-ci-bot"] and svc[0]["level"] == "analyst" and svc[0]["id"] == акк["id"]
    assert [u["username"] for u in asyncio.run(subjects.users())] == ["admin"]
    with pytest.raises(HTTPException) as ex:     # дубль имени — 409
        asyncio.run(routes.client_create(_ЗАКАЗ, _АДМ))
    assert ex.value.status_code == 409


def test_клиент_откатывается_целиком_если_keycloak_не_настроил(monkeypatch):
    from fastapi import HTTPException

    фейк = _kc(monkeypatch)
    фейк.сломать = "маппер"
    with pytest.raises(HTTPException) as ex:
        asyncio.run(routes.client_create(_ЗАКАЗ, _АДМ))
    assert ex.value.status_code == 502 and "удалён" in ex.value.detail
    assert not фейк.клиенты, "недонастроенный клиент остался в realm"
    assert [з[0] for з in фейк.зовомо].count("DELETE") == 1
    # роли «analyst» нет в realm — тот же откат
    фейк = _kc(monkeypatch)
    фейк.сломать = "роли"
    with pytest.raises(HTTPException) as ex:
        asyncio.run(routes.client_create(_ЗАКАЗ, _АДМ))
    assert ex.value.status_code == 502 and not фейк.клиенты


def test_отзыв_клиента_отключает_аккаунт_и_действует_сразу(monkeypatch):
    """G8: отзыв = сервис-аккаунт отключается в realm; открытая сессия клиента доживает до
    ближайшего вызова — запись читается на каждый вызов, кэш realm сброшен сразу."""
    from datetime import date, timedelta

    from fastapi import HTTPException

    from server.rights import subjects
    фейк = _kc(monkeypatch)
    asyncio.run(routes.client_create(_ЗАКАЗ, _АДМ))
    u = {"service": "ci-bot", "sub": фейк.сервис("mcp-ci-bot")["id"], "name": "service-account-mcp-ci-bot"}
    uc = dict(u)
    assert asyncio.run(mcp_server._клиент_допущен(uc)) == "" and uc["department"] == "audit"   # отдел из realm
    with pytest.raises(HTTPException) as ex:     # причина обязательна
        asyncio.run(routes.client_revoke("mcp-ci-bot", {"reason": "  "}, _АДМ))
    assert ex.value.status_code == 422
    with pytest.raises(HTTPException) as ex:     # только admin
        asyncio.run(routes.client_revoke("mcp-ci-bot", {"reason": "тест"}, МГР))
    assert ex.value.status_code == 403
    assert asyncio.run(routes.client_revoke("mcp-ci-bot", {"reason": "секрет утёк"}, _АДМ))["enabled"] is False
    assert "отключён" in asyncio.run(mcp_server._клиент_допущен(dict(u)))
    with pytest.raises(HTTPException) as ex:     # токен отозванному не выдаём
        asyncio.run(routes.client_token("mcp-ci-bot", _АДМ))
    assert ex.value.status_code == 410
    # срок: аккаунт вчерашнего дня не допущен, даже включённый
    акк = фейк.сервис("mcp-ci-bot")
    акк["enabled"] = True
    акк["attributes"]["until"] = [(date.today() - timedelta(days=1)).isoformat()]
    subjects.invalidate()        # правка руками в Keycloak видна шлюзу в пределах TTL кэша realm (30 с)
    assert "срок" in asyncio.run(mcp_server._клиент_допущен(dict(u)))
    # нет записи в realm — клиент отозван
    assert "не найден" in asyncio.run(mcp_server._клиент_допущен({"service": "x", "sub": "нет-такого"}))


def test_токен_платформы_через_client_credentials(monkeypatch):
    фейк = ФейкКК()
    фейк.клиенты.append({"clientId": "mcp-ci-bot", "id": "uuid-1", "enabled": True})
    os.environ["KC_ADMIN_PASS"] = "test"
    monkeypatch.setattr("server.kc_admin.configured", lambda: True)
    monkeypatch.setattr("server.kc_admin.realm", lambda: "abop")
    monkeypatch.setattr("server.kc_admin.base", lambda: "http://kc")
    monkeypatch.setattr(routes.kc_admin, "call", фейк.call, raising=False)

    class _R:
        status_code = 200
        def json(self):
            return {"access_token": "tok-1", "token_type": "Bearer", "expires_in": 300}

    class _C:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, data=None):
            assert "client_credentials" in (data or {}).get("grant_type", "")
            self.url = url
            return _R()

    monkeypatch.setattr("httpx.AsyncClient", _C)
    out = asyncio.run(routes.client_token("mcp-ci-bot", АДМ))
    assert out["access_token"] == "tok-1" and out["expires_in"] == 300
    # секрет наружу не отдаётся — только токен
    assert "secret" not in out and "value" not in out


def test_без_kc_admin_честный_отказ(monkeypatch):
    os.environ.pop("KC_ADMIN_PASS", None)
    monkeypatch.setattr("server.kc_admin.configured", lambda: False)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as ex:
        asyncio.run(routes.clients(АДМ))
    assert ex.value.status_code == 501


# ── привязки тулов к шлюзу (решение владельца 11.12): дефолт — весь отдел, нарезка до тула ──

from server import mcp_registry  # noqa: E402

СЕРВЕРЫ = [
    {"id": "erp-tools", "status": "approved", "scope": ["audit"], "title": "ERP",
     "tools": [{"name": "search"}, {"name": "проводка"}]},
    {"id": "docs", "status": "approved", "scope": [], "title": "Документы",
     "tools": [{"name": "get"}]},
]


@pytest.fixture(autouse=True)
def _реестр(monkeypatch):
    mcp_registry._MEM.clear()
    mcp_registry._CACHE.clear()
    mcp_server._ЖУРНАЛ.clear()
    for с in СЕРВЕРЫ:
        mcp_registry._MEM[с["id"]] = dict(с)
    asyncio.run(mcp_registry.обновить_кэш())
    yield
    mcp_registry._MEM.clear()
    mcp_registry._CACHE.clear()
    mcp_server._ЖУРНАЛ.clear()


def test_дефолт_без_привязок_весь_отдел(monkeypatch):
    """Нет поля tools — шлюз наследует все тулы отдела: конверт отдела не сужается сам."""
    _фейковый_кто(МГР, monkeypatch)
    ответ = asyncio.run(_тул({"id": "gw-9", "name": "раб", "department": "audit", "tier": "M"},
                             "mcp_servers", None))
    assert '"erp-tools"' in ответ and '"проводка"' in ответ and '"docs"' in ответ


def test_нарезка_точна_до_тула(monkeypatch):
    """tools задан — витрина только привязанное; непривязанный тул НЕ существует, даже
    если сервер утверждён для отдела. Отказ честным текстом + запись в журнал."""
    зовомо: list[tuple] = []

    async def _фейк(полное, args, *, family="", actor=""):
        зовомо.append((полное, family, actor))
        return '{"ok": true}'

    monkeypatch.setattr("server.mcp_client.вызвать_по_имени", _фейк)
    _фейковый_кто(МГР, monkeypatch)
    шлюз = {"id": "gw-10", "name": "узкий", "department": "audit", "tier": "M",
            "tools": [{"server": "erp-tools", "tool": "search"}]}
    витрина = asyncio.run(_тул(шлюз, "mcp_servers", None))
    assert '"search"' in витрина and '"проводка"' not in витрина and '"docs"' not in витрина
    ок = asyncio.run(_тул(шлюз, "mcp_tool", {"сервер": "erp-tools", "тул": "search"}))
    assert зовомо and зовомо[-1][0] == "mcp:erp-tools:search"
    отказ = asyncio.run(_тул(шлюз, "mcp_tool", {"сервер": "erp-tools", "тул": "проводка"}))
    assert "не привязан" in отказ and "erp-tools:search" in отказ
    журнал = mcp_server.журнал_шлюза("gw-10")
    assert журнал[0]["ok"] is False and "нет привязки" in журнал[0]["note"]
    assert журнал[1]["ok"] is True and журнал[1]["tool"] == "search"


def test_put_привязки_валидируется_реестром():
    """Только тулы утверждённого сервера, открытого отделу шлюза: неутверждённый/чужой
    для шлюза не существует — как на вызове. Тул без discover — 422."""
    from fastapi import HTTPException
    ш = _создать(имя="привязки", отдел="audit", тир="M")
    gid = ш["gateway"]["id"]
    # нормальная привязка
    out = asyncio.run(routes.gateway_tools(gid, {"tools": [{"server": "erp-tools", "tool": "search"}]},
                                            МГР, None))
    assert out["наследует_отдел"] is False and out["gateway"]["tools"][0]["tool"] == "search"
    # тул не из discover
    with pytest.raises(HTTPException) as ex1:
        asyncio.run(routes.gateway_tools(gid, {"tools": [{"server": "erp-tools", "tool": "нет-такого"}]},
                                         МГР, None))
    assert ex1.value.status_code == 422 and "нет на сервере" in ex1.value.detail
    # сервер вне scope отдела шлюза (docs без scope виден всем — берём закрытый):
    mcp_registry._MEM["закрытый"] = {"id": "закрытый", "status": "approved", "scope": ["finance"],
                                     "tools": [{"name": "x"}]}
    with pytest.raises(HTTPException) as ex2:
        asyncio.run(routes.gateway_tools(gid, {"tools": [{"server": "закрытый", "tool": "x"}]},
                                         МГР, None))
    assert ex2.value.status_code == 422 and "недоступен для отдела" in ex2.value.detail
    # manager чужого отдела — 403
    ш2 = _создать(имя="чужой", отдел="finance", тир="M", u=АДМ)
    with pytest.raises(HTTPException) as ex3:
        asyncio.run(routes.gateway_tools(ш2["gateway"]["id"], {"tools": []}, МГР, None))
    assert ex3.value.status_code == 403


def test_сброс_к_наследованию_и_аудит(monkeypatch):
    """Пустой список = весь отдел: поле уходит из записи, аудит mcp.unbind."""
    записано: list[tuple] = []

    async def _аудит(кто, что, объект, детали=None, **kw):
        записано.append((что, объект))

    monkeypatch.setattr("server.audit_store.record", _аудит)
    ш = _создать(имя="сброс", отдел="audit", тир="M")
    gid = ш["gateway"]["id"]
    asyncio.run(routes.gateway_tools(gid, {"tools": [{"server": "docs", "tool": "get"}]}, МГР, None))
    assert "mcp.bind" in [з[0] for з in записано]
    out = asyncio.run(routes.gateway_tools(gid, {"tools": []}, МГР, None))
    assert out["наследует_отдел"] is True and "tools" not in out["gateway"]
    assert "mcp.unbind" in [з[0] for з in записано]
    в_сторе = asyncio.run(routes.gateways(МГР))["gateways"]
    assert "tools" not in в_сторе[0]


def test_режим_только_выбранные_ноль_это_ноль(monkeypatch):
    """Д3: tools_mode=selected с пустым списком — доступ ЗАКРЫТ, а не «весь отдел».
    Снятие всех галочек не расширяет доступ: витрина пуста, любой вызов — отказ."""
    _фейковый_кто(МГР, monkeypatch)
    шлюз = {"id": "gw-21", "name": "закрытый", "department": "audit", "tier": "M",
            "tools_mode": "selected", "tools": []}
    витрина = asyncio.run(_тул(шлюз, "mcp_servers", None))
    assert "erp-tools" not in витрина and "docs" not in витрина
    отказ = asyncio.run(_тул(шлюз, "mcp_tool", {"сервер": "erp-tools", "тул": "search"}))
    assert "не привязан" in отказ


def test_новый_тул_наследуют_только_режим_все(monkeypatch):
    """Д3: тул, появившийся в реестре ПОСЛЕ настройки, виден режиму «все» и невидим
    «только выбранным» — новый инструмент не расширяет чужую витрину молча."""
    _фейковый_кто(МГР, monkeypatch)
    нарезка = {"id": "gw-22", "name": "точный", "department": "audit", "tier": "M",
               "tools_mode": "selected", "tools": [{"server": "erp-tools", "tool": "search"}]}
    широкий = {"id": "gw-23", "name": "широкий", "department": "audit", "tier": "M"}
    mcp_registry._MEM["erp-tools"]["tools"].append({"name": "новый-тул"})
    asyncio.run(mcp_registry.обновить_кэш())
    try:
        в_нарезке = asyncio.run(_тул(нарезка, "mcp_servers", None))
        в_широком = asyncio.run(_тул(широкий, "mcp_servers", None))
        assert '"новый-тул"' not in в_нарезке and '"search"' in в_нарезке
        assert '"новый-тул"' in в_широком
    finally:
        mcp_registry._MEM["erp-tools"]["tools"] = [dict(t) for t in СЕРВЕРЫ[0]["tools"]]
        asyncio.run(mcp_registry.обновить_кэш())


def test_put_режимы_tools_mode():
    """PUT с tools_mode: selected сохраняет даже пустой список (осознанный ноль),
    all стирает привязки; без режима — прежняя семантика 11.12."""
    ш = _создать(имя="режимы", отдел="audit", тир="M")
    gid = ш["gateway"]["id"]
    out = asyncio.run(routes.gateway_tools(
        gid, {"tools_mode": "selected", "tools": []}, МГР, None))
    assert out["tools_mode"] == "selected" and out["gateway"]["tools"] == []
    assert out["наследует_отдел"] is False
    в_сторе = asyncio.run(routes.gateways(МГР))["gateways"]
    assert в_сторе[0].get("tools_mode") == "selected" and в_сторе[0].get("tools") == []
    out2 = asyncio.run(routes.gateway_tools(gid, {"tools_mode": "all", "tools": []}, МГР, None))
    assert out2["tools_mode"] == "all" and "tools" not in out2["gateway"]
    out3 = asyncio.run(routes.gateway_tools(
        gid, {"tools": [{"server": "erp-tools", "tool": "search"}]}, МГР, None))
    assert out3["tools_mode"] == "selected", "нарезка без режима — это и есть «только выбранные»"


def test_журнал_шлюза_ручка_и_гейт(monkeypatch):
    _фейковый_кто(МГР, monkeypatch)
    шлюз = {"id": "gw-11", "name": "ж", "department": "audit", "tier": "M",
            "tools": [{"server": "erp-tools", "tool": "search"}]}

    async def _фейк(полное, args, *, family="", actor=""):
        return '{"ok": true}'

    monkeypatch.setattr("server.mcp_client.вызвать_по_имени", _фейк)
    asyncio.run(_тул(шлюз, "mcp_tool", {"сервер": "erp-tools", "тул": "search"}))
    asyncio.run(_тул(шлюз, "mcp_tool", {"сервер": "erp-tools", "тул": "проводка"}))
    ш = _создать(имя="журнал", отдел="audit", тир="M")
    gid = ш["gateway"]["id"]
    mcp_server._ЖУРНАЛ[gid] = mcp_server._ЖУРНАЛ["gw-11"]
    j = asyncio.run(routes.gateway_journal(gid, МГР))
    assert len(j["journal"]) == 2 and j["journal"][0]["ok"] is False
    j_аналитик = asyncio.run(routes.gateway_journal(gid, АНЛ))   # свой отдел — виден
    assert len(j_аналитик["journal"]) == 2
    from fastapi import HTTPException
    # чужой шлюз аналитику — 403
    ш2 = _создать(имя="чужой журнал", отдел="finance", тир="M", u=АДМ)
    with pytest.raises(HTTPException) as ex2:
        asyncio.run(routes.gateway_journal(ш2["gateway"]["id"], АНЛ))
    assert ex2.value.status_code == 403
    with pytest.raises(HTTPException) as ex3:
        asyncio.run(routes.gateway_journal("gw-нет", МГР))
    assert ex3.value.status_code == 404


def test_перемонт_привязки_живьём():
    os.environ["ABOP_MCP"] = "1"
    from starlette.applications import Starlette
    app = Starlette()

    class _R:   # request-двойник: ручке нужен .app для живого перемонта
        pass
    _R.app = app
    ш = _создать(имя="перемонт", отдел="audit", тир="M", u=МГР)
    gid = ш["gateway"]["id"]
    asyncio.run(mcp_server.смонтировать_шлюз(app, ш["gateway"]))
    assert gid in mcp_server._ПОДПРИЛ
    out = asyncio.run(routes.gateway_tools(
        gid, {"tools": [{"server": "erp-tools", "tool": "search"}]}, МГР, _R()))
    assert out["gateway"]["tools"][0]["tool"] == "search"
    assert gid in mcp_server._ПОДПРИЛ      # перемонтировался, endpoint жив
    пути = [getattr(r, "path", "") for r in app.router.routes]
    assert f"/mcp/{gid}" in пути

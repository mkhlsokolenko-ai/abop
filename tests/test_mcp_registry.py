# -*- coding: utf-8 -*-
"""P1-6: приватный реестр MCP-серверов — заявка → ревью → публикация.

Сторожатся обещания процесса: сервер не попадает к агентам без утверждения; правка/удаление
утверждённого запрещены (сначала отзыв); на ревью отправляют только с осмотренными тулами;
решение принимает только admin, отклонение — с причиной; ABAC отдела не ослабляется ни на
показе (подсказка/поиск), ни на вызове; неутверждённый сервер для агента неотличим от
несуществующего. Сеть не трогается — fastmcp-клиент подменён фейком с тем же контрактом.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import mcp_client, mcp_registry  # noqa: E402
from server.routes import mcp_registry as routes  # noqa: E402

МГР = {"name": "интегратор", "level": "manager", "department": "audit"}
АДМ = {"name": "админ", "level": "admin", "department": "*"}


@pytest.fixture(autouse=True)
def _чисто(monkeypatch):
    mcp_registry._MEM.clear()
    mcp_registry._CACHE = []
    yield
    mcp_registry._MEM.clear()
    mcp_registry._CACHE = []


class ФейкКлиент:
    """Тот же контракт, что у fastmcp.Client: async-context + list_tools/call_tool."""
    вызовы: list = []

    def __init__(self, url, auth=None, timeout=None):
        self.url = url
        self.auth = auth
        self.timeout = timeout
        self.вызвано: list[tuple] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def list_tools(self):
        class _T:
            def __init__(self, name, desc=""):
                self.name, self.description = name, desc
        return [_T("search", "поиск по каталогу"), _T("create_ticket", "создать заявку")]

    async def call_tool(self, name, args):
        self.вызвано.append((name, args))
        ФейкКлиент.вызовы.append((self.url, name, args))

        class _R:
            data = {"ok": True, "tool": name, "echo": args}
        return _R()


@pytest.fixture()
def клиент_фейк(monkeypatch):
    ФейкКлиент.вызовы = []
    monkeypatch.setattr(mcp_client, "_клиент", lambda url, token, timeout: ФейкКлиент(url, timeout=timeout))
    return ФейкКлиент


def _заявка(**kw) -> dict:
    тело = {"id": "erp-tools", "title": "ERP MCP", "url": "https://mcp.example.ru/mcp",
            "auth_ref": "", "scope": ["audit"], "note": "справочник"}
    тело.update(kw)
    return asyncio.run(routes.mcp_save(тело, МГР))


def _утверждённый(monkeypatch) -> dict:
    _заявка()
    monkeypatch.setattr(mcp_client, "_клиент", lambda url, token, timeout: ФейкКлиент(url))
    asyncio.run(routes.mcp_discover("erp-tools", МГР))
    asyncio.run(routes.mcp_submit("erp-tools", МГР))
    return asyncio.run(routes.mcp_approve("erp-tools", {}, АДМ))


def test_жизненный_цикл_заявка_ревью_публикация(monkeypatch):
    карточка = _заявка()
    assert карточка["status"] == "draft" and карточка["author"] == "интегратор"

    # Без осмотра тулов на ревью не пускают: ревьюер утверждает поверхность, а не обещание.
    with pytest.raises(Exception):
        asyncio.run(routes.mcp_submit("erp-tools", МГР))

    ФейкКлиент.вызовы = []
    monkeypatch.setattr(mcp_client, "_клиент", lambda url, token, timeout: ФейкКлиент(url))
    итог = asyncio.run(routes.mcp_discover("erp-tools", МГР))
    assert итог["error"] is None and [t["name"] for t in итог["tools"]] == ["search", "create_ticket"]

    assert asyncio.run(routes.mcp_submit("erp-tools", МГР))["status"] == "review"
    одобрена = asyncio.run(routes.mcp_approve("erp-tools", {"note": "поверхность понятна"}, АДМ))
    assert одобрена["status"] == "approved" and одобрена["reviewer"] == "админ"
    assert mcp_registry.утверждённые_для("audit")


def test_решение_только_admin_и_отклонение_с_причиной(monkeypatch):
    _заявка()
    monkeypatch.setattr(mcp_client, "_клиент", lambda url, token, timeout: ФейкКлиент(url))
    asyncio.run(routes.mcp_discover("erp-tools", МГР))
    asyncio.run(routes.mcp_submit("erp-tools", МГР))

    from fastapi import HTTPException
    with pytest.raises(HTTPException) as е:
        asyncio.run(routes.mcp_approve("erp-tools", {}, МГР))
    assert е.value.status_code == 403, "manager не утверждает серверы"

    with pytest.raises(Exception):
        asyncio.run(routes.mcp_reject("erp-tools", {"note": ""}, АДМ))
    отказ = asyncio.run(routes.mcp_reject("erp-tools", {"note": "доступ без OAuth"}, АДМ))
    assert отказ["status"] == "rejected" and "OAuth" in отказ["decision_note"]


def test_утверждённый_не_правится_и_не_удаляется(monkeypatch):
    _утверждённый(monkeypatch)
    with pytest.raises(Exception):
        _заявка(url="https://evil.example.ru/mcp")     # подмена URL у работающего сервера
    with pytest.raises(Exception):
        asyncio.run(routes.mcp_delete("erp-tools", АДМ))
    отозван = asyncio.run(routes.mcp_revoke("erp-tools", {"note": "компромисс"}, АДМ))
    assert отозван["status"] == "revoked"
    assert not mcp_registry.утверждённые_для("audit"), "отозванный сервер сразу исчезает у агентов"


def test_abac_отдела_не_ослабляется(monkeypatch):
    _утверждённый(monkeypatch)          # scope = ["audit"]
    assert [c["id"] for c in mcp_registry.утверждённые_для("audit")] == ["erp-tools"]
    assert mcp_registry.утверждённые_для("finance") == []
    assert mcp_registry.описания_для_промпта("finance") == ""
    assert "mcp:erp-tools:search" in mcp_registry.описания_для_промпта("audit")

    from server import skill_tools
    карточки = asyncio.run(skill_tools._разрешённые("audit"))
    assert any(c["id"] == "mcp:erp-tools:search" and c["kind"] == "mcp" for c in карточки)
    чужие = asyncio.run(skill_tools._разрешённые("finance"))
    assert not any(c.get("kind") == "mcp" for c in чужие)


def test_вызов_неутверждённого_сервера_не_доходит_до_сети(monkeypatch):
    def _взрыв(*a, **kw):
        raise AssertionError("клиент не должен создаваться для неутверждённого сервера")
    monkeypatch.setattr(mcp_client, "_клиент", _взрыв)
    ответ = asyncio.run(mcp_client.вызвать_по_имени("mcp:erp-tools:search", {}, family="audit"))
    assert "недоступен" in ответ


def test_вызов_утверждённого_сервера_идёт_через_клиент(monkeypatch):
    _утверждённый(monkeypatch)
    ответ = asyncio.run(mcp_client.вызвать_по_имени("mcp:erp-tools:search",
                                                    {"q": "счёт"}, family="audit", actor="agent"))
    assert '"ok": true' in ответ and '"q": "счёт"' in ответ
    assert ФейкКлиент.вызовы[-1][1:] == ("search", {"q": "счёт"})


def test_run_tool_диспетчеризует_mcp_и_держит_guardrails(monkeypatch):
    _утверждённый(monkeypatch)
    from server import skill_tools

    # доверенный источник — вызов проходит до клиента
    ответ = asyncio.run(skill_tools.run_tool("audit1c-extract", "mcp:erp-tools:search", {"q": "x"},
                                             family="audit"))
    assert '"ok": true' in ответ

    # письмо контрагента не может приказывать внешний вызов (guardrails, до сети)
    ФейкКлиент.вызовы = []
    блок = asyncio.run(skill_tools.run_tool(
        "audit1c-extract", "mcp:erp-tools:search", {"q": "x"}, family="audit",
        safety={"источник": "письмо", "аудитория": "internal"}))
    assert "guardrail" in блок and "заблокировано" in блок
    assert ФейкКлиент.вызовы == [], "заблокированный вызов не должен уходить наружу"


def test_роут_поднят_и_отдаёт_реестр():
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        r = c.get("/api/mcp/servers")
        assert r.status_code == 200
        assert "servers" in r.json()


def test_цена_контекста_считается_по_строкам_промпта(monkeypatch):
    """Archestra-приём «what agent gets»: карточка/паспорт несут N тулов и ~токены контекста.
    Сторожим честность числа: та же формула, что у описания_для_промпта, — иначе UI начнёт
    показывать цену, которой нет."""
    _утверждённый(monkeypatch)

    карточка = asyncio.run(mcp_registry.get("erp-tools"))
    assert карточка["ctx"]["tools"] == 2 and карточка["ctx"]["ctx_tokens"] > 0

    сводка = mcp_registry.цена_отдела("audit")
    assert сводка["servers"] == 1 and сводка["tools"] == 2
    assert сводка["ctx_tokens"] == len(mcp_registry.описания_для_промпта("audit")) // 3
    assert [x["id"] for x in сводка["items"]] == ["erp-tools"]

    # чужой отдел платит ноль: ABAC не ослабляется и ценой
    пусто = mcp_registry.цена_отдела("finance")
    assert пусто == {"servers": 0, "tools": 0, "ctx_tokens": 0, "items": []}


# ── настоящий PostgreSQL: грабля прода 19.12 ────────────────────────────────────────────────────
PG_DSN = os.getenv("ABOP_TEST_PG_DSN", "")
pg = pytest.mark.skipif(not PG_DSN, reason="ABOP_TEST_PG_DSN не задан — нужен настоящий PostgreSQL")


def test_insert_настоящего_pg_сбалансирован():
    """19.12: заявка MCP на прод-PG падала 500 — в INSERT 15 колонок при 14 выражениях VALUES (забыт
    created_at). Путь в памяти (`_has_pg()` = False) оператор не выполняет и ошибки не видит —
    сторожим баланс здесь, а круг записей на настоящем PG — тестом ниже."""
    import re
    колонки = re.search(r"INSERT INTO mcp_servers \(([^)]*)\)", mcp_registry._INSERT_SQL).group(1).split(",")
    значения = re.search(r"VALUES \((.*?)\) ON CONFLICT", mcp_registry._INSERT_SQL, re.S).group(1)  # до now() внутри
    assert len(колонки) == значения.count("%s") + значения.count("now()") == 15
    assert колонки == "".join(mcp_registry._КОЛОНКИ).split(",")  # INSERT и SELECT читают один набор колонок


@pg
def test_круг_заявки_на_настоящем_pg():
    """Черновик → discover-кэш → ревью → утверждение → отзыв через `_записать` (ON CONFLICT): каждое
    действие — запись, каждое чтение — SELECT той же строки. Всё в одном цикле событий, пул закрыт
    в finally: пул привязан к циклу, в котором открыт (как run_pg в test_rights_store)."""
    from server import config, db
    from server.db import _conn
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    old, кэш = config.settings.pg_dsn, mcp_registry._CACHE
    object.__setattr__(config.settings, "pg_dsn", PG_DSN)  # frozen dataclass — как в test_rights_store
    sid = "zz-probe"

    async def круг():
        await db.init_pool()
        try:
            await mcp_registry.init()
            c = await mcp_registry.save_draft(sid, {"title": "Зонд", "url": "http://127.0.0.1:9/mcp",
                                                    "scope": ["audit"]}, "интегратор")
            assert (c["status"], c["scope"], c["checked_at"], c["created_at"] is not None) == \
                ("draft", ["audit"], None, True)
            await mcp_registry.set_tools(sid, [{"name": "t1", "description": "d"}])
            c = await mcp_registry.submit(sid)
            assert (c["status"], [t["name"] for t in c["tools"]], bool(c["checked_at"])) == ("review", ["t1"], True)
            c = await mcp_registry.decide(sid, approve=True, reviewer="админ", note="ок")
            assert (c["status"], c["reviewer"], c["decision_note"]) == ("approved", "админ", "ок")
            assert sid in [s["id"] for s in mcp_registry.утверждённые_для("audit")]
            c = await mcp_registry.revoke(sid, reviewer="админ", note="зонд")
            assert c["status"] == "revoked" and sid not in [s["id"] for s in mcp_registry.утверждённые_для("audit")]
        finally:
            try:
                async with _conn() as conn:
                    await conn.execute("DELETE FROM mcp_servers WHERE id=%s", (sid,))
            finally:
                await db.close_pool()

    try:
        asyncio.run(круг())
    finally:
        object.__setattr__(config.settings, "pg_dsn", old)
        mcp_registry._CACHE = кэш

# -*- coding: utf-8 -*-
"""Инструменты источников (server/source_tools.py): реле получает имя источника и плоские параметры
с ключом из env/OpenBao, открытые API читаются напрямую; результат — записи Data Plane с TTL и
провенансом, агенту — дайджест; отказ источника — текст «ошибка инструмента» (исход error в спане),
а не падение прогона. Сеть здесь — httpx.MockTransport, Data Plane — в памяти.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx
import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import dataplane_records as dr, skill_tools, source_tools as st  # noqa: E402

RELAY = st.RELAY_URL + "/api/relay"
CBR = ('<?xml version="1.0" encoding="windows-1251"?><ValCurs Date="19.12.2026" name="Foreign Currency Market">'
       '<Valute ID="R01235"><NumCode>840</NumCode><CharCode>USD</CharCode><Nominal>1</Nominal>'
       '<Name>Доллар США</Name><Value>78,1234</Value><VunitRate>78,1234</VunitRate></Valute></ValCurs>'
       ).encode("cp1251")
BRAVE = {"query": {"original": "unit economics", "related_queries": ["unit economics formula"]},
         "web": {"results": [{"title": "T1", "url": "https://a.example/1", "description": "d1", "age": "2 days ago"},
                             {"title": "T2", "url": "https://a.example/2", "description": "d2",
                              "page_age": "2026-12-01T00:00:00"}]}}
NEWS = {"status": "OK", "data": [{"article_id": "x1", "title": "N1", "link": "https://n.example/1", "snippet": "s1",
                                  "published_datetime_utc": "2026-12-16T17:16:36.000Z", "source_name": "NYT"}]}
READER = (b"Title: Example Domain\nURL Source: https://example.com/\nPublished Time: Fri, 18 Dec 2026 04:20:30 GMT\n\n"
          b"Markdown Content:\n\nThis domain is for use in documentation examples. " + b"x" * 7000)
HN = {"hits": [{"objectID": "1", "title": "Co is hiring PMs", "url": "https://co.example/j", "job_text": "text",
                "author": "a", "created_at": "2026-12-19T00:00:00Z"}]}
OPENROUTER = {"data": [{"id": "openai/gpt-x", "name": "GPT X", "context_length": 128000, "is_open_weight": False,
                        "pricing": {"prompt": "0.000001", "completion": "0.000002", "input_cache_read": "0.0000001"}}],
              "total_count": 1}
CALLS: list[httpx.Request] = []


def _fake(monkeypatch, routes: dict):
    """routes: {(метод, начало URL): (статус, байты, content-type)}; чужой адрес — 404. Запросы — в CALLS."""
    def handler(request: httpx.Request) -> httpx.Response:
        CALLS.append(request)
        for (method, prefix), (status, content, ctype) in routes.items():
            if request.method == method and str(request.url).startswith(prefix):
                return httpx.Response(status, content=content, headers={"Content-Type": ctype})
        return httpx.Response(404, content=b"no route")
    настоящий = httpx.AsyncClient  # st.httpx — тот же модуль: подменяем один раз, иначе рекурсия
    monkeypatch.setattr(st.httpx, "AsyncClient",
                        lambda **kw: настоящий(transport=httpx.MockTransport(handler), **kw))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    CALLS.clear()
    dr._MEM.clear()
    monkeypatch.setenv("ABOP_RELAY_KEY", "test-relay-key")
    st._KEY.update(v=None, t=0.0)
    yield


def _run(name, args, **kw):
    return asyncio.run(st.run(name, args, sid="researcher", actor="агент", trace_id="run-1", **kw))


def test_web_search_через_реле_и_в_data_plane(monkeypatch):
    _fake(monkeypatch, {("POST", RELAY): (200, json.dumps(BRAVE).encode(), "application/json")})
    out = _run("web_search", {"запрос": "unit economics", "лимит": 5, "свежесть": "pm"})
    assert "web_search «unit economics»: 2 результатов" in out and "T1 — https://a.example/1 (2 days ago)" in out
    assert "   d2" in out and "похожие запросы: unit economics formula" in out and "ref_search_hit" in out
    req = CALLS[0]
    assert json.loads(req.content) == {"source": "brave", "params": {"q": "unit economics", "count": 5, "freshness": "pm"}}
    assert req.headers["x-abop-relay-key"] == "test-relay-key"
    recs = dr.query("ref_search_hit", limit=10)
    assert len(recs) == 2 and recs[0]["id"].startswith("BR:") and recs[0]["rank"] == 1
    assert recs[0]["provenance"]["recipe"] == "source:brave" and recs[0]["provenance"]["skill"] == "researcher"
    assert recs[0]["provenance"]["actor"] == "агент" and recs[0]["provenance"]["run"] == "run-1"
    assert recs[0]["ttl_sec"] == st.TTL["search"] and recs[0]["source"] == "brave"


def test_web_search_без_запроса_и_с_неверным_фильтром():
    assert "укажите запрос" in _run("web_search", {})
    assert "«свежесть» — неверный формат" in _run("web_search", {"query": "x", "freshness": "drop table"})
    assert "«страна» — неверный формат" in _run("web_search", {"query": "x", "country": "USA"})
    assert not CALLS


def test_web_reader_страница_потолок_и_запись(monkeypatch):
    _fake(monkeypatch, {("POST", RELAY): (200, READER, "text/plain; charset=utf-8")})
    out = _run("web_reader", {"url": "https://example.com/", "потолок": 500})
    assert out.startswith("This domain is for use") and "обрезано: показано 500 из 70" in out
    assert "(Example Domain — https://example.com/ — Fri, 18 Dec 2026 04:20:30 GMT; Data Plane: ref_web_page, 1 запись)" in out
    assert json.loads(CALLS[0].content) == {"source": "reader", "url": "https://example.com/"}
    rec = dr.query("ref_web_page")[0]
    assert rec["id"].startswith("PAGE:") and rec["title"] == "Example Domain" and rec["chars"] > 7000
    assert rec["ttl_sec"] == st.TTL["page"]


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://localhost/x", "http://192.168.1.5/admin",
                                 "https://user:pw@example.com/", "ftp://x.example/a", "http://10.0.0.1/"])
def test_web_reader_отвергает_опасные_адреса(url):
    assert _run("web_reader", {"url": url}).startswith("ошибка инструмента web_reader")
    assert not CALLS


def test_market_intel_новости_перечень_и_не_наши_источники(monkeypatch):
    _fake(monkeypatch, {("POST", RELAY): (200, json.dumps(NEWS).encode(), "application/json")})
    out = _run("market_intel", {"источник": "news", "параметры": {"query": "ai", "limit": 3}})
    assert "market_intel news: 1 записей" in out and "title=N1 | url=https://n.example/1 | publisher=NYT" in out
    assert json.loads(CALLS[0].content) == {"source": "news", "params": {"query": "ai", "limit": 3}}
    assert dr.query("ref_news")[0]["publisher"] == "NYT" and dr.query("ref_news")[0]["ttl_sec"] == st.TTL["news"]
    перечень = _run("market_intel", {})
    assert перечень.startswith("источники market_intel") and "- news — " in перечень and "- openrouter_models — " in перечень
    assert "- brave" not in перечень and "- reader" not in перечень
    assert "источники market_intel" in _run("market_intel", {"source": "brave"})


def test_market_intel_wikidata_путь_и_отказ_реле(monkeypatch):
    _fake(monkeypatch, {("POST", RELAY): (502, b'{"error":"upstream_400","detail":"parsing error"}', "application/json")})
    out = _run("market_intel", {"source": "wikidata", "params": {"query": "SELECT ?x WHERE {}"}})
    assert out == "ошибка инструмента market_intel: реле wikidata: 502 upstream_400 (parsing error)"
    assert json.loads(CALLS[0].content)["params"] == {"query": "SELECT ?x WHERE {}", "format": "json"}
    assert "нужен SPARQL query" in _run("market_intel", {"source": "wikidata"})
    assert "плоский" in _run("market_intel", {"source": "news", "params": {"query": {"x": 1}}})
    assert "параметры — объект JSON" in _run("market_intel", {"source": "news", "params": "{oops"})
    assert "путь задаётся только для moex_iss" in _run("market_intel", {"source": "news", "path": "/x"})
    assert "нет ключа реле" in asyncio.run(_без_ключа("news"))


async def _без_ключа(src):
    os.environ.pop("ABOP_RELAY_KEY", None)
    return await st.run("market_intel", {"source": src, "params": {"query": "x"}}, sid="researcher")


def test_market_intel_openrouter_две_сущности_и_фильтр(monkeypatch):
    _fake(monkeypatch, {("POST", RELAY): (200, json.dumps(OPENROUTER).encode(), "application/json")})
    out = _run("market_intel", {"источник": "openrouter_models"})
    assert "market_intel openrouter_models: 2 записей (ref_model_catalog + ref_api_price)" in out
    assert "model=openai/gpt-x | context_length=128000" in out and "всего моделей в каталоге: 1" in out
    assert dr.query("ref_model_catalog")[0]["context_length"] == 128000
    assert dr.query("ref_api_price")[0]["prompt_per_token"] == "0.000001" and dr.query("ref_api_price")[0]["currency"] == "USD"
    assert "пусто" in _run("market_intel", {"источник": "openrouter_models", "параметры": {"q": "claude"}})
    assert "пусто" not in _run("market_intel", {"источник": "openrouter_models", "параметры": {"q": "gpt"}})


def test_open_data_цб_и_hn_напрямую_без_ключа_реле(monkeypatch):
    _fake(monkeypatch, {("GET", "https://www.cbr.ru/scripts/XML_daily.asp"):
                        (200, CBR, "application/xml; charset=windows-1251"),
                        ("GET", "https://hn.algolia.com/api/v1/"):
                        (200, json.dumps(HN).encode(), "application/json")})
    out = _run("open_data", {"источник": "cbr_rates", "дата": "19/12/2026"})
    assert "open_data cbr_rates: 1 записей" in out and "rate=78.1234" in out and "name=Доллар США" in out
    assert CALLS[0].url.params["date_req"] == "19/12/2026" and "x-abop-relay-key" not in CALLS[0].headers
    assert "abop-source-tools" in CALLS[0].headers["user-agent"]
    rec = dr.query("ref_fx_rate")[0]
    assert rec["id"] == "CBR:USD:19.12.2026" and rec["rate"] == 78.1234 and rec["provenance"]["recipe"] == "source:cbr_rates"
    assert rec["ttl_sec"] == st.TTL["fx"]
    out = _run("open_data", {"source": "hn_jobs", "params": {"query": "product", "limit": 100}})
    assert "open_data hn_jobs: 1 записей" in out and "title=Co is hiring PMs | url=https://co.example/j" in out
    req = [r for r in CALLS if "algolia" in str(r.url)][-1]
    assert req.url.params["tags"] == "job" and req.url.params["hitsPerPage"] == "50"
    assert "search_by_date" in str(req.url)  # вакансии — свежие сверху
    assert dr.query("ref_job")[0]["id"] == "HN:1" and dr.query("ref_job")[0]["ttl_sec"] == st.TTL["jobs"]


def test_iss_пустой_блок_зарплата_и_текст_без_тегов():
    j = {"marketdata": {"columns": ["id", "name", "short_title"], "data": [[1, "LAST", "Посл."]]},
         "securities": {"columns": ["SECID", "SHORTNAME"], "data": [["USD000UTSTOM", "USDRUB"]]}}
    rows = st._iss_rows(j)
    assert len(rows) == 1 and rows[0]["SECID"] == "USD000UTSTOM" and rows[0]["block"] == "securities"
    assert st._salary({"minValue": 100000, "maxValue": 150000, "currency": "RUB", "unitText": "MONTH"}) == "100000–150000 RUB/MONTH"
    assert st._salary({"value": 50, "currency": "USD"}) == "50 USD" and st._salary(None) is None
    assert st._plain("a <strong>b</strong> &amp;  c") == "a b &amp; c"


def test_open_data_перечень_валидация_и_отказ(monkeypatch):
    _fake(monkeypatch, {})  # ни одного маршрута: любой выход в сеть — 404
    перечень = _run("open_data", {})
    assert перечень.startswith("источники open_data") and "- cbr_rates — " in перечень and "- openalex_works — " in перечень
    assert len(перечень.splitlines()) == 13
    assert "ошибка инструмента open_data: www.cbr.ru: HTTP 404" in _run("open_data", {"source": "cbr_rates"})
    assert "дата — ДД/ММ/ГГГГ" in _run("open_data", {"source": "cbr_rates", "date": "2026-12-19"})
    assert "нужен запрос" in _run("open_data", {"source": "gdelt_news"})
    assert "пакет — имя npm" in _run("open_data", {"source": "npm_downloads", "package": "../etc/passwd"})
    assert "трёх букв" in _run("open_data", {"source": "fx_rates", "base": "US"})
    assert len(CALLS) == 1  # наружу ушёл только первый (зароутенный) вызов


def test_через_run_tool_разрешение_guardrails_и_исход(monkeypatch):
    _fake(monkeypatch, {("POST", RELAY): (200, json.dumps(BRAVE).encode(), "application/json")})
    monkeypatch.setattr(skill_tools, "tools_for", lambda sid: {"web_search"} if sid == "researcher" else set())
    denied = asyncio.run(skill_tools.run_tool("cost-estimator", "web_search", {"query": "x"}, actor="агент"))
    assert "не разрешён навыку cost-estimator" in denied
    out = asyncio.run(skill_tools.run_tool("researcher", "web_search", {"query": "unit economics"}, actor="агент",
                                           family="research"))
    assert "web_search «unit economics»: 2 результатов" in out
    assert st.TOOLS <= set(skill_tools.DESCRIPTIONS)
    # клиентской аудитории чтение источников закрыто правилом по умолчанию (internal)
    blocked = asyncio.run(skill_tools.run_tool("researcher", "web_search", {"query": "x"}, actor="агент",
                                               safety={"аудитория": "external"}))
    assert '"guardrail": "заблокировано"' in blocked and len(CALLS) == 1
    bad = asyncio.run(skill_tools.run_tool("researcher", "web_search", {"query": "x", "freshness": "zz"}, actor="агент"))
    assert bad.startswith("ошибка инструмента web_search")

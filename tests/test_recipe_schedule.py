# -*- coding: utf-8 -*-
"""Расписания рецептов (заявка pm-001-ref-cron; слово владельца 20.12 «делай все по 1-4 пункту», п. 3).

Справочники отдела наполняются из открытых источников БЕЗ модели: рецепт пакета `ref_fx_rates` читает
daily_json ЦБ, расписание живёт в самом рецепте (`schedule: {cron, tz, enabled}`), тикает планировщик
сервера (server/triggers.py, лидер-лок), ручка `POST /api/data/recipes/{name}/schedule` его правит.
Стор: память — всегда, PG — при `ABOP_TEST_PG_DSN`.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import pathlib
import sys
from fractions import Fraction

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from cli import ape  # noqa: E402
from server import web_api  # noqa: E402

CLIENT = TestClient(web_api.app)
РЕЦЕПТ = ROOT / "verticals" / "product" / "recipes" / "ref_fx_rates.json"
UTC = dt.timezone.utc
URL = "https://www.cbr-xml-daily.ru/daily_json.js"
PG_DSN = os.getenv("ABOP_TEST_PG_DSN", "")
pg = pytest.mark.skipif(not PG_DSN, reason="ABOP_TEST_PG_DSN не задан — нужен настоящий PostgreSQL")

# Вырезка daily_json ЦБ: у иены номинал 100 — курс обязан стать «рублей за 1 единицу base»
_DAILY = {"Date": "2026-12-19T11:30:00+03:00", "PreviousDate": "2026-12-18T11:30:00+03:00",
          "Valute": {"USD": {"ID": "R01235", "NumCode": "840", "CharCode": "USD", "Nominal": 1,
                             "Name": "Доллар США", "Value": 78.1234, "Previous": 77.5},
                     "JPY": {"ID": "R01820", "NumCode": "392", "CharCode": "JPY", "Nominal": 100,
                             "Name": "Японских иен", "Value": 5123.4, "Previous": 5100}}}


class _Ответ:
    def __init__(self, тело: bytes):
        self._т = тело

    def read(self) -> bytes:
        return self._т

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _подменить_сеть(monkeypatch, тело) -> list:
    запросы = []

    def urlopen(req, timeout=0):
        запросы.append(req.full_url)
        return _Ответ(json.dumps(тело).encode("utf-8"))

    monkeypatch.setattr(ape.urllib.request, "urlopen", urlopen)
    return запросы


def _строки():
    return ape.SOURCE_ADAPTERS["fx_rates"]({"kind": "fx_rates", "url": URL})


# ── адаптер ────────────────────────────────────────────────────────────────────────────────────

def test_адаптер_fx_rates_режет_daily_json_цб_на_записи_справочника(monkeypatch):
    запросы = _подменить_сеть(monkeypatch, _DAILY)
    строки = _строки()
    assert запросы == [URL]
    по = {s["base"]: s for s in строки}
    usd, jpy = по["USD"], по["JPY"]
    assert (usd["id"], usd["quote"], usd["rate"], usd["nominal"]) == ("CBR:USD", "RUB", 78.1234, 1)
    assert (jpy["rate"], jpy["nominal"]) == (round(5123.4 / 100, 6), 100)     # рублей за 1 единицу base
    assert (usd["date"], usd["name"], usd["source"], usd["source_url"]) == ("2026-12-19", "Доллар США", "cbr", URL)
    assert usd["synced_at"].endswith("+00:00") and usd["synced_at"][:10]     # момент чтения, UTC
    assert "charcode" not in usd, \
        "с charcode калькулятор читает строку как строку ЦБ «base=RUB» и получает курс валюты к самой себе"


def test_адаптер_fx_rates_не_молчит_на_чужом_ответе(monkeypatch):
    _подменить_сеть(monkeypatch, {"foo": 1})
    with pytest.raises(ValueError, match="Valute"):
        ape.SOURCE_ADAPTERS["fx_rates"]({"kind": "fx_rates"})        # без url — адрес источника по умолчанию
    _подменить_сеть(monkeypatch, {"Valute": {"XXX": {"CharCode": "XXX", "Nominal": 1, "Value": "-"}}})
    with pytest.raises(ValueError, match="ни одной валюты"):
        _строки()


def test_рецепт_пакета_проходит_схему_и_калькулятор_читает_его_записи(monkeypatch):
    from server import common_tools as ct
    _подменить_сеть(monkeypatch, _DAILY)
    спиц = json.loads(РЕЦЕПТ.read_text(encoding="utf-8"))
    for поле in ("recipe", "entity", "schedule", "source", "map", "emit"):
        assert поле in спиц, поле
    assert (спиц["recipe"], спиц["entity"], спиц["source"]["kind"]) == ("ref_fx_rates", "ref_fx_rate", "fx_rates")
    assert спиц["emit"]["ttl_sec"] >= 2 * 86400, "один пропущенный запуск не должен ослепить калькуляторы"
    превью = ape.data_preview(спиц)
    assert (превью["entity"], превью["written"], превью["dropped"], превью["invalid"]) == ("ref_fx_rate", 2, 0, 0), \
        "записи обязаны проходить canonical-схему ref_fx_rate (id, base, quote, rate)"
    usd = next(r for r in превью["records"] if r["base"] == "USD")
    assert isinstance(usd["rate"], float) and isinstance(usd["nominal"], int)
    assert (usd["provenance"]["recipe"], usd["ttl_sec"]) == ("ref_fx_rates", спиц["emit"]["ttl_sec"])
    # та же запись — ребро графа курсов `convert`: USD→RUB напрямую, JPY→USD через рубль
    а, б, к, дата, ид, _ = ct._ребро(usd)
    assert (а, б, float(к), дата, ид) == ("USD", "RUB", 78.1234, "2026-12-19", "CBR:USD")
    monkeypatch.setattr(ct.dr, "query", lambda *a, **k: превью["records"])
    assert ct._курс("JPY", "USD", []) == Fraction("51.234") / Fraction("78.1234")      # 1 JPY = 51,234 ₽ = 0,6558 $
    ответ = ct._валюта(Fraction(1000), "USD", "RUB")
    assert "1 000 USD = 78 123,4 RUB" in ответ and "записи: CBR:USD" in ответ and "дата: 2026-12-19" in ответ


# ── планировщик ────────────────────────────────────────────────────────────────────────────────

def test_recipe_due_ежедневно_в_таймзоне_и_не_чаще_раза_в_сутки():
    from server import triggers
    spec = {"schedule": {"cron": "30 16 * * *", "tz": "Europe/Moscow", "enabled": True}}
    до = dt.datetime(2026, 12, 19, 12, 0, tzinfo=UTC)       # 15:00 МСК
    после = dt.datetime(2026, 12, 19, 13, 31, tzinfo=UTC)   # 16:31 МСК
    assert triggers.recipe_due(spec, до) is False
    assert triggers.recipe_due(spec, после) is True                 # ещё ни разу не шло — догоняет первым тиком
    assert triggers.recipe_due(dict(spec, last_run_at="2026-12-19T10:00:00+00:00"), после) is True   # в 13:00 МСК — до срока
    assert triggers.recipe_due(dict(spec, last_run_at=после.isoformat()), после) is False           # уже запускали
    assert triggers.recipe_due(dict(spec, last_run_at=после.isoformat()), после + dt.timedelta(days=1)) is True
    assert triggers.recipe_due({"schedule": {"cron": "30 16 * * *", "enabled": False}}, после) is False
    assert triggers.recipe_due({}, после) is False
    assert triggers.recipe_due({"schedule": {"tz": "Europe/Moscow"}}, после) is False   # без cron не тикает


def _планировщик(monkeypatch, data_run) -> dict:
    """Заглушки вокруг `_tick_recipes`: один арендатор, рецепт пакета, перехваченные стор/аудит/шина."""
    from server import admin_store, audit_store, cachebus, dataplane_store, triggers
    admin_store._MEM.clear()
    triggers.инвалидация_tz()
    state = {"specs": [json.loads(РЕЦЕПТ.read_text(encoding="utf-8"))], "патчи": [], "аудит": []}

    async def арендаторы():
        return ["t1"]

    async def recipes_all():
        return [dict(s) for s in state["specs"]]

    async def patch_recipe(name, patch):
        state["патчи"].append((name, patch))
        state["specs"][0].update(patch)
        return True

    async def record(*a, **k):
        state["аудит"].append(a)

    async def notify(*a, **k):
        pass

    monkeypatch.setattr(triggers.agent_store, "арендаторы", арендаторы)
    monkeypatch.setattr(dataplane_store, "recipes_all", recipes_all)
    monkeypatch.setattr(dataplane_store, "patch_recipe", patch_recipe)
    monkeypatch.setattr(ape, "data_run", data_run)
    monkeypatch.setattr(audit_store, "record", record)
    monkeypatch.setattr(cachebus, "notify", notify)
    monkeypatch.setattr(triggers, "_now", lambda: dt.datetime(2026, 12, 19, 13, 31, tzinfo=UTC))
    return state


def test_планировщик_запускает_рецепт_тем_же_кодом_что_кнопка_и_не_повторяет(monkeypatch):
    from server import triggers
    вызовы = []

    def data_run(name, reset=False, параметры=None, spec=None):
        вызовы.append((name, reset, spec))
        return ("ref_fx_rate", 42, 0, 0)

    state = _планировщик(monkeypatch, data_run)
    итог = asyncio.run(triggers._tick_recipes())
    assert [x["recipe"] for x in итог] == ["ref_fx_rates"] and итог[0]["written"] == 42
    assert len(вызовы) == 1 and вызовы[0][:2] == ("ref_fx_rates", False)
    assert вызовы[0][2]["source"]["kind"] == "fx_rates", "планировщик приносит canonical-рецепт сам"
    итог_тик = {"entity": "ref_fx_rate", "written": 42, "dropped": 0, "invalid": 0}
    assert state["патчи"] == [("ref_fx_rates", {"last_run_at": "2026-12-19T13:31:00+00:00", "last_result": итог_тик})]
    assert state["аудит"] and state["аудит"][0][:3] == ("scheduler", "data.recipe.schedule", "ref_fx_rates"), \
        "аудит расписания обязан писаться (NameError внутри try/except глотался бы молча)"
    assert asyncio.run(triggers._tick_recipes()) == [], "тот же день: last_run_at уже после срока"
    assert len(вызовы) == 1


def test_сбой_источника_не_роняет_планировщик_и_остаётся_в_карточке(monkeypatch):
    from server import triggers

    def data_run(name, reset=False, параметры=None, spec=None):
        raise ValueError("источник «fx_rates»: HTTP 503 — проверь URL/токен")

    state = _планировщик(monkeypatch, data_run)
    итог = asyncio.run(triggers._tick_recipes())
    assert итог[0]["recipe"] == "ref_fx_rates" and итог[0]["error"].startswith("ValueError: источник")
    assert state["specs"][0]["last_result"]["error"].startswith("ValueError")
    assert asyncio.run(triggers._tick_recipes()) == [], "не чаще раза в сутки даже при сбое"


# ── ручка ──────────────────────────────────────────────────────────────────────────────────────

def _рецепт(name: str = "sched_probe", schedule: dict | None = None) -> dict:
    CLIENT.delete(f"/api/data/recipes/{name}")
    spec = {"recipe": name, "source": {"kind": "csv", "target": "tests/fixtures/audit1c_dump.json"},
            "entity": "doc1c", "map_rows": [{"field": "номер", "spec": "col:номер"}]}
    if schedule:
        spec["schedule"] = schedule
    r = CLIENT.post("/api/data/recipes", json=spec)
    assert r.status_code == 200, r.text
    return r.json()


def test_расписание_ставится_ручкой_и_живёт_в_рецепте():
    from server import triggers
    _рецепт()
    r = CLIENT.post("/api/data/recipes/sched_probe/schedule", json={"cron": "30 16 * * *", "tz": "Europe/Moscow"})
    assert r.status_code == 200, r.text
    assert r.json()["schedule"] == {"cron": "30 16 * * *", "tz": "Europe/Moscow", "enabled": True}
    полный = CLIENT.get("/api/data/recipes/sched_probe").json()
    assert полный["schedule"] == {"cron": "30 16 * * *", "tz": "Europe/Moscow", "enabled": True}
    assert triggers.recipe_due(полный, dt.datetime(2026, 12, 19, 13, 31, tzinfo=UTC)) is True
    r = CLIENT.post("/api/data/recipes/sched_probe/schedule", json={"enabled": False})
    assert r.status_code == 200 and r.json()["schedule"] == {"cron": "30 16 * * *", "tz": "Europe/Moscow", "enabled": False}
    assert triggers.recipe_due(r.json(), dt.datetime(2026, 12, 19, 13, 31, tzinfo=UTC)) is False
    r = CLIENT.post("/api/data/recipes/sched_probe/schedule", json={"cron": "9:15"})
    assert r.status_code == 200 and r.json()["schedule"] == {"cron": "9:15", "tz": "Europe/Moscow", "enabled": False}, \
        "пустые поля оставляют прежние"


def test_рецепт_пакета_несёт_расписание_и_рукой_его_не_потерять():
    """Установщик пакета сохраняет рецепт через normalize_recipe: поле `schedule` обязано дожить до стора."""
    from server import triggers
    спиц = json.loads(РЕЦЕПТ.read_text(encoding="utf-8"))
    r = _рецепт("sched_pkg", спиц["schedule"])
    полный = CLIENT.get("/api/data/recipes/sched_pkg").json()
    assert полный["schedule"] == спиц["schedule"]
    assert triggers.recipe_due(полный, dt.datetime(2026, 12, 19, 13, 31, tzinfo=UTC)) is True
    assert triggers.recipe_due(полный, dt.datetime(2026, 12, 19, 12, 0, tzinfo=UTC)) is False


def test_расписание_отказывает_кривому_cron_таймзоне_и_чужому_рецепту():
    _рецепт()
    ручка = "/api/data/recipes/sched_probe/schedule"
    assert CLIENT.post(ручка, json={"cron": "0 0 * * 1"}).status_code == 422        # день недели планировщик не умеет
    assert CLIENT.post(ручка, json={"cron": "25:99"}).status_code == 422              # вне диапазона, а не «по модулю»
    assert CLIENT.post(ручка, json={"cron": "60 30 * * *"}).status_code == 422
    assert CLIENT.post(ручка, json={"tz": "Mars/Olympus"}).status_code == 422
    assert "нужен cron" in CLIENT.post(ручка, json={"enabled": True}).json()["detail"]
    assert CLIENT.post("/api/data/recipes/нет_такого/schedule", json={"cron": "10:00"}).status_code == 404
    assert CLIENT.get("/api/data/recipes/sched_probe").json().get("schedule") is None, "отказы ничего не пишут"
    assert CLIENT.post(ручка, json={"cron": "*/15"}).json()["schedule"]["cron"] == "*/15"


# ── стор ───────────────────────────────────────────────────────────────────────────────────────

def run(coro):
    return asyncio.run(coro)


def _pg_dsn(request, value):
    from server import config
    old = config.settings.pg_dsn                  # settings — frozen: правим экземпляр, возврат финализатором
    object.__setattr__(config.settings, "pg_dsn", value)
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))


@pytest.fixture
def mem(request):
    _pg_dsn(request, "")
    from server import dataplane_store
    dataplane_store._MEM_RECIPES.clear()
    yield
    dataplane_store._MEM_RECIPES.clear()


def test_стор_отдаёт_и_правит_рецепт_не_пересобирая_его(mem):
    from server import dataplane_store
    run(dataplane_store.save_recipe("fx_probe", {"recipe": "fx_probe", "entity": "ref_fx_rate"}))
    assert run(dataplane_store.get_recipe("fx_probe"))["entity"] == "ref_fx_rate"
    assert run(dataplane_store.get_recipe("нет_такого")) is None
    assert run(dataplane_store.patch_recipe("fx_probe", {})) is False
    assert run(dataplane_store.patch_recipe("нет_такого", {"x": 1})) is False
    assert run(dataplane_store.patch_recipe("fx_probe", {"last_run_at": "2026-12-19T13:31:00+00:00",
                                                         "last_result": {"written": 3}})) is True
    карточка = run(dataplane_store.get_recipe("fx_probe"))
    assert (карточка["entity"], карточка["last_result"]) == ("ref_fx_rate", {"written": 3})


@pg
def test_стор_pg_patch_подмешивает_ключи_в_рецепт(request):
    from server import dataplane_store
    _pg_dsn(request, PG_DSN)
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    имя = "fx_probe_schedule_test"

    async def go():
        from server import db
        pool = await db.init_pool()
        try:
            await dataplane_store.init()
            await dataplane_store.save_recipe(имя, {"recipe": имя, "entity": "ref_fx_rate"}, editor="методолог")
            try:
                assert await dataplane_store.get_recipe("нет_такого") is None
                assert await dataplane_store.patch_recipe(имя, {"schedule": {"cron": "30 16 * * *"},
                                                                "last_run_at": "2026-12-19T13:31:00+00:00"}) is True
                r = await dataplane_store.get_recipe(имя)
                assert (r["recipe"], r["entity"], r["schedule"], r["last_run_at"]) == (
                    имя, "ref_fx_rate", {"cron": "30 16 * * *"}, "2026-12-19T13:31:00+00:00")
                assert await dataplane_store.patch_recipe("нет_такого", {"x": 1}) is False
                async with pool.connection() as c:
                    ред = await (await c.execute("SELECT editor FROM dp_recipes WHERE name=%s", (имя,))).fetchone()
                assert ред[0] == "методолог", "правка расписания не делает планировщик редактором рецепта"
            finally:
                async with pool.connection() as c:
                    await c.execute("DELETE FROM dp_recipes WHERE name=%s", (имя,))
        finally:
            await db.close_pool()
    asyncio.run(go())

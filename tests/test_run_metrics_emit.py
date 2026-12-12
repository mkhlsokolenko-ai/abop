"""Д7 · Обратная петля результата: сборка abop.run_metrics/1.0 (SDD §4-bis).

Проверяется чистый build() — без БД: ключи actuals только из baseline, честный пропуск
неизмеримого, egress (агрегаты + run_ids, без сырья), фильтр по семье и окну.
"""
import sys
from pathlib import Path

import pytest

_КОРЕНЬ = Path(__file__).resolve().parents[1]
for _p in (str(_КОРЕНЬ), str(_КОРЕНЬ / "cli")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from server.run_metrics_emit import SCHEMA, build

CONTRACT = {
    "audit_id": "a-777",
    "intake": {"family": "otdel-buh"},
    "bundle": {"baseline_measurement": {
        "audit_id": "a-777", "methodology_version": "m-3",
        "metrics": {"time_to_close": 600, "cost_per_run": 12.5,
                    "first_time_right": 0.9, "manual_intervention_rate": 0.2,
                    "доля поручений без эскалаций": 0.5},  # ключ без деривации
    }},
}

def run(rid, family="otdel-buh", day="2026-12-05", ok=True, hitl=0, sec=120.0, rub=10.0, aut="A1"):
    return {"id": rid, "family": family, "created_at": day + "T10:00:00", "verdict_ok": ok,
            "hitl_count": hitl, "seconds": sec, "cost": {"rub": rub}, "autonomy_used": aut}

RUNS = [run("r1"), run("r2", ok=False, hitl=2, sec=180, aut="A2"),
        run("r3", family="чужая"),                 # чужая семья — не едет
        run("r4", day="2026-11-30")]               # вне окна — не едет

WIN = {"from": "2026-12-01", "to": "2026-12-11"}


def test_build_поля_и_инвариант_сопоставимости():
    b = build(CONTRACT, RUNS, WIN)
    assert b["schema"] == SCHEMA
    assert b["baseline_ref"] == {"audit_id": "a-777", "baseline_version": "m-3"}
    assert b["deployment_id"] == "dep-a-777"
    # actuals — строго ключи baseline; ключ без деривации честно отсутствует
    assert set(b["actuals"]) <= set(CONTRACT["bundle"]["baseline_measurement"]["metrics"])
    assert "доля поручений без эскалаций" not in b["actuals"]


def test_build_агрегаты():
    b = build(CONTRACT, RUNS, WIN)
    # time_to_close — в ЧАСАХ (развилка §9.1: wire-канон): (120+180)/2 c = 150/3600 ч
    assert b["actuals"]["time_to_close"] == pytest.approx(0.0417)
    assert b["actuals"]["cost_per_run"] == 10.0
    assert b["actuals"]["first_time_right"] == 0.5           # r1 ок без HITL, r2 нет
    assert b["actuals"]["manual_intervention_rate"] == 0.5   # r2 с HITL


def test_build_единицы_объявлены():
    """§4-bis.1: у каждой метрики факта — unit; LUDA-compare прячет delta при
    несовпадении (баг «улучшили в 40 000 раз»: дни базлайна vs секунды факта)."""
    b = build(CONTRACT, RUNS, WIN)
    assert b["units"] == {"time_to_close": "hours", "cost_per_run": "rub",
                          "first_time_right": "ratio", "manual_intervention_rate": "ratio"}
    # ключ baseline без деривации не попадает и в units
    assert "доля поручений без эскалаций" not in b["units"]
    пустой = {"audit_id": "x", "intake": {}, "bundle": {"baseline_measurement": {
        "metrics": {"time_to_close": 1}}}}
    assert build(пустой, [], WIN)["units"] == {}              # нет факта — нет и units


def test_build_провенанс_и_governance():
    b = build(CONTRACT, RUNS, WIN)
    p = b["provenance"]
    assert p["run_ids"] == ["r1", "r2"] and p["n_runs"] == 2
    assert p["cost_journal_ref"] == "runs:a-777/2026-12-01..2026-12-11"
    g = b["governance"]
    assert g["hitl_count"] == 2 and g["autonomy_used"] == "A2"
    assert g["envelope_violations"] is None                  # не выдумываем


def test_build_egress_без_сырья():
    b = build(CONTRACT, RUNS, WIN)
    dump = str(b)
    assert "verdict_ok" not in dump and "started_by" not in dump
    assert b["provenance"]["run_ids"] and "payload" not in dump


def test_build_без_baseline_none_и_пустое_окно():
    assert build({"audit_id": "x", "bundle": {"baseline_measurement": {"metrics": {}}}}, RUNS, WIN) is None
    b = build(CONTRACT, RUNS, {})            # окно не названо — берём все прогоны семьи
    assert b["provenance"]["n_runs"] == 3    # r1, r2 + r4 (вне окна, но окна нет)
    assert b["provenance"]["cost_journal_ref"] == "runs:a-777"


def test_build_deployment_id_явный():
    assert build(CONTRACT, RUNS, WIN, deployment_id="dep-live")["deployment_id"] == "dep-live"


# ═══════════════ HTTP: GET /api/contracts/{audit_id}/run-metrics (pull-транспорт §4-bis.2) ═══════════════

ЮЗЕР = {"sub": "u1", "name": "Тест", "department": "otdel-buh"}          # своя семья
ЧУЖОЙ = {"sub": "u2", "name": "Гость", "department": "otdel-иного"}


def _monkey_seam(monkeypatch, contract=None, runs=None):
    from server import contract_store, run_store
    async def _get(aid):
        return contract
    async def _list(**kw):
        return runs or []
    monkeypatch.setattr(contract_store, "get", _get)
    monkeypatch.setattr(run_store, "list_runs", _list)


def test_ручка_отдаёт_бандл(monkeypatch):
    import asyncio
    from server.routes import agents as A
    _monkey_seam(monkeypatch, contract=CONTRACT, runs=RUNS)
    b = asyncio.run(A.contract_run_metrics("a-777", "2026-12-01", "2026-12-11", "", ЮЗЕР))
    assert b["schema"] == SCHEMA and b["baseline_ref"]["audit_id"] == "a-777"
    assert b["provenance"]["run_ids"] == ["r1", "r2"]        # только своя семья и окно


def test_ручка_404_403_409(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from server.routes import agents as A
    _monkey_seam(monkeypatch, contract=None)
    with pytest.raises(HTTPException) as e:
        asyncio.run(A.contract_run_metrics("нет-такого", "", "", "", ЮЗЕР))
    assert e.value.status_code == 404

    _monkey_seam(monkeypatch, contract=CONTRACT, runs=[])
    with pytest.raises(HTTPException) as e:
        asyncio.run(A.contract_run_metrics("a-777", "", "", "", ЧУЖОЙ))
    assert e.value.status_code == 403

    пустой = {"audit_id": "a-777", "intake": {"family": "otdel-buh"},
              "bundle": {"baseline_measurement": {"metrics": {}}}}
    _monkey_seam(monkeypatch, contract=пустой, runs=[])
    with pytest.raises(HTTPException) as e:
        asyncio.run(A.contract_run_metrics("a-777", "", "", "", ЮЗЕР))
    assert e.value.status_code == 409 and "baseline" in e.value.detail


# ── Автопуш (§4-bis, окно = сутки; решение владельца 12.12) ──────────────────────
import datetime as _dt

from server import run_metrics_push as push


def test_окно_вчера_целые_сутки():
    w = push._окно_вчера(_dt.datetime(2026, 12, 12, 3, 0, tzinfo=push._МСК))
    assert w == {"from": "2026-12-11", "to": "2026-12-11"}


def test_цикл_молчит_без_env(monkeypatch):
    import asyncio

    for k in ("LUDA_INGEST_URL", "LUDA_TOKEN_URL", "LUDA_SEAM_CLIENT_ID", "LUDA_SEAM_SECRET"):
        monkeypatch.delenv(k, raising=False)
    assert push.включён() is False
    res = asyncio.run(push.push_once())
    assert res["pushed"] == 0 and "env" in res["skipped"]


def test_push_once_пушит_пропускает_без_baseline_и_не_падает(monkeypatch):
    import asyncio

    import server.contract_store as cs
    import server.run_metrics_emit as rme

    async def _list_all(limit=100):
        return [{"audit_id": "a-777"}, {"audit_id": "no-base"}, {"audit_id": "boom"}]

    async def _emit(aid, окно, *a, **kw):
        if aid == "boom":
            raise RuntimeError("хранилище")
        return build(CONTRACT if aid == "a-777" else {"bundle": {}}, [], окно)

    async def _отправить(бандл):
        return {"accepted": True, "status": 201, "ingest": {"accepted": True, "record_id": 9}}

    monkeypatch.setattr(cs, "list_all", _list_all)
    monkeypatch.setattr(rme, "emit", _emit)
    monkeypatch.setattr(push, "_отправить", _отправить)
    monkeypatch.setattr(push, "включён", lambda: True)

    res = asyncio.run(push.push_once(_dt.datetime(2026, 12, 12, 3, 0, tzinfo=push._МСК)))
    assert res["window"] == {"from": "2026-12-11", "to": "2026-12-11"}
    assert res["pushed"] == 1 and res["no_baseline"] == 1
    assert [e["audit_id"] for e in res["errors"]] == ["boom"]


def test_push_once_сирота_не_шумит_warning(monkeypatch):
    import asyncio

    import server.contract_store as cs
    import server.run_metrics_emit as rme

    async def _list_all(limit=100):
        return [{"audit_id": "live"}, {"audit_id": "orphan"}, {"audit_id": "real-fail"}]

    async def _emit(aid, окно, *a, **kw):
        return build({"audit_id": aid, "intake": CONTRACT["intake"], "bundle": CONTRACT["bundle"]},
                     [], окно)

    async def _отправить(бандл):
        dep = бандл.get("baseline_ref", {}).get("audit_id", "")
        if dep == "orphan":
            return {"accepted": False, "status": 422,
                    "ingest": {"accepted": False,
                               "errors": [f"аудит {dep} в LUDA не найден — не с чем сравнивать (инвариант §4-bis.4)"]}}
        if dep == "real-fail":
            return {"accepted": False, "status": 503, "ingest": {"errors": ["LUDA недоступна"]}}
        return {"accepted": True, "status": 201, "ingest": {"accepted": True, "record_id": 2}}

    monkeypatch.setattr(cs, "list_all", _list_all)
    monkeypatch.setattr(rme, "emit", _emit)
    monkeypatch.setattr(push, "_отправить", _отправить)
    monkeypatch.setattr(push, "включён", lambda: True)

    res = asyncio.run(push.push_once(_dt.datetime(2026, 12, 12, 3, 0, tzinfo=push._МСК)))
    assert res["pushed"] == 1
    assert [o["audit_id"] for o in res["orphans"]] == ["orphan"]
    assert [e["audit_id"] for e in res["errors"]] == ["real-fail"]

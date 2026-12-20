"""Записи Data Plane из расчётов навыков: пишет код прогона, а не навык.

Прогон 20.12: idea-selector не нашёл оценок idea-scorer («блок JSON кладёт процесс отдела» — такого
процесса в коде нет), потратил шаги на переоценку заявки и до prioritize не дошёл. Теперь конверт
тула едет в журнал шагов целиком, а после каждой волны графа код кладёт запись в сущность отдела.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ.setdefault("ABOP_DEV_AUTH", "1")
os.environ.setdefault("ABOP_RUN_WORKERS", "0")

from server import dataplane_records as dr  # noqa: E402
from server import skill_records as sr, skill_tools  # noqa: E402

КОНТРАКТ = json.loads((КОРЕНЬ / "verticals" / "product" / "contract.json").read_text(encoding="utf-8"))
НАЗВАНИЕ = "Маркетплейс партнёрского ПО"
# Критерии — как в калькуляторе (fabric-gateway/mira-calc/src/glue.js: КРИТЕРИИ).
МЕТКИ = [("Бизнес-ценность", "business_value"), ("Наличие данных", "data_available"),
         ("Сложность реализации", "complexity"), ("Влияние на процессы", "process_impact"),
         ("Стоимость реализации", "cost"), ("Потенциал ROI", "roi_potential"),
         ("Стратегическое соответствие", "strategic"), ("Риск реализации", "risk"),
         ("Готовность команды", "team_readiness")]
БАЛЛЫ = {"business_value": 3, "data_available": 2, "complexity": 2, "process_impact": 3, "cost": 2,
         "roi_potential": 3, "strategic": 2, "risk": 1, "team_readiness": 2}          # сумма 20


def _в_памяти(monkeypatch):
    """Data Plane без PG и чистый: записи навыков читает тот же стор, что и data_query навыка."""
    monkeypatch.setattr(dr, "_has_pg", lambda: False)
    monkeypatch.setattr(dr, "_MEM", {})
    return dr


def _конверт(баллы: dict | None = None, квадрант: str = "mp") -> dict:
    """Ответ mira-calc:initiative_score (glue.js: инициатива) с метаданными конверта."""
    к = dict(БАЛЛЫ, **(баллы or {}))
    всего = sum(к.values())
    флаги = [{"code": "high_risk", "text": "Риск реализации — 3 из 3"}] if к["risk"] >= 3 else []
    if всего < 10:
        флаги.append({"code": "low_score", "text": "Балл ниже 10 из 27"})
    return {"result": {"name": НАЗВАНИЕ, "criteria": к, "total_score": всего,
                       "priority": "high" if всего >= 22 else "medium" if всего >= 16 else "low",
                       "scale": {"min": 1, "max": 3}, "interpretation": {"summary": "заметная ценность"},
                       "matrix": {"quad": квадрант}, "weak": [м for м, код in МЕТКИ if к[код] <= 1],
                       "flags": флаги, "ice": 0.7, "rice": 13.0},
            "warnings": [], "assumptions_used": [], "model_version": "pmhucks-initiative-1",
            "артефакты": ["арт-оценки"]}


def _критерии_тула(конверт: dict) -> dict:
    return {"criteria_" + код: х for код, х in конверт["result"]["criteria"].items()}


def _оценщик(заявка: str = "pm-002", с_расчётом: bool = True, баллы: dict | None = None, **в_ответ) -> dict:
    """Результат навыка idea-scorer в findings прогона: журнал шагов с конвертом + структурированный ответ."""
    конверт = _конверт(баллы)
    вызовы = [{"step": 1, "tool": "data_get",
               "args": {"entity": "pm_intake", "id": заявка, "fields": ["название", "проблема"]}, "observation": "{}"}]
    if с_расчётом:
        вызовы.append({"step": 2, "tool": "mcp:mira-calc:initiative_score",
                       "args": {"name": НАЗВАНИЕ, **_критерии_тула(конверт)},
                       "observation": json.dumps(конверт, ensure_ascii=False)[:1200], "конверт": конверт})
    ответ = {"intake_id": заявка,
             "идея": {"название": НАЗВАНИЕ, "кратко": "Маркетплейс ПО с рекомендациями", "источник": "своя",
                      "автор": "Михаил"},
             "оценки": [{"критерий": "Бизнес-ценность", "код": "business_value", "балл": 3,
                         "обоснование": "боль очевидна", "основание": f"pm_intake:{заявка}", "пробел_данных": False}],
             "сумма": конверт["result"]["total_score"], "конверт": {}, "вердикт": "доработать",
             "обоснование_вердикта": "medium", "ключевые_критерии_провалены": [],
             "слабые_критерии": [{"критерий": "Риск реализации", "балл": 1, "что_сделать": "пилот на одном партнёре",
                                  "кому_передать": "researcher"}],
             "недостающие_данные": ["история покупок"], "допущения": [], "итог": "20/27"}
    ответ.update(в_ответ)
    return {"skill": "idea-scorer", "text": "оценка", "tool_calls": вызовы, "structured": ответ}


def _sink(*результаты, контракт=КОНТРАКТ, trace_id="run-6aff41") -> list:
    return asyncio.run(sr.sink(list(результаты), contract=контракт, actor="владелец", trace_id=trace_id))


def test_оценка_кладётся_числами_конверта_а_не_слов_модели(monkeypatch):
    dr = _в_памяти(monkeypatch)
    чеки = _sink(_оценщик(сумма=26), {"skill": "devils-advocate"})       # сумма в JSON завышена моделью
    assert чеки == [{"skill": "idea-scorer", "entity": "pm_assessment", "ids": ["asm-pm-002"], "заметка": "оценка"}]
    за = dr.get("pm_assessment", "asm-pm-002")
    assert (за["id"], за["intake_id"], за["сумма"], за["инициатива"]) == ("asm-pm-002", "pm-002", 20, НАЗВАНИЕ)
    assert за["критерии"] == БАЛЛЫ and [о["код"] for о in за["оценки"]] == [код for _, код in МЕТКИ]
    assert за["оценки"][0] == {"критерий": "Бизнес-ценность", "код": "business_value", "балл": 3,
                               "обоснование": "боль очевидна", "основание": "pm_intake:pm-002", "пробел_данных": False}
    assert за["оценки"][8] == {"критерий": "team_readiness", "код": "team_readiness", "балл": 2}   # без объяснения моделью
    assert (за["конверт"]["квадрант"], за["конверт"]["ice"], за["конверт"]["rice"]) == ("mp", 0.7, 13.0)
    assert (за["конверт"]["флаги"], за["конверт"]["слабые"], за["конверт"]["model_version"]) == ([], ["Риск реализации"], "pmhucks-initiative-1")
    assert (за["вердикт"], за["обоснование_вердикта"], за["artifact_id"], за["ранг"]) == ("доработать", "medium", "арт-оценки", 0)
    assert за["условия"] == ["Риск реализации: пилот на одном партнёре (кому: researcher)"]
    assert за["недостающие_данные"] == ["история покупок"]
    пров = за["provenance"]
    assert (пров["recipe"], пров["source"], пров["tool"], пров["skill"], пров["run"], пров["actor"]) == (
        "skill:idea-scorer", "mira-calc", sr.ТУЛ_ОЦЕНКИ, "idea-scorer", "run-6aff41", "владелец")
    assert пров["fetched_at"] > 0 and "вердикт_модели" not in за


@pytest.mark.parametrize("баллы,квадрант,вердикт", [
    ({}, "mp", "доработать"),                                             # 20 — medium
    ({"team_readiness": 3, "risk": 2, "strategic": 3}, "qw", "go"),       # 23 — high, ключевые не провалены
    ({"team_readiness": 3, "risk": 3, "strategic": 3}, "qw", "доработать"),  # 24, но high_risk
    ({"team_readiness": 3, "risk": 2, "strategic": 3, "data_available": 1}, "qw", "доработать"),  # 22, нет данных
    ({"team_readiness": 3, "risk": 2, "strategic": 3}, "pit", "no-go"),   # яма
    ({код: 1 for _, код in МЕТКИ}, "pit", "no-go"),                       # 9 — low
])
def test_вердикт_записи_по_правилу_рубрики_над_конвертом(баллы, квадрант, вердикт):
    """Правило то же, что в тексте навыка, но его применяет код: модель может и поднять вердикт."""
    assert sr._вердикт(_конверт(баллы, квадрант)["result"]) == вердикт


def test_вердикт_модели_расшёлся_с_правилом_хранится_рядом(monkeypatch):
    dr = _в_памяти(monkeypatch)
    _sink(_оценщик(баллы={"team_readiness": 3, "risk": 3, "strategic": 3}, вердикт="go"))   # 24, high_risk
    за = dr.get("pm_assessment", "asm-pm-002")
    assert (за["вердикт"], за["вердикт_модели"]) == ("доработать", "go")


def test_intake_id_факт_чтения_важнее_слова_модели(monkeypatch):
    dr = _в_памяти(monkeypatch)
    _sink(_оценщик(заявка="pm-002", intake_id="pm-777"))                   # прочитана одна заявка — верим вызову
    две = _оценщик(заявка="pm-002", intake_id="pm-003")                    # прочитано две — верим модели
    две["tool_calls"].append({"step": 3, "tool": "data_query",
                              "args": {"entity": "pm_intake", "filter": {"id": "pm-003"}}})
    _sink(две)
    assert sorted(x["id"] for x in dr.query("pm_assessment")) == ["asm-pm-002", "asm-pm-003"]


def test_без_контракта_на_запись_или_без_расчёта_записи_нет(monkeypatch):
    """Fail-closed: контракт без `access: write` на сущность — не пишем; «без расчёта» — не оценка."""
    dr = _в_памяти(monkeypatch)
    чтение = {"capability_request": {"modules": [
        {"id": "Оценки инициатив · pm_assessment", "access": "read"},
        {"id": "Иное · pm_other", "access": "write"}]}}
    пропуск = [{"skill": "idea-scorer", "entity": "pm_assessment", "ids": [], "заметка": "контракт не просит запись"}]
    for контракт in (чтение, {}, {"capability_request": {}}, None):
        assert _sink(_оценщик(), контракт=контракт) == пропуск, контракт          # пропуск виден в чеке
    assert _sink({"skill": "devils-advocate"}) == []                             # вне реестра — чека нет
    чек = _sink(_оценщик(с_расчётом=False))[0]
    assert (чек["ids"], чек["заметка"]) == ([], "без расчёта")
    нет = _оценщик(intake_id="не удалось определить")                      # заявку не читала — id взять неоткуда
    нет["tool_calls"] = нет["tool_calls"][1:]
    чек = _sink(нет)[0]
    assert (чек["ids"], чек["заметка"]) == ([], "нет intake_id")
    assert dr.count("pm_assessment") == 0


def test_контракт_прогона_запись_стора_контракт_под_bundle(monkeypatch):
    """Прогон получает запись contract_store.get (сам контракт — под «bundle»), а не контракт пакета.
    Прогон 20.12 a08146: расчёт дошёл до mira-calc, записи не было — верхний уровень записи пуст."""
    dr = _в_памяти(monkeypatch)
    запись = {"audit_id": "product-assess-2026", "bundle": КОНТРАКТ, "intake": {"family": "product"}}
    assert [x["ids"] for x in _sink(_оценщик(), контракт=запись)] == [["asm-pm-002"]]
    assert dr.get("pm_assessment", "asm-pm-002")["сумма"] == 20
    чтение = {"bundle": {"capability_request": {"modules": [
        {"id": "Оценки инициатив · pm_assessment", "access": "read"}]}}, "intake": {}}
    assert _sink(_оценщик(), контракт=чтение)[0]["ids"] == []                # под bundle — тот же fail-closed
    конверт = {"intake": {"autonomy_ceiling": "A2"}, "bundle": {}}         # запасной конверт без контракта
    чек = _sink(_оценщик(), контракт=конверт)[0]
    assert (чек["ids"], чек["заметка"]) == ([], "контракт не просит запись")
    assert dr.count("pm_assessment") == 1


def test_ошибка_записи_не_роняет_прогон(monkeypatch):
    _в_памяти(monkeypatch)
    monkeypatch.setattr(dr, "append", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("pool closed")))
    чек = _sink(_оценщик())[0]
    assert "RuntimeError: pool closed" in чек["ошибка"]


def test_ранг_ложится_в_ту_же_запись_оценки_новой_версией(monkeypatch):
    """Селектор ставит ранг записи оценщика, а не заводит свою; оценка и её артефакт не тронуты."""
    dr = _в_памяти(monkeypatch)
    вторая = _оценщик(заявка="pm-003", баллы={"team_readiness": 3, "risk": 2, "strategic": 3})
    вторая["structured"]["идея"]["название"] = "Другая"
    _sink(_оценщик(), вторая, trace_id="run-1")
    поданы = [{"id": "asm-pm-002", "name": НАЗВАНИЕ, **_критерии_тула(_конверт())},
              {"id": "asm-pm-003", "name": "Другая", **_критерии_тула(_конверт({"team_readiness": 3, "risk": 2, "strategic": 3}))},
              {"id": "asm-pm-009", "name": "Призрак", **_критерии_тула(_конверт())}]
    селектор = {"skill": "idea-selector", "text": "таблица", "structured": {"идеи": []}, "tool_calls": [
        {"step": 1, "tool": "data_query", "args": {"entity": "pm_assessment", "fields": ["id", "инициатива", "критерии"]},
         "observation": "…"},
        {"step": 2, "tool": "mcp:mira-calc:prioritize", "args": {"initiatives": поданы}, "observation": "…",
         "конверт": {"result": {"ranked": [
             {"name": "Другая", "total_score": 23, "priority": "high", "ice": 3.4, "rice": 20.0, "quad": "qw", "flags": [], "rank": 1},
             {"name": НАЗВАНИЕ, "total_score": 20, "priority": "medium", "ice": 0.9, "rice": 13.0, "quad": "mp", "flags": [], "rank": 2},
             {"name": "#9", "total_score": 20, "priority": "medium", "ice": 0.7, "rice": 13.0, "quad": "mp", "flags": [], "rank": 3}],
             "quick_wins": ["Другая"], "method": "ICE pmhucks"}, "warnings": [], "артефакты": ["арт-портфеля"]}}]}
    чек = _sink(селектор, trace_id="run-1")[0]
    assert (чек["ids"], чек["заметка"]) == (["asm-pm-003", "asm-pm-002"], "ранжировано 2; без записи: #9")
    за = dr.get("pm_assessment", "asm-pm-002")
    assert (за["ранг"], за["ice"], за["квадрант"], за["сумма"], за["вердикт"]) == (2, 0.9, "mp", 20, "доработать")
    портфель = за["портфель"]
    assert (портфель["идей"], портфель["быстрые_победы"], портфель["artifact_id"], портфель["прогон"]) == (3, ["Другая"], "арт-портфеля", "run-1")
    assert за["artifact_id"] == "арт-оценки" and за["provenance"]["recipe"] == "skill:idea-selector"
    первая = dr.get("pm_assessment", "asm-pm-003")
    assert (первая["ранг"], первая["квадрант"], первая["вердикт"]) == (1, "qw", "go")
    версии = dr.query("pm_assessment", {"id": "asm-pm-002"}, include_stale=True)
    assert sorted(x["ранг"] for x in версии) == [0, 2]                    # история: оценка → место в портфеле
    assert dr.get("pm_assessment", "asm-pm-009") is None                  # записи оценщика нет — ранг не к чему


def test_селектор_без_расчёта_ничего_не_трогает(monkeypatch):
    dr = _в_памяти(monkeypatch)
    _sink(_оценщик())
    селектор = {"skill": "idea-selector", "tool_calls": [{"step": 1, "tool": "mcp:mira-calc:prioritize",
                                                          "args": {"initiatives": [{"id": "asm-pm-002"}]}}]}
    чек = _sink(селектор)[0]
    assert (чек["ids"], чек["заметка"]) == ([], "без расчёта")
    assert dr.get("pm_assessment", "asm-pm-002")["ранг"] == 0


def test_журнал_шагов_несёт_конверт_mcp_тула_целиком(monkeypatch):
    """Наблюдение режется до 10 000 знаков и идёт через санитизацию; записи нужны числа конверта.
    Отказ тула после удачного расчёта не наследует чужой конверт."""
    конверт = _конверт()
    ответ = iter([json.dumps({"tool": "mcp:mira-calc:initiative_score", "args": {"criteria_business_value": 3}}),
                  json.dumps({"tool": "data_query", "args": {"entity": "pm_opportunity"}}),
                  json.dumps({"tool": "mcp:mira-calc:prioritize", "args": {"initiatives": []}})])

    async def chat_fn(messages=None, **kw):
        return {"text": next(ответ), "model": "local/test", "input_tokens": 1, "output_tokens": 1}

    async def run_tool(sid, name, args, **kw):
        if name.endswith("initiative_score"):
            skill_tools._КОНВЕРТ.set(dict(конверт))
            return json.dumps(конверт, ensure_ascii=False)
        if name.endswith("prioritize"):
            return "тул «mcp:mira-calc:prioritize» не разрешён навыку"
        return "[]"

    monkeypatch.setattr(skill_tools, "run_tool", run_tool)
    _, журнал = asyncio.run(skill_tools.tool_loop("idea-scorer", "задача", chat_fn, steps=3))
    assert len(журнал) == 3
    assert журнал[0]["конверт"]["result"]["total_score"] == 20 and журнал[0]["конверт"]["артефакты"] == ["арт-оценки"]
    assert "конверт" not in журнал[1] and "конверт" not in журнал[2]

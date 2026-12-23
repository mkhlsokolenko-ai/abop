"""Записи Data Plane из расчётов навыков: пишет код прогона, а не навык.

Прогон 20.12: idea-selector не нашёл оценок idea-scorer («блок JSON кладёт процесс отдела» — такого
процесса в коде нет), потратил шаги на переоценку заявки и до prioritize не дошёл. Теперь конверт
тула едет в журнал шагов целиком, а после каждой волны графа код кладёт запись в сущность отдела.
"""
from __future__ import annotations

import asyncio
import base64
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

from server import artifacts  # noqa: E402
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


def test_инфраструктура_из_расчёта_с_правом_записи(monkeypatch):
    store = _в_памяти(monkeypatch)
    contract = {"bundle": {"capability_request": {"modules": [{"id": "pm_infra_plan", "access": "write"}]}}}
    result = {"capex": 0, "monthly_opex": 25, "tco_5year": 1500, "deployment_type": "cloud", "currency": "USD"}
    r = {"skill": "infra-planner", "structured": {"intake_id": "wrong", "capex": 500}, "tool_calls": [
        {"tool": "data_get", "args": {"entity": "pm_assessment", "id": "asm-a"}},
        {"tool": "mcp:mira-calc:infra_plan", "args": {"model": {"name": "x", "token": "не копировать"}},
         "конверт": {"result": result, "артефакты": [{"id": "art-1"}]}}]}
    assert not asyncio.run(sr.sink([r], contract=None))[0]["ids"]
    for value in (None, True, float("nan"), -1, "25"):
        result["monthly_opex"] = value
        assert not asyncio.run(sr.sink([r], contract=contract))[0]["ids"]
    result["monthly_opex"] = 25
    чек = asyncio.run(sr.sink([r], contract=contract))[0]
    assert чек["ids"] == ["inf-a"] and чек["расчёт"] == result
    rec = store.get("pm_infra_plan", "inf-a")
    assert rec["capex"] == 0 and rec["artifact_id"] == "art-1" and "не копировать" not in str(rec)
    assert sr._заявка({}, [{"tool": "data_get", "args": {"entity": "pm_infra_plan", "id": rec["id"]}}]) == "a"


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
    assert чеки == [{"skill": "idea-scorer", "entity": "pm_assessment", "ids": ["asm-pm-002"],
                     "заметка": "оценка", "вердикт": "доработать"}]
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


# ── Исследователь: досье возможности по волнам ────────────────────────────────────────────────
ДОСЬЕ_КОНТРАКТ = json.loads((КОРЕНЬ / "verticals" / "product" / "scenarios" / "researcher.contract.json")
                            .read_text(encoding="utf-8"))
_ЧИТАЕТ_ЗАЯВКУ = {"step": 1, "tool": "data_query", "args": {"entity": "pm_intake", "filter": {"id": "pm-002"},
                                                            "fields": ["id", "название", "проблема"]}}


def _исследователь(**в_ответ) -> dict:
    """Волна researcher: прочитал заявку (факт чтения), ходил в сеть, ответил по схеме навыка."""
    return {"skill": "researcher", "text": "находки",
            "tool_calls": [_ЧИТАЕТ_ЗАЯВКУ, {"step": 2, "tool": "web_search", "args": {"запрос": "partner marketplace"}}],
            "structured": {"запрос": {"тема": "боль партнёров", "идея_проекта": НАЗВАНИЕ, "оси": ["рынок и боль"],
                                      "источники_на_входе": []},
                           "находки": [{"ось": "рынок и боль", "тезис": "партнёры теряют продажи без рекомендаций",
                                        "доказательство": "дилер опрашивает клиентов вручную", "источник": "https://example.org/a",
                                        "класс": "факт", "уверенность": "средняя", "перекрёстная_проверка": "второй источник"}],
                           "конкуренты": [{"название": "Конкурент", "как_решает": "вручную", "чем_отличаемся": "ИИ",
                                           "источник": "https://example.org/b"}],
                           "пробелы": ["ценность для МСП"], "маскирование_пдн": "ПДн в источниках не встречались",
                           "выводы": [{"вывод": "боль есть", "влияние": "go", "основание": "находка 1"}],
                           "итог": "сигнал положительный", **в_ответ}}


def _волна(навык: str, ответ: dict) -> dict:
    return {"skill": навык, "text": навык,
            "tool_calls": [{"step": 1, "tool": "data_query", "args": {"entity": "ref_search_hit", "limit": 20}}],
            "structured": ответ}


def _рынок() -> dict:
    return _волна("market-research", {
        "гипотеза": "партнёры купят рекомендации", "границы_рынка": {"сегмент": "маркетплейсы ПО", "гео": "РФ",
                                                                    "тип_покупателя": "B2B", "горизонт": "2027"},
        "размер_рынка": [{"уровень": "TAM", "значение": "12 млрд ₽", "формула": "1200 × 10 млн",
                          "источники": ["https://example.org/tam"], "допущение": "чек 10 млн", "уверенность": "низкая"},
                         {"уровень": "SOM", "значение": "300 млн ₽", "формула": "SAM × 5 %", "источники": [],
                          "допущение": "доля 5 %", "уверенность": "низкая"}],
        "источники": [{"id": "s1", "название": "Отчёт", "дата": "2026-11-01", "что_подтверждает": "TAM",
                       "надёжность": "отраслевой отчёт"}],
        "допущения": ["средний чек"],
        "вывод": {"вердикт": "заходить с оговорками", "куда_именно": "СМП", "обоснование": "TAM по одному источнику",
                  "критичность": "medium"},
        "итог": "SOM 300 млн ₽ по одному источнику"})


def test_исследователь_складывает_досье_возможности_по_волнам(monkeypatch):
    """Четыре навыка цепочки — одно досье заявки, версия за версией; заявку знает researcher (факт
    чтения), остальные цепляются к досье своего прогона. Контракт прогона — запись стора, как в движке."""
    dr = _в_памяти(monkeypatch)
    запись_стора = {"bundle": ДОСЬЕ_КОНТРАКТ, "intake": {"family": "product"}}
    jtbd = _волна("jtbd-formulator", {"icp": {"кто": "владелец маркетплейса", "контекст": "подбор для клиента",
                                              "боль": "подбирает вручную"},
                                     "jtbd": [{"id": "J1", "когда": "когда клиент ищет ПО", "я_хочу": "получить подбор",
                                               "чтобы": "купил подходящее", "функциональная_работа": "подобрать"}],
                                     "итог": "один главный JTBD"})
    интервью = _волна("icp-interviewer", {"гипотеза_ценности": "партнёры платят за подбор",
                                         "вердикт": {"гипотеза": "частично подтверждена", "уверенность": "низкая"},
                                         "что_менять": [{"изменение": "сузить до СМП", "приоритет": "высокий"}],
                                         "итог": "сузить ICP"})
    чеки = _sink(_исследователь(), _рынок(), jtbd, интервью, контракт=запись_стора)
    assert [c["ids"] for c in чеки] == [["opp-pm-002"]] * 4, чеки
    досье = dr.get("pm_opportunity", "opp-pm-002")
    assert досье["intake_id"] == "pm-002" and досье["id"] == "opp-pm-002"
    # Подсказка схемы сущности: доказательства с адресом источника, рынок с методом.
    assert досье["доказательства"][0]["источник"] == "https://example.org/a" and досье["доказательства"] == досье["находки"]
    assert [x["уровень"] for x in досье["размер_рынка"]] == ["TAM", "SOM"] and "множители_расчёта" not in досье
    assert досье["jtbd"][0]["id"] == "J1" and досье["icp"]["боль"] == "подбирает вручную"
    assert досье["вердикт"]["гипотеза"] == "частично подтверждена" and досье["конкуренты"][0]["название"] == "Конкурент"
    # Одноимённые «итог»/«допущения»/«источники» волн лежат рядом, не затирая друг друга.
    assert (досье["итог_исследования"], досье["итог_рынка"], досье["итог_jtbd"], досье["итог_интервью"]) == (
        "сигнал положительный", "SOM 300 млн ₽ по одному источнику", "один главный JTBD", "сузить ICP")
    assert досье["допущения_рынка"] == ["средний чек"] and досье["источники_рынка"][0]["id"] == "s1"
    assert [ш["навык"] for ш in досье["шаги"]] == ["researcher", "market-research", "jtbd-formulator", "icp-interviewer"]
    версии = {x["provenance"]["skill"]: x for x in dr.query("pm_opportunity", {"id": "opp-pm-002"}, include_stale=True)}
    assert set(версии) == {"researcher", "market-research", "jtbd-formulator", "icp-interviewer"}   # четыре версии
    assert "web_search" in версии["researcher"]["provenance"]["tool"] and версии["researcher"]["provenance"]["run"] == "run-6aff41"
    assert "размер_рынка" not in версии["researcher"] and "находки" in версии["icp-interviewer"]   # накопление, не замена


def test_исследователь_без_заявки_или_с_пустым_ответом_ничего_не_пишет(monkeypatch):
    dr = _в_памяти(monkeypatch)
    # Рынок до исследователя: заявку не читал и досье прогона нет — не к чему прицепить раздел.
    assert _sink(_рынок(), контракт=ДОСЬЕ_КОНТРАКТ)[0]["заметка"] == "нет intake_id"
    пустой = _исследователь()
    пустой["structured"] = {"находки": [], "выводы": []}
    assert _sink(пустой, контракт=ДОСЬЕ_КОНТРАКТ)[0]["заметка"] == "пустой ответ навыка"
    # Контракт Оценщика в pm_opportunity только читает — под ним досье не пишется (fail-closed).
    assert _sink(_исследователь(), контракт=КОНТРАКТ)[0]["заметка"] == "контракт не просит запись"
    assert dr.query("pm_opportunity") == []


# ── Экономист: три сценария экономики из одного конверта ──────────────────────────────────────
ЭКОНОМ_КОНТРАКТ = json.loads((КОРЕНЬ / "verticals" / "product" / "scenarios" / "economist.contract.json")
                             .read_text(encoding="utf-8"))
_ЧИТАЕТ_ОЦЕНКУ = {"step": 1, "tool": "data_query", "args": {"entity": "pm_assessment", "filter": {"intake_id": "pm-002"},
                                                            "fields": ["id", "intake_id", "инициатива", "сумма"]}}
_PL = [{"year": 1, "revenue": 202_000_000, "net_income": 1}, {"year": 2, "revenue": 210_000_000, "net_income": 2}]


def _конверт_экономики(песс: float = 183_903_119, база: float = 261_223_901, опт: float = 214_300_964) -> dict:
    """Ответ mira-calc:unit_economics (glue.js: юнит_экономика): три сценария одним конвертом,
    числа — золотой вектор unit_saas_rub_detail.json (оптимист ниже базы — так считает модель)."""
    return {"model_version": "2026.10-unified", "tool": "unit_economics",
            "ref": {"ref_fx_rate": {"source": "fixture", "synced_at": "2026-12-19T10:00:00Z", "from": "fixture"}},
            "warnings": ["модель: [!] Saturated Month 12: Rev ₽202M ≥ Cap ₽45M"],
            "assumptions_used": ["Расходы годов 3–5: бенчмарки отрасли"],
            "result": {"model": "saas", "currency": "RUB", "npv": база, "npv_uncapped": 1_427_503_186, "irr": 8.7915,
                       "payback_years": 0.1155, "dpp_years": 0.1444, "breakeven_month": 1, "bench_share": 0.42,
                       "unit": {"arpu": 39000, "cac": 6349, "ltv": 1_114_286, "ltv_cac": 175.5057, "lifetime_months": 28.5714},
                       "pl": _PL,
                       "scenarios": [{"name": "Пессимист.", "npv": песс, "irr": 6.4253, "npv_uncapped": 850_722_524},
                                     {"name": "Базовый", "npv": база, "irr": 8.7915, "npv_uncapped": 1_427_503_186},
                                     {"name": "Оптимист.", "npv": опт, "irr": 7.3648, "npv_uncapped": 1_443_807_646}],
                       "interpretation": {"text": "NPV положительный", "tone": "warn"}}}


def _экономист(конверт: dict | None = None, **в_ответ) -> dict:
    """Волна unit-economics-checker: прочитал оценку заявки (факт чтения), вызвал калькулятор, ответил по схеме."""
    конверт = _конверт_экономики() if конверт is None else конверт
    вызовы = [_ЧИТАЕТ_ОЦЕНКУ, {"step": 2, "tool": "mcp:mira-calc:unit_economics",
                              "args": {"row": {"initiative_name": НАЗВАНИЕ}, "detail": True},
                              "observation": "…", "конверт": конверт}]
    ответ = {"intake_id": "pm-002", "icp": "владелец маркетплейса", "цена": "39 000 ₽/мес",
             "стоимость_на_пользователя": "CAC 6 349 ₽", "допущения": ["рост 6 %/мес"],
             "сценарии": [{"имя": "Пессимист.", "npv": 1.0}, {"имя": "Базовый", "npv": 2.0}, {"имя": "Оптимист.", "npv": 3.0}],
             "маржа": "80 %", "окупаемость": {"payback_years": 0.1, "dpp_years": 0.14, "breakeven_month": 1},
             "ломающее_допущение": {"что": "цена 39 000 ₽", "при_каком_изменении": "падение вдвое",
                                    "реалистичность": "средняя", "основание": "конкурент отдаёт за 19 000"},
             "скрытые_косты": ["поддержка клиентов"], "красные_флаги": ["выручка упирается в TAM в год 1"],
             "условие_остановки": "если через 6 месяцев CAC > 20 000 ₽ — стоп", "вердикт": "окупается",
             "источники": ["mira-calc:unit_economics"], "итог": "окупается на 1-м месяце", **в_ответ}
    return {"skill": "unit-economics-checker", "text": "экономика", "tool_calls": вызовы, "structured": ответ}


def test_экономист_кладёт_три_сценария_числами_конверта(monkeypatch):
    dr = _в_памяти(monkeypatch)
    dr.append("pm_assessment", [{"id": "asm-pm-002", "intake_id": "pm-002", "инициатива": НАЗВАНИЕ, "сумма": 20}])
    чеки = _sink(_экономист(), контракт=ЭКОНОМ_КОНТРАКТ)
    assert чеки == [{"skill": "unit-economics-checker", "entity": "pm_scenario",
                     "ids": ["scn-pm-002-пессимист", "scn-pm-002-база", "scn-pm-002-оптимист"],
                     "заметка": "сценарии: пессимист, база, оптимист"}]
    песс, база, опт = (dr.get("pm_scenario", i) for i in чеки[0]["ids"])
    assert (песс["npv"], база["npv"], опт["npv"]) == (183_903_119, 261_223_901, 214_300_964)   # не слова модели (1/2/3)
    assert (песс["вид"], песс["имя"], база["вид"], опт["вид"]) == ("пессимист", "Пессимист.", "база", "оптимист")
    assert all(x["intake_id"] == "pm-002" and x["инициатива"] == НАЗВАНИЕ for x in (песс, база, опт))
    # Общие метрики базы и записка навыка — в каждой записи: читатель любого сценария видит картину целиком.
    for x in (песс, база, опт):
        assert x["вердикт"] == "окупается" and x["tco"] == "не считалось"
        assert x["база"]["payback_years"] == 0.1155 and x["база"]["breakeven_month"] == 1
        assert x["база"]["unit"]["ltv_cac"] == 175.5057 and x["база"]["interpretation"]["tone"] == "warn"
        assert x["sensitivity"] == {"npv": [183_903_119, 261_223_901], "irr": [6.4253, 8.7915]}   # считает код
        assert x["ломающее_допущение"]["при_каком_изменении"] == "падение вдвое"
        assert x["условие_остановки"].startswith("если через 6 месяцев") and x["итог"] == "окупается на 1-м месяце"
        assert x["красные_флаги"] == ["выручка упирается в TAM в год 1"] and x["скрытые_косты"] == ["поддержка клиентов"]
        assert x["warnings"] and x["assumptions_used"] and x["источники"] == ["mira-calc:unit_economics"]
        assert (x["model_version"], x["валюта"], x["ref_synced_at"], x["ttl_sec"]) == (
            "2026.10-unified", "RUB", "2026-12-19T10:00:00Z", 0)
        assert x["provenance"]["tool"] == sr.ТУЛ_ЭКОНОМИКИ and x["provenance"]["run"] == "run-6aff41"
    # Без полного расчёта P&L есть только у базы (он в конверте); чем сценарий отличается — неизвестно.
    assert база["p&l"] == _PL and песс["p&l"] == [] and база["допущения_сценария"] == {}
    assert база["artifact_id"] == "" and "вердикт_модели" not in база


@pytest.mark.parametrize("песс,база,вердикт", [
    (183_903_119, 261_223_901, "окупается"),
    (-50_000_000, 261_223_901, "на грани"),      # база в плюсе, пессимист — в минусе
    (183_903_119, -1, "не окупается"),           # база в минусе
])
def test_вердикт_экономики_по_npv_конверта(песс, база, вердикт):
    """Правило из текста навыка применяет код: модель может и поднять вердикт."""
    assert sr._вердикт_экономики(_конверт_экономики(песс, база)["result"]) == вердикт


def test_вердикт_экономики_без_чисел_и_с_нераспознанными_видами():
    assert sr._вердикт_экономики({"scenarios": [{"name": "Базовый", "npv": "n/a"}]}) == "недостаточно данных"
    # Виды не распознаны: база — средний по NPV, пессимист — худший.
    чужие = [{"name": "A", "npv": 30}, {"name": "B", "npv": -5}, {"name": "C", "npv": 10}]
    assert sr._вердикт_экономики({"scenarios": чужие}) == "на грани"
    assert sr._вердикт_экономики({"scenarios": [{"name": "A", "npv": 3}, {"name": "B", "npv": -5}, {"name": "C", "npv": -1}]}) == "не окупается"
    виды = [sr._вид(n, i) for i, n in enumerate(["Пессимист.", "Базовый", "Оптимист.", "Прорывной"])]
    assert виды == ["пессимист", "база", "оптимист", "сценарий4"]


def test_вердикт_модели_о_экономике_расшёлся_с_правилом_хранится_рядом(monkeypatch):
    dr = _в_памяти(monkeypatch)
    _sink(_экономист(_конверт_экономики(песс=-50_000_000), вердикт="окупается"), контракт=ЭКОНОМ_КОНТРАКТ)
    база = dr.get("pm_scenario", "scn-pm-002-база")
    assert (база["вердикт"], база["вердикт_модели"]) == ("на грани", "окупается")


def test_полный_расчёт_из_артефакта_даёт_допущения_и_pl_каждого_сценария(monkeypatch):
    """`detail: true` — тул отдаёт полный расчёт артефактом (skill_tools кладёт карточку в журнал шага);
    из него — чем сценарий отличается от базы и его P&L."""
    dr = _в_памяти(monkeypatch)
    деталь = {"scenarios": [{"name": "Пессимист.", "revenue_growth": 0.042, "gross_margin": 0.8033, "churn_rate": 0.0525, "pl": _PL},
                           {"name": "Базовый", "revenue_growth": 0.06, "gross_margin": 0.85, "churn_rate": 0.035, "pl": _PL},
                           {"name": "Оптимист.", "revenue_growth": 0.08, "gross_margin": 0.9, "churn_rate": 0.02, "pl": _PL}]}
    карточки = artifacts.сохранить({"unit_economics-detail.json": base64.b64encode(json.dumps(деталь).encode()).decode()},
                                   отдел="product", тул=sr.ТУЛ_ЭКОНОМИКИ)["артефакты"]
    волна = _экономист()
    волна["tool_calls"][1]["конверт"]["артефакты"] = карточки      # как в журнале шага: карточки внутри конверта
    чеки = _sink(волна, контракт=ЭКОНОМ_КОНТРАКТ)
    assert чеки[0]["заметка"] == "сценарии: пессимист, база, оптимист (полный расчёт)"
    песс, опт = dr.get("pm_scenario", "scn-pm-002-пессимист"), dr.get("pm_scenario", "scn-pm-002-оптимист")
    assert песс["допущения_сценария"] == {"revenue_growth": 0.042, "gross_margin": 0.8033, "churn_rate": 0.0525}
    assert песс["p&l"] == _PL and опт["p&l"] == _PL and опт["artifact_id"] == карточки[0]["id"]
    # Артефакт не читается — записи всё равно честные, из конверта.
    волна["tool_calls"][1]["конверт"]["артефакты"] = [{"id": "арт-потерян"}]
    _sink(волна, контракт=ЭКОНОМ_КОНТРАКТ)
    assert dr.get("pm_scenario", "scn-pm-002-пессимист")["допущения_сценария"] == {}


def test_экономист_без_расчёта_заявки_или_контракта_ничего_не_пишет(monkeypatch):
    dr = _в_памяти(monkeypatch)
    без_расчёта = _экономист()
    без_расчёта["tool_calls"][1]["конверт"] = {"warnings": ["тул не разрешён навыку"]}
    assert _sink(без_расчёта, контракт=ЭКОНОМ_КОНТРАКТ)[0]["заметка"] == "без расчёта"
    не_читал = _экономист()
    не_читал["tool_calls"] = не_читал["tool_calls"][1:]                  # заявку не читал и не назвал
    не_читал["structured"]["intake_id"] = ""
    assert _sink(не_читал, контракт=ЭКОНОМ_КОНТРАКТ)[0]["заметка"] == "нет intake_id"
    assert _sink(_экономист(), контракт=КОНТРАКТ)[0]["заметка"] == "контракт не просит запись"   # Оценщик в pm_scenario только читает
    assert dr.query("pm_scenario") == []


def test_заявка_экономиста_из_чтения_оценки_по_id_записи_и_карточка_журнала():
    """Оценку читают и по фильтру intake_id, и прямо по id записи `asm-<заявка>`; карточка артефакта — словарь."""
    волна = _экономист()
    волна["tool_calls"][0]["args"] = {"entity": "pm_assessment", "id": "asm-pm-002", "fields": ["id", "инициатива"]}
    волна["structured"]["intake_id"] = ""
    assert sr._заявка(волна["structured"], волна["tool_calls"]) == "pm-002"
    assert sr._артефакт({"артефакты": [{"id": "арт-abc", "имя": "unit_economics-detail.json"}]}) == "арт-abc"
    assert sr._артефакт({"артефакты": ["арт-оценки"]}) == "арт-оценки" and sr._артефакт({}) == ""

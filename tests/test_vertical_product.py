# -*- coding: utf-8 -*-
"""Вертикаль «Продуктовый менеджмент» как пакет: манифест не врёт, контракт честен, числа — из кода.

Отдел продукта доказывает, что строить и стоит ли: баллы считает калькулятор, модель объясняет,
решение принимает человек (docs/PRODUCT_FAMILY_ARCHITECTURE.md). Пакет — единица поставки,
поэтому здесь проверяется то, что при расхождении узнаётся только у заказчика на первом прогоне:

* манифест сходится с содержимым, всё требуемое есть в системе;
* контракт проходит входной контроль, а граф агента собирается без ошибок — точки с человеком
  на канве соответствуют точкам контракта;
* навыки контракта — из ростера семьи «product», а сущности, на которые ссылаются навыки
  отдела, описаны в CANONICAL_SCHEMAS (иначе обещание без схемы);
* справочник стоимости несёт источник и дату у каждой строки и совпадает с модулем pmhucks.
"""
from __future__ import annotations

import json
import os
import re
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

import ape  # noqa: E402
from server import assembly, ingress  # noqa: E402
from server.routes import verticals as v  # noqa: E402

ПАКЕТ = КОРЕНЬ / "verticals" / "product"


def _манифест() -> dict:
    return json.loads((ПАКЕТ / "vertical.json").read_text(encoding="utf-8"))


def _контракт() -> dict:
    return json.loads((ПАКЕТ / "contract.json").read_text(encoding="utf-8"))


def _агент() -> dict:
    return json.loads((ПАКЕТ / "agent_body.json").read_text(encoding="utf-8"))


def _навыки_семьи(fam: str) -> set[str]:
    return {s for _, навыки in ape.AGENT_FAMILIES[fam]["members"].values() for s in навыки}


def test_пакет_проходит_сверку():
    ошибки = v._сверить(ПАКЕТ, _манифест())
    assert ошибки == [], ошибки


def test_всё_требуемое_есть_в_системе():
    нет = v._чего_нет(_манифест())
    assert not any(нет.values()), нет


def test_контракт_проходит_входной_контроль_семьи_product():
    res = ingress.validate(_контракт())
    assert res.errors == [], res.errors
    assert res.accepted
    cr = _контракт()["capability_request"]
    assert cr["family"] == "product"
    assert cr["family"] in ape.AGENT_FAMILIES


def _все_сценарии() -> list[tuple[dict, dict, dict]]:
    """Все сценарии пакета (основной + «содержит.сценарии»): описание, контракт, тело агента."""
    out = []
    for с in v._сценарии(_манифест()):
        out.append((с, json.loads((ПАКЕТ / с["контракт"]).read_text(encoding="utf-8")),
                    json.loads((ПАКЕТ / с["агент"]).read_text(encoding="utf-8"))))
    return out


ДОПОЛНИТЕЛЬНЫЕ = {"business-canvas", "competitive-analysis", "report-editor", "flow-metrics",
                  "weekly-update", "prd-writer", "acceptance-criteria", "meeting-action-items",
                  "deep-research", "market-sizing", "experiment", "metrics", "metrics-review", "okr",
                  "stakeholder-update", "c4-diagram", "mlsdd-writer", "brd-nfr", "cjm", "summarize-interview",
                  "usability-review", "wireframe", "roadmap-update", "wsjf"}
СЦЕНАРИИ = {"основной", "researcher", "economist", "planner", "spec-writer", "analyst", "roadmap"} | ДОПОЛНИТЕЛЬНЫЕ


def test_все_цепочки_обеспечены_графами_пакета():
    from server import dept_chain, supervisor
    навыки = set().union(*(supervisor._навыки_агента(a) for _, _, a in _все_сценарии()))
    for имя, шаги in dept_chain.ПЛАНЫ.items():
        assert set(шаги) <= навыки, (имя, set(шаги) - навыки)


def test_пакет_привозит_оценщика_исследователя_и_экономиста():
    сценарии = {с["id"]: с for с, _, _ in _все_сценарии()}
    assert set(сценарии) == СЦЕНАРИИ
    assert сценарии["planner"]["роль"] == "ai-infra-planner"
    assert сценарии["spec-writer"]["роль"] == "pm-spec-writer"
    assert сценарии["analyst"]["роль"] == "pm-analyst"
    assert сценарии["roadmap"]["роль"] == "pm-roadmap"
    assert сценарии["основной"]["роль"] == "initiative-assessor"
    assert сценарии["researcher"]["роль"] == "product-discovery"
    assert сценарии["economist"]["роль"] == "product-economist"


def test_агент_собирается_а_точки_с_человеком_совпадают_с_контрактом():
    res = ingress.validate(_контракт())
    проверка = assembly.check_graph(_агент()["graph"], res.intake, ape.skill_safety, reads_data=set())
    assert проверка["errors"] == [], проверка["errors"]
    assert проверка["warnings"] == [], проверка["warnings"]
    контракта = len(_контракт()["deployment_contract"]["hitl_points"])
    assert проверка["hitl_count"] == контракта
    # Баллы — из калькулятора, а не из смелости узла: выше A1 отделу не дано.
    assert проверка["autonomy_max"] == "A1"


def test_каждый_сценарий_под_свой_контракт_и_роль_ростера():
    """Отдел = пакет: второй и третий агенты (Исследователь, Экономист) едут своими контрактами и графами, а не «ещё одной
    цепочкой под чужой потолок»: audit_id тела = audit_id контракта, навыки канвы = навыкам
    контракта = ростеру роли, точки с человеком на канве = точкам контракта, автономия ≤ A1."""
    ростер = _навыки_семьи("product")
    for с, контракт, агент in _все_сценарии():
        где = с["id"]
        res = ingress.validate(контракт)
        assert res.accepted, (где, res.errors)
        assert агент["contract_audit_id"] == контракт["capability_request"]["audit_id"], где
        проверка = assembly.check_graph(агент["graph"], res.intake, ape.skill_safety, reads_data=set())
        assert проверка["errors"] == [] and проверка["warnings"] == [], (где, проверка)
        assert проверка["hitl_count"] == len(контракт["deployment_contract"]["hitl_points"]), где
        assert проверка["autonomy_max"] == "A1", где
        навыки = {s["id"] for s in контракт["capability_request"]["skills"]}
        assert навыки <= ростер and all(s in ape.SKILLS for s in навыки), (где, навыки)
        на_канве = {n["skill"] for n in агент["graph"]["nodes"] if n.get("kind") == "skill"}
        assert на_канве == навыки, где
        # Роль сценария — та, чью цепочку привозит агент.
        роль = set(ape.AGENT_FAMILIES["product"]["members"][с["роль"]][1])
        # У роли есть и другие навыки: канва запускает только согласованный сценарий.
        сценарные = {
            "economist": ["cost-estimator", "unit-economics-checker"],
            "planner": ["infra-planner", "rag-architect", "adr-writer"],
            "spec-writer": ["bft-draft", "user-stories", "spec-reviewer", "agent-design-writer", "to-tickets"],
            "analyst": ["dashboard-builder", "status-report"],
            "roadmap": ["roadmap-fact", "plan-portfolio", "plan-shift"],
        }
        if где in ДОПОЛНИТЕЛЬНЫЕ:
            assert на_канве == {где} and где in роль, где
        elif где in сценарные:
            assert на_канве <= роль, где
            assert [n["skill"] for n in агент["graph"]["nodes"] if n.get("kind") == "skill"] == сценарные[где], где
        else:
            assert на_канве == роль, где
        # Пишет только в то, на что просит доступ: Исследователь — досье возможности, Экономист — сценарии.
        запись = {str(m["id"]).split("·")[-1].strip() for m in контракт["capability_request"]["modules"]
                  if m["access"] == "write"}
        пишет = {"product-discovery": {"pm_opportunity"}, "product-economist": {"pm_scenario"},
                 "initiative-assessor": {"pm_assessment"}, "ai-infra-planner": {"pm_infra_plan"}}
        if где in ДОПОЛНИТЕЛЬНЫЕ:
            assert all(m['access'] == 'read' for m in контракт['capability_request']['modules']), где
        else:
            assert запись == пишет.get(с["роль"], set()), где


def test_стоимость_llm_переходит_от_оценщика_стоимости_к_экономисту():
    """`cost-estimator` → `unit-economics-checker`: входы второго из выходов первого — ключи его схемы
    (шаг 3 строки расчёта — cogs_для_калькулятора), раннер подаёт их блоком «вход от навыка»; узлы
    идут в этом порядке, и обе точки с человеком на канве — те, что названы в контракте Экономиста."""
    from server import runner
    стоимость, экономика = _шаблон("cost-estimator"), _шаблон("unit-economics-checker")
    выходы = {p["path"] if "path" in p else p for p in стоимость["produces"]} | set(стоимость["json_schema"]["properties"])
    входы = [i for i in экономика["inputs"]["optional"] + экономика["inputs"]["required"] if i.get("from") == "skill"]
    assert {i["skill"] for i in входы} == {"cost-estimator"}
    assert all(i["path"] in выходы for i in входы), [i["path"] for i in входы]
    assert any(i["path"] == "cogs_для_калькулятора" for i in входы)
    cogs = {"cogs_monthly": 186_000, "requests_per_day": 20_000, "валюта": "RUB", "расчёт": "…", "источник": "ref_api_price:x"}
    блок = runner._upstream_block("unit-economics-checker", экономика["inputs"],
                                  {"cost-estimator": {"cogs_для_калькулятора": cogs, "итог": "не должно попасть"}})
    assert 'ВХОД ОТ НАВЫКА «cost-estimator» · cogs_для_калькулятора' in блок and "186000" in блок
    assert "не должно попасть" not in блок                              # только объявленные входы
    агент = json.loads((ПАКЕТ / "scenarios" / "economist.json").read_text(encoding="utf-8"))
    узлы = [n["id"] for n in агент["graph"]["nodes"] if n.get("kind") == "skill"]
    рёбра = [(e["from"], e["to"]) for e in агент["graph"]["edges"]]
    assert узлы == ["cost-estimator", "unit-economics-checker"] and ("cost-estimator", "unit-economics-checker") in рёбра
    assert [n["hitl"] for n in агент["graph"]["nodes"] if n.get("kind") == "skill"] == [True, True]


def test_находки_исследователя_переходят_трём_навыкам_входом_без_перечитывания_досье():
    """Слово владельца 20.12 (п. 2): веб-поиск — первыми шагами узла researcher, досье не перечитывать,
    три навыка — после узла. Прогоны 18:33–18:57: четыре волны были, но market-research, jtbd-formulator и
    icp-interviewer не объявляли вход от исследователя — шли в Data Plane за досье по угаданным полям
    («заявка» вместо intake_id → []) и писали «недостаточно данных». Волны — по рёбрам графа, вход — по
    контракту навыка: раннер подаёт объявленное блоком «ВХОД ОТ НАВЫКА»."""
    from server import runner, skill_contract as sc
    агент = json.loads((ПАКЕТ / "scenarios" / "researcher.json").read_text(encoding="utf-8"))
    узлы = [n for n in агент["graph"]["nodes"] if n.get("kind") == "skill"]
    волны = [[n["id"] for n in волна] for волна in runner._waves(узлы, агент["graph"]["edges"])]
    assert волны == [["researcher"], ["market-research"], ["jtbd-formulator"], ["icp-interviewer"]]
    исследователь = _шаблон("researcher")
    выходы = {p["path"] for p in исследователь["produces"]}
    for sid in ("market-research", "jtbd-formulator", "icp-interviewer"):
        t = _шаблон(sid)
        входы = [i for i in t["inputs"]["optional"] + t["inputs"]["required"]
                 if i.get("from") == "skill" and i.get("skill") == "researcher"]
        assert входы, f"{sid} не объявил вход от researcher — пойдёт перечитывать досье"
        assert all(i["path"] in выходы for i in входы), (sid, [i["path"] for i in входы])
        assert sc.coverage({"required": входы}, entities=set(), slots=set(),
                           upstream={"researcher": исследователь["produces"]}) == []
    # интервьюеру — образ ICP и JTBD от формулятора; формулятору — JTBD рынка от market-research
    интервьюер = _шаблон("icp-interviewer")
    assert {i["skill"] for i in интервьюер["inputs"]["optional"] if i.get("from") == "skill"} >= {"jtbd-formulator"}
    assert "icp" in {p["path"] for p in _шаблон("jtbd-formulator")["produces"]}
    # раннер подаёт только объявленное: находки — да, чужой «итог» — нет
    блок = runner._upstream_block("market-research", _шаблон("market-research")["inputs"],
                                  {"researcher": {"находки": [{"ось": "рынок и боль", "тезис": "рынок растёт",
                                                               "доказательство": "12 %", "источник": "https://x", "класс": "факт",
                                                               "уверенность": "высокая"}],
                                                  "итог": "не должно попасть"}})
    assert 'ВХОД ОТ НАВЫКА «researcher» · находки' in блок and "рынок растёт" in блок
    assert "не должно попасть" not in блок
    # сеть — первыми шагами: тело навыка больше не посылает в Data Plane раньше сети
    тело = (КОРЕНЬ / "skills" / "researcher" / "SKILL.md").read_text(encoding="utf-8")
    assert "Сначала Data Plane" not in тело and "Потом сеть" not in тело
    assert тело.index("Первые шаги — сеть") < тело.index("Заявку — один раз, досье — не перечитывай")


def test_сверка_ловит_сценарий_под_чужим_контрактом_и_без_файла(tmp_path):
    """Расхождение узнаётся на прогоне у заказчика: агент под чужим audit_id ставится под чужой
    потолок, обещанный файл — пустая установка."""
    import shutil
    копия = tmp_path / "product"
    shutil.copytree(ПАКЕТ, копия)
    манифест = _манифест()
    тело = json.loads((копия / "scenarios" / "researcher.json").read_text(encoding="utf-8"))
    тело["contract_audit_id"] = "product-assess-2026"
    (копия / "scenarios" / "researcher.json").write_text(json.dumps(тело, ensure_ascii=False), encoding="utf-8")
    ошибки = v._сверить(копия, манифест)
    assert any("агент собран под контракт «product-assess-2026»" in o for o in ошибки), ошибки
    манифест["содержит"]["сценарии"].append({"id": "researcher", "роль": "x", "агент": "scenarios/nope.json",
                                             "контракт": "scenarios/researcher.contract.json"})
    ошибки = v._сверить(копия, манифест)
    assert any("объявлен дважды" in o for o in ошибки), ошибки
    assert any("обещает агент «scenarios/nope.json», файла нет" in o for o in ошибки), ошибки


def test_у_семьи_семь_исполнителей_и_супервайзер():
    члены = ape.AGENT_FAMILIES["product"]["members"]
    assert len(члены) == 8 and "supervisor" in члены
    for роль, (_, навыки) in члены.items():
        assert навыки, роль
        for s in навыки:
            assert s in ape.SKILLS, f"{роль}: навык «{s}» отсутствует в каталоге"
    assert ape.route_family("оцени инициативу по юнит-экономике и tco") == "product"
    assert "product" in ape.detect_families("роадмап и бэклог гипотез")


def test_сущности_навыков_отдела_описаны_в_схемах():
    """Заявка, на которую ссылаются навыки без схемы в ядре, — обещание без проверки полей."""
    пропущено = []
    for sid in sorted(_навыки_семьи("product")):
        файл = КОРЕНЬ / "skills" / sid / "template.json"
        if not файл.is_file():
            continue
        входы = (json.loads(файл.read_text(encoding="utf-8")).get("inputs") or {})
        for ведро in ("required", "optional"):
            for it in (входы.get(ведро) or []):
                if isinstance(it, dict) and it.get("from") == "data":
                    if str(it.get("entity") or "") not in ape.CANONICAL_SCHEMAS:
                        пропущено.append(f"{sid}: {it.get('entity')}")
    assert not пропущено, пропущено
    # Сквозной ключ цепочки артефактов — заявка: всё, что после неё, соединяется по intake_id.
    for сущность in ("pm_opportunity", "pm_assessment", "pm_infra_plan", "pm_scenario",
                     "pm_risk", "pm_metric", "pm_roadmap"):
        assert ape.entity_join_key(сущность) == ["intake_id"], сущность
        assert "intake_id" in ape.CANONICAL_SCHEMAS[сущность]["required"], сущность


def test_families_в_шапке_навыков_равны_ростерам():
    """`families:` навыка — объединение семей ростеров, а не чья-то память."""
    принадлежность: dict[str, list[str]] = {}
    for fam, блок in ape.AGENT_FAMILIES.items():
        for _, навыки in (блок.get("members") or {}).values():
            for s in навыки:
                принадлежность.setdefault(s, [])
                if fam not in принадлежность[s]:
                    принадлежность[s].append(fam)
    разошлись = []
    for s in sorted(_навыки_семьи("product")):
        текст = (КОРЕНЬ / "skills" / s / "SKILL.md").read_text(encoding="utf-8")
        if not текст.startswith("---"):
            continue                      # без шапки: карточка из SKILLS, семей не несёт
        m = re.search(r"^families:\s*\[([^\]]*)\]", текст, re.M)
        фактические = [x.strip() for x in m.group(1).split(",") if x.strip()] if m else []
        if фактические != принадлежность[s]:
            разошлись.append(f"{s}: {фактические} != {принадлежность[s]}")
    assert not разошлись, разошлись


def _строки() -> list[dict]:
    return ape._adapter_json({"path": str(ПАКЕТ / "data" / "infra_benchmarks.json")})


def test_справочник_стоимости_несёт_источник_и_дату_у_каждой_строки():
    строки = _строки()
    assert len(строки) >= 60
    assert len({с["id"] for с in строки}) == len(строки)
    for с in строки:
        assert с["source_url"].startswith("https://github.com/mkhlsokolenko-ai/pmhucks/blob/"), с["id"]
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(с["checked_at"])), с["id"]
        assert с["lo"] <= с["mid"] <= с["hi"], с["id"]
        assert с["unit"] in ("USD/мес", "USD/ГБ-мес"), с["id"]


def test_справочник_стоимости_равен_модулю_pmhucks():
    """Числа выписаны скриптом из cost-benchmarks.js (e623ad0), а не набраны руками:
    три известные позиции модуля — сторож от «кто-то поправил цифру»."""
    по_ид = {с["id"]: с for с in _строки()}
    for ид, mid, lo, hi in (("metrics_stack/datadog", 600, 300, 1500),
                            ("compliance/soc2", 2500, 1500, 5000),
                            ("vector_db/pinecone", 33, 25, 70),
                            ("compliance/fz152", 700, 300, 1800)):
        assert (по_ид[ид]["mid"], по_ид[ид]["lo"], по_ид[ид]["hi"]) == (mid, lo, hi), ид


def test_рецепт_справочника_читает_файл_пакета():
    рец = json.loads((ПАКЕТ / "recipes" / "ref_infra_benchmarks.json").read_text(encoding="utf-8"))
    норм = ape.normalize_recipe("ref_infra_benchmarks", рец)
    assert норм["entity"] == "ref_infra_benchmark"
    # В образе пакет лежит в /app; локально тот же файл читается по пути репозитория.
    assert рец["source"]["path"] == "/app/verticals/product/data/infra_benchmarks.json"
    assert set(рец["map"]) == set(_строки()[0])
    assert "ref_infra_benchmark" in ape.CANONICAL_SCHEMAS


def test_адаптер_заявок_читает_шапку_и_тело(tmp_path):
    """Файл заявки = шапка «ключ: значение» + тело; число — числом, список — списком, CRLF не мешает."""
    d = tmp_path / "intakes"
    d.mkdir()
    (d / "prd-001-assistant.md").write_text(
        "---\nназвание: Ассистент поддержки\nзаказчик: Директор по сервису\n"
        "проблема: 40 % обращений — типовые\nбюджет: 2500000\nсрок: 2027-Q2\nдата: 2026-12-19\n"
        "статус: новая\nтеги: [nlu, rag]\n# комментарий: не поле\n---\n# Подробно\nПервый абзац.\n\nВторой.\n",
        encoding="utf-8")
    (d / "prd-002.md").write_text("---\r\nid: PRD-002\r\nназвание: «Чат с каталогом»\r\n---\r\nТело.\r\n",
                                  encoding="utf-8", newline="")
    строки = ape._adapter_intake({"target": str(d)})
    assert [с["id"] for с in строки] == ["prd-001-assistant", "PRD-002"]
    первая = строки[0]
    assert первая["название"] == "Ассистент поддержки"
    assert первая["бюджет"] == 2500000 and isinstance(первая["бюджет"], int)
    assert первая["срок"] == "2027-Q2" and первая["дата"] == "2026-12-19"
    assert первая["теги"] == ["nlu", "rag"]
    assert "# комментарий" not in первая
    assert первая["описание"] == "# Подробно\nПервый абзац.\n\nВторой."
    assert (первая["источник"], первая["файл"]) == ("файл", "prd-001-assistant.md")
    assert строки[1]["название"] == "«Чат с каталогом»" and строки[1]["описание"] == "Тело."
    assert ape._intake_значение("'в кавычках'") == "в кавычках"


def test_заявка_без_шапки_и_пустой_каталог_ошибки_а_не_пусто(tmp_path):
    (tmp_path / "bad.md").write_text("# Просто текст без шапки\n", encoding="utf-8")
    with pytest.raises(ValueError, match="нет шапки"):
        ape._adapter_intake({"target": str(tmp_path / "bad.md")})
    пусто = tmp_path / "empty"
    пусто.mkdir()
    with pytest.raises(ValueError, match="заявок не найдено"):
        ape._adapter_intake({"target": str(пусто)})


def test_рецепт_заявок_читает_том_данных_а_не_образ():
    рец = json.loads((ПАКЕТ / "recipes" / "product_intake.json").read_text(encoding="utf-8"))
    норм = ape.normalize_recipe("product_intake", рец)
    assert норм["entity"] == "pm_intake"
    assert рец["source"]["kind"] == "intake"
    assert "intake" in ape.SOURCE_ADAPTERS
    # Заявки пишут люди: каталог переживает выкатку образа, потому что лежит в томе данных.
    assert рец["source"]["target"].startswith("~/.ape/files/")
    м = _манифест()
    assert set(м["содержит"]["рецепты"]) == {"product_intake", "ref_infra_benchmarks", "ref_fx_rates"}
    assert set(м["требует"]["адаптеры"]) == {"intake", "json", "fx_rates"}
    assert "ref_fx_rate" in м["требует"]["сущности"] and м["версия"] == "1.4.0"


def test_установка_ставит_контракты_рецепты_и_черновики_агентов():
    """Сквозной путь: ручка установки принимает контракты, кладёт рецепты и агентов отдела, и
    говорит об этом — по каждому сценарию."""
    from fastapi.testclient import TestClient
    from server import rules_store, web_api
    правила_было = dict(rules_store._MEM)
    try:
        r = TestClient(web_api.app).post("/api/verticals/product/install")
        assert r.status_code == 200, r.text
        д = r.json()
        по_виду: dict[str, list] = {}
        for строка in д["отчёт"]:
            по_виду.setdefault(строка["что"], []).append(строка)
            assert строка["итог"] in ("поставлен", "обновлён", "пропущен"), строка
        # Правил пакет не везёт — значит, в отчёте их и нет: молча ничего не происходит.
        assert set(по_виду) == {"контракт", "рецепт", "агент"}, по_виду.keys()
        assert {с["id"] for с in по_виду["рецепт"]} == {"product_intake", "ref_infra_benchmarks", "ref_fx_rates"}
        assert д["audit_id"] == "product-assess-2026" and д["агент"]
        assert д["установлена"] is True
        # Все сценарии отдела — каждый контракт принят, под ним черновик агента; повторная установка
        # контракт не перезаписывает, а черновик обновляет (UPSERT draft, ADR-024).
        агенты = {а["сценарий"]: а for а in д["агенты"]}
        assert set(агенты) == СЦЕНАРИИ
        assert len({a["id"] for a in агенты.values()}) == len(СЦЕНАРИИ)
        for с, _, _ in _все_сценарии():
            assert агенты[с["id"]]["роль"] == с["роль"]
        assert агенты["researcher"]["audit_id"] == "product-discovery-2026"
        assert агенты["researcher"]["роль"] == "product-discovery" and агенты["researcher"]["id"]
        assert агенты["economist"]["audit_id"] == "product-econ-2026"
        assert агенты["economist"]["роль"] == "product-economist" and агенты["economist"]["id"]
        assert {с["id"] for с in по_виду["контракт"]} == {
            "product-assess-2026", "product-discovery-2026", "product-econ-2026", "product-infra-2026",
            "product-spec-2026", "product-metrics-2026", "product-roadmap-2026", "product-metrics-tree-2026"} | {
                f"product-{s}-2026" for s in ДОПОЛНИТЕЛЬНЫЕ - {"metrics"}}
        карточка = TestClient(web_api.app).get("/api/verticals/product").json()
        по_id = {с["id"]: с for с in карточка["сценарии"]}
        assert set(по_id) == СЦЕНАРИИ
        assert по_id["researcher"]["принят"] and по_id["researcher"]["роль"] == "product-discovery"
        assert по_id["economist"]["принят"] and по_id["economist"]["роль"] == "product-economist"
        r2 = TestClient(web_api.app).post("/api/verticals/product/install")
        assert r2.status_code == 200, r2.text
        контракты2 = [с for с in r2.json()["отчёт"] if с["что"] == "контракт"]
        assert all(с["итог"] == "пропущен" for с in контракты2), контракты2
        assert [а["id"] for а in r2.json()["агенты"]] == [а["id"] for а in д["агенты"]]
    finally:
        rules_store._MEM.clear()
        rules_store._MEM.update(правила_было)


# Девять критериев 1–3 — вход mira-calc:initiative_score (fabric-gateway/mira-calc/src/glue.js: КРИТЕРИИ).
КРИТЕРИИ = [("Бизнес-ценность", "business_value"), ("Наличие данных", "data_available"),
            ("Сложность реализации", "complexity"), ("Влияние на процессы", "process_impact"),
            ("Стоимость реализации", "cost"), ("Потенциал ROI", "roi_potential"),
            ("Стратегическое соответствие", "strategic"), ("Риск реализации", "risk"),
            ("Готовность команды", "team_readiness")]


def _шаблон(sid: str) -> dict:
    return json.loads((КОРЕНЬ / "skills" / sid / "template.json").read_text(encoding="utf-8"))


def test_рубрика_оценщика_и_селектора_равна_шкале_калькулятора():
    """Прежняя рубрика (восемь критериев 0–5, сумма из 40) калькулятором не считалась: навык
    обещал числа, которых код не даёт. Метки — как в `weak` конверта, коды — как в полях criteria_*."""
    метки, коды = [м[0] for м in КРИТЕРИИ], [м[1] for м in КРИТЕРИИ]
    оценка = _шаблон("idea-scorer")["json_schema"]["properties"]["оценки"]["items"]
    свойства = оценка["properties"]
    assert (свойства["критерий"]["enum"], свойства["код"]["enum"]) == (метки, коды)
    assert {"критерий", "код", "балл"} <= set(оценка["required"])
    конверт = _шаблон("idea-scorer")["json_schema"]
    assert "конверт" in конверт["required"] and "model_version" in конверт["properties"]["конверт"]["required"]
    рубрика = (КОРЕНЬ / "skills" / "idea-scorer" / "references" / "rubric.md").read_text(encoding="utf-8")
    for метка, код in КРИТЕРИИ:
        assert f"**{метка}**" in рубрика and f"`{код}`" in рубрика, метка
    for якорь in ("9–27", "≥22 high", "16–21 medium", "high_risk", "low_score", "pit"):
        assert якорь in рубрика, якорь
    селектор = _шаблон("idea-selector")["json_schema"]["properties"]
    перенос = селектор["идеи"]["items"]["properties"]["оценки"]["items"]["properties"]
    assert (перенос["критерий"]["enum"], перенос["код"]["enum"]) == (метки, коды)
    assert селектор["сравнение_по_критериям"]["items"]["properties"]["критерий"]["enum"] == метки
    assert {"ice", "квадрант", "ранг"} <= set(селектор["идеи"]["items"]["required"])


def test_навыки_читают_заявку_по_полям_и_не_считают_недопрошенную():
    """Прогон 19.12: шаги Оценщика ушли на обрезанное чтение заявки, до калькулятора дело не дошло.
    Навыки читают с `fields`, вызывают калькулятор по его контракту, «новая» заявка без допроса
    не оценивается — точка контракта «владелец подтверждает допущения до баллов»."""
    тексты = {sid: (КОРЕНЬ / "skills" / sid / "SKILL.md").read_text(encoding="utf-8")
              for sid in ("grill-me", "idea-scorer", "idea-selector")}
    for sid, текст in тексты.items():
        assert '"fields"' in текст, sid
    for имя in ("mcp:mira-calc:initiative_score", "criteria_business_value", "criteria_team_readiness"):
        assert имя in тексты["idea-scorer"], имя
    assert "mcp:mira-calc:prioritize" in тексты["idea-selector"] and '"initiatives"' in тексты["idea-selector"]
    assert "не допрошена" in тексты["idea-scorer"] and "Без собеседника" in тексты["grill-me"]
    названия = {n["id"]: n.get("title", "") for n in _агент()["graph"]["nodes"]}
    assert "карта пробелов" in названия["grill-me"]
    assert "initiative_score" in названия["idea-scorer"] and "prioritize" in названия["idea-selector"]

# -*- coding: utf-8 -*-
"""Записи Data Plane из расчётов навыков — пишет код прогона, а не навык.

**Зачем.** Навыки «Оценщика инициатив» обещали: «блок JSON кладёт в сущность pm_assessment процесс
отдела». Инструмента записи у навыков нет, и никто не клал. Прогон 20.12: idea-selector не нашёл
оценок idea-scorer, потратил все три шага на чтение и переоценку заявки — до `prioritize` не дошёл.

**Как.** Числа — из конверта MCP-тула, который навык вызвал (код видел расчёт целиком, до обрезки
наблюдения), объяснения — из структурированного ответа навыка. Запись — после каждой волны графа
(`runner.run_live(record_sink=…)`): навык следующей волны читает результат предыдущей из сущности.
Границы две, обе fail-closed: пишем только в сущность, на которую контракт агента просит
`access: write`, и только при живом расчёте — «без расчёта» оценкой не считается.

Исследователь (product-discovery, 20.12) — тем же путём: разделы четырёх навыков складываются
в одно досье возможности `pm_opportunity` (`opp-<заявка>`), версия за версией; калькулятора у рынка
нет, поэтому вместо конверта — адрес источника у каждой находки, что проверяет сам навык.

Экономист (product-economist, 20.12) — три записи `pm_scenario` (`scn-<заявка>-<вид>`) из одного
конверта `unit_economics`: по сценарию калькулятора на запись, общие метрики базы — в каждой;
TCO сюда не входит — его считает `infra_plan` Планировщика.
"""
from __future__ import annotations

import asyncio
import base64
import json
import math
import time
from functools import partial
from datetime import datetime, timezone

from . import dataplane_records as dr

ТУЛ_ОЦЕНКИ = "mcp:mira-calc:initiative_score"
ТУЛ_РАНГОВ = "mcp:mira-calc:prioritize"
ТУЛ_ЭКОНОМИКИ = "mcp:mira-calc:unit_economics"
КОДЫ = ("business_value", "data_available", "complexity", "process_impact", "cost", "roi_potential",
        "strategic", "risk", "team_readiness")
_НЕТ = "не удалось определить"             # «данных нет» по схеме навыка: id из него не собираем
_ЛЕСТНИЦА = {"go": 2, "доработать": 1, "no-go": 0}


def _вердикт(res: dict) -> str:
    """Правило рубрики над конвертом — то же, что в тексте навыка; так код проверяет ответ модели.
    priority high → go, medium → доработать, low → no-go; флаг high_risk или провал Бизнес-ценности /
    Наличия данных — не выше «доработать»; квадрант pit → no-go."""
    в = _ЛЕСТНИЦА[{"high": "go", "medium": "доработать"}.get(str(res.get("priority") or ""), "no-go")]
    критерии = res.get("criteria") if isinstance(res.get("criteria"), dict) else {}
    флаги = [str(f.get("code") if isinstance(f, dict) else f) for f in (res.get("flags") or [])]

    def слаба(k: str) -> bool:      # оценки нет (null) — тоже слабое место: калькулятор считает её нулём
        v = критерии.get(k)
        return not isinstance(v, (int, float)) or v <= 1

    if "high_risk" in флаги or слаба("business_value") or слаба("data_available"):
        в = min(в, _ЛЕСТНИЦА["доработать"])
    if isinstance(res.get("matrix"), dict) and res["matrix"].get("quad") == "pit":
        в = _ЛЕСТНИЦА["no-go"]
    return next(имя for имя, х in _ЛЕСТНИЦА.items() if х == в)


def _конверт(r: dict, тул: str) -> tuple[dict, dict]:
    """Последний удавшийся вызов тула навыком: его конверт (целиком) и аргументы."""
    вызовы = r.get("tool_calls") if isinstance(r.get("tool_calls"), list) else []
    for c in reversed(вызовы):
        if (isinstance(c, dict) and c.get("tool") == тул and isinstance(c.get("конверт"), dict)
                and isinstance(c["конверт"].get("result"), dict)):
            return c["конверт"], (c.get("args") if isinstance(c.get("args"), dict) else {})
    return {}, {}


_ЦЕПОЧКА = ("pm_opportunity", "pm_assessment", "pm_infra_plan", "pm_scenario")   # соединяются по intake_id
_ПРЕФИКСЫ = ("asm-", "opp-", "inf-")   # id записи отдела = префикс + id заявки (оценка, досье возможности)


def _заявка(st: dict, вызовы) -> str:
    """id заявки: факт из вызова чтения важнее слова модели; прочитано несколько — верим модели.
    Заявку читают прямо (pm_intake по id) или через артефакт цепочки (pm_* по фильтру intake_id,
    по id записи `asm-<заявка>` / `opp-<заявка>`)."""
    прочитано: list[str] = []
    for c in вызовы or []:
        a = c.get("args") if isinstance(c, dict) and isinstance(c.get("args"), dict) else {}
        if not isinstance(c, dict) or c.get("tool") not in ("data_query", "data_get"):
            continue
        e = str(a.get("entity") or "")
        ф = a.get("filter") if isinstance(a.get("filter"), dict) else {}
        х = str(a.get("id") or ф.get("id") or "").strip()
        i = х if e == "pm_intake" else ""
        if e in _ЦЕПОЧКА:
            i = str(ф.get("intake_id") or "").strip() or next(
                (х[len(p):] for p in _ПРЕФИКСЫ if х.startswith(p)), "")
        if i and i not in прочитано:
            прочитано.append(i)
    названный = str(st.get("intake_id") or "").strip()
    if названный == _НЕТ:
        return ""
    if названный in прочитано or len(прочитано) != 1:
        return названный
    return прочитано[0]


def _дата(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _провенанс(навык: str, тул: str, ctx: dict, now: float) -> dict:
    return {"fetched_at": now, "recipe": f"skill:{навык}", "source": тул.split(":")[1], "tool": тул,
            "skill": навык, "actor": ctx.get("actor") or "", "run": ctx.get("trace_id") or ""}


def _артефакт(env: dict) -> str:
    """id артефакта расчёта: журнал шага несёт карточки (`artifacts.сохранить`), тесты — строки."""
    а = env.get("артефакты")
    if not isinstance(а, list) or not а or not isinstance(а[0], (dict, str)):
        return ""
    return str(а[0].get("id") or "") if isinstance(а[0], dict) else str(а[0])


def _оценка(r: dict, ctx: dict) -> tuple[list[dict], str]:
    """Оценка инициативы: числа — из конверта initiative_score, объяснения — из ответа навыка.
    Одна заявка — одна запись; переоценка — новая версия."""
    env = _конверт(r, ТУЛ_ОЦЕНКИ)[0]
    res = env.get("result") or {}
    if not isinstance(res.get("total_score"), (int, float)) or res["total_score"] <= 0:
        return [], "без расчёта"
    st = r.get("structured") if isinstance(r.get("structured"), dict) else {}
    заявка = _заявка(st, r.get("tool_calls"))
    if not заявка:
        return [], "нет intake_id"
    идея = st.get("идея") if isinstance(st.get("идея"), dict) else {}
    сказ = {str(о.get("код")): о for о in (st.get("оценки") or []) if isinstance(о, dict)}
    критерии = {k: v for k, v in (res.get("criteria") or {}).items() if isinstance(v, (int, float))} \
        if isinstance(res.get("criteria"), dict) else {}
    now = time.time()
    вердикт = _вердикт(res)
    rec = {
        "id": f"asm-{заявка}",
        "intake_id": заявка,
        "инициатива": str(идея.get("название") or res.get("name") or ""),
        "кратко": str(идея.get("кратко") or ""),
        "источник": str(идея.get("источник") or _НЕТ),
        "автор": str(идея.get("автор") or _НЕТ),
        "оценки": [{"критерий": сказ.get(k, {}).get("критерий") or k, "код": k, "балл": v,
                    **{п: сказ[k][п] for п in ("обоснование", "основание", "пробел_данных") if п in сказ.get(k, {})}}
                   for k, v in критерии.items()],
        "критерии": критерии,          # код → балл: девять полей criteria_<код> для prioritize
        "сумма": res["total_score"],
        "конверт": {"тул": ТУЛ_ОЦЕНКИ, "model_version": str(env.get("model_version") or ""),
                    "priority": res.get("priority"),
                    "квадрант": (res.get("matrix") if isinstance(res.get("matrix"), dict) else {}).get("quad"),
                    "ice": res.get("ice"), "rice": res.get("rice"),
                    "слабые": res.get("weak") if isinstance(res.get("weak"), list) else [],
                    "флаги": [str(f.get("code") if isinstance(f, dict) else f) for f in (res.get("flags") or [])],
                    "interpretation": res.get("interpretation")},
        "вердикт": вердикт,
        "обоснование_вердикта": str(st.get("обоснование_вердикта") or ""),
        "слабые_критерии": [x for x in (st.get("слабые_критерии") or []) if isinstance(x, dict)],
        "ключевые_критерии_провалены": [x for x in (st.get("ключевые_критерии_провалены") or []) if isinstance(x, str)],
        "условия": [f"{x.get('критерий')}: {x.get('что_сделать')} (кому: {x.get('кому_передать')})"
                    for x in (st.get("слабые_критерии") or []) if isinstance(x, dict) and x.get("что_сделать")],
        "недостающие_данные": [x for x in (st.get("недостающие_данные") or []) if isinstance(x, str)],
        "допущения": [x for x in (st.get("допущения") or []) if isinstance(x, str)],
        "итог": str(st.get("итог") or ""),
        "artifact_id": _артефакт(env),
        "ранг": 0,                     # место в портфеле ставит idea-selector
        "model_version": str(env.get("model_version") or ""),
        "ttl_sec": 0,
        "provenance": _провенанс("idea-scorer", ТУЛ_ОЦЕНКИ, ctx, now),
    }
    if st.get("вердикт") and st["вердикт"] != вердикт:
        rec["вердикт_модели"] = st["вердикт"]     # разошёлся с правилом — рядом, решает конверт
    return [rec], "оценка"


def _сумма(запись: dict) -> int:
    """Сумма девяти оценок поданной на вход инициативы: поля criteria_<код> или объект criteria."""
    к = запись.get("criteria") if isinstance(запись.get("criteria"), dict) else \
        {k[9:]: v for k, v in запись.items() if str(k).startswith("criteria_")}
    с = 0
    for k in КОДЫ:
        try:
            с += int(к.get(k) or 0)
        except (TypeError, ValueError):
            pass
    return с


def _та_же(поданы: list, строка: dict) -> dict | None:
    """Строка ранжирования → поданная на вход инициатива: конверт не возвращает id, сводим по
    названию (калькулятор подставляет id, когда названия нет); однофамильцы — по сумме баллов."""
    имя = str(строка.get("name") or "")
    по_имени = [i for i in поданы if str(i.get("name") or i.get("id") or "") == имя]
    if len(по_имени) == 1:
        return по_имени[0]
    по_сумме = [i for i in по_имени if _сумма(i) == строка.get("total_score")]
    return по_сумме[0] if len(по_сумме) == 1 else None


def _ранги(r: dict, ctx: dict) -> tuple[list[dict], str]:
    """Место в портфеле: новая версия каждой ранжированной оценки — с рангом, ICE и квадрантом
    из конверта prioritize. Оценки в сущности нет — ранг прицепить не к чему."""
    env, args = _конверт(r, ТУЛ_РАНГОВ)
    res = env.get("result") or {}
    ранжировано = res.get("ranked") if isinstance(res.get("ranked"), list) else []
    поданы = [i for i in (args.get("initiatives") or []) if isinstance(i, dict) and i.get("id")]
    if not ранжировано or not поданы:
        return [], "без расчёта"
    текущие = {str(x.get("id")): x for x in dr.query("pm_assessment", limit=1000)}
    now = time.time()
    recs, без_записи = [], []
    for м in ранжировано:
        поданная = _та_же(поданы, м)
        старая = текущие.get(str(поданная["id"])) if поданная else None
        if not старая:
            без_записи.append(str(м.get("name") or ""))
            continue
        recs.append({**старая, "ранг": м.get("rank"), "ice": м.get("ice"), "rice": м.get("rice"),
                     "квадрант": м.get("quad"),
                     "портфель": {"идей": len(ранжировано),
                                  "быстрые_победы": res.get("quick_wins") if isinstance(res.get("quick_wins"), list) else [],
                                  "метод": str(res.get("method") or ""), "artifact_id": _артефакт(env),
                                  "прогон": ctx.get("trace_id") or "", "дата": _дата(now)},
                     "ttl_sec": старая.get("ttl_sec", 0),
                     "provenance": _провенанс("idea-selector", ТУЛ_РАНГОВ, ctx, now)})
    заметка = f"ранжировано {len(recs)}"
    if без_записи:
        заметка += f"; без записи: {', '.join(без_записи)}"
    return recs, заметка


# ── Исследователь: досье возможности (pm_opportunity) ────────────────────────────────────────
# Четыре навыка цепочки (docs/PRODUCT_FAMILY_ARCHITECTURE.md §5, роль product-discovery) не пишут
# в Data Plane: код прогона складывает их разделы в ОДНО досье заявки — новая версия после каждой
# волны, следующий навык и Оценщик читают накопленное. Ключ раздела = ключу схемы навыка, кроме
# одноимённых «итог»/«вывод»/«допущения» — тем суффикс навыка, чтобы волны не затирали друг друга.
ДОСЬЕ = "pm_opportunity"
_РАЗДЕЛЫ = {                    # навык → (суффикс, ключи схемы навыка, ключи-псевдонимы подсказки схемы)
    "researcher": ("исследования", ("запрос", "находки", "конкуренты", "датасеты", "технологии", "регуляторика",
                                    "пробелы", "маскирование_пдн", "выводы", "итог"),
                   {"находки": "доказательства"}),
    "market-research": ("рынка", ("гипотеза", "границы_рынка", "размер_рынка", "множители_расчёта",
                                  "конкурентная_матрица", "силы_портера", "тренды", "jtbd", "источники",
                                  "допущения", "вывод", "итог"), {}),
    "jtbd-formulator": ("jtbd", ("исходная_хотелка", "icp", "jtbd", "отброшенные_формулировки", "самопроверка",
                                 "следствия_для_ml_задачи", "открытые_вопросы", "допущения", "итог"), {}),
    "icp-interviewer": ("интервью", ("образ_icp", "гипотеза_ценности", "диалог", "проверочные_вопросы", "красные_флаги",
                                     "возражения", "вердикт", "что_менять", "допущения", "открытые_вопросы", "итог"), {}),
}
_СВОИ_ИМЕНА = {"выводы", "вывод", "итог", "допущения", "источники", "открытые_вопросы"}   # «итог_рынка» и т. п.


def _досье(заявка: str) -> dict:
    """Текущая версия досье заявки (последняя запись с этим id) — на неё накладываем раздел."""
    return next((x for x in dr.query(ДОСЬЕ, limit=1000) if str(x.get("id")) == f"opp-{заявка}"), {})


def _заявка_прогона(ctx: dict) -> str:
    """Заявка, с которой прогон уже работал: досье с тем же прогоном в провенансе. Рынок, JTBD и
    интервью заявку не читают — вход им идёт от предыдущих волн, id несёт запись исследователя."""
    прогон = str(ctx.get("trace_id") or "")
    if not прогон:
        return ""
    for x in dr.query(ДОСЬЕ, limit=1000):
        if str((x.get("provenance") or {}).get("run") or "") == прогон and str(x.get("intake_id") or "").strip():
            return str(x["intake_id"]).strip()
    return ""


def _раздел(навык: str, r: dict, ctx: dict) -> tuple[list[dict], str]:
    суффикс, ключи, псевдонимы = _РАЗДЕЛЫ[навык]
    st = r.get("structured") if isinstance(r.get("structured"), dict) else {}
    if not any(st.get(k) for k in ключи):
        return [], "пустой ответ навыка"
    заявка = _заявка(st, r.get("tool_calls")) or _заявка_прогона(ctx)
    if not заявка:
        return [], "нет intake_id"
    now = time.time()
    старая = _досье(заявка)
    поля = {}
    for k in ключи:
        if not st.get(k):
            continue
        поля[f"{k}_{суффикс}" if k in _СВОИ_ИМЕНА else k] = st[k]
    for k, имя in псевдонимы.items():        # подсказка схемы сущности: «доказательства» = находки
        if st.get(k):
            поля[имя] = st[k]
    тулы = sorted({str(c.get("tool")) for c in (r.get("tool_calls") or []) if isinstance(c, dict) and c.get("tool")})
    rec = {**старая, "id": f"opp-{заявка}", "intake_id": заявка, **поля,
           "шаги": [*(старая.get("шаги") or []), {"навык": навык, "дата": _дата(now)}],
           "ttl_sec": 0,
           "provenance": {"fetched_at": now, "recipe": f"skill:{навык}", "source": f"skill:{навык}",
                          "tool": ", ".join(тулы), "skill": навык, "actor": ctx.get("actor") or "",
                          "run": ctx.get("trace_id") or ""}}
    return [rec], f"досье: {', '.join(поля)}"


# ── Экономист: три сценария экономики (pm_scenario) ────────────────────────────────────────────
# Калькулятор сам строит три сценария чувствительности (рост × маржа × отток) и отдаёт их одним
# конвертом: запись — по одной на сценарий; общие метрики базы и записка навыка — в каждой, чтобы
# читатель любого сценария видел вердикт, размах и условие остановки.
_ВИДЫ = (("пессимист", "пессимист"), ("база", "базовый"), ("оптимист", "оптимист"))
_МОДИФИКАТОРЫ = ("revenue_growth", "gross_margin", "churn_rate")
_TCO = "не считалось"        # TCO считает infra_plan (Планировщик инфраструктуры) — в юнит-экономике его нет


def _вид(имя, номер: int) -> str:
    """Имя сценария калькулятора («Пессимист.», «Базовый», «Оптимист.») → вид записи; незнакомое — по порядку."""
    низ = str(имя or "").strip().lower().rstrip(".")
    return next((вид for вид, основа in _ВИДЫ if низ.startswith(основа)), f"сценарий{номер + 1}")


def _вердикт_экономики(res: dict) -> str:
    """Правило записки над конвертом — то же, что в тексте навыка; так код проверяет ответ модели.
    NPV базы < 0 → «не окупается»; иначе NPV пессимиста < 0 → «на грани»; иначе «окупается».
    Виды не распознаны — базой считается средний по NPV, пессимистом — худший."""
    npv = [(_вид(s.get("name"), i), s.get("npv")) for i, s in enumerate(res.get("scenarios") or []) if isinstance(s, dict)]
    числа = sorted(v for _, v in npv if isinstance(v, (int, float)))
    if not числа:
        return "недостаточно данных"
    база = next((v for вид, v in npv if вид == "база" and isinstance(v, (int, float))), числа[len(числа) // 2])
    if база < 0:
        return "не окупается"
    return "на грани" if числа[0] < 0 else "окупается"


def _деталь(env: dict) -> dict:
    """Полный расчёт из артефакта (тул вызван с `detail: true`): P&L и допущения каждого сценария.
    Артефакта нет (навык не попросил) или не читается — {}: записи собираются из конверта."""
    ид = _артефакт(env)
    if not ид:
        return {}
    try:
        from . import artifacts
        b64 = (artifacts.получить(ид) or {}).get("b64")
        дет = json.loads(base64.b64decode(b64)) if b64 else None
    except Exception:  # noqa: BLE001 — обогащение записи, не условие: без него запись всё равно честная
        return {}
    return дет if isinstance(дет, dict) else {}


def _экономика(r: dict, ctx: dict) -> tuple[list[dict], str]:
    """Три сценария экономики: числа — из конверта unit_economics (по одному из result.scenarios),
    объяснения — из ответа навыка. Одна заявка — три записи; пересчёт — новые версии тех же записей."""
    env, args = _конверт(r, ТУЛ_ЭКОНОМИКИ)
    res = env.get("result") if isinstance(env.get("result"), dict) else {}
    сценарии = [s for s in (res.get("scenarios") or []) if isinstance(s, dict)]
    if not any(isinstance(s.get("npv"), (int, float)) for s in сценарии):
        return [], "без расчёта"
    st = r.get("structured") if isinstance(r.get("structured"), dict) else {}
    заявка = _заявка(st, r.get("tool_calls"))
    if not заявка:
        return [], "нет intake_id"
    деталь = _деталь(env)
    полные = {str(d.get("name") or ""): d for d in (деталь.get("scenarios") or []) if isinstance(d, dict)}
    оценка = dr.get("pm_assessment", f"asm-{заявка}") or {}
    now = time.time()
    вердикт = _вердикт_экономики(res)
    ref = env.get("ref") if isinstance(env.get("ref"), dict) else {}
    курсы = ref.get("ref_fx_rate") if isinstance(ref.get("ref_fx_rate"), dict) else {}
    размах = {}
    for k in ("npv", "irr"):
        числа = [s[k] for s in сценарии if isinstance(s.get(k), (int, float))]
        if числа:
            размах[k] = [min(числа), max(числа)]

    def строки(k: str) -> list:
        return [x for x in (st.get(k) or []) if isinstance(x, (str, dict))]

    recs = []
    for i, s in enumerate(сценарии):
        вид = _вид(s.get("name"), i)
        полный = полные.get(str(s.get("name") or "")) or {}
        recs.append({
            "id": f"scn-{заявка}-{вид}", "intake_id": заявка,
            "инициатива": str(оценка.get("инициатива") or (args.get("row") or {}).get("initiative_name") or ""),
            "имя": str(s.get("name") or ""), "вид": вид,
            "модель": str(res.get("model") or ""), "валюта": str(res.get("currency") or ""),
            "npv": s.get("npv"), "npv_uncapped": s.get("npv_uncapped"), "irr": s.get("irr"),
            # чем сценарий отличается от базы — только в полном расчёте (рост, маржа, отток)
            "допущения_сценария": {k: полный.get(k) for k in _МОДИФИКАТОРЫ} if полный else {},
            "p&l": полный.get("pl") if полный else (res.get("pl") if вид == "база" else []),
            "база": {"payback_years": res.get("payback_years"), "dpp_years": res.get("dpp_years"),
                     "breakeven_month": res.get("breakeven_month"),
                     "unit": res.get("unit") if isinstance(res.get("unit"), dict) else {},
                     "bench_share": res.get("bench_share"), "interpretation": res.get("interpretation")},
            "sensitivity": размах,           # размах по трём сценариям — считает код
            "assumptions_used": [x for x in (env.get("assumptions_used") or []) if isinstance(x, str)],
            "warnings": [x for x in (env.get("warnings") or []) if isinstance(x, str)],
            "tco": _TCO,
            "вердикт": вердикт,
            "красные_флаги": строки("красные_флаги"), "скрытые_косты": строки("скрытые_косты"),
            "ломающее_допущение": st.get("ломающее_допущение") if isinstance(st.get("ломающее_допущение"), dict) else {},
            "условие_остановки": str(st.get("условие_остановки") or ""),
            "источники": строки("источники"), "итог": str(st.get("итог") or ""),
            "artifact_id": _артефакт(env),
            "model_version": str(env.get("model_version") or ""),
            "ref_synced_at": str(курсы.get("synced_at") or _НЕТ),
            "ttl_sec": 0,
            "provenance": _провенанс("unit-economics-checker", ТУЛ_ЭКОНОМИКИ, ctx, now)})
        if st.get("вердикт") and st["вердикт"] != вердикт:
            recs[-1]["вердикт_модели"] = st["вердикт"]     # разошёлся с правилом — рядом, решает конверт
    заметка = "сценарии: " + ", ".join(x["вид"] for x in recs)
    if деталь:
        заметка += " (полный расчёт)"
    return recs, заметка


def _инфраструктура(r: dict, ctx: dict) -> tuple[list[dict], str]:
    """Стоимость берём только из расчёта, а не из пересказа планировщика."""
    tool = "mcp:mira-calc:infra_plan"
    env, args = _конверт(r, tool)
    res = env.get("result") or {}
    if res.get("deployment_type") not in ("cloud", "on-premise") or res.get("currency") != "USD":
        return [], "нет режима размещения или валюты расчёта"
    for key in ("capex", "monthly_opex", "tco_5year"):
        v = res.get(key)
        if type(v) not in (int, float) or not math.isfinite(v) or v < 0:
            return [], "нет полного расчёта: " + key
    st = r.get("structured") if isinstance(r.get("structured"), dict) else {}
    intake = _заявка(st, r.get("tool_calls"))
    if not intake:
        return [], "нет intake_id"
    model = args.get("model") or {}
    rec = {k: res[k] for k in ("deployment_type", "currency", "gpu_type", "gpu_count", "capex",
           "monthly_opex", "annual_opex", "tco_5year", "cost_per_inference", "opex_breakdown",
           "stack_lines", "memory", "alternative", "api_alternative") if k in res}
    rec.update({"id": "inf-" + intake, "intake_id": intake,
                "модель": model.get("name", "") if isinstance(model, dict) else str(model),
                "sla": st.get("sla"), "инициатива": st.get("инициатива", ""),
                "assumptions_used": env.get("assumptions_used") or [], "warnings": env.get("warnings") or [],
                "ref": env.get("ref") or {}, "model_version": env.get("model_version", ""),
                "artifact_id": _артефакт(env), "ttl_sec": 0,
                "provenance": _провенанс("infra-planner", tool, ctx, time.time())})
    return [rec], "план инфраструктуры"


РЕЕСТР = {                      # навык → (сущность, собрать записи из результата навыка)
    "infra-planner": ("pm_infra_plan", _инфраструктура),
    "idea-scorer": ("pm_assessment", _оценка),
    "idea-selector": ("pm_assessment", _ранги),
    "unit-economics-checker": ("pm_scenario", _экономика),
    **{навык: (ДОСЬЕ, partial(_раздел, навык)) for навык in _РАЗДЕЛЫ},
}


def _разрешено(contract: dict | None, entity: str) -> bool:
    """Контракт агента просит запись в сущность — только тогда и пишем (fail-closed).
    Прогон получает запись стора контрактов (`contract_store.get`: сам контракт — под «bundle»),
    а не контракт пакета: читая верхний уровень, чек был пуст и пропуск не был виден (прогон a08146)."""
    c = contract or {}
    модули = (((c.get("bundle") or c).get("capability_request")) or {}).get("modules") or []
    return any(isinstance(m, dict) and m.get("access") == "write"
               and str(m.get("id") or "").split("·")[-1].strip() == entity for m in модули)


def _записать(r: dict, ctx: dict) -> dict:
    entity, собрать = РЕЕСТР[str(r.get("skill") or "")]
    recs, заметка = собрать(r, ctx)
    if recs:
        dr.append(entity, recs)
    чек = {"skill": r.get("skill"), "entity": entity, "ids": [str(x["id"]) for x in recs], "заметка": заметка}
    if len(recs) == 1 and r.get("skill") == "idea-scorer":
        чек["вердикт"] = recs[0]["вердикт"]
    elif len(recs) == 1 and r.get("skill") == "infra-planner":
        чек["расчёт"] = {k: recs[0][k] for k in ("capex", "monthly_opex", "deployment_type", "currency", "tco_5year")}
    return чек


async def sink(results, *, contract: dict | None, actor: str = "", trace_id: str = "") -> list[dict]:
    """Выходы волны навыков → записи Data Plane. Не поднимает исключений: запись — подспорье
    следующего навыка, а не условие прогона. Возвращает чеки (что записано / почему пропущено)."""
    чеки: list[dict] = []
    for r in results or []:
        навык = str(r.get("skill") or "") if isinstance(r, dict) else ""
        if навык not in РЕЕСТР:
            continue
        entity = РЕЕСТР[навык][0]
        if not _разрешено(contract, entity):      # пропуск — тоже чек: тихий пропуск прогон 20.12 не выдал
            чеки.append({"skill": навык, "entity": entity, "ids": [], "заметка": "контракт не просит запись"})
            continue
        try:
            чеки.append(await asyncio.to_thread(_записать, r, {"actor": actor, "trace_id": trace_id}))
        except Exception as ex:  # noqa: BLE001
            чеки.append({"skill": навык, "entity": entity, "ошибка": f"{type(ex).__name__}: {ex}"})
    return чеки

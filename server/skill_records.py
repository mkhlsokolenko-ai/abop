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
"""
from __future__ import annotations

import asyncio
import time
from functools import partial
from datetime import datetime, timezone

from . import dataplane_records as dr

ТУЛ_ОЦЕНКИ = "mcp:mira-calc:initiative_score"
ТУЛ_РАНГОВ = "mcp:mira-calc:prioritize"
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


def _заявка(st: dict, вызовы) -> str:
    """id заявки: факт из вызова чтения важнее слова модели; прочитано несколько — верим модели."""
    прочитано: list[str] = []
    for c in вызовы or []:
        a = c.get("args") if isinstance(c, dict) and isinstance(c.get("args"), dict) else {}
        if not isinstance(c, dict) or c.get("tool") not in ("data_query", "data_get") or a.get("entity") != "pm_intake":
            continue
        ф = a.get("filter") if isinstance(a.get("filter"), dict) else {}
        i = str(a.get("id") or ф.get("id") or "").strip()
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
    а = env.get("артефакты")
    return str(а[0]) if isinstance(а, list) and а else ""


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


РЕЕСТР = {                      # навык → (сущность, собрать записи из результата навыка)
    "idea-scorer": ("pm_assessment", _оценка),
    "idea-selector": ("pm_assessment", _ранги),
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
    return {"skill": r.get("skill"), "entity": entity, "ids": [str(x["id"]) for x in recs], "заметка": заметка}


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

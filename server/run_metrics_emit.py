"""Обратная петля результата (SDD §4-bis): сборка `abop.run_metrics/1.0` из факта прогонов.

Эмиттер, зеркальный ingress.py: там ABOP принимает бандл LUDA, здесь — отдаёт агрегат факта.
Ключи `actuals` берутся ТОЛЬКО из BaselineMeasurement.metrics (инвариант сопоставимости §4-bis.1);
что движок не умеет считать честно — не заполняется (в LUDA строка останется «в факте не измерено»,
незнание — результат). Egress-инвариант §4-bis.4: наружу едут агрегаты и run_ids, не сырьё прогонов.

HTTP-ручки нет (routes.json занят соседней сессией): вызов из кода/тестов; транспорт — push
в `{luda}/api/run-metrics/ingest` тем же бандлом. BaselineRef.baseline_version = methodology_version
бандла (версия снимка метрик в BaselineMeasurement).

Единицы (развилка §9.1, закрыта 12.12): у каждой метрики факта — явный `unit` (поле
`units` бандла); time_to_close канонически в ЧАСАХ (секунды давали ложно-точную дельту
к базлайнам в днях — «улучшение в 40 000 раз»); LUDA-compare прячет delta при
несовпадении unit. Старые бандлы без `units` читаются как раньше.
"""
from __future__ import annotations

import datetime as _dt

SCHEMA = "abop.run_metrics/1.0"

# Консенсус-имена метрик спеки §4-bis.1 → деривация по сводкам прогонов (list_runs).
# Ключи вне таблицы ABOP честно не измеряет — LUDA пометит их «в факте не измерено».
_DERIVATIONS = {
    # сводка хранит seconds; wire — часы: общий знаменатель с базлайнами пакетов (дни)
    "time_to_close": lambda rs: _avg([_hours(r.get("seconds")) for r in rs]),
    "cost_per_run": lambda rs: _avg([_rub(r) for r in rs]),
    # FTR = вердикт ок без ручного восстановления (метрика пилота из фокус-плана 11.12)
    "first_time_right": lambda rs: (len([r for r in rs if r.get("verdict_ok") and not r.get("hitl_count")]) / len(rs)) if rs else None,
    "manual_intervention_rate": lambda rs: (len([r for r in rs if r.get("hitl_count")]) / len(rs)) if rs else None,
}

# Единица каждой метрики в wire: compare LUDA матчит по имени + unit; несовпадение →
# delta скрыта с причиной, а не «улучшили в 40 000 раз» (дни базлайна vs секунды факта).
UNITS = {
    "time_to_close": "hours",
    "cost_per_run": "rub",
    "first_time_right": "ratio",
    "manual_intervention_rate": "ratio",
}


def _hours(seconds) -> float | None:
    return seconds / 3600 if isinstance(seconds, (int, float)) else None


def _avg(values: list) -> float | None:
    xs = [v for v in values if isinstance(v, (int, float))]
    return round(sum(xs) / len(xs), 4) if xs else None


def _rub(run: dict) -> float | None:
    v = (run.get("cost") or {}).get("rub")
    return float(v) if isinstance(v, (int, float)) else None


def _in_window(run: dict, since: str, until: str) -> bool:
    день = str(run.get("created_at") or "")[:10]
    return bool(день) and since <= день <= until


def build(contract: dict, runs: list[dict], window: dict[str, str],
          deployment_id: str | None = None) -> dict | None:
    """Чистая сборка бандла RunMetrics из контракта и сводок прогонов.

    `runs` — сводки list_runs уже своей семьи/окна либо сырой список: фильтр по family/окну
    делается здесь же, чтобы политика отбора жила в одном месте и тестировалась без БД.
    Возвращает None, если контракт без baseline — публиковать нечего (не с чем сравнивать).
    """
    baseline = ((contract.get("bundle") or {}).get("baseline_measurement")) or {}
    if not baseline.get("metrics"):
        return None
    audit_id = contract.get("audit_id") or baseline.get("audit_id") or ""
    family = (contract.get("intake") or {}).get("family")
    win = {"from": str(window.get("from", "")), "to": str(window.get("to", ""))}

    окна = [r for r in runs
            if (family is None or r.get("family") == family)
            and (not win["from"] and not win["to"] or _in_window(r, win["from"], win["to"]))]

    actuals: dict[str, float] = {}
    for name in baseline["metrics"]:
        fn = _DERIVATIONS.get(name)
        if fn is not None:
            v = fn(окна)
            if v is not None:
                actuals[name] = v  # ключи вне baseline не добавляем вовсе (сопоставимость)

    units = {name: UNITS[name] for name in actuals if name in UNITS}

    hitl = sum(int(r.get("hitl_count") or 0) for r in окна)
    autonomy = [r.get("autonomy_used") for r in окна if r.get("autonomy_used")]
    return {
        "schema": SCHEMA,
        "deployment_id": deployment_id or f"dep-{audit_id[:12]}",
        "baseline_ref": {
            "audit_id": audit_id,
            "baseline_version": str(baseline.get("methodology_version") or ""),
        },
        "window": win,
        "actuals": actuals,
        "units": units,   # §4-bis.1: единица каждой метрики факта (12.12, развилка §9.1)
        "provenance": {
            "run_ids": [r.get("id") for r in окна if r.get("id")],
            "n_runs": len(окна),
            "cost_journal_ref": f"runs:{audit_id}/{win['from']}..{win['to']}" if win["from"] else f"runs:{audit_id}",
        },
        "governance": {
            "autonomy_used": max(autonomy) if autonomy else None,  # максимум фактически использованного
            "hitl_count": hitl,
            "envelope_violations": None,  # в сводке прогонов нет — не выдумываем (§5)
        },
        "emitted_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
    }


async def emit(audit_id: str, window: dict[str, str], deployment_id: str | None = None,
               limit: int = 1000) -> dict | None:
    """Собрать бандл из хранилищ: контракт + свежие сводки прогонов (без ручки — вызов из кода)."""
    from . import contract_store, run_store

    contract = await contract_store.get(audit_id)
    if contract is None:
        return None
    runs = await run_store.list_runs(limit=limit)
    return build(contract, runs, window, deployment_id)

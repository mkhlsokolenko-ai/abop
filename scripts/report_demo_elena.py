# -*- coding: utf-8 -*-
"""Отчёт демо-прогона «ООО Трейд-Плюс» ПО ФОРМЕ ПЛАТФОРМЫ: настоящий агентный прогон
(журнал, run_id, находки в реестре) + бланк reports/audit1c.html + PDF-рендерер платформы.

Запуск ВНУТРИ контейнера (docker exec -i abop-webapi python - < scripts/report_demo_elena.py).
Навыки графа — только детерминированные (extract → graph-build → checks): находки считает код,
модель в расчёте не участвует (метод-строка бланка говорит об этом сама).
"""
from __future__ import annotations

import asyncio
import os
import sys

try:
    if str(__file__) == "<stdin>":       # docker exec -i ... python - < скрипт: раскладка /app
        _кор = "/app"
    else:
        _кор = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
except NameError:
    _кор = "/app"
for _п in (_кор, os.path.join(_кор, "cli")):
    if os.path.isdir(_п) and _п not in sys.path:
        sys.path.insert(0, _п)

АУДИТ = "audit1c-holding-2026"
АКТОР = "сид демо demo-elena"


async def _демо_агент() -> dict:
    """Демо-версия живого «Аудитор 1С»: тот же audit_id, граф без LLM-навыков и без доставки.
    OUT-узел run:false — отчёт лежит в журнале прогона, наружу ничего не уходит."""
    from server import agent_store
    # id у save() = f"{audit_id}.v{version}" — ищем по нему, а не по выдуманному суффиксу.
    агент = await agent_store.get(АУДИТ + ".v99")
    if агент:
        # Аудит данных 1С — работа семьи finance (ADR-085). Если v99 создали раньше без семьи
        # (репетиция 01.12: прогоны и находки агента невидимы расчётчику по ABAC, отчёт — 403),
        # чиним на месте БЕЗ новой версии: id уже вшит в существующие прогоны и находки.
        if not агент.get("family") or агент.get("role") != "auditor-1c":
            агент = await agent_store.set_family(агент["id"], "finance", role="auditor-1c") or агент
        return агент
    граф = {
        "edges": [{"to": "audit1c-graph-build", "from": "audit1c-extract"},
                  {"to": "audit1c-checks", "from": "audit1c-graph-build"},
                  {"to": "out", "from": "audit1c-checks"}],
        "nodes": [{"id": "audit1c-extract", "kind": "skill", "skill": "audit1c-extract",
                   "autonomy": "A1", "hitl": False},
                  {"id": "audit1c-graph-build", "kind": "skill", "skill": "audit1c-graph-build",
                   "autonomy": "A1", "hitl": False},
                  {"id": "audit1c-checks", "kind": "skill", "skill": "audit1c-checks",
                   "autonomy": "A1", "hitl": False},
                  {"id": "out", "kind": "out", "title": "Отчёт (PDF) — скачать из журнала",
                   "out": {"run": False, "format": "pdf"}}],
    }
    return await agent_store.save(name="Аудитор 1С · Трейд-Плюс (демо)", audit_id=АУДИТ,
                                  version=99, graph=граф, autonomy_max="A1", created_by=АКТОР,
                                  family="finance", role="auditor-1c", source="contract")


async def main() -> int:
    from server import dataplane_records as dr, rules_store, report_store, report_context, run_exec
    dr.init()
    from cli import ape
    ape.set_record_store(dr)
    await rules_store.refresh()
    ape.set_rule_store(rules_store.ЭФФЕКТИВНЫЕ)

    агент = await _демо_агент()
    контракт = {"intake": {"autonomy_ceiling": "A2"}, "bundle": {}}
    прогон = await run_exec.execute_agent_run(
        агент, контракт, АКТОР,
        data_scope={"клиент": "demo-elena"},   # предмет работы: карточка клиента из реестра
        use_cache=False, user_context="Демо-прогон по ТЗ (кейсы Елены), октябрь 2026")
    saved, результат = прогон["saved"], прогон["result"]
    находки = результат.get("findings") or []
    print("run_id=%s · находок %d · агент %s" % (saved.get("id"), len(находки), агент.get("name")))
    for н in находки:
        print("  %s · кл. %s · %s" % (н.get("id"), н.get("класс"), (н.get("проверка") or "")[:60]))

    # Отчёт — ровно так же, как это делает GET /api/runs/{id}/report (routes/runs.py:1043-1055)
    бланк = await run_exec._template_for_run(saved)
    if not бланк:
        print("✗ бланк не выбран")
        return 1
    print("бланк: %s (%s)" % (бланк.get("id"), бланк.get("name")))
    контекст = await asyncio.to_thread(report_context._report_context, агент, saved)
    контекст.update(await report_context._labels_ctx(saved))
    html = report_store.render(бланк, контекст)
    печать = ape._t_pdf_render({"html": html, "name": "demo_elena_%s" % saved.get("id")})
    print(печать)
    if "PDF готов" not in str(печать):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

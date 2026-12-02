# -*- coding: utf-8 -*-
"""Разовый агент «Сверка двух актов» (по вложениям чата) → draft в семье finance.

Логика владельца 02.12.2026: человек прикладывает два акта сверки в чат и говорит «проведи
сверку» — исполнитель работает ПО ФАЙЛАМ (сайдкар кладёт их в контекст прогона блоком
«ПРИЛОЖЕННЫЕ ДОКУМЕНТЫ»), а не по данным 1С выбранного клиента: вопрос «Чьи данные считаем?»
этому пути не нужен. Ответ — в чат (канал chat, локальный: без egress-проверок), прогон разовый.

audit_id СОБСТВЕННЫЙ («sverka-acts-2026»): НЕ finance-sverka-2026 — там стоит Сверщик
расхождений (диагностика 1С), пересев не должен его затирать.

Запуск ВНУТРИ контейнера:
    docker exec -i abop-webapi python - < scripts/seed_sverka_acts.py
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/cli")

АУДИТ = "sverka-acts-2026"
ИМЯ = "Сверка двух актов (по вложениям чата)"
СЕМЬЯ = "finance"

# один навык A1 (модель по контексту, без доступа к данным) → ответ в чат; никаких HITL —
# локальный канал, подтверждать нечего
ГРАФ = {
    "nodes": [
        {"id": "s1", "kind": "skill", "skill": "sverka-acts", "title": "Сверка двух актов",
         "autonomy": "A1", "hitl": False},
        {"id": "out", "kind": "out", "title": "Ответ в чат",
         "out": {"channel": "chat", "to": "", "format": "", "run": False, "hitl": False}},
    ],
    "edges": [{"from": "s1", "to": "out"}],
}


async def main() -> int:
    from server import agent_store, assembly
    from server.routes import agents as _agents
    import ape

    intake = {"autonomy_ceiling": "A2", "skills": ["sverka-acts"], "family": СЕМЬЯ}
    проверка = assembly.check_graph(ГРАФ, intake, ape.skill_safety,
                                    reads_data=await _agents._skills_reading_data())
    if проверка["errors"]:
        print("ОТКАЗ, агент не сеется: %s" % "; ".join(проверка["errors"]))
        return 1
    for w in проверка["warnings"]:
        print("  ○ %s" % w)

    сохранён = await agent_store.save_draft(
        name=ИМЯ, audit_id=АУДИТ, graph=ГРАФ,
        autonomy_max=проверка["autonomy_max"], created_by="сид 02.12",
        family=СЕМЬЯ, role=_agents._resolve_role(СЕМЬЯ, intake))
    print("агент «%s»: draft %s (версия %s) · семья %s · роль %s · автономия %s"
          % (ИМЯ, сохранён.get("id"), сохранён.get("version"), СЕМЬЯ,
             сохранён.get("role"), проверка["autonomy_max"]))
    print("подбор в чате увидит его после пересева словаря (lexicon) — при первом /match он "
          "строится сам, из карточки навыка sverka-acts")
    return 0


sys.exit(asyncio.run(main()))

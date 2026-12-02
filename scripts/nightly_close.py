# -*- coding: utf-8 -*-
"""Ночной фид непрерывного закрытия (крон): данные живых 1С-клиентов приходят в Data Plane
КАЖДЫЙ ДЕНЬ, а не только в момент прогона. Гоняет рецепты вида odata1c (дозапись + компакция —
инкрементальная дозагрузка с провенансом), окно периода раскрывается до сегодняшнего дня — но
только у рецептов, которые период вообще объявили: акты сверки живут без периода нарочно.

Сверки дальше гоняет планировщик агентов («сделать регулярной» из чата) или человек утром —
этот скрипт отвечает только за свежесть реестра. Снимок каждого фида — сущность close_feed:
сколько записей приехало по каждому рецепту и что не смогло и почему. Владелец цикла — 02.12,
«закрытие периода идёт постоянно в фоне, с лагом T+1 на человеческий фактор и HITL».

Крон (владелец):  30 5 * * * docker exec abop-webapi python /app/scripts/nightly_close.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/cli")


async def ночной_фид(сейчас: str | None = None) -> dict:
    """Прогнать живые 1С-рецепты и вернуть снимок фида. Один клиент не валит остальных."""
    from cli import ape
    дата = сейчас or datetime.now().strftime("%Y-%m-%d %H:%M")
    сегодня = дата[:10]
    итоги: list[dict] = []
    for имя in ape.data_recipes():
        источник = (ape.data_load_recipe(имя) or {}).get("source") or {}
        if источник.get("kind") != "odata1c":
            continue  # фид закрывает живые 1С-базы; файловые и веб-рецепты кормит свой хозяин
        # Окно периода — до сегодня, но только там, где период объявлен: у актов сверки его
        # нет нарочно (спор с контрагентом живёт дольше отчётного периода).
        параметры = {"период_по": сегодня} if "период_по" in источник else {}
        try:
            сущность, записей, отброшено, невалидно = ape.data_run(имя, параметры=параметры)
            итоги.append({"рецепт": имя, "сущность": сущность, "записей": записей,
                          "отброшено": отброшено, "невалидно": невалидно})
        except Exception as ex:  # noqa: BLE001 — ошибка одной базы не останавливает фид
            итоги.append({"рецепт": имя, "ошибка": f"{type(ex).__name__}: {str(ex)[:140]}"})
    живых = sum(1 for и in итоги if not и.get("ошибка"))
    return {"дата": дата, "рецепты": итоги,
            "счёт": {"рецептов": len(итоги), "живых": живых, "ошибок": len(итоги) - живых,
                     "записей": sum(int(и.get("записей") or 0) for и in итоги)}}


async def main() -> int:
    from server import dataplane_records as dr
    from server.routes.data import _attach_record_store
    _attach_record_store()
    dr.init()
    итог = await ночной_фид()
    dr.append("close_feed", [{
        "id": "feed-" + итог["дата"].replace(":", "-").replace(" ", "_"),
        "дата": итог["дата"], "счёт": json.dumps(итог["счёт"], ensure_ascii=False),
        "рецепты": json.dumps(итог["рецепты"], ensure_ascii=False),
        "provenance": {"recipe": "nightly-close"},
    }], recipe="nightly-close")
    print("фид закрытия:", json.dumps(итог["счёт"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    asyncio.run(main())

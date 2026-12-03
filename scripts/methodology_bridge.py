# -*- coding: utf-8 -*-
"""Мост методолог→супервайзер по расписанию (крон): гонит патруль, заявки «назначение»
становятся правками инструкций агентов (HITL kind=instruction), снимок моста пишется
в Data Plane (сущность methodology_bridge — последняя запись = свежий мост).

Крон (владелец):  30 6 * * * docker exec abop-webapi python /app/scripts/methodology_bridge.py
"""
import asyncio
import json
import sys
import time

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/cli")


async def main() -> int:
    from server import audit_store, dataplane_records as dr, methodology
    from server.routes.data import _attach_record_store
    _attach_record_store()
    dr.init()
    await methodology.методолог_агент("крон")
    итог = await methodology.мост(actor="крон")
    await audit_store.record("крон", "methodology.bridge", "мост", итог)
    дата = time.strftime("%Y-%m-%d %H:%M")
    dr.append("methodology_bridge", [{
        "id": "bridge-" + дата.replace(":", "-").replace(" ", "_"),
        "дата": дата,
        "создано": len(итог.get("создано", [])),
        "остановлено_guard": len(итог.get("остановлено_guard", [])),
        "пропущено": итог.get("пропущено", []),
        "патруль": json.dumps(итог.get("патруль", {}), ensure_ascii=False),
        "provenance": {"recipe": "methodology-bridge"},
    }], recipe="methodology-bridge")
    print("мост:", len(итог.get("создано", [])), "правок ·",
          json.dumps(итог.get("патруль", {}).get("счёт", {}), ensure_ascii=False))
    return 0


asyncio.run(main())

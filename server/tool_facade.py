# -*- coding: utf-8 -*-
"""Прогрессивная выдача тулов MCP-шлюзом (FR-10, ADR-095).

Проблема (Archestra): реестр систем растёт, длинные описания тулов съедают контекст
и провоцируют модель на неверный выбор — «структуры едут, не проза» требует
детерминированного подбора. Решение — фасад из ДВУХ тулов, которые видит модель:

  search_tools {запрос} → кандидаты из РАЗРЕШЕННОГО агенту подмножества (ABAC не
                          ослабляется), с идентификаторами и дайджестами
  run_tool {тул, args}  → вызов найденного; идёт через run_tool → guardrails →
                          action-гейт, как любой вызов

Поиск — лексический по титулам/описаниям реестра систем + описаниям встроенных
тулов: тот же матчер, что кормит оркестратора, без второй механики. Дайджесты
версий: состав разрешённого меняется — дайджест меняется, активные сессии не
рестартуют (модель просто находит новое при следующем поиске).
"""
from __future__ import annotations

import hashlib
import json
import re

from . import skill_tools


def _токены(текст: str) -> set[str]:
    стоп = {"в", "и", "с", "по", "для", "на", "из", "the", "a", "of", "to", "от", "что"}
    return {т for т in re.split(r"[^0-9A-Za-zА-Яа-яёЁ]+", str(текст or "").lower())
            if len(т) > 2 and т not in стоп}


async def разрешённые(семья: str = "") -> list[dict]:
    """Каталог для ЭТОГО агента: встроенные тулы + системы реестра в scope семьи
    (ABAC не ослабляется — поиск не должен показывать то, что run_tool отвергнет)."""
    from . import access, systems_store
    карточки = []
    # встроенные: короткие описания из реестра skill_tools
    for имя, оп in skill_tools.DESCRIPTIONS.items():
        карточки.append({"id": имя, "title": имя, "body": оп[:160], "kind": "builtin",
                         "version": "core"})
    try:
        системы = await systems_store.all()
    except Exception:  # noqa: BLE001 — реестра нет — встроенные остаются
        системы = []
    ключ = access.scope_key(family=семья or None)
    for с in системы:
        try:
            ок, _ = access.can_reach_system(ключ, с)
        except Exception:  # noqa: BLE001
            ок = True
        if ок:
            карточки.append({"id": "system:" + str(с.get("id") or ""),
                             "title": str(с.get("title") or с.get("id") or ""),
                             "body": str(с.get("note") or с.get("base_url") or "")[:160],
                             "kind": "system", "version": str(с.get("updated_at") or "")[:10]})
    # тулы отдела (реестр `тул`): тот же фильтр, что в подсказке — свои и общие. Иначе поиск
    # не показывал то, что run_tool разрешит, а модель не находила тулы своего отдела.
    from . import department_tools as _отд
    for т in _отд.тулы_для(семья or ""):
        карточки.append({"id": str(т.get("id") or ""), "title": str(т.get("название") or т.get("id") or ""),
                         "body": str(т.get("описание") or "")[:160], "kind": "dept",
                         "version": str(т.get("обновлён") or "")[:10] or "реестр"})
    return карточки


async def поиск(запрос: str, семья: str = "", предел: int = 8) -> dict:
    """Кандидаты под запрос. Сортировка по пересечению токенов (титул весит вдвое),
    полный список нигде не «утекает» — только найденное, с дайджестом версии набора."""
    карточки = await разрешённые(семья)
    дайджест = hashlib.sha1(
        json.dumps([к["id"] + к["version"] for к in карточки], ensure_ascii=False).encode()
    ).hexdigest()[:10]
    з = _токены(запрос)
    if not з:
        топ = карточки[:предел]
    else:
        очки = []
        for к in карточки:
            т = _токены(к["title"] + " " + к["title"])
            б = _токены(к["title"] + " " + к["body"])
            оч = 2 * len(т & з) + len(б & з)
            if оч:
                очки.append((оч, к))
        очки.sort(key=lambda п: -п[0])
        топ = [к for _, к in очки[:предел]]
    return {"кандидаты": [{"id": к["id"], "title": к["title"], "о_чём": к["body"][:100],
                           "kind": к["kind"]} for к in топ],
            "дайджест": дайджест,
            "как_вызвать": "run_tool {тул: id, args} — вызов пройдёт ваши права и guardrails"}


async def вызвать(тул: str, args: dict, *, навык: str, actor: str, trace_id: str = "",
                  safety: dict | None = None, семья: str = "") -> str:
    """run_tool фасада: builtin — напрямую; system:* — governed-команда через шину
    (publish_command_governed: ABAC + guardrails + action-гейт + HITL)."""
    имя = str(тул or "").strip()
    if имя.startswith("system:"):
        from . import skill_tools as st
        система = имя.split(":", 1)[1]
        тип = str((args or {}).get("type") or "command")
        полезная = (args or {}).get("payload") if isinstance((args or {}).get("payload"), dict) else args or {}
        return await st.publish_command_governed(
            навык, система, тип, полезная, actor=actor, trace_id=trace_id,
            safety=safety, family=семья)
    return await skill_tools.run_tool(навык, имя, args or {}, actor=actor,
                                      trace_id=trace_id, safety=safety, family=семья)

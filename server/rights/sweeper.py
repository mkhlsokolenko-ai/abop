# -*- coding: utf-8 -*-
"""Уборка срока (шаг 5 плана прав, §5): раз в час `store.expire_due()` — active с till < сегодня → expired,
аудит `expire`. На действие права уборщик не влияет: резолвер и так не читает просроченную строку с полуночи
(`resolver.py`) — здесь только порядок в таблице и журнал."""
from __future__ import annotations

import asyncio
import logging
from datetime import date

from . import notify, store

log = logging.getLogger("abop.rights.sweeper")


async def раз(*, today: date | None = None) -> int:
    """Один проход: сколько строк переведено в expired. Здесь же уведомления (§5): срок кончается
    через 7 дней и срок истёк — субъекту, раз на строку; аутбокс старше 30 дней убирается."""
    expired = await store.expire_due(today=today)
    if expired:
        log.info("rights.sweeper: срок истёк у %d строк", len(expired))
    try:
        note = await notify.sweep(today=today, expired_ids=expired)
        if note["expiring"] or note["expired"]:
            log.info("rights.sweeper: уведомлений записано %s", note)
        await store.notify_prune()
    except Exception:  # noqa: BLE001 — уведомление побочное: уборка срока уже сделана
        log.exception("rights.sweeper: уведомления срока не записаны")
    return len(expired)


async def loop(период: int = 3600, *, первая_пауза: float = 90) -> None:  # pragma: no cover — цикл фоновый
    """Часовой цикл; первый проход — через `первая_пауза` секунд после старта (не в момент загрузки)."""
    пауза = первая_пауза
    while True:
        await asyncio.sleep(пауза)
        пауза = период
        try:
            await раз()
        except Exception:  # noqa: BLE001 — уборка фоновая: ошибка в журнал, цикл живёт
            log.exception("rights.sweeper: уборка срока упала")

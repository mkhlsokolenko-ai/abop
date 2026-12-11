# -*- coding: utf-8 -*-
"""§5.10: персональные надбавки прав со сроком — «лично до 31.12».

Право в ABOP = уровень (require_level) + ABAC-области. Уровень живёт в Keycloak, и
раздача админа надбавкой «навсегда» была бы второй базой учёток. Надбавка здесь —
исключение с двумя ограничителями: **только повышение** (ниже роли не опускает,
ABAC-области не расширяет) и **только со сроком** (нет «вечной» выдачи; истёкшая
не применяется и чистится при следующей записи). Каждая выдача/отзыв — в журнал ИБ.

Хранение — ключ `accessGrants` в admin_config (app_config PG): записей единицы,
отдельная таблица не окупается. Чтение — на каждый запрос (deps.user), поэтому
кэш 30 секунд: человек не должен ждать полминуты после выдачи, но и SELECT на
каждый клик прод-воркеру не нужен. Запись сбрасывает кэш сразу."""
from __future__ import annotations

import datetime as _dt

from .deps import _LEVELS

_КЛЮЧ = "accessGrants"
_НЕЛЬЗЯ_НАДБАВКОЙ = {"admin"}          # админа назначает IdP, не надбавка экрана
_МАКС_ДНЕЙ = 366                       # год — потолок персональной выдачи
_КЭШ_TTL = 30.0

_кэш: dict = {"когда": 0.0, "данные": []}


async def _прочитать() -> list[dict]:
    """Все записи (и истёкшие): экрану важно показать, что было и протухло."""
    import time

    from . import admin_store

    сейчас = time.time()
    if сейчас - _кэш["когда"] < _КЭШ_TTL and _кэш["данные"] is not None:
        return _кэш["данные"]
    данные = list((await admin_store.all()).get(_КЛЮЧ) or [])
    _кэш.update(когда=сейчас, данные=данные)
    return данные


def _сбросить() -> None:
    _кэш.update(когда=0.0, данные=[])


def _истекла(запись: dict) -> bool:
    до = str(запись.get("until") or "")
    try:
        return _dt.date.fromisoformat(до) < _dt.date.today()
    except ValueError:
        return True                      # битый срок ведёт себя как истёкший: fail-closed


def активная(sub: str, записи: list[dict]) -> dict | None:
    """Надбавка, действующая на человека прямо сейчас (или None)."""
    return next((з for з in записи
                 if str(з.get("sub")) == str(sub) and not _истекла(з)), None)


async def применить(u: dict) -> dict:
    """Врезка deps.user: поднять уровень, если на человека действует надбавка.

    Меняет только `level` и добавляет `grant` (уровень, до, кто выдал): ABAC-области
    и арендатор остаются от роли — надбавка выдаёт полномочия, а не доступ к данным."""
    if not u:
        return u
    з = активная(u.get("sub"), await _прочитать())
    if not з:
        return u
    уровень = str(з.get("level") or "")
    текущий = str(u.get("level") or "analyst")
    if уровень in _LEVELS and _LEVELS.index(уровень) > _LEVELS.index(текущий):
        u = dict(u)
        u["level"] = уровень
        u["grant"] = {"level": уровень, "until": з.get("until"), "by": з.get("by")}
    return u


def _валидировать(body: dict) -> tuple[str, str, str]:
    sub = str(body.get("sub") or "").strip()
    уровень = str(body.get("level") or "").strip()
    до = str(body.get("until") or "").strip()
    if not sub:
        raise ValueError("надбавке нужен sub человека (Keycloak)")
    if уровень not in _LEVELS or уровень in _НЕЛЬЗЯ_НАДБАВКОЙ:
        можно = [l for l in _LEVELS if l not in _НЕЛЬЗЯ_НАДБАВКОЙ]
        raise ValueError("уровень надбавки — один из: " + ", ".join(можно))
    try:
        дата = _dt.date.fromisoformat(до)
    except ValueError:
        raise ValueError("срок — дата в формате YYYY-MM-DD; персональная выдача всегда со сроком")
    сегодня = _dt.date.today()
    if дата < сегодня:
        raise ValueError("срок уже прошёл — надбавку не выдают задним числом")
    if (дата - сегодня).days > _МАКС_ДНЕЙ:
        raise ValueError(f"надбавка — не навсегда: потолок {_МАКС_ДНЕЙ} дней")
    return sub, уровень, до


async def выдать(body: dict, кем: str) -> dict:
    """Выдать/продлить надбавку (запись на sub одна: новая затирает старую)."""
    from . import admin_store

    sub, уровень, до = _валидировать(body)
    записи = [з for з in (await _прочитать())
              if str(з.get("sub")) != sub and not _истекла(з)]   # чужие живые + чистка протухших
    запись = {"sub": sub, "login": str(body.get("login") or ""),
              "level": уровень, "until": до, "by": кем,
              "at": _dt.datetime.now().isoformat(timespec="seconds")}
    записи.append(запись)
    await admin_store.save(_КЛЮЧ, записи, editor=кем)
    _сбросить()
    return запись


async def отозвать(sub: str, кем: str) -> dict | None:
    """Снять надбавку. None — её и не было (отзыв пустоты не событие для журнала)."""
    from . import admin_store

    sub = str(sub or "").strip()
    все = await _прочитать()
    снятая = next((з for з in все if str(з.get("sub")) == sub), None)
    if снятая is None:
        return None
    await admin_store.save(_КЛЮЧ, [з for з in все
                                   if str(з.get("sub")) != sub and not _истекла(з)],
                           editor=кем)
    _сбросить()
    return снятая

# -*- coding: utf-8 -*-
"""Личные списки десктопа в PG (перенос из localStorage, 14.12).

Избранное прогонов, шаблоны поручений, булавки чатов, проекты, ярлыки и недавние
агенты, сохранённый фильтр реестра, переходы в системы — организация РАБОТЫ
человека, а не данные клиентов: личное ≠ для расчётов. Ключи — известный whitelist
`abop113.*` (ключи живого слоя wire113): произвольный мусор в таблицу не пишем.

Лестница хранений (слово владельца 14.12): localStorage → PG. Клиент шлёт запись
при каждом изменении (fire-and-forget), читает на старте; сервер сильнее локальной
копии, а пустой сервер миграционно принимает локальную один раз. Без PG — память
процесса (стенд/CI), честная деградация как у остальных сторов.
"""
from __future__ import annotations

import json

# Ключи живого слоя wire113 (grep lsSave13): расширение списка — правка здесь.
КЛЮЧИ: set[str] = {
    "abop113.stars",     # run_id → в избранном
    "abop113.tpl",       # шаблоны поручений [{q, ag, an}]
    "abop113.chflags",   # thread_id → {star, pin}
    "abop113.projects",  # {list, t: thread_id→проект, r: run_id→проект}
    "abop113.astars",    # agent_id → в ярлыках
    "abop113.arecent",   # недавние агенты [{agent_id, at}]
    "abop113.filter",    # сохранённый фильтр реестра
    "abop113.urls",      # переходы в системы {index: url}
    "abop113.dept",      # личный выбор рабочего места (id семьи) — ADR-099, смена отдела в шапке
}

_МАКС_БАЙТ = 262_144      # 256 КБ: проекты/шаблоны растут медленно, но без потолка нельзя

SCHEMA = """
CREATE TABLE IF NOT EXISTS me_prefs (
  sub        text        NOT NULL,
  key        text        NOT NULL,
  value      jsonb       NOT NULL,
  updated_at timestamptz DEFAULT now(),
  PRIMARY KEY (sub, key)
);
"""

_ПАМЯТЬ: dict[str, dict[str, object]] = {}    # sub → {key: value} — без PG (стенд/CI)


def _has_pg() -> bool:
    # По настройке, а не по импорту пула: `server.db` тянет psycopg_pool, которого нет в
    # окружении CLI и тестов — и импорт ради проверки ронял бы всё, что сюда заглянет.
    from .config import settings
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


async def все(sub: str) -> dict:
    """{key: value} — все личные списки человека."""
    sub = str(sub or "")
    if not sub:
        return {}
    if not _has_pg():
        return dict(_ПАМЯТЬ.get(sub) or {})
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute("SELECT key, value FROM me_prefs WHERE sub=%s", (sub,))
        return {r[0]: r[1] for r in await cur.fetchall()}


async def записать(sub: str, ключ: str, значение: object) -> None:
    """Положить одну запись (upsert). Ключ и объём проверяет ручка — сюда приходит чистое."""
    sub, ключ = str(sub or ""), str(ключ or "")
    if not sub or ключ not in КЛЮЧИ:
        return
    if not _has_pg():
        _ПАМЯТЬ.setdefault(sub, {})[ключ] = значение
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO me_prefs(sub, key, value, updated_at) VALUES(%s,%s,%s,now()) "
            "ON CONFLICT (sub, key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
            (sub, ключ, json.dumps(значение, ensure_ascii=False)))


def объём_значения(значение: object) -> int:
    """Сколько байт займёт JSON значения — ручка отвергает сверх _МАКС_БАЙТ."""
    try:
        return len(json.dumps(значение, ensure_ascii=False).encode("utf-8"))
    except Exception:  # noqa: BLE001 — несериализуемое — «бесконечно большое», отвергнем
        return _МАКС_БАЙТ + 1

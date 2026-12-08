# -*- coding: utf-8 -*-
"""Миграционный онбординг клиента: инвентарь, redaction, суждения моделью (P2-5).

Онбординг нового клиента раньше держался на памяти оператора: какие системы, какие
отделы, какие регламенты — «помнил человек». Здесь он становится ВОСПРОИЗВОДИМЫМ
контуром из трёх шагов:

  1. инвентаризация ХЕЛПЕРОМ — черновик инвентаря собирается кодом из живого ABOP
     (реестр систем, семьи/отделы), оператор дополняет, а не вспоминает;
  2. redaction — инвентарь и выдержки документов обезличиваются ДО модели
     (`redaction.обезличить`): ИНН/СНИЛС/почты/телефоны не покидают периметр;
  3. суждение моделью — обезличенный инвентарь проходит через LLM, ответ
     сохраняется ВЕРСИЕЙ к инвентарю: тот же инвентарь — сравнимые суждения.

Слой правды — Postgres (таблицы ниже), мем-фолбэк без PG — как у очереди:
контракт тот же, данные живут в памяти процесса (dev).
"""
from __future__ import annotations

import json
import secrets as _secrets
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS onboarding_inventory (
    id          TEXT PRIMARY KEY,
    client      TEXT NOT NULL,
    version     INT NOT NULL DEFAULT 1,
    inventory   JSONB NOT NULL DEFAULT '{}'::jsonb,
    author      TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_onboarding_client ON onboarding_inventory (client, created_at);
CREATE TABLE IF NOT EXISTS onboarding_judgements (
    id           TEXT PRIMARY KEY,
    inventory_id TEXT NOT NULL,
    model        TEXT NOT NULL DEFAULT '',
    judgements   JSONB NOT NULL DEFAULT '{}'::jsonb,
    raw          TEXT NOT NULL DEFAULT '',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

_MEM: dict[str, dict] = {}       # id → инвентарь (мем-фолбэк без PG)
_MEM_J: dict[str, dict] = {}     # id → суждение


def _has_pg() -> bool:
    from .config import settings
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


async def инвентаризовать() -> dict:
    """Черновик инвентаря из ЖИВОГО ABOP: системы и отделы тянутся кодом, а не памятью
    оператора. Выдержки документов и заметки оператор дописывает руками."""
    инвентарь: dict = {"системы": [], "отделы": [], "документы": [], "заметки": ""}
    try:
        from . import systems_store
        for с in await systems_store.all():
            инвентарь["системы"].append({
                "id": с["id"], "тип": с["kind"], "адрес": с.get("base_url") or "",
                "роль": с.get("role") or "", "выход": с.get("egress") or "",
                "заметка": (с.get("note") or "")[:120]})
    except Exception:  # noqa: BLE001 — реестра нет — пусто, а не падение
        pass
    try:
        from . import families_store
        for f in await families_store.all():
            инвентарь["отделы"].append({"id": f.get("id"), "название": f.get("name") or f.get("id")})
    except Exception:  # noqa: BLE001
        pass
    return инвентарь


async def сохранить_инвентарь(клиент: str, инвентарь: dict, author: str = "dev") -> dict:
    """Новая версия инвентаря клиента: id свежий, версия = последняя + 1 — история
    не затирается, суждения ссылаются на конкретную версию."""
    if not str(клиент or "").strip():
        raise ValueError("имя клиента обязательно")
    if not isinstance(инвентарь, dict):
        raise ValueError("инвентарь — объект {системы, отделы, документы, заметки}")
    ид = "inv-" + _secrets.token_hex(4)
    версия = (await последний(клиент) or {}).get("version", 0) + 1
    запись = {"id": ид, "client": str(клиент).strip(), "version": версия,
              "inventory": инвентарь, "author": author, "created_at": time.time()}
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(
                "INSERT INTO onboarding_inventory(id,client,version,inventory,author) "
                "VALUES(%s,%s,%s,%s,%s)",
                (ид, запись["client"], версия, json.dumps(инвентарь, ensure_ascii=False), author))
    else:
        _MEM[ид] = запись
    return запись


async def последний(клиент: str) -> dict | None:
    """Последняя версия инвентаря клиента (для суждений и просмотра)."""
    к = str(клиент or "").strip()
    if not к:
        return None
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT id,client,version,inventory,author,created_at "
                "FROM onboarding_inventory WHERE client=%s ORDER BY version DESC LIMIT 1", (к,))
            r = await cur.fetchone()
        if not r:
            return None
        return {"id": r[0], "client": r[1], "version": int(r[2]),
                "inventory": r[3] if isinstance(r[3], dict) else {},
                "author": r[4], "created_at": r[5].isoformat() if r[5] else None}
    записи = [з for з in _MEM.values() if з["client"] == к]
    return max(записи, key=lambda з: з["version"]) if записи else None


async def получить_инвентарь(ид: str) -> dict | None:
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT id,client,version,inventory,author,created_at "
                "FROM onboarding_inventory WHERE id=%s", (ид,))
            r = await cur.fetchone()
        if not r:
            return None
        return {"id": r[0], "client": r[1], "version": int(r[2]),
                "inventory": r[3] if isinstance(r[3], dict) else {},
                "author": r[4], "created_at": r[5].isoformat() if r[5] else None}
    return _MEM.get(ид)


async def суждения_по_идентификатору(ид: str) -> list[dict]:
    """Все суждения к инвентарю (новые — первыми)."""
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT id,model,judgements,created_at FROM onboarding_judgements "
                "WHERE inventory_id=%s ORDER BY created_at DESC", (ид,))
            rs = await cur.fetchall()
        return [{"id": r[0], "модель": r[1],
                 "суждения": r[2] if isinstance(r[2], dict) else {},
                 "created_at": r[3].isoformat() if r[3] else None} for r in rs]
    return [{"id": з["id"], "модель": з["model"], "суждения": з["judgements"],
             "created_at": None}
            for з in _MEM_J.values() if з["inventory_id"] == ид]


async def суждение(запись: dict) -> dict:
    """Прогон ОБЕЗЛИЧЕННОГО инвентаря через модель: что это за окружение, какие
    навыки/вертикали подходят, чего не хватает. Ответ сохраняется версией — тот же
    инвентарь даёт сравнимые суждения (воспроизводимость миграции).

    Возврат: {id, модель, суждения, сырой_ответ}. Карта redaction в ответ НЕ входит:
    оригиналы идентификаторов остаются у оператора, сервер их не хранит.
    """
    from . import redaction as _rd
    инв = dict((запись.get("inventory") or {}))
    обезличенный, _карта = _rd.обезличить(json.dumps(инв, ensure_ascii=False))
    промпт = (
        "Ты архитектор внедрения ABOP. Ниже — инвентарь окружения нового клиента "
        "(обезличен: идентификаторы заменены плейсхолдерами). Дай суждения строго JSON-объектом "
        "с ключами: вертикали (какие пакеты вертикалей подойдут, почему), навыки (какие навыки "
        "запускать первыми), коннекторы (какие системы подключать и в какой роли), риски "
        "(что уточнить у клиента до старта), следующее_действие (одно конкретное). "
        "Без вступлений и markdown — только JSON.\n\nИнвентарь: " + обезличенный
    )
    from . import clients as _cl
    ответ = await _cl.chat([{"role": "user", "content": промпт}], profile="standard")
    текст = str(ответ.get("text") or "").strip()
    # markdown-заборы («```json») — не причина терять суждение
    if текст.startswith("```"):
        текст = текст.strip("`").lstrip("json").strip()
    сужд: dict = {}
    try:
        сужд = json.loads(текст)
        if not isinstance(сужд, dict):
            сужд = {}
    except Exception:  # noqa: BLE001 — сырой ответ сохраняем, человек разберёт
        сужд = {}
    ид = "jud-" + _secrets.token_hex(4)
    строка = {"id": ид, "inventory_id": запись["id"], "model": ответ.get("model") or "",
              "judgements": сужд, "raw": текст[:4000], "created_at": time.time()}
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(
                "INSERT INTO onboarding_judgements(id,inventory_id,model,judgements,raw) "
                "VALUES(%s,%s,%s,%s,%s)",
                (ид, запись["id"], строка["model"],
                 json.dumps(сужд, ensure_ascii=False), строка["raw"]))
    else:
        _MEM_J[ид] = строка
    return {"id": ид, "модель": строка["model"], "суждения": сужд, "сырой_ответ": строка["raw"]}

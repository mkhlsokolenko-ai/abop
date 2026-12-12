# -*- coding: utf-8 -*-
"""Канонические нормы (§5.14 фаза 4): ключ НСИ → ревизии нормы из источника БЗ.

Методолог ведёт норму в Outline и НАЗЫВАЕТ документ ключом НСИ в заголовке — «[1][01][001]
Проверка ИНН»: ключ это адрес нормы в реестре, по нему правило ссылается на норму.
Синк-воркер (knowledge) заливает текст документа в корпуса sLAVA и сюда: если заголовок
несёт ключ, документ становится нормой канона — с ревизией по версии источника.

Дифф соседних ревизий отвечает на вопрос «что изменилось в норме с прошлой ревизии» —
правило, писанное под старую редакцию, видно как отстающее. Данные берутся из синка,
отдельного редактора норм нет: источник один — Outline.

`canon{ключ, doc_id, title, version, text, fetched_at}` — текущая редакция нормы,
`canon_rev{ключ, version, text, fetched_at}` — история редакций (PK ключ+version).
"""
from __future__ import annotations

import contextlib
import difflib
import re

from . import tenancy
from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS canon (
    ключ       TEXT PRIMARY KEY,     -- ключ НСИ: [1][01][001]
    doc_id     TEXT,
    title      TEXT,
    version    TEXT,                 -- версия источника (updatedAt Outline) на момент съёма
    text       TEXT,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""
SCHEMA += tenancy.миграция_ключа("canon", "ключ")
SCHEMA += """
CREATE TABLE IF NOT EXISTS canon_rev (
    ключ       TEXT NOT NULL,
    version    TEXT NOT NULL,
    text       TEXT,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""
SCHEMA += tenancy.миграция_ключа("canon_rev", "ключ", "version")

_MEM: dict[str, dict] = {}
_MEM_REV: dict[str, list[dict]] = {}

_КЛЮЧ_RE = re.compile(r"\[\d{1,3}\]\[\d{1,3}\]\[\d{1,4}\]")


def _ключ(ключ: str) -> str:
    return tenancy.ключ_памяти(ключ)


def ключ_из_заголовка(title: str) -> str:
    """Первый ключ НСИ в заголовке документа; '' — документ не канонический.

    Ключ ищем в начале, после номера/маркера списка: методологу не нужно помнить
    синтаксис, достаточно начать заголовок с ключа.
    """
    m = _КЛЮЧ_RE.search((str(title or "")).strip()[:80])
    return m.group(0) if m else ""


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


def _сейчас() -> str:
    from datetime import datetime
    return datetime.now().isoformat(timespec="seconds")


def _row(r) -> dict:
    return {"ключ": r[0], "doc_id": r[1], "title": r[2], "version": r[3],
            "текст": r[4], "fetched_at": r[5].isoformat() if r[5] else None}


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


async def upsert_из_синка(doc_id: str, title: str, version: str, text: str) -> dict | None:
    """Залить норму из синка: заголовок без ключа — документ не канонический (None).

    Новая версия — новая ревизия в истории; та же версия — только чиним мету (title/doc_id).
    """
    ключ = ключ_из_заголовка(title or "")
    if not ключ:
        return None
    if not _has_pg():
        норма = _MEM.get(_ключ(ключ)) or {"ключ": ключ, "doc_id": "", "title": "", "version": "",
                                          "текст": "", "fetched_at": _сейчас()}
        ревизии = _MEM_REV.setdefault(_ключ(ключ), [])
        if not ревизии or ревизии[-1].get("version") != version:
            ревизии.append({"version": version, "текст": text or "", "fetched_at": _сейчас()})
        норма.update({"doc_id": doc_id, "title": title or "", "version": version or "",
                      "текст": text or "", "fetched_at": _сейчас()})
        _MEM[_ключ(ключ)] = норма
        return dict(норма)
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO canon (tenant,ключ,doc_id,title,version,text,fetched_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,now()) "
            "ON CONFLICT (tenant, ключ) DO UPDATE SET doc_id=EXCLUDED.doc_id, "
            "title=EXCLUDED.title, version=EXCLUDED.version, text=EXCLUDED.text, "
            "fetched_at=now()",
            (tenancy.текущий(), ключ, doc_id, title, version, text))
        await conn.execute(
            "INSERT INTO canon_rev (tenant,ключ,version,text,fetched_at) "
            "VALUES (%s,%s,%s,%s,now()) "
            "ON CONFLICT (tenant, ключ, version) DO UPDATE SET text=EXCLUDED.text",
            (tenancy.текущий(), ключ, version, text))
    return await get(ключ)


async def все() -> list[dict]:
    """Нормы канона (текущие редакции) — витрина норм."""
    if not _has_pg():
        return [dict(v) for k, v in sorted(_MEM.items()) if k.startswith(tenancy.ключ_памяти(""))]
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT ключ,doc_id,title,version,text,fetched_at FROM canon WHERE tenant=%s "
            "ORDER BY ключ", (tenancy.текущий(),))
        return [_row(r) for r in await cur.fetchall()]


async def get(ключ: str) -> dict | None:
    """Текущая редакция нормы. `текст` обрезаем до витринного среза — тела в БД."""
    if not ключ:
        return None
    if not _has_pg():
        v = _MEM.get(tenancy.ключ_памяти(ключ))
        return dict(v) if v else None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT ключ,doc_id,title,version,text,fetched_at FROM canon "
            "WHERE ключ=%s AND tenant=%s", (ключ, tenancy.текущий()))
        r = await cur.fetchone()
    return _row(r) if r else None


async def ревизии(ключ: str) -> list[dict]:
    """История редакций нормы (старые снизу)."""
    if not ключ:
        return []
    if not _has_pg():
        return [dict(r) for r in _MEM_REV.get(tenancy.ключ_памяти(ключ), [])]
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT version,text,fetched_at FROM canon_rev WHERE ключ=%s AND tenant=%s "
            "ORDER BY fetched_at", (ключ, tenancy.текущий()))
        return [{"version": r[0], "текст": r[1], "fetched_at": r[2].isoformat() if r[2] else None}
                for r in await cur.fetchall()]


def дифф_редакций(старая: str, новая: str, предел: int = 80) -> str:
    """Унифицированный дифф текстов норм: первые `предел` строк — витринный срез.

    difflib, без внешних зависимостей: нормы — это markdown, построчный дифф читается
    методологом без дополнительных инструментов.
    """
    if not (старая or "").strip() or not (новая or "").strip() or старая == новая:
        return ""
    строки = list(difflib.unified_diff(
        (старая or "").splitlines(), (новая or "").splitlines(),
        fromfile="прошлая редакция", tofile="текущая", lineterm=""))[:предел]
    return "\n".join(строки)


async def дифф(ключ: str) -> str:
    """Дифф двух последних ревизий нормы ('' — ревизия одна или нормы нет)."""
    with contextlib.suppress(Exception):
        ряд = await ревизии(ключ)
        if len(ряд) < 2:
            return ""
        return дифф_редакций(str(ряд[-2].get("текст") or ""), str(ряд[-1].get("текст") or ""))
    return ""

# -*- coding: utf-8 -*-
"""Приватный реестр утверждённых MCP-серверов (P1-6).

Сервер попадает к агентам ТОЛЬКО через процесс: **заявка → ревью → публикация**.
Утверждённый сервер виден агентам своего отдела (`scope`, ABAC — как у реестра систем),
неутверждённый не существует для агента: его нет ни в подсказке, ни в поиске тулов, а
вызов `mcp:<сервер>:<тул>` честно отказывает и пишет событие в журнал.

Статусы и переходы (только они; правка содержимого — лишь в draft/rejected):

    draft ──submit──▶ review ──approve──▶ approved ──revoke──▶ revoked
      ▲                    │
      └────(правка)────────┴──reject──▶ rejected ──submit──▶ review

Почему не «просто добавить сервер»: тул внешнего сервера исполняется по словам модели —
это новая сетевая поверхность и данные, уходящие наружу. Утверждение — действие человека
(admin) с аудитом, а не шаг настройки. Ошибка в правах здесь дороже, чем лишний клик.

Хранение — PG `mcp_servers`; без PG — память (тесты/локальный режим), как systems_store.
Тулы сервера кладутся в кэш `tools` на шаге ревью (`discover`): увидеть, что сервер
открывает, ДО утверждения — часть процесса, а не сюрприз после.
"""
from __future__ import annotations

import json
import re

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_servers (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL DEFAULT '',
    url           TEXT NOT NULL DEFAULT '',
    transport     TEXT NOT NULL DEFAULT 'http',
    auth_ref      TEXT NOT NULL DEFAULT '',
    scope         JSONB NOT NULL DEFAULT '[]'::jsonb,
    note          TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'draft',
    author        TEXT NOT NULL DEFAULT '',
    reviewer      TEXT NOT NULL DEFAULT '',
    decision_note TEXT NOT NULL DEFAULT '',
    tools         JSONB NOT NULL DEFAULT '[]'::jsonb,
    checked_at    TIMESTAMPTZ,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

СТАТУСЫ = ("draft", "review", "approved", "rejected", "revoked")
_ИМЯ = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")

_MEM: dict[str, dict] = {}
_КОЛОНКИ = ("id,title,url,transport,auth_ref,scope,note,status,author,reviewer,"
            "decision_note,tools,checked_at,created_at,updated_at")
# Одна колонка списка = одно выражение VALUES (created_at и updated_at — оба now()): 19.12 на прод-PG
# заявка сервера падала 500 — в списке было 15 колонок, в VALUES 14 выражений; память пути не видит.
_INSERT_SQL = (
    "INSERT INTO mcp_servers (id,title,url,transport,auth_ref,scope,note,status,author,"
    "reviewer,decision_note,tools,checked_at,created_at,updated_at) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::timestamptz,now(),now()) "
    "ON CONFLICT (id) DO UPDATE SET title=EXCLUDED.title, url=EXCLUDED.url, "
    "transport=EXCLUDED.transport, auth_ref=EXCLUDED.auth_ref, scope=EXCLUDED.scope, "
    "note=EXCLUDED.note, status=EXCLUDED.status, author=EXCLUDED.author, "
    "reviewer=EXCLUDED.reviewer, decision_note=EXCLUDED.decision_note, "
    "tools=EXCLUDED.tools, checked_at=EXCLUDED.checked_at, updated_at=now()"
)


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


def _row(r) -> dict:
    return _с_ценой({"id": r[0], "title": r[1] or "", "url": r[2] or "", "transport": r[3] or "http",
                     "auth_ref": r[4] or "", "scope": r[5] or [], "note": r[6] or "",
                     "status": r[7] or "draft", "author": r[8] or "", "reviewer": r[9] or "",
                     "decision_note": r[10] or "", "tools": r[11] or [],
                     "checked_at": r[12].isoformat() if r[12] else None,
                     "created_at": r[13].isoformat() if r[13] else None,
                     "updated_at": r[14].isoformat() if r[14] else None})


# ── цена контекста: что подключение стоит промпту агента (приём из Archestra, 08.12) ─────
# Числа считаем по ТЕМ ЖЕ строкам, что уходят в подсказку модели (описания_для_промпта),
# чтобы «~N токенов» соответствовало реальности, а не было отдельной фантазией.
def _строка_тула(с: dict, t: dict) -> str:
    return (f"  - mcp:{с['id']}:{t.get('name')}: "
            f"{str(t.get('description') or '')[:140]} "
            f"(MCP-сервер «{с.get('title') or с['id']}», утверждён)")


def цена_сервера(с: dict) -> dict:
    """{tools, ctx_tokens}: сколько тулов сервер даёт и ~токенов контекста это стоит.
    Токены — грубая оценка len/3 (рус/англ смесь описаний); честнее держать одну формулу
    с промптом, чем притворяться точностью токенизатора."""
    строки = [_строка_тула(с, t) for t in ((с or {}).get("tools") or [])]
    return {"tools": len(строки), "ctx_tokens": len("\n".join(строки)) // 3}


def _с_ценой(с: dict) -> dict:
    с["ctx"] = цена_сервера(с)
    return с


def цена_отдела(семья: str = "") -> dict:
    """Сводка по утверждённым серверам, видимым отделу: для паспорта агента и конверта.
    Sync по кэшу процесса — тот же контракт, что у утверждённые_для()."""
    итог = {"servers": 0, "tools": 0, "ctx_tokens": 0, "items": []}
    for с in утверждённые_для(семья):
        ц = цена_сервера(с)
        итог["servers"] += 1
        итог["tools"] += ц["tools"]
        итог["ctx_tokens"] += ц["ctx_tokens"]
        итог["items"].append({"id": с["id"], "title": с.get("title") or с["id"], **ц})
    return итог


def _ключ_видимости(с: dict, отдел: str | None) -> bool:
    scope = (с or {}).get("scope") or []
    return not scope or отдел in ("*", None) or отдел in scope


def _проверка_полей(sid: str, spec: dict) -> dict:
    sid = str(sid or "").strip().lower()
    if not _ИМЯ.match(sid):
        raise ValueError("имя сервера: латиница/цифры/точка/тире, 2–64 символа (например erp-tools)")
    url = str((spec or {}).get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("URL сервера должен начинаться с http:// или https://")
    transport = str((spec or {}).get("transport") or "http").lower()
    if transport not in ("http", "sse"):
        raise ValueError("transport: http (streamable-http) или sse")
    scope = (spec or {}).get("scope") or []
    if not isinstance(scope, list):
        scope = []
    return {"title": str((spec or {}).get("title") or sid).strip()[:120], "url": url[:500],
            "transport": transport, "auth_ref": str((spec or {}).get("auth_ref") or "").strip()[:120],
            "scope": [str(s)[:64] for s in scope if str(s).strip()],
            "note": str((spec or {}).get("note") or "").strip()[:1000]}


async def init() -> None:
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(SCHEMA)
    await обновить_кэш()


async def all() -> list[dict]:
    if not _has_pg():
        return [_с_ценой(dict(с)) for с in _MEM.values()]
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(f"SELECT {_КОЛОНКИ} FROM mcp_servers ORDER BY id")
        return [_row(r) for r in await cur.fetchall()]


async def get(sid: str) -> dict | None:
    if not _has_pg():
        с = _MEM.get(str(sid or "").lower())
        return _с_ценой(dict(с)) if с else None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(f"SELECT {_КОЛОНКИ} FROM mcp_servers WHERE id=%s",
                                 (str(sid or "").lower(),))
        r = await cur.fetchone()
    return _row(r) if r else None


async def _записать(карточка: dict) -> dict:
    if not _has_pg():
        _MEM[карточка["id"]] = карточка
        await обновить_кэш()
        return карточка
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            _INSERT_SQL,
            (карточка["id"], карточка["title"], карточка["url"], карточка["transport"],
             карточка["auth_ref"], json.dumps(карточка["scope"]), карточка["note"],
             карточка["status"], карточка["author"], карточка["reviewer"],
             карточка["decision_note"], json.dumps(карточка["tools"]),
             карточка.get("checked_at")))
    await обновить_кэш()
    return await get(карточка["id"]) or карточка


async def save_draft(sid: str, spec: dict, author: str) -> dict:
    """Завести/поправить заявку. Правка утверждённого нельзя: сначала revoke — чтобы
    «тихо подменить URL у работающего сервера» не было дорогой в один PATCH."""
    sid = str(sid or "").strip().lower()
    поля = _проверка_полей(sid, spec)
    было = await get(sid)
    if было and было.get("status") not in ("draft", "rejected"):
        raise ValueError(f"сервер в статусе «{было['status']}» не редактируется: сначала отзовите "
                         f"(revoke), затем подайте заново")
    карточка = {"id": sid, **поля, "status": "draft", "author": author,
                "reviewer": "", "decision_note": "",
                "tools": (было or {}).get("tools") or [],
                "checked_at": (было or {}).get("checked_at")}
    return await _записать(карточка)


async def submit(sid: str) -> dict:
    с = await get(sid)
    if not с:
        raise ValueError("нет такого сервера")
    if с.get("status") not in ("draft", "rejected"):
        raise ValueError(f"на ревью отправляют из черновика/отклонения, сейчас «{с['status']}»")
    if not с.get("tools"):
        raise ValueError("сначала выполните проверку сервера (discover): ревьюер должен видеть, "
                         "какие тулы сервер открывает, до утверждения")
    с["status"] = "review"
    return await _записать(с)


async def decide(sid: str, *, approve: bool, reviewer: str, note: str = "") -> dict:
    с = await get(sid)
    if not с:
        raise ValueError("нет такого сервера")
    if с.get("status") != "review":
        raise ValueError(f"решение принимают на ревью, сейчас «{с['status']}»")
    if not approve and not str(note or "").strip():
        raise ValueError("отклонение требует причины (note)")
    с["status"] = "approved" if approve else "rejected"
    с["reviewer"] = reviewer
    с["decision_note"] = str(note or "").strip()[:1000]
    return await _записать(с)


async def revoke(sid: str, *, reviewer: str, note: str = "") -> dict:
    с = await get(sid)
    if not с:
        raise ValueError("нет такого сервера")
    if с.get("status") != "approved":
        raise ValueError(f"отозвать можно только утверждённый, сейчас «{с['status']}»")
    с["status"] = "revoked"
    с["reviewer"] = reviewer
    с["decision_note"] = str(note or "").strip()[:1000]
    return await _записать(с)


async def delete(sid: str) -> None:
    с = await get(sid)
    if not с:
        return
    if с.get("status") == "approved":
        raise ValueError("утверждённый сервер удаляется через отзыв (revoke)")
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute("DELETE FROM mcp_servers WHERE id=%s", (с["id"],))
    else:
        _MEM.pop(с["id"], None)
    await обновить_кэш()


async def set_tools(sid: str, tools: list[dict]) -> dict:
    """Кэш тулов после discover. Имена/описания режем — справочная информация для ревью."""
    с = await get(sid)
    if not с:
        raise ValueError("нет такого сервера")
    с["tools"] = [{"name": str(t.get("name") or "")[:120],
                   "description": str(t.get("description") or "")[:300]}
                  for t in (tools or []) if str(t.get("name") or "").strip()]
    import datetime as _dt
    с["checked_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    return await _записать(с)


# ── кэш утверждённых: синхронный доступ для подсказки модели и поиска тулов ──────────────
_CACHE: list[dict] = []


async def обновить_кэш() -> None:
    global _CACHE
    try:
        _CACHE = [с for с in await all() if с.get("status") == "approved"]
    except Exception:  # noqa: BLE001 — реестр недоступен: агенты не видят MCP-тулов (fail-closed)
        _CACHE = []


def утверждённые_для(семья: str = "") -> list[dict]:
    """Утверждённые серверы, видимые агенту семьи (ABAC). Sync — читает кэш процесса;
    кэш обновляется при каждой мутации и на старте. На проде webapi один процесс."""
    отдел = str(семья or "").strip()
    return [с for с in _CACHE if _ключ_видимости(с, отдел)]


def описания_для_промпта(семья: str = "") -> str:
    строки = []
    for с in утверждённые_для(семья):
        for t in с.get("tools") or []:
            строки.append(_строка_тула(с, t))
    return "\n".join(строки)

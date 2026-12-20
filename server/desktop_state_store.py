"""Состояние совместимого слоя веб-десктопа: ждущие прогоны чата и готовые PDF под одноразовой ссылкой.

До 20.12 обе карты жили в памяти процесса (`desktop_chat._ЖДУЩИЕ`, `desktop_agents._ССЫЛКИ_НА_PDF`):
перезапуск сервера забывал ждущих (догон молчал, готовый прогон оставался в «Прогонах»), а ссылку
на PDF, выданную одним процессом, другой не знал. Слово владельца «4 — делай» — в Postgres; без базы
(стенд, тесты) — те же карты в памяти. Время в записях — unix-секунды, как у карт.
"""
from __future__ import annotations

import secrets
import time

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS web_compat_waiter (
    job_id      TEXT PRIMARY KEY,
    thread_id   BIGINT NOT NULL,
    agent_id    TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS web_compat_waiter_thread ON web_compat_waiter (thread_id, created_at);
CREATE TABLE IF NOT EXISTS web_compat_pdf (
    token       TEXT PRIMARY KEY,
    owner       TEXT NOT NULL,
    name        TEXT NOT NULL,
    body        BYTEA NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

WAITER_TTL = 7 * 24 * 3600.0       # задание очереди старше недели уже не вернуть — ждущего держать незачем
WAITERS_MAX = 4096
PDF_TTL = 600.0                    # ссылка на отчёт живёт 10 минут
PDF_MAX = 256

_MEM_WAITERS: dict[str, dict] = {}                        # job_id → {thread_id, agent_id, created_at}
_MEM_PDF: dict[str, tuple[float, bytes, str, str]] = {}   # токен → (создан, байты, имя, владелец)


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


# ── ждущие прогоны чата ────────────────────────────────────────────────────────────────────────

async def ждущего_запомнить(job_id: str, thread_id: int, агент: str) -> None:
    """Запомнить (или обновить — тот же job_id) и убрать лишнее: старше WAITER_TTL, дальше WAITERS_MAX по свежести."""
    сейчас = time.time()
    if not _has_pg():
        for к, ж in list(_MEM_WAITERS.items()):
            if сейчас - ж["created_at"] > WAITER_TTL:
                _MEM_WAITERS.pop(к, None)
        _MEM_WAITERS[job_id] = {"thread_id": int(thread_id), "agent_id": агент, "created_at": сейчас}
        if len(_MEM_WAITERS) > WAITERS_MAX:
            for к in sorted(_MEM_WAITERS, key=lambda x: _MEM_WAITERS[x]["created_at"])[: len(_MEM_WAITERS) - WAITERS_MAX]:
                _MEM_WAITERS.pop(к, None)
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO web_compat_waiter (job_id, thread_id, agent_id, created_at) VALUES (%s,%s,%s,to_timestamp(%s)) "
            "ON CONFLICT (job_id) DO UPDATE SET thread_id=EXCLUDED.thread_id, agent_id=EXCLUDED.agent_id, "
            "created_at=EXCLUDED.created_at", (job_id, int(thread_id), агент, сейчас))
        await conn.execute("DELETE FROM web_compat_waiter WHERE created_at < to_timestamp(%s)", (сейчас - WAITER_TTL,))
        await conn.execute(
            "DELETE FROM web_compat_waiter WHERE job_id IN (SELECT job_id FROM web_compat_waiter "
            "ORDER BY created_at DESC OFFSET %s)", (WAITERS_MAX,))


async def ждущего_взять(job_id: str) -> dict | None:
    """Запись ждущего `{thread_id, agent_id, created_at}`; нет — None."""
    if not _has_pg():
        return dict(_MEM_WAITERS[job_id]) if job_id in _MEM_WAITERS else None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT thread_id, agent_id, extract(epoch from created_at) FROM web_compat_waiter WHERE job_id=%s",
            (job_id,))
        r = await cur.fetchone()
    return {"thread_id": r[0], "agent_id": r[1], "created_at": float(r[2])} if r else None


async def ждущие_треда(thread_id: int) -> list[dict]:
    """Ждущие треда — `{job_id, thread_id, agent_id, created_at}` по свежести."""
    if not _has_pg():
        return [{"job_id": к, **ж} for к, ж in _MEM_WAITERS.items() if ж["thread_id"] == int(thread_id)]
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT job_id, thread_id, agent_id, extract(epoch from created_at) FROM web_compat_waiter "
            "WHERE thread_id=%s ORDER BY created_at", (int(thread_id),))
        строки = await cur.fetchall()
    return [{"job_id": s[0], "thread_id": s[1], "agent_id": s[2], "created_at": float(s[3])} for s in строки]


async def ждущего_снять(job_id: str) -> None:
    if not _has_pg():
        _MEM_WAITERS.pop(job_id, None)
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute("DELETE FROM web_compat_waiter WHERE job_id=%s", (job_id,))


# ── PDF под одноразовой ссылкой ─────────────────────────────────────────────────────────────────

async def pdf_положить(владелец: str, имя: str, байты: bytes) -> str:
    """Положить готовый PDF и вернуть токен ссылки; сгоревшие (старше PDF_TTL) и лишние (дальше PDF_MAX) убирает."""
    сейчас = time.time()
    токен = secrets.token_urlsafe(32)
    if not _has_pg():
        for к, з in list(_MEM_PDF.items()):
            if сейчас - з[0] > PDF_TTL:
                _MEM_PDF.pop(к, None)
        _MEM_PDF[токен] = (сейчас, байты, имя, владелец)
        if len(_MEM_PDF) > PDF_MAX:
            for к in sorted(_MEM_PDF, key=lambda x: _MEM_PDF[x][0])[: len(_MEM_PDF) - PDF_MAX]:
                _MEM_PDF.pop(к, None)
        return токен
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO web_compat_pdf (token, owner, name, body, created_at) VALUES (%s,%s,%s,%s,to_timestamp(%s))",
            (токен, владелец, имя, байты, сейчас))
        await conn.execute("DELETE FROM web_compat_pdf WHERE created_at < to_timestamp(%s)", (сейчас - PDF_TTL,))
        await conn.execute(
            "DELETE FROM web_compat_pdf WHERE token IN (SELECT token FROM web_compat_pdf "
            "ORDER BY created_at DESC OFFSET %s)", (PDF_MAX,))
    return токен


async def pdf_забрать(токен: str, владелец: str) -> tuple[bytes, str] | None:
    """Забрать PDF: `(байты, имя)` один раз и только получившему; None — нет, чужая или сгорела.
    Своя сгоревшая при этом удаляется, чужая — нет: владелец ещё может скачать."""
    сейчас = time.time()
    if not _has_pg():
        з = _MEM_PDF.get(токен)
        if not з or з[3] != владелец:
            return None
        _MEM_PDF.pop(токен, None)
        return (з[1], з[2]) if сейчас - з[0] <= PDF_TTL else None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "DELETE FROM web_compat_pdf WHERE token=%s AND owner=%s "
            "RETURNING name, body, extract(epoch from created_at)", (токен, владелец))
        r = await cur.fetchone()
    if not r:
        return None
    return (bytes(r[1]), r[0]) if сейчас - float(r[2]) <= PDF_TTL else None

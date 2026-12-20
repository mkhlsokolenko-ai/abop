"""Стор состояния веб-десктопа (server/desktop_state_store.py): ждущие прогоны чата и PDF под
одноразовой ссылкой — в памяти без базы и в настоящем PostgreSQL при `ABOP_TEST_PG_DSN`. Один
сценарий на оба хранилища, чтобы ветки не разъехались (слово владельца 20.12 «4 — делай»)."""

import asyncio
import os
import sys
import time

import pytest

from server import config, desktop_state_store as store

PG_DSN = os.getenv("ABOP_TEST_PG_DSN", "")
pg = pytest.mark.skipif(not PG_DSN, reason="ABOP_TEST_PG_DSN не задан — нужен настоящий PostgreSQL")


def run(coro):
    return asyncio.run(coro)


def _pg_dsn(request, value):
    """settings — frozen dataclass: pg_dsn лежит в экземпляре, monkeypatch на экземпляр падает —
    object.__setattr__ + возврат финализатором (как в test_rights_store)."""
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", value)
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))


@pytest.fixture
def mem(request):
    _pg_dsn(request, "")
    store._MEM_WAITERS.clear()
    store._MEM_PDF.clear()
    yield
    store._MEM_WAITERS.clear()
    store._MEM_PDF.clear()


@pytest.fixture
def pg_(request):
    _pg_dsn(request, PG_DSN)
    store._MEM_WAITERS.clear()
    store._MEM_PDF.clear()
    yield
    store._MEM_WAITERS.clear()
    store._MEM_PDF.clear()


def run_pg(body):
    """Всё в одном цикле событий: пул привязан к циклу; на Windows psycopg нужен селекторный цикл."""
    from server import db
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    async def go():
        pool = await db.init_pool()
        try:
            await store.init()
            async with pool.connection() as c:
                await c.execute("TRUNCATE web_compat_waiter, web_compat_pdf RESTART IDENTITY")
            await store.init()  # идемпотентно: повторный CREATE IF NOT EXISTS не падает
            await body(pool)
        finally:
            await db.close_pool()
    asyncio.run(go())


async def _состарить(вид: str, ключ: str, сек: float) -> None:
    """Запись `ключ` (job_id / токен) стала на `сек` старше: в памяти — правкой карты, в PG — строки."""
    if not store._has_pg():
        if вид == "waiter":
            store._MEM_WAITERS[ключ]["created_at"] -= сек
        else:
            з = store._MEM_PDF[ключ]
            store._MEM_PDF[ключ] = (з[0] - сек, *з[1:])
        return
    from server import db
    таблица, колонка = ("web_compat_waiter", "job_id") if вид == "waiter" else ("web_compat_pdf", "token")
    async with db._conn() as conn:
        await conn.execute(f"UPDATE {таблица} SET created_at = to_timestamp(%s) WHERE {колонка}=%s",
                           (time.time() - сек, ключ))


async def _сценарий_ждущие():
    await store.ждущего_запомнить("j-1", 10, "a1")
    await store.ждущего_запомнить("j-2", 10, "a2")
    await store.ждущего_запомнить("j-3", 11, "a3")
    з = await store.ждущего_взять("j-1")
    assert (з["thread_id"], з["agent_id"]) == (10, "a1") and abs(з["created_at"] - time.time()) < 5
    assert await store.ждущего_взять("нет-такого") is None
    assert sorted(ж["job_id"] for ж in await store.ждущие_треда(10)) == ["j-1", "j-2"]     # чужой тред не попадает
    await store.ждущего_запомнить("j-1", 12, "a9")            # тот же job_id — обновление, а не вторая строка
    з = await store.ждущего_взять("j-1")
    assert (з["thread_id"], з["agent_id"]) == (12, "a9")
    assert [ж["job_id"] for ж in await store.ждущие_треда(10)] == ["j-2"]
    await store.ждущего_снять("j-2")
    assert await store.ждущего_взять("j-2") is None and await store.ждущие_треда(10) == []


async def _сценарий_ждущие_срок_и_лимит(лимит: int):
    # срок: состарившийся ждущий исчезает при следующей записи
    await store.ждущего_запомнить("j-старый", 10, "a1")
    await _состарить("waiter", "j-старый", store.WAITER_TTL + 1)
    await store.ждущего_запомнить("j-новый", 10, "a2")
    assert await store.ждущего_взять("j-старый") is None and await store.ждущего_взять("j-новый")
    await store.ждущего_снять("j-новый")
    # лимит: остаются самые свежие
    for i in range(лимит + 3):
        await store.ждущего_запомнить(f"j-{i}", 20, "a")
        await _состарить("waiter", f"j-{i}", (лимит + 3 - i) * 10)
    assert [ж["job_id"] for ж in await store.ждущие_треда(20)] == [f"j-{i}" for i in range(3, лимит + 3)]


async def _сценарий_pdf(лимит: int):
    токен = await store.pdf_положить("u1", "отчёт.pdf", b"%PDF-1.4")
    assert isinstance(токен, str) and len(токен) >= 32
    assert await store.pdf_забрать(токен, "u2") is None                 # чужому — нет, и ссылка не сжглась
    assert await store.pdf_забрать(токен, "u1") == (b"%PDF-1.4", "отчёт.pdf")
    assert await store.pdf_забрать(токен, "u1") is None                 # одноразовая
    assert await store.pdf_забрать("нет-такого", "u1") is None
    # срок: старше PDF_TTL сгорает при обращении (и удаляется) — или чисткой при следующей записи
    старый = await store.pdf_положить("u1", "старый.pdf", b"%PDF")
    await _состарить("pdf", старый, store.PDF_TTL + 1)
    assert await store.pdf_забрать(старый, "u1") is None
    мёртвый = await store.pdf_положить("u1", "мёртвый.pdf", b"%PDF")
    await _состарить("pdf", мёртвый, store.PDF_TTL + 1)
    живой = await store.pdf_положить("u1", "живой.pdf", b"%PDF")
    assert await store.pdf_забрать(мёртвый, "u1") is None
    assert await store.pdf_забрать(живой, "u1") == (b"%PDF", "живой.pdf")
    # лимит: остаются самые свежие
    токены = []
    for i in range(лимит + 3):
        т = await store.pdf_положить("u1", f"{i}.pdf", b"%PDF")
        await _состарить("pdf", т, (лимит + 3 - i) * 10)
        токены.append(т)
    for т in токены[:3]:
        assert await store.pdf_забрать(т, "u1") is None
    for т in токены[3:]:
        assert await store.pdf_забрать(т, "u1") is not None


def test_память_ждущие_запомнить_взять_по_треду_снять(mem):
    run(_сценарий_ждущие())


def test_память_ждущие_срок_и_лимит(mem, monkeypatch):
    monkeypatch.setattr(store, "WAITERS_MAX", 4)
    run(_сценарий_ждущие_срок_и_лимит(4))


def test_память_pdf_одноразовая_своя_со_сроком_и_лимитом(mem, monkeypatch):
    monkeypatch.setattr(store, "PDF_MAX", 3)
    run(_сценарий_pdf(3))


async def _в_базе(pool, таблица: str) -> int:
    async with pool.connection() as c:
        cur = await c.execute(f"SELECT count(*) FROM {таблица}")
        return (await cur.fetchone())[0]


@pg
@pytest.mark.usefixtures("pg_")
def test_pg_ждущие_живут_в_базе_а_не_в_процессе(monkeypatch):
    """Перезапуск сервера ждущих не теряет: строки — в таблице, память процесса пуста."""
    monkeypatch.setattr(store, "WAITERS_MAX", 4)

    async def тело(pool):
        await _сценарий_ждущие()
        await _сценарий_ждущие_срок_и_лимит(4)
        assert await _в_базе(pool, "web_compat_waiter") == 4 and not store._MEM_WAITERS
    run_pg(тело)


@pg
@pytest.mark.usefixtures("pg_")
def test_pg_pdf_под_ссылкой(monkeypatch):
    monkeypatch.setattr(store, "PDF_MAX", 3)

    async def тело(pool):
        т = await store.pdf_положить("u1", "в базе.pdf", "PDF-в-базе".encode("utf-8"))
        assert await _в_базе(pool, "web_compat_pdf") == 1 and not store._MEM_PDF
        assert await store.pdf_забрать(т, "u1") == ("PDF-в-базе".encode("utf-8"), "в базе.pdf")
        await _сценарий_pdf(3)
    run_pg(тело)

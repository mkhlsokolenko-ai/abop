"""Реестр отделов (шаг 2 плана прав, docs/ACCESS_RIGHTS_IMPL_PLAN.md §6.1): `head_sub` / `status` / `hr_key`
в `families_store`. Обычный `save` из конструктора семьи эти поля не трогает, `set_registry` правит только
переданное (None очищает). Память — всегда; PG — при `ABOP_TEST_PG_DSN`."""

import asyncio
import os
import sys

import pytest

from server import config, families_store
from server.rights import subjects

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


def _no_pg(request):
    _pg_dsn(request, "")
    families_store._MEM.clear()


@pytest.fixture
def mem(request):
    _no_pg(request)
    yield
    families_store._MEM.clear()


def test_память_save_сохраняет_реестр_set_registry_правит_переданное(mem):
    run(families_store.save("audit", {"title": "Аудит", "members": {"аналитик": ["Ан", ["sk1"]]}}))
    assert families_store._MEM["audit"]["status"] == "active"
    f = run(families_store.set_registry("audit", head_sub="u1", hr_key="Аудит"))
    assert (f["head_sub"], f["status"], f["hr_key"]) == ("u1", "active", "Аудит")
    # конструктор семьи перезаписывает запись целиком (routes/families.py шлёт {**fam}) — реестр цел
    f = run(families_store.save("audit", {"title": "Аудит <em>", "members": {}, "editor": "x"}, editor="u2"))
    assert (f["title"], f["editor"], f["head_sub"], f["hr_key"]) == ("Аудит <em>", "u2", "u1", "Аудит")
    # не переданное — остаётся; None очищает; отдела нет — None
    assert run(families_store.set_registry("audit", status="archived"))["head_sub"] == "u1"
    assert run(families_store.set_registry("audit", head_sub=None))["head_sub"] is None
    assert run(families_store.set_registry("audit"))["status"] == "archived"
    assert run(families_store.set_registry("nope", status="active")) is None
    # новая семья: реестр из spec, статус по умолчанию
    run(families_store.save("sales", {"title": "Продажи", "head_sub": "u9"}))
    assert (families_store._MEM["sales"]["head_sub"], families_store._MEM["sales"]["status"]) == ("u9", "active")
    # subjects.departments отдаёт поля реестра
    d = {x["id"]: x for x in run(subjects.departments())}
    assert (d["audit"]["status"], d["audit"]["hr_key"], d["sales"]["head_sub"], d["sales"]["hr_key"]) == \
        ("archived", "Аудит", "u9", None)


def run_pg(body):
    """Всё в одном цикле событий: пул привязан к циклу; на Windows psycopg нужен селекторный цикл."""
    from server import db
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    async def go():
        pool = await db.init_pool()
        try:
            await families_store.init()
            async with pool.connection() as c:
                await c.execute("TRUNCATE kb_collection_grants, families RESTART IDENTITY")
            await families_store.init()  # идемпотентно: повторные ALTER и индекс не падают
            await body(pool)
        finally:
            await db.close_pool()
    asyncio.run(go())


@pytest.fixture
def pg_(request):
    _pg_dsn(request, PG_DSN)
    families_store._MEM.clear()
    yield
    families_store._MEM.clear()


@pg
@pytest.mark.usefixtures("pg_")
def test_pg_реестр_отдела():
    from psycopg.errors import UniqueViolation

    async def body(pool):
        f = await families_store.save("audit", {"title": "Аудит", "head_sub": "u1", "hr_key": "Аудит"}, builtin=True)
        assert (f["head_sub"], f["status"], f["hr_key"]) == ("u1", "active", "Аудит")
        # обновление из конструктора семьи реестр не трогает
        f = await families_store.save("audit", {"title": "Аудит 2", "members": {}}, editor="u2", builtin=True)
        assert (f["title"], f["head_sub"], f["hr_key"]) == ("Аудит 2", "u1", "Аудит")
        f = await families_store.set_registry("audit", status="archived", hr_key=None)
        assert (f["status"], f["hr_key"], f["editor"]) == ("archived", None, "u2")   # editor сид не теряет
        await families_store.save("fin", {"title": "Фин", "hr_key": "Аудит"})
        with pytest.raises(UniqueViolation, match="families_hr_key_uq"):
            await families_store.save("hr", {"title": "Кадры", "hr_key": "Аудит"})
        assert await families_store.get("nope") is None
        rows = await families_store.all()
        assert [x["id"] for x in rows] == ["audit", "fin"] and (rows[0]["status"], rows[1]["hr_key"]) == ("archived", "Аудит")
    run_pg(body)

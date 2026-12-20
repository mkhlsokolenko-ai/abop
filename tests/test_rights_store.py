"""Стор прав (шаг 0 плана прав): память без Postgres и настоящий PostgreSQL.

PG-часть запускается только с `ABOP_TEST_PG_DSN` (локальный или CI-кластер): юнит-тесты на памяти
не видят ни SQL, ни триггер append-only, ни отката транзакции."""
import asyncio
import os
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

from server import config
from server.rights import resolver, store

TODAY = date(2026, 12, 18)
PG_DSN = os.getenv("ABOP_TEST_PG_DSN", "")
DEPT = dict(subject_kind="dept", subject_id="finance", resource_kind="role", resource_id="manager", action="allow",
            source="migration", granted_by="sweeper")
USER_ROW = dict(subject_kind="user", subject_id="iss|u1", resource_kind="system", resource_id="1c", action="write",
                source="admin", basis="приказ 1", granted_by="iss|admin")


def run(coro):
    return asyncio.run(coro)


def _pg_dsn(request, value):
    """settings — frozen dataclass: pg_dsn лежит в экземпляре, правка класса его не меняет,
    а monkeypatch.setattr на экземпляр падает — поэтому object.__setattr__ + возврат финализатором."""
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", value)
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))


@pytest.fixture
def mem(request):
    _pg_dsn(request, "")
    store._MEM.clear()
    store.clear_cache()
    return store


def test_память_выдача_отзыв_уборка_и_ревизия(mem):
    g1 = run(mem.add_grant("acme", **DEPT))
    g2 = run(mem.add_grant("acme", **USER_ROW, till=TODAY + timedelta(days=30)))
    assert g1["id"].startswith("grant-") and g1["state"] == "active" and g1["never"] is True and g1["till"] is None
    assert g2["till"] == TODAY + timedelta(days=30) and g2["never"] is False
    assert run(mem.revision("acme")) == 2 and run(mem.revision("other")) == 0
    assert [g["id"] for g in run(mem.list_grants("acme"))] == [g1["id"], g2["id"]]
    assert [g["id"] for g in run(mem.list_grants("acme", resource_kind="role", state="active"))] == [g1["id"]]
    q = dict(kind="user", subject_id="iss|u1", dept_ids=["finance"], roles=["analyst"], today=TODAY)
    e = run(mem.effective("acme", **q))
    assert e.level == "analyst" and e.ceiling == "manager" and e.revision == 2   # потолок уровня — не выдача
    assert resolver.check(e, "write", "system", "1c").code == "ceiling"           # ресурса нет в потолке отдела
    assert resolver.check(e, "read", "dept", "audit").code == "no_dept"
    # отзыв: только действующей строки, повторно — None; эффект пересчитан по новой ревизии
    r = run(mem.revoke("acme", g2["id"], by="iss|admin", reason="ошибка", actor_sub="iss|admin"))
    assert r["state"] == "revoked" and r["revoked_by"] == "iss|admin" and r["revoke_reason"] == "ошибка"
    assert run(mem.revoke("acme", g2["id"], by="x")) is None
    assert run(mem.revision("acme")) == 3
    e2 = run(mem.effective("acme", **q))
    assert e2.revision == 3 and e2.level == "analyst"
    # уборка срока: истёкшие — в expired, ревизия и аудит; повторно — пусто
    g3 = run(mem.add_grant("acme", **{**USER_ROW, "resource_id": "sap"}, till=TODAY - timedelta(days=1)))
    assert run(mem.expire_due("acme", today=TODAY)) == [g3["id"]]
    assert run(mem.expire_due("acme", today=TODAY)) == []
    assert run(mem.revision("acme")) == 5
    assert [g["state"] for g in run(mem.list_grants("acme", state="expired"))] == ["expired"]
    assert [a["action"] for a in run(mem.list_audit("acme"))] == ["expire", "grant", "revoke", "grant", "grant"]
    assert run(mem.list_audit("acme", limit=2))[1]["action"] == "grant"


def test_проверки_при_выдаче(mem):
    kw = {**USER_ROW, "source": "migration", "basis": None}
    for patch, msg in [({"resource_kind": "gadget"}, "реестра"), ({"never": False, "source": "admin"}, "срок"),
                       ({"source": "admin", "till": TODAY}, "основание"), ({"source": "request", "till": TODAY}, "основание"),
                       ({"resource_kind": "role", "resource_id": "admin"}, "admin"),
                       ({"subject_kind": "org"}, "subject_id"), ({"action": "fly"}, "action"),
                       ({"resource_id": ""}, "resource_id")]:
        with pytest.raises(ValueError, match=msg):
            run(mem.add_grant("acme", **{**kw, **patch}))
    assert run(mem.revision("acme")) == 0 and run(mem.list_grants("acme")) == []
    with pytest.raises(ValueError, match="незнакомым"):
        run(mem.list_grants("acme", nope=1))
    with pytest.raises(ValueError, match="не из"):
        run(mem.audit("acme", actor_sub="a", action="fly"))
    assert run(mem.audit("acme", actor_sub="a", action="gate_switch", gate="G1")) == 1
    assert run(mem.revision("acme")) == 0  # аудит сам по себе прав не меняет


def test_изоляция_арендаторов_и_отбор_слоёв(mem):
    run(mem.add_grant("a", subject_kind="org", subject_id="", resource_kind="system", resource_id="1c",
                      action="allow", source="seed", granted_by="s"))
    run(mem.add_grant("b", subject_kind="dept", subject_id="finance", resource_kind="system", resource_id="1c",
                      action="deny", source="seed", granted_by="s"))
    run(mem.add_grant("a", subject_kind="role", subject_id="manager", resource_kind="system", resource_id="1c",
                      action="read", source="seed", granted_by="s", dept_id="finance"))
    run(mem.add_grant("a", subject_kind="user", subject_id="iss|u1", resource_kind="dept", resource_id="audit",
                      action="read", source="admin", basis="b", granted_by="adm", till=TODAY + timedelta(days=30)))
    run(mem.add_grant("a", subject_kind="user", subject_id="iss|u2", resource_kind="system", resource_id="1c",
                      action="allow", source="admin", basis="b", granted_by="adm", till=TODAY + timedelta(days=30)))
    assert len(run(mem.list_grants("a"))) == 4 and len(run(mem.list_grants("b"))) == 1
    kinds = sorted(r["subject_kind"] for r in run(mem.rows_for("a", "user", "iss|u1", ["finance"], ["manager"])))
    assert kinds == ["org", "role", "user"]
    ea = run(mem.effective("a", kind="user", subject_id="iss|u1", dept_ids=["finance"], roles=["manager"], today=TODAY))
    assert resolver.check(ea, "read", "system", "1c").code == "ok" and ea.depts == ["finance", "audit"]
    eb = run(mem.effective("b", kind="user", subject_id="iss|u1", dept_ids=["finance"], roles=["manager"], today=TODAY))
    assert resolver.check(eb, "read", "system", "1c").code == "denied"
    # ключ кэша содержит арендатора — эффекты не смешиваются
    assert ea is not eb


def test_кэш_эффекта_по_ревизии(mem):
    run(mem.add_grant("acme", subject_kind="org", subject_id="", resource_kind="system", resource_id="1c",
                      action="allow", source="seed", granted_by="s"))
    q = dict(kind="user", subject_id="iss|u1", dept_ids=["finance"], roles=["analyst"], today=TODAY)
    e1 = run(mem.effective("acme", **q))
    e2 = run(mem.effective("acme", **q))
    assert e1 is e2 and e1.key[3] == 1 and e1.key[0] == "acme"
    assert run(mem.effective("acme", **{**q, "roles": ["manager"]})) is not e1    # другой отпечаток ролей
    assert run(mem.effective("acme", **{**q, "dept_ids": []})) is not e1          # и отделов
    run(mem.add_grant("acme", subject_kind="dept", subject_id="finance", resource_kind="system", resource_id="1c",
                      action="narrow", source="admin", basis="b", granted_by="adm", scope={"ops": ["read"]},
                      till=TODAY + timedelta(days=30)))
    e4 = run(mem.effective("acme", **q))
    assert e4 is not e1 and e4.revision == 2 and e4.res[("system", "1c")]["scope"] == {"ops": ["read"]}
    store._CACHE[e4.key] = (store._CACHE[e4.key][0] - store.TTL - 1, e4)
    assert run(mem.effective("acme", **q)) is not e4                              # протух по TTL


pg = pytest.mark.skipif(not PG_DSN, reason="ABOP_TEST_PG_DSN не задан — нужен настоящий PostgreSQL")


@pytest.fixture
def pg_(request):
    _pg_dsn(request, PG_DSN)
    store.clear_cache()
    yield


def run_pg(body):
    """Всё в одном цикле событий: пул привязан к циклу, в котором открыт; на Windows psycopg нужен
    селекторный цикл (ProactorEventLoop с ним не работает)."""
    from server import db
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    async def go():
        pool = await db.init_pool()
        try:
            await store.init()
            async with pool.connection() as c:   # чистый лист: тесты не зависят друг от друга
                await c.execute("TRUNCATE rights_grants, rights_requests, rights_audit, rights_subjects, "
                                "rights_meta, rights_shadow, rights_notify RESTART IDENTITY")
            await store.init()  # идемпотентно
            await body(pool)
        finally:
            await db.close_pool()
            store.clear_cache()
    asyncio.run(go())


async def _q(pool, sql):
    async with pool.connection() as c:
        return (await (await c.execute(sql)).fetchall())


@pg
@pytest.mark.usefixtures("pg_")
def test_pg_схема_выдача_и_эффект():
    async def body(pool):
        tables = [t[0] for t in await _q(pool, "SELECT table_name FROM information_schema.tables "
                                             "WHERE table_name ~ '^rights_' ORDER BY 1")]
        assert tables == ["rights_audit", "rights_grants", "rights_meta", "rights_notify", "rights_requests",
                          "rights_shadow", "rights_subjects"]
        assert [t[0] for t in await _q(pool, "SELECT tgname FROM pg_trigger WHERE tgrelid = 'rights_audit'::regclass")] \
            == ["rights_audit_ro"]
        g1 = await store.add_grant("acme", **DEPT)
        await store.add_grant("acme", subject_kind="dept", subject_id="finance", resource_kind="models",
                              resource_id="", action="allow", source="migration", granted_by="s",
                              scope={"list": ["a", "b", "c"]})
        g2 = await store.add_grant("acme", subject_kind="user", subject_id="iss|u1", resource_kind="models",
                                   resource_id="", action="allow", source="admin", basis="приказ",
                                   granted_by="iss|admin", scope={"list": ["a", "b"]},
                                   till=TODAY + timedelta(days=7), request_id="req-1")
        assert g1["id"].startswith("grant-") and g2["till"] == TODAY + timedelta(days=7)
        rows = await store.list_grants("acme", subject_kind="user")
        assert len(rows) == 1 and rows[0]["id"] == g2["id"] and rows[0]["scope"] == {"list": ["a", "b"]}
        assert rows[0]["till"] == TODAY + timedelta(days=7) and rows[0]["never"] is False
        assert rows[0]["granted_at"].tzinfo is not None and rows[0]["request_id"] == "req-1"
        assert await store.revision("acme") == 3 and await store.revision("ghost") == 0
        fetched = await store.rows_for("acme", "user", "iss|u1", ["finance"], ["manager"])
        assert sorted(r["subject_kind"] for r in fetched) == ["dept", "dept", "user"]
        assert [r["id"] for r in await store.rows_for("acme", "user", "iss|u1", [], [])] == [g2["id"]]  # без отдела и ролей — только свои строки
        e = await store.effective("acme", kind="user", subject_id="iss|u1", dept_ids=["finance"], roles=["analyst"],
                                  today=TODAY)
        assert e.level == "analyst" and e.ceiling == "manager" and e.revision == 3 and e.key is not None
        assert resolver.check(e, "read", "models", "", item="a").code == "ok"
        assert resolver.check(e, "read", "models", "", item="c").code == "narrowed_out"
        assert [a["action"] for a in await store.list_audit("acme")] == ["grant", "grant", "grant"]
        assert (await store.list_audit("acme"))[-1]["after"]["id"] == g1["id"]
        assert len(await _q(pool, "SELECT id FROM rights_grants")) == 3  # DDL и записи пережили возврат в пул
    run_pg(body)


@pg
@pytest.mark.usefixtures("pg_")
def test_pg_аудит_append_only_и_срок_в_check():
    async def body(pool):
        await store.add_grant("acme", **DEPT)
        import psycopg
        with pytest.raises(psycopg.errors.RestrictViolation):
            await _q(pool, "UPDATE rights_audit SET reason='x'")
        with pytest.raises(psycopg.errors.RestrictViolation):
            await _q(pool, "DELETE FROM rights_audit")
        with pytest.raises(psycopg.errors.CheckViolation):  # ни till, ни never
            await _q(pool, "INSERT INTO rights_grants (id, tenant, subject_kind, resource_kind, resource_id, action, "
                           "source, granted_by, never) VALUES ('g', 'acme', 'org', 'system', 'x', 'allow', 'seed', "
                           "'a', false)")
        assert len(await store.list_audit("acme")) == 1
    run_pg(body)


@pg
@pytest.mark.usefixtures("pg_")
def test_pg_транзакция_целиком():
    async def body(pool):
        real = await store.add_grant("acme", **DEPT)
        row = {**real, "id": "grant-deadbeef01"}
        async with pool.connection() as c:
            with pytest.raises(RuntimeError):
                async with c.transaction():
                    await store._insert_grant(c, row)
                    await store._bump_revision(c, "acme")
                    raise RuntimeError("упало посреди выдачи")
        assert await store.revision("acme") == 1            # ревизия откатилась вместе со строкой
        assert [g["id"] for g in await store.list_grants("acme")] == [real["id"]]
    run_pg(body)


@pg
@pytest.mark.usefixtures("pg_")
def test_pg_отзыв_и_уборка():
    async def body(pool):
        g = await store.add_grant("acme", **{**USER_ROW, "till": TODAY - timedelta(days=1)})
        g2 = await store.add_grant("acme", **{**USER_ROW, "resource_id": "sap"}, till=TODAY + timedelta(days=30))
        r = await store.revoke("acme", g2["id"], by="adm", reason="err", actor_sub="iss|admin")
        assert r["state"] == "revoked" and r["revoked_by"] == "adm" and r["revoked_at"] is not None
        assert await store.revoke("acme", g2["id"], by="adm") is None
        assert await store.expire_due("acme", today=TODAY) == [g["id"]]
        assert await store.expire_due("acme", today=TODAY) == []
        assert await store.revision("acme") == 4
        assert sorted(x["state"] for x in await store.list_grants("acme")) == ["expired", "revoked"]
        assert [a["action"] for a in await store.list_audit("acme")] == ["expire", "revoke", "grant", "grant"]
        assert (await store.list_audit("acme"))[0]["before"]["state"] == "active"
        assert (await store.list_audit("acme"))[1]["actor_sub"] == "iss|admin"
        e = await store.effective("acme", kind="user", subject_id="iss|u1", dept_ids=["finance"], roles=["admin"],
                                  today=TODAY)
        assert e.res == {}                                    # истёкшее, отозванное — не действует
    run_pg(body)


@pg
@pytest.mark.usefixtures("pg_")
def test_pg_тень_гейтов():
    async def body(pool):
        old = datetime.now(timezone.utc) - timedelta(days=40)
        a = await store.shadow_add("acme", gate="dept", subject_id="u2", resource_kind="dept", resource_id="finance",
                                   action="read", legacy=True, verdict=False, code="no_dept", revision=3)
        b = await store.shadow_add("acme", gate="level", subject_id="u9", resource_kind="role",
                                   resource_id="manager", action="allow", legacy=False, verdict=True, code="ok",
                                   revision=3, ts=old)
        await store.shadow_add("other", gate="dept", subject_id="zz", legacy=False, verdict=False, code="no_grant")
        assert (a, b) == (1, 2)
        rows = await store.shadow_rows("acme")
        assert [(r["id"], r["gate"], r["subject_kind"], r["code"], r["legacy"], r["verdict"], r["dept_id"])
                for r in rows] == [(2, "level", "user", "ok", False, True, None),
                                   (1, "dept", "user", "no_dept", True, False, None)]
        assert rows[0]["ts"].tzinfo is not None and rows[0]["ts"] >= old and rows[0]["revision"] == 3
        assert [r["id"] for r in await store.shadow_rows("acme", gate="dept")] == [1]
        assert [r["id"] for r in await store.shadow_rows("acme", since=old + timedelta(days=1))] == [1]
        assert [r["id"] for r in await store.shadow_rows("acme", limit=1)] == [2]
        assert await store.shadow_prune("acme", days=30) == 1 and await store.shadow_prune("acme", days=30) == 0
        assert [r["id"] for r in await store.shadow_rows("acme")] == [1]        # чужой арендатор не тронут
        assert len(await store.shadow_rows("other")) == 1
    run_pg(body)


@pg
@pytest.mark.usefixtures("pg_")
def test_pg_аутбокс_уведомлений():
    """`rights_notify` (шаг 5): dedup — частичный уникальный индекс (пропущенная вставка сжигает id
    последовательности — поэтому адресация по возвращённым id), чтение адресата, отметка, уборка."""
    async def body(pool):
        kw = dict(to_sub="iss|u1", event="revoked", flag="rights", text="отозвано")
        first = await store.notify_add("acme", dedup="revoked:g1", **kw)
        assert await store.notify_add("acme", dedup="revoked:g1", **kw) is None       # тот же dedup — не пишется
        second = await store.notify_add("acme", **kw)                                 # без dedup — каждая запись своя
        b = await store.notify_add("acme", to_sub="iss|u2", event="request_open", flag="decisions", text="заявка",
                                   payload={"request_id": "req-1"}, subject_kind="user", subject_id="iss|u1")
        assert (first, second, b) == (1, 3, 4)
        assert await store.notify_add("other", dedup="revoked:g1", **kw) == 5        # dedup — в границах арендатора
        assert [r["id"] for r in await store.notify_pending("acme", to_sub="iss|u1")] == [first, second]
        assert [r["id"] for r in await store.notify_pending("acme", to_sub="iss|u1", limit=1)] == [first]
        assert await store.notify_pending("acme", to_sub="iss|zz") == []
        assert await store.notify_sent("acme", ids=[first, b, 99], to_sub="iss|u1") == 1  # чужая и несуществующая не считаются
        assert [r["id"] for r in await store.notify_pending("acme", to_sub="iss|u1")] == [second]
        row = await _q(pool, f"SELECT sent_at IS NOT NULL, payload->>'request_id', flag FROM rights_notify "
                             f"WHERE tenant='acme' AND id IN ({first}, {b}) ORDER BY id")
        assert [(bool(r[0]), r[1], r[2]) for r in row] == [(True, None, "rights"), (False, "req-1", "decisions")]
        assert await store.notify_sent("acme", ids=[first]) == 0                      # уже отправлено
        async with pool.connection() as c:
            await c.execute(f"UPDATE rights_notify SET created = now() - interval '40 days' WHERE id = {second}")
        assert await store.notify_prune("acme", days=30) == 1 and await store.notify_prune("acme", days=30) == 0
        assert len(await _q(pool, "SELECT 1 FROM rights_notify WHERE tenant='other'")) == 1
    run_pg(body)

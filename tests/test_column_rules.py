import asyncio
import os
from uuid import uuid4

import pytest
from fastapi import HTTPException


def test_память_версии_и_изоляция(monkeypatch):
    dsn = os.getenv('ABOP_COLUMN_TEST_DSN')
    if not dsn:
        pytest.skip('нужен изолированный PostgreSQL')
    from server import column_rules as rules, db, tenancy
    from server.config import settings
    assert db._pool is None and dsn.endswith('/column_test')
    old = settings.pg_dsn
    object.__setattr__(settings, 'pg_dsn', dsn)

    async def check():
        tenant = 'test-' + uuid4().hex[:12]
        admin = dict(sub='admin', level='admin', tenant=tenant)
        user = dict(sub='user', level='analyst', tenant=tenant)
        rule = dict(layout='schema', recipe='bank', field='Дата', number=2, label='Дата операции')
        try:
            await rules.init()
            await rules.init()
            with tenancy.с_арендатором(tenant):
                await rules.сохранить('user', [rule])
                v = (await rules.активные('user'))['schema']['version']
                assert not await rules.активные('other')
                with pytest.raises(HTTPException) as err:
                    await rules.изменить(user, v, 'publish')
                assert err.value.status_code == 403
                shared = await rules.изменить(admin, v, 'publish')
                assert (await rules.активные('other'))['schema']['version'] == shared
                await rules.сохранить('user', [dict(rule, number=3)])
                assert (await rules.активные('user'))['schema']['number'] == 2
                with pytest.raises(HTTPException) as err:
                    await rules.изменить(user, v, 'revoke')
                assert err.value.status_code == 409
                await rules.изменить(admin, shared, 'revoke')
                assert not await rules.активные('other')
                latest = (await rules.активные('user'))['schema']
                assert latest['number'] == 3
                await rules.изменить(user, latest['version'], 'revoke')
                assert not await rules.активные('user')
                assert len(await rules.история(user)) == 5
            with tenancy.с_арендатором('another'):
                assert not await rules.история(admin)
                assert not rules.админ(admin)
        finally:
            await db.close_pool()

    loop = asyncio.SelectorEventLoop()
    try:
        loop.run_until_complete(check())
    finally:
        loop.close()
        object.__setattr__(settings, 'pg_dsn', old)

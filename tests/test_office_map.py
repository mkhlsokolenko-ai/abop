import asyncio
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from scripts import office_sync as sync
from server.routes import office_map as m


def test_ice():
    assert [m.calculate_ice(x) for x in (None, [1,1,1,3], [3,2,3,2], [3,3,3,1])] == [0, 0.3, 5, 9]


def test_sync(tmp_path):
    p = tmp_path / 'session-20261222-1523.md'
    text = ''.join('## ' + s + '\n' for s in sync.SECTIONS)
    p.write_text(text + '- [NEW] Test | reason', 'utf8')
    a, = sync.events(tmp_path, p)
    assert a['why'] == 'reason' and a == next(sync.events(tmp_path, p))
    m.Event(**a)
    p.write_text(text + '- [NEW] token=private', 'utf8')
    with pytest.raises(ValueError):
        list(sync.events(tmp_path, p))
    assert sync.definitions('def a(): pass') == sync.definitions('# comment\ndef a(): pass')


def test_access(monkeypatch):
    monkeypatch.setenv('ABOP_OFFICE_EDITORS', 'owner')
    app = FastAPI()
    app.include_router(m.router)
    app.dependency_overrides[m.deps.user] = lambda: {'sub': 'owner', 'dev': True}
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://test') as client:
            assert (await client.get('/api/office-map')).status_code == 403
            assert 'id="roadmap-data">null<' in (await client.get('/office-map')).text
    loop = asyncio.SelectorEventLoop()
    try:
        loop.run_until_complete(run())
    finally:
        loop.close()


@pytest.mark.skipif(not os.getenv('ABOP_TEST_PG_DSN'), reason='Requires PostgreSQL')
def test_ledger(monkeypatch):
    assert sum(r.path == '/api/office-map/plan' for r in m.router.routes) == 1
    from psycopg_pool import AsyncConnectionPool
    monkeypatch.setenv('ABOP_OFFICE_EXECUTION_SOURCE', 'local')
    monkeypatch.setenv('ABOP_OFFICE_EDITORS', 'owner')
    monkeypatch.setenv('ABOP_OFFICE_AGENTS', 'collector')
    app = FastAPI()
    app.include_router(m.router)
    app.dependency_overrides[m.identity] = lambda: 'owner'
    url = '/api/office-map'
    async def run():
        schema = 'office_test_' + uuid4().hex
        async with AsyncConnectionPool(os.environ['ABOP_TEST_PG_DSN'], min_size=1, max_size=3, open=False) as pool:
            @asynccontextmanager
            async def conn():
                async with pool.connection() as c:
                    await c.execute('SET LOCAL search_path TO ' + schema)
                    yield c
            monkeypatch.setattr(m.db, '_conn', conn)
            async with pool.connection() as c:
                await c.execute('CREATE SCHEMA ' + schema)
            try:
                await m.init()
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://test') as client:
                    seed = dict(version=1, geo={}, history=[], items=[dict(id='A01', title='T', horizon='H1', priority='P1', track='Test', status='planned')])
                    assert (await client.post(url+'/import', json=seed)).status_code == 200
                    assert (await client.post(url+'/import', json=seed)).status_code == 409
                    saved = (await client.get(url)).json()
                    view = (await client.get(url+'/execution')).json()
                    assert 'G01' in view['links']['A01']['tasks']
                    assert (await client.get(url)).json() == saved
                    event = dict(key='a'*64, target='NEW', title='New', why='reason', at='now', evidence=[])
                    assert (await client.post(url+'/events', json=event)).status_code == 403
                    app.dependency_overrides[m.identity] = lambda: 'collector'
                    assert (await client.get(url)).status_code == 403
                    assert (await client.post(url+'/plan', json=dict(version=1, capacity=2))).status_code == 403
                    a,b = await asyncio.gather(*(client.post(url+'/events', json=event) for _ in range(2)))
                    assert a.json() == b.json() and a.json()['version'] == 2
                    app.dependency_overrides[m.identity] = lambda: 'owner'
                    item = (await client.get(url)).json()['items'][-1]
                    assert item['status'] == 'idea' and not item['ice']
                    change = dict(version=2, item=dict(item, status='planned'))
                    assert (await client.patch(url,json=change)).status_code == 422
                    change['item'].update(ice=[3,3,3,1],deps=[item['id']])
                    assert (await client.patch(url,json=change)).status_code == 422
                    change['item']['deps'] = ['A01']
                    results = await asyncio.gather(*(client.patch(url,json=change) for _ in range(2)))
                    assert sorted(r.status_code for r in results) == [200,409]
                    state = (await client.get(url)).json()
                    assert state['items'][-1]['score'] == 9 and len(state['history']) == 3
                    from cli import ape
                    calls = []
                    monkeypatch.setattr(ape, 'REDMINE_PROJECT', 'test')
                    monkeypatch.setattr(ape, 'REDMINE_API_KEY', 'mock')
                    monkeypatch.setattr(ape, '_t_redmine_create_issue', lambda args: calls.append(args) or 'задача создана в Redmine: #12')
                    req = dict(id=item['id'], version=3, confirm=True)
                    assert (await client.post(url+'/redmine', json=req)).status_code == 422
                    change['version'] = 3
                    change['item']['acceptance'] = 'Check'
                    assert (await client.patch(url,json=change)).status_code == 200
                    req['version'] = 4
                    assert (await client.post(url+'/redmine', json=dict(req, include_plan=True))).status_code == 422
                    assert not calls
                    assert (await client.post(url+'/redmine', json=req)).json() == {'issue': 12}
                    req['version'] = 6
                    assert (await client.post(url+'/redmine', json=req)).status_code == 409
                    assert len(calls) == 1 and calls[0]['project'] == 'test' and 'План работ' not in calls[0]['description']
                    plan_req = dict(version=6, capacity=1)
                    assert (await client.post(url+'/plan', json=dict(plan_req, version=5))).status_code == 409
                    assert (await client.post(url+'/plan', json=dict(plan_req, capacity=0))).status_code == 422
                    root = dict(seed['items'][0], ice=[2,2,2,2], acceptance='Open\nSave')
                    assert (await client.patch(url, json=dict(version=6, item=root))).status_code == 200
                    plan = (await client.post(url+'/plan', json=dict(plan_req, version=7))).json()
                    assert [e['id'] for e in plan['excluded']] == [item['id']]
                    epic, = plan['sprints'][0]
                    assert epic['dispatchable'] and epic['tasks'][1:3] == ['Проверка: Open', 'Проверка: Save']
                    send = dict(id='A01', version=7, include_plan=True, confirm=True)
                    assert (await client.post(url+'/redmine', json=dict(send, confirm=False))).status_code == 422
                    assert (await client.post(url+'/redmine', json=send)).json() == {'issue': 12}
                    assert len(calls) == 2 and all(t in calls[-1]['description'] for t in epic['tasks'])
            finally:
                async with pool.connection() as c:
                    await c.execute('DROP SCHEMA ' + schema + ' CASCADE')
    loop = asyncio.SelectorEventLoop()
    try:
        loop.run_until_complete(run())
    finally:
        loop.close()


def test_sprints():
    def item(key, deps=(), ice=(3,3,3,1), status='planned'):
        return dict(id=key, title=key, status=status, ice=ice, acceptance='OK',
                    priority='P1', track='Test', deps=list(deps))
    items = [item('B', ['A']), item('A', ice=(2,2,2,2)), item('C'), item('D', ice=None),
             item('E', ['D']), item('F', status='done'), item('G', ['F'])]
    result = m.plan_sprints(items, set(), 2)
    assert [[x['id'] for x in group] for group in result['sprints']] == [['C','G'],['A'],['B']]
    assert result['sprints'][0][1]['dispatchable'] and not result['sprints'][2][0]['dispatchable']
    assert [x['id'] for x in result['excluded']] == ['D', 'E']

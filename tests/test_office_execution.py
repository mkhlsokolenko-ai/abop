"""Office editor view of the Git queue. All network traffic is simulated."""
import asyncio
import json
import shutil

import httpx
import pytest
from fastapi import FastAPI

from docs.execution import progress
from server import office_execution as ex
from server.routes import office_map as m

PROOF = dict(owner='author', reviewer='reviewer', revision='abcd', evidence='test')


def test_crosswalk():
    data = ex.project(changes={})
    assert len(data['items']) == 89
    assert len(data['links']) == 58
    assert len(data['gaps']) == 43
    assert len({g['epic'] for g in data['gaps']}) == 11
    assert all(g['owner'] and data['items'][g['id']]['assigned'] == g['owner'] for g in data['gaps'])
    assert data['links']['A01']['tasks'] == ['G01', 'V01']
    for code in ('C02', 'D04'):
        assert data['links'][code]['tasks'] == [f'OFF-{code}-0{i}' for i in range(1, 5)]
    assert 'C02' in data['items'] and 'D04' not in data['items']
    assert [t['id'] for t in data['items'].values() if t['ready']] == ['G01']


def test_independent_assignments(tmp_path):
    for name in ('board.csv', 'tasks.json', 'Office.md'):
        shutil.copy(ex.ROOT / name, tmp_path)
    shutil.copytree(ex.ROOT / 'office', tmp_path / 'office')
    key = 'OFF-C02-01'
    with pytest.raises(ValueError):
        progress.update(tmp_path, key, 'ACTIVE', PROOF)
    for k in ('G01', 'G02'):
        progress.update(tmp_path, k, 'DONE', PROOF)
    assert ex.project(tmp_path)['items'][key]['ready']
    progress.update(tmp_path, key, 'ACTIVE', {'owner': 'iam-architect'})
    progress.update(tmp_path, 'OFF-D04-01', 'ACTIVE', {'owner': 'product-architect'})
    assert (tmp_path / 'progress/office/OFF-C02-01.json').is_file()
    assert len(progress.snapshot(tmp_path)) == 81
    assert len(progress.snapshot(tmp_path, extended=True)) == 89
    with pytest.raises(ValueError):
        progress.update(tmp_path, key, 'DONE', dict(PROOF, reviewer='author'))
    assert ex.project(tmp_path)['items'][key]['status'] == 'ACTIVE'
    progress.update(tmp_path, key, 'DONE', PROOF)
    assert ex.project(tmp_path)['items'][key]['status'] == 'DONE'
    assert ex.project(tmp_path)['items']['C02']['status'] == 'TODO'


def test_access(monkeypatch):
    monkeypatch.setenv('ABOP_OFFICE_EDITORS', 'owner')
    monkeypatch.setenv('ABOP_OFFICE_AGENTS', 'collector')
    monkeypatch.setenv('ABOP_OFFICE_EXECUTION_SOURCE', 'local')
    app = FastAPI()
    app.include_router(m.router)
    url = '/api/office-map/execution'

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://test') as client:
            app.dependency_overrides[m.identity] = lambda: 'collector'
            for path in (url, url + '?diagram=true'):
                assert (await client.get(path)).status_code == 403
            app.dependency_overrides[m.identity] = lambda: 'owner'
            r = await client.get(url)
            assert len(r.json()['items']) == 89 and 'no-store' in r.headers['cache-control']
            diagram = await client.get(url + '?diagram=true')
            assert diagram.headers['content-type'].startswith('text/plain')
            assert 'abop:execution' in diagram.text

    asyncio.run(run())


def test_main_updates_and_stale_failover(monkeypatch):
    base = {k: ex._blob((ex.ROOT / k).read_bytes()) for k in ('Office.md', 'board.csv', 'tasks.json')}
    base.update(office='a'*40, progress='b'*40)
    bodies = {'G01.json': json.dumps(dict(PROOF, status='DONE')).encode(),
              'G02.json': json.dumps(dict(PROOF, status='DONE', revision='next')).encode(),
              'office/OFF-C02-01.json': b'{"status":"ACTIVE","owner":"iam-architect"}'}
    requests = []
    broken = False

    def serve(req):
        url = str(req.url)
        requests.append(url)
        assert req.method == 'GET' and 'authorization' not in req.headers
        if url == ex.API + '/contents/docs/execution?ref=main':
            return httpx.Response(200, json=[dict(name=k, sha=v) for k, v in base.items()])
        if url == ex.API + '/git/trees/' + base['office']:
            files = [dict(path=p, sha=ex._blob((ex.ROOT / 'office' / p).read_bytes()))
                     for p in ('gaps.json', 'work.json')]
            return httpx.Response(200, json=dict(sha=base['office'], tree=files))
        if url == ex.API + '/git/trees/' + base['progress'] + '?recursive=1':
            files = [dict(path=k, sha=ex._blob(v), mode='100644', size=len(v)) for k, v in bodies.items()]
            return httpx.Response(200, json=dict(sha=base['progress'], tree=files))
        body = bodies[req.url.path.split('/progress/')[1]]
        return httpx.Response(200, content=b'{}' if broken else body)

    client = httpx.AsyncClient
    monkeypatch.setattr(ex.httpx, 'AsyncClient', lambda **kw: client(transport=httpx.MockTransport(serve), **kw))
    monkeypatch.setenv('ABOP_OFFICE_EXECUTION_SOURCE', 'main')
    monkeypatch.setattr(ex, '_last', {})
    monkeypatch.setattr(ex, '_files', {})
    monkeypatch.setattr(ex, '_again', 0)
    monkeypatch.setattr(ex, '_refresh', asyncio.Lock())

    async def run():
        nonlocal broken
        first = await ex.current()
        assert first['source'] == 'main'
        assert first['items']['OFF-C02-01']['status'] == 'ACTIVE'
        count = len(requests)
        await ex.current()
        assert len(requests) == count
        ex._again = 0
        bodies['office/OFF-C02-01.json'] = b'{"status":"REVIEW","owner":"iam-architect"}'
        broken = True
        stale = await ex.current()
        assert stale['stale'] and stale['items']['OFF-C02-01']['status'] == 'ACTIVE'
        broken = False
        ex._again = 0
        latest = await ex.current()
        assert not latest.get('stale') and latest['items']['OFF-C02-01']['status'] == 'REVIEW'
        base['tasks.json'] = 'f' * 40
        ex._again = 0
        assert (await ex.current())['stale']

    asyncio.run(run())


def test_ownership():
    import csv
    import re
    with (ex.ROOT / 'office/writers.csv').open(encoding='utf-8') as f:
        rows = list(csv.DictReader(f, delimiter=';'))
    owners = {r['path']: r['writer'] for r in rows}
    assert len(owners) == len(rows) and all(owners.values())
    with (ex.ROOT / 'sources/RELEASE_77.csv').open(encoding='utf-8-sig') as f:
        for row in csv.DictReader(f, delimiter=';'):
            assert owners[row['path']] == row['writer']
    patch = (ex.ROOT / 'sources/kb/ABOP.patch').read_text('utf-8')
    paths = re.findall(r'^\+\+\+ b/([^\n]+)', patch, re.M)
    assert len(paths) == 12 and set(paths) == {r['path'] for r in rows if r['source'] == 'PATCH'}
    for t in progress.program():
        k = t['id']
        if k[0] in 'IHW':
            for path in t['scope'].rstrip('.').split(', ') + ['tests/business/' + k + '/']:
                assert owners[path] == k[0]

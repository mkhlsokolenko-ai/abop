"""Read-only projection of the ABOP execution package. Never send Office data to GitHub."""
import asyncio
import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1] / 'docs/execution'
API = 'https://api.github.com/repos/mkhlsokolenko-ai/abop'
RAW = 'https://raw.githubusercontent.com/mkhlsokolenko-ai/abop/main/docs/execution/progress'
_refresh = asyncio.Lock()
_last = {}
_files = {}
_again = 0


def _blob(data):
    return hashlib.sha1(f'blob {len(data)}\0'.encode() + data, usedforsecurity=False).hexdigest()


def project(root=ROOT, changes=None):
    from docs.execution import progress
    tasks = progress.program(root)
    rows = {r['id']: r for r in progress.snapshot(root, changes, extended=True)}
    gaps = json.loads((root / 'office/gaps.json').read_text('utf8'))
    assigned = {g['id']: g for g in gaps}
    links = {}
    linked = set()
    for block in (root / 'Office.md').read_text('utf8').split('\n## ')[1:]:
        title, _, tail = block.partition('\n')
        key, name = title.split(' · ', 1)
        if key in links or 'Связи с планом —' not in tail:
            raise ValueError('Invalid Office index')
        refs = tail.split('Связи с планом —', 1)[1].strip()
        ids = [s.strip() for s in refs.split(',') if s.strip()]
        links[key] = dict(title=name, tasks=ids)
        linked.update(ids)
    for t in tasks:
        if 'office' in t:
            links[t['office']]['tasks'].append(t['id'])
            linked.add(t['id'])
    if len(assigned) != len(gaps) or linked - rows.keys() or rows.keys() - linked != set(assigned):
        raise ValueError('Incomplete or ambiguous Office crosswalk')
    occupied = {t['lock'] for t in tasks if rows[t['id']]['status'] in {'ACTIVE', 'REVIEW'}}
    items = {}
    for t in tasks:
        key = t['id']
        r = rows[key]
        missing = [k for k in t['depends_on'] if rows[k]['status'] != 'DONE']
        reason = r['blocker']
        if r['status'] == 'TODO':
            if missing:
                reason = 'Зависимости · ' + ', '.join(missing)
            elif key in ('W03', 'W04') and not r['permit_ref'].strip():
                reason = 'Нужно разрешение на операцию'
            elif t['lock'] in occupied:
                reason = 'Занят участок ' + t['lock']
        items[key] = dict(id=key, title=t['title'], dod=t['dod'], role=t['role'], stream=t['stream'],
                          priority=t['priority'], rank=t['rank'], urgency=t['urgency'],
                          deps=t['depends_on'], owner=r['owner'], status=r['status'],
                          assigned=assigned.get(key, {}).get('owner') or t.get('assigned') or t['role'],
                          reviewer=r['reviewer'], evidence=r['evidence'], revision=r['revision'],
                          reason=reason, permitted=bool(r['permit_ref'].strip()), ready=r['status'] == 'TODO' and not reason)
    return dict(items=items, links=links, gaps=gaps)


async def _main(client):
    """Check public, fixed paths only. Accept data files matching one Git tree, never Python."""
    async def get(url):
        r = await client.get(url)
        r.raise_for_status()
        return r

    folder = (await get(API + '/contents/docs/execution?ref=main')).json()
    entries = {item['name']: item['sha'] for item in folder}
    for path in ('tasks.json', 'board.csv', 'Office.md'):
        if entries.get(path) != _blob((ROOT / path).read_bytes()):
            raise ValueError('Package differs')
    for name in ('office', 'progress'):
        if name in entries and not re.fullmatch('[a-f0-9]{40}', entries[name]):
            raise ValueError('Bad tree')
    if 'office' not in entries:
        raise ValueError('Office package missing')
    if entries['office'] != _last.get('catalog'):
        sub = (await get(API + '/git/trees/' + entries['office'])).json()
        if sub.get('truncated') or sub['sha'] != entries['office']:
            raise ValueError('Partial catalog')
        hashes = {i['path']: i['sha'] for i in sub['tree']}
        for f in ('gaps.json', 'work.json'):
            if hashes.get(f) != _blob((ROOT / 'office' / f).read_bytes()):
                raise ValueError('Office assignments differ')
    files = {}
    if 'progress' in entries:
        tree = (await get(API + '/git/trees/' + entries['progress'] + '?recursive=1')).json()
        if tree.get('truncated') or tree['sha'] != entries['progress']:
            raise ValueError('Partial history')
        for f in tree['tree']:
            if not f['path'].endswith('.json'):
                continue
            if (not re.fullmatch(r'(?:[A-Z]\d{2}|office/OFF-[A-D]\d{2}-\d{2})\.json', f['path'])
                    or f.get('mode') not in ('100644', '100755') or f.get('size', 0) > 65536
                    or not re.fullmatch('[a-f0-9]{40}', f['sha'])):
                raise ValueError('Invalid path')
            files[f['path']] = f['sha']
    if len(files) > 200:
        raise ValueError('Unexpected number of records')
    cache = {}
    gate = asyncio.Semaphore(5)

    async def read(path, sha):
        if sha in _files:
            cache[sha] = _files[sha]
            return
        async with gate:
            body = (await get(RAW + '/' + path + '?v=' + sha)).content
        if _blob(body) != sha:
            raise ValueError('Mixed revisions')
        cache[sha] = json.loads(body)

    await asyncio.gather(*(read(k, v) for k, v in files.items()))
    result = project(changes={Path(k).stem: cache[v] for k, v in files.items()})
    _files.clear()
    _files.update(cache)
    return dict(**result, catalog=entries['office'], source='main', checked=datetime.now(timezone.utc).isoformat())


async def current():
    global _again, _last
    if os.getenv('ABOP_OFFICE_EXECUTION_SOURCE', 'main') != 'main':
        return dict(**project(), source='local', checked=datetime.now(timezone.utc).isoformat())
    async with _refresh:
        if time.monotonic() >= _again:
            try:
                async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
                    _last = await asyncio.wait_for(_main(client), timeout=22)
            except (ValueError, KeyError, TypeError, AttributeError, OSError, httpx.HTTPError, asyncio.TimeoutError):
                if not _last:
                    _last = dict(**project(), source='local', checked=None)
                _last['stale'] = True
            _again = time.monotonic() + 120
        return _last


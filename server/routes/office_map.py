"""Закрытая карта проекта ABOP. Один журнал на проект, не на арендатора."""
import os
import re
import asyncio
from datetime import datetime, timezone
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from .. import db, deps

router = APIRouter()
HEADERS = {'Cache-Control': 'private, no-store', 'X-Robots-Tag': 'noindex, nofollow'}
ID = Annotated[str, Field(pattern=r'^([A-D][0-9]{2}|I-[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12})$')]
Title = Annotated[str, Field(min_length=1, max_length=350)]
Rating = Annotated[int, Field(ge=1, le=3)]


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True,
                              str_max_length=8000)


class Item(Model):
    id: ID
    title: Title
    horizon: Literal['H1', 'H2', 'H3', 'H4']
    priority: Literal['P0', 'P1', 'P2', 'P3']
    status: Literal['idea', 'planned', 'active', 'review', 'blocked', 'done']
    track: Title
    owner: str = ''
    description: str = ''
    acceptance: str = ''
    notes: str = ''
    deps: list[ID] = Field(default_factory=list, max_length=200)
    links: list[str] = Field(default_factory=list, max_length=100)
    score: float = Field(default=0, ge=0, le=9)
    ice: list[Rating] | None = Field(default=None, min_length=4, max_length=4)


def calculate_ice(ice):
    if not ice:
        return 0
    value, data, readiness, complexity = ice
    return round(value * (data + readiness) * (4 - complexity) / 6, 1)


class Seed(Model):
    version: Literal[1]
    items: list[Item] = Field(min_length=1, max_length=1000)
    history: list = Field(max_length=0)
    geo: dict = Field(max_length=30)


class Change(Model):
    version: int = Field(ge=1)
    item: Item


class Event(Model):
    key: str = Field(pattern='^[0-9a-f]{64}$')
    target: Literal['NEW'] | ID
    title: Title
    why: str = Field(max_length=4000)
    at: str = Field(max_length=64)
    evidence: list[Annotated[str, Field(max_length=500)]] = Field(max_length=100)


def subjects(name):
    return set(os.getenv('ABOP_OFFICE_' + name, '').replace(',', ' ').split())


def identity(request: Request, u: dict = Depends(deps.user)) -> str:
    sub = u.get('sub')
    if (not deps._jwks_url() or not request.headers.get('authorization', '').startswith('Bearer ')
            or not sub or sub == 'dev' or u.get('dev') or u.get('bot_id')):
        raise HTTPException(403, 'Нужна подтверждённая учётная запись')
    return sub


def editor(sub: str = Depends(identity)) -> str:
    if sub not in subjects('EDITORS') or sub in subjects('AGENTS'):
        raise HTTPException(403, 'Нет доступа к карте')
    return sub


def agent(sub: str = Depends(identity)) -> str:
    if not subjects('EDITORS') or sub not in subjects('AGENTS'):
        raise HTTPException(403, 'Нет доступа к подаче свидетельств')
    return sub


async def init():
    if not subjects('EDITORS'):
        return
    async with db._conn() as conn:
        await conn.execute('''CREATE TABLE IF NOT EXISTS office_map (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton), version bigint NOT NULL,
            items jsonb NOT NULL, geo jsonb NOT NULL)''')
        await conn.execute('''CREATE TABLE IF NOT EXISTS office_map_log (
            version bigint PRIMARY KEY, delivery text UNIQUE, entry jsonb NOT NULL)''')


def validate(items):
    graph = {x['id']: x['deps'] for x in items}
    if len(graph) != len(items) or any(set(ds).difference(graph) for ds in graph.values()):
        raise HTTPException(422, 'Повтор ID или неизвестная зависимость')
    try:
        tuple(TopologicalSorter(graph).static_order())
    except CycleError:
        raise HTTPException(422, 'Циклическая зависимость') from None


async def snapshot(conn, version, items, geo):
    rows = await conn.execute('SELECT entry FROM office_map_log WHERE version <= %s ORDER BY version', (version,))
    return JSONResponse(dict(version=version, items=items, geo=geo,
                             history=[r[0] for r in await rows.fetchall()]), headers=HEADERS)


@router.get('/office-map', include_in_schema=False)
async def shell():
    return FileResponse(Path(__file__).resolve().parents[2] / 'server' / 'office_map.html', headers=HEADERS)


@router.get('/api/office-map/execution')
async def execution(diagram: bool = False, sub: str = Depends(editor)):
    from .. import office_execution
    try:
        if diagram:
            from fastapi.responses import PlainTextResponse
            return PlainTextResponse((office_execution.ROOT / 'ABOP_Mindmap.html').read_text('utf8'), headers=HEADERS)
        return JSONResponse(await office_execution.current(), headers=HEADERS)
    except (ValueError, KeyError, TypeError, OSError, ImportError) as exc:
        raise HTTPException(503, 'Проверьте комплект исполнения Office') from exc


@router.get('/api/office-map')
async def read_map(sub: str = Depends(editor)):
    async with db._conn() as conn:
        row = await (await conn.execute('SELECT version,items,geo FROM office_map')).fetchone()
        if not row:
            raise HTTPException(404, 'Карта не импортирована')
        return await snapshot(conn, *row)


async def record(conn, version, sub, key, before, after, event=None, delivery=None):
    entry = dict(version=version, actor=sub, at=datetime.now(timezone.utc).isoformat(),
                 id=key, before=before, after=after)
    if event:
        entry['source'] = event.model_dump()
    await conn.execute('INSERT INTO office_map_log(version,delivery,entry) VALUES (%s,%s,%s)',
                       (version, event.key if event else delivery, Jsonb(entry)))


@router.post('/api/office-map/import')
async def seed_map(data: Seed, sub: str = Depends(editor)):
    if any(x.status != 'planned' or x.ice or x.score or x.id.startswith('I-') for x in data.items):
        raise HTTPException(422, 'Нужен исходный план без оценок и отметок выполнения')
    items = [x.model_dump() for x in data.items]
    validate(items)
    async with db._conn() as conn:
        result = await conn.execute('''INSERT INTO office_map(version,items,geo) VALUES (1,%s,%s)
                                      ON CONFLICT DO NOTHING''', (Jsonb(items), Jsonb(data.geo)))
        if not result.rowcount:
            raise HTTPException(409, 'План уже загружен')
        await record(conn, 1, sub, 'Импорт', None, {'planned': len(items)})
        return await snapshot(conn, 1, items, data.geo)


async def save(change, sub):
    event = change if isinstance(change, Event) else None
    async with db._conn() as conn:
        row = await (await conn.execute('SELECT version,items,geo FROM office_map FOR UPDATE')).fetchone()
        if not row:
            raise HTTPException(404, 'Карта не импортирована')
        version, items, geo = row
        index = {x['id']: x for x in items}
        if event:
            old = await (await conn.execute('SELECT entry FROM office_map_log WHERE delivery=%s',
                                             (event.key,))).fetchone()
            if old:
                if old[0]['source'] != event.model_dump():
                    raise HTTPException(409, 'Ключ занят другим событием')
                return {'id': old[0]['id'], 'version': old[0]['version']}
            if event.target == 'NEW':
                item = Item(id='I-' + str(uuid4()), title=event.title, description=event.why,
                            track='AI Office', priority='P2', horizon='H1', status='idea').model_dump()
            else:
                if event.target not in index:
                    raise HTTPException(422, 'Неизвестная задача')
                item = index[event.target]
        else:
            if version != change.version:
                raise HTTPException(409, 'Карта изменилась')
            item = change.item.model_dump()
            if item['id'] not in index and not item['id'].startswith('I-'):
                raise HTTPException(422, 'Неверный ID идеи')
            ice = item['ice']
            if item['id'].startswith('I-') and not ice and item['status'] != 'idea':
                raise HTTPException(422, 'Сначала оцените ICE')
            item['score'] = calculate_ice(ice)
            if item['status'] == 'done' and (not item['acceptance'] or not any(item['links'])):
                raise HTTPException(422, 'Нужны критерий и ссылка на результат')
        key = item['id']
        before = index.get(key)
        index[key] = item
        items = list(index.values())
        validate(items)
        version += 1
        await conn.execute('UPDATE office_map SET version=%s, items=%s', (version, Jsonb(items)))
        await record(conn, version, sub, key, before, item, event)
        if event:
            return {'id': key, 'version': version}
        return await snapshot(conn, version, items, geo)


@router.patch('/api/office-map')
async def update_map(change: Change, sub: str = Depends(editor)):
    return await save(change, sub)


@router.post('/api/office-map/events')
async def submit(event: Event, sub: str = Depends(agent)):
    return await save(event, sub)


class PlanRequest(Model):
    version: int = Field(ge=1)
    capacity: int = Field(ge=1, le=20)


def plan_sprints(items, sent, capacity):
    done = {x['id'] for x in items if x['status'] == 'done'}
    pending, excluded, sprints = {}, [], []
    for x in items:
        key = x['id']
        if key in done or x['status'] in ('active', 'review'):
            continue
        reasons = []
        if key in sent:
            reasons.append('Проверьте отправку в Redmine')
        if x['status'] != 'planned':
            reasons.append('Нужен статус «План»')
        if not x['ice']:
            reasons.append('Нет оценки ICE')
        if not x['acceptance'].strip():
            reasons.append('Нет критерия приёмки')
        if reasons:
            excluded.append(dict(id=key, title=x['title'], reason=' · '.join(reasons)))
        else:
            pending[key] = x
    ordered = sorted(pending.values(), key=lambda x: (-calculate_ice(x['ice']), x['priority'], x['id']))
    scheduled = done.copy()
    while pending:
        ready = [x for x in ordered if x['id'] in pending and scheduled.issuperset(x['deps'])][:capacity]
        if not ready:
            for key, x in pending.items():
                waiting = ', '.join(d for d in x['deps'] if d not in scheduled)
                excluded.append(dict(id=key, title=x['title'], reason='Ожидает: ' + waiting))
            break
        epics = []
        for x in ready:
            key = x['id']
            del pending[key]
            scheduled.add(key)
            epics.append(dict(id=key, title=x['title'], track=x['track'], ice=calculate_ice(x['ice']),
                              deps=x['deps'], dispatchable=done.issuperset(x['deps']),
                              tasks=work_items(x)))
        sprints.append(epics)
    return dict(sprints=sprints, excluded=excluded)


def work_items(x):
    criteria = [line.strip() for line in x['acceptance'].splitlines() if line.strip()]
    return [f'Разработка: {x["title"]}', *[f'Проверка: {c}' for c in criteria],
            f'Приёмка: приложить MR и результаты проверок к {x["id"]}']


@router.post('/api/office-map/plan')
async def preview_plan(data: PlanRequest, sub: str = Depends(editor)):
    async with db._conn() as conn:
        row = await (await conn.execute('SELECT version,items FROM office_map')).fetchone()
        if not row or data.version != row[0]:
            raise HTTPException(409, 'Обновите карту перед планированием')
        rows = await conn.execute("SELECT delivery FROM office_map_log WHERE version <= %s AND delivery LIKE 'redmine:%%'", (row[0],))
        sent = {key.removeprefix('redmine:') for key, in await rows.fetchall()}
    return JSONResponse(dict(version=row[0], **plan_sprints(row[1], sent, data.capacity)), headers=HEADERS)


class Dispatch(Model):
    id: ID
    version: int = Field(ge=1)
    confirm: Literal[True]
    include_plan: bool = False


@router.post('/api/office-map/redmine')
async def send_redmine(data: Dispatch, sub: str = Depends(editor)):
    from cli import ape
    if not ape.REDMINE_PROJECT or not ape.REDMINE_API_KEY:
        raise HTTPException(503, 'Redmine не настроен')
    # Фиксируем намерение до внешнего вызова. При потере ответа не создаём дубль.
    async with db._conn() as conn:
        row = await (await conn.execute('SELECT version,items FROM office_map FOR UPDATE')).fetchone()
        if not row or data.version != row[0]:
            raise HTTPException(409, 'Обновите карту')
        x = next((i for i in row[1] if i['id'] == data.id), None)
        if not x or not x['ice'] or not x['acceptance'] or x['status'] != 'planned':
            raise HTTPException(422, 'Нужны статус «План», ICE и критерий приёмки')
        if data.include_plan:
            done = {i['id'] for i in row[1] if i['status'] == 'done'}
            if not done.issuperset(x['deps']):
                raise HTTPException(422, 'Сначала примите результаты зависимых задач')
        key = 'redmine:' + data.id
        prior = await (await conn.execute('SELECT 1 FROM office_map_log WHERE delivery=%s', (key,))).fetchone()
        if prior:
            raise HTTPException(409, 'Уже отправляли, проверьте историю и Redmine')
        version = row[0] + 1
        await conn.execute('UPDATE office_map SET version=%s', (version,))
        await record(conn, version, sub, data.id, None, {'redmine': 'Отправка', 'project': ape.REDMINE_PROJECT}, delivery=key)
    args = dict(subject=f'[ABOP {data.id}] {x["title"]}', project=ape.REDMINE_PROJECT, run=True,
                description=f'ICE: {x["score"]}/9 · Зависимости: {", ".join(x["deps"])}'+chr(10)+'Приёмка: '+x['acceptance'])
    if data.include_plan:
        args['description'] += '\n\nПлан работ:\n' + '\n'.join('- ' + task for task in work_items(x))
    result = await asyncio.to_thread(ape._t_redmine_create_issue, args)
    match = re.match(r'^задача создана в Redmine: #([0-9]+)', result)
    issue = int(match[1]) if match else None
    async with db._conn() as conn:
        version, = await (await conn.execute('UPDATE office_map SET version=version+1 RETURNING version')).fetchone()
        await record(conn, version, sub, data.id, None, {'redmine': issue or 'Проверьте результат вручную'})
    if not issue:
        raise HTTPException(502, 'Нет подтверждения, проверьте Redmine')
    return {'issue': issue}

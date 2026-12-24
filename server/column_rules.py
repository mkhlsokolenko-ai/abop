"""Версии выбора колонок: личное правило и явная публикация администратором арендатора."""
from fastapi import HTTPException

from . import tenancy
from .config import settings
from .db import _conn


def доступно():
    return bool(settings.pg_dsn)


async def init():
    if not доступно():
        return
    async with _conn() as conn:
        await conn.execute('''CREATE TABLE IF NOT EXISTS column_rule_event (
            id BIGSERIAL PRIMARY KEY, tenant TEXT NOT NULL, owner_sub TEXT NOT NULL,
            layout TEXT NOT NULL, recipe TEXT NOT NULL, field_name TEXT NOT NULL,
            column_no INTEGER NOT NULL, label TEXT NOT NULL, actor TEXT NOT NULL,
            action TEXT NOT NULL, source_id BIGINT, created_at TIMESTAMPTZ NOT NULL DEFAULT now())''')
        await conn.execute('''CREATE INDEX IF NOT EXISTS column_rule_latest
            ON column_rule_event (tenant,owner_sub,layout,id DESC)''')


def админ(u):
    return (u.get('level') == 'admin' and tenancy.текущий() != tenancy.ПО_УМОЛЧАНИЮ
            and tenancy.текущий() == u.get('tenant_own', u.get('tenant')))


async def активные(sub):
    if not доступно() or not sub:
        return {}
    async with _conn() as conn:
        cur = await conn.execute('''SELECT DISTINCT ON (owner_sub,layout) owner_sub,layout,id,column_no,action
            FROM column_rule_event WHERE tenant=%s AND owner_sub IN ('',%s)
            ORDER BY owner_sub,layout,id DESC''', (tenancy.текущий(), sub))
        # Общая утверждённая версия имеет приоритет над личной.
        result = {}
        for owner, layout, version, number, action in await cur.fetchall():
            if action != 'revoke':
                result.setdefault(layout, {'version': version, 'number': number, 'scope': 'personal' if owner else 'organization'})
        return result


async def _запись(conn, owner, actor, rule, action, source=None):
    cur = await conn.execute('''INSERT INTO column_rule_event
        (tenant,owner_sub,layout,recipe,field_name,column_no,label,actor,action,source_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
        (tenancy.текущий(), owner, rule['layout'], rule['recipe'], rule['field'], rule['number'],
         rule['label'], actor, action, source))
    return (await cur.fetchone())[0]


async def сохранить(sub, rules):
    if not sub or not доступно():
        raise HTTPException(409, 'Постоянное сохранение недоступно')
    async with _conn() as conn:
        for rule in rules:
            await _запись(conn, sub, sub, rule, 'save')


async def история(u):
    if not доступно() or not u.get('sub'):
        return []
    async with _conn() as conn:
        cur = await conn.execute('''SELECT id,owner_sub,recipe,field_name,column_no,label,actor,action,source_id,
            created_at,layout, max(id) OVER (PARTITION BY owner_sub,layout) = id AND action <> 'revoke'
            FROM column_rule_event WHERE tenant=%s AND (owner_sub IN ('',%s) OR %s) ORDER BY id DESC''',
            (tenancy.текущий(), u['sub'], админ(u)))
        keys = ('id','owner','recipe','field','number','label','actor','action','source_id','created_at','layout','active')
        return [dict(zip(keys, row)) for row in await cur.fetchall()]


async def изменить(u, version, action):
    if action not in ('publish', 'revoke') or not u.get('sub') or not доступно():
        raise HTTPException(422, 'Недоступное действие с правилом')
    async with _conn() as conn:
        await conn.execute('LOCK TABLE column_rule_event IN SHARE ROW EXCLUSIVE MODE')
        cur = await conn.execute('''SELECT owner_sub,layout,recipe,field_name,column_no,label,action,
            (SELECT max(id) FROM column_rule_event b WHERE b.tenant=a.tenant AND b.layout=a.layout
             AND b.owner_sub=a.owner_sub) FROM column_rule_event a WHERE tenant=%s AND id=%s''',
            (tenancy.текущий(), version))
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404, 'Нет такой версии')
        owner, layout, recipe, field, number, label, old, latest = row
        if (action == 'publish' or owner != u['sub']) and not админ(u):
            raise HTTPException(403, 'Недостаточно прав')
        if latest != version or old == 'revoke' or (action == 'publish' and not owner):
            raise HTTPException(409, 'Версия неактуальна')
        rule = dict(layout=layout, recipe=recipe, field=field, number=number, label=label)
        return await _запись(conn, '' if action == 'publish' else owner, u['sub'], rule, action, version)

"""Журнал подтверждений ОДДС. Условия и варианты формирует только расчёт."""
import json

from fastapi import HTTPException

from . import tenancy
from .column_rules import админ, доступно
from .db import _conn


async def init():
    if not доступно():
        return
    async with _conn() as conn:
        await conn.execute('''CREATE TABLE IF NOT EXISTS oddc_rule_event (
            id BIGSERIAL PRIMARY KEY, tenant TEXT NOT NULL, owner_sub TEXT NOT NULL,
            fingerprint TEXT NOT NULL, code TEXT NOT NULL, evidence JSONB NOT NULL,
            run_id TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
            source_id BIGINT, created_at TIMESTAMPTZ NOT NULL DEFAULT now())''')
        await conn.execute('''CREATE INDEX IF NOT EXISTS oddc_rule_latest
            ON oddc_rule_event (tenant,fingerprint,owner_sub,id DESC)''')


async def активные(sub):
    if not доступно() or not sub:
        return {}, {}
    async with _conn() as conn:
        cur = await conn.execute('''SELECT DISTINCT ON (fingerprint,owner_sub)
            fingerprint,owner_sub,id,code,action FROM oddc_rule_event
            WHERE tenant=%s AND owner_sub IN ('',%s) ORDER BY fingerprint,owner_sub,id DESC''',
            (tenancy.текущий(), sub))
        rules, revisions = {}, {}
        for key, owner, version, code, action in await cur.fetchall():
            revisions[key] = max(version, revisions.get(key, 0))
            if action != 'revoke':
                rules.setdefault(key, dict(version=version, code=code, scope='личное' if owner else 'общее'))
        return rules, revisions


async def _запись(conn, owner, actor, run_id, question, code, action, source=None):
    cur = await conn.execute('''INSERT INTO oddc_rule_event
        (tenant,owner_sub,fingerprint,code,evidence,run_id,actor,action,source_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
        (tenancy.текущий(), owner, question['key'], code, json.dumps(question), run_id, actor, action, source))
    return (await cur.fetchone())[0]


async def ответ(run, sub, body):
    if not sub or sub != run.get('started_by_sub') or run.get('cached'):
        raise HTTPException(403, 'Подтверждать может только автор расчёта')
    if not доступно():
        raise HTTPException(409, 'Память решений недоступна')
    questions = run.get('oddc_questions') or []
    if not body:
        rules, revisions = await активные(sub)
        return {'questions': [q for q in questions if q['key'] not in rules
                              and revisions.get(q['key'], 0) == q['revision']]}
    q = next((q for q in questions if q['key'] == body.get('key')), None)
    code = body.get('code')
    if not q or not isinstance(code, str) or code not in q['options'] or body.get('remember') is not True:
        raise HTTPException(422, 'Нужны спорная операция, допустимая строка и подтверждение')
    async with _conn() as conn:
        await conn.execute('LOCK TABLE oddc_rule_event IN SHARE ROW EXCLUSIVE MODE')
        cur = await conn.execute('''SELECT COALESCE(max(id),0) FROM oddc_rule_event
            WHERE tenant=%s AND fingerprint=%s AND owner_sub IN ('',%s)''', (tenancy.текущий(), q['key'], sub))
        if (await cur.fetchone())[0] != q['revision']:
            raise HTTPException(409, 'Правило изменилось, нужен новый расчёт')
        return {'version': await _запись(conn, sub, sub, run['run_id'], q, code, 'save')}


async def история(u):
    if not доступно() or not u.get('sub'):
        return []
    async with _conn() as conn:
        cur = await conn.execute('''SELECT id,owner_sub,code,evidence,run_id,actor,action,source_id,created_at,
            max(id) OVER (PARTITION BY owner_sub,fingerprint) = id AND action <> 'revoke'
            FROM oddc_rule_event WHERE tenant=%s AND (owner_sub=%s OR owner_sub='' OR %s) ORDER BY id DESC''',
            (tenancy.текущий(), u['sub'], админ(u)))
        keys = ('id','owner','code','evidence','run_id','actor','action','source_id','created_at','active')
        return [dict(zip(keys, row)) for row in await cur.fetchall()]


async def изменить(u, version, action):
    if action not in ('publish', 'revoke') or not u.get('sub') or not доступно():
        raise HTTPException(422, 'Недоступное действие')
    async with _conn() as conn:
        await conn.execute('LOCK TABLE oddc_rule_event IN SHARE ROW EXCLUSIVE MODE')
        cur = await conn.execute('''SELECT owner_sub,code,evidence,run_id,action,
            (SELECT max(id) FROM oddc_rule_event b WHERE b.tenant=a.tenant AND b.fingerprint=a.fingerprint
             AND (b.owner_sub=a.owner_sub OR (%s AND b.owner_sub='')))
            FROM oddc_rule_event a WHERE tenant=%s AND id=%s''', (action == 'publish', tenancy.текущий(), version))
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404, 'Нет такой версии')
        owner, code, q, run_id, old, latest = row
        if (action == 'publish' or owner != u['sub']) and not админ(u):
            raise HTTPException(403, 'Недостаточно прав')
        if latest != version or old == 'revoke' or (action == 'publish' and not owner):
            raise HTTPException(409, 'Версия неактуальна')
        return await _запись(conn, '' if action == 'publish' else owner, u['sub'], run_id, q, code, action, version)

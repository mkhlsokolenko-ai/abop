"""Событийная передача без PG, сети, моделей и реальных очередей."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from server import blackboard, dept_chain, dept_tasks, run_queue, run_store, supervisor, tenancy
from server.rights import gates
from server.routes import departments as api
from server.supervisor import _исполнитель_для as _выбор_исполнителя


@pytest.fixture
def стенд(monkeypatch):
    for mod, names in [(dept_tasks, ['_MEM_T', '_MEM_S']), (blackboard, ['_MEM'])]:
        monkeypatch.setattr(mod, '_has_pg', lambda: False)
        for name in names:
            monkeypatch.setattr(mod, name, {})
    from server import slava
    monkeypatch.setattr(slava, 'query', AsyncMock(return_value={'sources': []}))
    jobs, runs = {}, {}

    async def enqueue(**kw):
        key = str(len(jobs) + 1)
        jobs[key] = dict(kw, id=key, status='queued', run_id='r' + key)
        return jobs[key]

    async def исполнитель(fid, skill):
        return {'id': fid + '-' + skill, 'family': fid, 'status': 'deployed'}

    async def суп(fid, actor):
        return {'id': 'sup-' + fid}

    async def done(n, skill, *, итог=None, поля=None, **чек):
        job = jobs[str(n)]
        job['status'] = 'done'
        runs[job['run_id']] = {'verdict': {'ok': True}, 'skill_outputs': [
            {'skill': skill, 'structured': {'итог': итог or 'вывод-' + str(n), **(поля or {})}},
            {'skill': 'посторонний', 'structured': {'итог': 'не пересылать'}}],
            'skill_records': [dict(чек, skill=skill)]}
        await supervisor.событие_завершения(job)

    monkeypatch.setattr(run_queue, 'enqueue', enqueue)
    monkeypatch.setattr(run_queue, 'get', AsyncMock(side_effect=jobs.get))
    monkeypatch.setattr(run_store, 'get', AsyncMock(side_effect=runs.get))
    навыки = set().union(*dept_chain.ПЛАНЫ.values())
    граф = {'nodes': [{'kind': 'skill', 'skill': s} for s in навыки]}
    monkeypatch.setattr(supervisor, '_агенты_исполнители', AsyncMock(return_value=[{'graph': граф}]))
    monkeypatch.setattr(supervisor, '_исполнитель_для', исполнитель)
    monkeypatch.setattr(supervisor, 'супервайзер_отдела', суп)
    monkeypatch.setattr(supervisor, '_заявка_слияния', AsyncMock())
    monkeypatch.setattr(supervisor.run_bus, 'bus', lambda: SimpleNamespace(publish_request=AsyncMock()))
    monkeypatch.setattr(api.audit_store, 'record', AsyncMock())
    monkeypatch.setattr(api, 'can_see_family', lambda u, fid: fid in u['families'])
    monkeypatch.setattr(api, 'require_level', lambda u, level: None)
    monkeypatch.setattr(gates, 'run_allowed', AsyncMock(return_value=SimpleNamespace(allow=True)))
    u = {'sub': 'owner', 'families': ['product', 'finance']}

    async def start(plan):
        return await api.task_create('product', {'текст': 'исходная задача', 'цепочка': plan,
                                                'предмет': {'intake_id': 'a'}}, u)
    return SimpleNamespace(jobs=jobs, runs=runs, done=done, start=start, u=u)


@pytest.mark.parametrize('план', ['idea', 'weekly', 'feature', 'competition', 'meeting'])
def test_цепочка_выбирает_реальные_графы_пакета(стенд, monkeypatch, план):
    import json
    from pathlib import Path
    from server.routes import verticals

    пакет = Path(__file__).resolve().parents[1] / 'verticals' / 'product'
    манифест = json.loads((пакет / 'vertical.json').read_text(encoding='utf8'))
    агенты = []
    for с in verticals._сценарии(манифест):
        тело = json.loads((пакет / с['агент']).read_text(encoding='utf8'))
        агенты.append(dict(тело, id=с['id'], family='product', role=с['роль'], status='deployed'))
    monkeypatch.setattr(supervisor, '_агенты_исполнители', AsyncMock(return_value=агенты))
    monkeypatch.setattr(supervisor, '_исполнитель_для', _выбор_исполнителя)

    async def check():
        res = await стенд.start(план)
        for i, навык in enumerate(dept_chain.ПЛАНЫ[план], 1):
            assert len(стенд.jobs) == i
            job = стенд.jobs[str(i)]
            агент = next(a for a in агенты if a['id'] == job['agent_id'])
            assert навык in supervisor._навыки_агента(агент)
            if i > 1:
                assert f'вывод-{i - 1}' in job['payload']['user_context']
            await стенд.done(i, навык)
        шаги = await dept_tasks.подзадачи(res['задача']['id'])
        assert all(s['статус'] == 'выполнено' for s in шаги)
    asyncio.run(check())


def test_нет_последнего_исполнителя_не_начинаем(стенд, monkeypatch):
    граф = {'nodes': [{'kind': 'skill', 'skill': s} for s in dept_chain.ПЛАНЫ['competition'][:-1]]}
    monkeypatch.setattr(supervisor, '_агенты_исполнители', AsyncMock(return_value=[{'graph': граф}]))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(стенд.start('competition'))
    assert exc.value.status_code == 409 and 'report-editor' in exc.value.detail
    assert not стенд.jobs and not dept_tasks._MEM_T


def test_delivery_только_после_подтверждения_конкретных_прогонов(стенд):
    async def check():
        res = await стенд.start('decision')
        tid = res['задача']['id']
        body = {'цепочка': 'delivery', 'текст': 'передать', 'предмет': {'intake_id': 'a'}}
        async def отказ(code, **user):
            with pytest.raises(HTTPException) as exc:
                await api.task_create('product', body, dict(стенд.u, **user))
            assert exc.value.status_code == code
        await отказ(403)
        body['решение'] = {'задача': tid, 'одобряю': True, 'прогоны': ['r1', 'r2', 'r3', 'r4']}
        await отказ(409)
        await стенд.done(1, 'researcher', entity='pm_opportunity', ids=['opp-a'])
        await стенд.done(2, 'idea-scorer', entity='pm_assessment', ids=['asm-a'], вердикт='go')
        await стенд.done(3, 'infra-planner', entity='pm_infra_plan', ids=['inf-a'],
                         расчёт={'capex': 0, 'monthly_opex': 25, 'deployment_type': 'cloud'})
        await стенд.done(4, 'unit-economics-checker', entity='pm_scenario',
                         ids=['scn-a-пессимист', 'scn-a-база', 'scn-a-оптимист'])
        await отказ(403, service='mcp-test')
        await отказ(403, bot_id='mcp-test')
        body['предмет'] = {'intake_id': 'b'}
        await отказ(409)
        body['предмет'] = {'intake_id': 'a'}
        body['решение']['прогоны'][3] = 'old'
        await отказ(409)
        assert len(стенд.jobs) == 4
        body['решение']['прогоны'][3] = 'r4'
        await api.task_create('product', body, стенд.u)
        assert tid in стенд.jobs['5']['payload']['user_context']
    asyncio.run(check())


@pytest.mark.parametrize('размер', [35000, 99999])
def test_бюджет_полного_контекста_оценщика(стенд, размер):
    async def check():
        res = await стенд.start('decision')
        отчёт = 'я' * размер + ' конец отчёта'
        await стенд.done(1, 'researcher', итог=отчёт, entity='pm_opportunity', ids=['opp-a'])
        if размер == 35000:
            контекст = стенд.jobs['2']['payload']['user_context']
            assert отчёт in контекст and 'r1' in контекст and 'исходная задача' in контекст
        else:
            assert len(стенд.jobs) == 1
            шаги = await dept_tasks.подзадачи(res['задача']['id'])
            шаг = next(s for s in шаги if s['навык'] == 'idea-scorer')
            assert шаг['статус'] == 'эскалация' and '100000' in шаг['причины'][0]
    asyncio.run(check())


def test_последовательно_не_веером(стенд):
    async def check():
        res = await стенд.start('competition')
        tid = res['задача']['id']
        assert len(стенд.jobs) == 1
        with pytest.raises(HTTPException) as e:
            await api.subtask_retry('product', tid, res['подзадачи'][1]['id'], стенд.u)
        assert e.value.status_code == 409
        await стенд.done(1, 'researcher')
        await supervisor.событие_завершения(стенд.jobs['1'])
        assert len(стенд.jobs) == 2
        await стенд.done(2, 'competitive-analysis')
        p = стенд.jobs['3']['payload']
        assert p['actor_sub'] == 'owner'
        assert all(x in p['user_context'] for x in [tid, 'исходная задача', 'вывод-1', 'вывод-2'])
        assert 'не пересылать' not in p['user_context']
        with tenancy.с_арендатором('other'):
            assert await dept_tasks.задача(tid) is None
    asyncio.run(check())


@pytest.mark.parametrize('ids,вердикт', [([], 'go'), (['asm-b'], 'go'), (['asm-a'], 'no-go'), (['asm-a'], 'go')])
def test_проверка_артефакта_и_оценки(стенд, ids, вердикт):
    async def check():
        await стенд.start('decision')
        await стенд.done(1, 'researcher', entity='pm_opportunity', ids=['opp-a'])
        await стенд.done(2, 'idea-scorer', entity='pm_assessment', ids=ids, вердикт=вердикт)
        if ids != ['asm-a'] or вердикт != 'go':
            assert len(стенд.jobs) == 2
            return
        await стенд.done(3, 'infra-planner', entity='pm_infra_plan', ids=['inf-a'],
                         расчёт={'capex': 0, 'monthly_opex': 25, 'deployment_type': 'cloud'})
        assert '"monthly_opex": 25' in стенд.jobs['4']['payload']['user_context']
    asyncio.run(check())


ФАКТ = {'доказательство': '120 позиций', 'класс': 'факт', 'источник': 'catalog:partner 2026-12-22'}


def test_старый_чек_только_с_конвертом_того_же_прогона(стенд):
    from server import skill_records

    async def check():
        tid = (await стенд.start('decision'))['задача']['id']
        await стенд.done(1, 'researcher', entity='pm_opportunity', ids=['opp-a'])
        await стенд.done(2, 'idea-scorer', поля=ПРОБЕЛ, entity='pm_assessment', ids=['asm-a'])
        шаг = next(s for s in await dept_tasks.подзадачи(tid) if s['навык'] == 'idea-scorer')
        await dept_tasks.обновить_подзадачу(шаг['id'], статус='возврат')
        await supervisor.событие_завершения(стенд.jobs['2'])
        args = ('product', tid, шаг['id'], {'job_id': '2', 'восстановить': True}, стенд.u)
        with pytest.raises(HTTPException) as exc:
            await api.subtask_feedback(*args)
        assert exc.value.status_code == 409 and len(стенд.jobs) == 2
        full = стенд.runs['r2']
        вызов = {'tool': skill_records.ТУЛ_ОЦЕНКИ, 'конверт': {'result': {'total_score': 19, 'priority': 'medium'}}}
        full['findings'] = [dict(full['skill_outputs'][0], tool_calls=[вызов])]
        await api.subtask_feedback(*args)
        assert len(стенд.jobs) == 3 and 'r2' in стенд.jobs['3']['payload']['user_context']
        assert 'вердикт' not in full['skill_records'][0]
    asyncio.run(check())


ПРОБЕЛ = {'слабые_критерии': [{'критерий': 'данные', 'балл': 1, 'что_сделать': 'проверить каталог'}],
          'недостающие_данные': ['права использования'], 'intake_id': 'a', 'сумма': 19}


async def уточнение(стенд, исходные=None):
    res = await стенд.start('decision')
    tid = res['задача']['id']
    await стенд.done(1, 'researcher', поля={'находки': исходные or []}, entity='pm_opportunity', ids=['opp-a'])
    шаг = next(s for s in await dept_tasks.подзадачи(tid) if s['навык'] == 'idea-scorer')
    await стенд.done(2, 'idea-scorer', поля=ПРОБЕЛ, entity='pm_assessment', ids=['asm-a'], вердикт='доработать')
    await supervisor.проверить_подзадачу(шаг)
    assert len(стенд.jobs) == 3
    assert all(x in стенд.jobs['3']['payload']['user_context'] for x in
               ['вывод-1', 'r2', 'проверить каталог', 'права использования', 'Дополняй'])
    return tid, шаг['id']


def test_уточнение_пересчёт_и_одобрение(стенд):
    async def check():
        tid, sid = await уточнение(стенд)
        await стенд.done(3, 'researcher', поля={'пробелы': [], 'находки': [ФАКТ]}, entity='pm_opportunity', ids=['opp-a'])
        assert '120 позиций' in стенд.jobs['4']['payload']['user_context']
        await стенд.done(4, 'idea-scorer', entity='pm_assessment', ids=['asm-a'], вердикт='go')
        await стенд.done(5, 'infra-planner', entity='pm_infra_plan', ids=['inf-a'],
                         расчёт={'capex': 0, 'monthly_opex': 25, 'deployment_type': 'cloud'})
        await стенд.done(6, 'unit-economics-checker', entity='pm_scenario',
                         ids=['scn-a-пессимист', 'scn-a-база', 'scn-a-оптимист'])
        assert len(стенд.jobs) == 6
        body = {'цепочка': 'delivery', 'текст': 'передать', 'предмет': {'intake_id': 'a'},
                'решение': {'задача': tid, 'одобряю': True, 'прогоны': ['r1', 'r2', 'r5', 'r6']}}
        with pytest.raises(HTTPException):
            await api.task_create('product', body, стенд.u)
        body['решение']['прогоны'][1] = 'r4'
        await api.task_create('product', body, стенд.u)
        assert len(стенд.jobs) == 7
    asyncio.run(check())


@pytest.mark.parametrize('пробелы', [[], ['права на обучение']])
def test_вопрос_и_один_ответ(стенд, пробелы):
    async def check():
        tid, sid = await уточнение(стенд, [] if пробелы else [ФАКТ])
        await стенд.done(3, 'researcher', поля={'пробелы': пробелы, 'находки': [ФАКТ]}, entity='pm_opportunity', ids=['opp-a'])
        card = await api.task_card('product', tid, стенд.u)
        шаг = next(s for s in card['подзадачи'] if s['id'] == sid)
        assert шаг['статус'] == 'вопрос' and шаг['причины'] and len(стенд.jobs) == 3
        body = {'job_id': '3', 'ответ': 'Разрешены рекомендации', 'источник': 'Акт №3'}
        async def ответ(u):
            return await api.subtask_feedback('product', tid, sid, body, u)
        with tenancy.с_арендатором('other'), pytest.raises(HTTPException):
            await ответ(стенд.u)
        with pytest.raises(HTTPException):
            await ответ(dict(стенд.u, bot_id='robot'))
        await ответ(стенд.u)
        with pytest.raises(HTTPException):
            await ответ(стенд.u)
        assert 'Акт №3' in стенд.jobs['4']['payload']['user_context']
        await стенд.done(4, 'idea-scorer', поля=ПРОБЕЛ, entity='pm_assessment', ids=['asm-a'], вердикт='доработать')
        assert len(стенд.jobs) == 4
        assert next(s for s in await dept_tasks.подзадачи(tid) if s['id'] == sid)['статус'] == 'доработать'
    asyncio.run(check())


@pytest.mark.parametrize('вердикт,intake,статус', [('no-go', 'a', 'no-go'), (None, 'a', 'эскалация'), ('go', 'b', 'эскалация')])
def test_остановка_решения(стенд, вердикт, intake, статус):
    async def check():
        tid = (await стенд.start('decision'))['задача']['id']
        await стенд.done(1, 'researcher', entity='pm_opportunity', ids=['opp-a'])
        await стенд.done(2, 'idea-scorer', поля={'intake_id': intake, 'вердикт': 'go'}, entity='pm_assessment', ids=['asm-a'], вердикт=вердикт)
        assert len(стенд.jobs) == 2
        assert next(s for s in await dept_tasks.подзадачи(tid) if s['навык'] == 'idea-scorer')['статус'] == статус
    asyncio.run(check())


def test_межотдельный_возврат(стенд, monkeypatch):
    async def check():
        res = await стенд.start('meeting')
        tid = res['задача']['id']
        await стенд.done(1, 'meeting-action-items')
        body = {'шаг': res['подзадачи'][0]['id'], 'ключ': 'brief', 'отдел': 'finance', 'поручение': 'проверить'}
        with pytest.raises(HTTPException) as e:
            await api.task_handoff('product', tid, body, dict(стенд.u, families=['product']))
        assert e.value.status_code == 403
        for слой in ['working', 'cross']:
            await blackboard.put_fact(blackboard.family_scope('product'), 'brief', 'для проверки',
                                      author='owner', run_id='r1', слой=слой)
            if слой == 'working':
                with pytest.raises(HTTPException) as e:
                    await api.task_handoff('product', tid, body, стенд.u)
                assert e.value.status_code == 409
        monkeypatch.setattr(supervisor, 'декомпозировать', AsyncMock(return_value={
            'ок': True, 'подзадачи': [{'навык': 'review'}]}))
        out = await api.task_handoff('product', tid, body, стенд.u)
        assert out['кому'] == 'sup-finance' and out['от'] == 'sup-product'
        text = стенд.jobs['2']['payload']['user_context']
        assert 'для проверки' in text and 'исходная задача' not in text and 'вывод-1' not in text
        await стенд.done(2, 'review')
        await blackboard.put_fact(blackboard.family_scope('finance'), 'answer', 'сверено',
                                  author='owner', run_id='r2', слой='cross')
        step, = await dept_tasks.подзадачи(out['задача'])
        back = await api.task_handoff('finance', out['задача'], {'шаг': step['id'], 'ключ': 'answer',
                                                               'отдел': 'other'}, стенд.u)
        assert back['ответ'] and back['задача'] == tid
        fact, = await blackboard.load(blackboard.family_scope('product'), слой='working')
        card = await api.task_card('product', tid, стенд.u)
        assert card['результаты'][0]['run_id'] == 'r1'
        assert card['ответы'] == [{'поручение': out['задача'], 'результат': 'сверено', 'run_id': 'r2'}]
        assert fact['author'] == 'sup-product'
    asyncio.run(check())

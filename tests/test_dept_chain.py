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


def test_карта_уточнений():
    from server.dept_consult import карта
    выход = {'находки': [ФАКТ, dict(ФАКТ, класс='гипотеза')],
             'уточнения': [dict(вопрос=f'Q{i}', компетенция='право', находка=n, остаток='')
                           for i, n in [(1, 1), (2, 2), (3, 10), (99, 1)]],
             'пробелы': ['Чем подтвердить: ПРАВА?', 'Новый', ' новый?']}
    результат = карта(['каталог', 'права', 'договор', 'срок'], выход)
    assert list(результат) == ['Q1', 'Q2', 'Q3', 'Q4', 'G2']
    assert [x['отдел'] for x in результат.values()] == ['закрыто', 'legal', 'legal', 'разбор', 'разбор']


@pytest.mark.parametrize('старый', [True, False])
def test_консультация_аналитика(стенд, monkeypatch, старый):
    async def check():
        tid, sid = await уточнение(стенд)
        поля = {'пробелы': ['права использования'], 'находки': [ФАКТ]}
        if not старый:
            поля['уточнения'] = [dict(вопрос='Q1', компетенция='рынок', находка=1, остаток=''),
                                 dict(вопрос='Q2', компетенция='исследование', находка=0, остаток='')]
        await стенд.done(3, 'researcher', поля=поля, entity='pm_opportunity', ids=['opp-a'])
        card = await api.task_card('product', tid, стенд.u)
        шаг = next(s for s in card['подзадачи'] if s['id'] == sid)
        assert шаг['уточнения']['Q1']['отдел'] == ('разбор' if старый else 'закрыто')
        assert len(стенд.jobs) == 3

        async def запрос(**kw):
            return await api.subtask_feedback('product', tid, sid, dict(job_id='3', **kw), стенд.u)

        body = dict(консультация='Q2', компетенция='исследование')
        with pytest.raises(HTTPException):
            await запрос(**body)
        агент = dict(id='analyst', role='pm-analyst', family='product', status='deployed',
                     graph={'nodes': [{'kind': 'skill', 'skill': 'deep-research', 'autonomy': 'A1', 'hitl': True},
                                      {'kind': 'out', 'out': {'hitl': True, 'run': False}}]})
        monkeypatch.setattr(supervisor, '_агенты_исполнители', AsyncMock(return_value=[агент]))
        выбор = supervisor._исполнитель_для

        async def исполнитель(fid, skill):
            return агент if skill == 'deep-research' else await выбор(fid, skill)

        monkeypatch.setattr(supervisor, '_исполнитель_для', исполнитель)
        результаты = await asyncio.gather(запрос(**body), запрос(**body), return_exceptions=True)
        assert sum(isinstance(x, HTTPException) for x in результаты) == 1, результаты
        assert len(стенд.jobs) == 4 and 'права использования' in стенд.jobs['4']['payload']['user_context']
        with pytest.raises(HTTPException):
            await запрос(ответ='ответ', источник='акт')
        await стенд.done(4, 'deep-research', поля={'находки': [dict(ФАКТ, подвопрос='Q2', доказательство='новое свидетельство')], 'пробелы': []})
        await supervisor.событие_завершения(стенд.jobs['4'])
        if старый:
            assert len(стенд.jobs) == 4
            стенд.jobs['4']['run_id'] = 'чужой'
            with pytest.raises(HTTPException):
                await запрос(ответ='ответ', источник='акт')
            стенд.jobs['4']['run_id'] = 'r4'
            await запрос(ответ='ответ', источник='акт')
        assert len(стенд.jobs) == 5
        контекст = стенд.jobs['5']['payload']['user_context']
        assert 'новое свидетельство' in контекст and 'r4' in контекст and 'ответы специалистов' in контекст
    asyncio.run(check())


@pytest.mark.parametrize('числа', [(None, 5, 1), (10, 20, 1), (10, 5, -1), (10, 5, True)])
def test_неподтверждённый_размер_рынка(числа):
    from server.dept_consult import свидетельства
    рынок = dict(zip(('tam', 'sam', 'som'), числа), валюта='RUB', год='2026')
    данные = {'размер_рынка': рынок, 'множители_расчёта': [dict(ФАКТ, значение='5')], 'пробелы': []}
    with pytest.raises(ValueError):
        свидетельства(данные, 'market-sizing')
    рынок.update(tam=10, sam=5, som=1)
    assert данные['множители_расчёта'] == свидетельства(данные, 'market-sizing')


@pytest.mark.parametrize('отдел,роль,навык,тема', [
    ('legal', 'legal-analyst', 'legal-review', 'право'),
    ('architecture', 'solution-architect', 'architecture-review', 'техника'),
    ('finance', 'controller', 'financial-review', 'финансы'),
])
@pytest.mark.parametrize('повтор', [False, True])
def test_профильная_консультация(стенд, monkeypatch, отдел, роль, навык, тема, повтор):
    import json
    from pathlib import Path
    from server import consult_sources as sources

    async def check():
        tid, sid = await уточнение(стенд)
        await стенд.done(3, 'researcher', поля={'пробелы': ['детали'], 'находки': [ФАКТ]},
                         entity='pm_opportunity', ids=['opp-a'])
        agent_path = Path(__file__).resolve().parents[1] / 'server' / 'consultants' / (навык + '.json')
        a = json.loads(agent_path.read_text(encoding='utf8'))
        a.update(id='expert', family=отдел, role=роль, status='deployed')
        выбор = supervisor._исполнитель_для

        async def выбрать(fid, skill):
            return a if skill == навык else await выбор(fid, skill)

        monkeypatch.setattr(supervisor, '_исполнитель_для', выбрать)
        docs = [dict(x, doc_id=k) for k, _, x in sources.документы(отдел)]
        monkeypatch.setattr(sources, 'подборка', AsyncMock(return_value=docs))
        u = dict(стенд.u, families=['product', отдел])

        async def запрос(body, user=u):
            return await api.subtask_feedback('product', tid, sid, dict(job_id='3', **body), user)

        body = dict(консультация='Q2', компетенция=тема, ключ='brief')
        with pytest.raises(HTTPException):
            await запрос(body)
        brief = dict(вопрос='Q2', отдел=отдел, текст='Согласованная выдержка')
        await blackboard.put_fact(blackboard.family_scope('product'), 'brief', brief,
                                  author='owner', run_id='r3', слой='cross')
        with pytest.raises(HTTPException):
            await запрос(body, dict(u, families=['product']))
        with pytest.raises(HTTPException) as exc:
            await запрос(dict(body, ответ='Уточнение', источник='Акт'))
        assert exc.value.status_code == 422 and len(стенд.jobs) == 3
        with pytest.raises(HTTPException) as exc:
            await запрос(dict(body, ответ='Уточнение', источник='Акт'))
        assert exc.value.status_code == 422 and len(стенд.jobs) == 3
        action = await запрос(body)
        text = стенд.jobs['4']['payload']['user_context']
        assert 'Согласованная выдержка' in text and 'права использования' not in text
        assert 'проверить каталог' not in text and docs[0]['документ'] in text
        assert not стенд.jobs['4']['payload']['data_scope']
        if повтор:
            child, = await dept_tasks.подзадачи(action['задача'])
            await стенд.done(4, навык, поля={'пробелы': ['нет основания']})

            async def retry(user=u):
                return await api.subtask_retry(отдел, action['задача'], child['id'], user)

            with pytest.raises(HTTPException) as exc:
                await retry(dict(u, sub='other'))
            assert 'назначение' in exc.value.detail
            for layer, value in [('working', brief), ('cross', dict(brief, текст='Подмена')), ('cross', brief)]:
                await blackboard.put_fact(blackboard.family_scope('product'), 'brief', value,
                                          author='owner', run_id='r3', слой=layer)
                if layer != 'cross' or value != brief:
                    with pytest.raises(HTTPException) as exc:
                        await retry()
                    assert exc.value.status_code == 409
            sources.подборка.return_value = []
            with pytest.raises(HTTPException) as exc:
                await retry()
            assert 'источники' in exc.value.detail
            assert len(стенд.jobs) == 4
            sources.подборка.return_value = docs
            sources.подборка.reset_mock()
            await retry()
            sources.подборка.assert_awaited_once_with(отдел)
            with pytest.raises(HTTPException):
                await retry()
            assert len(стенд.jobs) == 5
            return
        ref = docs[0]
        fields = dict(вопрос='Q2', вывод='Проверено', пробелы=[], основания=[dict(
            документ=ref['документ'], пункт=ref['пункт'], цитата=ref['текст'], применение='Обоснование')])
        await стенд.done(4, навык, поля=fields)
        accept = dict(принять='Q2', задача=action['задача'], ключ='reply')
        with pytest.raises(HTTPException):
            await запрос(accept)
        answer = стенд.runs['r4']['skill_outputs'][0]['structured']
        for value in (dict(answer, вывод='Подмена'), answer):
            await blackboard.put_fact(blackboard.family_scope(отдел), 'reply', value,
                                      author='expert', run_id='r4', слой='cross')
            if value != answer:
                with pytest.raises(HTTPException):
                    await запрос(accept)
        assert (await запрос(accept))['статус'] == 'вопрос'
        with pytest.raises(HTTPException):
            await запрос(accept)
        for value in (dict(answer, вывод='Подмена после приёма'), answer):
            await blackboard.put_fact(blackboard.family_scope(отдел), 'reply', value,
                                      author='expert', run_id='r4', слой='cross')
            if value != answer:
                with pytest.raises(HTTPException) as exc:
                    await запрос(dict(ответ='Уточнение', источник='Акт'))
                assert exc.value.status_code == 409
        sources.подборка.return_value = []
        with pytest.raises(HTTPException) as exc:
            await запрос(dict(ответ='Уточнение', источник='Акт'))
        assert exc.value.status_code == 409 and 'источников' in exc.value.detail
        sources.подборка.return_value = docs
        assert len(стенд.jobs) == 4
        await запрос(dict(ответ='Уточнение', источник='Акт'))
        text = стенд.jobs['5']['payload']['user_context']
        assert ref['doc_id'] in text and 'Обоснование' in text and 'Подмена' not in text
    asyncio.run(check())


def test_meeting_delivery(стенд):
    async def check():
        res = await стенд.start('meeting')
        tid = res['задача']['id']

        async def статус(ожидаемый):
            card = await api.task_card('product', tid, стенд.u)
            список = await api.tasks_list('product', стенд.u)
            assert card['задача']['статус'] == список['задачи'][0]['статус'] == ожидаемый

        await статус('в работе')
        await стенд.done(1, 'meeting-action-items')
        for mode, ожидаемый in [('awaiting_hitl', 'ждёт решения человека'), ('real', 'выполнено'),
                                ('rejected', 'доставка отклонена')]:
            стенд.runs['r1']['delivery'] = [{'mode': mode}]
            await статус(ожидаемый)
        assert len(стенд.jobs) == 1
    asyncio.run(check())


def test_meeting_sources(стенд, monkeypatch):
    from html import escape
    from server import dept_memory, report_context, run_exec
    monkeypatch.setattr(dept_memory, 'инструкции', AsyncMock(return_value=' Методы https://www.w3.org/TR/dwbp/'))
    asyncio.run(стенд.start('meeting'))
    payload = стенд.jobs['1']['payload']
    agent = {'family': 'product', 'graph': {'nodes': [{'kind': 'skill', 'skill': 'meeting-action-items'}]}}
    ctx = payload['user_context']
    assert 'w3.org' in ctx
    text, notes = run_exec._вход_отдела(agent, ctx, payload['dept_input'])
    assert notes and 'исходная задача' in text and 'w3.org' not in text
    assert run_exec._вход_отдела(agent, ctx, None) == (ctx, False)
    result = {'run_metrics': {'meeting_notes': True, 'documents': [
        {'url': 'https://example.org/notes', 'ok': True}]}}
    html = report_context._sources_html(result, lambda value: escape(str(value)))
    assert 'заметки встречи' in html and 'example.org/notes' in html
    assert not run_exec._build_run_trace(agent, result)[0]['data_sources']
    agent['graph']['nodes'].append({'kind': 'source', 'entity': 'meeting'})
    assert not run_exec._вход_отдела(agent, ctx, payload['dept_input'])[1]

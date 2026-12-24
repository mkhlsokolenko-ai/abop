"""Один дополнительный поиск и одна возможность дополнить оценку вручную.
История принадлежит логическому шагу Оценщика; четыре шага решения сохраняются.
"""
import re

from . import dept_tasks, run_queue, run_store, tenancy


async def проверить_связь(под):
    m = под['маршрут']
    t = await dept_tasks.задача(под['task_id'])
    if (not t or t['отдел'] != 'product' or m.get('план') != 'decision'
            or m.get('tenant') != tenancy.текущий() or t['предмет'] != {'intake_id': m['intake_id']}
            or len(m['после']) != 1):
        raise ValueError('нет шага оценки этой инициативы')
    return t


def вопросы(выход):
    список = []
    for x in выход.get('слабые_критерии') or []:
        if isinstance(x, dict) and x.get('критерий'):
            список.append(f"Чем подтверждён критерий «{x['критерий']}»? {x.get('что_сделать') or ''}")
    for x in выход.get('недостающие_данные') or []:
        if x:
            список.append(f'Какой источник подтверждает данные для пересчёта: {x}?')
    return list(dict.fromkeys(список))


def факты(выход):
    for x in выход.get('находки') or []:
        if not isinstance(x, dict) or x.get('класс') != 'факт':
            continue
        источник = str(x.get('источник') or '')
        текст = ' '.join(str(x.get('доказательство') or '').casefold().split())
        if текст and re.search(r'https?://\S+|\b[a-z][a-z_]+:[\w.-]+', источник) and re.search(r'\b20\d\d\b', источник):
            yield текст


async def история(под):
    from . import dept_chain
    блоки = []
    for запись in под['маршрут'].get('история', []):
        job = await run_queue.get(запись['job_id'])
        if not job or job['status'] != 'done' or job.get('run_id') != запись['run_id']:
            raise ValueError('изменился прогон уточнения')
        full = await run_store.get(job['run_id']) or {}
        шаг = dict(под, навык=запись['навык'], агент=запись['агент'])
        данные = dept_chain.результат(шаг, full, проверка=True, старый=запись.get('старый', False))
        if шаг['навык'] == 'idea-scorer' and данные['вердикт'] != 'доработать':
            raise ValueError('нет основания для уточнения')
        блоки.append(dict(данные, run_id=job['run_id']))
    return блоки


async def назначить(под, маршрут, навык, sub):
    from . import dept_chain
    t = await проверить_связь(под)
    шаг = await dept_tasks.переход(под, маршрут=маршрут, статус='ожидание', навык=навык, вид=навык,
                                    агент='', прогон='', попытка=0, причины=[])
    if not шаг:
        return {'статус': 'шаг уже обработан'}
    return await dept_chain.запуск(t, шаг, t['создал'], sub)


async def обработать(под, job, данные, sub, *, старый=False):
    from . import dept_chain
    await проверить_связь(под)
    m = dict(под['маршрут'])
    запись = dict(job_id=job['id'], run_id=job['run_id'], навык=под['навык'], агент=под['агент'], старый=старый)
    предыдущие = m.get('история', [])
    if any(x['run_id'] == job['run_id'] for x in предыдущие):
        raise ValueError('повтор прогона уточнения')
    m['история'] = [*предыдущие, запись]
    выход = данные['результат']
    if под['навык'] == 'idea-scorer':
        запись['вердикт'] = данные['вердикт']
        m['вопросы'] = вопросы(выход)
        запись['вопросы'] = m['вопросы']
        if данные['вердикт'] == 'no-go' or m.get('ответ'):
            return await dept_tasks.переход(под, маршрут=m, статус=данные['вердикт'], причины=m['вопросы'])
        if not предыдущие and m['вопросы']:
            return await назначить(под, m, 'researcher', sub)
    else:
        исходный = next((s for s in await dept_tasks.подзадачи(под['task_id']) if s['id'] == m['после'][0]), None)
        if not исходный or исходный['статус'] != 'выполнено' or исходный['навык'] != 'researcher':
            raise ValueError('нет исходного исследования')
        первый = await run_queue.get(исходный['прогон'])
        было = dept_chain.результат(исходный, await run_store.get(первый['run_id']) or {})['результат']
        пробелы = выход.get('пробелы')
        from . import dept_consult
        карта = dept_consult.карта(m['вопросы'], выход)
        открытые = [x.get('остаток') or x['текст'] for x in карта.values() if x['отдел'] != 'закрыто']
        if (пробелы == [] and ('уточнения' not in выход or not открытые)
                and set(факты(выход)) - set(факты(было))):
            return await назначить(под, m, 'idea-scorer', sub)
        m['вопросы'] = открытые
    m['вопросы'] = m['вопросы'] or ['Какие новые факты и источники позволяют пересмотреть оценку инициативы?']
    return await dept_tasks.переход(под, маршрут=m, статус='вопрос', причины=m['вопросы'])


async def восстановить(под, sub):
    """Только явный запрос: не запускаем платный поиск из фонового обхода старых возвратов."""
    from . import dept_chain
    await проверить_связь(под)
    job = await run_queue.get(под['прогон'])
    if not job or job['status'] != 'done' or not job.get('run_id'):
        raise ValueError('нет сохранённого прогона')
    данные = dept_chain.результат(под, await run_store.get(job['run_id']) or {}, проверка=True, старый=True)
    if данные['вердикт'] not in ('доработать', 'no-go'):
        raise ValueError('нет основания для возврата')
    return await обработать(под, job, данные, sub, старый=True)

import asyncio
import os
from uuid import uuid4

import openpyxl
import pytest
from fastapi import HTTPException

from test_chat_attachments_ingest import _окружение, _вложение, ai, ape
from server import oddc_rules as rules, run_exec


def test_границы_подтверждений():
    д = dict(организация='А', счёт='51', счёт_контрагента='76', банк_счёт='Б', контрагент='В',
             назначение='Возврат', дата='2025-01-02', сумма=12, документ='Д')
    active, questions = {}, {}
    def resolve(row, bank=None, base=()):
        return ape._оддс_уточнить_строку(row, 'Прочее', 'поступление', {'4111', '4119'}, base,
            bank or {}, {'4110': 'поступления', '4120': 'платежи'},
            {'4111': '4110', '4119': '4110', '4121': '4120', '4112': '4110'},
            имя={'4111':'Продажа', '4119':'Прочие', '4121':'Платёж', '4112':'Аренда'},
            решения=(active, questions))[0]
    assert resolve(д) is None
    key, = questions
    assert set(questions[key]['options']) == {'4111','4119'}
    active[key] = dict(version=17, scope='личное', code='4119')
    assert resolve(dict(д, сумма=45, документ='Е')) == '4119'
    for field in ('организация','счёт','счёт_контрагента','банк_счёт','контрагент','назначение'):
        assert resolve(dict(д, **{field: 'Другое'})) is None
    bank_key = ape._оддс_ключ_банка(д, 12)
    assert resolve(д, {bank_key: {'Оплата'}}) is None
    questions.clear()
    assert resolve(д, {bank_key: {'А','Б'}}) is None
    assert resolve(dict(д, назначение='')) is None
    base = dict(направление='поступление', корр_счета=['76'], код='4111')
    assert resolve(д, base=[base]) == '4111'
    assert resolve(д, base=[base, dict(base, код='4119')]) is None
    assert not questions


def test_память_от_карточки_до_повторного_расчёта(tmp_path, monkeypatch):
    dsn = os.getenv('ABOP_COLUMN_TEST_DSN')
    if not dsn:
        pytest.skip('нужен изолированный PostgreSQL')
    from server import db, tenancy, dataplane_records
    monkeypatch.setattr(dataplane_records, "_dsn", lambda: "")
    from server.config import settings
    assert db._pool is None and dsn.endswith('/column_test')
    files = [_вложение(1, 'Карточка счета 51.xlsx'), _вложение(2, 'Статьи ДДС.xlsx')]
    book = openpyxl.load_workbook(files[0]['path'])
    sheet = book.active
    sheet['A1'] = 'Тестовое ООО'
    sheet['A2'] = 'Карточка счета 51 за 2025 год'
    sheet['A2'] = 'Карточка счета 51 за 2025 год'
    sheet['C12'] = 'Сотрудник\nРасчёты'
    sheet['D12'] = 'Основной\nТестовая статья'
    files[0]['path'] = str(tmp_path / files[0]['name'])
    book.save(files[0]['path'])
    tenant = 'test-' + uuid4().hex[:12]
    admin = dict(sub='admin', level='admin', tenant=tenant)
    user = dict(sub='user', level='analyst', tenant=tenant)

    async def report():
        summary = await ai.загрузить_вложения({'id':'oddc'}, 'ОДДС за 2025 год', files, автор='user')
        assert not summary['ошибки']
        blocks, _ = run_exec._оддс_из_данных(summary['пакет_оддс'])
        return summary['oddc_questions'], blocks

    async def check():
        try:
            await rules.init()
            await rules.init()
            with tenancy.с_арендатором(tenant):
                questions, first = await report()
                q, = questions
                assert '4129' in q['options'] and '4119' not in q['options']
                run = dict(run_id='r', started_by_sub='user', oddc_questions=questions)
                answer = dict(key=q['key'], code='4129', remember=True)
                for sub, body, status in [('other',answer,403), ('user',dict(answer,code='4119'),422),
                                          ('user',dict(answer,remember=False),422)]:
                    with pytest.raises(HTTPException) as err:
                        await rules.ответ(run, sub, body)
                    assert err.value.status_code == status
                version = (await rules.ответ(run, 'user', answer))['version']
                assert not (await rules.активные('other'))[0]
                pending, second = await report()
                assert not pending and not second['спорное'] and first['спорное']
                assert any(f'№{version}' in r['основание'] for r in second['расшифровка'])
                with pytest.raises(HTTPException) as err:
                    await rules.изменить(user, version, 'publish')
                assert err.value.status_code == 403
                shared = await rules.изменить(admin, version, 'publish')
                assert (await rules.активные('user'))[0][q['key']]['version'] == shared
                await rules.изменить(admin, shared, 'revoke')
                await rules.изменить(user, version, 'revoke')
                with pytest.raises(HTTPException) as err:
                    await rules.ответ(run, 'user', answer)
                assert err.value.status_code == 409
                assert len(await rules.история(user)) == 4
                assert (await report())[0]
            with tenancy.с_арендатором('another'):
                assert not await rules.история(user)
        finally:
            await db.close_pool()

    old = settings.pg_dsn
    loop = asyncio.SelectorEventLoop()
    try:
        with _окружение():
            object.__setattr__(settings, 'pg_dsn', dsn)
            loop.run_until_complete(check())
    finally:
        object.__setattr__(settings, 'pg_dsn', old)
        loop.close()

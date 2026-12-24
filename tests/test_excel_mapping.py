import asyncio

import openpyxl
import pytest

from test_chat_attachments_ingest import _окружение, ai, ape


def _таблица(tmp_path, name, headers, row):
    path = tmp_path / name
    book = openpyxl.Workbook()
    book.active.append(headers)
    book.active.append(row)
    book.save(path)
    return {'id': 1, 'name': name, 'path': str(path)}


def test_переименованные_колонки_при_загрузке(tmp_path):
    articles = _таблица(tmp_path, 'a.xlsx', ['Вид движения ДДС', 'Код', ' Статья_ДДС '],
                        ['Оплата услуг', 123, 'Связь'])
    bank = _таблица(tmp_path, 'b.xlsx', ['Тип операции', 'РАСЧЁТНЫЙ СЧЁТ', 'Дата операции',
                                       'Наименование контрагента', 'Сумма списания', 'Комментарий'],
                    ['Оплата поставщику', 'Основной', '12.02.2025', 'Оператор', 800, 'не импортировать'])
    with _окружение():
        summary = asyncio.run(ai.загрузить_вложения({'id': 'oddc'}, 'За 2025 год', [articles, bank],
                                                    нужные_сущности=set()))
        assert not summary['ошибки'] and not summary['ограничения']
        article, = ape.записи_без_демо('dds_article')
        assert (article['наименование'], article['вид_движения']) == ('Связь', 'Оплата услуг')
        operation, = ape.записи_без_демо('oddc_bank_operation')
        assert (operation['банк_счёт'], operation['дата'], operation['списание']) == ('Основной', '2025-02-12', 800)
        assert operation['контрагент'] == 'Оператор' and not operation.get('поступление')


def test_неоднозначная_колонка_не_замещает_данные(tmp_path):
    f = _таблица(tmp_path, 'Статьи ДДС.xlsx', ['Статья ДДС', 'Наименование', 'Вид движения'], ['А', 'Б', 'В'])
    with _окружение():
        summary = asyncio.run(ai.загрузить_вложения({'id': 'oddc'}, '', [f]))
        assert 'колонки 1, 2' in summary['ограничения'][0]
        with pytest.raises(ValueError, match='колонки 1, 2'):
            ape.data_run('oddc_dds_articles', reset=True, параметры={'path': f['path']})
        assert not ape.записи_без_демо('dds_article')


def test_ответ_на_викторину_доходит_до_импорта(tmp_path):
    f = _таблица(tmp_path, 'a.xlsx', ['Статья ДДС', 'Наименование', 'Вид движения'], ['А', 'Б', 'В'])
    with _окружение():
        question = ai.уточнить_колонки([f], {})
        assert question['field'] == 'наименование'
        assert [o['index'] for o in question['options']] == [1, 2]
        key = question['key']
        with pytest.raises(ValueError, match='не подходит'):
            ai.уточнить_колонки([f], {key: 3})
        assert ai.уточнить_колонки([dict(f, id=2)], {key: 2})['key'] != key
        assert ai.уточнить_колонки([f], {key: 2}) is None
        result = asyncio.run(ai.загрузить_вложения({'id': 'oddc'}, '', [f], нужные_сущности=set()))
        assert not result['ошибки'] and not result['ограничения']
        row, = ape.записи_без_демо('dds_article')
        assert row['наименование'] == 'Б'
        assert row['provenance']['параметры']['выбор_колонок'] == {'наименование': 2}


def test_конфликт_полей_и_дубли_сумм():
    with pytest.raises(ValueError, match='подходит для'):
        ape.сопоставить_колонки([['Сумма']], {}, {'колонки': ['А', 'Б'], 'синонимы': {'А': ['Сумма'], 'Б': ['Сумма']}})
    with pytest.raises(ValueError, match='колонки 2, 3'):
        ape.сопоставить_колонки([['Дата', 'Списание', ' Списание ']], {},
                               {'колонки': ['Дата'], 'любая': ['Списание', 'Поступление']})

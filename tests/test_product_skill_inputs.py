"""Проверки контрактов продуктовых навыков без платных прогонов."""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator


ROOT = Path(__file__).resolve().parents[1]


def шаблон(skill):
    return json.loads((ROOT / 'skills' / skill / 'template.json').read_text(encoding='utf-8'))


@pytest.mark.parametrize('skill,section,field', [
    ('market-sizing', 'размер_рынка', 'tam'),
    ('market-sizing', 'размер_рынка', 'sam'),
    ('market-sizing', 'размер_рынка', 'som'),
    ('experiment', 'выборка', 'размер_на_группу'),
    ('metrics-review', 'метрики', 'отклонение_процент'),
])
def test_неизвестное_число_не_равно_нулю(skill, section, field):
    schema = шаблон(skill)['json_schema']
    group = schema['properties'][section]
    obj = group.get('items', group)
    assert field in obj['required']
    check = Draft202012Validator(obj['properties'][field])
    assert check.is_valid(None)
    assert check.is_valid(10)
    assert not check.is_valid('10')
    assert not check.is_valid(False)


def test_передача_результата_и_доступ_к_источникам():
    root = ROOT / 'verticals' / 'product'
    manifest = json.loads((root / 'vertical.json').read_text(encoding='utf-8'))
    for scenario in manifest['содержит']['сценарии']:
        skill = scenario['id']
        if skill not in {'deep-research', 'market-sizing', 'experiment', 'metrics', 'metrics-review',
                         'okr', 'stakeholder-update', 'c4-diagram', 'mlsdd-writer', 'brd-nfr', 'cjm',
                         'summarize-interview', 'usability-review', 'wireframe', 'roadmap-update', 'wsjf'}:
            continue
        template = шаблон(skill)
        schema = template['json_schema']
        Draft202012Validator.check_schema(schema)
        assert 'итог' in schema['required'], skill
        for result in template['produces']:
            assert result['key'] in schema['properties'][result['path']]['items']['required'], skill
        contract = json.loads((root / scenario['контракт']).read_text(encoding='utf-8'))
        modules = contract['capability_request']['modules']
        assert modules == [{'id': 'Данные · ' + x['entity'], 'access': 'read'}
                           for x in template['inputs'].get('optional', []) if x['from'] == 'data'], skill
        graph = json.loads((root / scenario['агент']).read_text(encoding='utf-8'))['graph']
        node, report = graph['nodes']
        assert node['skill'] == skill and node['hitl'] is True
        assert report['out']['run'] is False and report['out']['hitl'] is True

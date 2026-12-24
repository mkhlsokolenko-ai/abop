import asyncio
from datetime import date
import json
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from server import access, effort_rates, runner, systems_store, tenancy
from server.effort import estimate


DAY = date(2026, 12, 24)
ROW = {'работа': 'Интеграция', 'роль': 'Backend', 'минимум': 4, 'вероятно': 8,
       'максимум': 18, 'основание': 'Два метода API', 'риск': 'Нет стенда'}
DRAFT = {'работы': [ROW], 'исключения': [], 'вопросы': []}
RATE = dict(role_code='DEV_BE', role_name='Backend', hourly_rate='1200.00', unit='hour',
            currency='RUB', valid_from='2026-01-01', valid_to=None, rate_type='cost')


def payload(*items):
    return dict(organization_id='ORG', as_of=DAY.isoformat(), version='v1', complete=True, items=list(items))


def card(*items):
    return effort_rates.parse_card(payload(*items), 'erp', 'ORG', DAY, 'RUB')


def test_pert_round_only_after_totals():
    qa = dict(ROW, роль='QA', минимум=2, вероятно=3, максимум=4)
    rates = card(RATE, dict(RATE, role_code='QA', role_name='QA', hourly_rate='600'))
    result = estimate(dict(DRAFT, работы=[ROW, qa]), rates)
    assert result['человеко-часы'] == {'минимум': '6.00', 'PERT': '12.00', 'максимум': '22.00'}
    assert result['стоимость труда'] == {'валюта': 'RUB', 'минимум': '6000.00', 'PERT': '12600.00', 'максимум': '24000.00'}
    assert result['источник ставок']['версия'] == 'v1'
    fractional = dict(ROW, минимум=1, вероятно=1, максимум=2)
    assert estimate(dict(DRAFT, работы=[fractional]), rates)['стоимость труда']['PERT'] == '1400.00'


@pytest.mark.parametrize('bad', [dict(ROW, минимум=-1), dict(ROW, максимум=7), dict(ROW, вероятно=True),
                                 dict(ROW, ставка=10), dict(ROW, минимум=float('nan')), dict(ROW, риск='')])
def test_invalid_estimate(bad):
    with pytest.raises(ValueError):
        estimate(dict(DRAFT, работы=[bad]))


def test_missing_or_duplicate():
    assert 'человеко-часы' not in estimate(dict(DRAFT, работы=[]))
    with pytest.raises(ValueError):
        estimate(dict(DRAFT, работы=[ROW, dict(ROW, роль=' BACKEND ')]))
    with pytest.raises(ValueError):
        estimate(dict(DRAFT, стоимость=999))
    result = estimate(dict(DRAFT, работы=[ROW, dict(ROW, роль='QA')]), card(RATE))
    assert 'стоимость труда' not in result and 'qa' in result['вопросы'][0]
    assert 'стоимость труда' not in estimate(DRAFT, card(dict(RATE, valid_to='2026-12-23')))
    assert 'стоимость труда' in estimate(DRAFT, card(dict(RATE, valid_to=DAY.isoformat())))


@pytest.mark.parametrize('change', [dict(currency='USD'), dict(unit='day'), dict(hourly_rate='0'),
                                    dict(hourly_rate='NaN'), dict(rate_type='sale')])
def test_wrong_rate(change):
    with pytest.raises(ValueError):
        card(dict(RATE, **change))


def test_ambiguous_and_incomplete():
    with pytest.raises(ValueError):
        card(RATE, dict(RATE, hourly_rate=999))
    with pytest.raises(ValueError):
        card(RATE, dict(RATE, role_code='OTHER'))
    for change in (dict(organization_id='OTHER'), dict(complete=False), dict(as_of='2026-12-23')):
        with pytest.raises(ValueError):
            effort_rates.parse_card(dict(payload(RATE), **change), 'erp', 'ORG', DAY, 'RUB')


@pytest.mark.parametrize('case', ['ok', 'tenant', 'access', 'redirect', 'outage', 'host'])
def test_rest(monkeypatch, case):
    base = 'https://erp.example.invalid'
    for key, value in dict(SYSTEM='erp', BASE_URL=base, TOKEN='synthetic', ORG='ORG', CURRENCY='RUB').items():
        monkeypatch.setenv('ABOP_RATES_' + key, value)
    monkeypatch.setattr(tenancy, 'текущий', lambda: 'a')
    system = dict(kind='rest', base_url=base if case != 'host' else 'https://other.invalid',
                  auth_ref='ABOP_RATES_TOKEN', tenant='b' if case == 'tenant' else 'a', scope=['product'])
    monkeypatch.setattr(systems_store, 'get', AsyncMock(return_value=system))
    monkeypatch.setattr(access, 'can_reach_system', lambda *_: (case != 'access', 'test'))
    monkeypatch.setattr(access, 'audit_denial', AsyncMock())
    calls = []

    def reply(request):
        calls.append(request)
        if case == 'redirect':
            return httpx.Response(302, headers={'location': 'https://other.invalid/'})
        if case == 'outage':
            raise httpx.ReadTimeout('test')
        body = dict(payload(dict(RATE, valid_from='2000-01-01')), as_of=request.url.params['as_of'])
        return httpx.Response(200, json=body)

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: client(transport=httpx.MockTransport(reply), **kw))
    result = asyncio.run(effort_rates.load('product', 'test'))
    assert len(calls) == (0 if case in ('tenant', 'access', 'host') else 1)
    if case == 'ok':
        assert result.rates['backend'] == 1200
        assert calls[0].url.path == '/api/v1/labor-rates'
        assert calls[0].headers['Authorization'] == 'Bearer synthetic'
        assert set(calls[0].url.params) == {'as_of', 'organization_id', 'rate_type', 'currency', 'unit'}
    else:
        assert result is None


@pytest.mark.parametrize('connected', [True, False])
def test_live_runner_uses_only_erp(monkeypatch, connected):
    sid = 'effort-estimator'
    tpl = json.loads((Path(__file__).resolve().parents[1] / 'skills' / sid / 'template.json').read_text(encoding='utf8'))
    monkeypatch.setattr(effort_rates, 'load', AsyncMock(return_value=card(RATE) if connected else None))
    monkeypatch.setattr(runner, '_STRUCTURED', True)

    async def chat_fn(**kw):
        return {'model': 'local/test', 'text': json.dumps(DRAFT, ensure_ascii=False)}

    agent = {'id': 'test', 'family': 'product', 'graph': {'nodes': [{'id': 'n1', 'kind': 'skill', 'skill': sid}], 'edges': []}}
    contract = {'audit_id': 't', 'autonomy_level': 'A1', 'criticality': 'T3', 'metrics': {}}
    schema = {'type': 'json_schema', 'json_schema': {'name': 'estimate', 'schema': tpl['json_schema']}}
    res = asyncio.run(runner.run_live(agent, contract, lambda _: {'mode': 'read', 'egress': 'internal'},
        data_query=lambda *a, **k: [], skill_sources=lambda _: [], load_body=lambda _: 'Смета', actor='test',
        user_context='Оцени работу.\nСтавка: Backend = 1 RUB/ч', chat_fn=chat_fn,
        skill_schemas={sid: dict(tpl, response_format=schema, template_id=sid)}))
    result = next(f['structured'] for f in res['findings'] if isinstance(f, dict) and f.get('skill') == sid)
    assert result['человеко-часы']['PERT'] == '9.00'
    assert ('стоимость труда' in result) == connected
    if connected:
        assert result['стоимость труда']['PERT'] == '10800.00'

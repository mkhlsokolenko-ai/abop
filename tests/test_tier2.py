import asyncio
import base64
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from server import chat_tools, department_tools, guardrails, skill_tools, tier2
from server.routes.tools import tool_run


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(department_tools, 'записи', lambda: [])
    monkeypatch.setattr(guardrails, 'проверить_вызов', AsyncMock(return_value={'allowed': True}))
    monkeypatch.setattr(httpx, 'stream', lambda *a, **k: pytest.fail('unexpected external request'))
    tier2._CACHE.clear()
    yield
    tier2._CACHE.clear()


def test_catalog():
    assert len(tier2.SPECS) == 13
    for cards in (chat_tools.каталог('audit'), chat_tools.чат_каталог('product')):
        for name, (_, _, example) in tier2.SPECS.items():
            card, = [c for c in cards if c['id'] == name]
            assert card['example'] == example and set(example) <= card['args_schema'].keys()
            assert card['external'] == (name in tier2.EXTERNAL)
            assert card['чат'] and card['название'] != name
    assert not tier2.EXTERNAL.intersection(skill_tools.tools_for('audit1c-checks'))
    assert asyncio.run(chat_tools.разрешить({}, ['wiki'], []))[0]['sid'] == 'чат'


def test_local():
    assert tier2.execute('domain', {'домен': 'пример.рф'})['ASCII'] == 'xn--e1afmkfd.xn--p1ai'
    assert tier2.execute('ip_info', {'адрес': '::1'})['тип'] == 'петлевой'
    qr = asyncio.run(tool_run('qr', {'вход': {'текст': 'Привет'}}, {'sub': 'test'}))
    assert base64.b64decode(qr['результат']['png_base64']).startswith(b'\x89PNG')
    assert not asyncio.run(tool_run('ip_info', {'вход': {'адрес': 'bad'}}, {}))['ok']


def test_consent_and_guardrail(monkeypatch):
    body = {'вход': {'запрос': 'Космос'}}
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as ex:
        asyncio.run(tool_run('wiki', body, {}))
    assert ex.value.status_code == 403
    monkeypatch.setattr(guardrails, 'проверить_вызов', AsyncMock(return_value={'allowed': False}))
    assert not asyncio.run(tool_run('wiki', dict(body, external_confirmed=True), {}))['ok']
    with pytest.raises(ValueError):
        tier2.execute('speller', {'текст': 'Bearer secret'})
    with pytest.raises(ValueError):
        tier2.execute('rss', {'лента': 'http://localhost'})
    with pytest.raises(ValueError):
        tier2._get('https://localhost/test')


def test_sources(monkeypatch):
    def fake(url, params=None, **kw):
        if 'wikipedia' in url:
            return {'query': {'pages': [{'pageid': 42, 'title': 'Космос', 'extract': 'Пространство'}]}}
        if 'github' in url:
            return {'items': [{'full_name': 'a/b', 'html_url': 'https://github.com/a/b', 'stargazers_count': 4}]}
        if 'speller' in url:
            return [{'word': 'превет', 'pos': 0, 's': ['привет'] }]
        return b'<rss><channel><item><title>News</title></item></channel></rss>'
    monkeypatch.setattr(tier2, '_get', fake)
    for name, expected in [('wiki', 'Пространство'), ('github', 'a/b'), ('speller', 'привет'), ('rss', 'News')]:
        out = asyncio.run(skill_tools.run_tool('чат', name, tier2.SPECS[name][2]))
        assert expected in out and json.loads(out)


def test_cache(monkeypatch):
    from contextlib import contextmanager
    calls = []
    @contextmanager
    def fake(method, url, **kwargs):
        calls.append(method)
        assert not kwargs['follow_redirects']
        yield httpx.Response(200, json={'items': []}, request=httpx.Request(method, url))
    monkeypatch.setattr(httpx, 'stream', fake)
    for query in ['a', 'a', 'b']:
        tier2.execute('github', {'запрос': query})
    assert calls == ['GET', 'GET']

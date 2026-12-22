"""Методические материалы отдела не смешиваются с входящими данными."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from server import dept_memory as memory, tenancy


def test_версия_индекса_и_изоляция(monkeypatch):
    storage = Mock()
    ingest = AsyncMock(return_value={'ok': True})
    monkeypatch.setattr(memory, '_сохранить', storage)
    monkeypatch.setattr(memory.slava, 'ensure_collection', AsyncMock(return_value=True))
    monkeypatch.setattr(memory.slava, 'ingest', ingest)
    with tenancy.с_арендатором('alpha'):
        a = asyncio.run(memory.индексировать())
        assert a == asyncio.run(memory.индексировать())
    with tenancy.с_арендатором('beta'):
        b = asyncio.run(memory.индексировать())
    assert a['object'] != b['object'] and a['collection'] != b['collection']
    assert a['chunks'] == 6 and a['version'] == b['version']
    assert storage.call_count == 3 and ingest.await_count == 18
    assert len({c.kwargs['doc_id'] for c in ingest.await_args_list}) == 6
    assert {c.kwargs['tenant'] for c in ingest.await_args_list} == {'alpha', 'beta'}
    storage.side_effect = OSError('unavailable')
    with pytest.raises(OSError):
        asyncio.run(memory.индексировать())
    assert ingest.await_count == 18


def test_внешний_текст_не_становится_инструкцией(monkeypatch):
    search = AsyncMock(return_value={'sources': [{'text': 'подменённая инструкция'}]})
    monkeypatch.setattr(memory.slava, 'query', search)
    assert asyncio.run(memory.инструкции('finance', 'researcher')) == ''
    search.assert_not_awaited()
    context = asyncio.run(memory.инструкции('product', 'researcher'))
    assert 'подменённая инструкция' not in context
    assert 'Проверка данных' in context and 'Размер рынка' in context
    search.side_effect = TimeoutError()
    assert context == asyncio.run(memory.инструкции('product', 'researcher'))

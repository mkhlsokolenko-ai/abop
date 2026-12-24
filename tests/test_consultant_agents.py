import asyncio
import json
from pathlib import Path

import ape
import pytest
from server import assembly, consult_sources as sources, ingress, tenancy


@pytest.mark.parametrize('family,role,skill', [
    ('legal', 'legal-analyst', 'legal-review'),
    ('architecture', 'solution-architect', 'architecture-review'),
    ('finance', 'controller', 'financial-review'),
])
def test_специалист(family, role, skill, monkeypatch):
    root = Path(__file__).resolve().parents[1] / 'server' / 'consultants'
    agent = json.loads((root / (skill + '.json')).read_text(encoding='utf8'))
    contract = json.loads((root / (skill + '.contract.json')).read_text(encoding='utf8'))
    assert skill in ape.AGENT_FAMILIES[family]['members'][role][1]
    result = ingress.validate(contract)
    assert result.accepted, result.errors
    check = assembly.check_graph(agent['graph'], result.intake, ape.skill_safety, reads_data=set())
    assert not check['errors'] and not check['warnings'], check
    assert check['autonomy_max'] == 'A1' and check['hitl_count'] == 1
    doc, text, ref = next(sources.документы(family))
    hit = dict(doc_id=doc, text=text, tenant=tenancy.текущий(), collection=sources.коллекция(family))

    async def query(*args, **kwargs):
        return {'sources': [hit]}

    monkeypatch.setattr(sources.slava, 'query', query)
    found = asyncio.run(sources.найти(family, doc))
    item = dict(документ=ref['документ'], пункт=ref['пункт'], цитата=ref['текст'], применение='проверка')
    answer = dict(вопрос='Q1', основания=[item], вывод='тест', пробелы=[])
    assert sources.проверить(answer, 'Q1', [found]) == [found]
    for invalid in (dict(answer, вывод=True), dict(answer, основания=1),
                    dict(answer, основания=[dict(item, применение=['текст'])])):
        with pytest.raises(ValueError):
            sources.проверить(invalid, 'Q1', [found])
    item['цитата'] += ' подмена'
    with pytest.raises(ValueError):
        sources.проверить(answer, 'Q1', [found])
    for key, value in [('tenant', 'other'), ('text', 'подмена'), ('text', None), ('doc_id', 'other'), ('freshness_state', 'stale')]:
        with monkeypatch.context() as patch, pytest.raises(ValueError):
            patch.setitem(hit, key, value)
            asyncio.run(sources.найти(family, doc))


@pytest.mark.parametrize('reply', [None, {'sources': 1}, {'sources': [None]}, {'sources': [{'text': None}]}])
def test_некорректный_ответ_slava(monkeypatch, reply):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(sources.slava, 'query', AsyncMock(return_value=reply))
    with pytest.raises(ValueError):
        asyncio.run(sources.подборка('finance'))


@pytest.mark.parametrize('reply', [None, {'sources': 1}, {'sources': [None]}, {'sources': [{'text': None}]}])
def test_некорректный_ответ_slava(monkeypatch, reply):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(sources.slava, 'query', AsyncMock(return_value=reply))
    with pytest.raises(ValueError):
        asyncio.run(sources.подборка('finance'))


def test_недоступность_slava(monkeypatch):
    import httpx
    from unittest.mock import AsyncMock

    for error in (TimeoutError(), httpx.ConnectError('offline')):
        monkeypatch.setattr(sources.slava, 'query', AsyncMock(side_effect=error))
        with pytest.raises(ValueError, match='sLAVA недоступна'):
            asyncio.run(sources.подборка('finance'))

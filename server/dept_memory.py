"""Методики отдела: оригинал в MinIO, индекс в sLAVA, доверенный текст из пакета.

В индекс не отправляем результаты задач и запросы пользователей. Поиск только ранжирует
разрешённые разделы текущей версии; внешний текст не становится инструкцией агента.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import re
from functools import lru_cache
from pathlib import Path

from . import slava, tenancy
from .config import settings


_КНИГА = Path(__file__).resolve().parents[1] / 'verticals/product/memory/methods.md'
_ТЕМЫ = {
    'researcher': ('discovery', 'market'), 'market-research': ('market', 'discovery'),
    'competitive-analysis': ('market',), 'business-canvas': ('market', 'economics'),
    'jtbd-formulator': ('discovery',), 'idea-scorer': ('discovery', 'economics'),
    'infra-planner': ('economics',), 'unit-economics-checker': ('economics', 'market'),
    'dashboard-builder': ('metrics',), 'flow-metrics': ('metrics',),
    'weekly-update': ('metrics', 'delivery'), 'plan-portfolio': ('delivery', 'metrics'),
}


@lru_cache(maxsize=1)
def разделы():
    текст = _КНИГА.read_text(encoding='utf-8').replace('\r\n', '\n')
    версия = hashlib.sha256(текст.encode()).hexdigest()
    чанки = {}
    for блок in текст.split('\n## ')[1:]:
        ключ, _, тело = блок.strip().partition(' | ')
        if not re.fullmatch('[a-z-]+', ключ) or ключ in чанки or not 1 <= len(тело) <= 1500:
            raise ValueError('Некорректный раздел методики продукта')
        чанки[ключ] = f'[product/{версия[:16]}/{ключ}] ' + тело
    if not {'evidence', 'delivery', *(k for темы in _ТЕМЫ.values() for k in темы)} <= чанки.keys():
        raise ValueError('Не хватает разделов методики продукта')
    return версия, текст, чанки


def _адрес():
    tenant = tenancy.текущий()
    org = hashlib.sha256(tenant.encode()).hexdigest()[:24]
    return tenant, f'dept_{org}_product_methods', f'departments/{org}/product/methods'


def _сохранить(key, data):
    from minio import Minio
    if not settings.minio_password:
        raise RuntimeError('MinIO не настроен')
    client = Minio(settings.minio_internal, access_key=settings.minio_user,
                   secret_key=settings.minio_password, secure=False)
    client.put_object(settings.minio_bucket, key, io.BytesIO(data), len(data),
                      content_type='text/markdown; charset=utf-8')


async def индексировать():
    """Только при явной установке методик. Повтор той же версии имеет те же doc_id."""
    tenant, коллекция, путь = _адрес()
    версия, текст, чанки = разделы()
    key = f'{путь}/{версия}.md'
    await asyncio.to_thread(_сохранить, key, текст.encode())
    if not await slava.ensure_collection(коллекция, tenant=tenant):
        raise RuntimeError('Коллекция методик недоступна')
    for имя, блок in чанки.items():
        doc = f'{версия[:16]}-{имя}'
        ответ = await slava.ingest(коллекция, doc + '.md', блок, tenant=tenant, replace=True, doc_id=doc)
        if not ответ or ответ.get('error') or ответ.get('ok') is False:
            raise RuntimeError('Индекс не принял раздел ' + имя)
    return {'object': key, 'collection': коллекция, 'version': версия, 'chunks': len(чанки)}


async def инструкции(отдел, навык):
    if отдел != 'product':
        return ''
    _, _, чанки = разделы()
    темы = _ТЕМЫ.get(навык, ('delivery',))
    tenant, коллекция, _ = _адрес()
    запрос = ' '.join(чанки[k].split('\n', 1)[0] for k in темы)
    try:
        ответ = await asyncio.wait_for(slava.query(коллекция, запрос, tenant=tenant, top_k=3), 2)
        тексты = [s.get('text') for s in ответ.get('sources', []) if isinstance(s, dict)]
        темы = sorted(темы, key=lambda k: тексты.index(чанки[k]) if чанки[k] in тексты else len(тексты))
    except Exception:  # Нет индекса или недоступен поиск — та же редакция из пакета.
        pass
    return '\n\nМетодики отдела продукта:\n' + '\n\n'.join(чанки[k] for k in ('evidence', *темы))

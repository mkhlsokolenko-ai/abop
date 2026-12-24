"""Версионированный проверочный корпус. sLAVA ищет, но не устанавливает правила."""
import hashlib
import json
from datetime import date

from . import slava, tenancy


ИСТОЧНИКИ = {
    'legal': [
        ('152-ФЗ', 'ст. 5 ч. 2', 'ред. 26.07.2026',
         'https://www.consultant.ru/document/cons_doc_LAW_61801/96fbc469f91f57235cc842a85e0516a99f23dc85/',
         'Обработка персональных данных должна ограничиваться достижением конкретных, заранее определенных и законных целей. Не допускается обработка персональных данных, несовместимая с целями сбора персональных данных.'),
        ('152-ФЗ', 'ст. 5 ч. 5', 'ред. 26.07.2026',
         'https://www.consultant.ru/document/cons_doc_LAW_61801/96fbc469f91f57235cc842a85e0516a99f23dc85/',
         'Содержание и объем обрабатываемых персональных данных должны соответствовать заявленным целям обработки. Обрабатываемые персональные данные не должны быть избыточными по отношению к заявленным целям их обработки.'),
    ],
    'architecture': [
        ('RFC 9110', '9.2.2', '2022-06', 'https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.2',
         'A request method is considered "idempotent" if the intended effect on the server of multiple identical requests with that method is the same as the effect for a single such request.'),
    ],
    'finance': [
        ('Проверочная методика TCO', '1', '2026-12-23', 'ABOP:finance-check-v1',
         'Сравнивай полную стоимость вариантов при одинаковой нагрузке, валюте и горизонте. Для постоянных ежемесячных затрат без дисконтирования TCO = разовые расходы + число месяцев × ежемесячные расходы. Не учитывай один расход дважды.'),
    ],
}


def коллекция(отдел):
    org = hashlib.sha256(tenancy.текущий().encode()).hexdigest()[:24]
    return f'slava_dept_{org}_consult_check_{отдел}'


def документы(отдел):
    for запись in ИСТОЧНИКИ[отдел]:
        данные = dict(zip(('документ', 'пункт', 'редакция', 'адрес', 'текст'), запись))
        текст = ' | '.join(запись)
        ключ = 'ref-' + hashlib.sha256(текст.encode()).hexdigest()[:24]
        yield ключ, текст, данные


async def найти(отдел, ключ):
    tenant = tenancy.текущий()
    имя = коллекция(отдел)
    for doc, текст, данные in документы(отдел):
        if doc != ключ:
            continue
        import httpx
        try:
            ответ = await slava.query(имя, данные['текст'], tenant=tenant, top_k=5)
        except (httpx.HTTPError, TimeoutError) as ex:
            raise ValueError('sLAVA недоступна, сверка источников не выполнена') from ex
        hits = ответ.get('sources') if isinstance(ответ, dict) else None
        if not isinstance(hits, list):
            raise ValueError('некорректный ответ sLAVA')
        for hit in hits:
            if not isinstance(hit, dict) or not isinstance(hit.get('text'), str):
                continue
            if (hit.get('doc_id') == doc and hit.get('collection') == имя and hit.get('tenant') == tenant
                    and hit['text'].strip() == текст and hit.get('freshness_state') not in ('stale', 'expired')):
                return dict(данные, doc_id=doc)
    raise ValueError('нет сверенной редакции источника в sLAVA')


async def индексировать():
    """Только явный вызов оператора. Никаких запросов пользователей или содержимого задач."""
    tenant = tenancy.текущий()
    for отдел in ИСТОЧНИКИ:
        имя = коллекция(отдел)
        if not await slava.ensure_collection(имя, tenant=tenant):
            raise RuntimeError('не создана коллекция ' + имя)
        for doc, текст, _ in документы(отдел):
            result = await slava.ingest(имя, doc + '.txt', текст, tenant=tenant, doc_id=doc, replace=True)
            if not result or result.get('error') or result.get('ok') is False:
                raise RuntimeError('ошибка индексации ' + doc)
            yield await найти(отдел, doc)


async def подборка(отдел):
    if отдел == 'legal' and not date(2026, 12, 23) <= date.today() <= date(2027, 1, 22):
        raise ValueError('нужна повторная сверка редакции правовых источников')
    return [await найти(отдел, doc) for doc, _, _ in документы(отдел)]


def проверить(выход, qid, документы):
    if (not isinstance(выход, dict) or выход.get('вопрос') != qid or выход.get('пробелы') != []
            or not isinstance(выход.get('основания'), list) or not выход['основания']
            or not isinstance(выход.get('вывод'), str) or not выход['вывод'].strip()):
        raise ValueError('вопрос не закрыт источниками')
    ссылки = []
    for x in выход['основания']:
        if not isinstance(x, dict) or not isinstance(x.get('применение'), str) or not x['применение'].strip():
            raise ValueError('не описано применение нормы')
        совпали = [d for d in документы if (d['документ'], d['пункт'], d['текст']) ==
                   (x.get('документ'), x.get('пункт'), x.get('цитата'))]
        if len(совпали) != 1:
            raise ValueError('цитата не совпадает с пунктом документа')
        ссылки.append(совпали[0])
    if len(json.dumps(выход, ensure_ascii=False)) > 6000:
        raise ValueError('нужен краткий ответ')
    return ссылки

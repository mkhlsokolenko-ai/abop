"""Предварительная смета по декомпозиции и проверенным ставкам учётной системы."""
from decimal import Decimal, ROUND_HALF_UP

_HOURS = ("минимум", "вероятно", "максимум")


def _key(value):
    return ' '.join(value.casefold().split())


def _number(value):
    if type(value) not in (float, int) or not 0 <= value <= 1_000_000:
        raise ValueError('Некорректное число человеко-часов.')
    return Decimal(str(value))


def _scenarios(values):
    low, mode, high = values
    expected = (low + 4 * mode + high) / 6
    return {k: format(v.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP), 'f')
            for k, v in zip(('минимум', 'PERT', 'максимум'), (low, expected, high))}


def estimate(data, rate_card=None):
    if not isinstance(data, dict) or set(data) != {'работы', 'исключения', 'вопросы'}:
        raise ValueError('Нужны работы, исключения и вопросы без готовых итогов.')
    rows = data['работы']
    if not isinstance(rows, list) or len(rows) > 60:
        raise ValueError('Ожидается до 60 работ.')
    for key in ('вопросы', 'исключения'):
        if not isinstance(data[key], list) or any(not isinstance(s, str) or not s.strip() for s in data[key]):
            raise ValueError('Ожидается список непустых строк: ' + key)
    if not rows:
        return {'итог': 'Недостаточно данных для оценки.',
                'вопросы': data['вопросы'] or ['Каковы объём работ и критерии приёмки?']}
    rates = rate_card.rates if rate_card else {}
    seen, groups, details = set(), {}, []
    fields = ('работа', 'роль', 'основание', 'риск')
    for row in rows:
        if (not isinstance(row, dict) or set(row) != set(fields + _HOURS)
                or any(not isinstance(row[k], str) or not row[k].strip() for k in fields)):
            raise ValueError('Нужны работа, роль, основание, риск и три оценки часов.')
        role = _key(row['роль'])
        pair = role, _key(row['работа'])
        if pair in seen:
            raise ValueError('Повтор работы для одной роли.')
        seen.add(pair)
        hours = [_number(row[k]) for k in _HOURS]
        if hours != sorted(hours) or not hours[1]:
            raise ValueError('Нужно 0 ≤ минимум ≤ вероятно ≤ максимум и вероятно > 0.')
        group = groups.setdefault(role, [Decimal(0)] * 3)
        for i, value in enumerate(hours):
            group[i] += value
        details.append({**row, 'PERT_ч': _scenarios(hours)['PERT']})
    result = {'итог': 'Предварительно по указанным работам. Человеко-часы не равны сроку.',
              'человеко-часы': _scenarios([sum(column) for column in zip(*groups.values())]),
              'по ролям': [{'роль': role, **_scenarios(values)} for role, values in groups.items()],
              'работы': details, 'исключения': data['исключения'], 'вопросы': list(data['вопросы'])}
    missing = sorted(groups.keys() - rates.keys())
    if missing:
        result['вопросы'].append('Нет проверенных ставок учётной системы: ' + ', '.join(missing))
    else:
        # Суммируем сценарии до округления, иначе дробные часы искажают бюджет.
        cost = [sum(rates[role] * h[i] for role, h in groups.items()) for i in range(3)]
        result['стоимость труда'] = {'валюта': rate_card.currency, **_scenarios(cost)}
        result['источник ставок'] = {'система': rate_card.system, 'на дату': rate_card.as_of,
                                    'версия': rate_card.version}
    return result

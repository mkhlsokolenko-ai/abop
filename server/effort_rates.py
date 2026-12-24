"""Ставки ролей: чтение полной версии справочника для одного tenant и даты UTC."""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
import asyncio
import json
import logging
import os
import re
from urllib.parse import urlsplit

import httpx

from .effort import _key


@dataclass(frozen=True)
class RateCard:
    system: str
    as_of: str
    version: str
    currency: str
    rates: dict[str, Decimal]


def parse_card(payload, system, org, day, currency):
    if (not isinstance(payload, dict) or payload.get('organization_id') != org
            or payload.get('as_of') != day.isoformat() or payload.get('complete') is not True
            or payload.get('next') or not isinstance(payload.get('items'), list)
            or not 1 <= len(payload['items']) <= 2000):
        raise ValueError('Неполный срез ставок или другая организация/дата')
    version = payload.get('version')
    if not isinstance(version, str) or not re.fullmatch(r'[\w.:-]{1,100}', version):
        raise ValueError('Нет версии справочника')
    rates, owners = {}, {}
    for item in payload['items']:
        if not isinstance(item, dict):
            raise ValueError('Неверная запись')
        start = date.fromisoformat(item['valid_from'])
        end = date.fromisoformat(item['valid_to']) if item['valid_to'] is not None else date.max
        if not start <= day <= end:
            continue
        amount = item['hourly_rate']
        if (item['currency'] != currency or item['unit'] != 'hour' or item['rate_type'] != 'cost'
                or not re.fullmatch(r'[0-9]{1,9}(?:\.[0-9]{1,4})?', str(amount)) or Decimal(str(amount)) <= 0):
            raise ValueError('Несовместимая ставка')
        code = item['role_code']
        if not isinstance(code, str) or not _key(code) or _key(code) in owners:
            raise ValueError('Пустой или повторный код роли')
        for label in (code, item.get('role_name', code)):
            if not isinstance(label, str) or not _key(label) or owners.get(_key(label), code) != code:
                raise ValueError('Неоднозначная роль')
            owners[_key(label)] = code
            rates[_key(label)] = Decimal(str(amount))
    return RateCard(system, day.isoformat(), version, currency, rates)


async def load(family, actor):
    from . import access, systems_store, tenancy
    sid = os.getenv('ABOP_RATES_SYSTEM')
    if not sid or not actor or not family or family == '*':
        return None
    try:
        system = await systems_store.get(sid)
        tenant = tenancy.текущий()
        if (not system or not tenant or tenant != system.get('tenant') or not system.get('scope')
                or not access.can_reach_system(family, system)[0]):
            await access.audit_denial(actor, family, sid, 'effort:rates', 'нет доступа к ставкам')
            return None
        base = os.environ['ABOP_RATES_BASE_URL'].rstrip('/')
        url = urlsplit(base)
        if (system.get('kind') != 'rest' or base != system['base_url'].rstrip('/')
                or url.scheme != 'https' or not url.hostname or url.username is not None
                or url.query or url.fragment or system.get('auth_ref') != 'ABOP_RATES_TOKEN'):
            raise ValueError('Настройки системы не совпадают')
        token = os.environ['ABOP_RATES_TOKEN'].strip()
        org = os.environ['ABOP_RATES_ORG'].strip()
        currency = os.environ['ABOP_RATES_CURRENCY']
        if not token or not org or not re.fullmatch('[A-Z]{3}', currency):
            raise ValueError('Настройки справочника')
        day = datetime.now(timezone.utc).date()
        params = dict(organization_id=org, as_of=day.isoformat(), currency=currency, rate_type='cost', unit='hour')
        async def fetch():
            async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False) as client:
                async with client.stream('GET', base + '/api/v1/labor-rates', params=params,
                                         headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'}) as r:
                    if r.status_code != 200:
                        raise ValueError('Нет полного ответа')
                    body = bytearray()
                    async for chunk in r.aiter_bytes():
                        if len(body) + len(chunk) > 1024 * 1024:
                            raise ValueError('Слишком большой ответ')
                        body.extend(chunk)
                    return json.loads(body, parse_float=Decimal)
        payload = await asyncio.wait_for(fetch(), timeout=8)
        return parse_card(payload, sid, org, day, currency)
    except Exception as exc:  # Сбой учётной системы не отменяет оценку в часах.
        logging.getLogger(__name__).warning('effort.rates_unavailable: %s', type(exc).__name__)
        return None

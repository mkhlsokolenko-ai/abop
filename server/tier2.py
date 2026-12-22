"""Справочные инструменты: фиксированные публичные API и локальные операции."""
from __future__ import annotations

import base64
import hashlib
import io
import ipaddress
import json
import re
import threading
import time
from collections import OrderedDict
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

from . import tier2_data

_FEEDS = {
    "python": "https://blog.python.org/feeds/posts/default?alt=rss",
    "hn": "https://news.ycombinator.com/rss",
    "nasa": "https://www.nasa.gov/feed/",
    "lenta": "https://lenta.ru/rss/news",
}
SPECS = {
    "wiki": ("Википедия", "Найти статьи и краткие выдержки из Википедии (ru, en)", {"запрос": "Космос", "язык": "ru"}),
    "domain": ("Домен", "Разобрать домен или адрес: имя, зона и IDN без обращения к сети", {"домен": "пример.рф"}),
    "speller": ("Орфография", "Проверить открытый текст через Яндекс Спеллер (до 2000 символов)", {"текст": "превет мир"}),
    **tier2_data.SPECS,
    "github": ("GitHub", "Найти публичные репозитории по названию или теме", {"запрос": "fastapi"}),
    "rss": ("Новостные ленты", "Прочитать ленту из списка: " + ", ".join(_FEEDS), {"лента": "hn"}),
    "qr": ("QR-код", "Создать PNG из текста или ссылки на сервере без внешнего API", {"текст": "https://example.org"}),
    "ip_info": ("IP-адрес", "Определить версию и класс адреса без обращения к сети", {"адрес": "192.0.2.1"}),
}
EXTERNAL = set(SPECS) - {"qr", "domain", "ip_info"}
_HOSTS = set(tier2_data.HOSTS) | {urlsplit(u).hostname for u in _FEEDS.values()} | {
    "ru.wikipedia.org", "en.wikipedia.org", "api.github.com", "speller.yandex.net"}
_CACHE = OrderedDict()
_LOCK = threading.Lock()
_LIMIT = 2_000_000


def _get(url, params=None, *, xml=False, form=None):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in _HOSTS:
        raise ValueError("Источник не разрешён")
    key = hashlib.sha256(str(httpx.URL(url, params=params) if params else url).encode()).digest()
    if form is None:
        with _LOCK:
            hit = _CACHE.get(key)
            if hit and hit[0] > time.monotonic():
                return hit[1] if xml else json.loads(hit[1])
    with httpx.stream("POST" if form else "GET", url, params=params, data=form,
                      headers={"User-Agent": "ABOP/1.0 (public reference tools)", "Accept-Encoding": "identity"},
                      follow_redirects=False, timeout=8) as response:
        response.raise_for_status()
        if response.headers.get("content-encoding", "identity") != "identity":
            raise ValueError("Источник вернул неподдерживаемое сжатие")
        data = bytearray()
        start = time.monotonic()
        for chunk in response.iter_bytes():
            if len(data) + len(chunk) > _LIMIT or time.monotonic() - start > 12:
                raise ValueError("Превышен лимит ответа источника")
            data.extend(chunk)
    raw = bytes(data)
    result = raw if xml else json.loads(raw)
    if form is None and len(raw) <= 256_000:
        with _LOCK:
            _CACHE[key] = time.monotonic() + 300, raw
            if len(_CACHE) > 64:
                _CACHE.popitem(last=False)
    return result


def _field(args, key, limit=160):
    value = args.get(key)
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise ValueError(f"Поле «{key}»: от 1 до {limit} символов")
    return value.strip()


def _local(name, args):
    if name == "qr":
        import qrcode
        text = _field(args, "текст", 500)
        image = io.BytesIO()
        qrcode.make(text, box_size=5).save(image, format="PNG")
        return {"текст": "QR-код создан", "png_base64": base64.b64encode(image.getvalue()).decode("ascii")}
    if name == "ip_info":
        value = _field(args, "адрес", 45)
        if '%' in value:
            raise ValueError("Укажите IP без идентификатора интерфейса")
        try:
            ip = ipaddress.ip_address(value)
        except ValueError:
            raise ValueError("Ожидается IPv4 или IPv6") from None
        kind = next((title for match, title in ((ip.is_loopback, "петлевой"), (ip.is_link_local, "канальный"),
                    (ip.is_multicast, "многоадресный"), (ip.is_global, "глобальный")) if match), "неглобальный")
        return {"адрес": str(ip), "версия": f"IPv{ip.version}", "тип": kind}
    value = _field(args, "домен", 500)
    host = urlsplit(value if '://' in value else '//' + value).hostname or ''
    ascii_host = host.rstrip('.').encode('idna').decode('ascii')
    labels = ascii_host.split('.')
    if (len(labels) < 2 or labels[-1].isdigit() or len(ascii_host) > 253 or
            not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels)):
        raise ValueError("Некорректное доменное имя")
    return {"домен": ascii_host.encode().decode('idna'), "ASCII": ascii_host, "зона": labels[-1]}


def _external(name, args):
    if name in tier2_data.SPECS:
        result = tier2_data.run(name, args, _get)
        if 'ошибка' in result:
            raise ValueError(result['ошибка'])
        return result
    if name == "rss":
        feed = _field(args, "лента", 20).lower()
        if feed not in _FEEDS:
            raise ValueError("Выберите ленту: " + ", ".join(_FEEDS))
        raw = _get(_FEEDS[feed], xml=True)
        if b'<!' + b'DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper() or b'\x00' in raw:
            raise ValueError("Неподдерживаемая лента")
        items = ElementTree.fromstring(raw).findall('.//item')[:10]
        return {"источник": _FEEDS[feed], "новости": [{"название": (i.findtext('title') or '')[:180],
                "ссылка": (i.findtext('link') or '')[:350]} for i in items]}
    if name == "speller":
        text = _field(args, "текст", 2000)
        errors = _get("https://speller.yandex.net/services/spellservice.json/checkText",
                      form={"text": text, "lang": "ru,en"})
        return {"ошибок": len(errors), "варианты": [{"слово": e['word'], "позиция": e['pos'],
                "замены": e.get('s', [])[:3]} for e in errors[:30]]}
    query = _field(args, "запрос")
    if name == "github":
        result = _get("https://api.github.com/search/repositories", {"q": query, "per_page": 5})
        return {"репозитории": [{"имя": r['full_name'], "ссылка": r['html_url'], "звёзды": r['stargazers_count'],
                "описание": (r.get('description') or '')[:220]} for r in result['items']]}
    lang = args.get('язык') or 'ru'
    if lang not in ('ru', 'en'):
        raise ValueError("Язык: ru или en")
    base = f"https://{lang}.wikipedia.org"
    result = _get(base + '/w/api.php', {"action": "query", "generator": "search", "gsrsearch": query,
                  "gsrlimit": 3, "prop": "extracts", "exintro": 1, "explaintext": 1, "exchars": 600,
                  "format": "json", "formatversion": 2})
    if 'error' in result:
        raise ValueError("Википедия отклонила запрос")
    return {"статьи": [{"заголовок": p['title'], "ссылка": f"{base}/?curid={p['pageid']}",
            "выдержка": p.get('extract', '')[:600]} for p in result.get('query', {}).get('pages', [])]}


def response(text):
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict) or 'guardrail' in data:
        return {"ok": False, "ошибка": text, "артефакты": []}
    result = data if 'png_base64' in data else {"текст": text}
    return {"ok": True, "результат": result, "артефакты": [], "потеряны": []}


def execute(name, args):
    if name not in SPECS or not isinstance(args, dict):
        raise ValueError("Проверьте инструмент и аргументы")
    try:
        if name not in EXTERNAL:
            return _local(name, args)
        if any(isinstance(v, str) and re.search(r'(?i)bearer\s+|-----BEGIN |(?:token|password|api[_-]?key)\s*[:=]|sk-[\w-]{16,}', v)
               for v in args.values()):
            raise ValueError("Не отправляйте секреты внешнему источнику")
        return _external(name, args)
    except (httpx.HTTPError, json.JSONDecodeError, ElementTree.ParseError, KeyError, TypeError, UnicodeError, IndexError):
        raise ValueError("Источник недоступен или вернул неожиданный ответ") from None

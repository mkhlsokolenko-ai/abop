# -*- coding: utf-8 -*-
"""Инструменты источников отдела «Продакт»: web_search, web_reader, market_intel, open_data.

Сеть — только из процесса API (у песочницы её нет). Закрытые для егресса прода источники (RapidAPI,
OpenRouter, Google News, Wikidata, Jina, Brave) идут через реле abop-relay: наружу уходят имя
источника и плоские параметры, ключи живут в env Vercel; ключ самого реле —
secrets.прочитать("sources/relay") или env ABOP_RELAY_KEY. Открытые API читаются напрямую.
Всё, что вернул источник, ложится записями в Data Plane (сущности ref_*, TTL, провенанс с рецептом
source:<имя>) — агент получает компактный дайджест, остальное дочитывает через data_query.
Формы ответов сверены 19.12.2026 (C:/Temp/abopops/src_samples).
"""
import asyncio
import hashlib
import ipaddress
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote, urlsplit

import httpx

from . import dataplane_records as dr

TOOLS = frozenset({"web_search", "web_reader", "market_intel", "open_data"})

RELAY_URL = os.getenv("ABOP_RELAY_URL") or "https://abop-relay.vercel.app"
SECRET_NAME = "sources/relay"
UA = "Mozilla/5.0 (X11; Linux x86_64) abop-source-tools/1.0"
MAX_BODY = 5 * 1024 * 1024
# TTL записей по назначению, сек: новости протухают быстро, справочники живут месяц
TTL = {"news": 3 * 86400, "search": 7 * 86400, "jobs": 86400, "fx": 6 * 3600, "catalog": 86400,
       "page": 7 * 86400, "stats": 30 * 86400, "ref": 30 * 86400}


class SourceError(Exception):
    """Источник или реле отказали; текст уже без секретов."""


# ── аргументы и примитивы ───────────────────────────────────────────────────────────────────────

def _arg(args: dict, *names, default=None):
    """Первое непустое значение из синонимов (рус/англ) — та же дисциплина, что у реле: params|параметры."""
    for n in names:
        v = args.get(n)
        if v is not None and v != "":
            return v
    return default


def _int(v, default: int, hi: int) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        n = default
    return max(1, min(n, hi))


def _obj(v) -> dict:
    """Параметры: объект или JSON-строка; иначе — ошибка (плоский словарь проверяет реле)."""
    if v is None or v == "":
        return {}
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            raise SourceError("параметры — объект JSON")
    if not isinstance(v, dict):
        raise SourceError("параметры — объект (плоские пары имя=значение)")
    return {str(k): x for k, x in v.items() if x is not None and x != ""}


def _id(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:20]


def _clean(v, limit: int = 600) -> str:
    s = re.sub(r"\s+", " ", str(v if v is not None else "")).strip()
    return s[:limit]


def _plain(v, limit: int = 600) -> str:
    """Текст источника без HTML-разметки (Brave и Google подсвечивают совпадения тегами)."""
    return _clean(re.sub(r"<[^>]+>", " ", str(v if v is not None else "")), limit)


def _num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _salary(raw):
    """JSON-LD зарплата (MonetaryAmount: minValue/maxValue/value, currency, unitText) → строка."""
    if not isinstance(raw, dict):
        return raw
    lo, hi, cur = raw.get("minValue"), raw.get("maxValue"), raw.get("currency") or ""
    unit = f"/{raw.get('unitText')}" if raw.get("unitText") else ""
    if lo or hi:
        return f"{lo or ''}{'–' if lo and hi else ''}{hi or ''} {cur}{unit}".strip()
    val = raw.get("value") or raw.get("median")
    return f"{val} {cur}{unit}".strip() if val else None


def _decode(content: bytes, ctype: str) -> str:
    m = re.search(r"charset=([\w\-]+)", ctype or "")
    try:
        return content.decode((m.group(1) if m else "utf-8").lower())
    except (LookupError, UnicodeDecodeError):
        return content.decode("utf-8", "replace")


def _json(content: bytes, ctype: str = ""):
    try:
        return json.loads(content)
    except ValueError:
        raise SourceError(f"источник вернул не JSON ({_clean(ctype, 60)})")


def _xml(content: bytes):
    try:
        return ET.fromstring(content)  # байты: кодировку парсер берёт из декларации (у ЦБ — windows-1251)
    except ET.ParseError as ex:
        raise SourceError(f"нечитаемый XML: {ex}")


def _local_host(host: str) -> bool:
    """Адрес внутри сети (loopback, приватные, link-local) — не читаем: и через реле тоже не просим."""
    h = (host or "").strip().lower()
    if h == "localhost" or h.endswith((".local", ".internal", ".localhost")):
        return True
    try:
        return not ipaddress.ip_address(h).is_global
    except ValueError:
        return False


def _render(rows: list, keys: tuple, limit: int = 10, width: int = 180) -> str:
    out = []
    for i, r in enumerate(rows[:limit], 1):
        parts = [f"{k}={_clean(r.get(k), width)}" for k in keys if r.get(k) not in (None, "", [])]
        out.append(f"{i}. " + " | ".join(parts))
    return "\n".join(out)


# ── сеть ────────────────────────────────────────────────────────────────────────────────────────

_KEY = {"v": None, "t": 0.0}


async def _relay_key() -> str:
    """Ключ реле: env (тесты, локальный запуск) или OpenBao; положительный ответ кэшируем на 5 минут."""
    env = os.getenv("ABOP_RELAY_KEY")
    if env:
        return env.strip()
    now = time.time()
    if _KEY["v"] and now - _KEY["t"] < 300:
        return _KEY["v"]
    try:
        from . import secrets
        v = await asyncio.to_thread(secrets.прочитать, SECRET_NAME)
    except Exception:  # noqa: BLE001 — недоступное хранилище = нет ключа, причина агенту не нужна
        v = None
    if v:
        _KEY.update(v=str(v).strip(), t=now)
    return _KEY["v"]


async def _relay(source: str, *, params=None, path=None, url=None, timeout: float = 30.0):
    """POST /api/relay → (байты, content-type). Ошибка реле/поставщика — SourceError без секретов."""
    key = await _relay_key()
    if not key:
        raise SourceError("нет ключа реле (OpenBao secret/abop/sources/relay)")
    body = {"source": source}
    if params:
        body["params"] = params
    if path:
        body["path"] = path
    if url:
        body["url"] = url
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5.0)) as c:
            r = await c.post(RELAY_URL + "/api/relay", json=body,
                             headers={"x-abop-relay-key": key, "Accept": "*/*"})
    except httpx.HTTPError as ex:
        raise SourceError(f"реле недоступно: {type(ex).__name__}")
    if r.status_code != 200:
        detail = ""
        try:
            j = r.json()
            detail = str(j.get("error", "")) + (f" ({j.get('detail')})" if j.get("detail") else "")
        except ValueError:
            pass
        raise SourceError(f"реле {source}: {r.status_code} {detail}".strip())
    return r.content, r.headers.get("content-type", "")


async def _get(url: str, *, params=None, headers=None, timeout: float = 20.0) -> bytes:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5.0), follow_redirects=True) as c:
            r = await c.get(url, params=params, headers={"User-Agent": UA, "Accept": "*/*", **(headers or {})})
    except httpx.HTTPError as ex:
        raise SourceError(f"{urlsplit(url).netloc}: сеть — {type(ex).__name__}")
    if r.status_code != 200:
        raise SourceError(f"{urlsplit(url).netloc}: HTTP {r.status_code}")
    if len(r.content) > MAX_BODY:
        raise SourceError("ответ больше 5 МБ")
    return r.content


# ── Data Plane ──────────────────────────────────────────────────────────────────────────────────

def _store(entity: str, rows: list, *, ttl: int, source: str, tool: str, ctx: dict) -> int:
    """Записать пачку с провенансом; id обязателен, та же id позже = новая версия записи."""
    now = time.time()
    recs = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        rid = r.get("id") or _id(json.dumps(r, sort_keys=True, ensure_ascii=False, default=str))
        prov = {"fetched_at": now, "recipe": f"source:{source}", "source": source, "tool": tool,
                "skill": ctx.get("sid") or "", "actor": ctx.get("actor") or "", "run": ctx.get("trace_id") or ""}
        recs.append({**r, "id": str(rid), "ttl_sec": ttl, "provenance": prov})
    if not recs:
        return 0
    return dr.append(entity, recs)


def _tail(entity: str, n: int, source: str, extra: str = "") -> str:
    out = f"\n\nData Plane: {entity} — {n} записей, рецепт source:{source}; подробнее data_query {{\"entity\":\"{entity}\",\"limit\":50}}"
    return out + (f"\n{extra}" if extra else "")


# ── нормализаторы реле: (байты, content-type, параметры) → [(сущность, записи)], доп. дайджест ─────

def _n_news(content, ctype, p):
    j = _json(content, ctype)
    rows = [{"id": f"NTD:{a.get('article_id') or _id(a.get('link'))}", "title": a.get("title"), "url": a.get("link"),
             "snippet": _plain(a.get("snippet"), 600), "publisher": a.get("source_name"),
             "published": a.get("published_datetime_utc") or a.get("published_at"), "source": "news"}
            for a in (j.get("data") or []) if isinstance(a, dict)]
    return [("ref_news", rows)], ""


def _n_google_search(content, ctype, p):
    j = _json(content, ctype)
    rows = [{"id": f"GS:{_id(r.get('url'))}", "query": j.get("search_term"), "rank": r.get("position"),
             "title": r.get("title"), "url": r.get("url"), "snippet": _plain(r.get("description"), 600),
             "published": r.get("timestamp"), "source": "google_search"}
            for r in (j.get("results") or []) if isinstance(r, dict)]
    kw = [k.get("keyword") for k in ((j.get("related_keywords") or {}).get("keywords") or []) if isinstance(k, dict)]
    extra = ("похожие запросы: " + ", ".join(str(k) for k in kw[:10])) if kw else ""
    return [("ref_search_hit", rows)], extra


def _n_brave(content, ctype, p):
    j = _json(content, ctype)
    q = j.get("query") or {}
    rows = [{"id": f"BR:{_id(r.get('url'))}", "query": q.get("original"), "rank": i, "title": r.get("title"),
             "url": r.get("url"), "snippet": _plain(r.get("description"), 600),
             "published": r.get("page_age") or r.get("age"), "language": r.get("language"), "source": "brave"}
            for i, r in enumerate(((j.get("web") or {}).get("results") or []), 1) if isinstance(r, dict)]
    rel = q.get("related_queries") or []
    extra = ("похожие запросы: " + ", ".join(str(x) for x in rel[:8])) if rel else ""
    return [("ref_search_hit", rows)], extra


def _n_crunchbase(content, ctype, p):
    j = _json(content, ctype)
    rows = []
    for e in (j.get("entities") or []):
        if not isinstance(e, dict):
            continue
        ident = e.get("identifier") or {}
        rows.append({"id": f"CB:{ident.get('permalink') or ident.get('uuid') or _id(ident.get('value'))}",
                     "name": ident.get("value"), "description": _clean(e.get("short_description"), 500),
                     "facets": e.get("facet_ids"), "source": "crunchbase"})
    return [("ref_company", rows)], ""


def _n_yahoo(content, ctype, p):
    j = _json(content, ctype)
    tk = (j.get("meta") or {}).get("ticker")
    rows = [{"id": f"YF:{a.get('guid') or _id(a.get('link'))}", "title": a.get("title"), "url": a.get("link"),
             "snippet": _plain(a.get("description"), 600), "published": a.get("pubDate"), "ticker": tk,
             "source": "yahoo_finance"}
            for a in (j.get("body") or []) if isinstance(a, dict)]
    return [("ref_news", rows)], ""


def _n_reddit(content, ctype, p):
    j = _json(content, ctype)
    d = j.get("data") if isinstance(j, dict) else None
    posts = (d.get("posts") if isinstance(d, dict) else None) or (j.get("posts") if isinstance(j, dict) else None) \
        or (j if isinstance(j, list) else [])
    rows = [{"id": f"RD:{a.get('id')}", "title": a.get("title"), "text": _clean(a.get("selftext"), 1500),
             "subreddit": a.get("subreddit"), "author": a.get("author"), "score": a.get("score") or a.get("ups"),
             "comments": a.get("num_comments"),
             "url": f"https://www.reddit.com{a.get('permalink')}" if a.get("permalink") else a.get("url"),
             "published": a.get("created_at_iso"), "source": "reddit"}
            for a in posts if isinstance(a, dict)]
    return [("ref_reddit_post", rows)], ""


def _n_jobs_active(content, ctype, p):
    j = _json(content, ctype)
    items = j if isinstance(j, list) else (j.get("data") or j.get("jobs") or [])
    rows = [{"id": f"AJ:{a.get('id')}", "title": a.get("title"), "organization": a.get("organization"),
             "url": a.get("url"), "location": (a.get("locations_derived") or [""])[0] or a.get("location_type"),
             "remote": a.get("remote_derived"), "employment_type": a.get("employment_type"),
             "salary_raw": a.get("salary_raw"), "salary": _salary(a.get("salary_raw")), "published": a.get("date_posted"),
             "ats": a.get("source_domain"), "source": "active_job_db"}
            for a in items if isinstance(a, dict)]
    return [("ref_job", rows)], ""


def _n_google_news(content, ctype, p):
    root = _xml(content)
    rows = []
    for it in root.iter("item"):
        src = it.find("source")
        rows.append({"id": f"GN:{_id(it.findtext('guid') or it.findtext('link'))}", "title": it.findtext("title"),
                     "url": it.findtext("link"), "published": it.findtext("pubDate"),
                     "publisher": src.text if src is not None else None,
                     "publisher_url": src.get("url") if src is not None else None,
                     "snippet": _clean(re.sub(r"<[^>]+>", " ", it.findtext("description") or ""), 400),
                     "source": "google_news"})
    return [("ref_news", rows)], ""


def _n_openrouter(content, ctype, p):
    j = _json(content, ctype)
    q = str(p.get("q") or "").lower()
    cat, price = [], []
    for m in (j.get("data") or []):
        if not isinstance(m, dict) or (q and q not in f"{m.get('id')} {m.get('name')}".lower()):
            continue
        pr = m.get("pricing") or {}
        cat.append({"id": f"OR:{m.get('id')}", "model": m.get("id"), "name": m.get("name"), "created": m.get("created"),
                    "context_length": m.get("context_length"), "open_weight": m.get("is_open_weight"),
                    "modality": (m.get("architecture") or {}).get("modality"),
                    "provider": str(m.get("id")).split("/")[0], "source": "openrouter"})
        price.append({"id": f"OR:{m.get('id')}", "model": m.get("id"), "prompt_per_token": pr.get("prompt"),
                      "completion_per_token": pr.get("completion"), "cache_read_per_token": pr.get("input_cache_read"),
                      "currency": "USD", "source": "openrouter"})
    return [("ref_model_catalog", cat), ("ref_api_price", price)], f"всего моделей в каталоге: {j.get('total_count')}"


def _n_wikidata(content, ctype, p):
    j = _json(content, ctype)
    vars_ = (j.get("head") or {}).get("vars") or []
    rows = []
    for b in ((j.get("results") or {}).get("bindings") or []):
        row = {v: (b.get(v) or {}).get("value") for v in vars_}
        rows.append({**row, "id": f"WD:{_id(json.dumps(row, sort_keys=True))}", "query": _clean(p.get("query"), 500),
                     "source": "wikidata"})
    return [("ref_wikidata", rows)], ""


def _iss_rows(j: dict) -> list:
    """MOEX ISS JSON: {блок: {columns, data}} → строки с именем блока. Пустой блок (рынок закрыт)
    ISS присылает описанием полей — колонки id/name/short_title — такие пропускаем."""
    rows = []
    if isinstance(j, dict):
        for block, b in j.items():
            cols = b.get("columns") if isinstance(b, dict) else None
            if not cols or list(cols[:3]) == ["id", "name", "short_title"]:
                continue
            for d in (b.get("data") or []):
                r = dict(zip(cols, d))
                rows.append({**r, "id": f"MOEX:{block}:{_id(json.dumps(d, default=str))}", "block": block,
                             "source": "moex"})
    return rows


def _n_moex_iss(content, ctype, p):
    if "json" in (ctype or ""):
        return [("ref_moex", _iss_rows(_json(content, ctype)))], ""
    text = _decode(content, ctype)  # CSV в windows-1251: много блоков через пустую строку — отдаём текстом
    return [("ref_moex", [{"id": f"MOEXCSV:{_id(p.get('path'), text[:200])}", "path": p.get("path"),
                           "text": text[:20000], "source": "moex"}])], ""


def _n_generic(content, ctype, p):
    """Незнакомая форма: первый список словарей (в глубину до двух уровней) → сущность источника; иначе текст."""
    entity = p.get("_entity") or "ref_raw"
    try:
        j = _json(content, ctype)
    except SourceError:
        text = _decode(content, ctype)
        return [(entity, [{"id": f"RAW:{_id(text[:200])}", "text": text[:20000], "source": p.get("_source")}])], ""
    rows = []
    if isinstance(j, list):
        rows = [x for x in j if isinstance(x, dict)]
    elif isinstance(j, dict):
        for v in j.values():
            cand = [x for x in v if isinstance(x, dict)] if isinstance(v, list) else \
                [x for vv in v.values() if isinstance(vv, list) for x in vv if isinstance(x, dict)] if isinstance(v, dict) else []
            if cand:
                rows = cand[:50]
                break
    if not rows:
        raise SourceError("форма ответа не распознана (нет списка объектов)")
    rows = [{**r, "id": f"{p.get('_source')}:{_id(json.dumps(r, sort_keys=True, ensure_ascii=False, default=str))}",
             "source": p.get("_source")} for r in rows]
    return [(entity, rows)], ""


# источник реле: (ключ TTL, сущность, ключи дайджеста, нормализатор, подсказка агенту)
_MARKET = {
    "news":              ("news", "ref_news", ("title", "url", "publisher", "published"), _n_news,
                          "запрос: query, limit<=20, country (US…), lang (en/ru…)"),
    "google_news":       ("news", "ref_news", ("title", "url", "publisher", "published"), _n_google_news,
                          "RSS Google News: q, hl (en-US), gl (US), ceid (US:en)"),
    "yahoo_news":        ("news", "ref_news", ("title", "url", "published"), _n_yahoo, "новости по тикеру: ticker (AAPL)"),
    "reddit":            ("news", "ref_reddit_post", ("title", "subreddit", "score", "comments", "url"), _n_reddit,
                          "посты: query"),
    "google_search":     ("search", "ref_search_hit", ("rank", "title", "url", "snippet"), _n_google_search,
                          "выдача Google: query, limit<=20, related_keywords=true"),
    "jobs_active":       ("jobs", "ref_job", ("title", "organization", "location", "employment_type", "salary", "url"),
                          _n_jobs_active, "ATS-вакансии за 7 дней: limit<=50, location, description (текст поиска)"),
    "crunchbase":        ("ref", "ref_company", ("name", "description", "facets"), _n_crunchbase,
                          "организации: query, collection_ids=organizations, limit<=20"),
    "trends_daily":      ("jobs", "ref_trend", ("title", "traffic", "region"), _n_generic,
                          "тренды дня Google: region_code (US, RU…) — 19.12.2026 поставщик отвечал 400 parsing error"),
    "trends_regions":    ("ref", "ref_trend_region", ("code", "name"), _n_generic, "коды регионов трендов, без параметров"),
    "openrouter_models": ("catalog", "ref_model_catalog", ("model", "context_length", "open_weight", "modality"),
                          _n_openrouter, "каталог LLM OpenRouter + цены за токен (ref_api_price); фильтр: q — подстрока id/названия"),
    "wikidata":          ("ref", "ref_wikidata", (), _n_wikidata,
                          "SPARQL: query (format=json подставляется); строки → ref_wikidata"),
    "moex_iss":          ("fx", "ref_moex", ("SECID", "TRADEDATE", "LAST", "CBRFIX"), _n_moex_iss,
                          "MOEX ISS: путь .json внутри /iss/ + params (например /iss/engines/stock/markets/shares/boards/TQBR/securities.json); JSON → строки по блокам, CSV → текст"),
}


def _market_params(src: str, params: dict) -> dict:
    """Плоские параметры: скаляры, limit с потолком; для wikidata — format=json."""
    out = {}
    for k, v in params.items():
        if isinstance(v, (dict, list)):
            raise SourceError(f"параметр «{k}» — плоский, не объект/список")
        out[str(k)] = _int(v, 10, 50) if k == "limit" else v
    if src == "wikidata":
        if not out.get("query"):
            raise SourceError("нужен SPARQL query")
        out["format"] = "json"
    return out


# ── web_search / web_reader ─────────────────────────────────────────────────────────────────────

async def _web_search(args: dict, ctx: dict) -> str:
    q = str(_arg(args, "запрос", "query", "q") or "").strip()
    if not q:
        return 'укажите запрос: {"запрос": "…", "лимит": 10, "страна": "US", "язык": "en", "свежесть": "pm"}'
    if len(q) > 500:
        raise SourceError("запрос длиннее 500 знаков")
    params = {"q": q, "count": _int(_arg(args, "лимит", "count", "limit", default=10), 10, 20)}
    for k, names, pat in (("country", ("страна", "country"), r"[A-Za-z]{2}"),
                          ("search_lang", ("язык", "search_lang", "lang"), r"[A-Za-z]{2}"),
                          ("freshness", ("свежесть", "freshness"), r"(pd|pw|pm|py|\d{4}-\d{2}-\d{2}(?:\.\.\d{4}-\d{2}-\d{2})?)")):
        v = _arg(args, *names)
        if v:
            if not re.fullmatch(pat, str(v)):
                raise SourceError(f"«{names[0]}» — неверный формат")
            params[k] = str(v)
    content, ctype = await _relay("brave", params=params)
    pairs, extra = _n_brave(content, ctype, params)
    entity, rows = pairs[0]
    n = await asyncio.to_thread(_store, entity, rows, ttl=TTL["search"], source="brave", tool="web_search", ctx=ctx)
    head = f"web_search «{q}»: {n} результатов"
    if not rows:
        return head + " — пусто, уточните запрос"
    lines = [f"{i}. {_clean(r.get('title'), 120)} — {r.get('url')}"
             + (f" ({r.get('published')})" if r.get("published") else "")
             + (f"\n   {_clean(r.get('snippet'), 200)}" if r.get("snippet") else "")
             for i, r in enumerate(rows[:10], 1)]
    return head + "\n" + "\n".join(lines) + _tail(entity, n, "brave", extra)


def _reader_field(text: str, label: str) -> str:
    m = re.search(rf"^{label}:[ \t]*(.*)$", text, re.M)
    return _clean(m.group(1), 300) if m else ""


async def _web_reader(args: dict, ctx: dict) -> str:
    url = str(_arg(args, "url", "адрес", "ссылка") or "").strip()
    if not url:
        return 'укажите url: {"url": "https://…", "потолок": 6000}'
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.netloc or u.username or u.password or _local_host(u.hostname):
        raise SourceError("url — только http(s) публичной страницы, без логина и пароля")
    cap = _int(_arg(args, "потолок", "max_chars", "limit", default=6000), 6000, 20000)
    content, ctype = await _relay("reader", url=url, timeout=40)
    text = _decode(content, ctype)
    title, src, pub = _reader_field(text, "Title"), _reader_field(text, "URL Source"), _reader_field(text, "Published Time")
    main = text.split("Markdown Content:", 1)[1].strip() if "Markdown Content:" in text else text
    rows = [{"id": f"PAGE:{_id(src or url)}", "url": src or url, "title": title, "published": pub,
             "content": main[:50000], "chars": len(main), "source": "reader"}]
    n = await asyncio.to_thread(_store, "ref_web_page", rows, ttl=TTL["page"], source="reader", tool="web_reader", ctx=ctx)
    if not main:
        return f"web_reader {url}: страница пустая"
    out = main[:cap]
    if len(main) > cap:
        out += f"\n\n…обрезано: показано {cap} из {len(main)} знаков; полный текст — data_query ref_web_page (id {rows[0]['id']})"
    meta = " — ".join(x for x in (title, src or url, pub) if x)
    return out + (f"\n\n({meta}; Data Plane: ref_web_page, {n} запись)" if meta or n else "")


# ── market_intel ────────────────────────────────────────────────────────────────────────────────

async def _market_intel(args: dict, ctx: dict) -> str:
    src = str(_arg(args, "источник", "source") or "").strip()
    if src not in _MARKET:
        return ("источники market_intel (через реле; параметры — плоский объект «параметры»):\n"
                + "\n".join(f"- {k} — {v[4]}" for k, v in _MARKET.items()))
    ttl_key, entity0, keys, norm, _ = _MARKET[src]
    params = _market_params(src, _obj(_arg(args, "параметры", "params", default={})))
    params.update(_source=src, _entity=entity0)
    path = _arg(args, "путь", "path")
    if path and src != "moex_iss":
        raise SourceError("путь задаётся только для moex_iss")
    content, ctype = await _relay(src, params={k: v for k, v in params.items() if not k.startswith("_")}, path=path,
                                  timeout=40 if src in ("wikidata", "crunchbase", "yahoo_news", "reddit") else 30)
    pairs, extra = norm(content, ctype, params)
    total, first = 0, None
    for entity, rows in pairs:
        total += await asyncio.to_thread(_store, entity, rows, ttl=TTL[ttl_key], source=src, tool="market_intel", ctx=ctx)
        if first is None and rows:
            first = (entity, rows)
    if first is None:
        return f"market_intel {src}: пусто" + (f" ({extra})" if extra else "")
    entity, rows = first
    if src == "moex_iss" and "text" in rows[0]:
        body = _clean(rows[0]["text"], 1500)
    else:
        body = _render(rows, keys or tuple(k for k in rows[0] if k not in ("id", "query", "source")) or ("title",),
                       15 if len(rows) > 10 and src in ("wikidata", "trends_regions") else 10, 160)
    out = f"market_intel {src}: {total} записей" + (f" ({' + '.join(e for e, _ in pairs)})" if len(pairs) > 1 else "")
    return out + "\n" + body + _tail(entity, total, src, extra)


# ── open_data: прямые открытые API ───────────────────────────────────────────────────────────────

async def _o_cbr(p):
    date = str(_arg(p, "дата", "date", default="") or "")
    if date and not re.fullmatch(r"\d{2}/\d{2}/\d{4}", date):
        raise SourceError("дата — ДД/ММ/ГГГГ")
    root = _xml(await _get("https://www.cbr.ru/scripts/XML_daily.asp", params={"date_req": date} if date else None,
                           headers={"Accept": "application/xml"}))
    on = root.get("Date")
    rows = [{"id": f"CBR:{v.findtext('CharCode')}:{on}", "charcode": v.findtext("CharCode"),
             "nominal": _num(v.findtext("Nominal")), "name": v.findtext("Name"), "rate": _num(v.findtext("Value")),
             "base": "RUB", "date": on, "source": "cbr"}
            for v in root.iter("Valute")]
    return "ref_fx_rate", rows


async def _o_moex(p):
    cur = str(_arg(p, "валюта", "currency", default="USD")).upper()
    if not re.fullmatch(r"[A-Z]{3}", cur):
        raise SourceError("валюта — код из трёх букв (USD, EUR, CNY)")
    j = _json(await _get("http://iss.moex.com/iss/engines/currency/markets/selt/rates.json",
                         params={"currency": cur, "iss.meta": "off", "iss.only": "marketdata"}))
    rows = []
    for r in _iss_rows({"marketdata": j.get("marketdata") if isinstance(j, dict) else None}):
        r = dict(r, id=f"MOEX:{r.get('SECID')}:{r.get('TRADEDATE')}:{r.get('TRADETIME')}", base=cur, quote="RUB")
        r.pop("block", None)
        rows.append(r)
    return "ref_fx_rate", rows


async def _o_fx(p):
    base = str(_arg(p, "база", "base", default="USD")).upper()
    if not re.fullmatch(r"[A-Z]{3}", base):
        raise SourceError("база — код из трёх букв (USD, EUR)")
    j = _json(await _get(f"https://open.er-api.com/v6/latest/{base}"))
    if j.get("result") != "success":
        raise SourceError(f"er-api: {_clean(j.get('result-type'), 120)}")
    nxt = j.get("time_next_update_utc")
    return "ref_fx_rate", [{"id": f"ERAPI:{base}:{c}", "base": base, "charcode": c, "rate": v,
                            "next_update": nxt, "source": "er_api"} for c, v in (j.get("rates") or {}).items()]


async def _o_hn(p, tag):
    q = str(_arg(p, "запрос", "query", default="") or "")
    n = _int(_arg(p, "лимит", "limit", default=10), 10, 50)
    # вакансии — по дате (свежие сверху), истории — по релевантности
    path = "search_by_date" if tag == "job" else "search"
    j = _json(await _get(f"https://hn.algolia.com/api/v1/{path}", params={"query": q, "tags": tag, "hitsPerPage": n}))
    hits = [h for h in (j.get("hits") or []) if isinstance(h, dict)]
    if tag == "job":
        return "ref_job", [{"id": f"HN:{h.get('objectID')}", "title": h.get("title"), "url": h.get("url"),
                            "text": _clean(h.get("job_text") or h.get("story_text"), 1500), "author": h.get("author"),
                            "published": h.get("created_at"), "source": "hn_jobs"} for h in hits]
    return "ref_hn_story", [{"id": f"HN:{h.get('objectID')}", "title": h.get("title") or _clean(h.get("story_text"), 200),
                             "url": h.get("url"), "points": h.get("points"), "comments": h.get("num_comments"),
                             "author": h.get("author"), "published": h.get("created_at"),
                             "hn_url": f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                             "source": "hn"} for h in hits]


async def _o_remoteok(p):
    q = str(_arg(p, "запрос", "query", default="") or "").lower()
    n = _int(_arg(p, "лимит", "limit", default=10), 10, 50)
    j = _json(await _get("https://remoteok.com/api", headers={"Accept": "application/json"}))
    rows = []
    for it in j:
        if not isinstance(it, dict) or not it.get("id"):  # первый элемент — условия API, не вакансия
            continue
        blob = " ".join([str(it.get("position") or it.get("title") or ""), str(it.get("company") or ""),
                         " ".join(it.get("tags") or [])]).lower()
        if q and q not in blob:
            continue
        rows.append({"id": f"ROK:{it['id']}", "title": it.get("position") or it.get("title"),
                     "company": it.get("company"), "url": it.get("url") or it.get("apply_url"),
                     "location": it.get("location"), "tags": it.get("tags"),
                     "salary_min": it.get("salary_min"), "salary_max": it.get("salary_max"),
                     "remote": it.get("remote"), "published": it.get("date"), "source": "remoteok"})
        if len(rows) >= n:
            break
    return "ref_job", rows


async def _o_pageviews(p):
    art, start, end = _arg(p, "статья", "article"), str(_arg(p, "с", "start") or ""), str(_arg(p, "по", "end") or "")
    if not art or not start or not end:
        raise SourceError("нужны статья, с и по (ГГГГММДД)")
    proj = str(_arg(p, "проект", "project", default="en.wikipedia"))
    gran = str(_arg(p, "шаг", "granularity", default="monthly"))
    if not re.fullmatch(r"[\w\-]+\.[\w\-]+", proj) or gran not in ("daily", "weekly", "monthly"):
        raise SourceError("проект вида en.wikipedia; шаг — daily/weekly/monthly")
    if not re.fullmatch(r"\d{8}", start) or not re.fullmatch(r"\d{8}", end):
        raise SourceError("даты — ГГГГММДД")
    j = _json(await _get("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
                         f"{proj}/all-access/all-agents/{quote(str(art), safe='')}/{gran}/{start}/{end}"))
    rows = [{"id": f"PV:{it.get('project')}:{it.get('article')}:{it.get('timestamp')}", "project": it.get("project"),
             "article": it.get("article"), "granularity": it.get("granularity"), "period": it.get("timestamp"),
             "views": it.get("views"), "source": "wikimedia"} for it in (j.get("items") or [])]
    return "ref_wiki_pageviews", rows


async def _o_npm(p):
    pkg = str(_arg(p, "пакет", "package") or "")
    period = str(_arg(p, "период", "period", default="last-month"))
    if (".." in pkg or not re.fullmatch(r"(?:@[\w\-]+/)?[\w\-.]{1,120}", pkg) or pkg.startswith((".", "_", "/"))
            or not re.fullmatch(r"last-(?:day|week|month|\d+-days)", period)):
        raise SourceError("пакет — имя npm (left-pad, @scope/name); период — last-day/last-week/last-month/last-N-days")
    j = _json(await _get(f"https://api.npmjs.org/downloads/point/{period}/{quote(pkg, safe='')}"))
    return "ref_package_downloads", [{"id": f"NPM:{pkg}:{period}:{j.get('start')}", "ecosystem": "npm",
                                      "package": pkg, "period": period, "downloads": j.get("downloads"),
                                      "start": j.get("start"), "end": j.get("end"), "source": "npm"}]


async def _o_dockerhub(p):
    repo = str(_arg(p, "репозиторий", "repo", default="library/python"))
    if not re.fullmatch(r"[\w\-]+/[\w\-.]+", repo):
        raise SourceError("репозиторий — namespace/name (library/python)")
    j = _json(await _get(f"https://hub.docker.com/v2/repositories/{repo}"))
    return "ref_docker_repo", [{"id": f"DH:{j.get('namespace')}/{j.get('name')}",
                                "repo": f"{j.get('namespace')}/{j.get('name')}",
                                "description": _clean(j.get("description"), 500), "stars": j.get("star_count"),
                                "pulls": j.get("pull_count"), "last_updated": j.get("last_updated"),
                                "source": "dockerhub"}]


async def _o_gdelt(p):
    q = _arg(p, "запрос", "query")
    if not q:
        raise SourceError("нужен запрос")
    n = _int(_arg(p, "лимит", "limit", default=10), 10, 50)
    j = _json(await _get("https://api.gdeltproject.org/api/v2/doc/doc",
                         params={"query": str(q)[:300], "mode": "artlist", "maxrecords": n, "format": "json",
                                 "sort": "hybridrel"}, headers={"Accept": "application/json"}))
    rows = [{"id": f"GDELT:{_id(a.get('url'))}", "title": a.get("title"), "url": a.get("url"),
             "published": a.get("seendate"), "publisher": a.get("domain"), "language": a.get("language"),
             "country": a.get("sourcecountry"), "source": "gdelt"}
            for a in (j.get("articles") or []) if isinstance(a, dict)]
    return "ref_news", rows


async def _o_openalex(p):
    q, year = _arg(p, "запрос", "поиск", "search"), _arg(p, "год", "year")
    if not q and not year:
        raise SourceError("нужен запрос или год")
    if year and not re.fullmatch(r"\d{4}", str(year)):
        raise SourceError("год — ГГГГ")
    n = _int(_arg(p, "лимит", "limit", default=10), 10, 25)
    params = {"per-page": n, "select": "id,doi,title,publication_year,cited_by_count,type,primary_location,authorships"}
    if q:
        params["search"] = str(q)[:300]
    if year:
        params["filter"] = f"publication_year:{year}"
    j = _json(await _get("https://api.openalex.org/works", params=params))
    rows = []
    for w in (j.get("results") or []):
        loc = w.get("primary_location") or {}
        rows.append({"id": f"OA:{str(w.get('id') or '').rsplit('/', 1)[-1]}", "title": w.get("title"),
                     "year": w.get("publication_year"), "doi": w.get("doi"), "citations": w.get("cited_by_count"),
                     "type": w.get("type"), "venue": (loc.get("source") or {}).get("display_name"),
                     "oa": loc.get("is_oa"),
                     "authors": [(a.get("author") or {}).get("display_name") for a in (w.get("authorships") or [])[:5]],
                     "source": "openalex"})
    return "ref_paper", rows


async def _o_se(p):
    tag = str(_arg(p, "тег", "tag", default="product-management"))
    site = str(_arg(p, "сайт", "site", default="stackoverflow"))
    if not re.fullmatch(r"[\w;\-]+", tag) or not re.fullmatch(r"[\w\-]+", site):
        raise SourceError("тег — слова через ;, сайт — например stackoverflow")
    n = _int(_arg(p, "лимит", "limit", default=10), 10, 50)
    j = _json(await _get("https://api.stackexchange.com/2.3/questions",
                         params={"order": "desc", "sort": "activity", "tagged": tag, "site": site, "pagesize": n}))
    rows = [{"id": f"SE:{it.get('question_id')}", "title": it.get("title"), "url": it.get("link"),
             "score": it.get("score"), "answers": it.get("answer_count"), "views": it.get("view_count"),
             "tags": it.get("tags"), "created": it.get("creation_date"), "source": "stackexchange"}
            for it in (j.get("items") or [])]
    return "ref_stack_question", rows


# источник: (ключ TTL, ключи дайджеста, адаптер, подсказка)
_OPEN = {
    "cbr_rates":           ("fx", ("charcode", "nominal", "name", "rate", "date"), _o_cbr,
                            "курсы ЦБ РФ: дата (ДД/ММ/ГГГГ; по умолчанию сегодня)"),
    "moex_rates":          ("fx", ("SECID", "LAST", "BID", "OFFER", "CBRFIX", "TRADEDATE"), _o_moex,
                            "курсы MOEX ISS: валюта (USD, EUR, CNY)"),
    "fx_rates":            ("fx", ("charcode", "rate"), _o_fx, "кросс-курсы open.er-api: база (USD)"),
    "hn_search":           ("search", ("points", "comments", "title", "url", "published"),
                            lambda p: _o_hn(p, "story"), "Hacker News: запрос, лимит"),
    "hn_jobs":             ("jobs", ("title", "url", "published"), lambda p: _o_hn(p, "job"),
                            "вакансии «Who is hiring» (HN): запрос, лимит"),
    "remoteok_jobs":       ("jobs", ("title", "company", "location", "tags", "url"), _o_remoteok, "Remote OK: запрос, лимит"),
    "wikipedia_pageviews": ("stats", ("article", "period", "views"), _o_pageviews,
                            "просмотры статьи Википедии: статья, с, по (ГГГГММДД), проект, шаг"),
    "npm_downloads":       ("stats", ("package", "period", "downloads", "start", "end"), _o_npm,
                            "загрузки npm: пакет, период (last-month)"),
    "dockerhub_repo":      ("stats", ("repo", "stars", "pulls", "last_updated"), _o_dockerhub,
                            "репозиторий Docker Hub: репозиторий (library/python)"),
    "gdelt_news":          ("news", ("title", "url", "publisher", "published"), _o_gdelt,
                            "новости GDELT (не чаще 1 запроса в 5 с): запрос, лимит"),
    "openalex_works":      ("stats", ("title", "year", "citations", "venue", "doi"), _o_openalex,
                            "научные работы OpenAlex: запрос, год, лимит"),
    "stackexchange":       ("stats", ("title", "score", "answers", "tags", "url"), _o_se,
                            "вопросы Stack Exchange: тег, сайт, лимит"),
}
_LONG = {"cbr_rates", "fx_rates", "moex_rates", "openalex_works", "stackexchange", "wikipedia_pageviews"}


async def _open_data(args: dict, ctx: dict) -> str:
    src = str(_arg(args, "источник", "source") or "").strip()
    if src not in _OPEN:
        return ("источники open_data (открытые API напрямую с прода; параметры — в args или объекте «параметры»):\n"
                + "\n".join(f"- {k} — {v[3]}" for k, v in _OPEN.items()))
    ttl_key, keys, fn, _ = _OPEN[src]
    p = {k: v for k, v in args.items() if k not in ("источник", "source", "параметры", "params")}
    p.update(_obj(_arg(args, "параметры", "params", default={})))
    entity, rows = await fn(p)
    n = await asyncio.to_thread(_store, entity, rows, ttl=TTL[ttl_key], source=src, tool="open_data", ctx=ctx)
    if not rows:
        return f"open_data {src}: пусто" + (" — вне торгов MOEX блок marketdata пуст" if src == "moex_rates" else "")
    show = min(len(rows), 60 if src in _LONG else 12)
    out = f"open_data {src}: {n} записей" + (f" (в дайджесте первые {show})" if show < n else "")
    return out + "\n" + _render(rows, keys, show, 160) + _tail(entity, n, src)


# ── вход ────────────────────────────────────────────────────────────────────────────────────────

async def run(name: str, args, *, sid: str = "", actor: str = "", trace_id: str = "", family: str = "") -> str:
    """Вызывается из skill_tools._run_tool_core после guardrails. Ошибки — текстом с «ошибка инструмента»
    (так спан abop.tool получает исход error); секретов в тексте не бывает."""
    args = args if isinstance(args, dict) else {}
    ctx = {"sid": sid, "actor": actor, "trace_id": trace_id}
    try:
        if name == "web_search":
            return await _web_search(args, ctx)
        if name == "web_reader":
            return await _web_reader(args, ctx)
        if name == "market_intel":
            return await _market_intel(args, ctx)
        if name == "open_data":
            return await _open_data(args, ctx)
        return f"инструмент «{name}» не входит в source_tools"
    except SourceError as ex:
        return f"ошибка инструмента {name}: {ex}"
    except httpx.HTTPError as ex:
        return f"ошибка инструмента {name}: сеть — {type(ex).__name__}"
    except Exception as ex:  # noqa: BLE001 — отказ инструмента — наблюдение, не падение прогона
        return f"ошибка инструмента {name}: {type(ex).__name__}: {_clean(ex, 200)}"

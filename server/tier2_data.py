# -*- coding: utf-8 -*-
"""Справки уровня 2: макро, MOEX, наука, крипта, погода, гео — короткий dict с русскими полями.

Отличие от source_tools: там выгрузка ложится записями в Data Plane и агенту уходит дайджест;
здесь результат сразу готов к показу, в PG ничего не пишется — наружу уходят только аргументы
запроса, пользовательские данные источникам не передаются. MOEX ISS и OpenAlex взяты из
source_tools, остальные источники — открытые API без ключей и оплаты.

Сеть — только через переданный get(url, params=None), возвращающий JSON публичного API (кэш и
ретраи — на вызывающем); адреса — фиксированные https-константы, домены — белый список HOSTS.
Отказ (аргументы, сеть, форма ответа) — dict {"ошибка": "..."} , не исключение.
"""
import re
from urllib.parse import urlsplit

# ── контракт ────────────────────────────────────────────────────────────────────────────────────

HOSTS = {
    "api.worldbank.org",              # макроэкономика стран
    "iss.moex.com",                   # котировки Московской биржи
    "api.openalex.org",               # научные работы
    "api.coingecko.com",              # криптовалюты
    "api.open-meteo.com",             # погода
    "geocoding-api.open-meteo.com",   # геокодинг
}

SPECS = {
    "macro": ("Макроэкономика стран (Всемирный банк)",
              "показатели по годам. Аргументы: «страна» — код ISO2/ISO3, по умолчанию RUS; "
              "«показатель» — ввп | ввп_на_душу | инфляция | безработица | население | долг "
              "или код Всемирного банка вида FP.CPI.TOTL.ZG, по умолчанию ввп; "
              "«лет» — сколько лет, 1–20, по умолчанию 10. Ответ: точки «год → значение»",
              {"страна": "RUS", "показатель": "инфляция", "лет": 10}),
    "moex": ("Котировки Московской биржи (MOEX ISS)",
             "аргументы: «тикер» — SECID акции или пая (SBER, GAZP) — режим акций; "
             "«валюта» — код из трёх букв (USD, EUR, CNY) — валютный рынок; "
             "без аргументов — индексы IMOEX и RTSI. Ответ: котировки с ценой и изменением за день",
             {"тикер": "SBER"}),
    "sci": ("Научные работы (OpenAlex)",
            "поиск статей и монографий. Аргументы: «запрос» — слова из названия/аннотации; "
            "«год» — фильтр публикации, ГГГГ; «лимит» — 1–25, по умолчанию 10. "
            "Ответ: работы с авторами, журналом, цитированиями и DOI",
            {"запрос": "large language models", "лимит": 5}),
    "crypto": ("Криптовалюты (CoinGecko)",
               "аргументы: «монеты» — строка или список: bitcoin, ethereum, tether, solana, "
               "ripple, binancecoin, cardano, dogecoin, litecoin, tron, можно по-русски "
               "(биткоин, эфириум, солана…), по умолчанию bitcoin,ethereum; "
               "«валюта» — usd | eur | rub, по умолчанию usd. Ответ: цена и изменение за 24 часа",
               {"монеты": ["биткоин", "solana"], "валюта": "usd"}),
    "weather": ("Погода (Open-Meteo)",
                "аргументы: «город» — название города (сначала геокодируется тем же источником) "
                "либо пара «широта»/«долгота»; «дней» — 1–7, по умолчанию 7. "
                "Ответ: погода сейчас и прогноз по дням",
                {"город": "Москва"}),
    "geo": ("Геокодинг (Open-Meteo)",
            "аргументы: «название» — город или место, до 100 знаков; «лимит» — 1–10, "
            "по умолчанию 5. Ответ: места со страной, регионом, координатами и населением",
            {"название": "Нижний Новгород", "лимит": 3}),
}

# ── примитивы ───────────────────────────────────────────────────────────────────────────────────


class _Fail(Exception):
    """Ошибка аргументов или источника; текст без секретов, уходит в поле «ошибка»."""


def _arg(args: dict, *names, default=None):
    """Первое непустое значение из синонимов (рус/англ)."""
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


def _num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _clean(v, limit: int = 200) -> str:
    s = re.sub(r"\s+", " ", str(v if v is not None else "")).strip()
    return s[:limit]


def _compact(d: dict) -> dict:
    """Без пустых значений: None, "", [] убираем, нули оставляем."""
    return {k: v for k, v in d.items() if v is not None and v != "" and v != []}


def _fetch(get, url: str, params=None):
    """Единственный выход в сеть — через get; адрес фиксированный, домен из HOSTS."""
    u = urlsplit(url)
    if u.scheme != "https" or u.username or u.password or u.netloc.lower() not in HOSTS:
        raise _Fail("адрес не из белого списка источников")
    try:
        j = get(url, params)
    except Exception as ex:  # noqa: BLE001 — кэш/сеть отказали: сообщаем тип, не детали
        raise _Fail(f"{u.netloc}: сеть — {type(ex).__name__}")
    if not isinstance(j, (dict, list)):
        raise _Fail(f"{u.netloc}: вернул не JSON")
    return j


# ── макро: Всемирный банк ───────────────────────────────────────────────────────────────────────

_WB = {"ввп": "NY.GDP.MKTP.KD.ZG", "ввп_на_душу": "NY.GDP.PCAP.CD", "инфляция": "FP.CPI.TOTL.ZG",
       "безработица": "SL.UEM.TOTL.ZS", "население": "SP.POP.TOTL", "долг": "GC.DOD.TOTL.GD.ZG"}


def _macro(args: dict, get) -> dict:
    страна = str(_arg(args, "страна", "country", default="RUS")).strip().upper()
    if not re.fullmatch(r"[A-Z]{2,3}", страна):
        raise _Fail("страна — код ISO (RU/RUS, US/USA)")
    ключ = _clean(_arg(args, "показатель", "indicator", default="ввп"), 40).lower()
    код = _WB.get(ключ)
    if not код:
        if re.fullmatch(r"[A-Z0-9._\-]{2,40}", ключ.upper()):
            код = ключ.upper()
        else:
            raise _Fail("показатель — " + " | ".join(_WB) + " или код Всемирного банка")
    лет = _int(_arg(args, "лет", "годы", "years", default=10), 10, 20)
    j = _fetch(get, f"https://api.worldbank.org/v2/country/{страна}/indicator/{код}",
               {"format": "json", "mrv": лет})
    if not (isinstance(j, list) and len(j) >= 2 and isinstance(j[1], list)):
        msg = ""
        if isinstance(j, list) and len(j) >= 2 and isinstance(j[1], dict):
            m = j[1].get("message")
            msg = _clean(m, 160) if isinstance(m, str) else \
                _clean(" ".join(str((x or {}).get("value") or "") for x in m if isinstance(x, dict)), 160) \
                if isinstance(m, list) else ""
        raise _Fail(msg or f"Всемирный банк: страна «{страна}» или показатель «{код}» не найдены")
    ряды = [t for t in j[1] if isinstance(t, dict)]
    точки = sorted(({"год": str(t.get("date")), "значение": _num(t.get("value"))}
                    for t in ряды if t.get("value") is not None), key=lambda p: p["год"])[:20]
    head = ряды[0] if ряды else {}
    return {"источник": "Всемирный банк",
            "страна": (head.get("country") or {}).get("value") or страна,
            "показатель": (head.get("indicator") or {}).get("value") or код,
            "точки": точки}


# ── MOEX ISS ────────────────────────────────────────────────────────────────────────────────────

_MOEX = "https://iss.moex.com/iss"
_ЧИСЛА = {"LAST", "LASTTOPREVPRICE", "OPEN", "LOW", "HIGH", "VALTODAY", "VOLTODAY", "WAPRICE",
          "BID", "OFFER", "CBRFIX", "PREVPRICE"}
_ПОЛЯ = (("SHORTNAME", "название"), ("NAME", "название"), ("SECNAME", "название"),
         ("LAST", "цена"), ("PREVPRICE", "цена_прошлая"), ("LASTTOPREVPRICE", "изменение_проц"),
         ("OPEN", "открытие"), ("LOW", "минимум"), ("HIGH", "максимум"), ("VALTODAY", "оборот"),
         ("VOLTODAY", "объём"), ("BID", "спрос"), ("OFFER", "предложение"), ("CBRFIX", "курс_цб"),
         ("TRADEDATE", "дата"), ("TRADETIME", "время"))


def _iss_rows(j) -> list:
    from .source_tools import _iss_rows as parse_iss
    return parse_iss(j)


def _котировка(r: dict) -> dict:
    out = {"тикер": r.get("SECID")}
    for k, ru in _ПОЛЯ:
        v = r.get(k)
        if v in (None, "") or ru in out:
            continue
        out[ru] = _num(v) if k in _ЧИСЛА else _clean(v, 60)
    return _compact(out)


def _moex(args: dict, get) -> dict:
    тикер = str(_arg(args, "тикер", "ticker", "secid", default="") or "").strip().upper()
    валюта = str(_arg(args, "валюта", "currency", default="") or "").strip().upper()
    if тикер and валюта:
        raise _Fail("укажите что-то одно: тикер или валюту")
    if тикер:
        if not re.fullmatch(r"[A-Z0-9.\-]{1,12}", тикер):
            raise _Fail("тикер — SECID MOEX (SBER, GAZP, USD000UTSTOM)")
        j = _fetch(get, _MOEX + "/engines/stock/markets/shares/boards/TQBR/securities.json",
                   {"securities": тикер, "iss.meta": "off", "iss.only": "securities,marketdata"})
        merged = {}
        for r in _iss_rows(j):
            merged.setdefault(str(r.get("SECID") or тикер), {}).update(r)
        if not merged:
            raise _Fail(f"«{тикер}» на рынке акций не найден (или рынок закрыт)")
        return {"источник": "MOEX ISS", "рынок": "акции (TQBR)", "запрос": тикер,
                "котировки": [_котировка(r) for r in merged.values()][:10]}
    if валюта:
        if not re.fullmatch(r"[A-Z]{3}", валюта):
            raise _Fail("валюта — код из трёх букв (USD, EUR, CNY)")
        j = _fetch(get, _MOEX + "/engines/currency/markets/selt/rates.json",
                   {"currency": валюта, "iss.meta": "off", "iss.only": "marketdata"})
        ряды = _iss_rows(j)
        if not ряды:
            raise _Fail("MOEX не вернул курсы (рынок, возможно, закрыт)")
        return {"источник": "MOEX ISS", "рынок": "валютный (SELT)", "запрос": валюта,
                "котировки": [_котировка(r) for r in ряды[:5]]}
    j = _fetch(get, _MOEX + "/engines/stock/markets/index/securities.json",
               {"securities": "IMOEX,RTSI", "iss.meta": "off", "iss.only": "marketdata"})
    ряды = _iss_rows(j)
    if not ряды:
        raise _Fail("MOEX не вернул индексы (рынок, возможно, закрыт)")
    return {"источник": "MOEX ISS", "рынок": "индексы", "котировки": [_котировка(r) for r in ряды[:6]]}


# ── наука: OpenAlex ─────────────────────────────────────────────────────────────────────────────


def _sci(args: dict, get) -> dict:
    q = _clean(_arg(args, "запрос", "поиск", "search", "query", default=""), 300)
    год = _arg(args, "год", "year")
    if not q and not год:
        raise _Fail("нужен запрос или год")
    if год is not None and not re.fullmatch(r"\d{4}", str(год).strip()):
        raise _Fail("год — ГГГГ")
    лимит = _int(_arg(args, "лимит", "limit", default=10), 10, 25)
    params = {"per-page": лимит,
              "select": "id,doi,title,publication_year,cited_by_count,type,primary_location,authorships"}
    if q:
        params["search"] = q
    if год:
        params["filter"] = f"publication_year:{str(год).strip()}"
    j = _fetch(get, "https://api.openalex.org/works", params)
    работы = []
    for w in (j.get("results") or []) if isinstance(j, dict) else []:
        if not isinstance(w, dict):
            continue
        loc = w.get("primary_location") or {}
        работы.append(_compact({
            "название": _clean(w.get("title"), 300),
            "год": w.get("publication_year"),
            "авторы": [_clean((a.get("author") or {}).get("display_name"), 80)
                       for a in (w.get("authorships") or [])[:5] if isinstance(a, dict)],
            "журнал": _clean((loc.get("source") or {}).get("display_name"), 160),
            "цитирования": w.get("cited_by_count"),
            "тип": w.get("type"),
            "doi": w.get("doi")}))
        if len(работы) >= лимит:
            break
    return _compact({"источник": "OpenAlex", "запрос": q or f"год {год}",
                     "всего": (j.get("meta") or {}).get("count") if isinstance(j, dict) else None,
                     "работы": работы})


# ── крипта: CoinGecko ───────────────────────────────────────────────────────────────────────────

_CRYPTO = {
    "bitcoin": "bitcoin", "биткоин": "bitcoin", "btc": "bitcoin",
    "ethereum": "ethereum", "эфириум": "ethereum", "эфир": "ethereum", "eth": "ethereum",
    "tether": "tether", "тезер": "tether", "usdt": "tether",
    "solana": "solana", "солана": "solana", "sol": "solana",
    "ripple": "ripple", "рипл": "ripple", "риппл": "ripple", "xrp": "ripple",
    "binancecoin": "binancecoin", "бинанс": "binancecoin", "bnb": "binancecoin",
    "cardano": "cardano", "кардано": "cardano", "ada": "cardano",
    "dogecoin": "dogecoin", "догикоин": "dogecoin", "доге": "dogecoin",
    "litecoin": "litecoin", "лайткоин": "litecoin", "ltc": "litecoin",
    "tron": "tron", "трон": "tron", "trx": "tron",
}
_CRYPTO_VS = ("usd", "eur", "rub")


def _crypto(args: dict, get) -> dict:
    raw = _arg(args, "монеты", "монета", "coins", "coin", default="bitcoin,ethereum")
    if isinstance(raw, str):
        имена = [x.strip().lower() for x in raw.replace(";", ",").split(",") if x.strip()]
    elif isinstance(raw, list):
        имена = [str(x).strip().lower() for x in raw if str(x).strip()]
    else:
        raise _Fail("монеты — строка или список (bitcoin, ethereum)")
    коды = []
    for имя in имена[:10]:
        код = _CRYPTO.get(имя)
        if not код:
            raise _Fail("монета — из списка: " + ", ".join(sorted(set(_CRYPTO.values()))))
        if код not in коды:
            коды.append(код)
    if not коды:
        raise _Fail("укажите хотя бы одну монету")
    валюта = str(_arg(args, "валюта", "currency", default="usd")).strip().lower()
    if валюта not in _CRYPTO_VS:
        raise _Fail("валюта — " + "/".join(_CRYPTO_VS))
    j = _fetch(get, "https://api.coingecko.com/api/v3/simple/price",
               {"ids": ",".join(коды), "vs_currencies": валюта, "include_24hr_change": "true"})
    курсы = []
    for код in коды:
        d = (j.get(код) or {}) if isinstance(j, dict) else {}
        row = {"монета": код, "валюта": валюта.upper(), "цена": d.get(валюта)}
        chg = _num(d.get(валюта + "_24h_change"))
        if chg is not None:
            row["изменение_24ч_проц"] = round(chg, 2)
        курсы.append(_compact(row))
    return {"источник": "CoinGecko", "курсы": курсы}


# ── погода и гео: Open-Meteo ────────────────────────────────────────────────────────────────────

_GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_WMO = {0: "ясно", 1: "малооблачно", 2: "переменная облачность", 3: "пасмурно", 45: "туман",
        48: "изморозь", 51: "морось", 53: "морось", 55: "морось", 56: "ледяная морось",
        57: "ледяная морось", 61: "небольшой дождь", 63: "дождь", 65: "сильный дождь",
        66: "ледяной дождь", 67: "ледяной дождь", 71: "небольшой снег", 73: "снег",
        75: "сильный снег", 77: "снежные зёрна", 80: "ливень", 81: "ливень",
        82: "сильный ливень", 85: "снежный ливень", 86: "снежный ливень", 95: "гроза",
        96: "гроза с градом", 99: "гроза с градом"}


def _координата(v, имя: str, lo: float, hi: float) -> float:
    x = _num(v)
    if x is None:
        raise _Fail(f"{имя} — число")
    if not lo <= x <= hi:
        raise _Fail(f"{имя} — от {lo} до {hi}")
    return x


def _weather(args: dict, get) -> dict:
    город = _clean(_arg(args, "город", "city", "place", default=""), 100)
    шир = _arg(args, "широта", "latitude", "lat")
    долг = _arg(args, "долгота", "longitude", "lon", "lng")
    if город and (шир is not None or долг is not None):
        raise _Fail("укажите либо город, либо координаты — не вместе")
    if город:
        j = _fetch(get, _GEO_URL, {"name": город, "count": 1, "language": "ru", "format": "json"})
        res = j.get("results") if isinstance(j, dict) else None
        if not res or not isinstance(res[0], dict):
            raise _Fail(f"«{город}» не найден")
        r0 = res[0]
        шир, долг = r0.get("latitude"), r0.get("longitude")
        место = ", ".join(x for x in (_clean(r0.get("name"), 60), _clean(r0.get("country"), 60)) if x)
    else:
        if шир is None or долг is None:
            raise _Fail("нужны город или пара широта/долгота")
        шир, долг = _координата(шир, "широта", -90, 90), _координата(долг, "долгота", -180, 180)
        место = f"{шир}, {долг}"
    дней = _int(_arg(args, "дней", "days", "forecast_days", default=7), 7, 7)
    j = _fetch(get, _FORECAST_URL, {
        "latitude": шир, "longitude": долг,
        "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min,weather_code",
        "forecast_days": дней, "timezone": "auto"})
    cur = j.get("current") if isinstance(j, dict) else None
    d = j.get("daily") if isinstance(j, dict) else None
    cur, d = cur or {}, d or {}
    дни = []
    for t, mx, mn, wc in zip(d.get("time") or [], d.get("temperature_2m_max") or [],
                             d.get("temperature_2m_min") or [], d.get("weather_code") or []):
        дни.append(_compact({"дата": t, "макс_C": mx, "мин_C": mn, "погода": _WMO.get(wc)}))
    return _compact({
        "источник": "Open-Meteo", "место": место,
        "часовой_пояс": j.get("timezone") if isinstance(j, dict) else None,
        "сейчас": _compact({"температура_C": cur.get("temperature_2m"), "ветер_м_с": cur.get("wind_speed_10m"),
                            "влажность_проц": cur.get("relative_humidity_2m"),
                            "погода": _WMO.get(cur.get("weather_code"))}),
        "по_дням": дни[:дней]})


def _geo(args: dict, get) -> dict:
    q = _clean(_arg(args, "название", "город", "query", "q", "name", default=""), 100)
    if not q:
        raise _Fail("нужен «название» — город или место")
    лимит = _int(_arg(args, "лимит", "limit", default=5), 5, 10)
    j = _fetch(get, _GEO_URL, {"name": q, "count": лимит, "language": "ru", "format": "json"})
    места = []
    for r in (j.get("results") or []) if isinstance(j, dict) else []:
        if isinstance(r, dict):
            места.append(_compact({
                "название": _clean(r.get("name"), 100), "страна": _clean(r.get("country"), 60),
                "регион": _clean(r.get("admin1"), 60), "широта": r.get("latitude"),
                "долгота": r.get("longitude"), "население": r.get("population"),
                "высота_м": r.get("elevation"), "часовой_пояс": r.get("timezone")}))
    return {"источник": "Open-Meteo", "запрос": q, "места": места[:лимит]}


_TOOLS = {"macro": _macro, "moex": _moex, "sci": _sci, "crypto": _crypto,
          "weather": _weather, "geo": _geo}


def run(name: str, args: dict, get) -> dict:
    """Справка «name» с аргументами args через get(url, params=None) → dict с русскими полями.

    Отказ — dict {"ошибка": "..."} , не исключение: вызывающий показывает текст модели как есть.
    """
    fn = _TOOLS.get(name)
    if fn is None:
        return {"ошибка": f"нет источника «{name}»; доступны: " + ", ".join(_TOOLS)}
    if not callable(get):
        return {"ошибка": "нужен get(url, params=None) — кэширующий геттер JSON"}
    try:
        return fn(args if isinstance(args, dict) else {}, get)
    except _Fail as ex:
        return {"ошибка": str(ex)}
    except Exception as ex:  # noqa: BLE001 — чей-то сюрприз не должен ронять вызов
        return {"ошибка": f"{type(ex).__name__}: {_clean(ex, 160)}"}

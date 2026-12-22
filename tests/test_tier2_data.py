# -*- coding: utf-8 -*-
"""Справки уровня 2 (server/tier2_data.py): макро/MOEX/наука/крипта/погода/гео. Сети нет — get
подменяется моком с фиксированными ответами; проверяются белый список HOSTS и https-only,
валидация аргументов, потолки вывода и русские поля ответа. PG не участвует вовсе: наружу
уходят только аргументы запроса.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))

from server import tier2_data as t2  # noqa: E402


class _Get:
    """get(url, params=None) с маршрутами (префикс URL → JSON или исключение); вызовы — в calls."""

    def __init__(self, routes=None):
        self.routes = routes or {}
        self.calls = []

    def __call__(self, url, params=None):
        self.calls.append((url, params))
        for prefix, resp in self.routes.items():
            if str(url).startswith(prefix):
                if isinstance(resp, Exception):
                    raise resp
                return resp
        raise AssertionError(f"неожиданный адрес: {url}")


WB = [{"page": 1, "pages": 1, "per_page": 10, "total": 3},
      [{"indicator": {"id": "FP.CPI.TOTL.ZG", "value": "Inflation, consumer prices (annual %)"},
        "country": {"id": "RU", "value": "Russian Federation"}, "date": "2024", "value": 7.4},
       {"indicator": {"id": "FP.CPI.TOTL.ZG", "value": "Inflation, consumer prices (annual %)"},
        "country": {"id": "RU", "value": "Russian Federation"}, "date": "2023", "value": None},
       {"indicator": {"id": "FP.CPI.TOTL.ZG", "value": "Inflation, consumer prices (annual %)"},
        "country": {"id": "RU", "value": "Russian Federation"}, "date": "2022", "value": 5.9}]]
WB_ERR = [{"page": 0}, {"message": [{"id": "120", "key": "Invalid value",
                                     "value": "Invalid country code : XYZ"}]}]
MOEX_ТИКЕР = {"securities": {"columns": ["SECID", "SHORTNAME", "PREVPRICE"],
                             "data": [["SBER", "Сбербанк", 280.5]]},
              "marketdata": {"columns": ["SECID", "LAST", "LASTTOPREVPRICE", "VALTODAY"],
                             "data": [["SBER", 285.2, 1.68, 9000000000.0]]}}
MOEX_FX = {"marketdata": {"columns": ["SECID", "TRADEDATE", "TRADETIME", "LAST", "BID", "OFFER", "CBRFIX"],
                          "data": [["USD000UTSTOM", "2026-12-21", "10:00:00", 78.5, 78.4, 78.6, 78.1]]}}
MOEX_ИНДЕКСЫ = {"marketdata": {"columns": ["SECID", "LAST", "LASTTOPREVPRICE", "TRADEDATE"],
                               "data": [["IMOEX", 3120.44, 0.6, "2026-12-21"],
                                        ["RTSI", 1102.3, -0.4, "2026-12-21"]]}}
MOEX_ПУСТО = {"marketdata": {"columns": ["id", "name", "short_title"],
                             "data": [[1, "LAST", "Посл."]]}}
OPENALEX = {"meta": {"count": 512},
            "results": [{"id": "https://openalex.org/W1", "doi": "https://doi.org/10.1/x",
                         "title": "A Survey of LLMs", "publication_year": 2026,
                         "cited_by_count": 7, "type": "review",
                         "primary_location": {"source": {"display_name": "Nature Reviews"}},
                         "authorships": [{"author": {"display_name": "И. Иванов"}}] * 7}]}
COINGECKO = {"bitcoin": {"usd": 97000.123, "usd_24h_change": 1.234, "last_updated_at": 1},
             "ethereum": {"usd": 3400.5, "usd_24h_change": -0.8},
             "solana": {"usd": 210.5, "usd_24h_change": -2.006}}
GEO = {"results": [{"name": "Москва", "country": "Россия", "admin1": "Москва",
                    "latitude": 55.75, "longitude": 37.62, "population": 13010000,
                    "elevation": 156, "timezone": "Europe/Moscow"}]}
FORECAST = {"latitude": 55.75, "longitude": 37.62, "timezone": "Europe/Moscow",
            "current": {"time": "2026-12-21T15:00", "temperature_2m": -3.4,
                        "relative_humidity_2m": 88, "wind_speed_10m": 3.2, "weather_code": 3},
            "daily": {"time": ["2026-12-21", "2026-12-22"], "weather_code": [3, 61],
                      "temperature_2m_max": [-1.2, 0.4], "temperature_2m_min": [-6.8, -3.1]}}

МАРШРУТЫ = {
    "https://api.worldbank.org/v2/country/": WB,
    "https://iss.moex.com/iss/engines/stock/markets/shares/": MOEX_ТИКЕР,
    "https://iss.moex.com/iss/engines/currency/": MOEX_FX,
    "https://iss.moex.com/iss/engines/stock/markets/index/": MOEX_ИНДЕКСЫ,
    "https://api.openalex.org/": OPENALEX,
    "https://api.coingecko.com/": COINGECKO,
    "https://geocoding-api.open-meteo.com/": GEO,
    "https://api.open-meteo.com/v1/forecast": FORECAST,
}


def _run(name, args, routes=None):
    g = _Get(dict(routes) if routes is not None else dict(МАРШРУТЫ))
    return t2.run(name, args, g), g


def test_контракт_specs_и_hosts():
    assert set(t2.SPECS) == {"macro", "moex", "sci", "crypto", "weather", "geo"}
    for имя, значение in t2.SPECS.items():
        название, описание, пример = значение
        assert isinstance(название, str) and название
        assert isinstance(описание, str) and "ргумент" in описание  # перечисляет аргументы
        assert isinstance(пример, dict) and пример and all(isinstance(k, str) for k in пример)
        json.dumps(пример)
    assert isinstance(t2.HOSTS, set)
    assert all(isinstance(h, str) and h and "/" not in h for h in t2.HOSTS)
    assert callable(t2.run)


def test_все_вызовы_https_и_из_hosts():
    args = {"macro": {"показатель": "инфляция"}, "moex": {}, "sci": {"запрос": "llm"},
            "crypto": {}, "weather": {"город": "Москва"}, "geo": {"название": "Москва"}}
    ответы = {}
    for имя, a in args.items():
        out, g = _run(имя, a)
        assert "ошибка" not in out, (имя, out)
        assert g.calls, имя
        for url, _ in g.calls:
            assert url.startswith("https://")
            assert url.split("/")[2] in t2.HOSTS
        ответы[имя] = out
        json.dumps(out)  # весь ответ — JSON-сериализуемый dict
    assert t2.run("crypto", None, _Get(dict(МАРШРУТЫ)))["курсы"][0]["монета"] == "bitcoin"


def test_неизвестный_источник_get_обязателен():
    g = _Get()
    assert t2.run("nope", {}, g) == {"ошибка": "нет источника «nope»; доступны: "
                                               "macro, moex, sci, crypto, weather, geo"}
    assert not g.calls
    assert t2.run("macro", {}, None)["ошибка"].startswith("нужен get")
    out = t2.run("geo", {"название": "x"}, lambda url, params=None: {"results": []})
    assert out["места"] == [] and "ошибка" not in out


def test_macro_точки_параметры_и_потолок():
    out, g = _run("macro", {"страна": "RUS", "показатель": "инфляция", "лет": 10})
    assert out["источник"] == "Всемирный банк" and out["страна"] == "Russian Federation"
    assert out["показатель"].startswith("Inflation")
    assert out["точки"] == [{"год": "2022", "значение": 5.9}, {"год": "2024", "значение": 7.4}]
    url, params = g.calls[0]
    assert url == "https://api.worldbank.org/v2/country/RUS/indicator/FP.CPI.TOTL.ZG"
    assert params == {"format": "json", "mrv": 10}
    out, g = _run("macro", {"лет": 99, "показатель": "NY.GDP.PCAP.CD"})
    assert g.calls[0][1]["mrv"] == 20  # потолок 20 лет
    assert "INFLATION" not in g.calls[0][0] and "NY.GDP.PCAP.CD" in g.calls[0][0]


def test_macro_ошибки_аргументов_и_сообщение_банка():
    g = _Get({"https://api.worldbank.org/": WB_ERR})
    assert "Invalid country code" in t2.run("macro", {"страна": "XYZ", "показатель": "инфляция"}, g)["ошибка"]
    out, _ = _run("macro", {"страна": "Russia"})
    assert "код ISO" in out["ошибка"]
    out, _ = _run("macro", {"показатель": "чё нибудь"})
    assert "показатель — " in out["ошибка"] and "инфляция" in out["ошибка"]
    out = _run("macro", {}, {"https://api.worldbank.org/": [{"page": 1}, []]})[0]
    assert out["точки"] == [] and out["страна"] == "RUS"  # данных нет — но это не ошибка


def test_moex_тикер_склейка_блоков():
    out, g = _run("moex", {"тикер": "SBER"})
    assert out["рынок"] == "акции (TQBR)" and out["запрос"] == "SBER"
    assert out["котировки"] == [{"тикер": "SBER", "название": "Сбербанк", "цена": 285.2,
                                 "цена_прошлая": 280.5, "изменение_проц": 1.68,
                                 "оборот": 9000000000.0}]
    url, params = g.calls[0]
    assert url == "https://iss.moex.com/iss/engines/stock/markets/shares/boards/TQBR/securities.json"
    assert params == {"securities": "SBER", "iss.meta": "off", "iss.only": "securities,marketdata"}


def test_moex_валюта_индексы_и_ошибки():
    out, g = _run("moex", {"валюта": "USD"})
    assert out["рынок"] == "валютный (SELT)" and out["котировки"][0]["курс_цб"] == 78.1
    assert g.calls[0][0].endswith("/engines/currency/markets/selt/rates.json")
    assert g.calls[0][1] == {"currency": "USD", "iss.meta": "off", "iss.only": "marketdata"}
    out, g = _run("moex", {})
    assert out["рынок"] == "индексы" and [c["тикер"] for c in out["котировки"]] == ["IMOEX", "RTSI"]
    assert g.calls[0][1]["securities"] == "IMOEX,RTSI"
    out, _ = _run("moex", {"тикер": "SBER OR 1=1"})
    assert "тикер — SECID" in out["ошибка"]
    out, _ = _run("moex", {"валюта": "доллар"})
    assert "трёх букв" in out["ошибка"]
    out, _ = _run("moex", {"тикер": "SBER", "валюта": "USD"})
    assert "что-то одно" in out["ошибка"]
    out, _ = _run("moex", {}, {"https://iss.moex.com/": MOEX_ПУСТО})
    assert "не вернул индексы" in out["ошибка"]


def test_sci_поля_потолки_и_ошибки():
    out, g = _run("sci", {"запрос": "large language models", "лимит": 1})
    w = out["работы"][0]
    assert out["всего"] == 512 and w["название"] == "A Survey of LLMs" and w["цитирования"] == 7
    assert w["журнал"] == "Nature Reviews" and w["год"] == 2026
    assert len(w["авторы"]) == 5  # потолок авторов на работу
    assert g.calls[0][1]["per-page"] == 1 and g.calls[0][1]["search"] == "large language models"
    assert g.calls[0][1]["select"].startswith("id,doi,title,")
    out, g = _run("sci", {"запрос": "x", "лимит": 100, "год": 2026})
    assert g.calls[0][1]["per-page"] == 25  # потолок лимита
    assert g.calls[0][1]["filter"] == "publication_year:2026"
    assert "нужен запрос" in _run("sci", {})[0]["ошибка"]
    assert "год — ГГГГ" in _run("sci", {"год": "20"} )[0]["ошибка"]


def test_crypto_алиасы_и_валидация():
    out, g = _run("crypto", {"монеты": ["биткоин", "solana"], "валюта": "usd"})
    assert g.calls[0][0] == "https://api.coingecko.com/api/v3/simple/price"
    assert g.calls[0][1] == {"ids": "bitcoin,solana", "vs_currencies": "usd",
                             "include_24hr_change": "true"}
    assert out["курсы"] == [{"монета": "bitcoin", "валюта": "USD", "цена": 97000.123,
                             "изменение_24ч_проц": 1.23},
                            {"монета": "solana", "валюта": "USD", "цена": 210.5,
                             "изменение_24ч_проц": -2.01}]
    out, _ = _run("crypto", {"монеты": "эфир; btc"})
    assert [c["монета"] for c in out["курсы"]] == ["ethereum", "bitcoin"]  # ; и дедупликация
    assert "монета — из списка" in _run("crypto", {"монеты": "pepe"})[0]["ошибка"]
    assert "валюта — usd/eur/rub" in _run("crypto", {"валюта": "gbp"})[0]["ошибка"]
    assert "строка или список" in _run("crypto", {"монеты": 5})[0]["ошибка"]


def test_weather_по_городу_и_координатам():
    out, g = _run("weather", {"город": "Москва"})
    assert [u for u, _ in g.calls] == ["https://geocoding-api.open-meteo.com/v1/search",
                                       "https://api.open-meteo.com/v1/forecast"]
    assert g.calls[0][1] == {"name": "Москва", "count": 1, "language": "ru", "format": "json"}
    assert g.calls[1][1]["latitude"] == 55.75 and g.calls[1][1]["timezone"] == "auto"
    assert g.calls[1][1]["forecast_days"] == 7
    assert out["место"] == "Москва, Россия" and out["часовой_пояс"] == "Europe/Moscow"
    assert out["сейчас"] == {"температура_C": -3.4, "ветер_м_с": 3.2, "влажность_проц": 88,
                             "погода": "пасмурно"}
    assert out["по_дням"][1] == {"дата": "2026-12-22", "макс_C": 0.4, "мин_C": -3.1,
                                 "погода": "небольшой дождь"}
    out, g = _run("weather", {"широта": "55,75", "долгота": 37.62, "дней": 99})
    assert len(g.calls) == 1 and g.calls[0][1]["latitude"] == 55.75
    assert g.calls[0][1]["forecast_days"] == 7  # потолок 7 дней
    assert out["место"] == "55.75, 37.62" and "сейчас" in out


def test_weather_ошибки():
    assert "не найден" in _run("weather", {"город": "Атлантида"},
                               {"https://geocoding-api.open-meteo.com/": {"results": []}})[0]["ошибка"]
    assert "нужны город или пара" in _run("weather", {})[0]["ошибка"]
    assert "широта — от -90 до 90" in _run("weather", {"широта": 200, "долгота": 0})[0]["ошибка"]
    assert "долгота — число" in _run("weather", {"широта": 55, "долгота": "x"})[0]["ошибка"]
    assert "не вместе" in _run("weather", {"город": "Москва", "широта": 55})[0]["ошибка"]


def test_geo_поля_лимит_и_пусто():
    out, g = _run("geo", {"название": "Москва"})
    m = out["места"][0]
    assert m == {"название": "Москва", "страна": "Россия", "регион": "Москва",
                 "широта": 55.75, "долгота": 37.62, "население": 13010000,
                 "высота_м": 156, "часовой_пояс": "Europe/Moscow"}
    assert g.calls[0][1] == {"name": "Москва", "count": 5, "language": "ru", "format": "json"}
    out, g = _run("geo", {"название": "x", "лимит": 99})
    assert g.calls[0][1]["count"] == 10  # потолок лимита
    много = {"results": [{"name": f"Город {i}", "latitude": 1.0 * i} for i in range(1, 13)]}
    out, _ = _run("geo", {"название": "Город", "лимит": 99}, {"https://geocoding-api.open-meteo.com/": много})
    assert len(out["места"]) == 10  # вывод обрезан: 12 результатов источника, потолок 10
    assert "нужен «название»" in _run("geo", {})[0]["ошибка"]


def test_отказы_get():
    g = _Get({"https://api.openalex.org/": RuntimeError("upstream")})
    assert t2.run("sci", {"запрос": "x"}, g) == {"ошибка": "api.openalex.org: сеть — RuntimeError"}
    g = _Get({"https://api.coingecko.com/": "<html>proxy error</html>"})
    assert t2.run("crypto", {}, g)["ошибка"] == "api.coingecko.com: вернул не JSON"


def test_белый_список_адресов():
    """URL фиксированы в модуле, но _fetch обязан отвергать чужой домен до выхода в get."""
    g = _Get({"https://iss.moex.com/": {"ok": 1}})
    for url in ("https://evil.example/v1", "http://iss.moex.com/iss/",
                "https://user:pw@api.openalex.org/works"):
        with pytest.raises(t2._Fail):
            t2._fetch(g, url)
    assert t2._fetch(g, "https://iss.moex.com/iss") == {"ok": 1}  # свой адрес проходит
    assert len(g.calls) == 1

# -*- coding: utf-8 -*-
"""Общие инструменты (server/common_tools.py): calc, dates, convert, validate, text — без сети, только stdlib.
Точность и контрольные числа сверяются с независимыми вычислениями прямо в тестах; курсы — записи
Data Plane в памяти; доступность каждому навыку — через skill_tools.run_tool.
"""
from __future__ import annotations

import ast
import asyncio
import base64
import datetime as dt
import decimal
import difflib
import hashlib
import json
import math
import os
import re
import sys
import types
import uuid
from fractions import Fraction
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import common_tools as ct, dataplane_records as dr, skill_tools  # noqa: E402


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    dr._MEM.clear()
    skill_tools.tools_for.cache_clear()
    yield
    skill_tools.tools_for.cache_clear()


def _calc(s, **kw):
    return ct.run("calc", {"expr": s, **kw})


# ── независимые вычисления (те же алгоритмы — другая реализация) ─────────────────────────────

def _инн10(осн: str) -> str:
    return str(sum(int(c) * w for c, w in zip(осн, (2, 4, 10, 3, 5, 9, 4, 6, 8))) % 11 % 10)


def _инн12(осн: str) -> str:
    к1 = sum(int(c) * w for c, w in zip(осн, (7, 2, 4, 10, 3, 5, 9, 4, 6, 8))) % 11 % 10
    к2 = sum(int(c) * w for c, w in zip(осн + str(к1), (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8))) % 11 % 10
    return f"{к1}{к2}"


def _огрн(осн: str, мод: int) -> str:
    return str(int(осн) % мод % 10)


def _снилс(осн: str) -> str:
    сум = sum(int(c) * w for c, w in zip(осн, range(9, 0, -1)))
    return "00" if сум in (100, 101) else f"{сум % 101:02d}"


def _iban(страна: str, bban: str) -> str:
    """Контрольные цифры IBAN: 98 − (BBAN + страна + «00») mod 97."""
    ч = "".join(str(int(c, 36)) for c in bban + страна + "00")
    return f"{страна}{98 - int(ч) % 97:02d}{bban}"


def _лун(осн: str) -> str:
    сум = 0
    for i, c in enumerate(reversed(осн)):
        д = int(c) * (2 if i % 2 == 0 else 1)
        сум += д // 10 + д % 10
    return str((10 - сум % 10) % 10)


def _ирр_квадратичный(a, b, c) -> float:
    """irr потоков [a, b, c] — корень a + b·u + c·u² = 0, u = 1/(1+r), в процентах."""
    u = (-b + math.sqrt(b * b - 4 * a * c)) / (2 * c)
    return 100 * (1 / u - 1)


# ── calc ─────────────────────────────────────────────────────────────────────────────────────

def test_calc_точность_и_печать():
    assert _calc("0,1 + 0,2") == "0,3"                        # ровно, а не 0,30000000000000004
    assert _calc("0,1 * 3") == "0,3" and _calc("2 + 2 * 2") == "6" and _calc("(2 + 2) * 2") == "8"
    assert _calc("10 / 4") == "2,5" and _calc("7 // 2") == "3" and _calc("-7 // 2") == "-4" and _calc("7 % 3") == "1"
    assert _calc("2 ** 10") == "1 024" and _calc("2 ** -2") == "0,25" and _calc("1 234 567,89 * 2") == "2 469 135,78"
    assert _calc("1/3") == "0,333333333333333" and _calc("1/3", round=2) == "0,33"
    assert _calc("1 000 000 / 3", round=0) == "333 333" and _calc("-0,001", round=2) == "0,00"
    assert _calc("10 ** 15") == "1 000 000 000 000 000" and _calc("10 ** 18") == "1 · 10^18"
    with decimal.localcontext() as к:
        к.prec = 3                                            # глобальный контекст на печать не влияет
        assert _calc("1 / 3", round=5) == "0,33333"
        assert decimal.getcontext().prec == 3
    assert decimal.getcontext().prec == 28


def test_calc_финансовые_функции_ирр_и_npv():
    assert _calc("pct(30, 120)") == "25 %" and _calc("change(100, 80)") == "-20 %" and _calc("change(80, 100)") == "+25 %"
    irr = lambda cf: float(_calc(f"irr({cf})").split(" %")[0].replace(",", "."))  # noqa: E731
    assert abs(irr("-100, 60, 60") - _ирр_квадратичный(-100, 60, 60)) < 1e-9
    assert abs(irr("-1000, 500, 600") - _ирр_квадратичный(-1000, 500, 600)) < 1e-9
    assert _calc("irr(-100, 60, 60)", round=2) == "13,07 % годовых"
    assert 13.066 < irr("-100, 60, 60") < 13.067
    npv = Fraction(-1000) + Fraction(500) / Fraction(11, 10) + Fraction(600) / Fraction(121, 100)
    with decimal.localcontext() as к:                          # печать — 15 значащих цифр, HALF_UP
        к.prec, к.rounding = 15, decimal.ROUND_HALF_UP
        ожид = format(decimal.Decimal(npv.numerator) / decimal.Decimal(npv.denominator), "f")
    assert _calc("npv(0.1, -1000, 500, 600)") == ожид.replace(".", ",") == "-49,5867768595041"
    assert _calc("npv(0, -100, 60, 60)") == "20"
    assert "нужны и отрицательные, и положительные" in _calc("irr(1, 2, 3)")
    assert _calc("pct(1, 0)").startswith("ошибка инструмента calc: деление на ноль")


def test_calc_ндс():
    out = _calc("vat(1200)")
    assert out == "НДС в том числе (20 %): 200\nбез НДС: 1 000\nвсего: 1 200"
    assert _calc("vat(1200, 10)", round=2) == "НДС в том числе (10 %): 109,09\nбез НДС: 1 090,91\nвсего: 1 200,00"
    assert _calc("vat_add(1000)") == "НДС сверху (20 %): 200\nвсего с НДС: 1 200"
    assert "прописью: Одна тысяча двести рублей 00 копеек" in _calc("vat(1200)", currency="RUB", words=True)
    assert _calc("vat_add(100, 5) * 2") == "10"              # вложенный вызов — это число (сумма НДС)


def test_calc_прописью_и_валюта():
    assert _calc("21", currency="RUB", words=True) == "21 ₽\nпрописью: Двадцать один рубль 00 копеек"
    assert "Одна тысяча двести тридцать четыре рубля 56 копеек" in _calc("1234,56", валюта="RUB", прописью=True)
    assert "Один миллион рублей 00 копеек" in _calc("1000000", валюта="RUB", прописью=True)
    assert "Двадцать два рубля 05 копеек" in _calc("22,045", валюта="RUB", прописью=True)
    assert _calc("21,5", words=True, currency="USD") == "21,5 $\nпрописью: Двадцать одна целых, пять десятых"
    assert "Одна целая, пять десятых" in _calc("1,5", прописью=True)
    assert "минус Двадцать один рубль 50 копеек" in _calc("-21,5", валюта="RUB", прописью=True)
    assert _calc("5", currency="CHF") == "5 CHF" and _calc("7,5", currency="EUR") == "7,5 €"


def test_calc_переменные():
    assert _calc("x ** 2 + цена", vars={"x": 4, "цена": "1 234,5"}) == "1 250,5"
    assert _calc("x * y", vars='{"x": 0.5, "y": 4}') == "2"
    assert "неизвестное имя или функция: y" in _calc("y + 1", vars={"x": 1})
    assert "без точек" in ct.run("calc", {"expr": "a + 1", "vars": {"a.b": 1}})
    assert "не имя функции" in ct.run("calc", {"expr": "1", "vars": {"sqrt": 1}})
    assert "переменная x — число" in ct.run("calc", {"expr": "x", "vars": {"x": "abc"}})


def test_calc_безопасность_отказы():
    bad = lambda s: _calc(s)  # noqa: E731
    assert bad('__import__("os").system("x")') == "ошибка инструмента calc: неизвестное имя или функция: __import__"
    assert bad("().__class__").startswith("ошибка инструмента calc")
    assert "неизвестное имя или функция: z" in bad("sqrt(z)")
    assert "не больше 10 000" in bad("2 ** 99999") and "· 10^3010" in bad("2 ** 10000")
    assert "не больше 10^15" in bad("10000000000000000000 + 1")
    assert "больше 400 токенов" in bad("1+" * 250 + "1")
    assert "не длиннее 600" in ct.run("calc", {"expr": "1" * 601})
    assert bad("1 / 0") == "ошибка инструмента calc: деление на ноль" and "деление на ноль" in bad("5 // 0")
    assert "sqrt от отрицательного" in bad("sqrt(-1)") and bad("log(0)").startswith("ошибка инструмента calc")
    assert "лишний текст" in bad("2 2") and "нечитаемый символ" in bad("2 @ 3") and "не хватает" in bad("(2 + 3")
    assert "ожидалось число" in bad("()") and "нужно 2 аргументов" in bad("pct(1)")
    assert ct.run("calc", {}).startswith("calc: выражение") and ct.run("calc", "x") == "ошибка инструмента calc: аргументы — объект JSON"


def test_calc_функции_и_арифметическое_округление():
    assert _calc("round(2.675, 2)") == "2,68" and _calc("round(1.005, 2)") == "1,01"   # 0,5 вверх, не банковское
    assert _calc("round(2.5)") == "3" and _calc("round(-2.5)") == "-3" and _calc("round(1234, -2)") == "1 200"
    assert _calc("round(1234.5678,2)") == "1 234,57"          # в списке аргументов запятая — разделитель, даже вплотную к цифре
    assert _calc("sqrt(2) ** 2") == "2" and _calc("sqrt(16)") == "4" and _calc("pow(2, 10)") == "1 024"
    assert _calc("log(8, 2)") == "3" and _calc("log10(1000)") == "3" and _calc("exp(0)") == "1"
    assert _calc("floor(-1,5)") == "-2" and _calc("ceil(-1,5)") == "-1" and _calc("abs(-5)") == "5"
    assert _calc("min(3, 1, 2)") == "1" and _calc("max(3, 1, 2)") == "3"
    assert _calc("sum(1, 2, 3.5)") == "6,5" and _calc("sum(1, 2, 3,5)") == "11" and _calc("avg(1, 2, 3, 6)") == "3"
    assert _calc("max(1, 2) * 3") == "6"
    assert _calc("round((1,5), 1)") == "1,5"                   # в скобках внутри аргумента запятая — снова десятичная


# ── dates ────────────────────────────────────────────────────────────────────────────────────

_Д = lambda **kw: ct.run("dates", kw)  # noqa: E731
_ПЕРЕНОСЫ = "переносы по постановлению правительства не учтены — передайте списком"
_ДНИ_Т = "понедельник вторник среда четверг пятница суббота воскресенье".split()


def _дн(d: dt.date) -> str:
    return f"{d.isoformat()} ({_ДНИ_Т[d.weekday()]})"


def _рабочих(a: dt.date, b: dt.date, праздники: set) -> int:
    """Независимый подсчёт рабочих дней включительно (пн–пт минус праздники)."""
    return sum(1 for i in range((b - a).days + 1)
               if (d := a + dt.timedelta(days=i)).weekday() < 5 and (d.month, d.day) not in праздники)


def test_dates_сдвиг_календарь():
    исх = dt.date(2026, 12, 18)
    assert _Д(op="shift", date="2026-12-18", days=3) == f"{_дн(исх)} + 3 дня = {_дн(dt.date(2026, 12, 21))}\n" + _ПЕРЕНОСЫ
    assert _Д(op="shift", date="2026-12-18", days=1, workdays=True) == f"{_дн(исх)} + 1 рабочий день = {_дн(dt.date(2026, 12, 21))}\n" + _ПЕРЕНОСЫ
    assert _Д(op="shift", date="30.04.2026", дней=1, рабочие=True) == f"{_дн(dt.date(2026, 4, 30))} + 1 рабочий день = {_дн(dt.date(2026, 5, 4))}\n" + _ПЕРЕНОСЫ
    assert _Д(op="shift", дата="31.12.2026", дней=-5, рабочие=True) == f"{_дн(dt.date(2026, 12, 31))} + -5 рабочих дней = {_дн(dt.date(2026, 12, 24))}\n" + _ПЕРЕНОСЫ
    assert _Д(op="shift", date="2026-12-18", days=1, workdays=["2026-12-19"]).split(" = ")[1].startswith(_дн(dt.date(2026, 12, 19)))   # рабочий по списку
    assert _Д(op="shift", date="2026-12-18", days=1, workdays=True, holidays=["2026-12-21"]).split(" = ")[1].startswith(_дн(dt.date(2026, 12, 22)))
    assert _Д(op="shift", date="2026-12-18T10:00:00", days=0) == f"{_дн(исх)} + 0 дней = {_дн(исх)}\n" + _ПЕРЕНОСЫ
    assert "не больше 100 000" in _Д(op="shift", date="2026-12-18", days=100001)


def test_dates_разница_и_рабочие_дни():
    праз = {(1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (1, 6), (1, 7), (1, 8), (2, 23), (3, 8)}
    a, b = dt.date(2026, 1, 1), dt.date(2026, 3, 31)
    р = _рабочих(a, b, праз)
    assert р == 57 and (b - a).days + 1 == 90
    ожид = f"2026-01-01 → 2026-03-31 включительно: 90 дней (12 недель и 6 дней); 3 месяца и 0 дней; рабочих {р}, выходных {90 - р}\n" + _ПЕРЕНОСЫ
    assert _Д(op="diff", **{"from": "2026-01-01", "to": "2026-03-31"}) == ожид
    assert _Д(op="diff", **{"from": "2026-03-31", "to": "2026-01-01"}) == ожид      # обратный порядок — тот же ответ
    р2 = _рабочих(dt.date(2026, 1, 15), dt.date(2026, 3, 20), праз)
    assert р2 == 46
    assert _Д(op="diff", **{"с": "15.01.2026", "по": "20.03.2026"}) == ("2026-01-15 → 2026-03-20 включительно: 65 дней (9 недель и 2 дня); "
                                                                         f"2 месяца и 6 дней; рабочих {р2}, выходных {65 - р2}\n" + _ПЕРЕНОСЫ)
    assert _Д(op="diff", **{"from": "2026-12-18", "to": "2026-12-18"}).startswith("2026-12-18 → 2026-12-18 включительно: 1 день (0 недель и 1 день); "
                                                                                "0 месяцев и 1 день; рабочих 1, выходных 0\n")


def test_dates_конец_периода_возраст_рабочий(monkeypatch):
    d = dt.date(2026, 2, 10)
    assert _Д(op="eom", date="2026-02-10") == f"месяц для {_дн(d)}: первый {_дн(dt.date(2026, 2, 1))}, последний {_дн(dt.date(2026, 2, 28))}\n" + _ПЕРЕНОСЫ
    assert _Д(op="eom", date="2026-02-10", period="quarter") == f"квартал для {_дн(d)}: первый {_дн(dt.date(2026, 1, 1))}, последний {_дн(dt.date(2026, 3, 31))}\n" + _ПЕРЕНОСЫ
    assert _Д(op="eom", date="2026-02-10", период="год") == f"год для {_дн(d)}: первый {_дн(dt.date(2026, 1, 1))}, последний {_дн(dt.date(2026, 12, 31))}\n" + _ПЕРЕНОСЫ
    monkeypatch.setattr(ct, "_utc_now", lambda: dt.datetime(2026, 12, 19, 17, 30, tzinfo=dt.timezone.utc))
    мес = (2026 - 1990) * 12 + 12 - 7 - (19 < 15)              # полных месяцев — своим расчётом
    assert мес == 437 and (dt.date(2026, 12, 19) - dt.date(2026, 12, 15)).days == 4
    assert _Д(op="age", др="1990-07-15") == f"1990-07-15 → 2026-12-19: {мес // 12} лет, {мес % 12} месяцев, 4 дня\n" + _ПЕРЕНОСЫ
    assert _Д(op="age", birth="2026-12-20") == "ошибка инструмента dates: дата рождения в будущем"
    assert _Д(op="is_workday", date="2026-12-19") == f"{_дн(dt.date(2026, 12, 19))} — выходной\n" + _ПЕРЕНОСЫ
    assert _Д(op="is_workday", date="2026-12-21") == f"{_дн(dt.date(2026, 12, 21))} — рабочий день\n" + _ПЕРЕНОСЫ
    assert _Д(op="workday", date="2026-12-26", рабочие=["2026-12-26"]) == f"{_дн(dt.date(2026, 12, 26))} — рабочий день (по списку «рабочие»)\n" + _ПЕРЕНОСЫ
    assert _Д(op="is_workday", date="2026-06-12") == f"{_дн(dt.date(2026, 6, 12))} — праздник\n" + _ПЕРЕНОСЫ


def test_dates_сейчас_зоны(monkeypatch):
    сейчас = dt.datetime(2026, 12, 19, 17, 30, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(ct, "_utc_now", lambda: сейчас)
    u = int(сейчас.timestamp())
    assert u == 1797701400
    м = f"Europe/Moscow: 2026-12-19 20:30:00+0300 | 19 декабря 2026, суббота | unixtime {u}"
    т = f"Asia/Tashkent: 2026-12-19 22:30:00+0500 | 19 декабря 2026, суббота | unixtime {u}"
    assert _Д(op="now", tz=["Europe/Moscow", "Asia/Tashkent"]) == м + "\n" + т + "\n" + _ПЕРЕНОСЫ
    assert _Д() == м + "\n" + _ПЕРЕНОСЫ                                   # без операции — сейчас в Москве
    assert _Д(op="now", tz="мск").startswith("мск: 2026-12-19 20:30:00+0300")
    assert _Д(op="now", tz="UTC").startswith("UTC: 2026-12-19 17:30:00+0000")


def test_dates_ошибки():
    assert _Д(op="shift", date="2026-13-01", days=1) == "ошибка инструмента dates: дата — несуществующая дата «2026-13-01»; например 2026-12-19"
    assert _Д(op="shift", date="29.02.2026", days=1) == "ошибка инструмента dates: дата — несуществующая дата «29.02.2026»; например 2026-12-19"
    assert _Д(op="shift", date="19.02.2026", days=1).startswith("2026-02-19 (четверг) + 1 день = 2026-02-20 (пятница)")   # ДД.ММ.ГГГГ принимается
    assert "дата — ГГГГ-ММ-ДД или ДД.ММ.ГГГГ" in _Д(op="shift", days=1)
    assert "дней — целое число, получено «много»" in _Д(op="shift", date="2026-01-01", days="много")
    assert _Д(op="now", tz="Mars/Olympus") == "ошибка инструмента dates: зона «Mars/Olympus» не найдена: имя IANA, например Europe/Moscow или Asia/Tashkent"
    assert _Д(op="xxx") == ("ошибка инструмента dates: операция — сейчас, сдвиг, разница, конец_периода, возраст или рабочий "
                            "(now, shift, diff, eom, age, is_workday)")
    assert "период — month, quarter или year" in _Д(op="eom", date="2026-01-01", period="decade")
    assert ct.run("dates", "x") == "ошибка инструмента dates: аргументы — объект JSON"
    р1000 = dt.date(2026, 1, 1) + dt.timedelta(days=1000)                          # «1 000» — с группой тысяч
    assert р1000 == dt.date(2028, 9, 27) and _Д(op="shift", date="2026-01-01", days="1 000").startswith(f"2026-01-01 (четверг) + 1000 дней = {_дн(р1000)}")


# ── convert ──────────────────────────────────────────────────────────────────────────────────

_К = lambda **kw: ct.run("convert", kw)  # noqa: E731


def _п(v: Fraction, n: int) -> str:
    """Дробь → n знаков после запятой (0,5 — вверх), без хвостовых нулей, группы по три; своим кодом."""
    with decimal.localcontext() as к:
        к.prec = 80
        к.rounding = decimal.ROUND_HALF_UP
        q = (decimal.Decimal(v.numerator) / decimal.Decimal(v.denominator)).quantize(decimal.Decimal(1).scaleb(-n))
    цел, _, дроб = format(q, "f").partition(".")
    return ("-" if q < 0 else "") + f"{int(цел):,}".replace(",", " ") + ("," + дроб.rstrip("0") if дроб.strip("0") else "")


def test_convert_единицы():
    assert _К(value=10, **{"from": "km"}, to="m") == "10 km = 10 000 m (коэффициент 1 000)"
    assert _К(value=1, **{"from": "mi"}, to="km") == "1 mi = 1,609344 km (коэффициент 1,609344)"
    assert _К(value=5, **{"from": "км"}, to="м") == "5 km = 5 000 m (коэффициент 1 000)"
    assert _К(value=1, **{"from": "km"}, to="км") == "1 km = 1 km (коэффициент 1)"
    assert _К(value=2.5, **{"from": "ч"}, to="мин") == "2,5 h = 150 min (коэффициент 60)"
    assert _К(value=60, **{"from": "kmh"}, to="ms") == "60 kmh = 16,666667 ms (коэффициент 0,277777778)"
    assert _п(Fraction(10 ** 6) / Fraction(2 ** 20), 9) == "0,953674316"          # 1 МБ = 10^6 байт, 1 МиБ = 2^20
    assert _К(value=1536, **{"from": "mb"}, to="mib") == "1 536 mb = 1 464,84375 mib (коэффициент 0,953674316)"
    assert _п(Fraction(2 * 10000) / Fraction("4046.8564224"), 6) == "4,942108"
    assert _К(value=2, **{"from": "ha"}, to="acre") == "2 ha = 4,942108 acre (коэффициент 2,471053815)"
    assert _К(value="1 234,5", **{"from": "kg"}, to="g") == "1 234,5 kg = 1 234 500 g (коэффициент 1 000)"
    assert _К(value=1, **{"from": "lb"}, to="kg") == "1 lb = 0,453592 kg (коэффициент 0,45359237)"       # результат — 6 знаков, коэффициент — 9
    assert _К(value=1, **{"from": "gal"}, to="l") == "1 gal = 3,785412 l (коэффициент 3,785411784)"


def test_convert_температура_и_топливо():
    assert _К(value=100, **{"from": "c"}, to="f") == "100 c = 212 f (пересчёт через кельвины)"
    assert _К(value=-40, **{"from": "f"}, to="c") == "-40 f = -40 c (пересчёт через кельвины)"
    assert _К(value=0, **{"from": "c"}, to="k") == "0 c = 273,15 k (пересчёт через кельвины)"
    mpg = Fraction(100000) * Fraction("3.785411784") / Fraction("1609.344")      # л/100 км ↔ миль на галлон (США)
    assert 235 < mpg < 236 and _п(mpg / 8, 6) == "29,401823" and _п(mpg, 4) == "235,2146"
    assert _К(value=8, **{"from": "l100km"}, to="mpg") == "8 l100km = 29,401823 mpg (обратно пропорционально: 235,2146 / величина)"
    assert _К(value=30, **{"from": "mpg"}, to="l100km").startswith("30 mpg = 7,840486 l100km")
    assert _К(value=5, **{"from": "mpg"}, to="mpg") == "5 mpg = 5 mpg (коэффициент 1)"
    assert "расход — положительное число" in _К(value=0, **{"from": "l100km"}, to="mpg")


def test_convert_ошибки_единиц():
    assert _К(value=1, **{"from": "kg"}, to="km") == "ошибка инструмента convert: «kg» (масса) и «km» (длина) — разные семейства"
    assert _К(value=1, **{"from": "c"}, to="kg") == "ошибка инструмента convert: «c» (температура) и «kg» (масса) — разные семейства"
    assert _К(value=1, **{"from": "kg"}, to="световой_год").startswith("ошибка инструмента convert: единица «световой_год» неизвестна или из другого "
                                                                      "семейства; поддерживаются: длина: mm cm m km mi ft in yd; масса:")
    assert _К(value=1, **{"from": "световой_год"}, to="kg").startswith("ошибка инструмента convert: единица «световой_год» неизвестна")
    нуж = "ошибка инструмента convert: нужны «из» и «в»: единица (km, kg…) или код валюты из трёх букв (RUB, USD)"
    assert _К(value=1) == нуж and _К(value=1, **{"from": "km"}) == нуж
    assert _К(**{"from": "km"}, to="m") == "ошибка инструмента convert: величина — число"
    assert "величина — не больше 10^15" in _К(value=10 ** 16, **{"from": "km"}, to="m")
    assert "величина — число, получено «много»" in _К(value="много", **{"from": "km"}, to="m")


def _cbr(code, rate, nominal=1, день="19.12.2026", т=1798000000, ид=None):
    """Запись ЦБ в форме нормализатора source_tools (_o_cbr)."""
    return {"id": ид or f"CBR:{code}:{день}", "charcode": code, "nominal": nominal, "name": code, "rate": rate,
            "base": "RUB", "date": день, "source": "cbr", "ttl_sec": 21600,
            "provenance": {"fetched_at": т, "recipe": "source:cbr_rates"}}


def test_convert_валюта_прямой_курс():
    dr.append("ref_fx_rate", [_cbr("USD", 78.1234), _cbr("EUR", 85.5), _cbr("CNY", 108.7, nominal=10)])
    assert _К(value=1000, **{"from": "RUB"}, to="USD") == ("1 000 RUB = 12,8003 USD\nкурс: 1 RUB = 0,0128 USD (1 USD = 78,1234 RUB)\n"
                                                           "дата: 19.12.2026\nзаписи: CBR:USD:19.12.2026")
    assert _п(Fraction(1000) / Fraction("78.1234"), 4) == "12,8003" and _п(1 / Fraction("78.1234"), 6) == "0,0128"
    assert _К(value=100, **{"from": "usd"}, to="rub").startswith("100 USD = 7 812,34 RUB\n")
    assert _К(value=10000, **{"from": "RUB"}, to="CNY").startswith("10 000 RUB = 919,9632 CNY\n")   # номинал 10 юаней
    assert _К(value=1000, **{"from": "rub"}, to="RUB") == "1 000 RUB = 1 000 RUB (одна валюта)"


def test_convert_валюта_через_третью_валюту_и_свежесть():
    dr.append("ref_fx_rate", [_cbr("USD", 78.1234), _cbr("EUR", 85.5),
                              {"id": "X1", "base": "USD", "charcode": "CHF", "rate": 1, "provenance": {"fetched_at": 1000}},
                              {"id": "X2", "base": "CHF", "charcode": "EUR", "rate": 2, "provenance": {"fetched_at": 1000}}])
    к = Fraction("78.1234") / Fraction("85.5")                # USD → RUB → EUR: путь через рубль свежее пути через CHF
    assert _п(к * 100, 4) == "91,3724" and _п(к, 6) == "0,913724"
    assert _К(value=100, **{"from": "USD"}, to="EUR") == (f"100 USD = {_п(к * 100, 4)} EUR\nкурс: 1 USD = {_п(к, 6)} EUR (1 EUR = {_п(1 / к, 4)} USD)\n"
                                                          "дата: 19.12.2026\nзаписи: CBR:USD:19.12.2026, CBR:EUR:19.12.2026")
    dr.append("ref_fx_rate", [_cbr("USD", 80, т=1000, ид="OLD:USD")])             # запись старее — не берётся
    assert "CBR:USD:19.12.2026" in _К(value=100, **{"from": "USD"}, to="EUR")
    dr.append("ref_fx_rate", [_cbr("USD", 80, т=1798000100, ид="NEW:USD")])       # свежая запись той же пары — берётся
    assert _К(value=100, **{"from": "USD"}, to="RUB").startswith("100 USD = 8 000 RUB\n")
    assert "NEW:USD" in _К(value=100, **{"from": "USD"}, to="RUB")
    dr.append("ref_fx_rate", [dict(_cbr("USD", 77), provenance={"fetched_at": 1798000200, "recipe": "source:cbr_rates"})])   # новая версия по id
    out = _К(value=100, **{"from": "USD"}, to="RUB")
    assert out.startswith("100 USD = 7 700 RUB\n") and out.endswith("записи: CBR:USD:19.12.2026")


def test_convert_валюта_моех_er_api_и_нет_курса():
    д1 = dt.datetime.fromtimestamp(1798000002, dt.timezone.utc).date().isoformat()
    dr.append("ref_fx_rate", [
        {"id": "MOEX:USD000UTSTOM:2026-12-19:15:00:00", "SECID": "USD000UTSTOM", "TRADEDATE": "2026-12-19", "TRADETIME": "15:00:00",
         "LAST": 78.5, "base": "USD", "quote": "RUB", "source": "moex", "provenance": {"fetched_at": 1798000001}},
        {"id": "ERAPI:USD:EUR", "base": "USD", "charcode": "EUR", "rate": 0.85, "source": "er_api", "provenance": {"fetched_at": 1798000002}},
        {"id": "BAD:GBP", "charcode": "GBP", "base": "RUB", "rate": 0, "source": "cbr"},          # нулевой курс — не ребро
    ])
    assert _К(value=100, **{"from": "USD"}, to="RUB") == ("100 USD = 7 850 RUB\nкурс: 1 USD = 78,5 RUB (1 RUB = 0,0127 USD)\n"
                                                         "дата: 2026-12-19\nзаписи: MOEX:USD000UTSTOM:2026-12-19:15:00:00")
    е = Fraction("0.85") * Fraction("78.5")                   # EUR → USD (er-api) → RUB (МОЕХ)
    assert _п(е * 100, 4) == "6 672,5" and _п(е, 6) == "66,725" and _п(1 / е, 4) == "0,015"
    assert _К(value=100, **{"from": "EUR"}, to="RUB") == (f"100 EUR = {_п(е * 100, 4)} RUB\nкурс: 1 EUR = {_п(е, 6)} RUB (1 RUB = {_п(1 / е, 4)} EUR)\n"
                                                         f"дата: 2026-12-19, {д1}\nзаписи: ERAPI:USD:EUR, MOEX:USD000UTSTOM:2026-12-19:15:00:00")
    assert _К(value=1, **{"from": "RUB"}, to="GBP") == "ошибка инструмента convert: нет свежего курса RUB→GBP: вызовите open_data с источником cbr_rates или fx_rates"
    assert ct.run("convert", "x") == "ошибка инструмента convert: аргументы — объект JSON"


def test_convert_транслит():
    out = _К(text="Соколова Елена Юрьевна", mode="паспорт")
    assert out.splitlines()[0] == "транслит (паспорт): SOKOLOVA YELENA IUREVNA" and out.splitlines()[1].startswith("правила: ")
    assert _К(text="Ёлкин Игорь", режим="icao").startswith("транслит (icao): ELKIN IGOR")
    assert _К(text="Ежов Пётр Подъездный Мышкин", mode="паспорт").startswith("транслит (паспорт): YEZHOV PETR PODIEEZDNYI MYSHKIN")   # ъ → ie
    assert _К(text="Поеду домой", mode="паспорт").startswith("транслит (паспорт): POYEDU DOMOI")
    assert _К(text="Отчёт о продажах 2026: итоги!", mode="url").startswith("транслит (url): otchet-o-prodazhakh-2026-itogi")
    assert _К(text="Q1 2026 Отчёт", mode="url").startswith("транслит (url): q1-2026-otchet")
    assert _К(text="Иванов", mode="xxx") == "ошибка инструмента convert: режим — паспорт, icao или url"
    assert "не длиннее 2 000" in _К(text="а" * 2001)


# ── validate ─────────────────────────────────────────────────────────────────────────────────

_В = lambda **kw: ct.run("validate", kw)  # noqa: E731


def test_validate_инн_огрн_снилс_своими_алгоритмами():
    осн = "770708389"
    assert _инн10(осн) == "3"
    assert _В(тип="инн", значение=" 7707-0838-93 ") == "инн 7707-0838-93: ок | нормализовано: 7707083893 | юрлицо"
    осн12 = "500100732259"[:10]
    assert _инн12(осн12) == "59"
    assert _В(kind="inn", value="500100732259") == "инн 500100732259: ок | нормализовано: 500100732259 | ИП"
    плохой = осн + _инн10(осн)
    плохой = плохой[:-1] + str((int(плохой[-1]) + 1) % 10)
    assert _В(тип="инн", значение=плохой) == f"инн {плохой}: не ок | нормализовано: {плохой} | контрольная цифра не сходится"
    assert "нужно 10 (юрлицо) или 12 (ИП) цифр" in _В(тип="инн", значение="77070838")
    огрн = "102770013219" + _огрн("102770013219", 11)
    assert огрн == "1027700132195"
    assert _В(тип="огрн", значение=огрн) == f"огрн {огрн}: ок | нормализовано: {огрн} | год регистрации 2002"
    ип = "30450011600015" + _огрн("30450011600015", 13)
    assert ип == "304500116000157" and _В(тип="огрнип", значение=ип) == f"огрнип {ип}: ок | нормализовано: {ип} | год регистрации 2004"
    assert _В(тип="ogrn", value="1027700132194") == "огрн 1027700132194: не ок | нормализовано: 1027700132194 | контрольная цифра 5 ≠ 4; год регистрации 2002"
    assert "нужно 13 цифр" in _В(тип="огрн", значение="10277001321") and "нужно 15 цифр" in _В(тип="огрнип", значение=огрн)
    assert _снилс("322222223") == "00" and _снилс("322222232") == "00"          # суммы 100 и 101 → «00»
    assert _снилс("222333223") == "05" and _снилс("112233445") == "95"          # 106 % 101 = 5; сумма 95 < 100
    for осн in ("112233445", "222333223", "222333232", "322222223", "000000000"):
        к = _снилс(осн)
        вид = f"{осн[:3]}-{осн[3:6]}-{осн[6:]} {к}"
        assert _В(тип="снилс", значение=вид) == f"снилс {вид}: ок | нормализовано: {осн}{к} | контроль верен"
    assert _В(тип="snils", value="112-233-445 96") == "снилс 112-233-445 96: не ок | нормализовано: 11223344596 | контроль 95 ≠ 96"
    assert "нужно 11 цифр" in _В(тип="снилс", значение="112-233-445")


def test_validate_iban_бик_кпп():
    de = _iban("DE", "370400440532013000")
    assert de == "DE89370400440532013000"
    assert _В(тип="iban", значение="DE89 3704 0044 0532 0130 00") == f"iban DE89 3704 0044 0532 0130 00: ок | нормализовано: {de} | DE, mod-97 верен"
    zz = _iban("ZZ", "1234567890123456")                # страны нет в таблице длин — только mod-97
    assert _В(тип="iban", значение=zz) == f"iban {zz}: ок | нормализовано: {zz} | ZZ, mod-97 верен (длина по стране неизвестна — только mod-97)"
    кривой = de[:-1] + str((int(de[-1]) + 1) % 10)
    assert _В(тип="iban", значение=кривой) == f"iban {кривой}: не ок | нормализовано: {кривой} | модуль 97 не сходится"
    assert _В(тип="iban", значение=de[:-1]).endswith(f"| длина IBAN DE — 22 знаков, получено 21")
    assert _В(тип="iban", значение="GB29 NWBK 6016 1331 9268 19").endswith("| GB, mod-97 верен")
    assert _В(тип="iban", значение="RU0 cocktail").endswith("| формат: две буквы страны, 2 контрольные цифры, BBAN")
    assert _В(тип="бик", значение="044525225") == "бик 044525225: ок | нормализовано: 044525225 | код территории 45, условный номер 225"
    assert _В(тип="bik", value="144525225").endswith("| БИК начинается с 04") and "нужно 9 цифр" in _В(тип="бик", значение="044525")
    assert _В(тип="кпп", значение="773301001") == "кпп 773301001: ок | нормализовано: 773301001 | причина 7733, налоговый орган 01, порядковый 001"
    assert _В(тип="кпп", значение="773300000") == ("кпп 773300000: не ок | нормализовано: 773300000 | "
                                                  "9 цифр; 5–6-я — код налогового органа, последние три — не 000")


def test_validate_email_телефон_карта():
    assert _В(тип="email", значение=" Ivan@Example.RU ") == "email Ivan@Example.RU: ок | нормализовано: ivan@example.ru"
    assert _В(тип="email", значение="a@b") == "email a@b: не ок | нормализовано: a@b | формат: имя@домен.зона"
    assert _В(тип="телефон", значение="8 (912) 345-67-89") == "телефон 8 (912) 345-67-89: ок | нормализовано: +79123456789 | Россия, E.164"
    assert _В(тип="phone", value="+7 495 123-45-67") == "телефон +7 495 123-45-67: ок | нормализовано: +74951234567 | E.164"
    assert _В(тип="телефон", значение="+1 (415) 555-2671") == "телефон +1 (415) 555-2671: ок | нормализовано: +14155552671 | E.164"
    assert _В(тип="телефон", значение="495 123-45-67").endswith("| нормализовано: +74951234567 | Россия, E.164 (без кода страны)")
    assert _В(тип="телефон", значение="12345") == "телефон 12345: не ок | нормализовано: 12345 | РФ: +7 или 8 и 10 цифр; иностранный — только E.164 (+…)"
    карта = "411111111111111" + _лун("411111111111111")
    assert карта == "4111111111111111"
    assert _В(тип="карта", значение="4111 1111 1111 1111") == f"карта 4111 1111 1111 1111: ок | нормализовано: {карта} | Лун верен, Visa"
    мир = "220012345678901" + _лун("220012345678901")
    assert _В(тип="card", value=мир) == f"карта {мир}: ок | нормализовано: {мир} | Лун верен, MIR"
    assert _В(тип="карта", значение="4111-1111-1111-1112") == "карта 4111-1111-1111-1112: не ок | нормализовано: 4111111111111112 | Лун не сходится"
    assert "нужно 13–19 цифр" in _В(тип="карта", значение="4111 1111")


def test_validate_маски_хэш_uuid():
    assert _В(маска="Иванов Иван Иванович", тип="фио") == "маска: Иванов И.И."
    assert _В(mask="8 (912) 345-67-89", kind="phone") == "маска: +7 9••• •••-67-89"
    assert _В(маска="+7 495 123-45-67", тип="телефон") == "маска: +7•••••••• 67"
    assert _В(маска="4111 1111 1111 1111", тип="карта") == "маска: •••• •••• •••• 1111"
    assert _В(маска="ivan@example.ru", тип="email") == "маска: i•••@example.ru"
    assert _В(маска="7707083893", тип="инн") == "маска: 7••••••••3"
    assert _В(маска="112-233-445 95", тип="снилс") == "маска: •••-•••-••• 95"
    assert _В(маска="Иванов", тип="фио") == "ошибка инструмента validate: фио — не распознано: нужны хотя бы фамилия и имя"
    assert _В(маска="123", тип="x") == "ошибка инструмента validate: тип маски — фио, телефон, карта, email, инн или снилс"
    assert _В(хэш="a", алгоритм="sha256") == "sha256: ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb" == f"sha256: {hashlib.sha256(b'a').hexdigest()}"
    assert _В(hash="a", algo="md5") == "md5: 0cc175b9c0f1b6a831c399e269772661" == f"md5: {hashlib.md5(b'a').hexdigest()}"
    assert _В(hash="abc", algo="sha1") == "sha1: a9993e364706816aba3e25717850c26c9cd0d89d" == f"sha1: {hashlib.sha1(b'abc').hexdigest()}"
    assert _В(hash="abc", algo="sha512") == f"sha512: {hashlib.sha512(b'abc').hexdigest()}"
    assert _В(hash="abc") == f"sha256: {hashlib.sha256(b'abc').hexdigest()}"            # по умолчанию sha256
    assert _В(hash="abc", algo="crc32") == "ошибка инструмента validate: алгоритм — md5, sha1, sha256 или sha512"
    u = _В(uuid=True, count=3).splitlines()
    assert len(u) == 3 and len(set(u)) == 3 and all(str(uuid.UUID(x)) == x and uuid.UUID(x).version == 4 for x in u)
    assert len(_В(uuid="да").splitlines()) == 1 and _В(uuid=True, count=11) == "ошибка инструмента validate: количество — от 1 до 10"


def test_validate_ошибки():
    без_типа = ("ошибка инструмента validate: тип — инн, кпп, огрн, огрнип, снилс, iban, бик, email, телефон, карта, uuid; "
                "или маска/хэш")
    assert _В(тип="x") == без_типа and _В() == без_типа
    assert _В(тип="инн") == "ошибка инструмента validate: нужно значение"
    assert ct.run("validate", "x") == "ошибка инструмента validate: аргументы — объект JSON"
    assert _В(uuid=True, count="0") == "ошибка инструмента validate: количество — от 1 до 10"
    assert "количество — целое число, получено «три»" in _В(uuid=True, count="три")


# ── text ─────────────────────────────────────────────────────────────────────────────────────

_Т = lambda **kw: ct.run("text", kw)  # noqa: E731


def test_text_статистика():
    t = "Привет, мир! Как дела?\nВторая строка."
    без, слов = len(re.sub(r"\s", "", t)), len(t.split())
    assert (len(t), без, слов, len(t.splitlines())) == (37, 32, 6, 2)
    assert _Т(text=t) == (f"статистика: знаков: {len(t)}; без пробелов: {без}; слов: {слов}; строк: 2; предложений: 3; "
                          f"минут чтения (180 слов/мин): {math.ceil(слов / 180)}")
    assert _Т() == "статистика: знаков: 0; без пробелов: 0; слов: 0; строк: 0; предложений: 0; минут чтения (180 слов/мин): 0"
    длинный = "слово " * 361                               # 361 слово → 3 минуты (потолок 361/180)
    assert _Т(op="stats", text=длинный).endswith(f"слов: 361; строк: 1; предложений: 1; минут чтения (180 слов/мин): {math.ceil(361 / 180)}")
    assert _Т(op="stats", text=длинный).endswith("минут чтения (180 слов/мин): 3")


def test_text_diff():
    assert _Т(op="diff", а="x\ny\nz", б="x\nY\nz\nw") == "diff: +2 −1\n--- а\n+++ б\n@@ -1,3 +1,4 @@\n x\n-y\n+Y\n z\n+w"
    assert _Т(op="diff", a="same", b="same") == "diff: нет отличий"               # одинаковые тексты — без заголовков
    а = "\n".join(f"строка {i}" for i in range(300))
    б = "\n".join(f"новая {i}" for i in range(304))
    d = list(difflib.unified_diff(а.splitlines(), б.splitlines(), fromfile="а", tofile="б", lineterm="", n=2))
    out = _Т(op="diff", a=а, б=б).splitlines()
    assert len(d) == 607 and out[0] == "diff: +304 −300" and len(out) == 201      # потолок 200 строк + строка «показано»
    assert out[1:200] == d[:199] and out[-1] == f"показано 200 из {1 + len(d)}"


def test_text_json():
    assert _Т(op="json", check=True, text='{"a": [1, 2]}') == "json: ок (объект, 13 знаков)"
    assert _Т(op="json", text="[1, 2, 3]") == "json: ок (массив, 9 знаков)"
    плохой = _Т(op="json", check=True, text="{")
    assert плохой.startswith("json: не ок — ") and плохой.endswith("(строка 1, позиция 2)")   # позиция — колонка ошибки json.loads
    out = _Т(op="json", формат="pretty", text='{"b":1,"a":{"c":[1,2]}}')
    assert out.startswith('json:\n{\n  "b": 1,\n  "a": {\n    "c": [\n      1,\n      2\n    ]\n  }\n}')
    assert json.loads(out[len("json:\n"):]) == {"b": 1, "a": {"c": [1, 2]}}
    сорт = _Т(op="json", format="sort", text='{"b": 1, "a": 2}')
    assert сорт.index('"a"') < сорт.index('"b"') and json.loads(сорт[len("json:\n"):]) == {"b": 1, "a": 2}
    assert _Т(op="json", формат="compact", text='{"b": 1, "a": 2}') == 'json: {"b":1,"a":2}'
    assert _Т(op="json", формат="yaml", text="{}") == "ошибка инструмента text: формат — pretty, compact или sort"


def test_text_base64_и_извлечение():
    код = base64.b64encode("Привет, мир!".encode("utf-8")).decode("ascii")
    assert _Т(op="base64", action="encode", text="Привет, мир!") == "base64: " + код == "base64: 0J/RgNC40LLQtdGCLCDQvNC40YAh"
    assert _Т(op="base64", text="Привет, мир!") == "base64: " + код              # действие по умолчанию — encode
    assert _Т(op="base64", действие="decode", текст=код) == "base64: Привет, мир!"
    assert _Т(op="base64", action="decode", text="!!!").startswith("ошибка инструмента text: не base64 или не utf-8")
    assert _Т(op="base64", action="decode", text="0/J/Qg==") == "ошибка инструмента text: не base64 или не utf-8: UnicodeDecodeError"
    assert _Т(op="base64", action="rot13", text="x") == "ошибка инструмента text: действие — encode или decode"
    т = ("Пишите ivan@example.ru или Ivan2@Example.RU; тел. 8 (912) 345-67-89, +7 495 123-45-67. "
         "ИНН 7707083893, ОГРН 1027700132195. Суммы: 1 234,56 ₽, 10 руб., 5 $, 7.5 EUR")
    assert _Т(op="extract", text=т) == ("e-mail (2): ivan@example.ru, Ivan2@Example.RU\n"
                                       "телефоны (2): +79123456789, +74951234567\n"
                                       "ИНН (1): 7707083893\n"
                                       "суммы (4): 1 234,56 ₽, 10 руб., 5 $, 7.5 EUR")
    пусто = _Т(op="извлечь", text="ни одного реквизита; счёт 7708123456 — 10 цифр, не телефон")
    assert пусто == "e-mail (0): —\nтелефоны (0): —\nИНН (0): —\nсуммы (0): —"


def test_text_пределы_и_ошибки():
    assert "не длиннее 50 000" in _Т(text="x" * 50001) and len(_Т(text="x" * 50000)) > 20
    assert "не длиннее 50 000" in _Т(op="diff", а="x" * 50001)
    assert _Т(op="zzz") == "ошибка инструмента text: операция — статистика, diff, json, base64 или извлечь (stats, extract)"
    assert ct.run("text", "не словарь") == "ошибка инструмента text: аргументы — объект JSON"
    assert ct.run("calcx", {}) == "ошибка инструмента calcx: неизвестный инструмент"
    for имя in ct.COMMON:
        assert ct.run(имя, None) == f"ошибка инструмента {имя}: аргументы — объект JSON"
        assert isinstance(ct.run(имя, {}), str) and ct.run(имя, {})      # пустые аргументы — справка или расчёт по умолчанию, не падение


# ── доступность каждому навыку и гигиена модуля ───────────────────────────────────────────────

def test_доступны_каждому_навыку_через_run_tool(monkeypatch):
    monkeypatch.setattr(skill_tools, "_frontmatter_tools", lambda sid: ["data_query", "calc"] if sid == "fm-skill" else None)
    fake = types.ModuleType("cli")                       # вместо cli.ape: skills/ не читаем, ответ «дефолта класса» задан
    fake.ape = types.SimpleNamespace(skill_safety=lambda sid: {"cite": sid == "cite-skill"}, load_skill_body=lambda sid: None)
    monkeypatch.setitem(sys.modules, "cli", fake)
    assert skill_tools.tools_for("fm-skill") == ["data_query", "calc", "dates", "convert", "validate", "text"]   # без повтора
    assert set(ct.COMMON) <= set(skill_tools.tools_for("audit1c-rank")) and "audit1c_checks" in skill_tools.tools_for("audit1c-rank")
    assert set(ct.COMMON) <= set(skill_tools.tools_for("cite-skill")) and set(ct.COMMON) <= set(skill_tools.tools_for("researcher"))
    assert set(skill_tools.READ_BASE) <= set(skill_tools.tools_for("researcher"))

    запустить = lambda sid, имя, арг, **п: asyncio.run(skill_tools.run_tool(sid, имя, арг, **п))  # noqa: E731
    assert запустить("fm-skill", "calc", {"expr": "2+2"}, actor="агент") == "4"
    assert запустить("cite-skill", "text", {"op": "json", "check": True, "text": "[1]"}) == "json: ок (массив, 3 знаков)"
    assert запустить("researcher", "dates", {"op": "is_workday", "date": "2026-12-19"}).startswith("2026-12-19 (суббота) — выходной")
    чужой = запустить("fm-skill", "web_search", {"query": "x"})
    assert чужой.startswith("инструмент «web_search» не разрешён навыку fm-skill; доступны: data_query, calc, dates, convert, validate, text")
    assert запустить("fm-skill", "calc", {"expr": "1/0"}) == "ошибка инструмента calc: деление на ноль"
    бл = запустить("fm-skill", "calc", {"expr": "1"}, safety={"аудитория": "external"})
    assert '"guardrail": "заблокировано"' in бл and "аудитория «external» уже разрешённого потолка «internal» для «calc»" in бл
    недовер = запустить("fm-skill", "calc", {"expr": "1"}, safety={"источник": "письмо контрагента"})
    assert '"guardrail": "заблокировано"' in недовер and "источник «counterparty» недостоверен для «calc»" in недовер
    assert set(ct.COMMON) <= set(skill_tools.DESCRIPTIONS) and skill_tools.COMMON == ct.COMMON == ["calc", "dates", "convert", "validate", "text"]


def test_модуль_без_сети_eval_и_открытых_файлов():
    src = Path(ct.__file__).read_text(encoding="utf-8")
    импорт, вызовы = set(), set()
    for уз in ast.walk(ast.parse(src)):
        if isinstance(уз, ast.Import):
            импорт |= {a.name.split(".")[0] for a in уз.names}
        elif isinstance(уз, ast.ImportFrom):
            импорт.add((уз.module or "").split(".")[0])
        elif isinstance(уз, ast.Call) and isinstance(уз.func, ast.Name):
            вызовы.add(уз.func.id)
    assert импорт <= set("base64 datetime decimal difflib hashlib json math re uuid fractions zoneinfo __future__".split()) | {""}
    assert not импорт & {"httpx", "requests", "socket", "urllib", "http", "ssl", "aiohttp", "subprocess", "asyncio", "os", "pathlib"}
    assert not вызовы & {"eval", "exec", "compile", "__import__", "open", "input", "getattr", "setattr"}
    assert "eval(" not in src and "exec(" not in src and "socket" not in src

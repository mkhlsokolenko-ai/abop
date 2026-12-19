# -*- coding: utf-8 -*-
"""Общие инструменты (тир 1): calc, dates, convert, validate, text — без сети, только stdlib.

«Числа считает инструмент, модель объясняет»: детерминированно, мгновенно, независимо от модели.
Приходят каждому навыку автоматически (skill_tools.COMMON), без перечисления во frontmatter.
Точный расчёт — Fraction для четырёх действий и целых степеней, Decimal (28 знаков, свой контекст)
для трансцендентных; свой лексер и рекурсивный спуск, без eval/exec. Валютные курсы — только свежие
записи Data Plane (ref_fx_rate); сам тул в сеть не ходит.
"""
from __future__ import annotations

import base64
import datetime as dt
import decimal
import difflib
import hashlib
import json
import math
import re
import uuid
from fractions import Fraction
from zoneinfo import ZoneInfo

from . import dataplane_records as dr

COMMON = ["calc", "dates", "convert", "validate", "text"]
TOOLS = frozenset(COMMON)


class CommonError(Exception):
    """Неверные аргументы или данные; текст уже готов для агента."""


# ── аргументы и примитивы ─────────────────────────────────────────────────────────────────────

def _arg(args: dict, *names, default=None):
    """Первое непустое значение из синонимов (рус/англ) — как в source_tools."""
    for n in names:
        v = args.get(n)
        if v is not None and v != "":
            return v
    return default


def _clean(v, limit: int = 600) -> str:
    s = re.sub(r"\s+", " ", str(v if v is not None else "")).strip()
    return s[:limit]


def _int(v, what: str = "число") -> int:
    """Целое из аргумента; иначе — ошибка."""
    if isinstance(v, bool) or v is None or v == "":
        raise CommonError(f"{what} — целое число")
    if isinstance(v, float) and v.is_integer():
        return int(v)
    try:
        return int(re.sub(r"[\s\u00a0\u2009]", "", str(v)))
    except ValueError:
        raise CommonError(f"{what} — целое число, получено «{_clean(v, 40)}»")


def _число(v, what: str = "число"):
    """Число из аргумента или литерала: int/float/строка («1 234,56») → Fraction; иначе — ошибка."""
    if isinstance(v, bool) or v is None or v == "":
        raise CommonError(f"{what} — число")
    if isinstance(v, (Fraction, decimal.Decimal, int)):
        x = Fraction(v) if not isinstance(v, int) else Fraction(v)
    else:
        try:
            if isinstance(v, float):
                return _число(repr(v), what)
            s = re.sub(r"[\s\u00a0\u2009]", "", str(v)).replace(",", ".")
            if "/" in s:
                raise ValueError
            x = Fraction(decimal.Decimal(s))
        except (ValueError, decimal.InvalidOperation, ArithmeticError, OverflowError):
            raise CommonError(f"{what} — число, получено «{_clean(v, 40)}»")
    if abs(x) > 10 ** 15:
        raise CommonError(f"{what} — не больше 10^15")
    return x


_ДА = {"true", "1", "да", "yes", "on", "y", "+"}


def _bool(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in _ДА
    return bool(v)


def _obj(v, what: str = "параметры") -> dict:
    """Объект или JSON-строка; иначе — ошибка."""
    if v is None or v == "":
        return {}
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            raise CommonError(f"{what} — объект JSON")
    if not isinstance(v, dict):
        raise CommonError(f"{what} — объект JSON")
    return v


def _список(v, what: str) -> list:
    if v is None or v == "":
        return []
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            v = [x for x in re.split(r"[;,\s]+", v) if x]
    if isinstance(v, (list, tuple)):
        return list(v)
    return [v]


# ── печать чисел: запятая, группы по три ──────────────────────────────────────────────────────

# свой контекст: глобальный не трогаем; расширенный диапазон экспонент — 10**10000 не переполняется
_КТХ = decimal.Context(prec=28, rounding=decimal.ROUND_HALF_UP, Emax=decimal.MAX_EMAX, Emin=decimal.MIN_EMIN)
_ПЕЧ = decimal.Context(prec=15, rounding=decimal.ROUND_HALF_UP, Emax=decimal.MAX_EMAX, Emin=decimal.MIN_EMIN)
_10_1000 = 10 ** 1000


def _цифр(n: int) -> int:
    """Число десятичных цифр |n| без str: в 3.11+ перевод огромного int в строку ограничен."""
    if n == 0:
        return 1
    d = int(n.bit_length() * 0.30103) + 1
    while 10 ** d > n:
        d -= 1
    while 10 ** (d + 1) <= n:
        d += 1
    return d + 1


def _группы(s: str) -> str:
    """Целая часть → группы по три («1 234 567»)."""
    return f"{int(s):,}".replace(",", " ") if len(s) <= 18 else s


def _печать(цифры: str, exp: int, минус: bool) -> str:
    """±цифры × 10^exp → текст; огромные и мелкие — мантиссой («1 · 10^10000»)."""
    цифры = цифры.lstrip("0")
    if not цифры:
        return "0"
    e = exp + len(цифры) - 1             # порядок: d,ddd × 10^e
    знак = "-" if минус else ""
    if e >= 18 or e <= -18:
        return f"{знак}{(цифры[0] + ',' + цифры[1:]).rstrip('0').rstrip(',')} · 10^{e}"
    if exp >= 0:
        return знак + _группы(цифры + "0" * exp)
    s = цифры.rjust(-exp + 1, "0")
    s = (s[:exp] + "," + s[exp:]).rstrip("0").rstrip(",")
    целое, _, дробь = s.partition(",")
    return знак + _группы(целое) + ("," + дробь if дробь else "")


def _с_точностью(x: Fraction, n: int) -> str:
    """Ровно n знаков после запятой, арифметическое округление (0,5 — вверх)."""
    num, den = abs(x.numerator), x.denominator
    q = (2 * num * 10 ** n + den) // (2 * den)
    if q.bit_length() > 64:              # огромное значение — мантиссой
        return _fmt(x)
    s = str(q)
    if n:
        s = s.zfill(n + 1)
        s = s[:-n] + "," + s[-n:]
    целое, _, дробь = s.partition(",")
    return ("-" if x < 0 and q else "") + _группы(целое) + ("," + дробь if дробь else "")


def _fmt(x, n: int | None = None) -> str:
    """Число → текст: запятая, группы по три, без хвостовых нулей; n — ровно n знаков."""
    if isinstance(x, decimal.Decimal):
        if not x.is_finite():
            raise CommonError("результат — не конечное число")
        if n is None or abs(x.adjusted()) > 15:
            t = _ПЕЧ.create_decimal(x).as_tuple()
            return _печать("".join(map(str, t.digits)), t.exponent, bool(t.sign))
        x = Fraction(x)
    if n is not None:
        return _с_точностью(x, n)
    num, den = abs(x.numerator), x.denominator
    z = 0
    while den % _10_1000 == 0:           # десятки пачкой — 10**-10000 не гонять по одному
        den //= _10_1000
        z += 1000
    a = b = 0
    while den % 2 == 0:
        den //= 2
        a += 1
    while den % 5 == 0:
        den //= 5
        b += 1
    if den == 1:                         # конечная дробь — точно, до 18 значащих цифр
        k = max(a, b)
        N = num * 2 ** (k - a) * 5 ** (k - b)
        if _цифр(N) <= 18:
            return _печать(str(N), -(z + k), x < 0)
    t = _ПЕЧ.divide(decimal.Decimal(num), decimal.Decimal(x.denominator)).as_tuple()
    return _печать("".join(map(str, t.digits)), t.exponent, bool(t.sign) or x < 0)


# ── число прописью ────────────────────────────────────────────────────────────────────────────

_Д = (("один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"),
      ("одна", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"))
_11 = "десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split()
_10 = "двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split()
_100 = "сто двести триста четыреста пятьсот шестьсот семьсот восемьсот девятьсот".split()
_КЛАСС = ((10 ** 12, ("триллион", "триллиона", "триллионов"), False), (10 ** 9, ("миллиард", "миллиона", "миллионов"), False),
          (10 ** 6, ("миллион", "миллиона", "миллионов"), False), (10 ** 3, ("тысяча", "тысячи", "тысяч"), True))
_РУБ = ("рубль", "рубля", "рублей")
_КОП = ("копейка", "копейки", "копеек")


def _форма(n: int, ф: tuple) -> str:
    """Форма существительного по числу: 1 рубль, 2 рубля, 5 рублей, 11 рублей, 21 рубль."""
    d, c = n % 10, n % 100
    return ф[0] if d == 1 and c != 11 else ф[1] if 2 <= d <= 4 and not 12 <= c <= 14 else ф[2]


def _три(n: int, ж: bool) -> str:
    """0–999 словами; ж — женский род единиц (одна, две)."""
    сот, ост = divmod(n, 100)
    ч = [_100[сот - 1]] if сот else []
    if 10 <= ост <= 19:
        ч.append(_11[ост - 10])
    elif ост:
        д, е = divmod(ост, 10)
        if д:
            ч.append(_10[д - 2])
        if е:
            ч.append(_Д[ж][е - 1])
    return " ".join(ч)


def _целое_текстом(m: int, units=None, ж: bool = False) -> str:
    """Целое < 10^15 словами; units(n) — существительное после единиц (валюта)."""
    if m == 0:
        return "ноль" + (" " + units(0) if units else "")
    ч = []
    for ст, слово, ж_к in _КЛАСС:
        k, m = divmod(m, ст)
        if k:
            ч.append(f"{_три(k, ж_к)} {_форма(k, слово)}")
    if m or units:                      # ноль единиц при старших классах не пишем: «миллион рублей», а не «миллион ноль рублей»
        е = _три(m, ж) if m else ""
        ч.append(f"{е} {units(m)}" if units and е else (units(m) if units else е))
    return " ".join(ч)


# ── calc: точная арифметика и разбор выражения ────────────────────────────────────────────────

def _D(x):
    """→ Decimal (28 знаков)."""
    return x if isinstance(x, decimal.Decimal) else _КТХ.divide(decimal.Decimal(x.numerator), decimal.Decimal(x.denominator))


def _F(x) -> Fraction:
    """→ Fraction точно."""
    if isinstance(x, Fraction):
        return x
    if abs(x.adjusted()) > 4000:
        raise CommonError("число слишком велико для точной операции")
    return Fraction(x)


def _цел(v, what: str = "показатель") -> int:
    """Целое значение числа (Fraction/Decimal/int); иначе — ошибка."""
    if isinstance(v, decimal.Decimal):
        if v != v.to_integral_value():
            raise CommonError(f"{what} — целое число")
        return int(v)
    if isinstance(v, Fraction):
        if v.denominator != 1:
            raise CommonError(f"{what} — целое число")
        return v.numerator
    return v


def _степень(a, b):
    """Целый показатель, |n| ≤ 10 000; Fraction — точно (до 4 000 цифр результата), иначе Decimal."""
    n = _цел(b, "показатель степени")
    if abs(n) > 10000:
        raise CommonError("показатель степени по модулю не больше 10 000")
    if isinstance(a, decimal.Decimal):
        return _КТХ.power(a, n)
    a = Fraction(a)
    if n < 0 and a == 0:
        raise ZeroDivisionError
    if abs(n) * (_цифр(abs(a.numerator)) + _цифр(a.denominator)) <= 4000:
        return a ** n
    return _КТХ.power(_D(a), n)


def _бин(о: str, a, b):
    if о == "**":
        return _степень(a, b)
    try:
        if о in ("//", "%"):               # Decimal делит // и % с усечением к нулю — считаем точно, как Python
            a, b = _F(a), _F(b)
            return Fraction(a // b) if о == "//" else a % b   # Fraction // даёт int — возвращаем Fraction
        if isinstance(a, decimal.Decimal) or isinstance(b, decimal.Decimal):
            x, y = _D(a), _D(b)
            if о == "+":
                return _КТХ.add(x, y)
            if о == "-":
                return _КТХ.subtract(x, y)
            if о == "*":
                return _КТХ.multiply(x, y)
            return _КТХ.divide(x, y)
        if о == "+":
            return a + b
        if о == "-":
            return a - b
        if о == "*":
            return a * b
        return a / b
    except ZeroDivisionError:
        raise CommonError("деление на ноль")
    except decimal.DecimalException as ex:
        raise CommonError(f"недопустимая операция: {type(ex).__name__}")


def _округлить(x, n: int) -> Fraction:
    """Арифметическое округление до n знаков (0,5 вверх); n < 0 — до десятков, сотен…"""
    x = _F(x)
    s = Fraction(10 ** n) if n >= 0 else Fraction(1, 10 ** -n)
    y = x * s
    q = (2 * abs(y.numerator) + y.denominator) // (2 * y.denominator)   # floor(|y| + 1/2): HALF_UP — от нуля
    return Fraction(-q if y < 0 else q) / s


_ЧИСЛО_К = re.compile(r"\d{1,3}(?:[ \u00a0\u2009]\d{3})+(?:[,.]\d+)?|\d+(?:[,.]\d+)?|[,.]\d+")
_ЧИСЛО_Т = re.compile(r"\d{1,3}(?:[ \u00a0\u2009]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+")
_ИМЯ = re.compile(r"[A-Za-zА-Яа-яЁё_][A-Za-z0-9А-Яа-яЁё_]*")


class _Парсер:
    """Лексер + рекурсивный спуск. Запятая — десятичная, кроме списка аргументов функции."""

    def __init__(self, s: str, переменные: dict):
        self.s, self.i, self.k, self.глуб, self.влож = s, 0, 0, 0, 0
        self.токены: list = []
        self.пер = переменные

    def токен(self):
        while len(self.токены) <= self.k:  # лексем берём ровно столько, сколько попросил разбор
            if len(self.токены) >= 400:
                raise CommonError("слишком длинное выражение (больше 400 токенов)")
            self.токены.append(self._лексема())
        return self.токены[self.k]

    def взять(self):
        т = self.токен()
        self.k += 1
        return т

    def _лексема(self):
        s, i = self.s, self.i
        while i < len(s) and s[i] in " \t\r\n\u00a0":
            i += 1
        self.i = i
        if i >= len(s):
            return ("кон", None)
        c = s[i]
        if c.isdigit() or c in ".,":
            m = (_ЧИСЛО_Т if self.глуб else _ЧИСЛО_К).match(s, i)
            if m:
                self.i = m.end()
                return ("число", _число(m.group(0), "число в выражении"))
        m = _ИМЯ.match(s, i)
        if m:
            self.i = m.end()
            return ("имя", m.group(0))
        if s[i:i + 2] in ("**", "//"):
            self.i = i + 2
            return ("оп", s[i:i + 2])
        if c in "+-*/%(),":
            self.i = i + 1
            return ("оп", c)
        raise CommonError(f"нечитаемый символ «{c}» в позиции {i + 1}")

    def оп(self) -> str:
        т = self.токен()
        return т[1] if т[0] == "оп" else ""

    def разбор(self):
        уз = self.выражение()
        if self.токен()[0] != "кон":
            raise CommonError("лишний текст в конце выражения")
        return уз

    def выражение(self):
        уз = self.терм()
        while self.оп() in ("+", "-"):
            о = self.взять()[1]
            уз = ("бин", о, уз, self.терм())
        return уз

    def терм(self):
        уз = self.унар()
        while self.оп() in ("*", "/", "//", "%"):
            о = self.взять()[1]
            уз = ("бин", о, уз, self.унар())
        return уз

    def унар(self):
        if self.оп() in ("+", "-"):
            о = self.взять()[1]
            return ("унар", о, self.унар())
        return self.степень()

    def степень(self):
        уз = self.атом()
        if self.оп() == "**":              # право-ассоциативно: 2**3**2 = 2**(3**2); 2**-3 — тоже
            self.взять()
            return ("бин", "**", уз, self.унар())
        return уз

    def атом(self):
        вид, зн = self.взять()
        if вид == "число":
            return ("число", зн)
        if вид == "имя":
            if self.оп() != "(":
                if зн not in self.пер:
                    raise CommonError(f"неизвестное имя или функция: {зн}")
                return ("имя", зн)
            if зн not in _АРНОСТЬ:
                raise CommonError(f"неизвестное имя или функция: {зн}")
            self.взять()
            список = _АРНОСТЬ[зн][1] > 1     # у функции с одним аргументом запятая остаётся десятичной: floor(-1,5) = -2
            self.глуб += список
            арг = []
            if self.оп() != ")":
                while True:
                    арг.append(self.выражение())
                    if self.оп() != ",":
                        break
                    self.взять()
            self.глуб -= список
            if self.взять()[1] != ")":
                raise CommonError(f"в {зн}(…) не хватает «)»")
            return ("зов", зн, арг)
        if зн == "(":                       # скобки внутри аргументов: запятая снова десятичная
            self.влож += 1
            if self.влож > 40:
                raise CommonError("больше 40 вложенных скобок")
            внеш = self.глуб
            self.глуб = 0
            уз = self.выражение()
            self.глуб = внеш
            if self.взять()[1] != ")":
                raise CommonError("не хватает закрывающей скобки")
            self.влож -= 1
            return уз
        raise CommonError("ожидалось число, имя или «(»")


def _оценить(уз, п: dict):
    вид = уз[0]
    if вид == "число":
        return уз[1]
    if вид == "имя":
        return п[уз[1]]
    if вид == "унар":
        return -_оценить(уз[2], п) if уз[1] == "-" else _оценить(уз[2], п)
    if вид == "зов":
        return _функция(уз[1], [_оценить(a, п) for a in уз[2]])
    return _бин(уз[1], _оценить(уз[2], п), _оценить(уз[3], п))


# ── calc: функции и вывод ─────────────────────────────────────────────────────────────────────

_АРНОСТЬ = {"sqrt": (1, 1), "pow": (2, 2), "exp": (1, 1), "log": (1, 2), "log10": (1, 1), "floor": (1, 1),
            "ceil": (1, 1), "abs": (1, 1), "round": (1, 2), "min": (1, 100), "max": (1, 100), "sum": (1, 100),
            "avg": (1, 100), "pct": (2, 2), "change": (2, 2), "vat": (1, 2), "vat_add": (1, 2),
            "npv": (2, 120), "irr": (2, 120)}
_СТО = decimal.Decimal(100)
_ДВА = decimal.Decimal(2)


def _ндс(сумма, ставка, сверху: bool):
    """НДС сверху — сумма × ставка / 100; в том числе — сумма × ставка / (100 + ставка)."""
    if isinstance(сумма, decimal.Decimal) or isinstance(ставка, decimal.Decimal):
        x, s = _D(сумма), _D(ставка)
        return _КТХ.divide(_КТХ.multiply(x, s), _СТО if сверху else _КТХ.add(s, _СТО))
    x, s = Fraction(сумма), Fraction(ставка)
    return x * s / (100 if сверху else 100 + s)


def _npv(ставка, потоки):
    """NPV: cf0 — сейчас, cf_i — через i периодов; ставка десятичная (0,1 = 10 %)."""
    if isinstance(ставка, decimal.Decimal) or any(isinstance(c, decimal.Decimal) for c in потоки):
        r, ит = _D(ставка), decimal.Decimal(0)
        for i, c in enumerate(потоки):
            if c:
                ит = _КТХ.add(ит, _КТХ.divide(_D(c), _КТХ.power(_КТХ.add(r, decimal.Decimal(1)), i)))
        return ит
    r, ит = Fraction(ставка), Fraction(0)
    for i, c in enumerate(потоки):
        if c:
            ит += Fraction(c) / (1 + r) ** i
    return ит


def _irr(потоки) -> decimal.Decimal:
    """IRR биссекцией на (−1; hi): hi растёт до смены знака NPV; результат — проценты годовых."""
    cf = [_D(c) for c in потоки]
    if not (any(c < 0 for c in cf) and any(c > 0 for c in cf)):
        raise CommonError("irr: нужны и отрицательные, и положительные потоки")

    def f(r):
        acc = cf[0]
        for i, c in enumerate(cf[1:], 1):
            if c:
                acc = _КТХ.add(acc, _КТХ.divide(c, _КТХ.power(_КТХ.add(decimal.Decimal(1), r), i)))
        return acc

    lo, hi = decimal.Decimal("-0.999999"), decimal.Decimal(1)
    flo, fhi = f(lo), f(hi)
    for _ in range(60):
        if flo == 0:
            return _КТХ.multiply(lo, _СТО)
        if fhi == 0:
            return _КТХ.multiply(hi, _СТО)
        if (flo < 0) != (fhi < 0):
            break
        hi, fhi = _КТХ.multiply(hi, _ДВА), None
        fhi = f(hi)
    else:
        raise CommonError("irr: корень не найден — проверьте знаки потоков")
    mid = lo
    for _ in range(200):
        mid = _КТХ.divide(_КТХ.add(lo, hi), _ДВА)
        fm = f(mid)
        if fm == 0 or _КТХ.subtract(hi, lo) < decimal.Decimal("1e-20"):
            break
        if (fm < 0) == (flo < 0):
            lo, flo = mid, fm
        else:
            hi, fhi = mid, fm
    return _КТХ.multiply(mid, _СТО)


def _функция(имя: str, а: list):
    lo, hi = _АРНОСТЬ[имя]
    if not lo <= len(а) <= hi:
        raise CommonError(f"{имя}: нужно {lo}" + (f"–{hi}" if hi != lo else "") + f" аргументов, получено {len(а)}")
    try:
        x = а[0]
        if имя == "sqrt":
            if isinstance(x, decimal.Decimal):
                return _КТХ.sqrt(x)
            if x < 0:
                raise CommonError("sqrt от отрицательного числа")
            к, з = math.isqrt(x.numerator), math.isqrt(x.denominator)   # полный квадрат — точно
            return Fraction(к, з) if к * к == x.numerator and з * з == x.denominator else _КТХ.sqrt(_D(x))
        if имя in ("floor", "ceil"):
            if isinstance(x, decimal.Decimal):
                return Fraction(int(x.to_integral_value(rounding=decimal.ROUND_FLOOR if имя == "floor"
                                                         else decimal.ROUND_CEILING)))
            return Fraction(math.floor(x) if имя == "floor" else math.ceil(x))
        if имя == "round":
            n = 0 if len(а) == 1 else _цел(а[1], "знаки округления")
            if not -15 <= n <= 15:
                raise CommonError("знаки округления — от −15 до 15")
            return _округлить(x, n)
        if имя == "npv":
            return _npv(x, а[1:])
        if имя == "irr":
            return _irr(а)
        if имя in ("vat", "vat_add"):
            return _ндс(x, 20 if len(а) == 1 else а[1], имя == "vat_add")
        if имя in ("min", "max"):
            return min(а) if имя == "min" else max(а)   # Fraction и Decimal сравниваются точно
        if имя in ("sum", "avg"):
            for y in а[1:]:
                x = _бин("+", x, y)
            return x if имя == "sum" else _бин("/", x, Fraction(len(а)))
        if имя == "abs":
            return abs(x)
        if имя == "exp":
            return _КТХ.exp(_D(x))
        if имя == "log10":
            return _КТХ.log10(_D(x))
        if имя == "log":
            return _КТХ.ln(_D(x)) if len(а) == 1 else _КТХ.divide(_КТХ.ln(_D(x)), _КТХ.ln(_D(а[1])))
        if имя == "pow":
            return _степень(x, а[1])
        y = а[1]
        if имя == "pct":                    # доля a в b, %
            return _бин("*", _бин("/", x, y), Fraction(100))
        return _бин("*", _бин("/", _бин("-", y, x), x), Fraction(100))   # change: прирост, %
    except ZeroDivisionError:
        raise CommonError("деление на ноль")
    except decimal.DecimalException as ex:
        raise CommonError(f"недопустимая операция: {type(ex).__name__}")


_СИМВОЛ = {"RUB": " ₽", "USD": " $", "EUR": " €", "CNY": " ¥", "GBP": " £", "JPY": " ¥"}
_ДОЛИ = "десятых сотых тысячных десятитысячных стотысячных миллионных".split()


def _переменные(v) -> dict:
    п = _obj(v, "переменные")
    for k in п:
        if not _ИМЯ.fullmatch(str(k)) or k in _АРНОСТЬ:
            raise CommonError(f"имя переменной «{_clean(k, 30)}» — буквы, цифры и _, без точек; не имя функции")
    return {str(k): _число(x, f"переменная {k}") for k, x in п.items()}


def _прописью(x, валюта: str) -> str:
    """Сумма прописью: рубли/копейки; иначе — число прописью («… целых, пять сотых»)."""
    if isinstance(x, decimal.Decimal) and abs(x.adjusted()) > 15:
        return _fmt(x)
    х = _округлить(_F(x), 6)
    if валюта == "RUB":
        руб, коп = divmod(abs(_округлить(х, 2)), 1)
        return (("минус " if х < 0 and (руб or коп) else "")
                + f"{_целое_текстом(int(руб), lambda n: _форма(n, _РУБ)).capitalize()} "
                f"{int(коп * 100):02d} {_форма(int(коп * 100), _КОП)}")
    цел, дроб = divmod(abs(х), 1)
    дробь = _с_точностью(дроб, 6).partition(",")[2].rstrip("0") if дроб else ""
    ед = (lambda n: "целая" if n == 1 else "целых") if дробь or not цел else None
    текст = _целое_текстом(int(цел), ед, ж=True)
    if дробь:
        текст += f", {_целое_текстом(int(дробь), ж=True)} {_ДОЛИ[len(дробь) - 1]}"
    текст = текст.replace("  ", " ").capitalize()
    return "минус " + текст if х < 0 and (цел or дробь) else текст


def _calc_справка() -> str:
    return ("calc: выражение с + - * / // % **, скобками и функциями sqrt pow exp log log10 floor ceil abs round "
            "min max sum avg pct(a,b) change(old,new) vat(сумма,ставка=20) vat_add(сумма,ставка=20) "
            "npv(ставка,cf0,cf1,…) irr(cf0,cf1,…); числа «1 234,56»; внутри скобок функции запятая разделяет "
            "аргументы — дробь пишите через точку; переменные: {имя: число}; округлить: n; валюта: RUB|USD|EUR|CNY; "
            "прописью: true")


def _calc(args: dict) -> str:
    s = _arg(args, "выражение", "expr", "expression")
    if s is None or str(s).strip() == "":
        return _calc_справка()
    if len(str(s)) > 600:
        raise CommonError("выражение — не длиннее 600 знаков")
    п = _переменные(_arg(args, "переменные", "vars"))
    уз = _Парсер(str(s), п).разбор()
    знач = _оценить(уз, п)
    n = _arg(args, "округлить", "round")
    n = None if n is None or n == "" else _int(n, "округлить")
    if n is not None and not 0 <= n <= 15:
        raise CommonError("округлить — от 0 до 15")
    вал = str(_arg(args, "валюта", "currency", default="") or "").strip().upper()
    сим = _СИМВОЛ.get(вал, f" {вал}" if вал else "")
    сл = _bool(_arg(args, "прописью", "words", default=False))
    им = уз[1] if уз[0] == "зов" else ""
    строки = None
    if им in ("vat", "vat_add"):
        а = [_оценить(a, п) for a in уз[2]]
        ставка = _fmt(а[1]) if len(а) > 1 else "20"
        if им == "vat":
            строки = [f"НДС в том числе ({ставка} %): {_fmt(знач, n) + сим}",
                      f"без НДС: {_fmt(_бин('-', а[0], знач), n) + сим}", f"всего: {_fmt(а[0], n) + сим}"]
        else:
            строки = [f"НДС сверху ({ставка} %): {_fmt(знач, n) + сим}",
                      f"всего с НДС: {_fmt(_бин('+', а[0], знач), n) + сим}"]
        знач = а[0] if им == "vat" else _бин("+", а[0], знач)
    if им == "irr":
        текст = _fmt(знач, n) + " % годовых"
    elif им in ("pct", "change"):
        текст = ("+" if им == "change" and знач > 0 else "") + _fmt(знач, n) + " %"
    else:
        текст = строки or (_fmt(знач, n) + сим)
    if сл and им not in ("irr", "pct", "change"):
        текст = (текст if isinstance(текст, list) else [текст]) + [f"прописью: {_прописью(знач, вал)}"]
    return "\n".join(текст) if isinstance(текст, list) else текст


# ── dates: даты и сроки ───────────────────────────────────────────────────────────────────────

_ПРАЗДНИКИ = {(1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (1, 6), (1, 7), (1, 8), (2, 23), (3, 8), (5, 1), (5, 9),
              (6, 12), (11, 4)}          # производственный календарь РФ, без переносов
_МЕС_РП = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
_ДНИ = "понедельник вторник среда четверг пятница суббота воскресенье".split()
_ПЕРЕНОСЫ = "переносы по постановлению правительства не учтены — передайте списком"
_ЗОНЫ = {"мск": "Europe/Moscow", "msk": "Europe/Moscow", "москва": "Europe/Moscow", "moscow": "Europe/Moscow",
         "utc": "UTC", "гринвич": "UTC", "gmt": "UTC"}


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _дата(v, what: str = "дата") -> dt.date:
    """«ГГГГ-ММ-ДД» или «ДД.ММ.ГГГГ» (дата-время — берём дату); иначе — ошибка с примером."""
    s = str(v if v is not None else "").strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ].*)?", s)
    дмг = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})(?:[T ].*)?", s)
    if not m and not дмг:
        raise CommonError(f"{what} — ГГГГ-ММ-ДД или ДД.ММ.ГГГГ, например 2026-12-19 или 19.12.2026")
    г, мс, д = (map(int, m.groups()) if m else (int(дмг.group(3)), int(дмг.group(2)), int(дмг.group(1))))
    try:
        return dt.date(г, мс, д)
    except ValueError:
        raise CommonError(f"{what} — несуществующая дата «{s}»; например 2026-12-19")


def _зона(v) -> ZoneInfo:
    key = str(v or "Europe/Moscow").strip()
    if "/" not in key:
        key = _ЗОНЫ.get(key.lower(), key)
    try:
        return ZoneInfo(key)
    except Exception:  # noqa: BLE001 — ZoneInfoNotFoundError, ValueError; на Windows без tzdata — FileNotFoundError
        raise CommonError(f"зона «{_clean(v, 40)}» не найдена: имя IANA, например Europe/Moscow или Asia/Tashkent")


def _доб_месяцы(d: dt.date, n: int) -> dt.date:
    """d + n месяцев; день 31 в коротком месяце — последний день месяца."""
    г, м0 = divmod(d.month - 1 + n, 12)
    м = м0 + 1
    последний = (dt.date(г + d.year + (м == 12), м % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(d.year + г, м, min(d.day, последний))


def _календарь(args: dict):
    """(идти по рабочим, рабочие_выходные, праздники): праздники и рабочие — списки ISO-дат;
    «рабочие» — флаг (true) или сразу список рабочих выходных."""
    вых = {_дата(v, "праздники") for v in _список(_arg(args, "праздники", "holidays"), "праздники")}
    раб = {_дата(v, "рабочие") for v in _список(_arg(args, "workdays_extra"), "рабочие")}
    флаг = _arg(args, "рабочие", "workdays")
    по_рабочим = False
    if isinstance(флаг, (list, tuple)):
        раб |= {_дата(v, "рабочие") for v in флаг}
        по_рабочим = True
    elif флаг is not None:
        по_рабочим = _bool(флаг)
    return по_рабочим, раб, вых


def _рабочий(d: dt.date, раб: set, вых: set) -> bool:
    if d in раб:
        return True
    return d.weekday() < 5 and (d.month, d.day) not in _ПРАЗДНИКИ and d not in вых


def _дн(d: dt.date) -> str:
    return f"{d.isoformat()} ({_ДНИ[d.weekday()]})"


def _dates(args: dict) -> str:
    op = str(_arg(args, "операция", "op", default="сейчас")).strip().lower()
    по_рабочим, раб, вых = _календарь(args)
    if op in ("сейчас", "now"):
        сейчас = _utc_now()
        строки = []
        for з in _список(_arg(args, "зона", "tz"), "зона") or ["Europe/Moscow"]:
            м = сейчас.astimezone(_зона(з))
            строки.append(f"{з}: {м.strftime('%Y-%m-%d %H:%M:%S%z')} | {м.day} {_МЕС_РП[м.month - 1]} {м.year}, "
                          f"{_ДНИ[м.weekday()]} | unixtime {int(сейчас.timestamp())}")
        return "\n".join(строки) + "\n" + _ПЕРЕНОСЫ
    if op in ("сдвиг", "shift"):
        d = _дата(_arg(args, "дата", "date"))
        дней = _int(_arg(args, "дней", "days"), "дней")
        if abs(дней) > 100000:
            raise CommonError("дней — не больше 100 000 по модулю")
        р, ш = d, 1 if дней > 0 else -1
        while по_рабочим and дней:
            р += dt.timedelta(days=ш)
            if _рабочий(р, раб, вых):
                дней -= ш
        if not по_рабочим:
            р = d + dt.timedelta(days=дней)
        исх = _int(_arg(args, "дней", "days"), "дней")
        вид = _форма(abs(исх), ("рабочий день", "рабочих дня", "рабочих дней") if по_рабочим else ("день", "дня", "дней"))
        return f"{_дн(d)} + {исх} {вид} = {_дн(р)}\n" + _ПЕРЕНОСЫ
    if op in ("разница", "diff"):
        a, b = _дата(_arg(args, "с", "from"), "с"), _дата(_arg(args, "по", "to"), "по")
        if a > b:
            a, b = b, a
        дней = (b - a).days + 1
        нед, ост = divmod(дней, 7)
        конец = b + dt.timedelta(days=1)
        м = 0
        while _доб_месяцы(a, м + 1) <= конец:
            м += 1
        р = sum(1 for i in range(дней) if _рабочий(a + dt.timedelta(days=i), раб, вых))
        дм = (конец - _доб_месяцы(a, м)).days
        д_р = ("день", "дня", "дней")
        return (f"{a.isoformat()} → {b.isoformat()} включительно: {дней} {_форма(дней, д_р)} ({нед} {_форма(нед, ('неделя', 'недели', 'недель'))}"
                f" и {ост} {_форма(ост, д_р)}); {м} {_форма(м, ('месяц', 'месяца', 'месяцев'))} и {дм} {_форма(дм, д_р)};"
                f" рабочих {р}, выходных {дней - р}\n" + _ПЕРЕНОСЫ)
    if op in ("конец_периода", "eom"):
        d = _дата(_arg(args, "дата", "date"))
        ключ = str(_arg(args, "период", "period", default="month")).strip().lower()
        п = {"месяц": "month", "квартал": "quarter", "год": "year"}.get(ключ, ключ)
        if п not in ("month", "quarter", "year"):
            raise CommonError("период — month, quarter или year (месяц, квартал, год)")
        первый = d.replace(day=1, month=1 if п == "year" else (d.month - 1) // 3 * 3 + 1 if п == "quarter" else d.month)
        последний = d.replace(month=12, day=31) if п == "year" else _доб_месяцы(первый, 3 if п == "quarter" else 1) - dt.timedelta(days=1)
        наз = {"month": "месяц", "quarter": "квартал", "year": "год"}[п]
        return f"{наз} для {_дн(d)}: первый {_дн(первый)}, последний {_дн(последний)}\n" + _ПЕРЕНОСЫ
    if op in ("возраст", "age"):
        д = _дата(_arg(args, "дата", "др", "date", "birth"), "дата рождения")
        сейчас = _utc_now().astimezone(_зона(_arg(args, "зона", "tz"))).date()
        if д > сейчас:
            raise CommonError("дата рождения в будущем")
        вс = (сейчас.year - д.year) * 12 + сейчас.month - д.month - (сейчас.day < д.day)
        лет, мес = divmod(вс, 12)
        дн_м = (сейчас - _доб_месяцы(д, вс)).days
        return (f"{д.isoformat()} → {сейчас.isoformat()}: {лет} {_форма(лет, ('год', 'года', 'лет'))}, "
                f"{мес} {_форма(мес, ('месяц', 'месяца', 'месяцев'))}, {дн_м} {_форма(дн_м, ('день', 'дня', 'дней'))}\n"
                + _ПЕРЕНОСЫ)
    if op in ("рабочий", "is_workday", "workday"):
        d = _дата(_arg(args, "дата", "date"))
        if _рабочий(d, раб, вых):
            return f"{_дн(d)} — рабочий день" + (" (по списку «рабочие»)" if d in раб else "") + "\n" + _ПЕРЕНОСЫ
        почему = "праздник" if (d.month, d.day) in _ПРАЗДНИКИ or d in вых else "выходной"
        return f"{_дн(d)} — {почему}\n" + _ПЕРЕНОСЫ
    raise CommonError("операция — сейчас, сдвиг, разница, конец_периода, возраст или рабочий "
                      "(now, shift, diff, eom, age, is_workday)")


# ── convert: единицы, валюта, транслит ────────────────────────────────────────────────────────

_МПГ = Fraction(100000) / Fraction("1609.344") * Fraction("3.785411784")   # л/100 км ↔ миль на галлон (США)
_ЕД = {
    "длина": ({"mm": Fraction(1, 1000), "cm": Fraction(1, 100), "m": Fraction(1), "km": Fraction(1000),
               "mi": Fraction("1609.344"), "ft": Fraction("0.3048"), "in": Fraction("0.0254"), "yd": Fraction("0.9144")}, "м"),
    "масса": ({"mg": Fraction(1, 10 ** 6), "g": Fraction(1, 1000), "kg": Fraction(1), "t": Fraction(1000),
               "lb": Fraction("0.45359237"), "oz": Fraction("0.028349523125")}, "кг"),
    "площадь": ({"m2": Fraction(1), "km2": Fraction(10 ** 6), "ha": Fraction(10000), "acre": Fraction("4046.8564224"),
                 "ft2": Fraction("0.09290304")}, "м²"),
    "объём": ({"l": Fraction(1), "ml": Fraction(1, 1000), "m3": Fraction(1000), "gal": Fraction("3.785411784"),
                "pt": Fraction("0.473176473")}, "л"),
    "данные": ({"b": Fraction(1), "kb": Fraction(1000), "mb": Fraction(10 ** 6), "gb": Fraction(10 ** 9),
                 "tb": Fraction(10 ** 12), "kib": Fraction(1024), "mib": Fraction(1024 ** 2),
                 "gib": Fraction(1024 ** 3), "tib": Fraction(1024 ** 4)}, "байт"),
    "скорость": ({"kmh": Fraction(1000, 3600), "mph": Fraction("1609.344") / 3600, "ms": Fraction(1),
                  "kn": Fraction(1852, 3600)}, "м/с"),
    "время": ({"s": Fraction(1), "min": Fraction(60), "h": Fraction(3600), "d": Fraction(86400), "wk": Fraction(604800)},
              "с"),
    "топливо": ({"l100km": Fraction(1), "mpg": Fraction(1)}, "л/100 км"),
}
_АЛИАС = {"км": "km", "м": "m", "см": "cm", "мм": "mm", "миля": "mi", "фут": "ft", "дюйм": "in", "ярд": "yd",
          "кг": "kg", "г": "g", "мг": "mg", "т": "t", "фунт": "lb", "унция": "oz", "л": "l", "мл": "ml",
          "км2": "km2", "га": "ha", "м3": "m3", "сек": "s", "мин": "min", "ч": "h", "д": "d", "нед": "wk"}
_ТЕМП = {"c": "c", "f": "f", "k": "k", "ц": "c", "ф": "f", "к": "k"}
_ИЗО = re.compile(r"[A-Z]{3}")


def _единица(u: str):
    """Имя единицы → (ключ, семейство, таблица, база) или None."""
    v = _АЛИАС.get(u.lower(), u.lower())
    if v in _ТЕМП:
        return v, "температура", {}, ""
    for сем, (таб, база) in _ЕД.items():
        if v in таб:
            return v, сем, таб, база
    return None


def _единицы_текст() -> str:
    return "; ".join(f"{сем}: {' '.join(таб)}" for сем, (таб, _) in _ЕД.items()) + "; температура: c f k"


def _конверт(х: Fraction, а, б) -> tuple:
    """(результат, коэффициент или None, пояснение) — обе единицы найдены."""
    if а[1] == "температура" or б[1] == "температура":
        if а[1] != б[1]:
            raise CommonError(f"«{а[0]}» (температура) и «{б[0]}» ({б[1]}) — разные семейства")
        к = {"c": х + Fraction(27315, 100), "f": (х - 32) * Fraction(5, 9) + Fraction(27315, 100), "k": х}[а[0]]
        if б[0] == "c":
            return к - Fraction(27315, 100), None, "пересчёт через кельвины"
        if б[0] == "f":
            return (к - Fraction(27315, 100)) * Fraction(9, 5) + 32, None, "пересчёт через кельвины"
        return к, None, "пересчёт через кельвины"
    if а[1] != б[1]:
        raise CommonError(f"«{а[0]}» ({а[1]}) и «{б[0]}» ({б[1]}) — разные семейства")
    if а[1] == "топливо":
        if а[0] == б[0]:
            return х, Fraction(1), ""
        if х <= 0:
            raise CommonError("расход — положительное число")
        return _МПГ / х, None, f"обратно пропорционально: {_fmt(_МПГ, 4)} / величина"
    к = а[2][а[0]] / б[2][б[0]]
    return х * к, к, ""


_ПОЛЯ_КУРСА = ("LAST", "CURRENTRATE", "MARKETRATE", "WAPRICE", "rate", "price", "value", "last", "close", "open")


def _ребро(rec: dict):
    """Запись ref_fx_rate → (валюта, валюта, курс «1 единица первой = курс вторых», дата, id, fetched_at) или None.
    ЦБ: charcode/nominal/rate/base; er-api: base/charcode/rate; МОЕХ: base/quote + поле курса."""
    р = rec.get("rate")
    if rec.get("charcode") and rec.get("base") and isinstance(р, (int, float)) and not isinstance(р, bool):
        а, б, к = str(rec["charcode"]).upper(), str(rec["base"]).upper(), Fraction(str(р)) / Fraction(str(rec.get("nominal") or 1))
    elif rec.get("base") and rec.get("quote"):
        v = next((rec[f] for f in _ПОЛЯ_КУРСА if isinstance(rec.get(f), (int, float))), None)
        if v is None:
            return None
        а, б, к = str(rec["base"]).upper(), str(rec["quote"]).upper(), Fraction(str(v))
    else:
        return None
    т = float((rec.get("provenance") or {}).get("fetched_at") or 0)
    дата = rec.get("date") or rec.get("TRADEDATE") or (dt.datetime.fromtimestamp(т, dt.timezone.utc).date().isoformat() if т else "")
    return а, б, к, str(дата), str(rec.get("id") or ""), т


def _курс(a: str, b: str, зв: list) -> Fraction:
    """Курс a→b по свежим записям Data Plane (без include_stale): прямое ребро, иначе путь из двух; самый свежий."""
    if a == b:
        return Fraction(1)
    рёбра: dict = {}
    for rec in dr.query("ref_fx_rate", limit=1000):
        р = _ребро(rec)
        if р and р[2] > 0:
            и, в, к, дата, ид, т = р
            for ключ, курс in (((и, в), к), ((в, и), 1 / к)):
                if ключ not in рёбра or т >= рёбра[ключ][3]:
                    рёбра[ключ] = (курс, дата, ид, т)
    if (a, b) in рёбра:
        зв.append(рёбра[(a, b)])
        return рёбра[(a, b)][0]
    лучший = None
    for (и, м), р1 in рёбра.items():
        р2 = рёбра.get((м, b))
        if и == a and м not in (a, b) and р2 and (лучший is None or min(р1[3], р2[3]) > min(лучший[0][3], лучший[1][3])):
            лучший = (р1, р2)
    if лучший is None:
        raise CommonError(f"нет свежего курса {a}→{b}: вызовите open_data с источником cbr_rates или fx_rates")
    зв.extend(лучший)
    return лучший[0][0] * лучший[1][0]


def _валюта(х: Fraction, a: str, b: str) -> str:
    зв: list = []
    к = _курс(a, b, зв)
    сум = _округлить(х * к, 4 if abs(х * к) >= 1 else 6)
    if not зв:
        return f"{_fmt(х)} {a} = {_fmt(х)} {b} (одна валюта)"
    return (f"{_fmt(х)} {a} = {_fmt(сум)} {b}\n"
            f"курс: 1 {a} = {_fmt(_округлить(к, 6))} {b} (1 {b} = {_fmt(_округлить(1 / к, 4))} {a})\n"
            f"дата: {', '.join(sorted({з[1] for з in зв if з[1]})) or '—'}\n"
            f"записи: {', '.join(dict.fromkeys(з[2] for з in зв if з[2])) or '—'}")


_ТРАНСЛИТ = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i",
             "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
             "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "ie", "ы": "y",
             "ь": "", "э": "e", "ю": "iu", "я": "ia"}
_ГЛАСНЫЕ = set("аеёиоуыэюя")
_ПРАВИЛА = ("правила: таблица приказа ФМС 2010 / ICAO Doc 9303 — ж zh, х kh, ц ts, ч ch, ш sh, щ shch, ё и э e, й i, "
            "ъ ie, ы y, ь опускается, ю iu, я ia; е в начале слова и после гласной — ye; url — строчные латиницей "
            "через дефис")


def _транслит(s: str, url: bool) -> str:
    out = []
    for i, ch in enumerate(s):
        prev = s[i - 1] if i else ""
        low = ch.lower()
        if low == "е" and (not prev.isalpha() or prev.lower() in _ГЛАСНЫЕ):
            out.append("ye")
        elif low in _ТРАНСЛИТ:
            out.append(_ТРАНСЛИТ[low])
        elif url and ch.isascii() and ch.isalnum():
            out.append(low)
        elif url and not ch.isalnum():
            out.append("-")
        else:
            out.append(low if url else ch)
    res = "".join(out)
    return re.sub("-+", "-", res).strip("-") if url else res.upper()


def _convert(args: dict) -> str:
    if _arg(args, "текст", "text") is not None:
        текст = str(_arg(args, "текст", "text"))
        режим = str(_arg(args, "режим", "mode", default="паспорт")).strip().lower()
        if len(текст) > 2000:
            raise CommonError("текст — не длиннее 2 000 знаков")
        if режим not in ("паспорт", "passport", "icao", "url"):
            raise CommonError("режим — паспорт, icao или url")
        return f"транслит ({режим}): {_транслит(текст, режим == 'url')}\n" + _ПРАВИЛА
    х = _число(_arg(args, "величина", "value"), "величина")
    из, в = str(_arg(args, "из", "from") or "").strip(), str(_arg(args, "в", "to") or "").strip()
    if not из or not в:
        raise CommonError("нужны «из» и «в»: единица (km, kg…) или код валюты из трёх букв (RUB, USD)")
    а, б = _единица(из), _единица(в)
    if а and б:
        рез, к, пояс = _конверт(х, а, б)
        рез = _fmt(_округлить(рез, 6))                      # 6 знаков, без хвостовых нулей
        скобки = f"коэффициент {_fmt(_округлить(к, 9))}" if к is not None else пояс
        return f"{_fmt(х)} {а[0]} = {рез} {б[0]}" + (f" ({скобки})" if скобки else "")
    if _ИЗО.fullmatch(из.upper()) and _ИЗО.fullmatch(в.upper()):
        return _валюта(х, из.upper(), в.upper())
    raise CommonError(f"единица «{в if а else из}» неизвестна или из другого семейства; поддерживаются: "
                      f"{_единицы_текст()}; валюта — коды ISO из трёх букв (курс из Data Plane)")


# ── validate: реквизиты, контакты, маски, хэши ─────────────────────────────────────────────────

_IBAN_ДЛИНА = {"RU": 33, "BY": 28, "KZ": 20, "DE": 22, "GB": 22, "FR": 27, "NL": 18, "AT": 20, "BE": 16, "BG": 22,
               "CZ": 24, "DK": 18, "EE": 20, "FI": 18, "GR": 27, "HU": 28, "IE": 22, "IT": 27, "LV": 21, "LT": 20,
               "LU": 20, "MT": 31, "PL": 28, "PT": 25, "RO": 24, "SK": 24, "SI": 19, "ES": 24, "SE": 24, "CH": 21,
               "UA": 29, "TR": 26, "NO": 15, "CY": 28, "HR": 21, "MD": 24, "GE": 22, "AZ": 28, "AM": 28, "UZ": 20,
               "IL": 23, "AE": 23, "SA": 24, "QA": 29, "CN": 62, "AD": 24, "AL": 28, "BA": 20, "BH": 22, "BR": 29,
               "CR": 22, "DO": 28, "EG": 29, "FK": 18, "FO": 18, "GI": 23, "GL": 18, "GT": 28, "IS": 26, "JO": 30,
               "KW": 30, "LB": 28, "LC": 32, "LI": 21, "LY": 25, "MC": 27, "ME": 22, "MK": 19, "MN": 20, "MR": 27,
               "MU": 30, "NI": 28, "OM": 23, "PK": 24, "PS": 29, "RS": 22, "SC": 31, "SD": 18, "SM": 27, "SO": 23,
               "ST": 25, "SV": 28, "TL": 23, "TN": 24, "VA": 22, "VG": 24, "XK": 20}
_ВИДЫ = {"инн": "инн", "inn": "инн", "кпп": "кпп", "kpp": "кпп", "огрн": "огрн", "ogrn": "огрн", "огрнип": "огрнип",
         "ogrnip": "огрнип", "снилс": "снилс", "snils": "снилс", "iban": "iban", "бик": "бик", "bik": "бик",
         "email": "email", "почта": "email", "e-mail": "email", "телефон": "телефон", "phone": "телефон",
         "карта": "карта", "card": "карта"}


def _кц10(s: str, веса) -> int:
    """Контрольная цифра «модуль 11, модуль 10» (ИНН, ОГРН)."""
    return sum(int(c) * w for c, w in zip(s, веса)) % 11 % 10


_ЦИФРЫ = re.compile(r"\d+")
_БУКВЫ_ЦИФРЫ = re.compile(r"[A-Za-z0-9]+")


def _инн(s: str):
    if len(s) not in (10, 12) or not s.isdigit():
        return False, s, "нужно 10 (юрлицо) или 12 (ИП) цифр"
    if len(s) == 10:
        ок = _кц10(s, (2, 4, 10, 3, 5, 9, 4, 6, 8)) == int(s[9])
        return ок, s, "юрлицо" if ок else "контрольная цифра не сходится"
    ок = (_кц10(s[:10], (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)), _кц10(s, (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8))) == (int(s[10]), int(s[11]))
    return ок, s, "ИП" if ок else "контрольные цифры не сходятся"


def _огрн(s: str, ип: bool):
    n = 15 if ип else 13
    if len(s) != n or not s.isdigit():
        return False, s, f"нужно {n} цифр"
    к = int(s[:-1]) % (13 if ип else 11) % 10
    год = int(s[1:3])
    пояс = f"год регистрации 20{год:02d}"
    if к != int(s[-1]):
        return False, s, f"контрольная цифра {к} ≠ {s[-1]}; {пояс}"
    if not 2 <= год <= _utc_now().year - 2000:
        return False, s, f"год регистрации вне диапазона; {пояс}"
    return True, s, пояс


def _снилс(v: str):
    s = "".join(_ЦИФРЫ.findall(v))
    if len(s) != 11 or not s.isdigit():
        return False, s, "нужно 11 цифр"
    сум = sum(int(c) * w for c, w in zip(s[:9], range(9, 0, -1)))
    к = "00" if сум in (100, 101) else f"{сум % 101:02d}"
    return к == s[9:], s, "контроль верен" if к == s[9:] else f"контроль {к} ≠ {s[9:]}"


def _iban(v: str):
    s = "".join(_БУКВЫ_ЦИФРЫ.findall(v)).upper()
    страна = s[:2]
    нужно = _IBAN_ДЛИНА.get(страна)
    if len(s) < 15 or not s[:2].isalpha() or not s[2:4].isdigit():
        return False, s, "формат: две буквы страны, 2 контрольные цифры, BBAN"
    if нужно and len(s) != нужно:
        return False, s, f"длина IBAN {страна} — {нужно} знаков, получено {len(s)}"
    хвост = "".join(str(int(c, 36)) for c in s[4:] + s[:4])
    ок = int(хвост) % 97 == 1
    return ок, s, (f"{страна}, mod-97 верен" + ("" if нужно else " (длина по стране неизвестна — только mod-97)")) if ок \
        else "модуль 97 не сходится"


def _бик(s: str):
    if len(s) != 9 or not s.isdigit():
        return False, s, "нужно 9 цифр"
    if s[:2] != "04":
        return False, s, "БИК начинается с 04"
    return True, s, f"код территории {s[2:4]}, условный номер {s[6:]}"


def _email(v: str):
    s = v.strip().lower()
    ок = bool(re.fullmatch(r"[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}", s))
    return ок, s, "" if ок else "формат: имя@домен.зона"


def _телефон(v: str):
    s = re.sub(r"[^\d+]", "", v)
    if s.startswith("+"):
        if 7 <= len(s) - 1 <= 15:
            return True, s, "E.164"
        return False, s, "после «+» 7–15 цифр"
    if len(s) == 11 and s[0] in "78":
        return True, "+7" + s[1:], "Россия, E.164"
    if len(s) == 10:
        return True, "+7" + s, "Россия, E.164 (без кода страны)"
    return False, s, "РФ: +7 или 8 и 10 цифр; иностранный — только E.164 (+…)"


def _карта(v: str):
    s = "".join(_ЦИФРЫ.findall(v))
    if not 13 <= len(s) <= 19:
        return False, s, "нужно 13–19 цифр"
    лит = 0
    for i, c in enumerate(reversed(s)):
        д = int(c) * (2 if i % 2 else 1)
        лит += д // 10 + д % 10
    ок = лит % 10 == 0
    бренд = "Visa" if s[0] == "4" else "MIR" if s[:4] in ("2200", "2201", "2202", "2203", "2204") \
        else "American Express" if s[:2] in ("34", "37") else "Maestro" if s[:4] in ("5018", "5020", "5038", "5893", "6304", "6390", "6759") \
        else "Mastercard" if s[0] == "5" or "2221" <= s[:4] <= "2720" else ""   # МИР/maestro раньше Mastercard: первые цифры совпадают
    return ок, s, (f"Лун верен{', ' + бренд if бренд else ''}" if ок else "Лун не сходится")


def _маска(тип: str, v: str) -> str:
    if тип == "фио":
        ч = [x for x in re.split(r"\s+", v.strip()) if x]
        if len(ч) < 2 or not all(x.isalpha() for x in ч):
            raise CommonError("фио — не распознано: нужны хотя бы фамилия и имя")
        return ч[0] + " " + "".join(x[0].upper() + "." for x in ч[1:])
    if тип == "телефон":
        ок, но, _ = _телефон(v)
        if not ок:
            raise CommonError("телефон — не распознан")
        if len(но) == 12 and но.startswith("+7") and но[2] == "9":               # сотовый: +7 9••• •••-67-89 (видны 4 последних)
            return f"+7 {но[2]}••• •••-{но[8:10]}-{но[10:]}"
        return но[:2] + "•" * (len(но) - 4) + " " + но[-2:]
    if тип == "карта":
        s = "".join(_ЦИФРЫ.findall(v))
        if not 13 <= len(s) <= 19:
            raise CommonError("карта — не распознана: нужно 13–19 цифр")
        ц = "•" * (len(s) - 4) + s[-4:]
        return " ".join(ц[i:i + 4] for i in range(0, len(ц), 4))
    if тип == "email":
        ок, но, _ = _email(v)
        if not ок:
            raise CommonError("email — не распознан")
        лок, _, дом = но.partition("@")
        return лок[0] + "•" * max(2, len(лок) - 1) + "@" + дом
    if тип in ("инн", "снилс"):
        s = "".join(_ЦИФРЫ.findall(v))
        if len(s) not in ((10, 12) if тип == "инн" else (11,)):
            raise CommonError(f"{тип} — не распознан: {'10 или 12' if тип == 'инн' else '11'} цифр")
        return s[0] + "•" * (len(s) - 2) + s[-1] if тип == "инн" else f"•••-•••-••• {s[9:]}"
    raise CommonError("тип маски — фио, телефон, карта, email, инн или снилс")


def _validate(args: dict) -> str:
    вид = str(_arg(args, "тип", "kind", default="") or "").strip().lower()
    if _arg(args, "маска", "mask") is not None:
        return "маска: " + _маска(_ВИДЫ.get(вид, вид), str(_arg(args, "маска", "mask")))    # kind="phone" — те же псевдонимы, что в проверке
    if _arg(args, "хэш", "hash") is not None:
        алг = str(_arg(args, "алгоритм", "algo", "algorithm", default="sha256")).strip().lower().replace("-", "")
        if алг not in ("md5", "sha1", "sha256", "sha512"):
            raise CommonError("алгоритм — md5, sha1, sha256 или sha512")
        return f"{алг}: {hashlib.new(алг, str(_arg(args, 'хэш', 'hash')).encode('utf-8')).hexdigest()}"
    if _arg(args, "uuid") is not None or вид in ("uuid", "уид"):
        n = _int(_arg(args, "количество", "count", default=1), "количество")
        if not 1 <= n <= 10:
            raise CommonError("количество — от 1 до 10")
        return "\n".join(str(uuid.uuid4()) for _ in range(n))
    вид = _ВИДЫ.get(вид)
    if not вид:
        raise CommonError("тип — инн, кпп, огрн, огрнип, снилс, iban, бик, email, телефон, карта, uuid; "
                          "или маска/хэш")
    значение = _arg(args, "значение", "value")
    if значение is None or значение == "":
        raise CommonError("нужно значение")
    v = str(значение).strip()
    digits = "".join(_ЦИФРЫ.findall(v)) if вид not in ("iban", "email", "телефон", "карта") else ""
    if вид == "инн":
        ок, но, пояс = _инн(digits)
    elif вид == "кпп":
        ок = len(digits) == 9 and digits[4:6] != "00" and digits[6:] != "000"
        но, пояс = digits, f"причина {digits[:4]}, налоговый орган {digits[4:6]}, порядковый {digits[6:]}" if ок \
            else "9 цифр; 5–6-я — код налогового органа, последние три — не 000"
    elif вид == "огрн":
        ок, но, пояс = _огрн(digits, False)
    elif вид == "огрнип":
        ок, но, пояс = _огрн(digits, True)
    elif вид == "снилс":
        ок, но, пояс = _снилс(v)
    elif вид == "iban":
        ок, но, пояс = _iban(v)
    elif вид == "бик":
        ок, но, пояс = _бик(digits)
    elif вид == "email":
        ок, но, пояс = _email(v)
    elif вид == "телефон":
        ок, но, пояс = _телефон(v)
    else:
        ок, но, пояс = _карта(v)
    return f"{вид} {v}: {'ок' if ок else 'не ок'} | нормализовано: {но}" + (f" | {пояс}" if пояс else "")


# ── text: работа с текстом ─────────────────────────────────────────────────────────────────────

_ПРЕДЛОЖЕНИЯ = re.compile(r"[.!?…]+(?=\s|$|[«\"()])")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_ИНН_RE = re.compile(r"(?<!\d)(\d{10}(?:\d{2})?)(?!\d)")
_ТЕЛ_RE = re.compile(r"(?<!\d)(?:\+7|8)[\s\-()]*\d{3}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2}(?!\d)")
_СУММА_RE = re.compile(r"(\d{1,3}(?:[ \u00a0]\d{3})*(?:[.,]\d+)?|\d+(?:[.,]\d+)?)\s*(₽|руб\.?|usd|eur|\$|€)",
                       re.IGNORECASE)


def _хвост(строки: list, потолок: int = 200) -> str:
    return "\n".join(строки[:потолок]) + (f"\nпоказано {потолок} из {len(строки)}" if len(строки) > потолок else "")


def _статистика(t: str) -> str:
    слов = len(t.split())
    пред = len(_ПРЕДЛОЖЕНИЯ.findall(t)) or (1 if t.strip() else 0)
    без_пробелов = len(re.sub(r"\s", "", t))
    return (f"знаков: {len(t)}; без пробелов: {без_пробелов}; слов: {слов}; "
            f"строк: {len(t.splitlines()) or (1 if t else 0)}; предложений: {пред}; "
            f"минут чтения (180 слов/мин): {math.ceil(слов / 180)}")


def _diff(a: str, b: str) -> str:
    d = list(difflib.unified_diff(a.splitlines(), b.splitlines(), fromfile="а", tofile="б", lineterm="", n=2))
    плюс = sum(1 for x in d if x.startswith("+") and not x.startswith("+++"))
    минус = sum(1 for x in d if x.startswith("-") and not x.startswith("---"))
    ит = "нет отличий" if len(d) <= 2 else f"+{плюс} −{минус}"
    return _хвост([f"diff: {ит}"] + d)


def _json_оп(args: dict, t: str) -> str:
    режим = str(_arg(args, "формат", "format", default="")).strip().lower()
    try:
        obj = json.loads(t)
    except json.JSONDecodeError as ex:
        return f"json: не ок — {ex.msg} (строка {ex.lineno}, позиция {ex.colno})"
    if not режим or _arg(args, "проверить", "check") is not None:
        тип = "объект" if isinstance(obj, dict) else "массив" if isinstance(obj, list) else type(obj).__name__
        return f"json: ок ({тип}, {len(t)} знаков)"
    if режим == "compact":
        return _хвост(["json: " + json.dumps(obj, ensure_ascii=False, separators=(",", ":"))])
    if режим in ("pretty", "sort"):
        return _хвост(["json:"] + json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=режим == "sort").splitlines())
    raise CommonError("формат — pretty, compact или sort")


def _извлечь(t: str) -> str:
    письма = list(dict.fromkeys(_EMAIL_RE.findall(t)))
    тел = list(dict.fromkeys(но for ок, но, _ in (_телефон(x) for x in _ТЕЛ_RE.findall(t)) if ок))
    инн = list(dict.fromkeys(x for x in _ИНН_RE.findall(t) if _инн(x)[0]))
    суммы = list(dict.fromkeys(f"{ч} {в}" for ч, в in _СУММА_RE.findall(t)))

    def ч(название, список):
        return f"{название} ({len(список)}): " + (", ".join(список) or "—")

    return "\n".join([ч("e-mail", письма), ч("телефоны", тел), ч("ИНН", инн), ч("суммы", суммы)])


def _text(args: dict) -> str:
    t = str(_arg(args, "текст", "text", default=""))
    if len(t) > 50000:
        raise CommonError("текст — не длиннее 50 000 знаков")
    op = str(_arg(args, "операция", "op", default="статистика")).strip().lower()
    if op in ("статистика", "stats"):
        return "статистика: " + _статистика(t)
    if op == "diff":
        а, б = str(_arg(args, "а", "a", default="")), str(_arg(args, "б", "b", default=""))
        if len(а) > 50000 or len(б) > 50000:
            raise CommonError("текст — не длиннее 50 000 знаков")
        return _diff(а, б)
    if op == "json":
        return _json_оп(args, t)
    if op == "base64":
        действие = str(_arg(args, "действие", "action", default="encode")).strip().lower()
        if действие in ("encode", "кодировать", "зашифровать"):
            return "base64: " + base64.b64encode(t.encode("utf-8")).decode("ascii")
        if действие in ("decode", "декодировать", "расшифровать"):
            try:
                return "base64: " + base64.b64decode(t.strip(), validate=True).decode("utf-8")
            except (ValueError, UnicodeDecodeError) as ex:
                raise CommonError(f"не base64 или не utf-8: {type(ex).__name__}")
        raise CommonError("действие — encode или decode")
    if op in ("извлечь", "extract"):
        return _извлечь(t)
    raise CommonError("операция — статистика, diff, json, base64 или извлечь (stats, extract)")


_ТУЛЫ = {"calc": _calc, "dates": _dates, "convert": _convert, "validate": _validate, "text": _text}


def run(name, args, *, sid="", actor="", trace_id="", family="") -> str:
    """Точка входа (синхронная): агенту — компактный текст; любая ошибка — «ошибка инструмента <имя>: …»."""
    try:
        if name not in TOOLS:
            raise CommonError("неизвестный инструмент")
        if not isinstance(args, dict):
            raise CommonError("аргументы — объект JSON")
        return _ТУЛЫ[name](args)
    except CommonError as ex:
        return f"ошибка инструмента {name}: {ex}"
    except Exception as ex:  # noqa: BLE001
        return f"ошибка инструмента {name}: {type(ex).__name__}: {ex}"

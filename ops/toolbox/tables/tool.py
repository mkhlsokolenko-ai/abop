# -*- coding: utf-8 -*-
"""Тул сводки таблиц (каталог ADR-101). Контракт единый: вход JSON в stdin, выход JSON
в stdout, файлы вызова раннер кладёт в /work, результат — в /work/out/.

Декларативный — код от модели не нужен (в отличие от «Расчёта Python»): навык называет
группировки и меры, тул сам читает csv/xlsx и считает. Это ступень ниже расчёта: меньше
возможностей, ноль исполняемого кода от модели.

    вход: {"группировки": ["регион"], "меры": {"сумма": "сумма", "количество": "количество"},
           "фильтр"?: "год = 2026", "сортировка"?: "сумма", "по_убыванию"?: true, "лимит"?: 200}
    → {"файл": "...", "строк": 12, "колонок": 2, "превью": [["регион", "сумма"], ...],
       "сводка": "out/сводка.csv"}
"""
import json
import os
import sys

import duckdb
import pandas as pd

d = json.load(sys.stdin)
группировки = [str(g) for g in (d.get("группировки") or []) if str(g).strip()]
меры_raw = d.get("меры") or {}
фильтр = str(d.get("фильтр") or "").strip()
сортировка = str(d.get("сортировка") or "").strip()
убывание = bool(d.get("по_убыванию"))
лимит = max(1, min(int(d.get("лимит") or 200), 10000))

АГГ = {"сумма": "SUM", "количество": "COUNT", "среднее": "AVG", "минимум": "MIN", "максимум": "MAX", "уникальных": "COUNT(DISTINCT"}

# фильтр — единственное сырьё для SQL из входа; без вызовов функций и вторых
# операторов он остаётся сравнениями колонок («год = 2026 AND регион = 'X'»).
# Контейнер эфемерен и без сети, но контракт «код от модели не исполняется» держим.
ЗАПРЕЩЕНО = (";", "--", "/*", "(", ")")
if any(s in фильтр for s in ЗАПРЕЩЕНО):
    print(json.dumps({"ошибка": "фильтр: только сравнения «колонка = значение», без скобок и ;"},
                     ensure_ascii=False))
    sys.exit(0)


def _имя(col: str) -> str:
    return '"' + str(col).replace('"', '""') + '"'


кандидаты = sorted(f for f in os.listdir("/work")
                   if f != "out" and os.path.isfile(os.path.join("/work", f))
                   and f.lower().endswith((".csv", ".xlsx", ".xls")))
if not кандидаты:
    print(json.dumps({"ошибка": "в /work нет csv/xlsx для сводки"}, ensure_ascii=False))
    sys.exit(0)
файл = кандидаты[0]   # сводка по одному файлу за вызов; несколько — несколько вызовов

try:
    if файл.lower().endswith((".xlsx", ".xls")):
        df = pd.read_excel(os.path.join("/work", файл))
    else:
        # csv без указания разделителя даёт одну колонку «a;b;c» — даём pandas понюхать
        # (русские выгрузки почти всегда с ';'): sep=None + engine="python"
        df = pd.read_csv(os.path.join("/work", файл), sep=None, engine="python")
except Exception as ex:  # noqa: BLE001 — причина ошибки важнее трейсбека
    print(json.dumps({"ошибка": f"{файл}: не прочитан ({type(ex).__name__}: {str(ex)[:200]})"}, ensure_ascii=False))
    sys.exit(0)

колонки = [str(c) for c in df.columns]
не_нашёл = [g for g in группировки if g not in колонки]
if not группировки or не_нашёл or not меры_raw:
    print(json.dumps({"ошибка": "укажите группировки и меры по колонкам файла",
                      "колонки": колонки, "нет_колонок": не_нашёл}, ensure_ascii=False))
    sys.exit(0)

# pandas → duckdb: регистрируем датафрейм как отношение и считаем агрегаты SQL-ем
con = duckdb.connect()
con.register("df", df)
выбор, псевдонимы = [], []
for g in группировки:
    выбор.append(f"{_имя(g)} AS {_имя(g)}")
for метка, спецификация in меры_raw.items():
    частей = str(спецификация).split(None, 1)
    вид = (частей[0] or "").lower()
    колонка = (частей[1] or "").strip() if len(частей) > 1 else ""
    if вид not in АГГ or (вид != "количество" and колонка not in колонки):
        print(json.dumps({"ошибка": f"мера «{метка}»: {спецификация} — вид из {sorted(АГГ)} и колонка из файла",
                          "колонки": колонки}, ensure_ascii=False))
        sys.exit(0)
    закрыв = ")" if вид == "уникальных" else ""
    что = "*" if вид == "количество" and not колонка else _имя(колонка)
    выбор.append(f"{АГГ[вид]}({что}){закрыв} AS {_имя(метка)}")
    псевдонимы.append(str(метка))

sql = "SELECT " + ", ".join(выбор) + " FROM df"
if фильтр:
    sql += " WHERE " + фильтр
sql += " GROUP BY " + ", ".join(_имя(g) for g in группировки)
if сортировка and сортировка in (колонки + псевдонимы):
    sql += f" ORDER BY {_имя(сортировка)} {'DESC' if убывание else 'ASC'}"
sql += f" LIMIT {лимит}"

rel = con.sql(sql)
итог = rel.df()
os.makedirs("out", exist_ok=True)
итог.to_csv("out/сводка.csv", index=False)
превью = [[str(c) for c in итог.columns]] + итог.head(50).astype(str).values.tolist()
print(json.dumps({"файл": файл, "строк": int(len(итог)), "колонок": int(итог.shape[1]),
                  "превью": превью, "сводка": "out/сводка.csv"}, ensure_ascii=False))

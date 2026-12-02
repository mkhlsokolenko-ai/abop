# -*- coding: utf-8 -*-
"""Тул таблиц из PDF (каталог ADR-101). Контракт единый: вход JSON в stdin, выход JSON в stdout,
файлы вызова раннер кладёт в /work, таблицы — CSV в /work/out/.

Работает по текстовому слою (pdfplumber) — для цифровых PDF. Скан без слоя — это OCR-тул
(tesseract), не этот: здесь честный пустой результат, а не попытка угадать.

    вход: {"страницы"?: "all" | "1-4"}
    → {"разобрано": {"отчёт.pdf": [{"страница": 1, "таблиц": 2, "строк": 17}]},
       "файлы": ["out/отчёт-с1-т1.csv", ...], "пусто": ["скан.pdf"]}
"""
import json
import os
import re
import sys

import pdfplumber

d = json.load(sys.stdin)
диапазон = str(d.get("страницы") or "all").strip().lower()

кандидаты = sorted(f for f in os.listdir("/work")
                   if f != "out" and os.path.isfile(os.path.join("/work", f))
                   and f.lower().endswith(".pdf"))
os.makedirs("out", exist_ok=True)
разобрано: dict = {}
пусто: list = []
файлы: list = []


def _страницы_нужны(n: int) -> list[int]:
    if диапазон in ("", "all", "все"):
        return list(range(1, n + 1))
    нужные = set()
    for часть in диапазон.split(","):
        часть = часть.strip()
        m = re.fullmatch(r"(\d+)-(\d+)", часть)
        if m:
            нужные.update(range(int(m.group(1)), min(int(m.group(2)), n) + 1))
        elif часть.isdigit():
            if int(часть) <= n:
                нужные.add(int(часть))
    return sorted(x for x in нужные if x >= 1)


for имя in кандидаты:
    итог, строк_всего = [], 0
    try:
        with pdfplumber.open(os.path.join("/work", имя)) as pdf:
            база = os.path.splitext(имя)[0]
            for номер in _страницы_нужны(len(pdf.pages)):
                for т, таблица in enumerate((pdf.pages[номер - 1].extract_tables() or []), start=1):
                    if not таблица or not any(any(к is not None and str(к).strip() for к in строка) for строка in таблица):
                        continue
                    csv = f"out/{база}-с{номер}-т{т}.csv"
                    with open(csv, "w", encoding="utf-8", newline="") as f:
                        for строка in таблица:
                            f.write(";".join("" if к is None else str(к).replace(";", ",").strip() for к in строка) + "\n")
                    файлы.append(csv)
                    строк_всего += len(таблица)
                    итог.append({"страница": номер, "таблиц": 1, "строк": len(таблица)})
    except Exception as ex:  # noqa: BLE001 — один битый PDF не должен ронять остальные
        разобрано[имя] = [{"ошибка": f"{type(ex).__name__}: {str(ex)[:200]}"}]
        continue
    if итог:
        разобрано[имя] = итог
    else:
        пусто.append(имя)

print(json.dumps({"разобрано": разобрано, "файлы": файлы[:200], "пусто": пусто}, ensure_ascii=False))

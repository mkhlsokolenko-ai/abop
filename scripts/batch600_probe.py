# -*- coding: utf-8 -*-
"""Замер-пилот вычитки 600 ГБ (этап 1 плана PLAN_VYCHITKA_600GB_2026-12-07.md).

Синтетический срез месяца → raw (jsonl) → канон (партиции по месяцам) → правила
audit1c на выборках. Меряет то, что НЕ зависит от курсоров: ингест, размер,
скорость seq-scan, масштабирование движка правил. Цифры против порогов плана —
на стенде/PG; локальный прогон — smoke пайплайна и наклон кривых.

Запуск: python scripts/batch600_probe.py [--строк 1000000] [--out _attic/probe600]
"""
import argparse
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cli"))
import checks  # noqa: E402

ОРГАНИЗАЦИИ = ["ООО Ромашка", "ООО Василёк", "АО Гвоздика"]
СЧЕТА = ["20", "26", "41", "50", "51", "60", "62", "68", "90", "91.02"]
КОНТРАГЕНТЫ = [f"Контрагент {i:05d}" for i in range(5000)]
ДОКУМЕНТЫ = [f"Поступление {i:06d}" for i in range(40000)]


def запись(i: int, rng: random.Random) -> dict:
    тип = rng.choice(["ПоступлениеНаРасчетныйСчет", "СписаниеСРасчетногоСчета",
                      "РеализацияТоваровУслуг", "СчетФактураВыданный"])
    д = rng.randint(1, 30)
    return {
        "id": f"prv-{i:09d}",
        # проводки (период/счёта/сумма) + поля doc1c, на которые смотрят правила
        # (Дата/СуммаДокумента/тип/Номер/Основание_uuid — см. audit1c-bank-minus/base)
        "период": "2026-11-%02d" % д,
        "Дата": "2026-11-%02dT09:00:00" % д,
        "тип": тип,
        "Номер": f"БП-{i:07d}",
        "СуммаДокумента": round(rng.uniform(-2_000_000, 5_000_000), 2),
        "Основание_uuid": f"prv-{rng.randint(0, max(0, i)):09d}",
        "организация": rng.choice(ОРГАНИЗАЦИИ),
        "счёт_дт": rng.choice(СЧЕТА),
        "счёт_кт": rng.choice(СЧЕТА),
        "контрагент": rng.choice(КОНТРАГЕНТЫ),
        "сумма": round(rng.uniform(-2_000_000, 5_000_000), 2),
        "валюта": "RUB",
        "документ": rng.choice(ДОКУМЕНТЫ),
    }


def правила_вертикали() -> list[dict]:
    дир = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "verticals", "audit1c", "rules")
    наборы = []
    for имя in sorted(os.listdir(дир)):
        if имя.endswith(".json"):
            н = json.load(open(os.path.join(дир, имя), encoding="utf-8"))
            if н.get("правила"):
                наборы.append(н)
    return наборы


def замер_ингеста(строк: int, out: str) -> dict:
    """raw + канон-партиция: время записи и размер (сырьё отдельно от канона)."""
    rng = random.Random(42)
    os.makedirs(os.path.join(out, "raw"), exist_ok=True)
    os.makedirs(os.path.join(out, "canon"), exist_ok=True)
    t0, счёт, manifest = time.time(), 0, {}
    with open(os.path.join(out, "raw", "batch-2026-11.jsonl"), "w", encoding="utf-8") as raw, \
         open(os.path.join(out, "canon", "2026-11.jsonl"), "w", encoding="utf-8") as канон:
        for i in range(строк):
            з = запись(i, rng)
            raw.write(json.dumps(з, ensure_ascii=False) + "\n")
            канон.write(json.dumps(з, ensure_ascii=False) + "\n")   # колонки канона = те же поля
            счёт += 1
    manifest["строк"] = счёт
    json.dump(manifest, open(os.path.join(out, "raw", "manifest.json"), "w", encoding="utf-8"))
    dt = time.time() - t0
    return {"этап": "ингест raw+канон", "строк": строк, "сек": round(dt, 1),
            "строк_в_сек": int(строк / dt),
            "мб_raw": round(os.path.getsize(os.path.join(out, "raw", "batch-2026-11.jsonl")) / 1e6, 1),
            "мб_канон": round(os.path.getsize(os.path.join(out, "canon", "2026-11.jsonl")) / 1e6, 1)}


def замер_скана(out: str) -> dict:
    """Полное чтение канона — нижняя граница времени любой проверки без пушдауна."""
    путь = os.path.join(out, "canon", "2026-11.jsonl")
    t0, n = time.time(), 0
    with open(путь, encoding="utf-8") as f:
        for _ in f:
            n += 1
    dt = time.time() - t0
    return {"этап": "seq-scan канона", "строк": n, "сек": round(dt, 1),
            "строк_в_сек": int(n / dt)}


def замер_правил(out: str, строк: int, наборы: list[dict]) -> list[dict]:
    """Движок на растущих выборках: наклон кривой для экстраполяции на месяц заказчика."""
    путь = os.path.join(out, "canon", "2026-11.jsonl")
    всё: list[dict] = []
    with open(путь, encoding="utf-8") as f:
        for line in f:
            всё.append(json.loads(line))
            if len(всё) >= строк:
                break
    шаги = [max(1, строк // 20), max(2, строк // 4), строк]
    ряды = []
    for n in шаги:
        выборка = всё[:n]
        t0 = time.time()
        находок = 0
        for набор in наборы:
            находок += len(checks.проверить(выборка, набор))
        dt = time.time() - t0
        ряды.append({"этап": f"правила на {n} строках", "строк": n, "сек": round(dt, 1),
                     "строк_в_сек": int(n / dt), "находок": находок})
    return ряды


def замер_потоком(out: str, строк: int, наборы: list[dict]) -> dict:
    """Правила потоковым прогоном (проверить_потоком, ADR-103): источник = файл канона,
    записи не собираются списком. Сравнить с замер_правил — те же находки, меньше память."""
    путь = os.path.join(out, "canon", "2026-11.jsonl")

    # источник-фабрика: каждый вызов — новый проход по файлу, первые `строк` записей.
    # Бинарное чтение + ручной decode: на больших файлах Windows text-layer падал EINVAL.
    def источник():
        with open(путь, "rb") as f:
            for i, line in enumerate(f):
                if i >= строк:
                    return
                yield json.loads(line.decode("utf-8"))

    # время честно (без трейсинга), пик памяти — на ПОДвыборке: tracemalloc даёт 5-6×
    # замедление и сам жрёт память, полный объём с ним не лезет в станцию
    t0, находок = time.time(), 0
    for набор in наборы:
        находок += len(checks.проверить_потоком(источник, набор))
    dt = time.time() - t0

    import tracemalloc
    пик_строк = min(строк, 100_000)

    def источник_пик():
        with open(путь, "rb") as f:
            for i, line in enumerate(f):
                if i >= пик_строк:
                    return
                yield json.loads(line.decode("utf-8"))

    tracemalloc.start()
    for набор in наборы[:1]:          # пик буфер-ветки (агрегатное правило) на подвыборке
        checks.проверить_потоком(источник_пик, набор)
    пик = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return {"этап": f"правила потоком на {строк} строках", "строк": строк, "сек": round(dt, 1),
            "строк_в_сек": int(строк / dt), "находок": находок,
            "пик_мб_на_100к": round(пик / 1e6, 1)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--строк", type=int, default=1_000_000)
    ap.add_argument("--out", default=os.path.join("_attic", "probe600"))
    а = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(f"замер-пилот: синтетика {а.строк:,} строк за месяц".replace(",", " "))
    отчёт = [замер_ингеста(а.строк, а.out), замер_скана(а.out)]
    наборы = правила_вертикали()
    отчёт += замер_правил(а.out, а.строк, наборы)
    отчёт.append(замер_потоком(а.out, а.строк, наборы))
    json.dump(отчёт, open(os.path.join(а.out, "otchet.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    for р in отчёт:
        print(json.dumps(р, ensure_ascii=False))
    print("пороги плана (2ч ингест / 10мин проверка) проверяются на реальном объёме — "
          "здесь строки/сек для экстраполяции")


if __name__ == "__main__":
    main()

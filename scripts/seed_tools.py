# -*- coding: utf-8 -*-
"""Сид каталога тулов (ADR-101): записи сущности `тул` — данные, не код.

Идемпотентен: reset по recipe «каталог-тулов» перезаливает ТОЛЬКО записи каталога,
рукописные тулы методологов не трогает. Запуск в контейнере:
    docker exec abop-webapi python scripts/seed_tools.py

Образы строит ops/deploy-toolbox.sh (server-1). Сеть выключена у всех: то, что тулу
нужно из внешнего мира, приносит навык аргументами (решение 14.11).
"""
from __future__ import annotations

import sys

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/cli")   # dr.query тянет cli.ape, а тот импортирует checks верхним уровнем

from server import dataplane_records as dr  # noqa: E402

КАТАЛОГ = [
    {"id": "расчёт-python", "название": "Расчёт Python (наука)", "отдел": "общий", "тип": "docker",
     "образ": "abop-toolbox-science:1", "команда": ["python", "/tool.py"],
     "таймаут": 120, "память": "1g", "цпу": "1",
     "описание": "расчёт на scipy/statsmodels/duckdb/rapidfuzz/or-tools: вход {код, вход}, "
                 "файлы вызова в /work, код печатает JSON, файлы результата — в out/"},
    {"id": "ocr-скан", "название": "OCR скана (rus+eng)", "отдел": "общий", "тип": "docker",
     "образ": "abop-toolbox-ocr:1", "команда": ["python", "/tool.py"],
     "таймаут": 120, "память": "1g", "цпу": "1",
     "описание": "распознавание сканов/PDF (tesseract rus+eng): вход {файлы, lang, dpi}, "
                 "тексты — файлами в out/*.txt и кратко в ответе"},
    {"id": "архивы-распаковка", "название": "Распаковка архивов", "отдел": "общий", "тип": "docker",
     "образ": "abop-toolbox-arch:1", "команда": ["python", "/tool.py"],
     "таймаут": 90, "память": "512m", "цпу": "0.5",
     "описание": "zip/7z/tar/rar (чтение) в папки out/: вход {файлы, пароль?}, "
                 "список распакованных в ответе"},
    {"id": "документы-конверт", "название": "Конвертация документов", "отдел": "общий", "тип": "docker",
     "образ": "abop-toolbox-docs:1", "команда": ["python", "/tool.py"],
     "таймаут": 90, "память": "512m", "цпу": "0.5",
     "описание": "docx/rtf/html/md ↔ md/txt/html/docx (pandoc), pptx → markdown: "
                 "вход {файлы, в: 'md'}, результат — в out/"},
]


def main() -> None:
    dr.init()
    dr.append("тул", КАТАЛОГ, reset=True, recipe="каталог-тулов")
    from server import department_tools as dt
    живые = dt.записи()
    print(f"каталог: {len(живые)} тулов (" + ", ".join(str(t.get('id')) for t in живые) + ")")
    for т in живые:
        print(f"  - {т['id']}: {т['образ']}")
    print("образы строит ops/deploy-toolbox.sh на server-1 (у API-контейнера docker-сокета нет)")


if __name__ == "__main__":
    main()

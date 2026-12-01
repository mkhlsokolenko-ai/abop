# -*- coding: utf-8 -*-
"""OCR-тул отдела (ADR-101). Контракт: вход JSON в stdin, выход JSON в stdout,
распознанные тексты — файлами в /work/out (по .txt на каждый входной файл).

Входные файлы раннер кладёт в /work (ключ `файлы` вызова в stdin НЕ приходит —
на диске они и есть); stdin — только параметры: {"lang": "rus+eng", "dpi": 200}.
    → {"тексты": {"скан.png": "первые 400 символов…"}, "страниц": 1, "пропущены": []}
"""
import json
import os
import subprocess
import sys
import tempfile

d = json.load(sys.stdin)
lang = str(d.get("lang") or "rus+eng")
dpi = str(d.get("dpi") or 200)
os.makedirs("out", exist_ok=True)
тексты: dict = {}
пропущены: list = []
страниц = 0

def _ocr(путь: str, префикс: str) -> str:
    r = subprocess.run(["tesseract", путь, "stdout", "-l", lang, "--dpi", dpi],
                       capture_output=True, text=True)
    return r.stdout.strip()

for имя in sorted(f for f in os.listdir("/work") if f != "out" and os.path.isfile(os.path.join("/work", f))):
    путь = os.path.join("/work", имя)
    низ = имя.lower()
    if низ.endswith(".pdf"):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["pdftoppm", "-r", dpi, "-png", путь, os.path.join(tmp, "стр")],
                           capture_output=True)
            страницы = sorted(f for f in os.listdir(tmp) if f.endswith(".png"))
            куски = []
            for стр in страницы:
                куски.append(_ocr(os.path.join(tmp, стр), стр))
            страниц += len(страницы)
            текст = "\n\n".join(куски)
    elif низ.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")):
        текст = _ocr(путь, имя)
        страниц += 1
    else:
        пропущены.append(имя)   # не изображение и не PDF — не тянем в «тексты» молча
        continue
    with open(os.path.join("out", имя + ".txt"), "w", encoding="utf-8") as f:
        f.write(текст)
    тексты[имя] = текст[:400]

print(json.dumps({"тексты": тексты, "страниц": страниц, "пропущены": пропущены}, ensure_ascii=False))

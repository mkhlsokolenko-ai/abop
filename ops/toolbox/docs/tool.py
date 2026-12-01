# -*- coding: utf-8 -*-
"""Тул конвертации документов (ADR-101). Контракт: вход JSON в stdin, выход JSON в
stdout, результат — файлами в /work/out.

Документы раннер кладёт в /work (ключ `файлы` вызова в stdin НЕ приходит); stdin —
только параметры: {"в": "md"}.
    docx/rtf/html/md → pandoc; pptx → python-pptx (текст слайдов в markdown)
"""
import json
import os
import subprocess
import sys

d = json.load(sys.stdin)
формат = str(d.get("в") or "md").lstrip(".") or "md"
os.makedirs("out", exist_ok=True)
готово: dict = {}
пропущены: list = []

PANDOC_ВХОД = (".docx", ".rtf", ".html", ".htm", ".md", ".odt", ".epub")
PANDOC_ВЫХОД = ("md", "txt", "html", "rst", "docx")

for имя in sorted(f for f in os.listdir("/work") if f != "out" and os.path.isfile(os.path.join("/work", f))):
    путь = os.path.join("/work", имя)
    низ = имя.lower()
    база = os.path.splitext(имя)[0]
    if низ.endswith(PANDOC_ВХОД) and формат in PANDOC_ВЫХОД:
        out = os.path.join("out", f"{база}.{формат}")
        r = subprocess.run(["pandoc", путь, "-t" if формат != "docx" else "--to",
                            формат if формат != "txt" else "plain", "-o", out],
                           capture_output=True, text=True)
        if r.returncode != 0:
            пропущены.append(имя)
            continue
        готово[имя] = os.path.relpath(out, "/work")
    elif низ.endswith(".pptx"):
        from pptx import Presentation
        пр = Presentation(путь)
        строки = []
        for i, слайд in enumerate(пр.slides, 1):
            строки.append(f"## Слайд {i}")
            forshape = [sh.text for sh in слайд.shapes if getattr(sh, "text", "").strip()]
            строки.extend(f"- {т}" for т in forshape)
            строки.append("")
        out = os.path.join("out", f"{база}.md")
        with open(out, "w", encoding="utf-8") as f:
            f.write("\n".join(строки))
        готово[имя] = os.path.relpath(out, "/work")
    else:
        пропущены.append(имя)

print(json.dumps({"конвертировано": готово, "пропущены": пропущены}, ensure_ascii=False))

# -*- coding: utf-8 -*-
"""Тул распаковки архивов (ADR-101). Контракт: вход JSON в stdin, выход JSON в stdout,
содержимое — файлами в /work/out/<имя-архива без расширения>/.

Архивы раннер кладёт в /work (ключ `файлы` вызова в stdin НЕ приходит); stdin —
только параметры: {"пароль": null}.
    → {"распаковано": {"реестр.zip": ["a.csv", "b.xlsx"]}, "ошибки": {}}
"""
import json
import os
import subprocess
import sys

d = json.load(sys.stdin)
пароль = str(d.get("пароль") or "")
os.makedirs("out", exist_ok=True)
распаковано: dict = {}
ошибки: dict = {}

for имя in sorted(f for f in os.listdir("/work") if f != "out" and os.path.isfile(os.path.join("/work", f))):
    путь = os.path.join("/work", имя)
    if not имя.lower().endswith((".zip", ".7z", ".tar", ".gz", ".tgz", ".rar", ".bz2", ".xz")):
        continue
    куда = os.path.join("out", os.path.splitext(имя)[0])
    os.makedirs(куда, exist_ok=True)
    r = subprocess.run(["bsdtar", "-xf", путь, "-C", куда],
                       capture_output=True, text=True)
    if r.returncode != 0 and пароль:
        r = subprocess.run(["7z", "x", f"-p{пароль}", "-y", f"-o{куда}", путь],
                           capture_output=True, text=True)
    if r.returncode != 0:
        ошибки[имя] = (r.stderr or "не удалось распаковать")[:300]
        continue
    файлы = []
    for корень, _, имена in os.walk(куда):
        for ф in имена:
            файлы.append(os.path.relpath(os.path.join(корень, ф), куда))
    распаковано[имя] = файлы[:200]

print(json.dumps({"распаковано": распаковано, "ошибки": ошибки}, ensure_ascii=False))

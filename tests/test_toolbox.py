# -*- coding: utf-8 -*-
"""Каталог тулов (ADR-101): контракты скриптов образов и сид реестра.

Docker-образы собираются только на server-1 — здесь проверяется то, что можно
честно исполнить локально: контракт science-тула (stdin JSON → stdout JSON) живым
сабпроцессом, контракты остальных тулов и Dockerfile-ов — статически, сид —
идемпотентностью и неприкосновенностью рукописных тулов (reset по recipe).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
TOOLBOX = КОРЕНЬ / "ops" / "toolbox"


def test_science_тул_исполняет_код_и_печатает_json(tmp_path):
    """Живой прогон без docker: код из входа исполняется, вход доступен, stdout — JSON."""
    код = "import json\nprint(json.dumps({'сумма': вход['a'] + вход['b']}, ensure_ascii=False))"
    p = subprocess.run([sys.executable, str(TOOLBOX / "science" / "tool.py")],
                       input=json.dumps({"код": код, "вход": {"a": 40, "b": 2}}),
                       capture_output=True, text=True, cwd=tmp_path, timeout=30)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == {"сумма": 42}, "контракт тулa: код печатает JSON в stdout"


def test_у_каждого_тула_контракт_stdin_json_out_stdout_json():
    for имя in ("science", "ocr", "arch", "docs"):
        текст = (TOOLBOX / имя / "tool.py").read_text(encoding="utf-8")
        assert "json.load(sys.stdin)" in текст, f"{имя}: вход не JSON-ом в stdin"
        if имя == "science":
            # science сам JSON не печатает — его печатает КОД из входа (контракт выше)
            assert "exec(" in текст and "вход" in текст, "science не исполняет код с входом"
        else:
            assert "json.dumps" in текст and "print(" in текст, f"{имя}: выход не JSON в stdout"
            assert '"out"' in текст or "'out'" in текст or '"out/"' in текст, \
                f"{имя}: файлы результата обязаны ложиться в out/"


def test_dockerfile_везёт_скрипт_и_наследует_базу():
    for имя in ("science", "ocr", "arch", "docs"):
        док = (TOOLBOX / имя / "Dockerfile").read_text(encoding="utf-8")
        assert "COPY tool.py /tool.py" in док, f"{имя}: образ не везёт скрипт тула"
        assert "WORKDIR /work" in док, f"{имя}: рабочая папка обязана быть /work (раннер монтирует том)"
    assert "FROM abop-sandbox:latest" in (TOOLBOX / "science" / "Dockerfile").read_text(encoding="utf-8"), \
        "science обязан наследовать базовую песочницу (pandas уже там)"


def test_сид_перезаливает_только_каталог():
    """reset по recipe: рукописный тул методолога переживает пересев каталога."""
    from server import dataplane_records as dr
    from scripts.seed_tools import КАТАЛОГ
    dr._сброс_для_тестов()
    dr.append("тул", [{"id": "чужой-тул", "отдел": "audit", "образ": "x:1"}], recipe="методолог")
    dr.append("тул", КАТАЛОГ, reset=True, recipe="каталог-тулов")
    имена = {r.get("id") for r in dr.query("тул", None, None, 50)}
    assert "чужой-тул" in имена, "пересев каталога стёр рукописный тул"
    assert {"расчёт-python", "ocr-скан", "архивы-распаковка", "документы-конверт"} <= имена
    # повторный посев — те же записи, без дублей (дедуп по id в чтении)
    dr.append("тул", КАТАЛОГ, reset=True, recipe="каталог-тулов")
    assert len(dr.query("тул", None, None, 50)) == len(имена)


def test_записи_каталога_полны():
    from scripts.seed_tools import КАТАЛОГ
    for т in КАТАЛОГ:
        for поле in ("id", "название", "отдел", "образ", "команда", "таймаут", "память", "цпу", "описание"):
            assert т.get(поле), f"{т.get('id')}: нет поля {поле}"
        assert т["отдел"] == "общий" and т["команда"] == ["python", "/tool.py"]
        assert not т.get("сеть"), "сеть у тулов каталога выключена (решение 14.11)"

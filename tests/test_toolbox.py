# -*- coding: utf-8 -*-
"""Каталог тулов (ADR-101): контракты скриптов образов и сид реестра.

Docker-образы собираются только на server-1 — здесь проверяется то, что можно
честно исполнить локально: контракт science-тула (stdin JSON → stdout JSON) живым
сабпроцессом, контракты остальных тулов и Dockerfile-ов — статически, сид —
идемпотентностью и неприкосновенностью рукописных тулов (reset по recipe).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
TOOLBOX = КОРЕНЬ / "ops" / "toolbox"


def test_science_тул_исполняет_код_и_печатает_json(tmp_path):
    """Живой прогон без docker: код из входа исполняется, вход доступен, stdout — JSON.

    Кодировка закреплена с обеих сторон: тулу — PYTHONIOENCODING=utf-8, чтение — utf-8.
    Без этого контракт зависел от консоли: стоило запустить прогон с PYTHONIOENCODING=utf-8
    (так весь прогон и гоняют на Windows), как ребёнок печатал utf-8, а родитель читал cp1251, и
    «сумма» превращалась в «СЃСѓРјРјР°» — падение не о туле, а о способе чтения."""
    код = "import json\nprint(json.dumps({'сумма': вход['a'] + вход['b']}, ensure_ascii=False))"
    p = subprocess.run([sys.executable, str(TOOLBOX / "science" / "tool.py")],
                       input=json.dumps({"код": код, "вход": {"a": 40, "b": 2}}),
                       capture_output=True, text=True, encoding="utf-8", cwd=tmp_path, timeout=30,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == {"сумма": 42}, "контракт тулa: код печатает JSON в stdout"


def test_у_каждого_тула_контракт_stdin_json_out_stdout_json():
    for имя in ("science", "ocr", "arch", "docs", "tables", "web", "pdf"):
        текст = (TOOLBOX / имя / "tool.py").read_text(encoding="utf-8")
        assert "json.load(sys.stdin)" in текст, f"{имя}: вход не JSON-ом в stdin"
        if имя == "science":
            # science сам JSON не печатает — его печатает КОД из входа (контракт выше)
            assert "exec(" in текст and "вход" in текст, "science не исполняет код с входом"
        elif имя == "web":
            # web — без файлов: весь вход (url, заголовки) в stdin, результат — тело + out/ответ
            assert "json.dumps" in текст and "print(" in текст, f"{имя}: выход не JSON в stdout"
        else:
            assert "json.dumps" in текст and "print(" in текст, f"{имя}: выход не JSON в stdout"
            assert '"out"' in текст or "'out'" in текст or '"out/"' in текст, \
                f"{имя}: файлы результата обязаны ложиться в out/"
            # входные файлы раннер кладёт в /work — в stdin ключа `файлы` НЕТ (грабля 01.12:
            # тул ждал список из stdin и молча возвращал пустоту)
            assert 'os.listdir("/work")' in текст, f"{имя}: входные файлы берутся из /work, не из stdin"


def test_у_таблиц_фильтр_не_пускает_сырой_sql():
    """Сводка декларативна: фильтр без скобок/; — иначе модель протаскивает вызовы SQL."""
    текст = (TOOLBOX / "tables" / "tool.py").read_text(encoding="utf-8")
    assert '(";", "--", "/*", "(", ")")' in текст, "фильтр обязан теряться на скобках и ;"
    assert "if any(s in фильтр for s in ЗАПРЕЩЕНО)" in текст, "проверка фильтра потерялась"


def test_dockerfile_везёт_скрипт_и_наследует_базу():
    for имя in ("science", "ocr", "arch", "docs", "tables", "web", "pdf"):
        док = (TOOLBOX / имя / "Dockerfile").read_text(encoding="utf-8")
        assert "COPY tool.py /tool.py" in док, f"{имя}: образ не везёт скрипт тула"
        assert "WORKDIR /work" in док, f"{имя}: рабочая папка обязана быть /work (раннер монтирует том)"
        # база: abop-sandbox (наследники, pandas уже внутри) или python-slim (старые тулы)
        assert ("FROM abop-sandbox:latest" in док) or ("FROM python:3.12-slim" in док), \
            f"{имя}: неизвестная база образа"


def test_сид_перезаливает_только_каталог():
    """reset по recipe: рукописный тул методолога переживает пересев каталога."""
    from server import dataplane_records as dr
    from scripts.seed_tools import КАТАЛОГ
    dr._сброс_для_тестов()
    dr.append("тул", [{"id": "чужой-тул", "отдел": "audit", "образ": "x:1"}], recipe="методолог")
    dr.append("тул", КАТАЛОГ, reset=True, recipe="каталог-тулов")
    имена = {r.get("id") for r in dr.query("тул", None, None, 50)}
    assert "чужой-тул" in имена, "пересев каталога стёр рукописный тул"
    assert {"расчёт-python", "ocr-скан", "архивы-распаковка", "документы-конверт",
            "таблицы-сводка", "веб-запрос", "pdf-таблицы"} <= имена
    # повторный посев — те же записи, без дублей (дедуп по id в чтении)
    dr.append("тул", КАТАЛОГ, reset=True, recipe="каталог-тулов")
    assert len(dr.query("тул", None, None, 50)) == len(имена)


def test_записи_каталога_полны():
    from scripts.seed_tools import КАТАЛОГ
    for т in КАТАЛОГ:
        for поле in ("id", "название", "отдел", "тип", "описание", "контракт"):
            assert т.get(поле), f"{т.get('id')}: нет поля {поле}"
        if т.get("тип") == "встроенный":
            # встроенные (12.12): без песочницы; исполнитель выбирает «вид», режим — «операция»
            assert т.get("вид"), f"{т.get('id')}: встроенному тулу нужен вид"
            continue
        for поле in ("образ", "команда", "таймаут", "память", "цпу"):
            assert т.get(поле), f"{т.get('id')}: нет поля {поле}"
        assert т["команда"] == ["python", "/tool.py"]
        assert т["отдел"] == "общий"
        # сеть — только у «веб-запроса» и только с доменами: периметр держит раннер
        # (ADR-102, срез 4: fail-closed, пустые домены = 403 всем)
        if т.get("сеть"):
            assert т["id"] == "веб-запрос" and т.get("домены"), \
                f"{т['id']}: сеть разрешена только веб-запросу и только с доменами"


def test_описание_короткое_контракт_развёрнутый():
    """Репорт владельца 02.12: «сократи описание в чипах — много текста». Карточка шторки
    показывает «описание» одной строкой; развёрнутый контракт тула живёт в «контракте» и
    раскрывается только в диалоге запуска. Сливать их обратно — значит вернуть простыню в чип."""
    from scripts.seed_tools import КАТАЛОГ
    for т in КАТАЛОГ:
        assert len(т.get("описание") or "") <= 60, \
            f"{т['id']}: описание длиннее строки чипа ({len(т.get('описание') or '')} знаков)"
        assert т.get("контракт"), f"{т['id']}: контракт тула пропал из записи"


def test_сбор_выходных_файлов_ходит_в_подпапки():
    """Распаковка кладёт содержимое в out/<архив>/… — сборщик обязан забрать и его,
    иначе вызов возвращал бы только имена без байтов. Раннер (ops/sandbox-runner)
    делает то же самое — контракт один, проверяем и исходник раннера."""
    import os
    import tempfile

    from server.sandbox import _выход_файлы
    with tempfile.TemporaryDirectory() as tmp:
        кор = os.path.join(tmp, "out", "данные.tar.gz")
        os.makedirs(кор)
        with open(os.path.join(кор, "внутри.txt"), "wb") as f:
            f.write("строка данных".encode("utf-8"))
        with open(os.path.join(tmp, "out", "сводка.csv"), "wb") as f:
            f.write(b"a;b")
        файлы = _выход_файлы(os.path.join(tmp, "out"))
    assert sorted(файлы) == ["данные.tar.gz/внутри.txt", "сводка.csv"]
    import base64 as _b
    assert _b.b64decode(файлы["данные.tar.gz/внутри.txt"]).decode("utf-8") == "строка данных"

    раннер = (КОРЕНЬ / "ops" / "sandbox-runner" / "runner.py").read_text(encoding="utf-8")
    assert "os.walk" in раннер, "раннер собирает выходные файли только из корня out/"

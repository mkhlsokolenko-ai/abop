# -*- coding: utf-8 -*-
"""В SQL-литералах сервера не должно быть «#» — Postgres такое не парсит (`syntax error at or near "#"`).

Юнит-тесты сторов ходят в память и SCHEMA не выполняют, поэтому комментарий в духе Python внутри
`CREATE TABLE` ловится только настоящей базой — 20.12 `llm_keys.init()` с ним упал бы на старте
прода (шаг 6 прав, колонка `till`), а полный pytest был зелёный. Сторож статический: базе не нужен.
"""
from __future__ import annotations

import ast
import pathlib

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
SQL = ("CREATE TABLE", "ALTER TABLE", "CREATE INDEX", "INSERT INTO", "UPDATE ", "DELETE FROM", "SELECT ")


def test_в_sql_литералах_нет_решётки():
    плохие = []
    for путь in sorted((КОРЕНЬ / "server").rglob("*.py")):
        for узел in ast.walk(ast.parse(путь.read_text(encoding="utf-8"), filename=str(путь))):
            if (isinstance(узел, ast.Constant) and isinstance(узел.value, str)
                    and "#" in узел.value and any(k in узел.value for k in SQL)):
                плохие.append(f"{путь.relative_to(КОРЕНЬ)}:{узел.lineno}")
    assert плохие == [], "комментарий «#» внутри SQL (Postgres понимает только «--»):\n" + "\n".join(плохие)

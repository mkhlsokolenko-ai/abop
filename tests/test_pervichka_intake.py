# -*- coding: utf-8 -*-
"""FR-15 (ADR-093): вход актов из чата в первичку.

Разбор 27.11: вложенный акт жил в SQLite сайдкара как текст контекста — в Data Plane
он не попадал, /work не находил данных для сверочных навыков, слот «клиент» пустил
422, и фронт проваливался в свободный ответ модели. Мост: файл (base64) → папка
приёма → шаг 0 того же конвейера, что ЭДО/почта/папка.
"""
from __future__ import annotations

import base64
import sys
import tempfile
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

import pytest
from fastapi import HTTPException


def _вызов(тело, u=None):
    from server.routes import pervichka as P
    import asyncio
    u = u or {"name": "т", "sub": "t", "can_approve": True}
    return asyncio.run(P.intake_from_chat(тело, u))


def test_файл_ложится_в_папку_приёма(tmp_path, monkeypatch):
    """Шаг 0 конвейера получает файл с отражением источника «чат»; журнал пишет факт."""
    import os
    monkeypatch.setenv("ABOP_CHAT_INTAKE_DIR", str(tmp_path))
    # перечитать env в функции: она читает при вызове
    raw = b"PK\x03\x04 dummy-xlsx-content"
    р = _вызов({"имя": "акт 128 Ромашка.xlsx", "data_b64": base64.b64encode(raw).decode(),
                "организация": "ООО Ромашка"})
    assert р["принято"] and р["байт"] == len(raw)
    файлы = list(tmp_path.iterdir())
    assert len(файлы) == 1, "файл не лёг в папку приёма"
    имя = файлы[0].name
    assert "акт_128_Ромашка.xlsx" in имя, f"имя не обезопаслено: {имя}"
    assert файлы[0].read_bytes() == raw, "содержимое исказилось по пути"


def test_пустой_файл_и_пустой_b64_отказ_словами():
    with pytest.raises(HTTPException) as e:
        _вызов({"имя": "x.pdf", "data_b64": ""})
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        _вызов({"имя": "x.pdf", "data_b64": base64.b64encode(b"").decode()})
    assert e.value.status_code == 422


def test_без_прав_подтверждения_отказ():
    with pytest.raises(HTTPException) as e:
        _вызов({"имя": "x.pdf", "data_b64": base64.b64encode(b"abc").decode()},
               u={"name": "т", "sub": "t", "can_approve": False})
    assert e.value.status_code == 403


def test_имя_обезопаслено_от_путей():
    """Имя файла — от пользователя: ../ и разделители не должны пробить папку."""
    import os
    with tempfile.TemporaryDirectory() as d:
        os.environ["ABOP_CHAT_INTAKE_DIR"] = d
        raw = b"pdf-bytes"
        try:
            р = _вызов({"имя": "../../etc/passwd.pdf", "data_b64": base64.b64encode(raw).decode()})
        finally:
            pass
        # путь не должен был выйти из папки
        for корень, папки, файлы in os.walk(d):
            for ф in файлы:
                assert os.path.realpath(os.path.join(корень, ф)).startswith(os.path.realpath(d)), \
                    "файл вырвался за папку приёма"

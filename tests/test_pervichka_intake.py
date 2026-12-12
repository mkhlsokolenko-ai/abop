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


# ── F05: клиент из реестра и запись в сущность документов ────────────────────────────────────

from cli import ape as ape_mod       # noqa: E402


def _чистый_реестр():
    """primary_doc в памяти сервера — чистыми: чужие строки из соседних тестов не считаются дубликатами."""
    from server import dataplane_records as dr
    from server import tenancy
    from cli import ape
    ape.set_record_store(dr)          # как в живом сервере: адаптер видит то же, что пишет ручка
    dr._MEM.pop(tenancy.ключ_памяти("primary_doc"), None)


def _карточка(обезьяна, **поля):
    база = {"id": "rom", "название": "Ромашка", "организация": "ООО Ромашка", "состояние": "активен"}
    база.update(поля)
    свои = {str(база.get("id") or "").lower(), str(база.get("название") or "").lower()}
    обезьяна.setattr(ape_mod, "карточка_клиента",
                     lambda ид: (база if str(ид or "").strip().lower() in свои else {}))


def test_клиент_из_реестра_задаёт_организацию_и_провенанс(tmp_path, monkeypatch):
    """Организацию даёт карточка выбранного клиента, а не набор руками; документ лежит в primary_doc
    с провенансом «чат:кто прислал:кто принял» — файл в чате стал документом в данных сразу."""
    _чистый_реестр()
    monkeypatch.setenv("ABOP_CHAT_INTAKE_DIR", str(tmp_path))
    _карточка(monkeypatch)
    try:
        raw = b"act-bytes-f05"
        р = _вызов({"имя": "акт.pdf", "data_b64": base64.b64encode(raw).decode(),
                    "клиент": "Ромашка", "организация": "ООО Ромашк",   # опечатка руками — не считается
                    "кем_прислано": "Яна"}, u={"name": "оператор", "sub": "o", "can_approve": True})
        assert р["организация"] == "ООО Ромашка", "организация не из карточки клиента"
        док = р["документ"]
        assert док["сущность"] == "primary_doc" and док["id"] and not док["дубликат"]
        from server import dataplane_records as dr
        строка = dr.get("primary_doc", док["id"])
        assert строка, "записи в сущности документов нет"
        assert строка["источник"] == "чат" and строка["организация"] == "ООО Ромашка"
        assert строка["кем_прислано"] == "Яна" and строка["кто_принял"] == "оператор"
        assert строка["клиент"] == "rom"
    finally:
        ape_mod.set_record_store(None)


def test_клиента_нет_в_реестре_отказ_без_файла(tmp_path, monkeypatch):
    """Свободного ввода нет: неизвестное имя клиента — 404, файл в папку приёма не ложится."""
    monkeypatch.setenv("ABOP_CHAT_INTAKE_DIR", str(tmp_path))
    _карточка(monkeypatch)   # карточка есть только для «Ромашка»
    with pytest.raises(HTTPException) as e:
        _вызов({"имя": "акт.pdf", "data_b64": base64.b64encode(b"x").decode(), "клиент": "Василёк"})
    assert e.value.status_code == 404
    assert not list(tmp_path.iterdir()), "файл лёг в папку приёма при отказе по клиенту"


def test_выключенный_клиент_не_принимает(tmp_path, monkeypatch):
    monkeypatch.setenv("ABOP_CHAT_INTAKE_DIR", str(tmp_path))
    _карточка(monkeypatch, состояние="выключен")
    with pytest.raises(HTTPException) as e:
        _вызов({"имя": "акт.pdf", "data_b64": base64.b64encode(b"x").decode(), "клиент": "Ромашка"})
    assert e.value.status_code == 422


def test_повторная_присылка_того_же_файла_честный_дубликат(tmp_path, monkeypatch):
    """Тот же хеш — не новый документ: адаптер конвейера сам узнаёт повтор, ответ говорит об этом."""
    _чистый_реестр()
    monkeypatch.setenv("ABOP_CHAT_INTAKE_DIR", str(tmp_path))
    _карточка(monkeypatch)
    try:
        raw = base64.b64encode(b"same-content-dup").decode()
        первый = _вызов({"имя": "акт.pdf", "data_b64": raw, "клиент": "Ромашка"})
        import time as _t
        _t.sleep(1.1)               # имя файла на диске с точностью до секунды — разводим записи
        второй = _вызов({"имя": "акт.pdf", "data_b64": raw, "клиент": "Ромашка"})
        assert not первый["документ"]["дубликат"]
        assert второй["документ"]["дубликат"], "повтор не узнался"
        assert второй["документ"]["id"] == первый["документ"]["id"]
    finally:
        ape_mod.set_record_store(None)

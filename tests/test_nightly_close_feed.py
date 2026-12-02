# -*- coding: utf-8 -*-
"""Ночной фид непрерывного закрытия (02.12, решение владельца): данные живых 1С-клиентов
приходят в Data Plane каждый день по крону, а не только в момент прогона. Тест держит три
границы: (1) фид гоняет ТОЛЬКО рецепты живых 1С (kind odata1c); (2) окно «период_по»
раскрывается до сегодняшнего дня только у рецептов, объявивших период — акты сверки живут
без него нарочно; (3) отказ одной базы не останавливает фид остальных, а попадает в снимок.
"""
from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

_спец = importlib.util.spec_from_file_location("nightly_close", КОРЕНЬ / "scripts" / "nightly_close.py")
nc = importlib.util.module_from_spec(_спец)
_спец.loader.exec_module(nc)

from cli import ape  # noqa: E402

РЕЦЕПТЫ = {
    "live_docs": {"source": {"kind": "odata1c", "период_с": "2026-11-01", "период_по": "2026-11-30"}},
    "live_akty": {"source": {"kind": "odata1c", "section": "акты_сверки"}},   # периода нет НАРОЧНО
    "file_demo": {"source": {"kind": "file", "путь": "demo/primary"}},
}


def test_фид_гоняет_живую_1с_и_раскрывает_период_до_сегодня(monkeypatch):
    прогоны = []

    def фикция_ран(имя, reset=False, параметры=None):
        прогоны.append((имя, параметры))
        return ("doc1c", 41, 2, 0)

    monkeypatch.setattr(ape, "data_recipes", lambda: sorted(РЕЦЕПТЫ))
    monkeypatch.setattr(ape, "data_load_recipe", lambda имя: РЕЦЕПТЫ[имя])
    monkeypatch.setattr(ape, "data_run", фикция_ран)
    итог = asyncio.run(nc.ночной_фид(сейчас="2026-12-02 05:30"))
    assert [п[0] for п in прогоны] == ["live_akty", "live_docs"], "файловые рецепты фид не трогает"
    assert dict(прогоны)["live_docs"] == {"период_по": "2026-12-02"}, "окно не раскрыто до сегодня"
    assert dict(прогоны)["live_akty"] == {}, "акты сверии без периода остались без периода"
    assert итог["счёт"] == {"рецептов": 2, "живых": 2, "ошибок": 0, "записей": 82}
    assert итог["дата"] == "2026-12-02 05:30"


def test_отказ_одной_базы_не_останавливает_фид(monkeypatch):
    def фикция_ран(имя, reset=False, параметры=None):
        if имя == "live_akty":
            raise ValueError("нет пароля служебного пользователя")
        return ("doc1c", 10, 0, 0)

    monkeypatch.setattr(ape, "data_recipes", lambda: sorted(РЕЦЕПТЫ))
    monkeypatch.setattr(ape, "data_load_recipe", lambda имя: РЕЦЕПТЫ[имя])
    monkeypatch.setattr(ape, "data_run", фикция_ран)
    итог = asyncio.run(nc.ночной_фид(сейчас="2026-12-02 05:30"))
    строки = {и["рецепт"]: и for и in итог["рецепты"]}
    assert "нет пароля" in строки["live_akty"]["ошибка"], "отказ не попал в снимок"
    assert строки["live_docs"]["записей"] == 10, "живой рецепт не прошёл из-за соседа"
    assert итог["счёт"]["живых"] == 1 and итог["счёт"]["ошибок"] == 1

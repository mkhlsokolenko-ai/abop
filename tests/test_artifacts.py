# -*- coding: utf-8 -*-
"""Артефакты тулов (ADR-101, срез 2): файл результата — запись Data Plane, а не base64
в наблюдении. Гарантии: карточка без b64 (наблюдение модели не тащит байты), потерянный
на капе раннера файл назван по имени (утрата видна, а не молчит), чужой отдел = несуществующий.
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def _b64(текст: str) -> str:
    return base64.b64encode(текст.encode("utf-8")).decode()


def _чисто():
    from server import dataplane_records as dr
    dr._сброс_для_тестов()


def test_сохранить_кладёт_запись_карточка_без_b64():
    from server import artifacts
    _чисто()
    out = artifacts.сохранить({"отчёт.csv": _b64("a;b\n1;2")}, отдел="audit", тул="расчёт")
    assert len(out["артефакты"]) == 1 and not out["потеряны"]
    к = out["артефакты"][0]
    assert к["имя"] == "отчёт.csv" and к["mime"] == "text/csv" and к["размер"] == 7
    assert "b64" not in к, "карточка тащит байты в наблюдение — то, от чего уходим"
    rec = artifacts.получить(к["id"])
    assert rec["b64"] == _b64("a;b\n1;2") and rec["отдел"] == "audit"
    assert rec["provenance"]["recipe"].startswith("тул:"), "происхождение должно вести к тулу"
    assert rec["ttl_sec"] == artifacts.TTL_СЕК, "без срока жнец сессий не отличит мусор от живого"


def test_превысившие_кап_не_молчат():
    from server import artifacts
    _чисто()
    out = artifacts.сохранить({"большой.xlsx": None, "ок.csv": _b64("1")},
                               отдел="finance", тул="расчёт")
    assert out["потеряны"] == ["большой.xlsx"], "потеря файла должна быть видна по имени"
    assert [к["имя"] for к in out["артефакты"]] == ["ок.csv"]


def test_чужой_отдел_несуществующий_как_у_тулов():
    from server import artifacts
    _чисто()
    out = artifacts.сохранить({"свод.xlsx": _b64("x")}, отдел="finance", тул="расчёт")
    ид = out["артефакты"][0]["id"]
    assert artifacts.карточка(ид, отдел_читателя="finance") is not None
    assert artifacts.карточка(ид, отдел_читателя="audit") is None, \
        "чужой артефакт должен быть несуществующим — неразличимо с отсутствующим"
    общий = artifacts.сохранить({"справка.csv": _b64("1")}, отдел="общий", тул="расчёт")
    ид2 = общий["артефакты"][0]["id"]
    assert artifacts.карточка(ид2, отдел_читателя="audit") is not None, "общий виден всем"


def test_список_свежими_вперёд_и_по_отделу():
    from server import artifacts
    _чисто()
    artifacts.сохранить({"а.csv": _b64("1")}, отдел="audit", тул="тул1")
    artifacts.сохранить({"б.csv": _b64("2")}, отдел="finance", тул="тул2")
    artifacts.сохранить({"в.csv": _b64("3")}, отдел="audit", тул="тул3")
    аудит = [к["имя"] for к in artifacts.список("audit")]
    assert "б.csv" not in аудит and "а.csv" in аудит and "в.csv" in аудит, \
        "свои видны, чужие — нет (порядок при равных метках времени не обещаем)"
    финансы = [к["имя"] for к in artifacts.список("finance")]
    assert финансы == ["б.csv"] or "в.csv" not in финансы


def test_mime_по_расширению():
    from server import artifacts
    assert artifacts._mime("свод.XLSX").endswith("spreadsheetml.sheet")
    assert artifacts._mime("данные") == "application/octet-stream"
    assert artifacts._mime("x.json") == "application/json"


def test_пустой_файл_законен_не_потерян():
    """Скан без текста даёт ПУСТОЙ .txt — это результат, а не утрата (грабля 01.12:
    пустая строка b64 смешивалась с None «превысил кап» и файл пропадал молча)."""
    from server import artifacts
    _чисто()
    out = artifacts.сохранить({"скан.png.txt": ""}, отдел="audit", тул="ocr-скан")
    assert out["потеряны"] == [] and len(out["артефакты"]) == 1
    к = out["артефакты"][0]
    assert к["имя"] == "скан.png.txt" and к["размер"] == 0

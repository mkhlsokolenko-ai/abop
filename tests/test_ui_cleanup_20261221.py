# -*- coding: utf-8 -*-
"""Правки интерфейса 21.12 по слову владельца.

Настройки: разделы ниже «Наблюдаемости» убраны из меню.
Шторка навыка: семьи выбираются дропдауном (дубль «семьи» убран), поля шаблона результата —
одной строкой через запятую, контракт навыка — раскрываемый.
Рецепт: модалка ведёт по шагам, source (с подразделами) и map раскрываются по клику.
"""
from __future__ import annotations

import pathlib

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
ШАБЛОН = (КОРЕНЬ / "webapp" / "src" / "template.html").read_text(encoding="utf-8")
ОВЕРЛЕИ = (КОРЕНЬ / "webapp" / "src" / "components" / "Overlays.dc.html").read_text(encoding="utf-8")


def test_настройки_без_разделов_ниже_наблюдаемости():
    assert "ЕЩЁ · ЖИВЫЕ ВКЛАДКИ" not in ШАБЛОН
    assert "list=\"{{ legacyTabs }}\"" not in ШАБЛОН
    assert "legacyTabs:" not in ШАБЛОН


def test_семьи_навыка_дропдауном_и_без_дубля():
    assert 'aria-label="Добавить семью"' in ОВЕРЛЕИ
    assert "ov.setFamPick" in ОВЕРЛЕИ and "ov.famPickOpts" in ОВЕРЛЕИ
    assert "ef.toggle" not in ОВЕРЛЕИ
    assert ШАБЛОН.count("editFamilies:") == 1
    assert "famPickOpts:" in ШАБЛОН and "setFamPick:" in ШАБЛОН


def test_поля_шаблона_результата_строкой_через_запятую():
    assert "fieldsLine: Object.keys(props).join(', ')" in ШАБЛОН
    assert "ov.skillTpl.fieldsLine" in ОВЕРЛЕИ
    assert "list=\"{{ ov.skillTpl.fields }}\"" not in ОВЕРЛЕИ


def test_контракт_навыка_раскрываемый():
    assert "contractOpen:" in ШАБЛОН and "toggleContract:" in ШАБЛОН
    assert "ov.contractOpen" in ОВЕРЛЕИ and "ov.toggleContract" in ОВЕРЛЕИ
    assert "ov.contract.summary" in ОВЕРЛЕИ


def test_рецепт_раскрываемые_source_и_map():
    assert "recipeSrcOpen:" in ШАБЛОН and "toggleRecipeSrc:" in ШАБЛОН
    assert "recipeMapOpen:" in ШАБЛОН and "toggleRecipeMap:" in ШАБЛОН
    assert "ov.recipeSrcOpen" in ОВЕРЛЕИ and "ov.recipeMapOpen" in ОВЕРЛЕИ
    for пункт in ("Тип источника", "Адрес и доступ", "Система в реестре", "Поля источника"):
        assert пункт in ОВЕРЛЕИ, пункт
    assert "ov.mapEmpty" in ОВЕРЛЕИ
    assert "recipeMapOpen: true" in ШАБЛОН

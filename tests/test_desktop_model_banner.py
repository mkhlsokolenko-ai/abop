# -*- coding: utf-8 -*-
"""Баннер состояния модели (оболочка): сайдкар-прокси + полоса, которая молчит, пока здорова.

Сторож структурный: /api/llm/status на сервере существует с 26.09, но интерфейс его не звал —
баннер «состояние модели» из беклога §9 DEPLOY.md висел без потребителя. Здесь пиняем стык:
роут сайдкара (ошибки — данными, грабля 1.0.56), полосу в каркасе и проводку опроса.
"""
from __future__ import annotations

import re
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
APP_JS = (КОРЕНЬ / "desktop" / "ui" / "core" / "app.js").read_text(encoding="utf-8")
INDEX = (КОРЕНЬ / "desktop" / "ui" / "index.html").read_text(encoding="utf-8")
SIDECAR = (КОРЕНЬ / "desktop" / "sidecar" / "app.py").read_text(encoding="utf-8")


def test_сайдкар_проксирует_llm_status_ошибками_данными():
    m = re.search(r'@app\.get\("/api/llm-status"\)(.*?)(?=\n@app\.)', SIDECAR, re.S)
    assert m, "в сайдкаре нет корневого роута /api/llm-status"
    body = m.group(1)
    assert '/api/llm/status' in body, "прокси должен звать серверный /api/llm/status"
    assert "AbopError" in body and '"ок": False' in body, \
        "отказ ABOP — данными {ок: False, ошибка}, не FastAPI-500 (грабля 1.0.56)"


def test_полоса_модели_в_каркасе_рядом_с_апдейтером():
    assert 'id="updateBar"' in INDEX and 'id="modelBar"' in INDEX, \
        "каркас обязан иметь обе полосы: обновления и состояние модели"
    assert INDEX.index('id="updateBar"') < INDEX.index('id="modelBar"'), "модель — под полосой обновлений"


def test_баннер_молчит_когда_модель_здорова():
    assert "function renderModel(" in APP_JS and "async function проверитьМодель(" in APP_JS
    assert 'api("/api/llm-status")' in APP_JS, "опрос только через сайдкар-роут"
    # тихое состояние: полоса прячется и при отказе данных, и когда всё хорошо
    assert re.search(r"s\.ок === false", APP_JS), "отказ прокси — спрятать полосу, не пугать"
    тихо = APP_JS.count('bar.style.display = "none"')
    assert тихо >= 2, "здоровая модель и недоступный статус обязаны прятать полосу"


def test_опрос_по_минутам_и_при_возврате_в_окно():
    assert re.search(r"setInterval\(проверитьМодель, ?60000\)", APP_JS), "опрос раз в минуту"
    assert "window.addEventListener(\"focus\", проверитьМодель)" in APP_JS, \
        "возврат в окно после часа в трее — повод перепроверить состояние модели"

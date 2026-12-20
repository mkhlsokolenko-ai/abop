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
    """14.12, разворот «мокап = оболочка»: каркас рисует boot113.js, старые полосы updateBar/
    modelBar из app.js-каркаса не грузятся. Стык сайдкара остаётся живым (тест выше), кнопка
    «маршрут модели» в шапке — мокаповская (модал демо). Гвардим СТЫК, а не мёртвый DOM."""
    boot = (КОРЕНЬ / "desktop" / "ui" / "core" / "boot113.js").read_text(encoding="utf-8")
    assert 'src="core/boot113.js"' in INDEX and 'src="core/wire113.js"' in INDEX, \
        "мокап-каркас или живой слой не подключены"
    assert 'src="core/app.js"' not in INDEX, "мёртвый app.js-каркас снова грузится"
    assert "b('model'" in boot, "в шапке мокапа нет кнопки «маршрут модели»"


def test_модал_модели_витрина_без_переключателя():
    """Волна «делай что осталось» (14.12): модал «Маршрут модели» стал живой витриной
    /api/llm-status — активная модель, каскад, тариф. Выбора модели клиентом по-прежнему
    НЕТ (LLM-маршрут ABOP решает сервер): живой слой читает, но не переключает."""
    wire = (КОРЕНЬ / "desktop" / "ui" / "core" / "wire113.js").read_text(encoding="utf-8")
    assert 'api("/api/llm-status")' in wire, "витрина не тянет состояние маршрута"
    assert "Маршрут выбирает сервер" in wire, "нет честной подписи про серверный маршрут"
    assert "setmodel" not in wire, "живой слой переключает модель — маршрут решает сервер"
    assert re.search(r'connect-src[^;]*http://127\.0\.0\.1:\*', INDEX), \
        "CSP не пускает к сайдкару — живой слой не сможет спросить модель"


def test_опрос_по_минутам_и_при_возврате_в_окно():
    """Периодика живого слоя: полл входа (гость, loginModal) + полл очереди решений и прогонов
    РАЗ В МИНУТУ после входа, в том числе в фоне: свёрнутая вкладка — ровно когда нужны
    уведомления (звук, favicon, заголовок, уведомление ОС; слой 1 веб-аналогов Electron).
    Вторая периодика — проверка обновлений пути А (10 минут, слово владельца 14.12: «не вижу
    проверку обновлений в верхнем рейле»). Мигание заголовка — временный таймер до возвращения
    фокуса (чистится стопМигать13). НЕ периодика — одноразовый таймер тонкой строки
    размышления (15.12, слово владельца «шкала размышлений»): заводится на каждое бегущее
    поручение, живёт в m.tmTimer13 и чистится liveThinkStop13. Иного — нет."""
    wire = (КОРЕНЬ / "desktop" / "ui" / "core" / "wire113.js").read_text(encoding="utf-8")
    логин = wire[wire.index("function loginModal"):wire.index("async function loadThreads")]
    таймер = wire[wire.index("function liveThinkStart13"):wire.index("function liveThinkStop13")]
    мигание = wire[wire.index("function мигать13"):wire.index("function стопМигать13")]
    вне_логина = wire.replace(логин, "").replace(таймер, "").replace(мигание, "")
    assert вне_логина.count("setInterval") == 2, \
        "периодика вне логина/полла очереди/проверки обновлений — возвращайте решение владельцу"
    assert "setInterval(() => { void livePoll13(); }, 60000)" in wire, \
        "полл очереди не минутный или пропускает свёрнутую вкладку (нужны уведомления в фоне)"
    assert "setInterval(liveUiCheck13, 600000)" in wire, "проверка обновлений не режется до 10 минут"
    assert "clearInterval(liveTab13.timer)" in wire, "мигание заголовка не чистится — утечка интервала"
    assert "clearInterval(m.tmTimer13)" in wire, "таймер размышления не чистится — утечка интервалов"

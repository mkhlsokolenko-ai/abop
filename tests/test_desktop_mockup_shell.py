# -*- coding: utf-8 -*-
"""Сторож разворота «мокап = оболочка» (14.12, слово владельца: «взять мокап полностью
и прикрутить ручки там, где они есть»).

Разделение труда: boot113.js (мокап v11.3.2) рисует ВСЁ — каркас, экраны, примитивы;
wire113.js (ES-модуль) подменяет данные и действия живыми ручками сайдкара. Прежний
каркас app.js и modules/*/panel.js не грузятся. Здесь правила:

1. оболочка = мокап: index.html подключает v113.css + boot113.js + wire113.js, и НЕ грузит
   старый app.js;
2. живой слой держит все перехваты (act/send/render + экраны runs/decisions/cabinet/filterRows);
3. Граф в десктопе нет (владелец 14.12: «Граф остаётся только в полноценной веб версии»);
4. файлы оболочки в бандле есть: v113.css, boot113.js, wire113.js, vendor/pdf.js;
5. живые ручки: вход, треды, агенты, очередь решений, расход, прогоны, расписания;
6. демо-данные уходят при входе: initLive заменяет threads/A на живые.
"""
from __future__ import annotations

import re
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
UI = КОРЕНЬ / "desktop" / "ui"
INDEX = (UI / "index.html").read_text(encoding="utf-8")
WIRE = (UI / "core" / "wire113.js").read_text(encoding="utf-8")
BOOT = (UI / "core" / "boot113.js").read_text(encoding="utf-8")


def test_оболочка_мокапа_подключена_целиком():
    assert 'href="core/v113.css"' in INDEX, "нет стилей мокапа"
    assert 'src="core/boot113.js"' in INDEX, "нет каркаса мокапа"
    assert '<script type="module" src="core/wire113.js">' in INDEX, "живой слой не модуль"
    assert 'src="core/app.js"' not in INDEX, "старый app.js-каркас не должен грузиться"
    assert 'src="core/vendor/pdf.js"' in INDEX, "PDF-экспорт мокапа без jsPDF"


def test_файлы_оболочки_в_бандле():
    for п in ("core/v113.css", "core/boot113.js", "core/wire113.js", "core/vendor/pdf.js"):
        assert (UI / п).exists(), "нет файла оболочки: " + п
        assert (UI / п).stat().st_size > 1000, "файл оболочки подозрительно мал: " + п


def test_живой_слой_держит_все_перехваты():
    for перехват in (
        "const superAct = act",          # роутер: наши действия раньше мокапа
        "send = liveSend",               # отправка стримом
        "const superRender = render",    # живые числа поверх мокаповского рендера
        "const superRunsList13 = runsList13",      # журнал прогонов
        "const superDecisions13 = decisions13",    # решения
        "const superCabinet13 = cabinet13",        # кабинет
        "const superFilterRows = filterRows",      # результаты
    ):
        assert перехват in WIRE, "живой слой потерял перехват: " + перехват


def test_графа_в_десктопе_нет():
    """Владелец 14.12: «Граф — только в полноценной веб версии платформы управления»."""
    for имя, текст in (("boot113.js", BOOT), ("wire113.js", WIRE), ("index.html", INDEX)):
        assert "graphlens" not in текст, имя + " снова знает про Граф"
        assert "Граф" not in текст or имя != "wire113.js", "живой слой упоминает Граф"


def test_живые_ручки_обвязаны():
    for ручка in (
        '"/api/auth/me"', "/api/auth/login",
        'M + "/threads"',                 # треды и история — через общий префикс чата
        'M + "/abop-agents"',             # карточки живых агентов
        '"/api/modules/decisions/queue',
        '"/api/modules/runs/spend"',
        '"/api/modules/runs/list',
        '"/api/modules/agents/schedules"',
        '"/api/modules/runs/item/"',
        '"/api/modules/runs/origin/"',
        "/decide",
    ):
        assert ручка in WIRE, "живой слой не звонит: " + ручка


def test_вход_и_демо_уходят():
    assert "initLive" in WIRE and "loginModal" in WIRE, "нет живого входа"
    assert "loadThreads" in WIRE and "threads = " in WIRE, "демо-треды не заменяются живыми"
    assert "A.length = 0" in WIRE, "демо-агенты не заменяются живыми"


def test_csp_пускает_к_сайдкару():
    assert re.search(r"connect-src[^;\"]*127\.0\.0\.1:\*", INDEX), \
        "CSP не пускает живой слой к сайдкару"
    assert re.search(r"script-src[^;\"]*'self'", INDEX), "CSP разболтан: чужие скрипты"


def test_стрим_разбирается_по_событиям():
    """SSE живого чата: события режутся по пустой строке, прирост — полем delta (грабля
    14.12: парсинг всего буфера на каждом chunk давал дубль «ООКОК»)."""
    assert 'buf.indexOf("\\n\\n")' in WIRE, "события не режутся по пустой строке"
    assert 'buf = buf.slice(i + 2)' in WIRE, "обработанное событие не покидает буфер"
    assert 'd["delta"]' in WIRE, "ответ собирается не по приросту delta"

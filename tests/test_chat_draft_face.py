# -*- coding: utf-8 -*-
"""Черновик лица чата — репорт владельца 02.12 (вечер), четыре просьбы:

1. вложения живут В СТРОКЕ ЗАПРОСА, как в обычных чатах: файл приложен к сообщению
   и уходит в контекст только при отправке; число файлов не ограничено;
2. HITL-полоса сворачивается до ОДНОЙ оранжевой строки (счётчик, отдел, «подтвердить
   все», «отменить все», раскрытие списка) и не отжимает разговор;
3. перечень чатов вдвое шире: было 202px — «непонятно, что там написано»;
4. кнопка «Открыть» у скачанного файла: класс .toast-act (стиль существовал, JS его
   не вешал) и реджект run() не молчит.
"""
from __future__ import annotations

import re
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
ПАНЕЛЬ = КОРЕНЬ / "desktop" / "ui" / "modules" / "chat" / "panel.js"
APP = КОРЕНЬ / "desktop" / "ui" / "core" / "app.js"
CSS = КОРЕНЬ / "desktop" / "ui" / "core" / "abop.css"
THEME = КОРЕНЬ / "desktop" / "ui" / "core" / "theme.css"


def test_вложения_черновиком_уходят_с_сообщением():
    """Файл прикладывается к СООБЩЕНИЮ (чипы у строки ввода), в контекст — только при
    отправке. Все три входа (кнопка 📎, скрепка в панели, бросок в окно) идут в черновик;
    sendFromInput сначала поднимает файлы, потом текст; сбой приложения = сообщение не уходит."""
    js = ПАНЕЛЬ.read_text(encoding="utf-8")
    for литерал in (
        'let staged = [];',
        "function stageFiles(",          # приём в черновик, дедуп по имени+размеру
        "async function flushStaged(",  # отправка: файлы → контекст, потом текст
        'id="staged"',                  # чипы у строки ввода
        'id="attBtn"',                  # скрепка в строке запроса
        "stageFiles([...e.target.files])",          # выбор файлов (мультивыбор)
        "if (fs.length) stageFiles(fs);",           # бросок в окно — тоже черновик
        "closeDrawer(); stageFiles([...e.target.files])",  # шторка «Вложения» — тоже
        'multiple style="display:none"',            # лимита на число файлов нет
    ):
        assert литерал in js, "нет: " + литерал
    assert "await flushStaged()" in js, "отправка не поднимает черновик до текста"
    assert 'return !!(r && r.ok);' in js, "attachFile не сообщает успех — flushStaged слеп"
    # сброс черновика при смене разговора: чужие файлы не должны уехать в новый тред
    assert re.search(r"kbFiles = \[\]; staged = \[\]; renderStaged\(\);", js), "черновик пережил смену чата"
    # старый путь «бросил — сразу в контекст» умер
    блок_броска = js.split('sec.addEventListener("drop"')[1].split("});")[0]
    assert "attachFile" not in блок_броска, "бросок файла всё ещё уходит в контекст напрямую"


def test_hitl_полоса_сворачивается_до_одной_строки():
    """Оранжевая полоса: одна строка со счётчиком и отделом, «Подтвердить все…»,
    «Отменить все…» и кнопка раскрытия; список — только в развёрнутом виде."""
    js = ПАНЕЛЬ.read_text(encoding="utf-8")
    assert "let hitlOpen = false;" in js, "нет состояния свёрнутости (по умолчанию — строка)"
    assert 'id="hqFold"' in js, "нет кнопки раскрытия списка"
    assert 'id="hqAllNo"' in js, "нет «Отменить все»"
    assert "${hitlOpen ? " in js, "список не спрятан за свёрнутой полосой"
    assert "Требуют вашего подтверждения" not in js, "старый длинный заголовок вернулся"
    assert "Требуют подтверждения · <b>${видно.length}</b>" in js, "цифра счётчика не жирная"
    свёрнуто = js.split("🛡 Требуют подтверждения")[1].split("</div></div>`")[0]
    assert "hqOk" not in свёрнуто.split('id="hqFold"')[0], "кнопки заявок торчат в свёрнутой голове"


def test_перечень_чатов_живёт_в_рейле():
    """v11.3: колонка чатов внутри экрана снесена — «Недавние чаты» (chBlock13 мокапа)
    живут в рейле каркаса, полный список — в панели «Все чаты» (#chats13). Слоты на месте,
    классы мокапа использует модуль, старой колонки в CSS больше нет."""
    index = (КОРЕНЬ / "desktop" / "ui" / "index.html").read_text(encoding="utf-8")
    assert 'id="chBlockSlot"' in index, "в рейле нет слота под «Недавние чаты»"
    js = ПАНЕЛЬ.read_text(encoding="utf-8")
    assert "chBlockSlot" in js and "chBlock" in js, "модуль не строит блок чатов в рейле"
    assert "chats13" in js, "нет панели «Все чаты»"
    assert "chOpen13" in js, "нет раскрытия списка"
    css = CSS.read_text(encoding="utf-8")
    assert ".treads" not in css, "мёртвая колонка чатов осталась в CSS"


def test_кнопка_открытия_файла_одета_и_жива():
    """Стиль кнопки действия тоста существовал в CSS (.toast-act), но JS вешал голый
    <button> — «отличается по дизайну». Реджект async run() улетал в никуда — «не работает»."""
    js = APP.read_text(encoding="utf-8")
    assert '<button type="button" class="toast-act">' in js, "кнопка действия тоста без класса .toast-act"
    assert "Promise.resolve(opts.action.run()).catch" in js, "реджект run() молчит"
    файлТост = js.split("export function fileToast")[1].split("export")[0]
    assert "revealFile" in файлТост and "Файл сохранён: " in файлТост, \
        "нет запасных путей, когда openFile спалится целиком"


def test_стили_черновика_есть():
    css = THEME.read_text(encoding="utf-8")
    assert ".staged-chip" in css, "чипы черновика без стилей"

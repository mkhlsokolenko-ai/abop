# -*- coding: utf-8 -*-
"""Премиум-слой десктопа и совпадение формы с вебом.

Владелец: «более красивое и современное… полное совпадение по цветам и формам с вебом, но надо прям
премиум». Премиум здесь — не украшение, а последовательность: одна шкала форм, один источник света
на стекле, один вид маршрута в вебе и десктопе. Разъезжается это молча, поэтому правила закреплены:

1. шкала форм и кромка света объявлены темой, а не расставлены по месту в разметке;
2. кромка/градиент поверхности есть в ОБЕИХ темах — на белом фоне блик в 7% не виден, и поверхность
   в светлой теме выглядела бы плоской;
3. раздел в рейле — строка маршрута (плашка знака, подпись, полоса слева), как в навигации веба;
4. свёрнутый рейл переживает перезапуск: это выбор человека, а не состояние по умолчанию;
5. знак ABOP один в десктопе, тонком клиенте и вебе: маскот владельца (assets/brand/mascot.png).
"""
from __future__ import annotations

import base64
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ЭТАЛОН = (ROOT / "desktop" / "ui" / "core" / "abop.css").read_text(encoding="utf-8")
THEME = (ROOT / "desktop" / "ui" / "core" / "theme.css").read_text(encoding="utf-8")
APP = (ROOT / "desktop" / "ui" / "core" / "app.js").read_text(encoding="utf-8")
APE = (ROOT / "desktop" / "ui" / "core" / "ape.js").read_text(encoding="utf-8")
SHELL = (ROOT / "desktop" / "ui" / "index.html").read_text(encoding="utf-8")
WEB = (ROOT / "webapp" / "src" / "template.html").read_text(encoding="utf-8")


def test_шкала_форм_объявлена_темой():
    for t in ("--r-xs", "--r-sm", "--r-md", "--r-lg", "--r-xl", "--r-pill"):
        assert t + ":" in THEME, f"в теме нет ступени формы {t}"
    for cls in (".btn", ".dcard", ".ape-modal", ".ape-card"):
        block = THEME.split(cls + " {")[1].split("}")[0]
        assert "var(--r-" in block, f"{cls} держит радиус литералом, а не ступенью шкалы"


def test_кромка_света_есть_в_обеих_темах():
    """Один и тот же токен в тёмной и светлой: иначе половина поверхностей теряет объём."""
    for t in ("--edge:", "--panel-grad:", "--shadow-3:", "--sel:"):
        assert THEME.count(t) >= 2, f"{t} объявлен только в одной теме"


def test_раздел_рейла_повторяет_маршрут_веба():
    nav = THEME.split(".navitem {")[1].split("}")[0]
    assert "border-left" in nav and "border-radius: 0 var(--r-md)" in nav, \
        "у раздела нет полосы слева и скругления только справа — это форма навигации веба"
    on = THEME.split(".navitem.on {")[1].split("}")[0]
    assert "accent" in on, "текущий раздел не выделен акцентом"
    assert 'class="navitem' in APP, "рейл не использует общий рецепт"
    # в вебе та же форма: полоса слева и скругление справа
    assert "border-left: 3px solid" in WEB and "border-radius: 0 10px 10px 0" in WEB, \
        "форма навигации веба изменилась — десктоп нужно привести к ней заново"


def test_свёрнутый_рейл_запоминается():
    """14.12, разворот «мокап = оболочка»: сворот рейла делает сам мокап (boot113: fold →
    body.closed), а живой слой сохраняет выбор человека (abop113.railClosed) и применяет
    его при старте. Старые railFold/ape_rail_min из app.js-каркаса не грузятся."""
    boot = (ROOT / "desktop" / "ui" / "core" / "boot113.js").read_text(encoding="utf-8")
    assert "case 'fold'" in boot and "classList.toggle" in boot, "мокап не сворачивает рейл"
    wire = (ROOT / "desktop" / "ui" / "core" / "wire113.js").read_text(encoding="utf-8")
    assert "abop113.railClosed" in wire, "выбор человека не сохраняется"
    assert wire.count("abop113.railClosed") >= 2, "состояние не применяется при старте"
    assert 'id="railFold"' not in SHELL, "мёртвый переключатель app.js-каркаса вернулся в index.html"


def test_знак_совпадает_с_вебом():
    """21.12, слово владельца «поменяй везде иконку ABOP в левом верхнем углу на нового маскота»:
    знак — картинка. Десктоп, тонкий клиент (каркас boot113) и запасной каркас (ape.js) берут один
    файл; веб вшивает те же байты в бандл (data:) — расхождение молчащей копии исключено."""
    mascot = ROOT / "desktop" / "ui" / "assets" / "brand" / "mascot.png"
    байты = mascot.read_bytes()
    assert байты[:8] == b"\x89PNG\r\n\x1a\n", "файл маскота не PNG"
    logo = APE.split("export function apeLogo")[1][:600]
    assert "assets/brand/mascot.png" in logo and "<svg" not in logo, "запасной каркас рисует старого робота"
    boot = (ROOT / "desktop" / "ui" / "core" / "boot113.js").read_text(encoding="utf-8")
    assert "assets/brand/mascot.png" in boot, "каркас (boot113) не берёт маскота"
    css = (ROOT / "desktop" / "ui" / "core" / "v113.css").read_text(encoding="utf-8")
    assert ".brand #apeLogo img" in css, "размер знака задан только для svg"
    b64 = base64.b64encode(байты).decode("ascii")
    assert 'src="data:image/png;base64,' + b64 + '"' in WEB, "веб показывает не те байты, что десктоп"


def test_учётная_запись_не_занимает_шапку():
    """Имя, почта и «Выйти» в строку съедали треть шапки; теперь плашка с инициалами и диалог."""
    box = APP.split("function renderAuthBox(me)")[1].split("} else if (me.busy)")[0]
    assert 'id="meBtn"' in box, "нет компактной плашки учётной записи"
    assert "logoutBtn" in APP and "Выйти из ABOP" in APP, "выход пропал вовсе"
    assert re.search(r"ini\b", box), "в плашке нет инициалов"

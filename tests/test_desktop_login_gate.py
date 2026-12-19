# -*- coding: utf-8 -*-
"""Сторож врат входа тонкого клиента (слово владельца 17.12: «без входа можно прокликать все
вкладки… надо сделать»; журнал решений DEPLOY.md 2026-12-17).

Без входа оболочка размыта и не кликается (inert), поверх — плашка «Вы не авторизованы» +
«Войти»; диалог входа открывается над вратами. 18.12 врата выпали из рабочего дерева: те же
файлы перезаписал коммит F09 из другой копии (остались только в бэкап-патче) — на прод уехал
клиент без врат. Поведение вживую проверяет `_deck_tmp/gate13_check.py` (Playwright, 16
проверок); здесь — что элементы врат на месте.
"""
from __future__ import annotations

import re
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
UI = КОРЕНЬ / "desktop" / "ui"
WIRE = (UI / "core" / "wire113.js").read_text(encoding="utf-8")
CSS = (UI / "core" / "v113.css").read_text(encoding="utf-8")


def _тело_функции(имя: str) -> str:
    """Исходник функции от её заголовка до следующей функции уровня модуля."""
    начало = WIRE.index(f"function {имя}(")
    концы = [к for к in (WIRE.find("\nasync function ", начало + 1),
                         WIRE.find("\nfunction ", начало + 1)) if к != -1]
    return WIRE[начало:min(концы) if концы else len(WIRE)]


def test_оболочка_за_вратами_размыта_и_не_кликается():
    правило = re.search(r"body\.gate13 #app,body\.gate13 #edge14\{([^}]*)\}", CSS)
    assert правило, "нет правила оболочки за вратами (v113.css)"
    тело = правило.group(1)
    assert re.search(r"filter:blur\(", тело), "оболочка без входа не размыта"
    assert "pointer-events:none" in тело, "оболочка без входа кликается"
    assert re.search(r"#gate13\{[^}]*position:fixed;inset:0", CSS), "плашка врат не перекрывает экран"
    assert "body.gate13 #gate13{display:flex}" in CSS, "плашка врат не показывается"


def test_плашка_врат_предлагает_войти():
    gate = _тело_функции("gate13")
    assert "Вы не авторизованы" in gate, "нет плашки «Вы не авторизованы»"
    assert 'id="gateLogin13"' in gate and "loginModal()" in gate, "кнопка «Войти» не открывает вход"
    assert ".inert = !!on" in gate, "оболочка за вратами не inert"


def test_гость_стартует_за_вратами_вошедший_нет():
    init = _тело_функции("initLive")
    assert re.search(r"if \(!me\.authed\) \{ gate13\(true\);", init), "гость стартует без врат"
    assert re.search(r"^\s*gate13\(false\);", init, re.M), "врата не снимаются после входа"
    # сессия умерла посреди работы (401): тихая перепроверка возвращает врата, а не пустой экран
    assert re.search(r"if \(ME && !ME\.authed\) \{ gate13\(true\);", WIRE), "401 не возвращает врата"


def test_закрытие_диалога_без_входа_уводит_вкладку_только_в_вебе():
    assert WIRE.count("loginDlg13 = true;") == 1, "диалог входа не помечен"
    закрытие = re.search(r'modal\.addEventListener\("close", \(\) => \{(.*?)\n\}\);', WIRE, re.S)
    assert закрытие, "нет обработчика закрытия диалога входа"
    тело = закрытие.group(1)
    assert "WEB && !(ME && ME.authed)" in тело, "вкладку закрывает не только веб и без проверки входа"
    assert "window.close()" in тело


def test_вход_только_учёткой_организации():
    """Слово владельца 19.12: «перевести всех на кейлок АБОП». Десктопная ветка диалога входа
    звала PKCE-ручку сайдкара (POST /api/auth/login — курсовой Keycloak, GitHub); организационный
    вход жил в ядре app.js, которого живая оболочка v11.3 не грузит. Теперь форма одна на веб и
    десктоп: логин и пароль учётной записи организации, PKCE-окна в оболочке нет."""
    диалог = _тело_функции("loginModal")
    assert 'api("/api/auth/org-login"' in диалог, "десктопный вход идёт мимо учётной записи организации"
    assert "/api/auth/login" not in диалог.replace("/api/auth/org-login", ""), \
        "в диалоге входа остался PKCE-вход сайдкара (курсовой Keycloak)"
    assert "setInterval" not in диалог, "диалог входа снова поллит сайдкар в ожидании PKCE-окна"

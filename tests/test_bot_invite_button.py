# -*- coding: utf-8 -*-
"""BOT_REDESIGN §9.7: кнопка «Пригласить в бота» и статус привязки в карточке пользователя веб-платформы.
Исходник — webapp/src/template.html; сборка — webapp/index.html (пересобирать: python webapp/build.py build)."""
import io
import os

ROOT = os.path.join(os.path.dirname(__file__), "..", "webapp")


def _read(p):
    return io.open(os.path.join(ROOT, *p.split("/")), encoding="utf-8").read()


def test_кнопка_пригласить_в_бота_в_карточке():
    t = _read("src/template.html")
    assert "Пригласить в бота" in t and "Выслать заново" in t, "нет кнопки приглашения в бота в карточке"
    assert "accBotNote" in t and "accBotBtn" in t and "inviteBot" in t, "нет привязок статуса/кнопки приглашения"
    assert "'/api/bot/invites'" in t and "method: 'POST'" in t and "JSON.stringify({ sub: d.id })" in t, \
        "кнопка должна звать POST /api/bot/invites с sub карточки"
    assert "loadBotInvites()" in t and "botInvites" in t and "привязки" in t and "приглашения" in t, \
        "статус привязки/приглашения не читается из GET /api/bot/invites"
    assert "accBotLink" in t and "почта не ушла" in t, "при отказе почты ссылка приглашения не показывается"
    # статус подтягивается вместе с админкой и при открытии карточки
    i = t.index("loadAdmin() {")
    assert "loadBotInvites();" in t[i:t.index("loadMcp()", i)], "loadAdmin не обновляет приглашения бота"
    j = t.index("openAccess(uid) {")
    assert "loadBotInvites();" in t[j:j + 700], "открытие карточки не обновляет статус привязки"


def test_fail_closed_область_карты_в_сборке():
    t = _read("src/template.html")
    i = t.index("procArea() {")
    assert "|| '';" in t[i:i + 400] and "|| '*';" not in t[i:i + 400], \
        "procArea без отдела должен возвращать общую область «», а не «*» (fail-closed 17.12)"


def test_сборка_несёт_кнопку_бота():
    b = _read("index.html")
    assert "Пригласить в бота" in b and "inviteBot" in b and "accBotNote" in b, \
        "webapp/index.html не пересобран (python webapp/build.py build)"

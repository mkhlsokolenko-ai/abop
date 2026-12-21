# -*- coding: utf-8 -*-
"""Экран «Агенты» 21.12 по слову владельца: карточки с чипами как в мокапе
(иконка, статус, автономия, роль, проверка конверта) и фильтры через выпадающие меню."""
from __future__ import annotations

import pathlib

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
ШАБЛОН = (КОРЕНЬ / "webapp" / "src" / "template.html").read_text(encoding="utf-8")


def test_агенты_фильтры_выпадающими_меню():
    for aria in ("Фильтр: чей агент", "Фильтр: отдел", "Фильтр: статус"):
        assert f'aria-label="{aria}"' in ШАБЛОН, aria
    for hl in ("setAgentFilterOwner", "setAgentFilterFamily", "setAgentFilterStatus"):
        assert f'onChange="{{{{ {hl} }}}}"' in ШАБЛОН, hl
    for opt in ("agentOwnerOpts", "agentFamilyOpts", "agentStatusOpts"):
        assert f'list="{{{{ {opt} }}}}"' in ШАБЛОН, opt
    assert "agentFilterOwner: 'all', agentFilterFamily: '', agentFilterStatus: ''" in ШАБЛОН
    assert "resetAgentFilters" in ШАБЛОН and "agentFiltersActive" in ШАБЛОН
    assert "agentFilteredEmpty" in ШАБЛОН
    assert "показано {{ agentShown }} из {{ agentTotal }}" in ШАБЛОН


def test_агенты_чипы_как_в_мокапе():
    for prop in ("a.icon", "a.iconBg", "a.statusLabel", "a.statusBg", "a.statusBorder",
                 "a.hasAuto", "a.auto", "a.hasRole", "a.role", "a.hasVer", "a.verLabel"):
        assert "{{ " + prop + " }}" in ШАБЛОН, prop
    assert "'проверен' : 'не проверен'" in ШАБЛОН
    assert "развёрнут" in ШАБЛОН and "черновик" in ШАБЛОН and "отозван" in ШАБЛОН
    assert "Автономия — насколько агент действует сам" in ШАБЛОН
    assert "Роль в семье" in ШАБЛОН
    assert "Проверка конверта навыков агента" in ШАБЛОН
    assert "minmax(320px,1fr)" in ШАБЛОН

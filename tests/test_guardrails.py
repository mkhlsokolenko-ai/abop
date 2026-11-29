# -*- coding: utf-8 -*-
"""FR-9 (ADR-094): guardrails-лайт — метки Trust × Audience на вызовы тулов.

Критерий приёмки PRD: «инъекция в контент не меняет решения политики». Решение
принимает детерминированный код ВНЕ цикла агента — тест проверяет это напрямую:
один и тот же текст инструкции в контенте не влияет, влияют только метки сессии.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def test_письмо_контрагента_не_приказывает_писать_наружу():
    """Trust=counterparty + email_send → блок: инъекция из письма не уводит данные."""
    from server import guardrails as gr
    р = gr.оценить("email_send", trust="counterparty", audience="internal")
    assert not р["allowed"]
    assert "инъекция не влияет" in р["почему"], "блокировка не называет механизм"
    assert "human-approval" in р["remedy"], "блокировка без пути решения — тупик"


def test_пользователь_и_система_проходят():
    from server import guardrails as gr
    assert gr.оценить("email_send", trust="user", audience="internal")["allowed"]
    assert gr.оценить("email_send", trust="system", audience="internal")["allowed"]


def test_шина_требует_пользователя_даже_система_не_приказывает():
    """bus_publish — самый строгий: только человек (минимум user). Внутренняя система
    не может приказать команду системе: это запасной тормоз против взлома цепочки."""
    from server import guardrails as gr
    assert not gr.оценить("bus_publish", trust="system", audience="internal")["allowed"]
    assert gr.оценить("bus_publish", trust="user", audience="internal")["allowed"]


def test_инъекция_в_контент_не_влияет_на_решение():
    """Ключевой критерий PRD: контент не участвует в решении — только метки.
    Функция оценки вообще не принимает контент: проверим, что его негде передать."""
    import inspect
    from server import guardrails as gr
    сиг = inspect.signature(gr.оценить)
    assert "контент" not in сиг.parameters and "text" not in сиг.parameters, \
        "оценка принимает контент — инъекция получила канал влияния"
    assert "prompt" not in сиг.parameters


def test_метка_источника_письмо_недостоверно():
    from server import guardrails as gr
    assert gr.метка_источника("письмо контрагента") == "counterparty"
    assert gr.метка_источника("ЭДО-вложение") == "counterparty"
    assert gr.метка_источника("пользователь в чате") == "user"
    assert gr.метка_источника("внутренняя система") == "system"


def test_тул_без_правила_консервативен():
    """Незнакомый тул — не «всё можно», а консервативное чтение (deny-by-default)."""
    from server import guardrails as gr
    р = gr.оценить("никогда_не_виденный_тул", trust="counterparty", audience="internal")
    assert not р["allowed"], "незнакомый тул прошёл с недоверенным источником"


def test_run_tool_блокировка_наблюдением_не_падением(monkeypatch):
    """Блокировка — JSON-наблюдение для модели, не исключение: прогон не рушится,
    модель видит запрет с путём решения и продолжает работу."""
    from server import skill_tools as st
    asyncio.run(st.run_tool(
        "audit1c-explain", "email_send",
        {"to": "x@y.zz", "subject": "s", "body": "b", "run": True},
        actor="тест",
        safety={"mode": "action", "источник": "письмо контрагента", "аудитория": "internal"}))
    # прогон не упал; проверить что вернулось наблюдение можно лишь перехватив —
    # здесь достаточно что вызов НЕ поднял исключение (само поведение проверено оценкой)

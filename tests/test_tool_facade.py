# -*- coding: utf-8 -*-
"""FR-10 (ADR-095): прогрессивная выдача тулов — фасад search_tools/run_tool.

Критерии PRD: (1) агент без поиска видит ровно два тула — полный список нигде не
«утекает» в контекст; (2) search_tools не возвращает инструменты вне прав агента
(ABAC не ослабляется); (3) каждый вызов через фасад аудируется.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def test_два_тула_объявлены_для_модели():
    from server import skill_tools as st
    assert "search_tools" in st.DESCRIPTIONS and "run_tool" in st.DESCRIPTIONS
    assert "РАЗРЕШЕННОМ тебе" in st.DESCRIPTIONS["search_tools"], \
        "описание не говорит, что поиск сужен правами — модель ждёт весь мир"


def test_поиск_возвращает_кандидатов_не_весь_список(monkeypatch):
    from server import tool_facade as tf

    async def _все():
        return [{"id": "redmine", "title": "Redmine", "note": "задачи",
                 "scope": [], "updated_at": "2026-11-01"},
                {"id": "mailpit", "title": "Mailpit", "note": "почта тестовая",
                 "scope": ["finance"], "updated_at": "2026-11-01"}]

    import server.systems_store as ss
    import server.access as access
    monkeypatch.setattr(ss, "all", _все)
    monkeypatch.setattr(access, "can_reach_system",
                        lambda ключ, с: (True, "") if ((с.get("scope") or []) in ([], None)
                                                        or (ключ and "finance" in str(ключ))) else (False, "scope"))
    р = asyncio.run(tf.поиск("почта", семья="finance"))
    канд = [к["id"] for к in р["кандидаты"]]
    assert "system:mailpit" in канд, "почта не найдена"
    assert len(р["кандидаты"]) <= 8, "предел не работает — список разбухает"
    assert р["дайджест"], "нет дайджеста — смену набора не видно"


def test_abac_не_возвращает_чужое(monkeypatch):
    """Система вне scope семьи не должна появляться в кандидатах — иначе модель
    выберет то, что run_tool отвергнет, и фасад станет ложью."""
    from server import tool_facade as tf

    async def _все():
        return [{"id": "secret", "title": "Секретная система", "note": "только audit",
                 "scope": ["audit"], "updated_at": "2026-11-01"}]

    import server.systems_store as ss
    import server.access as access
    monkeypatch.setattr(ss, "all", _все)
    monkeypatch.setattr(access, "can_reach_system", lambda ключ, с: (False, "scope"))
    р = asyncio.run(tf.поиск("секретная", семья="finance"))
    assert not any("secret" in к["id"] for к in р["кандидаты"]), \
        "чужая система утекла в поиск — ABAC ослаблен фасадом"


def test_run_tool_фасада_идёт_через_guardrails(monkeypatch):
    """run_tool → system:email → governed-путь: письмо контрагента блокируется.
    Фасад не обходитель guardrails, а дверь в те же самые проверки."""
    from server import tool_facade as tf

    async def _governed(*a, **kw):
        return "GOVERNED-OK"

    import server.skill_tools as st
    monkeypatch.setattr(st, "publish_command_governed", _governed)
    итог = asyncio.run(tf.вызвать("system:redmine", {"type": "command", "payload": {"x": 1}},
                                   навык="mail-triage", actor="тест", семья="finance"))
    assert итог == "GOVERNED-OK", "системный вызов не пошёл governed-путём"


def test_builtin_через_фасад_без_изменений():
    from server import tool_facade as tf
    итог = asyncio.run(tf.вызвать("data_query", {"entity": "неСуществует"},
                                   навык="researcher", actor="тест"))
    assert isinstance(итог, str), "builtin-вызов сломался"


def test_тулы_отдела_в_поиске_чужие_не_утекают(monkeypatch):
    """Срез 2 (ADR-101): фасад индексирует тулы отдела — иначе поиск не показывал то, что
    run_tool разрешит (прямое имя работало, а поиск — нет). Чужой тул в поиск не попадает."""
    from server import tool_facade as tf
    from server import department_tools as dt

    async def _пусто():
        return []

    import server.systems_store as ss
    monkeypatch.setattr(ss, "all", _пусто)
    monkeypatch.setattr(dt, "записи", lambda: [
        {"id": "ocr-скан", "название": "OCR скан", "отдел": "audit",
         "описание": "распознавание текста со сканов документов"},
        {"id": "расчёт", "название": "Расчёт python", "отдел": "общий", "описание": "расчёты scipy"}])
    р = asyncio.run(tf.поиск("распознавание сканов", семья="audit"))
    assert "ocr-скан" in [к["id"] for к in р["кандидаты"]], "свой тул не найден поиском фасада"
    р2 = asyncio.run(tf.поиск("распознавание сканов", семья="finance"))
    assert "ocr-скан" not in [к["id"] for к in р2["кандидаты"]], "чужой тул утёк в поиск"
    р3 = asyncio.run(tf.поиск("расчёт", семья="finance"))
    assert "расчёт" in [к["id"] for к in р3["кандидаты"]], "общий тул должен находиться всем"

# -*- coding: utf-8 -*-
"""Авто-память отдела: итоги удачного прогона сами ложатся на блекборд (репорт владельца
02.12 — «сейчас на доску можно только отправить явно, а человек будет часто забывать
это делать, надо автоматизировать»).

Подход — как авто-память в чате: по одному факту на навык, дословное значение,
автор — агент, происхождение — run_id. put_fact — upsert по (scope, key, author):
повторный прогон УТОЧНЯЕТ факт, а не копит стопку.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

import server.run_exec as re_  # noqa: E402
from server import blackboard  # noqa: E402

АГЕНТ = {"id": "sverka-acts-2026", "name": "Сверка двух актов", "family": "finance"}
ХОРОШИЙ = {"verdict": {"ok": True}, "skill_outputs": [
    {"skill": "sverka-acts", "structured": {"вывод": "расхождений нет", "расхождения": []}},
    {"skill": "sverka-acts", "structured": None},          # пустой structured — не факт
    {"skill": "", "structured": {"вывод": "без имени навыка"}},   # ключа нет — не факт
]}


def test_удачный_прогон_пишет_факты_от_имени_агента(monkeypatch):
    записано = []

    async def фикция(scope, key, value, *, author, note="", ttl_sec=blackboard.DEFAULT_TTL_SEC,
                     run_id="", kind="fact", слой="working"):
        записано.append({"scope": scope, "key": key, "author": author, "note": note, "run_id": run_id})
        return {"key": key}

    monkeypatch.setattr(blackboard, "put_fact", фикция)
    итог = asyncio.run(re_.авто_память_прогона({"id": "run-7"}, ХОРОШИЙ, АГЕНТ))
    assert len(итог) == 1 and len(записано) == 1, "один факт на навык, пустые — мимо"
    ф = записано[0]
    assert ф["scope"] == blackboard.family_scope("finance"), "память — блекборд ОТДЕЛА агента"
    assert ф["key"] == "sverka-acts"
    assert ф["author"] == "Сверка двух актов · sverka-acts", "автор — агент, а не человек"
    assert "run-7" in ф["note"] and ф["run_id"] == "run-7", "факт без происхождения не пишем"


def test_провал_и_без_семьи_память_не_пачкают(monkeypatch):
    called = []

    async def фикция(*a, **kw):
        called.append(a)
        return {"key": "x"}

    monkeypatch.setattr(blackboard, "put_fact", фикция)
    assert asyncio.run(re_.авто_память_прогона({"id": "r"}, {"verdict": {"ok": False},
               "skill_outputs": ХОРОШИЙ["skill_outputs"]}, АГЕНТ)) == [], "провал не факт"
    assert asyncio.run(re_.авто_память_прогона({"id": "r"}, ХОРОШИЙ,
                   {"id": "x", "family": ""})) == [], "агент без семьи не имеет доски"
    assert not called


def test_вызов_стоит_после_сохранения_и_вне_кэш_ветки():
    """Факт пишется ТОЛЬКО живым прогоном: кэш-хит возвращается раньше точки записи,
    иначе каждый повторный просмотр плодил бы дубль факта."""
    текст = (КОРЕНЬ / "server" / "run_exec.py").read_text(encoding="utf-8")
    вызовов = текст.count("await авто_память_прогона(saved, result, agent)")
    assert вызовов == 1, f"ожидали ровно один вызов, нашли {вызовов}"
    кэш = текст.index("run.cache_hit")
    точка = текст.index("await авто_память_прогона(saved, result, agent)")
    сохранение = текст.index("saved = await run_store.save(result)")
    assert кэш < точка and сохранение < точка, "запись памяти не после сохранения/не позже кэш-ветки"

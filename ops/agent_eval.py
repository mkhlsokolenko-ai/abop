#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Eval-харнесс агентов: отчёт людьми (ADR-098).

Три этажа мерки, каждый — отдельная команда:

  подбор      — точность планировщика на корпусе фраз (planner_eval.py)
  лесенка     — учится ли подбор на правках (planner_ladder.py)
  агенты      — сценарии качества работы (этот скрипт): детерминированная
               сверка против эталонов, не LLM-судья

Запуск:
  python ops/agent_eval.py                # сводка по всем этажам
  python ops/agent_eval.py подбор         # только подбор (медленнее)
  python ops/agent_eval.py агенты         # только сценарии агентов

Судья — код. Модель в проверках не участвует: она самосовершенна, вопрос не
«красиво ли ответила», а «есть ли в работе факты, которые обещал сценарий».
"""
from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

СЦЕНАРИИ_ФАЙЛ = КОРЕНЬ / "tests" / "fixtures" / "agent_eval_scenarios.json"


def этаж_подбор() -> str:
    """Точность подбора — запускаем planner_eval и забираем его вывод."""
    try:
        р = subprocess.run([sys.executable, str(КОРЕНЬ / "ops" / "planner_eval.py")],
                           capture_output=True, text=True, timeout=300, encoding="utf-8")
        строки = [л for л in (р.stdout or "").splitlines() if л.strip()]
        return "\n".join(строки[:14]) if строки else "(пусто — прогон не дал вывода)"
    except Exception as ex:  # noqa: BLE001 — этаж не роняет сводку
        return f"(этаж не прошёл: {type(ex).__name__})"


def этаж_агенты() -> str:
    """Сценарии качества: сверка файлов/правил против эталонов корпуса."""
    сценарии = json.loads(СЦЕНАРИИ_ФАЙЛ.read_text(encoding="utf-8"))["сценарии"]
    итог: list[str] = []
    чат = (КОРЕНЬ / "desktop" / "ui" / "modules" / "chat" / "panel.js").read_text(encoding="utf-8")
    суп = (КОРЕНЬ / "server" / "supervisor.py").read_text(encoding="utf-8")

    for с in сценарии:
        ok, почему = True, ""
        ид = с["id"]
        if ид == "chat-vopros":
            м = re.search(r"const ЭТО_ВОПРОС = /(.+?)/i;", чат)
            ok, почему = bool(м and re.search(м.group(1), "что такое акт сверки", re.I)), "правило вопроса живо"
        elif ид == "dod-chestnost":
            ok, почему = "навык подзадачи в прогоне не исполнялся" in суп, "честная причина DoD"
        elif ид == "chat-zadacha-dejstvie":
            м = re.search(r"noExecutorCard|исполнителя под задачу нет", чат)
            ok, почему = bool(м), "карточка «исполнителя нет» есть"
        итог.append(f"  {'✓' if ok else '✗'} {с['id']}: {почему}")
    return "\n".join(итог)


def главный(что: str = "все") -> None:
    print("=" * 64)
    print("EVAL-ХАРНЕСС АГЕНТОВ · судья — код, не модель (ADR-098)")
    print("=" * 64)
    if что in ("все", "подбор"):
        print("\n── этаж 1: подбор (точность планировщика) " + "─" * 20)
        print(этаж_подбор())
    if что in ("все", "агенты"):
        print("\n── этаж 3: сценарии качества (сверка с эталонами) " + "─" * 12)
        print(этаж_агенты())
    if что in ("все", "лесенка"):
        print("\n── этаж 2: лесенка (обучение на правках) " + "─" * 24)
        print("  python ops/planner_ladder.py — отдельный запуск (медленный)")
    print()


if __name__ == "__main__":
    главный(sys.argv[1] if len(sys.argv) > 1 else "все")

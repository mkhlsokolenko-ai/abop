# -*- coding: utf-8 -*-
"""Сторож учёта расхода (владелец 15.12): чат-запросы и агентные прогоны одним рядом.

Модалка «Расходы» рисует столбцы по дням — столбец из агентных сценариев и обычных
запросов чата, в токенах и ₽. Прогоны cost уже несли, а чат-стрим токенов не писал
вовсе. Теперь каждый вызов пишется в usage_events (sub, модель, токены, ₽ по тарифу):
чат — обе ручки /api/chat (стрим выталкивает usage через stream_options), агентные —
run_exec по started_by_sub, кэш-хит не списывается второй раз.

Правила сторожа:
1. ось дней непрерывна — пустой день это честный ноль, а не дыра;
2. record молча глотает пустоту (учёт не роняет вызов);
3. события чата и агентов различимы в _events — «цветовая дифференциация» модалки.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
USAGE = (КОРЕНЬ / "server" / "usage_store.py").read_text(encoding="utf-8")
RUNS = (КОРЕНЬ / "server" / "routes" / "runs.py").read_text(encoding="utf-8")
CHAT = (КОРЕНЬ / "server" / "routes" / "chat.py").read_text(encoding="utf-8")
CLIENTS = (КОРЕНЬ / "server" / "clients.py").read_text(encoding="utf-8")
RUN_EXEC = (КОРЕНЬ / "server" / "run_exec.py").read_text(encoding="utf-8")
SIDECAR_RUNS = (КОРЕНЬ / "desktop" / "sidecar" / "modules" / "runs" / "module.py").read_text(encoding="utf-8")


def _run(корутина):
    return asyncio.run(корутина)


def test_ось_дней_непрерывна_и_различает_типы(monkeypatch):
    """7 дней = 7 ключей подряд, чат и агентные в отдельных слотах; события несут kind."""
    from server import usage_store

    monkeypatch.setattr(usage_store, "_has_pg", lambda: False)   # в тестах — память, не прод-база
    usage_store._MEM.clear()
    сегодня = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    _run(usage_store.record("sub-ось", "chat", "m1", 100, 50, 1.5))
    _run(usage_store.record("sub-ось", "agents", "m2", 10, 5, 0.25))
    данные = _run(usage_store.daily("sub-ось", days=7))
    дни = list(данные["days"].keys())
    assert len(дни) == 7, "ось короче окна"
    assert дни == [(datetime.now(timezone.utc) - timedelta(days=i)).strftime("%Y-%m-%d")
                   for i in range(6, -1, -1)], "в оси дыра или не тот порядок"
    assert данные["days"][сегодня]["chat"]["токены"] == 150, "токены чата не сложились"
    assert данные["days"][сегодня]["agents"]["руб"] == 0.25, "агентные ₽ не дошли"
    события = данные["events"]
    виды = {с["kind"] for с in события}
    assert виды == {"chat", "agents"}, "типы затрат неразличимы: " + str(виды)


def test_пустая_запись_молча_не_пишется(monkeypatch):
    """Учёт не должен ронять вызов: пустой sub и нулевой расход — просто ничего не делают."""
    from server import usage_store

    monkeypatch.setattr(usage_store, "_has_pg", lambda: False)
    usage_store._MEM.clear()
    _run(usage_store.record("", "chat", "m", 100, 100, 1.0))       # нет владельца
    _run(usage_store.record("sub-ноль", "chat", "m", 0, 0, 0.0))   # нечего списывать
    assert not usage_store._MEM, "пустые события записались"


def test_чужой_суб_не_виден(monkeypatch):
    """Статистика личная: события другого человека в ось и перечень не попадают."""
    from server import usage_store

    monkeypatch.setattr(usage_store, "_has_pg", lambda: False)
    usage_store._MEM.clear()
    _run(usage_store.record("sub-чужой", "chat", "m", 100, 0, 1.0))
    данные = _run(usage_store.daily("sub-свой", days=1))
    всего = sum(я["chat"]["токены"] + я["agents"]["токены"] for я in данные["days"].values())
    assert всего == 0 and not данные["events"], "чужой расход виден"


def test_стрим_вытягивает_usage_и_обе_ручки_пишут_учёт():
    """Чат-стрим прежде usage не писал: stream_options.include_usage выталкивает чанк
    (kill-switch ABOP_STREAM_USAGE=0), чат-дельта и done-событие доносят токены до учёта."""
    assert "include_usage" in CLIENTS, "стрим не просит usage у провайдера"
    assert 'ABOP_STREAM_USAGE' in CLIENTS, "нет kill-switch стрим-usage"
    assert 'if d.get("usage"):' in CLIENTS and '_usage = d["usage"]' in CLIENTS, \
        "usage-чанк стрима не разбирается"
    счёт = CHAT.count("usage_store")
    assert счёт == 2, "учёт подключён не в обеих ручках чата (%d)" % счёт
    assert 'ev.get("done") and (ev.get("input_tokens") or ev.get("output_tokens"))' in CHAT, \
        "стрим пишет учёт без токенов (выдуманный ноль)"


def test_агентные_списания_по_суб_и_эндпоинт_статистики():
    """Агентные события пишет run_exec по started_by_sub после сохранения прогона
    (кэш-хит не списывает); ручка /api/modules/runs/usage отдаёт ось дней; сайдкар
    проксирует её — модалка «Расходов» в десктопе ходит через свой движок."""
    assert "started_by_sub" in RUN_EXEC and "usage_store" in RUN_EXEC, \
        "агентный расход не пишется по владельцу"
    assert "/api/modules/runs/usage" in RUNS, "нет эндпоинта статистики расхода"
    assert "def usage(" in SIDECAR_RUNS and "/usage" in SIDECAR_RUNS, "сайдкар не проксирует /usage"
    assert "SCHEMA" in USAGE and "usage_events" in USAGE, "нет таблицы событий"

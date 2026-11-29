# -*- coding: utf-8 -*-
"""FR-11 (ADR-096): resume-токены прогонов и eligibility.

PRD: гибернация/возобновление только при eligibility (нет незакрытого Dispatch,
живых субагентов, активной HITL); невалидный токен — честный холодный старт
с сообщением человеку; экономия измерима в RunMetrics.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def test_токен_валидация():
    """PRD дословно: валидация длины, размера, недопустимых символов."""
    from server import resume_store as rs
    assert rs.валиден_токен("sess-abc123:vllm.42")
    assert rs.валиден_токен("a" * 256)          # потолок
    assert not rs.валиден_токен("a" * 257), "длина не проверяется"
    assert not rs.валиден_токен("токен с пробелами"), "пробелы допустимы — риск инъекции"
    assert not rs.валиден_токен("токен\nс переносом"), "перенос строки допустим — риск логов"
    assert not rs.валиден_токен(""), "пустой токен валиден — потеря различения"


def test_eligibility_без_активных_препятствий(monkeypatch):
    from server import resume_store as rs, run_queue as rq
    rq._MEM.clear()
    rq._MEM["job-r"] = {"id": "job-r", "kind": "run", "agent_id": "a", "actor": "u",
                         "dedupe_key": None, "payload": {}, "checkpoint": None,
                         "status": "queued", "priority": 5, "attempts": 1,
                         "locked_by": None, "heartbeat_at": None, "cancel_requested": False,
                         "run_id": None, "error": None, "group_id": None,
                         "created_at": "2026-11-30T00:00:00+00:00",
                         "started_at": None, "finished_at": None}
    monkeypatch.setattr(rq, "FENCING", False)
    р = asyncio.run(rs.eligible("job-r"))
    assert р["можно"], р["почему"]


def test_eligibility_ждёт_hitl_нельзя(monkeypatch):
    """Активная заявка HITL — возобновление сломало бы ожидание оператора."""
    from server import resume_store as rs, run_queue as rq
    rq._MEM.clear()
    rq._MEM["job-h"] = {"id": "job-h", "kind": "run", "agent_id": "a", "actor": "u",
                         "dedupe_key": None, "payload": {}, "checkpoint": None,
                         "status": "awaiting_hitl", "priority": 5, "attempts": 1,
                         "locked_by": None, "heartbeat_at": None, "cancel_requested": False,
                         "run_id": None, "error": None, "group_id": None,
                         "created_at": "2026-11-30T00:00:00+00:00",
                         "started_at": None, "finished_at": None}
    р = asyncio.run(rs.eligible("job-h"))
    assert not р["можно"] and any("HITL" in п for п in р["почему"])


def test_eligibility_живые_субагенты_нельзя(monkeypatch):
    """Братья по группе в работе — их работа не должна погибнуть в тени."""
    from server import resume_store as rs, run_queue as rq
    rq._MEM.clear()
    for jid in ("job-a", "job-b"):
        rq._MEM[jid] = {"id": jid, "kind": "run", "agent_id": "a", "actor": "u",
                        "dedupe_key": None, "payload": {}, "checkpoint": None,
                        "status": "running", "priority": 5, "attempts": 1,
                        "locked_by": "w", "heartbeat_at": None, "cancel_requested": False,
                        "run_id": None, "error": None, "group_id": "grp-1",
                        "created_at": "2026-11-30T00:00:00+00:00",
                        "started_at": None, "finished_at": None}
    monkeypatch.setattr(rq, "FENCING", False)
    р = asyncio.run(rs.eligible("job-a"))
    assert not р["можно"] and any("субагент" in п for п in р["почему"])


def test_метрики_честная_деградация():
    """Неприменимый токен — словами о холодном старте; спасённые части видны."""
    from server import resume_store as rs
    м = rs.метрики_возобновления(None, 0)
    assert not м["resume"]["продолжен"]
    assert "холодный старт" in м["resume"]["деградация"]
    м2 = rs.метрики_возобновления({"token": "s1", "provider": "vllm"}, 4)
    assert м2["resume"]["продолжен"] and м2["resume"]["частей_спасено"] == 4
    assert not м2["resume"]["деградация"]
    # токена нет, но части спасены — продолжение честно считается возобновлением
    м3 = rs.метрики_возобновления({}, 3)
    assert м3["resume"]["продолжен"] and not м3["resume"]["токен_применим"]

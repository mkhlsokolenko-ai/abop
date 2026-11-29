# -*- coding: utf-8 -*-
"""FR-12 (ADR-097): пулы моделей и лимиты по скоупам.

Критерии PRD: (1) фоллбэк не разрывает начатую генерацию — участник посреди
ответа не переключается; (2) превышение soft предупреждает, hard — 402/429 с
Retry-After; (3) лимиты настраиваются как данные и видны в панели.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def test_cooldown_по_типу_ошибки(monkeypatch):
    """Retriable (таймаут) — короткий отстой; неповторяемый (ключ отозван) —
    вшестеро дольше: повтор того же лица бессмыслен, пока человек не заменит ключ."""
    from server import model_pools as mp
    mp._COOLDOWN.clear()
    monkeypatch.setattr(mp, "COOLDOWN_SEC", 100)
    mp.за_ошибку("local/qwen", "provider_timeout")     # retriable
    mp.за_ошибку("routeai/claude", "provider_auth")    # неповторяемый
    короткий = mp._COOLDOWN["local/qwen"]
    длинный = mp._COOLDOWN["routeai/claude"]
    assert длинный - короткий > 400, "неповторяемый не ушёл надолго"
    assert mp.в_cooldown("local/qwen") and mp.в_cooldown("routeai/claude")


def test_cooldown_снимается_по_истечении(monkeypatch):
    from server import model_pools as mp
    mp._COOLDOWN.clear()
    mp._COOLDOWN["m"] = 1.0   # уже истёк
    assert not mp.в_cooldown("m") and "m" not in mp._COOLDOWN


def test_пул_исключает_остывающих(monkeypatch):
    from server import model_pools as mp
    mp._COOLDOWN.clear()
    mp._COOLDOWN["local/qwen"] = 9e9   # остывает долго
    каскад = mp.каскад_без_cooldown(["local/qwen", "qwen/claude", "deepseek/flash"])
    assert "local/qwen" not in каскад and "qwen/claude" in каскад


def test_пул_не_пустеет_в_отказ(monkeypatch):
    """Все участники остывают — возвращаем каскад целиком: попытка с cooldown
    лучше отказа в работе (soft-деградация)."""
    from server import model_pools as mp
    mp._COOLDOWN.clear()
    для_всех = ["local/qwen", "qwen/claude"]
    mp._COOLDOWN.update({м: 9e9 for м in для_всех})
    assert mp.каскад_без_cooldown(для_всех) == для_всех


def test_hard_лимит_402_с_retry_after(monkeypatch):
    from server import model_pools as mp

    async def _лимиты(kind, id_):
        return {"soft_rub": 10, "hard_rub": 50, "window_sec": 86400}

    async def _потр(kind, id_, окно=86400):
        return 51.0

    monkeypatch.setattr(mp, "лимиты_скоупа", _лимиты)
    monkeypatch.setattr(mp, "потрачено", _потр)
    try:
        asyncio.run(mp.проверить_скоуп("user", "u1"))
        assert False, "hard не сработал"
    except mp.LimitExceeded as ex:
        assert ex.status == 402 and ex.retry_after > 0


def test_soft_лимит_предупреждает_с_числами(monkeypatch):
    from server import model_pools as mp

    async def _лимиты(kind, id_):
        return {"soft_rub": 10, "hard_rub": 50, "window_sec": 86400}

    async def _потр(kind, id_, окно=86400):
        return 12.0   # выше soft, ниже hard

    monkeypatch.setattr(mp, "лимиты_скоупа", _лимиты)
    monkeypatch.setattr(mp, "потрачено", _потр)
    р = asyncio.run(mp.проверить_скоуп("dept", "finance"))
    assert р and р["уровень"] == "soft" and р["потрачено"] == 12.0 and р["лимит"] == 10


def test_без_лимита_работать_как_раньше(monkeypatch):
    from server import model_pools as mp

    async def _лимиты(kind, id_):
        return None

    monkeypatch.setattr(mp, "лимиты_скоупа", _лимиты)
    assert asyncio.run(mp.проверить_скоуп("user", "u")) is None

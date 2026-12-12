# -*- coding: utf-8 -*-
"""tpc-монитор / cache health на /api/billing: ток./вызов, кэш-hit rate, алерт «дороже ×N».

Идея владельца: «tpc-всплески выше 150K на вызов» раньше ловили руками по выгрузке — теперь
это колонка и алерт на экране «Расходы». Проверяем ручку целиком: числа строк разреза,
итоговые средние и окно «×2 за неделю» (прогонов в обеих неделях ≥2 и ≥1 — иначе шум).
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
if str(КОРЕНЬ) not in sys.path:
    sys.path.insert(0, str(КОРЕНЬ))

ЮЗЕР = {"sub": "m", "name": "mgr", "level": "manager", "roles": ["manager"],
        "department": "finance"}


def _прогон(rid: str, rub: float, calls: int, tin: int, tout: int, tcache: int,
            ago_days: int) -> dict:
    когда = datetime.now(timezone.utc) - timedelta(days=ago_days)
    return {"id": rid, "agent_id": "a1", "family": "finance",
            "created_at": когда.isoformat(), "started_by": "demo",
            "cost": {"rub": rub, "input_tokens": tin, "output_tokens": tout,
                     "calls": calls, "cache_read_tokens": tcache}}


def _шов(monkeypatch, прогоны: list) -> None:
    from server import agent_store, admin_store, run_store

    async def _list(**kw):
        return прогоны

    async def _агент(aid):
        return {"name": "Советник", "family": "finance"}

    async def _все():
        return {}

    monkeypatch.setattr(run_store, "list_runs", _list)
    monkeypatch.setattr(agent_store, "get", _агент)
    monkeypatch.setattr(admin_store, "all", _все)


def _billing(monkeypatch, прогоны: list, разрез: str = "агент") -> dict:
    from server.routes import identity as I
    _шов(monkeypatch, прогоны)
    return asyncio.run(I.billing(дней=0, разрез=разрез, u=ЮЗЕР))


# Эта неделя — распухший контекст без кэша (170K/вызов), прошлая — 15K/вызов с кэшем
ДОРОЖЕ = [_прогон("r1", 6.0, 20, 3_000_000, 400_000, 0, 2),
          _прогон("r2", 3.0, 10, 1_500_000, 200_000, 0, 4),
          _прогон("r3", 1.0, 10, 200_000, 50_000, 150_000, 10),
          _прогон("r4", 0.5, 5, 100_000, 25_000, 80_000, 12)]


def test_строки_разреза_ток_на_вызов_и_кэш(monkeypatch):
    b = _billing(monkeypatch, ДОРОЖЕ)
    (строка,) = b["строки"]
    assert строка["имя"] == "Советник"
    # 5 475 000 токенов / 45 вызовов = 121 667: всплеск виден в колонке, не в выгрузке
    assert строка["ток_на_вызов"] == 121667
    assert строка["кэш_hit_rate"] == 4.8        # 230K кэш / 4.8M вход
    # итоги экрана: те же поля, что у строк — KPI «вызовов LLM» подписывается ими
    assert b["avg_call_tokens"] == 121667
    assert b["cache_read_tokens"] == 230000
    assert b["cache_hit_rate"] == 4.8


def test_алерт_дороже_в_2_раза_за_неделю(monkeypatch):
    b = _billing(monkeypatch, ДОРОЖЕ)
    (алерт,) = b["tpc_alerts"]
    assert алерт["агент"] == "Советник"
    assert алерт["было_₽_за_вызов"] == pytest.approx(0.1, abs=1e-6)
    assert алерт["стало_₽_за_вызов"] == pytest.approx(0.3, abs=1e-6)
    assert алерт["дороже_в"] == 3.0
    assert алерт["прогонов"] == [2, 2]


def test_рост_меньше_порога_не_алерт(monkeypatch):
    # 0.1 → 0.15 (×1.5): ниже порога ×2 — строк на экране нет
    b = _billing(monkeypatch, [
        _прогон("r1", 3.0, 20, 300_000, 60_000, 0, 2),
        _прогон("r2", 1.5, 10, 150_000, 30_000, 0, 5),
        _прогон("r3", 1.0, 10, 200_000, 50_000, 0, 10),
        _прогон("r4", 0.5, 5, 100_000, 25_000, 0, 12)])
    assert b["tpc_alerts"] == []


def test_без_кэша_hit_rate_none_а_не_ноль(monkeypatch):
    b = _billing(monkeypatch, [_прогон("r1", 1.0, 2, 1000, 500, 0, 1)])
    assert b["cache_hit_rate"] is None          # кэша не было — не 0%, а «нет данных»
    assert b["строки"][0]["кэш_hit_rate"] is None

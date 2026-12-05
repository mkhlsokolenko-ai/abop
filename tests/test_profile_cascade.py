# -*- coding: utf-8 -*-
"""FR-12 продолжение: выбор модели профиля в Настройках ДОЕЗЖАЕТ до каскада.

Раньше селектор «Профиль задаёт, какая модель обслуживает класс задач» сохранял
modelCfg в PG, но исполнитель каскада читал только env — выбор был рисунком.
Теперь выбранная модель становится первой в каскаде профиля (остальной каскад
env — за ней, failover жив), кэш с TTL 10 с — правка доезжает без деплоя.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def test_выбор_профиля_первый_в_каскаде(monkeypatch):
    from server import clients as cl
    monkeypatch.setattr(cl, "_PROFILE_MODELS", {"code": "deepseek-v4-pro"})
    
    к = cl.каскад_профиля("code")
    assert к[0] == "deepseek-v4-pro", "выбор человека не стал первым"


def test_без_выбора_дефолтный_каскад(monkeypatch):
    from server import clients as cl
    monkeypatch.setattr(cl, "_PROFILE_MODELS", {})
    
    assert cl.каскад_профиля("standard") == list(cl.settings.cascade_for("standard")),         "без выбора каскад должен совпадать с env-каскадом"


def test_маршрут_модели_из_реестра_работает_для_каскада(monkeypatch):
    """DeepSeek из реестра (ADR-091) в первой позиции каскада резолвится в его base_url."""
    from server import clients as cl, providers_store as ps
    ps._MEM = [{"id": "deepseek", "base_url": "https://api.deepseek.com/v1",
                "api_key": "sk-x", "enabled": True, "models": [{"id": "deepseek-v4-pro"}]}]
    monkeypatch.setattr(cl, "_PROFILE_MODELS", {"research": "deepseek-v4-pro"})
    
    к = cl.каскад_профиля("research")
    assert к[0] == "deepseek-v4-pro"
    base, key, real = cl._route(к[0])
    assert "deepseek" in base and real == "deepseek-v4-pro"


def test_ui_даёт_выбрать_основной_профиль():
    """Прогоны агентов и чат идут profile="standard" (runner.py, routes/chat.py). Пока в
    «Настройках → Модели» не было строки standard, выбрать DeepSeek было негде — ключ
    провайдера лежал в реестре, а работа шла на локальном Qwen (найдено 05.12.2026)."""
    for имя in (КОРЕНЬ / "webapp" / "src" / "template.html", КОРЕНЬ / "webapp" / "index.html"):
        текст = имя.read_text(encoding="utf-8")
        assert "{ key: 'standard', label: 'Основной профиль'" in текст, \
            f"{имя.name}: в Настройках нет строки основного профиля (или бандл не пересобран)"


def test_обновление_кэша_из_pg(monkeypatch):
    from server import clients as cl, admin_store as adm

    class _Cfg:
        pass

    async def _all():
        return {"modelCfg": {"standard": {"model": "deepseek-v4-pro"}}}

    monkeypatch.setattr(adm, "all", _all)
    asyncio.run(cl._обновить_профиль_модели())
    assert cl._PROFILE_MODELS.get("standard") == "deepseek-v4-pro"

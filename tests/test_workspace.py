# -*- coding: utf-8 -*-
"""ADR-099: отдел = рабочее место. Две сущности (Отделы и Вертикали) закрывали один
хвост; теперь профиль места (разделы/термины/экран/панели) живёт в СЕМЬЕ и приходит
доступом из JWT, без установки. Администратор — полный рейл (решение владельца).
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def _me(отдел):
    return {"name": "т", "sub": "t", "department": отдел, "level": "analyst"}


def test_администратор_полный_рейл(monkeypatch):
    """Решение владельца: department=* — профиль места НЕ назначается. 21.12: мест у админа
    весь реестр, выбор — личный (чей пульт открыть), рейл при этом остаётся полным."""
    from server.routes import families as F
    from server import families_store

    async def _all():
        return [{"id": "a", "title": "А"}, {"id": "b", "title": "Б"}]
    monkeypatch.setattr(families_store, "all", _all)

    async def _go():
        р = await F.me_workspace(_me("*"))
        assert р["полный_рейл"] and р["профиль"] is None
        assert [м["id"] for м in р["отделы"]] == ["a", "b"]
        assert р["отдел"] == "", "без личного выбора место не назначается"
        р = await F.me_workspace_choose({"отдел": "b"}, _me("*"))
        assert р["отдел"] == "b" and р["полный_рейл"] and р["профиль"] is None
        return await F.me_workspace_choose({"отдел": ""}, _me("*"))
    assert asyncio.run(_go())["отдел"] == ""


def test_места_jwt_и_отделы_строк_прав(monkeypatch):
    """21.12 (слово владельца «переключение»): мест несколько — отдел из JWT ∪ отделы личных
    строк прав с dept; неизвестные реестру — вне списка; без выбора текущее — отдел из JWT."""
    from server.routes import families as F
    from server import families_store
    from server.rights import gates

    реестр = {"finance": {"id": "finance", "title": "Финансы", "профиль_места": {"разделы": ["chat"]}},
              "credit": {"id": "credit", "title": "Кредит", "профиль_места": {"разделы": ["runs"]}}}

    async def _get(fid):
        return реестр.get(fid)
    monkeypatch.setattr(families_store, "get", _get)

    class _Эффект:
        depts = ["credit", "finance", "ghost"]
    monkeypatch.setattr(gates, "effect", lambda: _Эффект())
    р = asyncio.run(F.me_workspace(_me("finance")))
    assert [м["id"] for м in р["отделы"]] == ["finance", "credit"], "JWT первым, дубль и неизвестный — мимо"
    assert р["отдел"] == "finance" and р["название"] == "Финансы" and р["профиль"]["разделы"] == ["chat"]


def test_личный_выбор_места(monkeypatch):
    """POST /api/me/workspace пишет выбор в prefs (abop113.dept); GET следует выбору и несёт
    профиль выбранного места; чужое место — 409 (право решает список); пусто — сброс."""
    from fastapi import HTTPException
    from server.routes import families as F
    from server import families_store, prefs_store
    from server.rights import gates

    реестр = {"finance": {"id": "finance", "title": "Финансы", "профиль_места": {"разделы": ["chat"]}},
              "credit": {"id": "credit", "title": "Кредит", "профиль_места": {"разделы": ["runs"]}}}

    async def _get(fid):
        return реестр.get(fid)
    monkeypatch.setattr(families_store, "get", _get)

    class _Эффект:
        depts = ["credit"]            # доп роль в другом отделе — второе место
    monkeypatch.setattr(gates, "effect", lambda: _Эффект())
    assert "abop113.dept" in prefs_store.КЛЮЧИ, "ключ места выпал из whitelist — ручка prefs молча его не примет"

    async def _go():
        р = await F.me_workspace_choose({"отдел": "credit"}, _me("finance"))
        assert р["отдел"] == "credit" and р["название"] == "Кредит" and р["профиль"]["разделы"] == ["runs"]
        assert (await F.me_workspace(_me("finance")))["отдел"] == "credit", "выбор не пережил запрос"
        with pytest.raises(HTTPException) as ош:
            await F.me_workspace_choose({"отдел": "product"}, _me("finance"))
        assert ош.value.status_code == 409
        р = await F.me_workspace_choose({"отдел": ""}, _me("finance"))
        assert р["отдел"] == "finance", "сброс — снова отдел из JWT"
    asyncio.run(_go())


def test_отдел_без_профиля_тоже_полный():
    from server.routes import families as F
    from server import families_store

    async def _get(fid):
        return {"id": "finance", "title": "Финансы", "профиль_места": {}}
    families_store.get = _get   # прямой мок: стор может быть PG-зависим
    р = asyncio.run(F.me_workspace(_me("finance")))
    assert р["полный_рейл"] and "не задан" in р["почему"]


def test_отдел_с_профилем_несёт_место(monkeypatch):
    from server.routes import families as F
    from server import families_store

    профиль = {"разделы": ["chat", "decisions"], "начальный_экран": "decisions",
               "термины": {"клиент": "проект"}, "панели": [{"id": "p1", "title": "Поток", "icon": "flow", "order": 50}]}

    async def _get(fid):
        return {"id": "pm", "title": "Управление проектами", "профиль_места": профиль}
    monkeypatch.setattr(families_store, "get", _get)
    р = asyncio.run(F.me_workspace(_me("pm")))
    assert not р["полный_рейл"]
    assert р["профиль"]["разделы"] == ["chat", "decisions"]
    assert р["профиль"]["термины"]["клиент"] == "проект"
    assert р["название"] == "Управление проектами"


def test_оболочка_место_сильнее_вертикали():
    """Ядро UI применяет МЕСТО отдела поверх профиля установки: доступ из JWT
    определяет чьё место, вертикаль — лишь шаблон."""
    ядро = (КОРЕНЬ / "desktop" / "ui" / "core" / "app.js").read_text(encoding="utf-8")
    assert "let МЕСТО = null" in ядро and "загрузитьМесто" in ядро
    assert "return МЕСТО || ПРОФИЛЬ.активная || null" in ядро, \
        "место отдела не сильнее вертикали — две сущности снова разъехались"
    assert "await загрузитьМесто()" in ядро, "место не загружается до резки рейла"


def test_формат_профиля_един():
    """Формат места = формат _профиль вертикали (разделы/термины/экран/панели) —
    второй формат был бы вторым хвостом. PUT-маршрут чистит к этим ключам."""
    from server.routes import families as F
    import inspect
    src = inspect.getsource(F.family_workspace_set)
    for ключ in ("разделы", "начальный_экран", "термины", "панели"):
        assert ключ in src, f"ключ «{ключ}» выпал из профиля места"

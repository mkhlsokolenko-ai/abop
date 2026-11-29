# -*- coding: utf-8 -*-
"""ADR-099: отдел = рабочее место. Две сущности (Отделы и Вертикали) закрывали один
хвост; теперь профиль места (разделы/термины/экран/панели) живёт в СЕМЬЕ и приходит
доступом из JWT, без установки. Администратор — полный рейл (решение владельца).
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def _me(отдел):
    return {"name": "т", "sub": "t", "department": отдел, "level": "analyst"}


def test_администратор_полный_рейл():
    """Решение владельца: department=* — профиль места НЕ назначается."""
    from server.routes import families as F
    р = asyncio.run(F.me_workspace(_me("*")))
    assert р["полный_рейл"] and р["профиль"] is None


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

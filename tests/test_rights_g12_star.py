# -*- coding: utf-8 -*-
"""G12 плана прав (docs/ACCESS_RIGHTS_IMPL_PLAN.md, Приложение А), остаток «прочие `*`»: рукописная
проверка `department == "*"` как «админ» уходит через G1 (`deps.сквозной`). В off — как прежде (область «*»
из токена); в тень попадает ровно не-админ со «*»; в enforce сквозной доступ даёт только уровень admin.
Потребители: заявки подтверждения, чужая идентичность, чужие расписания, полный рейл, правка методологов.
Стор в памяти."""

import ast
import asyncio
import pathlib

import pytest

from server import admin_store, config, deps
from server.rights import gates, store

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
ADMIN = {"sub": "adm", "name": "admin", "roles": ["admin"], "level": "admin", "department": "*"}
ANALYST = {"sub": "u1", "name": "analyst", "roles": ["analyst"], "level": "analyst", "department": "audit"}
ЗВЕЗДА = {"sub": "u2", "name": "не-админ со звёздочкой", "roles": ["analyst"], "level": "analyst", "department": "*"}


def run(coro):
    return asyncio.run(coro)


async def _settle():
    """Дождаться записей, пущенных гейтами не дожидаясь: asyncio.run отменит их при выходе."""
    while gates._tasks:
        await asyncio.gather(*list(gates._tasks), return_exceptions=True)


@pytest.fixture
def env(request):
    old = config.settings.pg_dsn
    object.__setattr__(config.settings, "pg_dsn", "")
    request.addfinalizer(lambda: object.__setattr__(config.settings, "pg_dsn", old))
    admin_store._MEM.clear()
    store._MEM.clear()
    store.clear_cache()
    gates.reset_cache()
    gates._tasks.clear()

    def _финал():                                   # режим гейта не протекает в соседние тесты
        admin_store._MEM.pop(gates.KEY, None)
        store._MEM.clear()
        store.clear_cache()
        gates.reset_cache()
    request.addfinalizer(_финал)


async def _modes(level):
    await admin_store.save(gates.KEY, {"level": {"mode": level, "since": "2026-12-20T12:00:00+00:00", "by": "adm"}},
                             editor="adm")
    gates.reset_cache()
    return await gates.modes()


def test_off_звезда_как_прежде_и_ничего_не_считает(env):
    async def go():
        await _modes("off")
        assert deps.сквозной(ЗВЕЗДА) is True and deps.сквозной(ADMIN) is True
        assert deps.сквозной(ANALYST) is False
        assert await gates.prepare(ЗВЕЗДА) == ЗВЕЗДА and gates.effect() is None    # все off — эффект не считают
        await _settle()
    run(go())
    assert run(store.shadow_rows("default")) == []


def test_тень_пишет_ровно_не_админа_со_звёздочкой(env):
    async def go():
        await _modes("shadow")
        await gates.prepare(ADMIN)
        assert deps.сквозной(ADMIN) is True
        await gates.prepare(ANALYST)
        assert deps.сквозной(ANALYST) is False
        await gates.prepare(ЗВЕЗДА)
        assert deps.сквозной(ЗВЕЗДА) is True            # наружу — старое, расхождение — в тень
        assert deps.сквозной(ЗВЕЗДА, point=True) is True
        await _settle()
    run(go())
    rows = run(store.shadow_rows("default", gate="level"))
    assert [(r["subject_id"], r["legacy"], r["verdict"], r["code"]) for r in rows] == [("u2", True, False, "no_grant")]


def test_enforce_сквозной_только_уровень_admin_отказ_в_аудит(env):
    async def go():
        await _modes("enforce")
        await gates.prepare(ADMIN)
        assert deps.сквозной(ADMIN) is True
        await gates.prepare(ЗВЕЗДА)
        assert deps.сквозной(ЗВЕЗДА) is False                      # флаг: чужие расписания, полный рейл, can_edit
        assert deps.сквозной(ЗВЕЗДА, point=True) is False          # точка принуждения: заявки, чужая идентичность
        await gates.prepare(ANALYST)
        assert deps.сквозной(ANALYST) is False
        await _settle()
    run(go())
    отказы = sorted(x["reason"] for x in run(store.list_audit()) if x["action"] == "gate_deny")
    assert отказы == ["no_grant", "no_grant"]                      # оба вызова по «звезде»: legacy был «да»
    assert run(store.shadow_rows("default")) == []


ГЕЙТЫ = {"can_work_family", "can_see_family", "can_decide_family", "сквозной", "level_gate", "gate"}


def test_рукописных_звёздочек_админа_в_маршрутах_не_осталось():
    """Сторож: сравнение `u.get("department")` с «*» в маршрутах живёт только как legacy-аргумент
    обёртки гейта (`can_*_family`, `сквозной`, `level_gate`), а не как самостоятельное «это админ»."""
    рукописные = []
    for путь in sorted((КОРЕНЬ / "server" / "routes").glob("*.py")):
        if путь.name == "desktop_compat.py":          # чужой слой совместимости — вне прав
            continue
        дерево = ast.parse(путь.read_text(encoding="utf-8"), filename=str(путь))
        for род in ast.walk(дерево):
            for д in ast.iter_child_nodes(род):
                д.parent = род
        for узел in ast.walk(дерево):
            if not isinstance(узел, ast.Compare):
                continue
            стороны = [узел.left, *узел.comparators]
            это_отдел = lambda x: (isinstance(x, ast.Call) and getattr(x.func, "attr", "") == "get"  # noqa: E731
                                   and getattr(x.func.value, "id", "") == "u")
            if not (any(это_отдел(x) for x in стороны)                       # u.get("department") == "*" и наоборот
                    and any(isinstance(x, ast.Constant) and x.value == "*" for x in стороны)):
                continue
            p, за_гейтом = узел.parent, False
            while p is not None and not isinstance(p, ast.stmt):     # до границы оператора
                за_гейтом |= isinstance(p, ast.Call) and getattr(p.func, "attr", getattr(p.func, "id", "")) in ГЕЙТЫ
                p = getattr(p, "parent", None)
            if not за_гейтом:
                рукописные.append(f"{путь.name}:{узел.lineno}")
    assert рукописные == [], "рукописная проверка области «*» вне обёрток гейтов:\n" + "\n".join(рукописные)

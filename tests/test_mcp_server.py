# -*- coding: utf-8 -*-
"""MCP-сервер ABOP: конверт над чужим рантаймом (ADR-028, стратегический п.16 исследования).

Чужой агент — Claude, Copilot, LangGraph — работает с процессами и данными организации, не
переезжая в ABOP. Это закрывает первую из девяти критических способностей платформы управления
агентами по обзору рынка 2026: единый реестр независимо от того, где агент развёрнут.

Риск здесь выше, чем у обычной ручки: внешний агент не ограничен интерфейсом и держит длинные
сессии. Поэтому тесты сторожат не «инструмент отвечает», а три свойства, нарушение которых
открывает дыру шире, чем HTTP-API:

* наружу не выставлено ни одного ДЕЙСТВИЯ — только чтение;
* ни один инструмент не ходит в сторы сам, мимо функций, где живут проверки;
* список инструментов не расходится с тем, что реально зарегистрировано.
"""
from __future__ import annotations

import ast
import json
import os
import pathlib
import sys

import pytest

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))   # ape импортирует checks по имени
for k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from cli import ape  # noqa: E402
from server import mcp_server, skill_tools  # noqa: E402

ИСХОДНИК = (КОРЕНЬ / "server" / "mcp_server.py").read_text(encoding="utf-8")
fastmcp = pytest.importorskip("fastmcp", reason="MCP-сервер собирается только с fastmcp")


# ── безопасность поверхности ─────────────────────────────────────────────────────────────────────

def test_наружу_не_выставлено_ни_одного_действия():
    """Главное. Действия в ABOP идут через OUT-узел под подтверждением человека; отдать их
    чужому агенту мимо этой цепочки — отдать право действовать от имени организации."""
    выставлено = set(mcp_server.имена_инструментов())
    пересечение = выставлено & skill_tools.ACTION_TOOLS
    assert not пересечение, "наружу выставлено действие: " + str(пересечение)


def test_записи_только_в_свои_записи():
    """Записи две, и обе — в собственные записи ABOP. Наружу MCP не действует."""
    assert set(mcp_server.ЗАПИСЬ) == {"register_agent", "report_run"}, (
        "набор записи изменился — это решение, а не правка: " + str(mcp_server.ЗАПИСЬ))
    assert not set(mcp_server.ЗАПИСЬ) & skill_tools.ACTION_TOOLS


def test_отчёт_о_прогоне_проходит_через_ручку_с_защитой():
    """Защита от накрутки покрытия живёт в ручке; MCP не вправе её обойти своей реализацией."""
    блок = ИСХОДНИК[ИСХОДНИК.index("async def report_run("):][:700]
    # Ручка уехала в домен карты при расщеплении монолита (ADR-052) — проверяем имя функции, а не
    # модуль, в котором она сегодня лежит: иначе тест держал бы раскладку файлов, а не правило.
    assert "runs_report_external" in блок, "MCP пишет прогон мимо проверок ручки"
    assert "process_seats" not in блок and "run_store.save" not in блок, (
        "MCP пишет прогон своей реализацией, минуя защиту ручки от накрутки покрытия")


def test_выключен_по_умолчанию():
    """Новая сетевая поверхность поверх всех данных включается осознанно, а не обновлением образа."""
    старое = os.environ.pop("ABOP_MCP", None)
    try:
        assert mcp_server.включён() is False
    finally:
        if старое is not None:
            os.environ["ABOP_MCP"] = старое


def test_ни_один_инструмент_не_ходит_в_сторы_сам():
    """Второй путь к данным = второй набор проверок = расхождение. Инструменты обязаны быть
    обёртками над функциями, где проверки уже живут."""
    дерево = ast.parse(ИСХОДНИК)
    запрещено = {"agent_store", "run_store", "hitl_store", "dataplane_store", "audit_store",
                 "admin_store", "blackboard", "run_queue", "dataplane_records"}
    найдено = set()
    for узел in ast.walk(дерево):
        if isinstance(узел, ast.ImportFrom):
            for a in узел.names:
                if a.name in запрещено:
                    найдено.add(a.name)
        if isinstance(узел, ast.Attribute) and isinstance(узел.value, ast.Name):
            if узел.value.id in запрещено:
                найдено.add(узел.value.id)
    assert not найдено, "MCP лезет в сторы напрямую: " + str(sorted(найдено))


def test_каждый_инструмент_узнаёт_пользователя():
    """Инструмент без _кто() работал бы анонимно — хуже, чем HTTP-ручка без Depends(user)."""
    дерево = ast.parse(ИСХОДНИК)
    собрать = next(n for n in ast.walk(дерево)
                   if isinstance(n, ast.FunctionDef) and n.name == "собрать")
    инструменты = [n for n in ast.walk(собрать)
                   if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and n.name not in ("собрать", "_кто", "_обёртка")]
    assert len(инструменты) >= 4, "инструментов меньше, чем ожидалось: " + str(
        [n.name for n in инструменты])
    for f in инструменты:
        вызовы = {getattr(n.func, "id", getattr(n.func, "attr", ""))
                  for n in ast.walk(f) if isinstance(n, ast.Call)}
        assert "_кто" in вызовы, f.name + ": не определяет пользователя"


def test_аутентификация_не_переписана():
    """Своя копия разбора токена — та самая ошибка, из-за которой в server/ жил чужой шлюз.

    Разбор зовётся синхронной `web_api.личность`: HTTP-зависимость `user` стала асинхронной,
    чтобы арендатор доезжал до сторов (contextvars из пула потоков не возвращается в задачу
    запроса). Инструмент MCP исполняется вне зависимостей и ставит арендатора сам.
    """
    assert "web_api.личность(" in ИСХОДНИК, "пользователь определяется не функцией web_api"
    assert "установить(" in ИСХОДНИК, (
        "MCP не ставит арендатора — инструмент читал бы данные арендатора по умолчанию")
    for своё in ("jwt.decode", "PyJWKClient", "verify_signature"):
        assert своё not in ИСХОДНИК, "MCP завёл свой разбор токена: " + своё


# ── согласованность с ядром ──────────────────────────────────────────────────────────────────────

def test_список_совпадает_с_зарегистрированным():
    """Объявленный набор и собранный сервер обязаны сходиться, иначе описание снова разойдётся
    с реализацией — болезнь, которую этот проект уже лечил."""
    os.environ["ABOP_MCP"] = "1"
    try:
        mcp = mcp_server.собрать()
    finally:
        os.environ.pop("ABOP_MCP", None)
    import asyncio
    список = asyncio.run(mcp.list_tools())
    зарегистрировано = {getattr(x, "name", x) for x in список}
    assert зарегистрировано == set(mcp_server.имена_инструментов()), (
        "расхождение: заявлено " + str(sorted(mcp_server.имена_инструментов()))
        + ", собрано " + str(sorted(зарегистрировано)))


def test_инструменты_чтения_существуют_в_ядре():
    """Выставить наружу имя, которого нет в AGENT_TOOLS, — отдать неработающий инструмент."""
    нет = [и for и in mcp_server.ЧТЕНИЕ_ИЗ_НАБОРА_АГЕНТА if и not in ape.AGENT_TOOLS]
    assert not нет, "в ядре нет инструментов: " + str(нет)


def test_описания_общие_с_внутренними_агентами():
    """Два описания одного инструмента разъедутся. Берём те же строки, что видит агент внутри."""
    for и in mcp_server.ЧТЕНИЕ_ИЗ_НАБОРА_АГЕНТА:
        assert и in skill_tools.DESCRIPTIONS, "нет общего описания для " + и
    assert "skill_tools.DESCRIPTIONS" in ИСХОДНИК, "описания пишутся заново, а не берутся общие"


def test_ответ_ограничен_по_размеру():
    """Выборка на 200 тыс. записей не должна уезжать в контекст чужой модели целиком."""
    assert mcp_server.ПРЕДЕЛ_ОТВЕТА <= 50000
    assert mcp_server._ответ({"x": "я" * 100000}).__len__() <= mcp_server.ПРЕДЕЛ_ОТВЕТА


def test_обрезанный_ответ_остаётся_разбираемым_и_признаётся():
    """Обрыв посреди JSON — это не «мало данных», это «данных нет» на стороне клиента.

    Проверено на проде: список из 24 отчётов подрядчиков не влезал в потолок, резался по
    символам и приходил агенту битой строкой. Агент честно показал «записей нет» — и это было
    враньём о состоянии данных.
    """
    import json

    большой = [{"id": f"REC-{i}", "текст": "я" * 400} for i in range(300)]
    ответ = mcp_server._ответ(большой)
    assert len(ответ) <= mcp_server.ПРЕДЕЛ_ОТВЕТА
    разобрано = json.loads(ответ)                       # главное: ответ разбирается
    assert разобрано["truncated"] is True
    assert разобрано["total"] == 300 and 0 < разобрано["returned"] < 300
    assert разобрано["rows"] and разобрано["rows"][0]["id"] == "REC-0"

    малый = [{"id": "REC-1"}]
    assert json.loads(mcp_server._ответ(малый)) == малый, "короткий список не должен меняться"


def test_монтируется_только_под_флагом():
    class Заглушка:
        """Минимальный родитель: монтирование + события, в которые MCP вешает свой lifespan."""

        def __init__(self):
            self.пути = []
            self.события = []

        def mount(self, path, app):
            self.пути.append(path)

        def on_event(self, name):
            self.события.append(name)
            return lambda fn: fn

    os.environ.pop("ABOP_MCP", None)
    a = Заглушка()
    assert mcp_server.подключить(a) is False and a.пути == []
    os.environ["ABOP_MCP"] = "1"
    try:
        b = Заглушка()
        assert mcp_server.подключить(b) is True, "с флагом не смонтировался"
        assert b.пути == ["/mcp"]
        assert set(b.события) == {"startup", "shutdown"}, (
            "lifespan MCP не поднимается родителем — первый же вызов упадёт "
            "на «task group was not initialized»")
    finally:
        os.environ.pop("ABOP_MCP", None)


# ── тулы отдела наружу: тот же каталог, те же гейты, артефакты вместо байтов (ADR-101, срез 2) ──

def test_тулы_отдела_наружу_по_тем_же_правилам(monkeypatch):
    """Чужой агент видит каталог СВОЕГО отдела (общие + свои), запускает тул через
    run_tool — те же guardrails и отдел-скоуп; файл результата возвращается артефактом-id,
    base64 в ответ не едет; чужой тул и чужой артефакт — несуществующие."""
    import asyncio
    import base64 as _b64
    import fastmcp.server.dependencies as deps
    from server import artifacts, department_tools, web_api
    from server import dataplane_records as dr

    class _Запрос:
        scope: dict = {}
        headers: dict = {}

    юзер = {"sub": "qa", "name": "qa", "roles": ["analyst"], "level": "analyst",
            "department": "finance", "dev": True}
    monkeypatch.setattr(deps, "get_http_request", lambda: _Запрос())
    # _кто() зовёт web_api.личность (без Bearer это dev-admin с department "*") — подменяем её,
    # а не user: иначе тест молча проверяет доступы суперпользователя.
    monkeypatch.setattr(web_api, "личность", lambda _r: dict(юзер))
    monkeypatch.setattr(department_tools, "записи", lambda: [
        {"id": "расчёт", "название": "Расчёт", "отдел": "общий", "образ": "abop/расчёт:1",
         "команда": ["python", "r.py"], "описание": "расчёты"},
        {"id": "ocr-скан", "название": "OCR", "отдел": "audit", "описание": "распознавание"}])

    def _эфемерно(тул, args):
        return {"ок": True, "файлы": {"out.txt": _b64.b64encode("готово".encode()).decode()}}

    monkeypatch.setattr(department_tools, "вызвать_эфемерно", _эфемерно)
    dr._сброс_для_тестов()
    чужой = artifacts.сохранить({"чужой.xlsx": _b64.b64encode(b"x").decode()},
                                 отдел="audit", тул="ocr-скан")["артефакты"][0]["id"]

    def _текст(ответ) -> str:
        блоки = getattr(ответ, "content", None) or []
        return getattr(блоки[0], "text", "") if блоки else (ответ if isinstance(ответ, str) else "")

    async def прогнать():
        mcp = mcp_server.собрать()
        спи = _текст(await mcp.call_tool("dept_tools", {"args": {}}))
        assert "расчёт" in спи and "ocr-скан" not in спи, "каталог не сужен отделом юзера"
        за = _текст(await mcp.call_tool("dept_tool_run", {"args": {
            "тул": "расчёт", "вход": {"х": 1},
            "файлы": {"in.csv": _b64.b64encode(b"a;b").decode()}}}))
        assert '"ок": true' in за and "артефакты" in за
        assert _b64.b64encode("готово".encode()).decode() not in за, \
            "base64 результата едет наружу — не переживёт предел ответа"
        ид = json.loads(за)["артефакты"][0]["id"]
        арт = _текст(await mcp.call_tool("artifact_get", {"args": {"id": ид}}))
        разобрано = json.loads(арт)
        assert _b64.b64decode(разобрано["b64"]).decode() == "готово"
        нет = _текст(await mcp.call_tool("dept_tool_run", {"args": {"тул": "ocr-скан"}}))
        assert "не найден" in нет, "чужой тул обязан быть несуществующим"
        чуж = _текст(await mcp.call_tool("artifact_get", {"args": {"id": чужой}}))
        assert json.loads(чуж).get("error"), "чужой артефакт обязан быть несуществующим"

    os.environ["ABOP_MCP"] = "1"
    try:
        asyncio.run(прогнать())
    finally:
        os.environ.pop("ABOP_MCP", None)

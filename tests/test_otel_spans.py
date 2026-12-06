# -*- coding: utf-8 -*-
"""P1-7: OTel-спаны хода / инференса / инструмента с cost-атрибутами в рублях.

Стек без SDK: OTLP/HTTP JSON собирается server/otel.py и уходит в Tempo фоновой очередью.
Здесь сторожатся обещания трейса: один trace_id с логами (16→32 hex), вложенность спанов,
типы атрибутов (числа — числами), стоимость в рублях на инференсе и итог на прогоне,
исход инструмента, статус ошибки и честное выключение без ABOP_OTEL_URL.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def _включить(monkeypatch):
    """Включить экспорт в памяти: без фоновой задачи и сети, отправка — в список."""
    from server import otel
    отправлено: list[dict] = []

    async def _post(payload):
        отправлено.append(payload)

    monkeypatch.setattr(otel, "_URL", "http://tempo:4318")
    monkeypatch.setattr(otel, "_post", _post)
    monkeypatch.setattr(otel, "_ensure_task", lambda loop: None)
    otel._PENDING.clear()
    return otel, отправлено


def _спаны(отправлено):
    assert len(отправлено) == 1, "ожидалась одна OTLP-отправка"
    rs = отправлено[0]["resourceSpans"][0]
    assert rs["resource"]["attributes"][0]["key"] == "service.name"
    return {s["name"]: s for s in rs["scopeSpans"][0]["spans"]}


def _атрибуты(sp):
    return {a["key"]: a["value"] for a in sp["attributes"]}


def test_дерево_спанов_и_типы_атрибутов(monkeypatch):
    otel, отправлено = _включить(monkeypatch)
    from server import observability as obs

    async def _сцена():
        obs.trace_id_var.set("abcdef0123456789")
        async with otel.span("abop.run", **{"abop.agent": "a1"}) as run:
            async with otel.span("gen_ai.chat", **{"gen_ai.request.model": "qwen"}) as chat:
                chat.set(**{"gen_ai.usage.input_tokens": 10, "abop.cost_rub": 0.0012})
        return run

    run = asyncio.run(_сцена())
    asyncio.run(otel.flush())

    спаны = _спаны(отправлено)
    чат = спаны["gen_ai.chat"]
    assert чат["traceId"] == "abcdef0123456789" + "0" * 16, "trace_id должен сшиваться с логами (16→32 hex)"
    assert чат["parentSpanId"] == спаны["abop.run"]["spanId"], "инференс — ребёнок хода"
    assert чат["traceId"] == спаны["abop.run"]["traceId"]
    a = _атрибуты(чат)
    assert a["gen_ai.usage.input_tokens"] == {"intValue": "10"}
    assert a["abop.cost_rub"] == {"doubleValue": 0.0012}
    assert a["abop.trace_id"] == {"stringValue": "abcdef0123456789"}, "короткий trace_id нужен для поиска"
    assert int(чат["startTimeUnixNano"]) <= int(чат["endTimeUnixNano"])
    assert run.attrs["abop.agent"] == "a1"


def test_выключено_без_url(monkeypatch):
    from server import otel
    monkeypatch.setattr(otel, "_URL", "")
    otel._PENDING.clear()

    async def _сцена():
        async with otel.span("abop.run", x=1) as sp:
            sp.set(y=2)
            sp.set_error(RuntimeError("нет"))   # no-op не должен падать

    asyncio.run(_сцена())
    assert otel._PENDING == []
    assert asyncio.run(otel.flush()) == 0


def test_ошибка_даёт_статус_error(monkeypatch):
    otel, отправлено = _включить(monkeypatch)

    async def _сцена():
        try:
            async with otel.span("abop.tool", **{"abop.tool.name": "x"}):
                raise ValueError("boom")
        except ValueError:
            pass

    asyncio.run(_сцена())
    asyncio.run(otel.flush())
    sp = _спаны(отправлено)["abop.tool"]
    assert sp["status"]["code"] == 2
    assert "ValueError" in sp["status"]["message"]


def test_инструмент_отмечает_исход(monkeypatch):
    """Обёртка run_tool не меняет ответ, но кладёт исход в спан: blocked/dry_run/denied/error/ok."""
    otel, отправлено = _включить(monkeypatch)
    from server import skill_tools as st

    исходы = {
        "dry": "dry_run: действие подготовлено, не выполнено",
        "blocked": '{"guardrail": "заблокировано", "reason": "x"}',
        "denied": "инструмент «zzz» не разрешён навыку s1; доступны: —",
        "err": "ошибка инструмента yyy: RuntimeError: boom",
        "ok": "результат",
    }

    async def _сцена():
        for имя, ответ in исходы.items():
            async def _ядро(*a, _o=ответ, **kw):
                return _o
            monkeypatch.setattr(st, "_run_tool_core", _ядро)
            assert await st.run_tool("s1", имя, {}) == ответ

    asyncio.run(_сцена())
    asyncio.run(otel.flush())
    assert len(отправлено) == 1
    списки = отправлено[0]["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert len(списки) == len(исходы)
    по_имени = {}
    for sp in списки:
        assert sp["name"] == "abop.tool"
        по_имени[_атрибуты(sp)["abop.tool.name"]["stringValue"]] = _атрибуты(sp)
    assert по_имени["dry"]["abop.tool.outcome"] == {"stringValue": "dry_run"}
    assert по_имени["blocked"]["abop.tool.outcome"] == {"stringValue": "blocked"}
    assert по_имени["denied"]["abop.tool.outcome"] == {"stringValue": "denied"}
    assert по_имени["err"]["abop.tool.outcome"] == {"stringValue": "error"}
    assert по_имени["ok"]["abop.tool.outcome"] == {"stringValue": "ok"}


def test_ход_несёт_итоговую_стоимость(monkeypatch):
    otel, отправлено = _включить(monkeypatch)
    from server import run_exec

    async def _ядро(*a, **kw):
        return {"saved": {"id": "run-1"},
                "result": {"run_metrics": {"cost": {"rub": 1.23, "input_tokens": 100, "output_tokens": 50}}}}

    monkeypatch.setattr(run_exec, "_execute_agent_run", _ядро)
    r = asyncio.run(run_exec.execute_agent_run({"id": "a1", "name": "Агент", "family": "finance"},
                                               {}, "u1", job_id="job-9"))
    asyncio.run(otel.flush())

    assert r["saved"]["id"] == "run-1"
    sp = _спаны(отправлено)["abop.run"]
    a = _атрибуты(sp)
    assert a["abop.cost_rub_total"] == {"doubleValue": 1.23}
    assert a["abop.tokens_total"] == {"intValue": "150"}
    assert a["abop.saved_run_id"] == {"stringValue": "run-1"}
    assert a["abop.department"] == {"stringValue": "finance"}


def test_stop_досылает_хвост_очереди(monkeypatch):
    """Хвост аудита 06.12: shutdown дожимает накопленное — спаны, ждущие в _PENDING
    (воркера нет или их меньше порога пробуждения), уходят до конца очереди."""
    otel, отправлено = _включить(monkeypatch)

    async def _сцена():
        async with otel.span("abop.run", x=1):
            pass           # спан закрылся и лёг в _PENDING (воркер отключён настройкой)
        assert otel._PENDING, "спан должен ждать в очереди"
        n = await otel.stop()
        assert n == 1, "stop обязан дослать ожидающий спан"
        assert otel._PENDING == [] and otel._TASK is None

    asyncio.run(_сцена())
    assert _спаны(отправлено)["abop.run"]["traceId"], "хвост дошёл до OTLP-отправки"


def test_stop_останавливает_живого_воркера(monkeypatch):
    """stop() будит спящего воркера, тот выходит и досылает своё — воркер не остаётся
    висеть после shutdown, очередь пустеет."""
    from server import otel
    отправлено: list[dict] = []

    async def _post(payload):
        отправлено.append(payload)

    monkeypatch.setattr(otel, "_URL", "http://tempo:4318")
    monkeypatch.setattr(otel, "_post", _post)
    otel._PENDING.clear()
    otel._TASK = None
    otel._EVENT = None

    async def _сцена():
        async with otel.span("abop.run", x=1):
            pass          # спанов < порога 50: воркер создан, но спит
        assert otel._TASK is not None and not otel._TASK.done(), "воркер должен жить"
        await otel.stop()
        assert otel._TASK is None, "воркер обязан остановиться"
        assert otel._PENDING == [], "очередь должна опустеть"

    asyncio.run(_сцена())
    assert len(отправлено) == 1, "спан спящего воркера должен уйти одной отправкой"


def test_инференс_пишет_стоимость(monkeypatch):
    """clients.chat оставляет спан с моделью/токенами и посчитанной стоимостью в рублях."""
    otel, отправлено = _включить(monkeypatch)
    from server import clients as cl, providers_store as ps, pricing

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "ответ"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 50}}

    class _Cli:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **kw):
            return _Resp()

    monkeypatch.setattr(cl, "_PROFILE_TS", 1.0)   # не читать PG-кэш профиля
    monkeypatch.setattr(cl, "_route", lambda m: ("http://llm", "k", m))
    monkeypatch.setattr(cl.httpx, "AsyncClient", _Cli)
    monkeypatch.setattr(cl, "_admission", lambda: asyncio.Semaphore(4))
    monkeypatch.setattr(ps, "цены", lambda m: None)   # тарифы — из таблицы pricing
    ожидаем = pricing.cost_rub("test-model", 100, 50)

    r = asyncio.run(cl.chat([{"role": "user", "content": "привет"}], model="test-model"))
    asyncio.run(otel.flush())

    assert r["text"] == "ответ" and r["input_tokens"] == 100
    a = _атрибуты(_спаны(отправлено)["gen_ai.chat"])
    assert a["gen_ai.request.model"] == {"stringValue": "test-model"}
    assert a["gen_ai.usage.output_tokens"] == {"intValue": "50"}
    assert a["abop.cost_rub"] == {"doubleValue": ожидаем}
    assert a["abop.provider"] == {"stringValue": "routeai"}

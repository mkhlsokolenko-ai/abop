"""OTel-спаны (P1-7): ход / инференс / инструмент с cost-атрибутами в рублях.

Без SDK и новых зависимостей: OTLP/HTTP JSON собираем сами (как метрики Prometheus
в observability.py — hand-rolled), отправляем фоновой очередью в Tempo или OTel Collector
(`ABOP_OTEL_URL`, например `http://tempo:4318`). Переменная пуста — спаны не рождаются
и накладных расходов нет.

trace_id — тот же, что в логах (observability.trace_id_var, 16 hex), дополненный нулями
до 32 hex, как требует OTel: один ключ сшивает Loki и Tempo, а ссылка «OpenTelemetry»
в рейле превращается в рабочий TraceQL-запрос. Атрибут `abop.trace_id` хранит исходные
16 hex — по нему трейс ищется и после смены формата ссылки.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import os
import secrets
import time

_URL = os.getenv("ABOP_OTEL_URL", "").rstrip("/")
_QUEUE_MAX = 2000
_PENDING: list[dict] = []
_EVENT: "asyncio.Event | None" = None
_TASK: "asyncio.Task | None" = None
_STOP = False

_trace_var: contextvars.ContextVar[str] = contextvars.ContextVar("otel_trace", default="")
_span_var: contextvars.ContextVar[str] = contextvars.ContextVar("otel_span", default="")


def enabled() -> bool:
    return bool(_URL)


def _now_ns() -> int:
    return int(time.time() * 1e9)


def _value(v):
    """Значение атрибута в OTLP-модели: тип важен — Tempo/Brave хранят числа числами."""
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, (list, tuple)):
        return {"arrayValue": {"values": [_value(x) for x in v]}}
    return {"stringValue": str(v)[:1000]}


class Span:
    """Открытый спан. `set()` — атрибуты, ставшие известными после факта (токены, стоимость)."""

    def __init__(self, name: str, attrs: dict, trace: str, span_id: str, parent: str):
        self.name = name
        self.attrs = {k: v for k, v in attrs.items() if v is not None}
        self.trace = trace
        self.span_id = span_id
        self.parent = parent
        self.start_ns = _now_ns()
        self.status = 0
        self.status_message = ""
        self.ended = False

    def set(self, **attrs) -> None:
        self.attrs.update({k: v for k, v in attrs.items() if v is not None})

    def set_error(self, ex: BaseException) -> None:
        self.status = 2
        self.status_message = f"{type(ex).__name__}: {str(ex)[:300]}"

    def _end(self) -> None:
        if self.ended:
            return
        self.ended = True
        sp = {
            "traceId": self.trace,
            "spanId": self.span_id,
            "name": self.name,
            "kind": 1,   # INTERNAL: все спаны живут внутри одного процесса
            "startTimeUnixNano": str(self.start_ns),
            "endTimeUnixNano": str(_now_ns()),
            "attributes": [{"key": k, "value": _value(v)} for k, v in self.attrs.items()],
            "status": {"code": self.status},
        }
        if self.parent:
            sp["parentSpanId"] = self.parent
        if self.status_message:
            sp["status"]["message"] = self.status_message
        _put(sp)


class _NoopSpan:
    def set(self, **attrs) -> None:
        pass

    def set_error(self, ex: BaseException) -> None:
        pass


@contextlib.asynccontextmanager
async def span(name: str, **attrs):
    """Спан с текущим контекстом: вложенный вызов наследует trace и родителя (contextvars,
    поэтому параллельные ветви gather не путают родителей). Выключено — no-op."""
    if not _URL:
        yield _NoopSpan()
        return
    parent = _span_var.get()
    trace = _trace_var.get()
    if not trace:
        from .observability import current_trace_id
        base = current_trace_id()
        trace = (base + "0" * 32)[:32] if base and base != "-" else secrets.token_hex(16)
    # Короткий trace_id кладётся на КАЖДЫЙ спан: по нему ищут и дочерние (TraceQL по атрибуту).
    # Хвост трассы — всегда нули-дополнение, поэтому первые 16 hex = исходный лог-trace_id.
    attrs.setdefault("abop.trace_id", trace[:16])
    sp = Span(name, attrs, trace, secrets.token_hex(8), parent)
    t_trace = _trace_var.set(trace)
    t_span = _span_var.set(sp.span_id)
    try:
        yield sp
    except BaseException as ex:
        sp.set_error(ex)
        raise
    finally:
        sp._end()
        _trace_var.reset(t_trace)
        _span_var.reset(t_span)


def _put(sp: dict) -> None:
    _PENDING.append(sp)
    if len(_PENDING) > _QUEUE_MAX:
        del _PENDING[: len(_PENDING) - _QUEUE_MAX]
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return   # вне цикла (импорт/синхронные сценарии) — останется до ближайшего flush
    _ensure_task(loop)
    if _EVENT is not None and len(_PENDING) >= 50:
        _EVENT.set()


def _ensure_task(loop: asyncio.AbstractEventLoop) -> None:
    global _TASK, _EVENT, _STOP
    if _TASK is not None and not _TASK.done():
        return
    _STOP = False
    _EVENT = asyncio.Event()
    _TASK = loop.create_task(_worker())


async def _worker() -> None:
    while not _STOP:
        if _EVENT is None:
            return
        try:
            await asyncio.wait_for(_EVENT.wait(), 2.0)
        except asyncio.TimeoutError:
            pass
        _EVENT.clear()
        await flush()


async def stop() -> int:
    """Остановка: разбудить воркер, дождаться его выхода и дослать остаток очереди —
    хвост спанов не теряется на shutdown (аудит 06.12). Возвращает число отправленных
    за этот вызов спанов; ошибки отправки глотает flush(), как и в работе."""
    global _TASK
    _STOP = True
    if _EVENT is not None:
        _EVENT.set()
    if _TASK is not None:
        # shield: по таймауту ждущий отменяется, а воркер досылает свой пакет сам
        with contextlib.suppress(BaseException):
            await asyncio.wait_for(asyncio.shield(_TASK), 7.0)
        _TASK = None
    отправлено = 0
    while _PENDING:
        n = await flush()
        if not n:
            break   # пакет изъят и потерян (Tempo недоступен) — повтор цикла бессмыслен
        отправлено += n
    return отправлено


async def flush() -> int:
    """Отправить накопленное. Ошибка отправки не роняет приложение (Tempo недоступен —
    трейсы теряются, работа продолжается, как у Loki-очереди в observability)."""
    if not _PENDING:
        return 0
    batch = _PENDING[:500]
    del _PENDING[:500]
    payload = {
        "resourceSpans": [{
            "resource": {"attributes": [
                {"key": "service.name", "value": {"stringValue": "abop-webapi"}},
            ]},
            "scopeSpans": [{"scope": {"name": "abop", "version": "1"}, "spans": batch}],
        }],
    }
    try:
        await _post(payload)
    except Exception:  # noqa: BLE001 — наблюдаемость не имеет права ронять прогон
        pass
    return len(batch)


async def _post(payload: dict) -> None:
    import httpx
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.post(_URL + "/v1/traces", json=payload,
                         headers={"Content-Type": "application/json"})
        r.raise_for_status()

"""Observability spine (Фаза 0 «большого скачка»): trace_id, структурные логи и лёгкие метрики
БЕЗ внешних зависимостей (prometheus_client не тянем — реестр in-process, hand-rolled).

Фундамент ПЕРЕД async-исполнением/мультинодами: нельзя масштабировать то, что не видно.
Даёт сквозной trace_id (запрос→прогон→доставка), тайминги, счётчики прогонов/находок/стоимости/
доставки и эндпоинт /metrics (формат Prometheus). См. docs/CONCEPT_SCALING_OBSERVABILITY.md §12а.
"""
from __future__ import annotations

import contextvars
import json
import os
import logging
import asyncio
import time
import weakref
import uuid
from collections import defaultdict

from .config import settings

# ── сквозной идентификатор трассировки (контекст запроса) ──
trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("trace_id", default="-")


def new_trace_id() -> str:
    return uuid.uuid4().hex[:16]


def current_trace_id() -> str:
    return trace_id_var.get()


# ── лёгкий реестр метрик (in-process; переживёт до Prometheus-экспорта) ──
_counters: dict = defaultdict(float)
_hist: dict = defaultdict(lambda: {"count": 0, "sum": 0.0, "buckets": defaultdict(int)})
_BUCKETS = [0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300]  # секунды


def inc(name: str, val: float = 1.0, **labels) -> None:
    _counters[(name, tuple(sorted((k, str(v)) for k, v in labels.items())))] += val


_gauges: dict = {}


def gauge(name: str, val: float, **labels) -> None:
    """Текущее значение (глубина очереди, RSS, число воркеров) — перезаписывается, не суммируется."""
    _gauges[(name, tuple(sorted((k, str(v)) for k, v in labels.items())))] = float(val)


def observe(name: str, val: float, **labels) -> None:
    h = _hist[(name, tuple(sorted((k, str(v)) for k, v in labels.items())))]
    h["count"] += 1
    h["sum"] += val
    for b in _BUCKETS:
        if val <= b:
            h["buckets"][b] += 1
    h["buckets"]["+Inf"] += 1


def counter_total(name: str) -> float:
    """Сумма счётчика по всем лейблам (in-process) — для статусных ручек UI."""
    return float(sum(v for (n, _), v in _counters.items() if n == name))


def _fmt_labels(labels) -> str:
    if not labels:
        return ""
    return "{" + ",".join('%s="%s"' % (k, v) for k, v in labels) + "}"


def render_prometheus() -> str:
    """Метрики в текстовом формате Prometheus (для scrape)."""
    lines: list[str] = []
    typed: set[str] = set()
    for (name, labels), val in sorted(_counters.items(), key=lambda x: x[0][0]):
        if name not in typed:
            lines.append(f"# TYPE {name} counter")
            typed.add(name)
        lines.append(f"{name}{_fmt_labels(labels)} {val}")
    for (name, labels), val in sorted(_gauges.items(), key=lambda x: x[0][0]):
        if name not in typed:
            lines.append(f"# TYPE {name} gauge")
            typed.add(name)
        lines.append(f"{name}{_fmt_labels(labels)} {val}")
    for (name, labels), h in sorted(_hist.items(), key=lambda x: x[0][0]):
        if name not in typed:
            lines.append(f"# TYPE {name} histogram")
            typed.add(name)
        base = dict(labels)
        for b in _BUCKETS + ["+Inf"]:
            bl = _fmt_labels(tuple(sorted({**base, "le": str(b)}.items())))
            lines.append(f"{name}_bucket{bl} {h['buckets'].get(b, 0)}")
        lines.append(f"{name}_count{_fmt_labels(labels)} {h['count']}")
        lines.append(f"{name}_sum{_fmt_labels(labels)} {round(h['sum'], 4)}")
    return "\n".join(lines) + "\n"


def snapshot() -> dict:
    """JSON-срез метрик (для /api/observability и дашбордов внутри ABOP)."""
    return {
        "counters": [{"name": n, "labels": dict(l), "value": v} for (n, l), v in _counters.items()],
        "gauges": [{"name": n, "labels": dict(l), "value": v} for (n, l), v in _gauges.items()],
        "histograms": [{"name": n, "labels": dict(l), "count": h["count"], "sum": round(h["sum"], 4)}
                       for (n, l), h in _hist.items()],
    }


# ── структурный лог (одна JSON-строка на событие, с trace_id) ──
# Свой handler на stdout — чтобы события были видны в `docker logs` независимо от конфигурации uvicorn
# (logging.basicConfig под uvicorn не вызывается → без этого INFO-события ABOP не печатались).
_log = logging.getLogger("abop")
if not _log.handlers:
    import sys as _sys
    _h = logging.StreamHandler(_sys.stdout)
    _h.setFormatter(logging.Formatter("%(message)s"))
    _log.addHandler(_h)
    _log.setLevel(getattr(logging, str(settings.log_level).upper(), logging.INFO))
    _log.propagate = False


# Подписчики SSE-ленты (ADR-092): веб-консоль видит события вживую без Grafana.
# Слабые ссылки — умершее соединение не держится и не роняет источник.
_SUBS: "weakref.WeakSet[asyncio.Queue]" = weakref.WeakSet()

# ── FR-14 (ADR-100): события — в Loki. Push асинхронно в фоне, ограниченной очередью:
# трассировка не должна ронять работу и не должна забивать ингест при недоступном Loki.
_LOKI_URL = os.getenv("ABOP_LOKI_URL", "").rstrip("/")
_LOKI_Q: "asyncio.Queue[dict]" = asyncio.Queue(maxsize=2000)
_LOKI_TASK: asyncio.Task | None = None


def _loki_put(rec: dict) -> None:
    if not _LOKI_URL:
        return
    try:
        _LOKI_Q.put_nowait(rec)
    except asyncio.QueueFull:
        pass   # переполнилась — событие не критично, очередь придёт в порядок


async def _loki_loop() -> None:
    import httpx
    while True:
        rec = await _LOKI_Q.get()
        batch = [rec]
        try:
            while len(batch) < 100:
                batch.append(_LOKI_Q.get_nowait())
        except asyncio.QueueEmpty:
            pass
        try:
            ts = str(int(float(rec.get("ts", 0)) * 1e9))
            async with httpx.AsyncClient(timeout=4) as c:
                await c.post(
                    _LOKI_URL + "/loki/api/v1/push", headers={"Content-Type": "application/json"},
                    json={"streams": [{"stream": {"job": "abop", "event": str(rec.get("event") or ""),
                                                 "level": str(rec.get("level") or "info"),
                                                 "trace_id": str(rec.get("trace_id") or "-")},
                                      "values": [[ts, json.dumps(rec, ensure_ascii=False)] for rec in batch]}]})
        except Exception:  # noqa: BLE001 — Loki недоступен: очередь не роняет приложение
            pass


def _loki_start() -> None:
    global _LOKI_TASK
    if _LOKI_URL and _LOKI_TASK is None:
        try:
            _LOKI_TASK = asyncio.get_event_loop().create_task(_loki_loop())
        except RuntimeError:
            pass   # нет цикла (импорт вне приложения) — ничего, старт из startup


def подписаться() -> "asyncio.Queue":
    q = asyncio.Queue(maxsize=200)
    _SUBS.add(q)
    return q


def log_event(level: str, event: str, **fields) -> None:
    rec = {"ts": round(time.time(), 3), "trace_id": current_trace_id(), "event": event, "level": level}
    rec.update({k: v for k, v in fields.items() if v is not None})
    _log.log(getattr(logging, level.upper(), logging.INFO), json.dumps(rec, ensure_ascii=False))
    _loki_put(rec)
    for q in list(_SUBS):   # доставляем вживую; переполнение = пропускаем (лента не backlog)
        try:
            q.put_nowait(rec)
        except Exception:  # noqa: BLE001 — подписчик отстал — его право
            pass

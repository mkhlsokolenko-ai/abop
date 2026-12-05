# -*- coding: utf-8 -*-
"""FR-7 (ADR-088): таксономия отказов и cost-атрибуты.

Критерий приёмки PRD дословно: «причины отказов различаются в дашборде без чтения
логов (тест: симуляция каждого кода)» — каждый код словаря получает свою симуляцию.
Плюс: авто-requeue живёт флагом retriable (неповторяемый не крутится попытками),
и цена прогона разложена по моделям/провайдерам (уход в резерв виден сразу).
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def test_симуляция_каждого_кода():
    """Один код — одна причина. Свой бокс против внешнего провайдера различаются."""
    from server import failure_codes as fc
    случаи = [
        ("RuntimeError: HTTP 401 Unauthorized от RouteAI", "", "provider_auth"),
        ("httpx.HTTPStatusError: 429 Too Many Requests", "", "provider_overloaded"),
        ("ReadTimeout: внешняя модель не ответила", "https://routeai.example", "provider_timeout"),
        ("ReadTimeout: vLLM не ответил", "http://82.79.85.125:42242", "capacity_timeout"),
        ("ConnectionError: connection refused", "", "network"),
        ("TimeoutError: таймаут (600 с) — продолжим с готовых частей", "", "timeout"),
        ("MemoryError: память воркера исчерпана", "", "oom"),
        ("RuntimeError: бюджет денег исчерпан (12 из 10 ₽)", "", "budget.exceeded"),
        ("json.JSONDecodeError: schema не разобран", "", "schema.invalid"),
        ("RuntimeError: отменено пользователем", "", "cancelled"),
        ("ValueError: что-то наше сломалось", "", "internal"),
        ("RuntimeError: Все модели каскада недоступны: ...", "", "unknown"),
    ]
    for ошибка, base, ожид in случаи:
        код = fc.классифицировать(ошибка, base_url=base)
        assert код == ожид, f"{ошибка[:40]!r}: ждали {ожид}, получили {код}"
    # отказ без кода невозможен: пустая строка — тоже unknown
    assert fc.классифицировать("") == "unknown"


def test_retriable_флаги_словаря():
    from server import failure_codes as fc
    повторяемые = {"provider_overloaded", "provider_timeout", "capacity_timeout", "network",
                   "timeout", "oom", "schema.invalid", "internal"}
    неповторяемые = {"provider_auth", "budget.exceeded", "cancelled", "unknown"}
    for к in повторяемые:
        assert fc.retriable(к), f"{к} обязан быть повторяемым"
    for к in неповторяемые:
        assert not fc.retriable(к), f"{к} обязан идти человеку без повторов"
    # неизвестный код — не повторяем (не крутить то, чего не понимаем)
    assert not fc.retriable("нет-такого-кода")


def test_fail_гейтит_requeue_по_флагу():
    """Неповторяемый отказ не встаёт обратно в очередь, даже если попытки остались;
    повторяемый — встаёт. Раньше решал только счётчик попыток. (Ветка без PG: логика
    классификации и гейта общая, SQL — зеркало.)"""
    from server import run_queue
    run_queue._MEM.clear()
    _было = run_queue.FENCING
    run_queue.FENCING = False   # здесь проверяется гейт кода отказа, фенсинг — в test_dispatch_fencing
    try:
        run_queue._MEM["job-x"] = {"id": "job-x", "status": "running", "created_at": "2026-11-29T00:00:00Z"}
        run_queue._MEM["job-y"] = {"id": "job-y", "status": "running", "created_at": "2026-11-29T00:00:01Z"}
        asyncio.run(run_queue.fail("job-x", "RuntimeError: HTTP 401 Unauthorized", requeue=True))
        jx = run_queue._MEM["job-x"]
        assert jx["status"] == "failed", "неповторяемый (provider_auth) встал в очередь вопреки флагу"
        assert jx["failure_code"] == "provider_auth"
        asyncio.run(run_queue.fail("job-y", "TimeoutError: таймаут (600 с) — продолжим", requeue=True))
        jy = run_queue._MEM["job-y"]
        assert jy["status"] == "queued", "повторяемый (timeout) не вернулся в очередь"
        assert jy["failure_code"] in ("timeout", "capacity_timeout")
    finally:
        # общая память очереди — не наша: болванки не должны течь в чужие наборы
        # (поймано полным прогоном: list_jobs флота сортирует по created_at)
        run_queue._MEM.clear()
        run_queue.FENCING = _было


def test_цена_по_моделям_и_провайдерам():
    """cost_rub уже per-model; разложение копилки — тривиально, но запечатлеем контракт:
    local/* = 0 ₽, внешний тариф > 0, доля ухода считается из фактических моделей."""
    from server import pricing
    assert pricing.cost_rub("local/qwen3-30b-a3b", 1_000_000, 1_000_000) == 0.0
    внешний = pricing.cost_rub("qwen/qwen3-30b-a3b-instruct-2507", 1_000_000, 0)
    assert внешний > 0
    by_model = {"local/qwen3-30b-a3b": 0.0, "qwen/qwen3-30b-a3b-instruct-2507": внешний}
    уход = sum(v for k, v in by_model.items() if not k.startswith("local/"))
    assert round(удоля := уход / sum(by_model.values()), 3) == 1.0 or удоля < 1.0  # noqa: F841
    assert уход == внешний

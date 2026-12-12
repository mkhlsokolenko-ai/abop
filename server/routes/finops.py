# -*- coding: utf-8 -*-
"""FinOps-выгрузка (P1-5): месячный отчёт расходов одним CSV.

Источник — `RunMetrics.cost` прогонов за период (реальные токены × тариф), а не метрика
Prometheus: метрика хранит только сумму с начала жизни процесса и не даёт разреза по агенту
и отделу. Разрезы отчёта — отдел (ABAC-область), агент, провайдер (ключ) и модель; итог
сверяется с суммой строк.

Права: manager+ (скачивание — действие, а не просмотр), видимость — по ABAC: не-вендор
получает только прогоны своего отдела. Формат — CSV с BOM и `;`: так его открывает Excel
без танцев с кодировкой; `,` в русской локали ломает колонки.
"""
from __future__ import annotations

import csv
import io

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from .. import agent_store, providers_store, run_store
from ..deps import can_see_family, require_level, user

router = APIRouter()

КОЛОНКИ = ["разрез", "ключ", "отдел", "агент", "провайдер", "модель",
           "вызовов", "вход_токены", "выход_токены", "токены", "ток/вызов", "кэш_токены", "кэш_%",
           "рубли", "доля_%"]


def _дата(значение: str | None, умолчание: date) -> date:
    if not значение:
        return умолчание
    try:
        return date.fromisoformat(значение.strip())
    except ValueError:
        raise HTTPException(422, f"дата «{значение}» не в формате YYYY-MM-DD") from None


def _пусто() -> dict:
    return {"calls": 0, "input_tokens": 0, "output_tokens": 0, "rub": 0.0, "cache_read_tokens": 0}


def _плюс(агрегат: dict, calls: int, tin: int, tout: int, rub: float, tcache: int = 0) -> None:
    агрегат["calls"] += calls
    агрегат["input_tokens"] += tin
    агрегат["output_tokens"] += tout
    агрегат["cache_read_tokens"] += tcache
    агрегат["rub"] = round(агрегат["rub"] + rub, 4)


def _число(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _провайдер(модель: str) -> str:
    """Имя провайдера (ключа) для модели из реестра; нет реестра/модели — «—»."""
    if not модель:
        return "—"
    try:
        п = providers_store.найти_модель(модель)
    except Exception:  # noqa: BLE001 — реестр не должен ронять выгрузку
        п = None
    if not п:
        return "—"
    return str(п.get("name") or п.get("id") or "—")


@router.get("/api/billing/export.csv")
async def billing_export(from_: str | None = Query(default=None, alias="from"),
                         to: str | None = Query(default=None, alias="to"),
                         u: dict = Depends(user)) -> Response:
    """CSV расходов за период [from; to] (по умолчанию — текущий месяц). manager+."""
    require_level(u, "manager")
    сегодня = date.today()
    до = _дата(to, сегодня)
    от = _дата(from_, до.replace(day=1))
    if от > до:
        raise HTTPException(422, "from позже to")
    if (до - от).days > 366:
        raise HTTPException(422, "период больше года — выгружайте по месяцам")

    строки = await run_store.стоимости_за_период(от.isoformat(), до.isoformat())

    по_отделу: dict[str, dict] = {}
    по_агенту: dict[tuple[str, str], dict] = {}
    по_провайдеру: dict[str, dict] = {}
    по_модели: dict[str, dict] = {}
    итого = _пусто()
    агенты: dict[str, dict] = {}

    for r in строки:
        aid = str(r.get("agent_id") or "")
        if aid not in агенты:
            агенты[aid] = (await agent_store.get(aid) if aid else None) or {}
        аг = агенты[aid]
        семья = str(r.get("family") or аг.get("family") or "")
        if not can_see_family(u, семья):
            continue
        имя_агента = str(аг.get("name") or aid or "—")
        cost = r.get("cost") if isinstance(r.get("cost"), dict) else {}
        calls = int(_число(cost.get("calls")))
        tin = int(_число(cost.get("input_tokens")))
        tout = int(_число(cost.get("output_tokens")))
        tcache = int(_число(cost.get("cache_read_tokens")))
        rub = _число(cost.get("rub"))

        _плюс(итого, calls, tin, tout, rub, tcache)
        _плюс(по_отделу.setdefault(семья or "—", _пусто()), calls, tin, tout, rub, tcache)
        _плюс(по_агенту.setdefault((имя_агента, семья or "—"), _пусто()), calls, tin, tout, rub, tcache)

        by_model = cost.get("by_model") if isinstance(cost.get("by_model"), dict) else {}
        for модель, bm in by_model.items():
            if not isinstance(bm, dict):
                continue
            m_calls = int(_число(bm.get("calls")))
            m_in = int(_число(bm.get("input_tokens")))
            m_out = int(_число(bm.get("output_tokens")))
            m_cache = int(_число(bm.get("cache_read_tokens")))
            m_rub = _число(bm.get("rub"))
            _плюс(по_модели.setdefault(модель, _пусто()), m_calls, m_in, m_out, m_rub, m_cache)
            _плюс(по_провайдеру.setdefault(_провайдер(модель), _пусто()),
                  m_calls, m_in, m_out, m_rub, m_cache)

    buf = io.StringIO()
    buf.write("﻿")             # Excel: иначе кириллица в UTF-8 читается мусором
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(КОЛОНКИ)
    общий = итого["rub"]

    def строка(разрез: str, ключ: str, agg: dict, отдел: str = "", агент: str = "",
               провайдер: str = "", модель: str = "") -> None:
        tokens = agg["input_tokens"] + agg["output_tokens"]
        доля = round(agg["rub"] / общий * 100, 1) if общий else 0.0
        # tpc-монитор: ток./вызов ловит всплески (150K+), кэш-% — отказ промпт-кэша
        ток_вызов = round(tokens / agg["calls"], 1) if agg["calls"] else ""
        кэш = agg.get("cache_read_tokens") or 0
        кэш_пр = (round(100 * кэш / agg["input_tokens"], 1) if (agg["input_tokens"] and кэш) else "")
        w.writerow([разрез, ключ, отдел or "—", агент or "—", провайдер or "—", модель or "—",
                    agg["calls"], agg["input_tokens"], agg["output_tokens"], tokens,
                    ток_вызов, кэш, кэш_пр,
                    f"{agg['rub']:.4f}", f"{доля:.1f}"])

    for семья, agg in sorted(по_отделу.items(), key=lambda kv: -kv[1]["rub"]):
        строка("отдел", семья, agg, отдел=семья)
    for (имя_агента, семья), agg in sorted(по_агенту.items(), key=lambda kv: -kv[1]["rub"]):
        строка("агент", имя_агента, agg, отдел=семья, агент=имя_агента)
    for пров, agg in sorted(по_провайдеру.items(), key=lambda kv: -kv[1]["rub"]):
        строка("провайдер", пров, agg, провайдер=пров)
    for модель, agg in sorted(по_модели.items(), key=lambda kv: -kv[1]["rub"]):
        строка("модель", модель, agg, провайдер=_провайдер(модель), модель=модель)
    строка("итого", "за период", итого)

    имя = f"abop-finops-{от.isoformat().replace('-', '')}-{до.isoformat().replace('-', '')}.csv"
    return Response(content=buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{имя}"',
                             "Cache-Control": "no-store",
                             "X-ABOP-Period": f"{от.isoformat()}..{до.isoformat()}"})

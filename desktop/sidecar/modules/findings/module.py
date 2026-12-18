"""Модуль «Находки» — журнал расхождений пилота 1С + нормы канона + разметка пакетом.

В журнале прогонов находки лежат внутри конкретного прогона: чтобы увидеть картину по всем, надо
было открыть десяток карточек подряд. Здесь они сведены в один список со своим смыслом: что не
сходится, откуда это видно, чем грозит и что проверить — с ссылкой на первичный документ 1С.

Разметка находок (слово владельца 14.12 «делай что осталось») уезжает пакетом в реестр ABOP
(decide-batch): в журнале пишется КАЖДАЯ находка, право manager+ и допустимость решает сервер —
две разные истины не появляются, у ручки одна. Нормы канона (§5.14) — витрина: правило ссылается
на норму ключом НСИ, здесь видно, не писано ли оно под старую редакцию.
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ... import abop_client as abop

MANIFEST = {"id": "findings", "title": "Находки", "icon": "findings", "ui": "findings", "order": 27}
router = APIRouter()


def _err(e: "abop.AbopError") -> JSONResponse:
    return JSONResponse({"ok": False, "error": e.detail, "status": e.status},
                        status_code=e.status if 400 <= e.status < 600 else 502)


@router.get("/canon")
def canon_list() -> dict:
    """Нормы канона: ключ, источник, версия, есть ли ревизии. Право решает сервер (manager+)."""
    try:
        return {"ok": True, **(abop.canon_list() or {})}
    except abop.AbopError as e:
        return _err(e)


@router.get("/canon/{key}")
def canon_get(key: str) -> dict:
    """Норма целиком: текст-срез, ревизии, дифф двух последних. 404 приходит честно — правило
    может ссылаться ключом мимо реестра, и «нормы нет» это данные, а не тишина."""
    try:
        return {"ok": True, **(abop.canon_get(key) or {})}
    except abop.AbopError as e:
        return _err(e)


class MarkIn(BaseModel):
    ids: list = []
    состояние: str = ""
    почему: str = ""
    до: str = ""


@router.post("/mark")
def findings_mark(body: MarkIn) -> dict:
    """Разметка находок пакетом → реестр ABOP (decide-batch). Сервер пишет в журнал каждую
    находку, требует уровня менеджера и дату «до» для состояния «отложено» — слепой разметки
    из десктопа не будет: без причины и срока ручка откажет."""
    try:
        итог = abop.findings_decide_batch([str(x) for x in (body.ids or [])],
                                          body.состояние, body.почему, body.до)
        return {"ok": True, **(итог or {})}
    except abop.AbopError as e:
        return _err(e)


@router.post("/verify/{finding_id}")
def findings_verify(finding_id: str) -> dict:
    """«Проверить повторно» карточки доказательств: сервер перечитывает клиента и сверяет
    детерминированно (до трёх минут). Право manager+ и «только подтверждённая» решает сервер."""
    try:
        return {"ok": True, **(abop.findings_verify(finding_id) or {})}
    except abop.AbopError as e:
        return _err(e)


@router.get("/history/{finding_id}")
def findings_history(finding_id: str) -> dict:
    """«История решений» карточки: запись реестра по одной находке — кто, когда и почему решал."""
    try:
        return {"ok": True, **(abop.finding_history(finding_id) or {})}
    except abop.AbopError as e:
        return _err(e)


@router.get("/list")
def findings_list(limit: int = 120, runs: int = 12, agent_id: str = "",
                  cls: str = "", severity: str = "", cross: int = 0, q: str = ""):
    """Находки последних прогонов с фильтрами.

    Фильтры считаем здесь, а не на сервере: сервер отдаёт журнал целиком с метриками пилота, и
    пересчитывать их под каждый фильтр значило бы показывать метрики по выборке, а не по пилоту.
    """
    try:
        data = abop.findings_journal(limit=limit, runs=runs, agent_id=agent_id)
    except abop.AbopError as e:
        return _err(e)
    items = data.get("items") or []
    ql = (q or "").strip().lower()

    def keep(c: dict) -> bool:
        if cls and str(c.get("cls") or "") != cls:
            return False
        if severity and str(c.get("severity") or "") != severity:
            return False
        if cross and not c.get("cross"):
            return False
        if ql:
            hay = " ".join(str(c.get(k) or "") for k in
                           ("id", "check", "kind", "doc_line", "agent_name", "клиент", "организация"))
            hay += " " + str((c.get("explain") or {}).get("what") or "")
            # Код правила и набор — чтобы методолог мог спросить «покажи всё по B1»: правило он
            # правит целиком, а не находку за находкой.
            п = c.get("правило") or {}
            hay += " " + str(п.get("код") or "") + " " + str(п.get("набор") or "")
            if not all(w in hay.lower() for w in ql.split()):
                return False
        return True

    shown = [c for c in items if keep(c)]
    classes = sorted({str(c.get("cls") or "") for c in items if c.get("cls")})
    sevs = sorted({str(c.get("severity") or "") for c in items if c.get("severity")})
    return {"items": shown, "total": len(items), "shown": len(shown),
            "metrics": data.get("metrics") or {}, "runs": data.get("runs") or [],
            "classes": classes, "severities": sevs}

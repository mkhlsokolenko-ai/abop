"""Фасад решений и первички для веб-версии десктопа — ручки с перекладкой контракта.

Очередь решений, решения по находкам (одной и пакетом), поля первички, заявка первички из чата:
сайдкар переименовывал параметры (`состояние` → `state`, `q` → `task`) и нёс отказ платформы
словом. Здесь то же поверх живых `/api/*`; конверт отказа и внутренний ход — в desktop_compat.
"""
from __future__ import annotations

import urllib.parse

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .desktop_compat import _деталь, _json, _json_ответ, _отказ, _решение_hitl, _тело_как_json

router = APIRouter()

@router.get("/api/modules/decisions/queue")
async def очередь_решений_веб(запрос: Request) -> dict:
    """Решения, ждущие человека. `?mine=` у сайдкара по умолчанию «1» — только мои (адресованные мне
    и рождённые моими прогонами): раздел «Решения» смотрит каждому своё. Список без конверта
    (старый сервер) оборачиваем — счётчик рейла читает `queue` и `всего`."""
    mine = str(запрос.query_params.get("mine") or "1").lower()
    параметры = {к: v for к, v in запрос.query_params.items() if к != "mine"}
    if mine in ("1", "true", "yes"):
        параметры["mine"] = "1"
    код, данные = await _json("GET", "/api/hitl/queue", запрос, параметры=параметры)
    if код >= 400:
        raise HTTPException(код, _деталь(код, данные))
    if isinstance(данные, dict):
        return данные
    return {"queue": данные or [], "всего": len(данные or [])}
@router.post("/api/modules/decisions/item/{item_id}/decide")
async def решение_веб(item_id: str, тело: dict, запрос: Request) -> Response:
    """Решение по заявке HITL (approve/…): `{ok, result}`; право решает платформа."""
    return await _решение_hitl(запрос, item_id, тело)
@router.get("/api/modules/decisions/findings")
async def находки_очередь_веб(запрос: Request) -> Response:
    """Очередь находок (проект/процесс/организация/отдел): нерешённые по умолчанию — «найдено»;
    `состояние` UI на платформе зовётся `state`."""
    параметры = {к: v for к, v in запрос.query_params.items() if к not in ("состояние", "state")}
    параметры["state"] = str(запрос.query_params.get("state") or запрос.query_params.get("состояние") or "найдено")
    код, данные = await _json("GET", "/api/registry/findings", запрос, параметры=параметры)
    if код >= 400:
        return _отказ(код, данные)
    return _json_ответ(данные if isinstance(данные, dict) else {"findings": данные or [], "сводка": {}})
@router.get("/api/modules/decisions/fields")
async def поля_первички_веб(запрос: Request) -> Response:
    """Поля документов первички (`?organisation=`), по умолчанию 200 строк — как у сайдкара."""
    параметры = {"limit": "200", **dict(запрос.query_params)}
    код, данные = await _json("GET", "/api/pervichka/fields", запрос, параметры=параметры)
    if код >= 400:
        return _отказ(код, данные)
    return _json_ответ(данные if isinstance(данные, dict) else {"документы": [], "контроль": {}})
async def _решение_по_находке(запрос: Request, путь: str, тело: dict) -> Response:
    """Решение человека по находке: отказ и отсрочка — такие же исходы, как согласие; `до` — дата
    возврата для «отложено» (без срока сервер не примет)."""
    тело_платформы = {к: v for к, v in (тело or {}).items() if к in ("ids", "состояние", "почему")}
    тело_платформы.setdefault("почему", "")
    if str((тело or {}).get("до") or "").strip():
        тело_платформы["до"] = str(тело["до"]).strip()
    код, данные = await _json("POST", путь, запрос, тело=_тело_как_json(тело_платформы), параметры={})
    return _json_ответ({"ok": True, "result": данные}) if код < 400 else _отказ(код, данные)
@router.post("/api/modules/decisions/findings/{finding_id}/decide")
async def решение_по_находке_веб(finding_id: str, тело: dict, запрос: Request) -> Response:
    return await _решение_по_находке(запрос, f"/api/registry/findings/{urllib.parse.quote(finding_id)}/decide", тело)
@router.post("/api/modules/decisions/findings/decide-batch")
async def решения_пакетом_веб(тело: dict, запрос: Request) -> Response:
    """Пакет решений по причине: журнал пишет по каждой находке, пакет ускоряет нажатие."""
    return await _решение_по_находке(запрос, "/api/registry/findings/decide-batch", тело)
@router.post("/api/modules/decisions/findings/{finding_id}/post-document")
async def документ_в_1с_веб(finding_id: str, тело: dict, запрос: Request) -> Response:
    """Провести документ в 1С клиента (HITL-действие петли доведения): клиент — из тела UI."""
    клиент = str((тело or {}).get("client_id") or "")
    if not клиент:
        raise HTTPException(422, "нужен client_id")
    код, данные = await _json("POST", f"/api/1c/{urllib.parse.quote(клиент)}/post-document", запрос,
                              тело=_тело_как_json({"finding_id": finding_id,
                                                   "uuid": str((тело or {}).get("uuid") or "")}), параметры={})
    return _json_ответ(данные) if код < 400 else _отказ(код, данные)
@router.post("/api/modules/chat/orchestrate")
async def оркестрация_веб(тело: dict, запрос: Request) -> dict:
    """Оркестрация задачи по слотам: `q` UI платформе — `task`; отказ — честный `{kind: "", error}`."""
    код, данные = await _json("POST", "/api/orchestrate", запрос,
                              тело=_тело_как_json({"task": str((тело or {}).get("q") or ""),
                                                   "slots": (тело or {}).get("slots") or {}, "max_steps": 4}), параметры={})
    if код >= 400 or not isinstance(данные, dict):
        return {"kind": "", "error": _деталь(код, данные)}
    return данные
@router.post("/api/modules/chat/plan")
async def план_веб(тело: dict, запрос: Request) -> dict:
    """План цепочки по задаче; пустой план — ответ, а не ошибка (нет исполнителя или данных)."""
    код, данные = await _json("POST", "/api/plan/auto", запрос,
                              тело=_тело_как_json({"task": str((тело or {}).get("q") or ""),
                                                   "slots": (тело or {}).get("slots") or {}, "max_steps": 4}), параметры={})
    if код >= 400 or not isinstance(данные, dict):
        return {"ok": False, "steps": [], "missing": [], "error": _деталь(код, данные)}
    return данные
@router.post("/api/modules/chat/threads/{thread_id}/intake-pervichka")
async def первичка_в_чате_веб(thread_id: int, тело: dict, запрос: Request) -> Response:
    """Заявка первички из вложения чата: `{ok, ...ответ}` платформы либо `{ok: false, error, status}`."""
    код, данные = await _json("POST", "/api/pervichka/intake", запрос, параметры={})
    if код >= 400 or not isinstance(данные, dict):
        return _json_ответ({"ok": False, "error": _деталь(код, данные), "status": код})
    return _json_ответ({"ok": True, **данные})

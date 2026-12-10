# -*- coding: utf-8 -*-
"""Тулы отдела для ЧЕЛОВЕКА (ADR-101, срез 2 UI): каталог и запуск из шторки чата.

Ядро то же, что у навыка и MCP: гейт — department_tools.найти (чужой тул для отдела
не существует, а не «запрещён»), исполнитель — вызвать_эфемерно (песочница с лимитами),
файлы результата — артефакты Data Plane (байты отдельно: GET /api/artifacts/{id}).
Отличие от агентного пути (skill_tools.run_tool) — осознанное: человек не проходит
guardrails/dry_run, они защищают наблюдения МОДЕЛИ; уровней не вводим — как у чтений
Data Plane, доступ определяет отдел из JWT (квоты — срез 3).
"""
from __future__ import annotations

import asyncio
import re

from fastapi import APIRouter, Depends, HTTPException

from .. import artifacts as _арт
from .. import audit_store, department_tools
from .. import dataplane_records as dr
from ..deps import require_level, user

router = APIRouter(prefix="/api/tools")

# id тулa — машинное имя каталога; сид и методолог пишут и кириллицу («ocr-скан»),
# но не пробелы/заглавные хаотично: первый символ — буква или цифра
_ID_RE = re.compile(r"^\w[\w.-]{1,63}$", re.UNICODE)


@router.get("")
async def tools_list(u: dict = Depends(user)) -> dict:
    """Каталог тулов, видимых отделу пользователя: общие + своего отдела."""
    семья = str(u.get("department") or "")
    return {"tools": [
        {"id": str(t.get("id") or ""), "название": str(t.get("название") or t.get("id") or ""),
         "описание": str(t.get("описание") or "")[:300],
         # контракт — развёрнутая строка записи (что берёт на вход, куда кладёт результат):
         # до этого чип не говорил, какие ФОРМАТЫ берёт конвертер, и файл неподдерживаемого
         # типа молча уезжал в «пропущены» (репорт 02.12 — «Пустить ничего не делает»)
         "контракт": str(t.get("контракт") or "")[:400]}
        for t in department_tools.тулы_для(семья)]}


@router.post("")
async def tool_create(body: dict, u: dict = Depends(user)) -> dict:
    """Завести тул (§5.9, мокап scr-tools «＋ Завести инструмент»): запись сущности
    «тул» в Data Plane — рукописный тул методолога. Сид каталога (scripts/seed_tools.py,
    reset по recipe «каталог-тулов») рукописные записи не трогает.

    Право: manager — тул СВОЕГО отдела (конверт отдела изнутри не расширяется),
    общий или чужой отдел требует admin — как seed семей. Образ обязателен: без него
    карточка есть, а «тест» всегда отказ среды — репорт 02.12 («Пустить ничего не
    делает»). Домены — осознанное egress-исключение (ADR-102), их видно в записи.
    Тело: {id, название, описание?, контракт?, образ, отдел?, таймаут?, память?, цпу?, домены?}.
    """
    require_level(u, "manager")
    b = body if isinstance(body, dict) else {}
    id = str(b.get("id") or "").strip()
    название = str(b.get("название") or "").strip()
    образ = str(b.get("образ") or "").strip()
    if not _ID_RE.match(id):
        raise HTTPException(422, "id: машинное имя 2-64, [a-z0-9-._], с буквы/цифры")
    if not название:
        raise HTTPException(422, "название не задано")
    if not образ or " " in образ:
        raise HTTPException(422, "образ обязателен (например abop-toolbox-X:1) — без него тул неисполним")
    # пустой отдел = свой отдел (дефолт модалки); у '*' (глобальный admin) — общий
    свой = str(u.get("department") or "")
    отдел = str(b.get("отдел") or "").strip() or (свой if свой and свой != "*" else "общий")
    if отдел != свой:
        require_level(u, "admin")  # общий и чужой отдел — расширение конверта, не изнутри
    if any(t.get("id") == id for t in department_tools.записи()):
        raise HTTPException(409, f"тул {id} уже есть в реестре установки")

    try:
        таймаут = int(b.get("таймаут") or 120)
    except (TypeError, ValueError):
        таймаут = 120
    rec = {
        "id": id, "название": название, "отдел": отдел, "тип": "docker",
        "образ": образ, "команда": ["python", "/tool.py"],
        "таймаут": max(5, min(таймаут, 900)),
        "память": str(b.get("память") or "512m"), "цпу": str(b.get("цпу") or "0.5"),
        "описание": str(b.get("описание") or "")[:600],
        "контракт": str(b.get("контракт") or "")[:800],
        "автор": str(u.get("name") or u.get("sub") or "методолог"),
    }
    домены = [str(d).strip() for d in (b.get("домены") or []) if str(d).strip()]
    if домены:
        rec["сеть"] = True
        rec["домены"] = домены[:12]
    await asyncio.to_thread(dr.append, "тул", [rec])
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "tool.create", id,
                             {"отдел": отдел, "образ": образ})
    return {"ok": True, "тул": rec, "виден": "всем отделам" if отдел == "общий" else f"отделу {отдел}"}


@router.post("/{id}/run")
async def tool_run(id: str, body: dict, u: dict = Depends(user)) -> dict:
    """Запуск тулa человеком. Тело: {вход: {...}, файлы: {имя: base64}}.

    Отказ среды (раннер/докер) и отказ тула не исключение, а данные: человек в чате
    должен увидеть текст, а не 500.
    """
    семья = str(u.get("department") or "")
    тул = department_tools.найти(id, семья)
    if тул is None:
        raise HTTPException(404, "тул не найден: видны общие и тулы вашего отдела")
    вход = dict(body.get("вход") if isinstance(body.get("вход"), dict) else {})
    файлы = body.get("файлы") if isinstance(body.get("файлы"), dict) else None
    if файлы:
        вход["файлы"] = файлы
    actor = str(u.get("name") or u.get("sub") or "чат")
    try:
        out = await asyncio.to_thread(department_tools.вызвать_эфемерно, тул, вход)
    except RuntimeError as ex:
        return {"ok": False, "ошибка": str(ex)[:800], "артефакты": []}
    вых = out.pop("файлы", None) or {}
    карточки, потеряны = [], []
    if вых:
        сохр = await asyncio.to_thread(
            _арт.сохранить, вых, отдел=семья or "общий", тул=str(id), actor=actor)
        карточки, потеряны = сохр["артефакты"], сохр["потеряны"]
    return {"ok": True, "результат": out, "артефакты": карточки, "потеряны": потеряны}

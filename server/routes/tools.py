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

from fastapi import APIRouter, Depends, HTTPException

from .. import artifacts as _арт
from .. import department_tools
from ..deps import user

router = APIRouter(prefix="/api/tools")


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

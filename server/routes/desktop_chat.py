"""Фасад ручек чата с перекладкой контракта для веб-версии десктопа.

В приложении эти ручки вёл сайдкар из своего местного стора (заметки, догон, вложения) и
очереди прогонов; в вебе их роль выполняют серверный стор `/api/chat/*` и очередь `/api/runs/jobs`.
Стрим чата и вход — в desktop_compat (ядро).
"""
from __future__ import annotations

import urllib.parse

from fastapi import APIRouter, Request
from fastapi.responses import Response

from .desktop_compat import _json, _json_ответ, _отказ

router = APIRouter()

@router.post("/api/modules/chat/threads/{thread_id}/run-job/{job_id}/cancel")
async def работу_агента_отменить_веб(thread_id: int, job_id: str, запрос: Request) -> Response:
    код, данные = await _json("POST", f"/api/runs/jobs/{urllib.parse.quote(job_id)}/cancel", запрос,
                              тело=b"{}", параметры={})
    if код >= 400:
        return _отказ(код, данные)
    return _json_ответ({"ok": True, **(данные if isinstance(данные, dict) else {"результат": данные})})

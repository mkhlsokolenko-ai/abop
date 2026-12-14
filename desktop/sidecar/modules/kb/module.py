"""Модуль «Личная база знаний» — витрина /api/me/kb ABOP в десктопе.

Личное пространство живёт на сервере ABOP под sub пользователя: заметки и файлы,
доступные только ему. Сайдкар — тонкий прокси: он не хранит текстов и не решает,
что личное; он только передаёт карточки и текст (см. docs/BACKLOG_AUDIT — «личное
годится, чтобы сформулировать и составить; считать и сверять по нему нельзя»).
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from ... import abop_client as abop

MANIFEST = {"id": "kb", "title": "Личная база", "icon": "cabinet", "ui": "kb", "order": 45}
router = APIRouter()


@router.get("/list")
def kb_list() -> dict:
    try:
        return {"ok": True, **(abop.kb_list() or {})}
    except abop.AbopError as e:
        return {"ok": False, "error": e.detail, "status": e.status}


class KbDocIn(BaseModel):
    name: str = ""
    text: str = ""
    kind: str = "note"        # note | file — как размечает личное пространство
    source: str = "desktop"


@router.post("/add")
def kb_add(body: KbDocIn) -> dict:
    try:
        return {"ok": True, **(abop.kb_add(body.name, body.text, body.kind, body.source) or {})}
    except abop.AbopError as e:
        return {"ok": False, "error": e.detail, "status": e.status}


@router.post("/search")
def kb_search(body: dict | None = None) -> dict:
    q = str(((body or {}).get("q") or "")).strip()
    try:
        return {"ok": True, **(abop.kb_search(q) or {})}
    except abop.AbopError as e:
        return {"ok": False, "error": e.detail, "status": e.status}


@router.delete("/{doc_id}")
def kb_remove(doc_id: str) -> dict:
    try:
        return {"ok": True, **(abop.kb_remove(doc_id) or {})}
    except abop.AbopError as e:
        return {"ok": False, "error": e.detail, "status": e.status}

# -*- coding: utf-8 -*-
"""Канонические нормы (§5.14 фаза 4): витрина норм и дифф ревизий.

Правило ссылается на норму ключом НСИ («норма» в правиле — данные); канон отдаёт
текущую редакцию нормы и дифф с прошлой — методолог видит, что правило писано под
старую редакцию. Питается синком БЗ: заголовки документов Outline с ключом НСИ
становятся нормами, отдельного редактора норм нет.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from .. import canon_store
from ..deps import require_level, user

router = APIRouter()

_СРЕЗ = 4000  # витринный срез текста нормы: панель правила, не библиотека


@router.get("/api/data/canon")
async def canon_list(u: dict = Depends(user)) -> dict:
    """Нормы канона: ключ, источник, версия, есть ли дифф ревизий."""
    require_level(u, "manager")
    нормы = []
    for н in await canon_store.все():
        ревизии = await canon_store.ревизии(н["ключ"])
        нормы.append({
            "ключ": н["ключ"], "doc_id": н.get("doc_id"), "title": (н.get("title") or "")[:120],
            "version": н.get("version"), "fetched_at": н.get("fetched_at"),
            "ревизий": len(ревизии),
        })
    return {"нормы": нормы}


@router.get("/api/data/canon/{key}")
async def canon_get(key: str, u: dict = Depends(user)) -> dict:
    """Норма целиком: текст (срез), ревизии и дифф двух последних.

    404 для неизвестного ключа: панель правила показывает «нормы нет в каноне»
    не молчанием, а честной ошибкой — правило ссылается мимо реестра.
    Параметр пути — латиницей: кириллический Starlette молча экранирует литералом
    (мёртвый маршрут, ловится сторожем test_routes_inventory).
    """
    ключ = key
    require_level(u, "manager")
    н = await canon_store.get(ключ)
    if not н:
        raise HTTPException(404, "нормы «" + ключ + "» нет в каноне (синк БЗ не видел "
                                     "документа с таким ключом в заголовке)")
    ревизии = await canon_store.ревизии(ключ)
    дифф = await canon_store.дифф(ключ)
    return {
        "ключ": ключ, "doc_id": н.get("doc_id"), "title": (н.get("title") or "")[:200],
        "version": н.get("version"), "fetched_at": н.get("fetched_at"),
        "текст": str(н.get("текст") or "")[:_СРЕЗ],
        "ревизии": [{"version": r.get("version"), "fetched_at": r.get("fetched_at")}
                    for r in ревизии],
        "дифф": дифф,
    }

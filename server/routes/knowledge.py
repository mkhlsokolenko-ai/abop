# -*- coding: utf-8 -*-
"""Источники Базы знаний (§5.14, фаза 2): Outline → корпуса sLAVA.

Методологи ведут регламенты/нормы в Outline; синк-воркер переливает документы в
корпуса sLAVA, откуда их видят агенты (RAG-контекст) и CANON (фаза 4: ревизии норм
по ключу НСИ). Витрина источников в БЗ показывает: подключён ли источник, сколько
документов уже в корпусах, когда был последний синк.

Синк повторяемый: по каждому документу хранится версия (updatedAt источника),
неизменённое не заливается, изменённое — replace с тем же doc_id (дублей чанков нет).
Запуск фоновый: ручка отвечает «started», статус — отдельной ручкой; тяжёлую работу
(HTTP-опрос + эмбеддинги) в HTTP-запросе не держим.
"""
from __future__ import annotations

import asyncio
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException

from .. import audit_store, canon_store, families_store, knowledge_store, outline_client, slava
from ..deps import require_level, user

router = APIRouter()

# Состояние последнего синка в памяти процесса: витрине достаточно, полный след — в аудите.
_СТАТУС: dict[str, dict] = {}


async def _target(body: dict, u: dict) -> str:
    """Куда лить: 'outline' (общий корпус норм, admin) или slava_fam_<family> (manager семьи)."""
    цель = str((body or {}).get("collection") or "outline").strip()
    if цель == "outline":
        require_level(u, "admin")
        return "outline"
    if цель.startswith("fam:"):
        fam = цель[4:]
        ряд = await families_store.all()
        известные = {f.get("id") or f.get("name") for f in (ряд or [])}
        if fam not in известные:
            raise HTTPException(422, "семья «" + fam + "» не найдена в реестре")
        # свой отдел — manager; чужой — только admin (тот же срез, что у шлюзов и тулов)
        if (u.get("department") or "") != fam:
            require_level(u, "admin")
        else:
            require_level(u, "manager")
        return slava.fam_collection(fam)
    raise HTTPException(422, "collection: 'outline' или 'fam:<семья>'")


async def _синк_outline(collection: str, u: dict) -> dict:
    """Тело воркера: опрос документов Outline, заливка изменившихся, чекпоинты."""
    доков = await outline_client.документы()
    залито = пропущено = ошибок = норм = 0
    for д in доков:
        did = str(д.get("id") or "")
        if not did:
            continue
        версия = str(д.get("updatedAt") or д.get("title") or "")
        чек = await knowledge_store.чекпоинт("outline", did)
        if чек and чек.get("version") == версия and чек.get("collection") == collection:
            пропущено += 1
            continue
        try:
            текст = await outline_client.экспорт(did)
            if (текст or "").strip():
                await slava.ingest(collection, "outline-" + did + ".md", текст,
                                   tenant="abop", replace=True, doc_id="outline-" + did)
                await knowledge_store.записать("outline", did, collection=collection,
                                               title=str(д.get("title") or did), version=версия)
                залито += 1
                # CANON (фаза 4 §5.14): заголовок с ключом НСИ делает документ нормой канона —
                # ревизия по версии источника; документы без ключа канон не касаются
                канон = await canon_store.upsert_из_синка(
                    did, str(д.get("title") or ""), версия, текст)
                if канон:
                    норм += 1
        except Exception:  # noqa: BLE001
            ошибок += 1
    return {"документов": len(доков), "залито": залито, "пропущено": пропущено,
            "норм": норм, "ошибок": ошибок}


@router.get("/api/knowledge/sources")
async def knowledge_sources(u: dict = Depends(user)) -> dict:
    """Витрина источников БЗ: сейчас один — Outline (наш инстанс)."""
    свод = await knowledge_store.сводка("outline")
    return {"источники": [{
        "id": "outline", "название": "Outline", "url": outline_client.base_url(),
        "подключён": outline_client.подключён(), "документов": свод["документов"],
        "последний_синк": свод["последний"],
    }]}


@router.post("/api/knowledge/sync")
async def knowledge_sync(body: dict | None = None, u: dict = Depends(user)) -> dict:
    """Запустить синк источника (фоном). Тело: {source:'outline'?, collection?}."""
    source = str(((body or {}).get("source")) or "outline")
    if source != "outline":
        raise HTTPException(422, "неизвестный источник: " + source)
    if not outline_client.подключён():
        raise HTTPException(503, "источник не подключён: задайте OUTLINE_API_KEY на сервере")
    collection = await _target(body or {}, u)

    if _СТАТУС.get("running"):
        raise HTTPException(409, "синк уже идёт — статус см. /api/knowledge/sync/status")
    _СТАТУС.update({"running": True, "collection": collection, "кто": u.get("sub"),
                    "started_at": datetime.now().isoformat(timespec="seconds")})

    async def _run() -> None:
        try:
            итог = await _синк_outline(collection, u)
            _СТАТУС.update({"running": False, "итог": итог,
                            "finished_at": datetime.now().isoformat(timespec="seconds")})
            await audit_store.record(str(u.get("sub") or "system"), "knowledge.sync",
                                     "outline", detail={"collection": collection, **итог})
        except Exception as ex:  # noqa: BLE001
            _СТАТУС.update({"running": False, "error": str(ex)[:300],
                            "finished_at": datetime.now().isoformat(timespec="seconds")})

    asyncio.get_running_loop().create_task(_run())
    return {"started": True, "source": "outline", "collection": collection}


@router.get("/api/knowledge/sync/status")
async def knowledge_sync_status(u: dict = Depends(user)) -> dict:
    """Статус последнего/текущего синка (в памяти процесса)."""
    return {"статус": dict(_СТАТУС) or None}

# -*- coding: utf-8 -*-
"""Рабочие копии репозиториев подзадач (P1-8): просмотр и заявка на слияние.

Слияние — только через HITL (приёмка P1-8): ручка merge СОЗДАЁТ заявку, а не сливает.
Закрытие копии (без слияния) — manager+: осознанный отказ от ветки, история остаётся
в общем клоне. Чтение — ABAC: свой отдел; manager+ видит всё (это экран руководителя).
Права — гейт `workspace` плана прав (G10, `deps.can_work_family`): всё описанное выше — режим `off`;
в enforce список и действия идут по эффекту («все копии» и копия «общий» — только admin).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from .. import audit_store, hitl_store, worktrees
from ..deps import can_work_family, require_level, user, уровень_не_ниже

router = APIRouter()


def _кто(u: dict) -> str:
    return str(u.get("name") or u.get("sub") or "dev")


@router.get("/api/worktrees")
async def worktrees_list(u: dict = Depends(user)) -> dict:
    """Рабочие копии. manager+ — все установки; остальные — своего отдела (ABAC; гейт `workspace` в `off`)."""
    отдел = u.get("department") or ""
    область = "*" if can_work_family(u, "*", уровень_не_ниже(u, "manager"), action="read") else отдел
    ряд = await worktrees.список(область)
    return {"worktrees": [{**в, "diff": (в.get("diff") or "")[:400]} for в in ряд],
            "department": отдел}


@router.post("/api/worktrees/{wid}/merge")
async def worktree_merge_request(wid: str, u: dict = Depends(user)) -> dict:
    """Заявка HITL на слияние ветки подзадачи (manager+). Само слияние произойдёт
    при approve человеком — здесь его НЕ происходит."""
    require_level(u, "manager")
    вт = await worktrees.get(wid)
    if not вт:
        raise HTTPException(404, "нет такой рабочей копии")
    if вт.get("статус") != "открыта":
        raise HTTPException(409, f"копия уже «{вт['статус']}» — слияние невозможно")
    if not can_work_family(u, str(вт.get("отдел") or ""),
                           u.get("department") == "*" or вт.get("отдел") in (u.get("department"), "общий")):
        raise HTTPException(403, "нет доступа к отделу копии")
    diff = await worktrees.diff(wid)
    item = await hitl_store.create(
        run_id="", agent_id="", family=str(вт.get("отдел") or ""),
        node="merge", title=f"Слить ветку {вт['ветка']} → {вт['база']}",
        channel="merge", to_addr="",
        payload={"kind": "worktree", "worktree": вт["id"], "ветка": вт["ветка"], "база": вт["база"],
                 "репо": вт["репо"], "diff": diff, "подзадача": вт.get("subtask_id") or "",
                 "вид": ""},
        requested_by=_кто(u))
    await audit_store.record(_кто(u), "worktree.merge_request", wid,
                             {"hitl": item["id"], "ветка": вт["ветка"]}, severity="warn")
    return {"hitl": item["id"], "ветка": вт["ветка"], "база": вт["база"], "diff": diff[:400]}


@router.delete("/api/worktrees/{wid}")
async def worktree_close(wid: str, u: dict = Depends(user)) -> dict:
    """Закрыть копию без слияния (manager+): осознанный отказ от ветки. Ветка остаётся
    в общем клоне — вернуться можно, открыв копию подзадачи заново."""
    require_level(u, "manager")
    вт = await worktrees.get(wid)
    if not вт:
        raise HTTPException(404, "нет такой рабочей копии")
    if not can_work_family(u, str(вт.get("отдел") or ""),
                           u.get("department") == "*" or вт.get("отдел") in (u.get("department"), "общий")):
        raise HTTPException(403, "нет доступа к отделу копии")
    try:
        вт = await worktrees.закрыть(wid, причина=f"закрыл {_кто(u)}")
    except ValueError as ex:
        raise HTTPException(409, str(ex))
    await audit_store.record(_кто(u), "worktree.close", wid, {"статус": вт.get("статус")})
    return {"ok": True, "статус": вт.get("статус")}

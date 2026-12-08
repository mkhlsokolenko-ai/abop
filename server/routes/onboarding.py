# -*- coding: utf-8 -*-
"""P2-5: миграционный онбординг клиента — ручки.

Черновик инвентаря собирает ХЕЛПЕР из живого ABOP (реестр систем + отделы);
оператор дополняет выдержками документов. Суждения моделью идут по ОБЕЗЛИЧЕННОМУ
инвентарю: ИНН/СНИЛС/почты/телефоны не покидают периметр (карта redaction
остаётся у оператора, сервер её не хранит). Менять инвентарь/гонять суждения —
manager.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..deps import require_level, user

router = APIRouter()


@router.post("/api/onboarding/inventory")
async def onboarding_inventory(body: dict, u: dict = Depends(user)) -> dict:
    """Сохранить версию инвентаря клиента: {клиент, инвентарь?}. Без инвентаря —
    черновик ХЕЛПЕРОМ из живого реестра (системы/отделы) — оператор дополняет,
    а не вспоминает."""
    require_level(u, "manager")
    from .. import onboarding_store
    клиент = str((body or {}).get("клиент") or "").strip()
    if not клиент:
        raise HTTPException(422, "имя клиента обязательно")
    инвентарь = (body or {}).get("инвентарь")
    черновик = False
    if not isinstance(инвентарь, dict) or not инвентарь:
        инвентарь = await onboarding_store.инвентаризовать()
        черновик = True
    try:
        запись = await onboarding_store.сохранить_инвентарь(
            клиент, инвентарь, author=u.get("name") or u.get("sub") or "dev")
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    return {"ок": True, "id": запись["id"], "версия": запись["version"],
            "инвентарь": запись["inventory"], "черновик_хелпером": черновик}


@router.get("/api/onboarding/inventory")
async def onboarding_last(клиент: str, u: dict = Depends(user)) -> dict:
    """Последняя версия инвентаря клиента + все суждения к ней."""
    require_level(u, "manager")
    from .. import onboarding_store
    запись = await onboarding_store.последний(клиент)
    if not запись:
        raise HTTPException(404, f"инвентаря клиента {клиент} нет")
    return {"инвентарь": запись, "суждения": await onboarding_store.суждения_по_идентификатору(запись["id"])}


@router.post("/api/onboarding/assess")
async def onboarding_assess(body: dict, u: dict = Depends(user)) -> dict:
    """Суждение моделью по инвентарю: {клиент} или {inventory_id}. Инвентарь
    обезличивается ДО модели (P2-5 redaction); ответ сохраняется версией."""
    require_level(u, "manager")
    from .. import onboarding_store
    ид = str((body or {}).get("inventory_id") or "").strip()
    запись = await onboarding_store.получить_инвентарь(ид) if ид else None
    if запись is None:
        клиент = str((body or {}).get("клиент") or "").strip()
        запись = await onboarding_store.последний(клиент) if клиент else None
    if запись is None:
        raise HTTPException(404, "инвентарь не найден: дайте клиента или inventory_id")
    итог = await onboarding_store.суждение(запись)
    from .. import audit_store
    await audit_store.record(u.get("name") or "dev", "onboarding.assess", запись["id"],
                             {"клиент": запись.get("client"), "модель": итог.get("модель")})
    return {"ок": True, **итог}


@router.post("/api/onboarding/redact")
async def onboarding_redact(body: dict, u: dict = Depends(user)) -> dict:
    """Прогон redaction по произвольному тексту: {текст} → {текст, карта}. Карта —
    ОРИГИНАЛЫ идентификаторов: остаётся у оператора, дальше ручки не идёт."""
    require_level(u, "manager")
    from .. import redaction
    текст = str((body or {}).get("текст") or "")
    if not текст.strip():
        raise HTTPException(422, "пустой текст")
    обезличенный, карта = redaction.обезличить(текст)
    return {"текст": обезличенный, "карта": карта,
            "найдено": {k: v for k, v in redaction.сколько_нашли(текст).items() if v}}

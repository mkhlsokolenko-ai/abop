# -*- coding: utf-8 -*-
"""P2-6: `skill://` + git-маркетплейс вертикалей — ручки.

`POST /api/market/install {адрес}` — поставить вертикаль одной командой из
зарегистрированного git-источника: пакет скачается, пройдёт сверку манифеста и
встанет в каталог со статусом «на ревью». Установка в систему (обычный
`/install`) отказывает, пока ревьюер явно не одобрил пакет (анти-бэклог:
маркетплейс без ревью отвергнут). Источники — настройка установки: вендор →
git-URL, правится без деплоя.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from .. import audit_store, skill_market
from ..deps import require_level, user

router = APIRouter()


@router.post("/api/market/install")
async def market_install(body: dict, u: dict = Depends(user)) -> dict:
    """Поставить пакет по адресу `skill://вендор/имя[@версия]` — на ревью.
    Версия — тег/ветка источника; без неё — HEAD основной ветки."""
    require_level(u, "manager")
    кем = u.get("name") or u.get("sub") or "dev"
    try:
        итог = await skill_market.установить(str((body or {}).get("адрес") or ""), кем=кем)
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    except RuntimeError as ex:
        raise HTTPException(502, f"источник недоступен: {ex}")
    await audit_store.record(кем, "market.install", итог.get("id", ""),
                             {"источник": итог.get("источник", ""),
                              "commit": итог.get("commit", "")})
    return {"ок": True, **итог,
            "дальше": f"ревью: GET /api/verticals/{итог.get('id')}/review → "
                      f"POST /api/verticals/{итог.get('id')}/approve"}


@router.get("/api/market/sources")
async def market_sources(u: dict = Depends(user)) -> dict:
    """Реестр источников: {вендор: git-URL}."""
    require_level(u, "manager")
    return {"источники": await skill_market.источники()}


@router.post("/api/market/sources")
async def market_source_save(body: dict, u: dict = Depends(user)) -> dict:
    """Зарегистрировать вендора: {вендор, url}. git-URL (https/git@/file —
    file:// для локальной проверки контура)."""
    require_level(u, "manager")
    try:
        await skill_market.сохранить_источник(
            str((body or {}).get("вендор") or ""), str((body or {}).get("url") or ""),
            editor=u.get("name") or u.get("sub") or "dev")
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    return {"ок": True, "источники": await skill_market.источники()}


@router.delete("/api/market/sources/{vendor}")
async def market_source_delete(vendor: str, u: dict = Depends(user)) -> dict:
    """имя параметра пути — латиницей: Starlette строит regex-группу, а имена
    групп обязаны быть ASCII (кириллическое имя тихо ломает матчинг — 404)."""
    require_level(u, "manager")
    снят = await skill_market.удалить_источник(vendor)
    if not снят:
        raise HTTPException(404, f"вендор «{vendor}» не зарегистрирован")
    return {"ок": True, "источники": await skill_market.источники()}


@router.get("/api/verticals/{vid}/review")
async def market_review(vid: str, u: dict = Depends(user)) -> dict:
    """Данные ревью внешнего пакета: источник, commit, кем принесён, статус.
    Вендорский пакет сборки — {ревью: null}: его ревью прошло в репозитории."""
    require_level(u, "manager")
    from ..routes.verticals import _манифест, _каталог
    путь = _каталог(vid)
    манифест = _манифест(путь)
    return {"id": vid, "версия": манифест.get("версия") or "",
            "состав": манифест.get("содержит") or {},
            "требует": манифест.get("требует") or {},
            "ревью": skill_market.ревью(vid)}


@router.post("/api/verticals/{vid}/approve")
async def market_approve(vid: str, u: dict = Depends(user)) -> dict:
    """Одобрить внешний пакет: после этого работает обычный /install.
    Отметка переживает деплой (склад в томе abop_ape)."""
    require_level(u, "manager")
    кем = u.get("name") or u.get("sub") or "dev"
    try:
        итог = await skill_market.одобрить(vid, кем=кем)
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    await audit_store.record(кем, "market.approve", vid,
                             {"источник": итог.get("источник", ""),
                              "commit": итог.get("commit", "")})
    return {"ок": True, "ревью": итог}

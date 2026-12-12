# -*- coding: utf-8 -*-
"""§5.14 фаза 2: источник Outline и синк в корпуса sLAVA.

Сторожатся обещания: синк повторяемый (чекпоинт по версии документа, неизменное не
заливается, изменившееся — replace с тем же doc_id, дублей нет); свой отдел — manager,
чужой корпус и общий — admin; без ключа источник честно «не подключён»; ручка запуска
не держит работу в HTTP-запросе (статус отдельно). Outline и sLAVA подменены фейками
с тем же контрактом — фаза 2 не должна требовать живой инстанс.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"

from server import knowledge_store, outline_client, slava  # noqa: E402
from server.routes import knowledge as routes  # noqa: E402

МГР = {"name": "методолог", "level": "manager", "department": "audit"}
АДМ = {"name": "админ", "level": "admin", "department": "*", "roles": ["admin"]}
АНЛ = {"name": "аналитик", "level": "analyst", "department": "audit"}

_ЛИЛИ = [{"id": "d1", "title": "ИНВ-3 методика", "updatedAt": "2026-12-11T10:00:00Z"},
         {"id": "d2", "title": "Регламент отдела", "updatedAt": "2026-12-10T09:00:00Z"}]
_ТЕЛА = {"d1": "# ИНВ-3\nинвентаризация по ФСБУ 28/2023", "d2": "# Регламент\nпорядок согласования"}
_ЗАЛИТО: list[tuple] = []


@pytest.fixture(autouse=True)
def _чисто(monkeypatch):
    knowledge_store._MEM.clear()
    routes._СТАТУС.clear()
    _ЗАЛИТО.clear()
    monkeypatch.setattr(outline_client, "документы", _доки_фейк)
    monkeypatch.setattr(outline_client, "экспорт", _экспорт_фейк)
    monkeypatch.setattr(slava, "fam_collection", lambda fam: "slava_fam_" + fam)
    monkeypatch.setattr(slava, "ingest", _ingest_фейк)
    monkeypatch.setattr(routes.families_store, "all", _семьи_фейк)
    старый = os.environ.pop("OUTLINE_API_KEY", None)
    yield
    knowledge_store._MEM.clear()
    routes._СТАТУС.clear()
    if старый:
        os.environ["OUTLINE_API_KEY"] = старый


async def _доки_фейк(limit=100):
    return list(_ЛИЛИ)


async def _экспорт_фейк(did):
    return _ТЕЛА.get(did, "")


async def _семьи_фейк():
    return [{"id": "audit"}, {"id": "finance"}]


async def _ingest_фейк(collection, filename, content, *, tenant="abop",
                       replace=False, doc_id=None, timeout=180):
    _ЗАЛИТО.append((collection, doc_id, replace))
    return {"ok": True}


def test_витрина_источников_и_подключение():
    os.environ["OUTLINE_API_KEY"] = "ol_test"
    из = asyncio.run(routes.knowledge_sources(МГР))
    src = из["источники"][0]
    assert src["id"] == "outline" and src["подключён"] is True
    assert src["документов"] == 0
    # без ключа — честное «не подключён», ручка не падает
    os.environ.pop("OUTLINE_API_KEY", None)
    из = asyncio.run(routes.knowledge_sources(МГР))
    assert из["источники"][0]["подключён"] is False


def test_синк_повторяем_и_без_дублей():
    итог1 = asyncio.run(routes._синк_outline("slava_fam_audit", МГР))
    assert итог1 == {"документов": 2, "залито": 2, "пропущено": 0, "норм": 0, "ошибок": 0}
    assert [z[1] for z in _ЗАЛИТО] == ["outline-d1", "outline-d2"]
    assert all(z[2] for z in _ЗАЛИТО)          # replace=True: пересинк не плодит чанки
    # ничего не изменилось — заливки нет
    _ЗАЛИТО.clear()
    итог2 = asyncio.run(routes._синк_outline("slava_fam_audit", МГР))
    assert итог2["залито"] == 0 and итог2["пропущено"] == 2 and not _ЗАЛИТО
    # документ изменился — перезаливка одного
    _ЛИЛИ[0]["updatedAt"] = "2026-12-11T12:00:00Z"
    итог3 = asyncio.run(routes._синк_outline("slava_fam_audit", МГР))
    assert итог3["залито"] == 1 and [z[1] for z in _ЗАЛИТО] == ["outline-d1"]
    # сводка витрины видит документы и время
    свод = asyncio.run(knowledge_store.сводка("outline"))
    assert свод["документов"] == 2 and свод["последний"]
    _ЛИЛИ[0]["updatedAt"] = "2026-12-11T10:00:00Z"


def test_цели_и_права():
    # свой отдел — manager ок
    кол = asyncio.run(routes._target({"collection": "fam:audit"}, МГР))
    assert кол == "slava_fam_audit"
    # чужой корпус семьи — аналитику и менеджеру чужого отдела нельзя
    ЧУЖ = {"name": "а", "level": "analyst", "department": "finance"}  # свой отдел, но уровень ниже manager
    import fastapi
    with pytest.raises(fastapi.HTTPException) as e:
        asyncio.run(routes._target({"collection": "fam:finance"}, МГР))
    assert e.value.status_code == 403
    with pytest.raises(fastapi.HTTPException) as e:
        asyncio.run(routes._target({"collection": "fam:finance"}, ЧУЖ))
    assert e.value.status_code == 403
    # admin — можно в чужую и в общий
    assert asyncio.run(routes._target({"collection": "fam:finance"}, АДМ)) == "slava_fam_finance"
    assert asyncio.run(routes._target({"collection": "outline"}, АДМ)) == "outline"
    # manager в общий — нельзя
    with pytest.raises(fastapi.HTTPException) as e:
        asyncio.run(routes._target({"collection": "outline"}, МГР))
    assert e.value.status_code == 403
    # неизвестная семья и мусорная цель
    with pytest.raises(fastapi.HTTPException) as e:
        asyncio.run(routes._target({"collection": "fam:нету"}, АДМ))
    assert e.value.status_code == 422
    with pytest.raises(fastapi.HTTPException) as e:
        asyncio.run(routes._target({"collection": "jira"}, АДМ))
    assert e.value.status_code == 422


def test_запуск_фоном_и_статус():
    os.environ["OUTLINE_API_KEY"] = "ol_test"
    из = asyncio.run(routes.knowledge_sync({"collection": "fam:audit"}, МГР))
    assert из["started"] is True and из["collection"] == "slava_fam_audit"
    # фоновая задача успевает закончиться за sleep(0) — статус несёт итог
    async def _ждать():
        for _ in range(50):
            if not routes._СТАТУС.get("running"):
                return
            await asyncio.sleep(0.001)
    asyncio.run(_ждать())
    итог_ст = asyncio.run(routes.knowledge_sync_status(МГР))["статус"]
    assert итог_ст["итог"]["залито"] == 2 and not итог_ст["running"]
    # повторный запуск, пока идёт — 409
    routes._СТАТУС.update({"running": True})
    import fastapi
    with pytest.raises(fastapi.HTTPException) as e:
        asyncio.run(routes.knowledge_sync({"collection": "fam:audit"}, МГР))
    assert e.value.status_code == 409


def test_без_ключа_синк_не_стартует():
    import fastapi
    with pytest.raises(fastapi.HTTPException) as e:
        asyncio.run(routes.knowledge_sync({"collection": "fam:audit"}, МГР))
    assert e.value.status_code == 503

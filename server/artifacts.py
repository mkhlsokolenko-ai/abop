# -*- coding: utf-8 -*-
"""Артефакты тулов (ADR-101, срез 2): файл результата — запись Data Plane, а не байты в контексте.

Пока файл из /work/out уезжал base64-строкой в наблюдение тулa, он не переживал шаг:
наблюдение режется по лимиту (4000 символов навыку, 20000 наружу MCP), первый же xlsx
съедал лимит целиком — модель видела обрывок base64, следующий навык взять файл не мог,
человек скачать не мог. Теперь каждый файл вызова кладётся записью сущности `артефакт`,
а в наблюдение идёт карточка с id. Потребители: следующий шаг навыка —
data_get("артефакт", id), человек — GET /api/artifacts/{id}, чужой агент — artifact_get (MCP).

Право то же, что у тулов: артефакт виден, если он общий или принадлежит отделу читающего;
чужой — несуществующий. b64 лежит в записи: капы раннера (5 МБ/файл, 8 МБ/вызов) не пускают
сюда ничего крупнее. ttl_sec — неделя: результаты прогонов короткоживущие; вытеснение
старых артефактов делает жнец сессий (срез 3), запись уже несёт срок.
"""
from __future__ import annotations

import base64
import time
import uuid

СУЩНОСТЬ = "артефакт"
TTL_СЕК = 7 * 86400

_MIME = {
    ".json": "application/json", ".csv": "text/csv", ".txt": "text/plain",
    ".md": "text/markdown", ".html": "text/html", ".xml": "application/xml",
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".zip": "application/zip",
}

_ПОЛЯ_КАРТОЧКИ = ("id", "имя", "mime", "размер", "отдел", "тул", "прогон", "автор")


def _mime(имя: str) -> str:
    точка = имя.rfind(".")
    суффикс = имя[точка:].lower() if точка >= 0 else ""
    return _MIME.get(суффикс, "application/octet-stream")


def _карточка(запись: dict) -> dict:
    return {k: запись.get(k) for k in _ПОЛЯ_КАРТОЧКИ}


def сохранить(файлы: dict, *, отдел: str, тул: str, прогон: str = "", actor: str = "") -> dict:
    """Файлы вызова тулa → записи Data Plane. {имя: None} (файл превысил кап раннера) не
    выбрасываем молча: имя возвращается в «потеряны», чтобы наблюдение честно сказало об утрате."""
    from . import dataplane_records as dr
    карточки, потеряны = [], []
    for имя, b64 in (файлы or {}).items():
        if b64 is None:   # превысил кап раннера; пустая строка — ПУСТОЙ файл, он законен (скан без текста)
            потеряны.append(str(имя))
            continue
        ид = "арт-" + uuid.uuid4().hex[:10]
        rec = {"id": ид, "имя": str(имя), "mime": _mime(str(имя)),
               "размер": len(base64.b64decode(b64 or "")),
               "отдел": str(отдел or "общий"), "тул": str(тул or ""), "прогон": str(прогон or ""),
               "автор": str(actor or ""), "b64": str(b64 or ""), "ttl_sec": TTL_СЕК,
               "provenance": {"fetched_at": time.time(), "recipe": "тул:" + str(тул or "вызов")}}
        dr.append(СУЩНОСТЬ, [rec])
        карточки.append(_карточка(rec))
    return {"артефакты": карточки, "потеряны": потеряны}


def получить(ид: str) -> dict | None:
    """Полная запись с b64 — для отдачи файла (HTTP/MCP). ABAC делает вызывающий слой."""
    from . import dataplane_records as dr
    return dr.get(СУЩНОСТЬ, str(ид or "").strip())


def карточка(ид: str, *, отдел_читателя: str = "") -> dict | None:
    """Метаданные без b64, с проверкой отдела: чужой = несуществующий, как у тулов."""
    rec = получить(ид)
    if not rec:
        return None
    отдел = str(rec.get("отдел") or "общий")
    читатель = str(отдел_читателя or "").strip()
    if отдел != "общий" and читатель not in (отдел, "*"):
        return None
    return _карточка(rec)


def список(отдел: str = "", предел: int = 20) -> list[dict]:
    """Артефакты, видимые отделу, свежими вперёд; карточки без b64."""
    from . import dataplane_records as dr
    пары = []
    for r in dr.query(СУЩНОСТЬ, None, None, 200):
        о = str(r.get("отдел") or "общий")
        if о != "общий" and str(отдел or "").strip() not in (о, "*"):
            continue
        пары.append((float((r.get("provenance") or {}).get("fetched_at") or 0), r))
    пары.sort(key=lambda п: -п[0])
    return [_карточка(r) for _, r in пары[:max(1, int(предел or 20))]]

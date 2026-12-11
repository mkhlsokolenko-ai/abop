"""Клиент Outline (§5.14, фаза 2): опрос документов для синка в корпуса sLAVA.

Outline — витрина методологов (регламенты/нормы). Синк-воркер читает документы через
REST API (Bearer personal token), состояние версий держит knowledge_store, заливку
в корпуса делает slava.ingest. Клиент тонкий: без сессий, только чтение.

Имя не «connector»: коннекторы ABOP — про шину Redpanda (ADR-102); это читающий
источник БЗ, как cards/poll у sLAVA-контура.
"""
from __future__ import annotations

import os
from typing import Any

import httpx

_TIMEOUT = httpx.Timeout(15.0, connect=5.0)


def base_url() -> str:
    """Адрес Outline из env (по умолчанию — наш инстанс на server-1)."""
    return (os.getenv("OUTLINE_URL") or "http://5.129.192.63:8098").rstrip("/")


def api_key() -> str:
    return os.getenv("OUTLINE_API_KEY") or ""


def подключён() -> bool:
    """Источник жив, если задан ключ (URL есть всегда — свой инстанс)."""
    return bool(api_key())


def _auth() -> dict[str, str]:
    return {"Authorization": "Bearer " + api_key(), "Content-Type": "application/json",
            "Accept": "application/json"}


async def документы(limit: int = 100) -> list[dict[str, Any]]:
    """Все документы Outline (пагинация documents.list): id, title, collectionId, updatedAt."""
    из: list[dict[str, Any]] = []
    offset = 0
    async with httpx.AsyncClient(timeout=_TIMEOUT) as cl:
        while True:
            r = await cl.post(base_url() + "/api/documents.list",
                              headers=_auth(), json={"limit": min(limit, 100), "offset": offset})
            if r.status_code != 200:
                raise RuntimeError("outline documents.list: HTTP " + str(r.status_code))
            # живой Outline отдаёт документы сразу в data (list, пагинация — отдельным
            # ключом pagination); dict с "documents" — страховка старого формата
            data = r.json().get("data") or []
            if isinstance(data, dict):
                data = data.get("documents") or []
            из.extend(data)
            if len(data) < 100 or len(из) >= limit:
                return из
            offset += len(data)


async def экспорт(doc_id: str) -> str:
    """Markdown-тело документа (documents.export)."""
    async with httpx.AsyncClient(timeout=_TIMEOUT) as cl:
        r = await cl.post(base_url() + "/api/documents.export",
                          headers=_auth(), json={"id": doc_id})
        if r.status_code != 200:
            raise RuntimeError("outline export " + doc_id + ": HTTP " + str(r.status_code))
        return r.json().get("data") or ""


async def коллекции() -> list[dict[str, Any]]:
    """Коллекции Outline (для витрины: из каких разделов берём)."""
    async with httpx.AsyncClient(timeout=_TIMEOUT) as cl:
        r = await cl.post(base_url() + "/api/collections.list", headers=_auth(), json={})
        if r.status_code != 200:
            raise RuntimeError("outline collections.list: HTTP " + str(r.status_code))
        data = r.json().get("data") or []
        if isinstance(data, dict):
            data = data.get("collections") or []
        return data

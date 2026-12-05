# -*- coding: utf-8 -*-
"""Секреты из внешнего менеджера (P0-4, бэклог 05.12).

До этого ключи провайдеров лежали в Postgres, а коннектор читал секреты из env-файла:
маска в API была, но «источник правды» — та же база/файл. Здесь — единая точка, через
которую секрет либо остаётся в прежнем месте (`db`, поведение по умолчанию), либо
читается из HashiCorp Vault KV v2 (`vault`).

Контракт ссылки: в базе/конфиге хранится НЕ значение, а `vault:<имя>`; значение живёт
только в менеджере. Нет Vault при включённом бэкенде — ошибка (fail-closed), а не тихий
откат на копию в PG: иначе «внешний менеджер» превращается в декорацию.

Env:
  ABOP_SECRETS_BACKEND   db | vault (по умолчанию db)
  VAULT_ADDR             http://127.0.0.1:8200
  VAULT_TOKEN            токен с правом read/write на KV
  ABOP_VAULT_MOUNT       secret  (KV v2 mount)
  ABOP_VAULT_PREFIX      abop    (путь внутри mount)
  ABOP_VAULT_TIMEOUT     5       (сек, sync-вызов)
"""
from __future__ import annotations

import os
import re

import httpx

BACKEND = os.getenv("ABOP_SECRETS_BACKEND", "db").strip().lower()
VAULT_ADDR = os.getenv("VAULT_ADDR", "").strip().rstrip("/")
VAULT_TOKEN = os.getenv("VAULT_TOKEN", "").strip()
VAULT_MOUNT = os.getenv("ABOP_VAULT_MOUNT", "secret").strip().strip("/") or "secret"
VAULT_PREFIX = os.getenv("ABOP_VAULT_PREFIX", "abop").strip().strip("/")
VAULT_TIMEOUT = max(1.0, float(os.getenv("ABOP_VAULT_TIMEOUT", "5") or 5))

ПРЕФИКС_ССЫЛКИ = "vault:"
_РЕ_ИМЯ = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,120}$")


class SecretStoreError(RuntimeError):
    """Менеджер недоступен или настроен неполно — секрет не выдан (fail-closed)."""


def бэкенд() -> str:
    return BACKEND


def это_ссылка(значение) -> bool:
    return str(значение or "").startswith(ПРЕФИКС_ССЫЛКИ)


def _имя(имя: str) -> str:
    н = str(имя or "").strip().strip("/")
    if not _РЕ_ИМЯ.match(н) or ".." in н.split("/"):
        raise SecretStoreError(f"недопустимое имя секрета: {имя!r}")
    return н


def _проверка() -> None:
    if not VAULT_ADDR or not VAULT_TOKEN:
        raise SecretStoreError("ABOP_SECRETS_BACKEND=vault, но VAULT_ADDR/VAULT_TOKEN не заданы")


def _url(имя: str) -> str:
    return f"{VAULT_ADDR}/v1/{VAULT_MOUNT}/data/{VAULT_PREFIX}/{_имя(имя)}"


def _заголовки() -> dict:
    return {"X-Vault-Token": VAULT_TOKEN}


def прочитать(имя: str) -> str | None:
    """Значение секрета или None (нет такого). Недоступность менеджера — исключение."""
    _проверка()
    try:
        with httpx.Client(timeout=VAULT_TIMEOUT) as c:
            r = c.get(_url(имя), headers=_заголовки())
    except httpx.HTTPError as ex:
        raise SecretStoreError(f"Vault недоступен: {type(ex).__name__}: {str(ex)[:120]}") from ex
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise SecretStoreError(f"Vault отказал: {r.status_code} {r.text[:120]}")
    try:
        data = (r.json() or {}).get("data", {}).get("data", {}) or {}
    except ValueError as ex:
        raise SecretStoreError("Vault вернул не JSON") from ex
    value = data.get("value")
    if value is None:  # одна плоская пара ключ-значение тоже допустима
        value = next(iter(data.values()), None)
    return None if value is None else str(value)


def записать(имя: str, значение: str) -> str:
    """Положить секрет в менеджер; вернуть ссылку `vault:<имя>` для хранения вместо значения."""
    _проверка()
    if not str(значение or ""):
        raise SecretStoreError("пустое значение секрета не записывается")
    try:
        with httpx.Client(timeout=VAULT_TIMEOUT) as c:
            r = c.post(_url(имя), headers=_заголовки(), json={"data": {"value": str(значение)}})
    except httpx.HTTPError as ex:
        raise SecretStoreError(f"Vault недоступен: {type(ex).__name__}: {str(ex)[:120]}") from ex
    if r.status_code not in (200, 204):
        raise SecretStoreError(f"Vault отказал в записи: {r.status_code} {r.text[:120]}")
    return ПРЕФИКС_ССЫЛКИ + _имя(имя)


def удалить(имя: str) -> bool:
    _проверка()
    try:
        with httpx.Client(timeout=VAULT_TIMEOUT) as c:
            r = c.delete(_url(имя), headers=_заголовки())
    except httpx.HTTPError as ex:
        raise SecretStoreError(f"Vault недоступен: {type(ex).__name__}: {str(ex)[:120]}") from ex
    return r.status_code in (200, 204)


def разрешить(значение) -> str:
    """Значение для использования: обычная строка — как есть, ссылка — из менеджера."""
    v = str(значение or "")
    if not это_ссылка(v):
        return v
    return прочитать(v[len(ПРЕФИКС_ССЫЛКИ):]) or ""


def здоровье() -> dict:
    if BACKEND != "vault":
        return {"бэкенд": "db", "готов": True,
                "примечание": "ключи в PG; в API только маска; для внешнего менеджера — ABOP_SECRETS_BACKEND=vault"}
    try:
        _проверка()
        with httpx.Client(timeout=VAULT_TIMEOUT) as c:
            r = c.get(f"{VAULT_ADDR}/v1/sys/health", headers=_заголовки())
        return {"бэкенд": "vault", "готов": r.status_code in (200, 429, 472, 473),
                "код": r.status_code, "адрес": VAULT_ADDR, "путь": f"{VAULT_MOUNT}/{VAULT_PREFIX}"}
    except Exception as ex:  # noqa: BLE001 — здоровье спрашивают ради ответа, не исключения
        return {"бэкенд": "vault", "готов": False, "причина": f"{type(ex).__name__}: {str(ex)[:120]}"}

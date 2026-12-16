# -*- coding: utf-8 -*-
"""Keycloak Admin REST: единственный выход в сеть для админ-панели и SCIM.

Вынесен из `routes/admin.py` потому, что SCIM-провизионирование (routes/scim.py) говорит
с тем же Keycloak. Настройки — те же env, что у админки: KC_ADMIN_BASE / KC_ADMIN_USER /
KC_ADMIN_PASS, realm из KEYCLOAK_ISSUER. Тесты подменяют `call` — весь сетевой слой
сводится к одной функции, логику провизионирования можно проверять без живого Keycloak.
"""
from __future__ import annotations

import os
import time

from dataclasses import dataclass, field
from typing import Any

import httpx


def base() -> str:
    """Базовый URL Keycloak (без /realms/...), из KEYCLOAK_ADMIN_BASE или ISSUER."""
    b = os.getenv("KEYCLOAK_ADMIN_BASE")
    if b:
        return b.rstrip("/")
    iss = os.getenv("KEYCLOAK_ISSUER") or "http://127.0.0.1:8811/realms/abop"
    return iss.split("/realms/")[0].rstrip("/")


def realm() -> str:
    """Realm, которым управляет админка (обычно abop)."""
    return (os.getenv("KEYCLOAK_ISSUER") or "/realms/abop").split("/realms/")[-1].strip("/") or "abop"


def configured() -> bool:
    """Задан ли пароль админа Keycloak — без него Admin REST недоступен."""
    return bool(_pass())


# Пароль админа KC: env KC_ADMIN_PASS — переходный канал, канон — секрет keycloak/admin-pass
# в менеджере секретов (OpenBao, контракт server/secrets.py). Кэш на процесс: значение
# не перечитывается в рантайме, смена — запись секрета + рестарт контейнера.
_PASS_КЭШ: str | None = None


def _pass() -> str:
    """Пароль админа KC: env или секрет менеджера. В логи/ответы не попадает."""
    global _PASS_КЭШ
    if os.getenv("KC_ADMIN_PASS", ""):
        return os.getenv("KC_ADMIN_PASS", "")
    if _PASS_КЭШ is not None:
        return _PASS_КЭШ
    if os.getenv("ABOP_SECRETS_BACKEND", "db") != "vault":
        return ""
    try:
        from . import secrets as _sec
        _PASS_КЭШ = _sec.прочитать("keycloak/admin-pass") or ""
    except _sec.SecretStoreError:
        return ""  # ручки скажут «не настроено»; fail-soft на чтении, мутация не пройдёт
    return _PASS_КЭШ


@dataclass
class Resp:
    """Ответ Admin REST: код, разобранное тело и заголовки (нужен Location при создании)."""

    status: int
    body: Any = None
    headers: dict = field(default_factory=dict)


_ТОКЕН: dict[str, Any] = {"value": "", "exp": 0.0}


async def _token(client: httpx.AsyncClient) -> str:
    """Токен админа realm master (admin-cli). Кэшируется до истечения."""
    if _ТОКЕН["value"] and time.time() < _ТОКЕН["exp"]:
        return str(_ТОКЕН["value"])
    usr = os.getenv("KC_ADMIN_USER", "admin")
    pw = _pass()
    if not pw:
        raise RuntimeError("нет KC_ADMIN_PASS и секрета keycloak/admin-pass — Keycloak Admin REST недоступен")
    r = await client.post(base() + "/realms/master/protocol/openid-connect/token",
                          data={"client_id": "admin-cli", "grant_type": "password",
                                "username": usr, "password": pw})
    if r.status_code != 200:
        raise RuntimeError(f"Keycloak admin: не удалось получить токен (HTTP {r.status_code})")
    j = r.json()
    _ТОКЕН["value"] = j.get("access_token", "")
    _ТОКЕН["exp"] = time.time() + max(10, int(j.get("expires_in") or 60) - 30)
    return str(_ТОКЕН["value"])


def _тело(r: httpx.Response) -> Any:
    if not r.content:
        return None
    try:
        return r.json()
    except ValueError:
        return r.text


async def call(method: str, path: str, *, json: Any = None,
               params: dict | None = None, _retry: bool = True) -> Resp:
    """Один запрос к Admin REST. `path` — после базового URL, напр. /admin/realms/abop/users.

    Сетевые ошибки не роняют ручку: возвращается Resp(502) — вызывающий сам решает, что это
    значит для клиента (SCIM скажет 502 по-своему, админка — HTTPException).
    """
    url = base() + path
    async with httpx.AsyncClient(timeout=20) as c:
        try:
            tok = await _token(c)
        except (httpx.HTTPError, RuntimeError) as e:  # noqa: BLE001
            return Resp(502, {"error": str(e)})
        try:
            r = await c.request(method, url, headers={"Authorization": "Bearer " + tok},
                                json=json, params=params)
        except httpx.HTTPError as e:  # noqa: BLE001
            return Resp(502, {"error": str(e)})
    if r.status_code == 401 and _retry:
        _ТОКЕН["value"], _ТОКЕН["exp"] = "", 0.0
        return await call(method, path, json=json, params=params, _retry=False)
    return Resp(r.status_code, _тело(r), dict(r.headers))

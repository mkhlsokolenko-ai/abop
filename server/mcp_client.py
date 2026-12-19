# -*- coding: utf-8 -*-
"""Выход к внешним MCP-серверам (P1-6): только утверждённые и только в своей области.

fastmcp уже в образе ради MCP-сервера ABOP (`server/mcp_server.py`) — тем же клиентом
ходим наружу. Одна сессия на вызов: открыть, вызвать, закрыть; таймаут; любая ошибка —
наблюдение-текст, а не падение прогона (тул, который упал, не должен уносить прогон).

Гейты на каждом вызове, а не только при показе:
1. сервер есть в реестре и `status == approved` (иначе — отказ, как «нет такого»);
2. `scope` сервера допускает отдел агента (ABAC; пустой scope ⇒ всем, как у систем);
3. guardrails и action-гейт отрабатывают в run_tool ДО этого модуля — здесь их дубля нет.
Креды — по `auth_ref` (имя env-переменной или ссылка `vault:`), значение не логируется.
"""
from __future__ import annotations

import json
import os

ТАЙМАУТ_ВЫЗОВА = max(5.0, float(os.getenv("ABOP_MCP_CALL_TIMEOUT", "60") or 60))
ТАЙМАУТ_ОБЗОРА = max(3.0, float(os.getenv("ABOP_MCP_DISCOVER_TIMEOUT", "20") or 20))


def _токен(auth_ref: str) -> str:
    имя = str(auth_ref or "").strip()
    if not имя:
        return ""
    if имя.startswith("vault:"):
        from . import secrets
        return secrets.разрешить(имя)
    return os.getenv(имя, "")


def _клиент(url: str, token: str, timeout: float):
    from fastmcp import Client
    авторизация = None
    if token:
        from fastmcp.client.auth import BearerAuth
        авторизация = BearerAuth(token)
    return Client(url, auth=авторизация, timeout=timeout)


async def список_тулов(server: dict, timeout: float | None = None) -> dict:
    """Что сервер открывает — для шага ревью (discover). Возвращает {tools, error}."""
    url = str((server or {}).get("url") or "").strip()
    if not url:
        return {"tools": [], "error": "не задан URL сервера"}
    try:
        token = _токен(server.get("auth_ref") or "")
    except Exception as ex:  # noqa: BLE001 — секрет недоступен: честный отказ, не пустой список
        return {"tools": [], "error": f"секрет {server.get('auth_ref')}: {type(ex).__name__}: {str(ex)[:160]}"}
    try:
        async with _клиент(url, token, timeout or ТАЙМАУТ_ОБЗОРА) as c:
            тулы = await c.list_tools()
        return {"tools": [{"name": str(getattr(t, "name", "") or ""),
                           "description": str(getattr(t, "description", "") or "")[:300]}
                          for t in (тулы or [])],
                "error": None}
    except ImportError:
        return {"tools": [], "error": "fastmcp не установлен в образе — выход к MCP недоступен"}
    except Exception as ex:  # noqa: BLE001 — недоступный сервер это данные ревью, не падение
        return {"tools": [], "error": f"{type(ex).__name__}: {str(ex)[:300]}"}


async def вызвать_по_имени(полное: str, args: dict, *, family: str = "", actor: str = "",
                          сырой: bool = False):
    """Вызов `mcp:<сервер>:<тул>`. Отказ — текст с причиной; успех — JSON-ответ сервера.
    `сырой=True` — сам CallToolResult: у вызывающего свой разбор (skill_tools._mcp_конверт)."""
    части = str(полное or "").split(":", 2)
    if len(части) != 3 or части[0] != "mcp" or not части[1] or not части[2]:
        return "mcp: имя вызова должно быть mcp:<сервер>:<тул>"
    _, sid, тул = части
    from . import mcp_registry
    сервер = await mcp_registry.get(sid)
    # Неутверждённый/чужой сервер для агента неотличим от несуществующего — и это намеренно.
    if not сервер or сервер.get("status") != "approved" or not mcp_registry._ключ_видимости(сервер, family):
        _лог("mcp.call_refused", server=sid, tool=тул, family=family or "", actor=actor or "")
        return (f"MCP-сервер «{sid}» недоступен: его нет в реестре, он не утверждён или "
                f"закрыт для отдела «{family or '—'}» — вызов не выполнен")
    try:
        token = _токен(сервер.get("auth_ref") or "")
    except Exception as ex:  # noqa: BLE001
        return f"MCP-сервер «{sid}»: секрет недоступен ({type(ex).__name__}: {str(ex)[:120]})"
    try:
        async with _клиент(сервер["url"], token, ТАЙМАУТ_ВЫЗОВА) as c:
            res = await c.call_tool(тул, dict(args or {}))
        _лог("mcp.call_done", server=sid, tool=тул, family=family or "", actor=actor or "")
        return res if сырой else _ответ(res)
    except ImportError:
        return "fastmcp не установлен в образе — выход к MCP недоступен"
    except Exception as ex:  # noqa: BLE001 — ошибка удалённого тула это наблюдение, не падение
        _лог("mcp.call_failed", server=sid, tool=тул, error=f"{type(ex).__name__}: {str(ex)[:200]}")
        return f"MCP-сервер «{sid}», тул «{тул}»: {type(ex).__name__}: {str(ex)[:300]}"


def _ответ(res) -> str:
    """CallToolResult → текст: структурные данные, если есть; иначе текстовые блоки.

    Строка в .data (живой fastmcp 4.0.11 отдаёт её и для текстового тула, и для сервера,
    отвечающего JSON-строкой, как наш mcp_server) остаётся собой: JSON-обёртка с кавычками
    и экранированием — двойное кодирование, агент читает ответ хуже (аудит 06.12).

    Конверт расчёта (structuredContent с ключом `detail`, как у mira-calc): detail — это
    полный расчёт для артефакта (skill_tools._mcp_конверт), в наблюдение он не едет — там
    конверт без него, иначе лимит резал бы JSON посреди."""
    данные = getattr(res, "data", None)
    if isinstance(данные, dict) and "detail" in данные:
        данные = {k: v for k, v in данные.items() if k != "detail"}
    if isinstance(данные, str):
        return данные[:4000]
    if данные is not None:
        try:
            return json.dumps(данные, ensure_ascii=False)[:4000]
        except (TypeError, ValueError):
            return str(данные)[:4000]
    куски = [str(getattr(б, "text", "") or "") for б in (getattr(res, "content", None) or [])]
    текст = "\n".join(к for к in куски if к).strip()
    return (текст or "(сервер вернул пустой ответ)")[:4000]


def _лог(событие: str, **поля) -> None:
    try:
        from . import observability as obs
        obs.log_event("info" if событие != "mcp.call_failed" else "warning", событие, **поля)
    except Exception:  # noqa: BLE001 — наблюдаемость не вправе ронять вызов
        pass

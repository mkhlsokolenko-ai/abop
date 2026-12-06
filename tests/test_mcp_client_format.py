# -*- coding: utf-8 -*-
"""Хвост аудита 06.12: формат ответа живого MCP-сервера.

fastmcp 4.0.11 на call_tool отдаёт CallToolResult, где .data у текстового тула —
СТРОКА; наш mcp_server тоже отвечает JSON-строкой. _ответ обязан отдавать строку как
есть: JSON-обёртка с кавычками и экранированием — двойное кодирование, агент читает
ответ хуже. Протокол настоящий, in-memory (без подмен клиента)."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))


def test_строка_остаётся_текстом_структура_остаётся_json():
    from fastmcp import FastMCP
    from server import mcp_client

    m = FastMCP("проба")

    @m.tool
    def dic(a: int) -> dict:
        return {"x": a}

    @m.tool
    def txt() -> str:
        return "просто текст"

    @m.tool
    def nada() -> None:
        return None

    @m.tool
    def json_str() -> str:
        return '{"tools": [{"name": "t"}]}'

    async def прогнать():
        from fastmcp import Client
        async with Client(m) as c:
            dic = mcp_client._ответ(await c.call_tool("dic", {"a": 2}))
            txt = mcp_client._ответ(await c.call_tool("txt", {}))
            nada = mcp_client._ответ(await c.call_tool("nada", {}))
            js = mcp_client._ответ(await c.call_tool("json_str", {}))
        return dic, txt, nada, js

    dic, txt, nada, js = asyncio.run(прогнать())
    assert dic == '{"x": 2}', "структурный ответ остаётся JSON"
    assert txt == "просто текст", "текст не должен ехать в JSON-кавычках (двойное кодирование)"
    assert nada == "(сервер вернул пустой ответ)"
    assert js == '{"tools": [{"name": "t"}]}', "JSON-строка сервера не должна экранироваться повторно"

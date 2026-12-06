# -*- coding: utf-8 -*-
"""Демо-движок ACP: внешний исполнитель для живой проверки моста (P1-1, «стенд»).

Настоящий ACP-сервер v1 на чистом Python: JSON-RPC 2.0 построчно в stdio, без LLM —
детерминированный микрозацикл «мысль → запись файла → чтение назад → вывод → cost».
Назначение — не интеллект, а протокол: показать, что ABOP-мост поднимает внешний
процесс, обслуживает его запросы (fs/*, session/request_permission) и собирает
результат (уведомления session/update, usage_update). Подключается ops-ом:

    ABOP_ACP_COMMAND="python /app/scripts/acp_demo_engine.py"

Разрешение спрашивается только при ABOP_DEMO_ACP_ASK=1 (без человека заявка HITL
ждёт таймаута — для живой проверки не задаём; HITL-ветка покрыта test_engine_acp).
"""
from __future__ import annotations

import json
import os
import sys
import uuid

_ВЕРСИЯ = 1


def _послать(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _ответ(id_, result: dict) -> None:
    _послать({"jsonrpc": "2.0", "id": id_, "result": result})


def _ошибка(id_, message: str) -> None:
    _послать({"jsonrpc": "2.0", "id": id_, "error": {"code": -32000, "message": message}})


def _запрос(method: str, params: dict) -> dict:
    """Исходящий запрос к ACP-клиенту (ABOP): ответ ждём строкой; чужие строки
    без id (например, session/cancel) — сигналы: запоминаем и читаем дальше."""
    rid = uuid.uuid4().hex
    _послать({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    while True:
        line = sys.stdin.readline()
        if not line:
            raise EOFError("клиент закрыл stdio")
        msg = json.loads(line)
        if msg.get("id") == rid:
            if "error" in msg:
                raise RuntimeError(str((msg.get("error") or {}).get("message") or "ошибка клиента"))
            return msg.get("result") or {}
        if "method" in msg and "id" not in msg:   # уведомление клиента: отмена врасплох
            raise _Отмена()


class _Отмена(Exception):
    pass


def _update(session_id: str, **поля) -> None:
    _послать({"jsonrpc": "2.0", "method": "session/update",
              "params": {"sessionId": session_id, "update": поля}})


def _разрешение(session_id: str) -> bool:
    """session/request_permission: спросить человека через HITL-контур ABOP."""
    res = _запрос("session/request_permission", {
        "sessionId": session_id,
        "toolCall": {"toolCallId": uuid.uuid4().hex, "title": "Демо: записать файл",
                     "kind": "other"},
        "options": [
            {"optionId": "allow", "name": "Разрешить", "kind": "allow_once"},
            {"optionId": "deny", "name": "Отклонить", "kind": "reject_once"},
        ]})
    исход = ((res.get("outcome") or {}).get("outcome") or "")
    опция = str((res.get("outcome") or {}).get("optionId") or "")
    return исход == "selected" and опция == "allow"


def _prompt(session_id: str, текст: str) -> dict:
    """Микрозацикл прогона: всё видно в артефактах и счётчиках моста."""
    _update(session_id, sessionUpdate="agent_thought_chunk",
            content={"type": "text", "text": f"Задача получена: {len(текст)} символов. Разбираю."})
    if os.getenv("ABOP_DEMO_ACP_ASK") and not _разрешение(session_id):
        _update(session_id, sessionUpdate="agent_message_chunk",
                content={"type": "text", "text": "Человек отклонил действие — останавливаюсь."})
        return {"stopReason": "refusal"}

    отчёт = (f"Демо-прогон внешнего движка ACP.\n\n"
             f"Задача ({len(текст)} симв.) обработана детерминированно, без LLM.\n\n"
             f"Первые строки задачи:\n{текст[:600]}\n")
    call = uuid.uuid4().hex[:8]
    _update(session_id, sessionUpdate="tool_call", toolCallId=call,
            title=f"fs/write_text_file report.txt", kind="create", status="pending")
    _запрос("fs/write_text_file", {"path": "report.txt", "content": отчёт})
    _update(session_id, sessionUpdate="tool_call", toolCallId=call,
            kind="create", status="completed")
    прочитано = str((_запрос("fs/read_text_file", {"path": "report.txt"})
                     .get("content") or ""))
    if прочитано != отчёт:
        raise RuntimeError(f"контроль чтения не сошёлся: {len(прочитано)} байт вместо {len(отчёт)}")

    for кусок in ("Файл report.txt записан и перечитан в песочнице прогона. ",
                  "Артефакт станет виден отделу после закрытия песочницы. ",
                  "Прогон демо-движка завершён."):
        _update(session_id, sessionUpdate="agent_message_chunk",
                content={"type": "text", "text": кусок})
    _update(session_id, sessionUpdate="usage_update",
            used=len(текст) + len(отчёт), size=4096,
            cost={"amount": 0.15, "currency": "USD"})
    return {"stopReason": "end_turn"}


def main() -> None:
    # Windows: stdio по умолчанию в cp1251 — кириллица JSON-RPC превращается в кракозябры
    # на границе процесса (прод-Linux в utf-8, поэтому грабля всплывает только на dev-машине).
    for поток in (sys.stdin, sys.stdout):
        try:
            поток.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):   # старый питон / уже закрытый поток
            pass
    сессии: dict[str, str] = {}
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        метод = str(msg.get("method") or "")
        params = dict(msg.get("params") or {})
        id_ = msg.get("id")
        try:
            if метод == "initialize":
                _ответ(id_, {"protocolVersion": _ВЕРСИЯ,
                             "serverCapabilities": {"promptCapabilities": {"loadSession": False}},
                             "agentInfo": {"name": "abop-demo-acp", "version": "1.0"},
                             "authMethods": []})
            elif метод == "session/new":
                sid = uuid.uuid4().hex
                сессии[sid] = str(params.get("cwd") or "")
                _ответ(id_, {"sessionId": sid})
            elif метод == "session/prompt":
                sid = str(params.get("sessionId") or "")
                если_sid = сессии.get(sid)
                if если_sid is None:
                    _ошибка(id_, f"сессии {sid} нет")
                    continue
                текст = "\n".join(str((б or {}).get("text") or "")
                                  for б in (params.get("prompt") or []) if isinstance(б, dict))
                _ответ(id_, _prompt(sid, текст))
            else:
                _ошибка(id_, f"метод {метод} не поддерживается демо-движком")
        except _Отмена:
            if id_ is not None:
                _ответ(id_, {"stopReason": "cancelled"})
        except (RuntimeError, EOFError) as ex:
            if id_ is not None:
                _ошибка(id_, f"демо-движок: {ex}")


if __name__ == "__main__":
    main()

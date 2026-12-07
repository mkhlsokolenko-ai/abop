# -*- coding: utf-8 -*-
"""Настоящий LLM-движок ACP: внешний исполнитель прогона с живой моделью (07.12).

Протокол тот же, что у демо-движка (`acp_demo_engine.py`), но «мысль» — настоящий
вызов LLM (DeepSeek, OpenAI-совместимый /chat/completions): ответ модели уходит
агенту сообщениями session/update, стоимость и токены — из usage ответа.
Инструментов у движка нет — прогон всегда end_turn; fs-гейты моста не задействуются.

Подключение (ops, контейнер abop-webapi):

    ABOP_ACP_COMMAND="python /app/scripts/acp_llm_engine.py"
    ABOP_ACP_LLM_API_KEY=sk-…            # ключ провайдера
    ABOP_ACP_LLM_BASE_URL=https://api.deepseek.com
    ABOP_ACP_LLM_MODEL=deepseek-chat
    ABOP_ACP_LLM_PRICE_IN=0.27           # $/1M входных токенов (для cost)
    ABOP_ACP_LLM_PRICE_OUT=1.10          # $/1M выходных

Ключ не пишется в лог и не возвращается в ответах; при его отсутствии движок
отвечает честной ошибкой (мост превращает её в failed прогона с причиной).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

_ВЕРСИЯ = 1


def _послать(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _ответ(id_, result: dict) -> None:
    _послать({"jsonrpc": "2.0", "id": id_, "result": result})


def _ошибка(id_, message: str) -> None:
    _послать({"jsonrpc": "2.0", "id": id_, "error": {"code": -32000, "message": message}})


def _update(session_id: str, **поля) -> None:
    _послать({"jsonrpc": "2.0", "method": "session/update",
              "params": {"sessionId": session_id, "update": поля}})


def _llm(текст: str) -> tuple[str, int, int, bool]:
    """Вызов модели: (ответ, токены входа, токены выхода, локальный_бокс).
    Приоритет ABOP_ACP_LLM_*, фолбэк LOCAL_LLM_* (свой Qwen-бокс: стоимость 0).
    Без ключа — честный отказ."""
    key = (os.getenv("ABOP_ACP_LLM_API_KEY") or os.getenv("LOCAL_LLM_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("ABOP_ACP_LLM_API_KEY/LOCAL_LLM_API_KEY не задан — LLM-движок не может вызвать модель")
    base = (os.getenv("ABOP_ACP_LLM_BASE_URL") or os.getenv("LOCAL_LLM_BASE_URL")
            or "https://api.deepseek.com").rstrip("/")
    model = os.getenv("ABOP_ACP_LLM_MODEL") or os.getenv("LOCAL_LLM_MODEL") or "deepseek-chat"
    локальный = "ABOP_ACP_LLM_BASE_URL" not in os.environ and "LOCAL_LLM_BASE_URL" in os.environ
    system = os.getenv("ABOP_ACP_LLM_SYSTEM") or (
        "Ты — исполнитель задач в среде ABOP. Отвечай по-русски, кратко и по делу: "
        "что сделано, какие факты использованы, что требует человека. Вымыслы не допускаются.")
    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": текст}],
        "stream": False,
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base + "/chat/completions", data=body,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    t0 = time.time()
    # Таймаут — env: мёртвый бокс не должен подвешивать прогон на минуты; ошибка честная.
    таймаут = int(os.getenv("ABOP_ACP_LLM_TIMEOUT") or 120)
    try:
        with urllib.request.urlopen(req, timeout=таймаут) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as ex:
        тело = ""
        try:
            тело = ex.read().decode("utf-8", "replace")[:200]
        except Exception:  # noqa: BLE001 — тело ошибки необязательно
            pass
        raise RuntimeError(f"модель ответила HTTP {ex.code}: {тело or ex.reason}")
    except (urllib.error.URLError, TimeoutError, ConnectionError) as ex:
        причина = getattr(ex, "reason", ex)
        raise RuntimeError(f"LLM-эндпоинт недоступен ({base}): {причина} — проверьте бокс и "
                           f"LOCAL_LLM_BASE_URL/ABOP_ACP_LLM_BASE_URL")
    dt = time.time() - t0
    ответ = str((((data.get("choices") or [{}])[0].get("message") or {}).get("content")) or "")
    usage = data.get("usage") or {}
    вход = int(usage.get("prompt_tokens") or 0)
    выход = int(usage.get("completion_tokens") or 0)
    sys.stderr.write(f"[acp_llm_engine] {model}: {вход}→{выход} токенов за {dt:.1f} с\n")
    return ответ, вход, выход, локальный


def _цена(вход: int, выход: int, локальный: bool) -> float:
    """Стоимость вызова в USD: свой бокс — 0; тарифы env ($/1M токенов), по умолчанию deepseek-chat."""
    if локальный:
        return 0.0
    п_in = float(os.getenv("ABOP_ACP_LLM_PRICE_IN") or 0.27)
    п_out = float(os.getenv("ABOP_ACP_LLM_PRICE_OUT") or 1.10)
    return round(вход / 1e6 * п_in + выход / 1e6 * п_out, 6)


def _prompt(session_id: str, текст: str) -> dict:
    """Прогон: один вызов живой модели, ответ — агенту, usage — мосту."""
    _update(session_id, sessionUpdate="agent_thought_chunk",
            content={"type": "text", "text": f"Задача получена ({len(текст)} симв.) — передаю модели."})
    ответ, вход, выход, локальный = _llm(текст)
    # ответ агенту кусками по абзацам — как живой стрим
    for кусок in [ч for ч in ответ.split("\n\n") if ч.strip()]:
        _update(session_id, sessionUpdate="agent_message_chunk",
                content={"type": "text", "text": кусок.strip() + "\n\n"})
    if not ответ.strip():
        _update(session_id, sessionUpdate="agent_message_chunk",
                content={"type": "text", "text": "Модель вернула пустой ответ."})
    _update(session_id, sessionUpdate="usage_update",
            used=вход + выход, size=4096,
            cost={"amount": _цена(вход, выход, локальный), "currency": "USD"})
    return {"stopReason": "end_turn"}


def main() -> None:
    # Windows: stdio в cp1251 — на прод-Linux utf-8, грабля только на dev-машине
    for поток in (sys.stdin, sys.stdout):
        try:
            поток.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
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
                             "agentInfo": {"name": "abop-llm-acp", "version": "1.0"},
                             "authMethods": []})
            elif метод == "session/new":
                sid = uuid.uuid4().hex
                сессии[sid] = str(params.get("cwd") or "")
                _ответ(id_, {"sessionId": sid})
            elif метод == "session/prompt":
                sid = str(params.get("sessionId") or "")
                if sid not in сессии:
                    _ошибка(id_, f"сессии {sid} нет")
                    continue
                текст = "\n".join(str((б or {}).get("text") or "")
                                  for б in (params.get("prompt") or []) if isinstance(б, dict))
                _ответ(id_, _prompt(sid, текст))
            else:
                _ошибка(id_, f"метод {метод} не поддерживается LLM-движком")
        except (RuntimeError, EOFError) as ex:
            if id_ is not None:
                _ошибка(id_, f"LLM-движок: {ex}")


if __name__ == "__main__":
    main()

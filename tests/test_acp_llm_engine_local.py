# -*- coding: utf-8 -*-
"""Локальный e2e-тест LLM-движка ACP с фейковым сервером модели (07.12).

Поднимает /chat/completions на 127.0.0.1:8123, запускает scripts/acp_llm_engine.py
с ABOP_ACP_LLM_* на фейк и проверяет полный цикл JSON-RPC: initialize → session/new →
session/prompt → мысль + 2 сообщения + usage_update (токены и цена из тарифов) → end_turn.
Запуск: python tests/test_acp_llm_engine_local.py
"""
import http.server
import json
import os
import subprocess
import sys
import threading

ПОРТ = 8123
ОТВЕТ = "Первый абзац ответа модели.\n\nВторой абзац: задача выполнена, требует человека только для отправки."


class LLM(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        resp = {"choices": [{"message": {"content": ОТВЕТ}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 45}}
        data = json.dumps(resp).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows-консоль — cp1251, стрелки падают
    srv = http.server.HTTPServer(("127.0.0.1", ПОРТ), LLM)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    env = dict(os.environ)
    # Windows: piped stderr у ребёнка по умолчанию cp1251 — принудим UTF-8, родитель читает UTF-8
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(ABOP_ACP_LLM_API_KEY="sk-fake",
               ABOP_ACP_LLM_BASE_URL="http://127.0.0.1:%d" % ПОРТ,
               ABOP_ACP_LLM_MODEL="fake-model",
               ABOP_ACP_LLM_PRICE_IN="0.5", ABOP_ACP_LLM_PRICE_OUT="2.0")
    корень = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = subprocess.Popen([sys.executable, os.path.join(корень, "scripts", "acp_llm_engine.py")],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", env=env, cwd=корень)

    def send(o: dict) -> None:
        p.stdin.write(json.dumps(o, ensure_ascii=False) + "\n")
        p.stdin.flush()

    send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    send({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/tmp"}})
    json.loads(p.stdout.readline())
    sid = json.loads(p.stdout.readline())["result"]["sessionId"]
    send({"jsonrpc": "2.0", "id": 3, "method": "session/prompt",
          "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "проверь даты монтажа"}]}})
    msgs = []
    while True:
        m = json.loads(p.stdout.readline())
        msgs.append(m)
        if m.get("id") == 3:
            break

    p.stdin.close()          # ДО чтения stderr: иначе движок ждёт stdin, а мы — stderr (дедлок)
    err = p.stderr.read()
    p.wait(timeout=10)
    srv.shutdown()

    upd = [m["params"]["update"] for m in msgs if m.get("method") == "session/update"]
    assert upd and upd[0]["sessionUpdate"] == "agent_thought_chunk", upd[:1]
    сооб = sum(1 for u in upd if u["sessionUpdate"] == "agent_message_chunk")
    assert сооб == 2, "ожидались 2 абзаца-сообщения, вышло %d" % сооб
    usage = [u for u in upd if u["sessionUpdate"] == "usage_update"][0]
    assert usage["used"] == 165, usage
    цена = round((120 * 0.5 + 45 * 2.0) / 1e6, 6)
    assert abs(usage["cost"]["amount"] - цена) < 1e-9, usage["cost"]
    assert usage["cost"]["currency"] == "USD"
    final = [m for m in msgs if m.get("id") == 3][0]["result"]
    assert final["stopReason"] == "end_turn", final
    assert "fake-model" in err and "120→45" in err, err
    print("ТЕСТ ПРОЙДЕН: мысль → 2 сообщения → usage 165 ткн / %s USD → end_turn; лог: %s"
          % (цена, err.strip()))


if __name__ == "__main__":
    main()

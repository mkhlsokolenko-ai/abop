# -*- coding: utf-8 -*-
"""P1-1 (ACP-мост): внешний движок как сменный исполнитель прогона.

Фейк-движок гоняет настоящий JSON-RPC цикл моста в памяти (initialize → session/new →
session/prompt с запросами fs и разрешением). Сторожатся обещания: контракт возврата
тот же ({saved, result}), ветвление по graph.engine, песочница (realpath-гейт),
разрешение через HITL-контур (approve/reject/таймаут), отмена оператором, честный
отказ без ABOP_ACP_COMMAND, артефакты и стоимость из usage_update."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import engine_acp, run_exec  # noqa: E402

АГЕНТ = {"id": "a1.v1", "name": "Аналитик", "family": "finance",
         "graph": {"nodes": [], "edges": [], "engine": "acp"}}


class ФейкДвижок:
    """ACP-сервер в памяти. Сценарий промпта: write→read→разрешение→туры→usage→end_turn.

    escape=True — движок просит читать путь ЗА песочницей (гейт обязан отказать).
    stop_reason — чем кончается промпт (end_turn / cancelled)."""

    def __init__(self, *, escape: bool = False, stop_reason: str = "end_turn"):
        self.исход: asyncio.Queue = asyncio.Queue()
        self.журнал: list[dict] = []
        self.прочитал: list = []            # ответы моста на fs/read (result или error)
        self.написал: list = []
        self.разрешение: dict | None = None
        self._escape = escape
        self._стоп = stop_reason
        self._id_промпта = None
        self._счёт = 100

    def _положить(self, obj: dict) -> None:
        self.исход.put_nowait(json.dumps(obj, ensure_ascii=False))

    def _запрос(self, method: str, params: dict) -> int:
        self._счёт += 1
        self._положить({"jsonrpc": "2.0", "id": self._счёт, "method": method, "params": params})
        return self._счёт

    def _update(self, вид: str, **поля) -> None:
        self._положить({"jsonrpc": "2.0", "method": "session/update",
                        "params": {"sessionId": "s-1", "update": {"sessionUpdate": вид, **поля}}})

    def принял(self, line: str) -> None:
        msg = json.loads(line)
        self.журнал.append(msg)
        method = msg.get("method")
        if method == "initialize":
            self._положить({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": 1}})
        elif method == "session/new":
            self._положить({"jsonrpc": "2.0", "id": msg["id"], "result": {"sessionId": "s-1"}})
        elif method == "session/prompt":
            self._id_промпта = msg["id"]
            задача = ((msg.get("params") or {}).get("prompt") or [{}])[0].get("text") or ""
            assert "КОНТРАКТ" in задача and "ПРЕДМЕТ РАБОТЫ" in задача, "задача несёт контракт и предмет"
            self._update("agent_thought_chunk", content={"type": "text", "text": "думаю"})
            self._update("agent_message_chunk", content={"type": "text", "text": "Читаю"})
            self._id_write = self._запрос("fs/write_text_file",
                                          {"sessionId": "s-1", "path": "задача.txt", "content": "привет"})
        elif method == "session/cancel":
            self._положить({"jsonrpc": "2.0", "id": self._id_промпта, "result": {"stopReason": "cancelled"}})
        elif "id" in msg and method is None:    # ответ моста на запрос движка
            rid, рез = msg.get("id"), msg.get("result")
            if rid == getattr(self, "_id_write", None):
                self.написал.append(рез)
                путь = "../побег.txt" if self._escape else "задача.txt"
                self._id_read = self._запрос("fs/read_text_file", {"sessionId": "s-1", "path": путь})
            elif rid == getattr(self, "_id_read", None):
                self.прочитал.append({"result": рез, "error": msg.get("error")})
                self._update("agent_message_chunk", content={"type": "text", "text": "Готово"})
                self._id_perm = self._запрос("session/request_permission", {
                    "sessionId": "s-1", "toolCall": {"toolCallId": "tc1", "title": "Запустить расчёт"},
                    "options": [{"optionId": "yes", "name": "Разрешить", "kind": "allow_once"},
                                {"optionId": "no", "name": "Отклонить", "kind": "reject_once"}]})
            elif rid == getattr(self, "_id_perm", None):
                self.разрешение = dict(рез or {})
                self._update("tool_call", toolCallId="tc1", title="Запустить расчёт",
                             name="bash", kind="execute", status="completed")
                self._update("usage_update", used=100, size=200000,
                             cost={"amount": 1.5, "currency": "RUB"})
                self._положить({"jsonrpc": "2.0", "id": self._id_промпта,
                                "result": {"stopReason": self._стоп}})

    async def readline(self):
        return await self.исход.get()

    def send(self, line: str) -> None:
        self.принял(line)

    def stop(self) -> None:
        self.исход.put_nowait(None)


@pytest.fixture()
def движок_фейк(monkeypatch):
    """Транспорт = фейк-движок; команда настроена. Возвращает постановщик сценария."""
    monkeypatch.setattr(engine_acp, "команда", lambda: ["fake-agent"])
    monkeypatch.setattr(engine_acp, "таймаут_прогона", lambda: 20.0)

    def _поставить(фейк: ФейкДвижок) -> ФейкДвижок:
        async def _поднять(cmd, cwd):
            return фейк
        monkeypatch.setattr(engine_acp, "_поднять_движок", _поднять)
        return фейк
    return _поставить


@pytest.fixture()
def решение(monkeypatch):
    """HITL-контур: заявка создаётся настоящим hitl_store, get возвращает заданное состояние."""
    from server import hitl_store
    hitl_store._MEM.clear()
    state = {"как": "approved"}      # по умолчанию человек соглашается

    async def _get(item_id):
        item = hitl_store._MEM.get(item_id) or {}
        if item:
            item["state"] = state["как"]
        return item

    monkeypatch.setattr(hitl_store, "get", _get)
    yield state
    hitl_store._MEM.clear()


def _агент(движок: str = "acp") -> dict:
    return dict(АГЕНТ, graph={"nodes": [], "edges": [], **({"engine": движок} if движок else {})})


def test_прогон_внешним_движком_полный_контракт(движок_фейк, решение, monkeypatch):
    """Ветвление по graph.engine: execute_agent_run идёт в ACP-мост, НЕ в ядро; тот же
    {saved, result}; вывод/туры/файлы/стоимость едут из событий сессии; файлы песочницы — артефакты."""
    from server import run_store
    from server import dataplane_records as dr

    async def _ядро_не_должно_зваться(*a, **kw):   # noqa: E306
        raise AssertionError("внешний прогон не должен исполняться внутренним движком")

    фейк = движок_фейк(ФейкДвижок())
    dr._сброс_для_тестов()
    run_store._MEM.clear()
    monkeypatch.setattr(run_exec, "_execute_agent_run", _ядро_не_должно_зваться)

    async def прогнать():
        return await run_exec.execute_agent_run(
            _агент(), {"section": "S1", "slo": "ok"}, "qa", user_context="проверь отчёт")

    out = asyncio.run(прогнать())

    assert out["result"]["engine"] == "acp"
    assert out["result"]["agent_id"] == "a1.v1", "run_store.save (PG-ветка) пишет agent_id в журнал"
    assert out["result"]["run_metrics"]["timings"]["total_ms"] >= 0, "seconds в журнале из timings"
    assert "Готово" in out["result"]["acp"]["вывод"]
    assert out["result"]["run_metrics"]["cost"]["rub"] == 1.5
    assert out["result"]["run_metrics"]["cost"]["input_tokens"] == 100
    assert out["result"]["acp"]["туры"][0]["name"] == "bash"
    assert out["result"]["summary_lines"], "карточка прогона должна сказать, что вышло"
    assert out["saved"]["id"] == out["result"]["run_id"], "прогон обязан сохраниться в журнал"
    имена = [a["имя"] for a in out["result"]["acp"]["артефакты"]]
    assert "задача.txt" in имена, "файлы песочницы обязаны уехать в артефакты"
    assert фейк.журнал[0].get("method") == "initialize"
    assert фейк.прочитал and (фейк.прочитал[0]["result"] or {}).get("content") == "привет", \
        "fs/read возвращает содержимое песочницы"


def test_путь_вне_песочницы_отказан_прогон_жив(движок_фейк, решение):
    """fs/read за границей песочницы = JSON-RPC error движку и продолжение прогона."""
    фейк = движок_фейк(ФейкДвижок(escape=True))

    async def прогнать():
        return await engine_acp.execute(_агент(), {}, "qa", user_context="сверь акты")
    out = asyncio.run(прогнать())

    assert фейк.прочитал[0]["error"], "движок должен увидеть отказ в error"
    assert out["result"]["engine"] == "acp"   # прогон дошёл до конца, не упал


def test_разрешение_approve_выбирает_allow_опцию(движок_фейк, решение):
    from server import hitl_store
    фейк = движок_фейк(ФейкДвижок())

    async def прогнать():
        return await engine_acp.execute(_агент(), {}, "qa", user_context="сверь акты")
    out = asyncio.run(прогнать())

    заявки = [i for i in hitl_store._MEM.values() if i.get("channel") == "acp"]
    assert заявки, "запрос разрешения обязан стать заявкой HITL"
    assert заявки[0]["payload"]["cfg"]["options"], "опции движка едут в заявку"
    assert фейк.разрешение == {"outcome": {"outcome": "selected", "optionId": "yes"}}
    assert out["result"]["acp"]["stop_reason"] == "end_turn"


def test_разрешение_reject_выбирает_reject_опцию(движок_фейк, решение):
    """reject при наличии reject-опции — выбранный optionId (движок знает, что человек отказал)."""
    решение["как"] = "rejected"
    фейк = движок_фейк(ФейкДвижок())

    async def прогнать():
        return await engine_acp.execute(_агент(), {}, "qa", user_context="сверь акты")
    asyncio.run(прогнать())
    assert фейк.разрешение == {"outcome": {"outcome": "selected", "optionId": "no"}}


def test_разрешение_таймаут_движку_отказ_заявка_живёт(движок_фейк, решение, monkeypatch):
    """Молчание человека до таймаута: движку outcome cancelled, заявка остаётся pending."""
    from server import hitl_store
    решение["как"] = "pending"
    monkeypatch.setattr(engine_acp, "таймаут_разрешения", lambda: 0.2)
    monkeypatch.setattr(engine_acp, "_ШАГ_ОЖИДАНИЯ", 0.05)
    фейк = движок_фейк(ФейкДвижок())

    async def прогнать():
        return await engine_acp.execute(_агент(), {}, "qa", user_context="сверь акты")
    out = asyncio.run(прогнать())

    assert фейк.разрешение == {"outcome": {"outcome": "cancelled"}}
    заявки = [i for i in hitl_store._MEM.values() if i.get("channel") == "acp"]
    assert заявки and заявки[0]["state"] == "pending", "заявка не закрыта — человек решит позже"
    assert out["result"]["engine"] == "acp"


def test_отмена_оператора_шлёт_session_cancel(движок_фейк, monkeypatch):
    """cancel_requested → мост шлёт session/cancel, прогон заканчивается cancelled."""
    from server import run_queue
    фейк = движок_фейк(ФейкДвижок())
    monkeypatch.setattr(run_queue, "cancel_requested", lambda job_id: True)

    async def прогнать():
        return await engine_acp.execute(_агент(), {}, "qa", user_context="сверь акты", job_id="job-1")
    out = asyncio.run(прогнать())

    cancel = [m for m in фейк.журнал if m.get("method") == "session/cancel"]
    assert cancel, "мост обязан послать session/cancel"
    assert out["result"]["acp"]["stop_reason"] == "cancelled"


def test_без_команды_честный_отказ(monkeypatch):
    monkeypatch.setattr(engine_acp, "команда", lambda: [])

    async def прогнать():
        return await engine_acp.execute(_агент(), {}, "qa", user_context="сверь акты")
    with pytest.raises(RuntimeError, match="ABOP_ACP_COMMAND"):
        asyncio.run(прогнать())


def test_выбор_движка_по_графу():
    assert engine_acp.выбран(_агент("acp")) is True
    assert engine_acp.выбран(_агент("external")) is True
    assert engine_acp.выбран(_агент("")) is False
    assert engine_acp.выбран({"graph": {"nodes": []}}) is False
    assert engine_acp.выбран({}) is False


def test_рука_переключения_движка():
    """POST /api/agents/{id}/engine: analyst отвергнут, manager+ переключает; internal
    стирает ключ — агент возвращается к собственному движку без следов настройки."""
    from fastapi.testclient import TestClient
    from server import web_api, agent_store

    аналитик = {"sub": "qa", "name": "qa", "roles": ["analyst"], "level": "analyst",
                "department": "finance", "dev": True}
    with TestClient(web_api.app) as c:
        сохранён = asyncio.run(agent_store.save_draft(
            name="Проба ACP", audit_id="acp-test", graph={"nodes": [], "edges": []},
            autonomy_max="A1", family="finance", created_by="qa"))
        ид = сохранён["id"]
        try:
            from server import deps
            с_личностью = deps.личность
            deps.личность = lambda _r: dict(аналитик)   # Depends(user) зовёт deps.личность
            отказ = c.post(f"/api/agents/{ид}/engine", json={"engine": "acp"})
            assert отказ.status_code in (401, 403), "переключение движка — не работа аналитика"
            deps.личность = с_личностью

            def граф(aid):
                return (asyncio.run(agent_store.get(aid)) or {}).get("graph") or {}

            r = c.post(f"/api/agents/{ид}/engine", json={"engine": "acp"})
            assert r.status_code == 200 and r.json()["engine"] == "acp"
            ид = r.json()["agent_id"]   # переключение = новая версия агента
            assert граф(ид).get("engine") == "acp", "graph.engine сохраняется с агентом"
            # сохранение сборки с канвы (только nodes/edges) не должно стирать engine:
            from server import contract_store
            asyncio.run(contract_store.save({}, {"audit_id": "acp-test", "family": "finance",
                                                 "autonomy_ceiling": "A1"}))
            с_канвы = c.post("/api/agents", json={
                "name": "Проба ACP", "contract_audit_id": "acp-test",
                "graph": {"nodes": [], "edges": []}})
            assert с_канвы.status_code in (200, 201), с_канвы.text[:200]
            ид2 = с_канвы.json().get("agent_id") or с_канвы.json().get("id") or ид
            assert граф(ид2).get("engine") == "acp", "сборка канвы обязана нести engine дальше"
            back = c.post(f"/api/agents/{ид}/engine", json={"engine": "internal"})
            assert back.status_code == 200
            ид = back.json()["agent_id"]
            assert "engine" not in граф(ид), "internal = как было всегда"
            bad = c.post(f"/api/agents/{ид}/engine", json={"engine": "claude"})
            assert bad.status_code == 422, "движков ровно два — внутренний и ACP"
        finally:
            deps.личность = с_личностью
            asyncio.run(agent_store.delete(ид))

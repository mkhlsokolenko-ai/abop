# -*- coding: utf-8 -*-
"""Шаг инструментов и бюджет reasoning-модели (слово владельца 20.12 «правь» после прогона 10:45: скорер
выдал девять нулей «без расчёта», хотя калькулятор был в промпте). Обрезанный по бюджету ответ повторяется
с тройным бюджетом; остановка цикла не по воле модели пишется в журнал с причиной; нормальный final — без записи."""
import asyncio
import json

from server import skill_tools as st


def _chat(ответы):
    """Фейк chat_fn: выдаёт ответы по очереди, запоминает бюджет каждого вызова."""
    бюджет: list = []

    async def chat_fn(messages, profile="standard", max_tokens=400, response_format=None):
        бюджет.append(max_tokens)
        r = ответы[len(бюджет) - 1]
        return {"text": r.get("text", ""), "model": r.get("model", "m"), "finish_reason": r.get("finish_reason", "stop"),
                "input_tokens": 10, "output_tokens": r.get("output_tokens", 5)}

    chat_fn.бюджет = бюджет
    return chat_fn


async def _тул(sid, name, args, **kw):
    return "[]"


def test_обрезанный_по_бюджету_шаг_повторяется_с_тройным_бюджетом(monkeypatch):
    обрезок = '{"tool":"data_query","args":{"entity":"pm_intake","filter":{"id":"pm-002"'
    целый = json.dumps({"tool": "mcp:mira-calc:initiative_score", "args": {"criteria_cost": 2}})
    chat_fn = _chat([{"text": обрезок, "finish_reason": "length", "output_tokens": 1200},
                     {"text": целый, "finish_reason": "stop", "output_tokens": 690},
                     {"text": '{"final": true}'}])
    monkeypatch.setattr(st, "run_tool", _тул)

    async def flow():
        _, журнал = await st.tool_loop("idea-scorer", "задача", chat_fn, steps=3)
        assert [ш["tool"] for ш in журнал] == ["mcp:mira-calc:initiative_score"]     # обрезок не остановил цикл
        assert журнал[0]["output_tokens"] == 690 and "stop" not in журнал[0]
        assert chat_fn.бюджет == [st.TOOL_MAX_TOKENS, st.TOOL_MAX_TOKENS * 3, st.TOOL_MAX_TOKENS]

    asyncio.run(flow())
    assert st.TOOL_MAX_TOKENS >= 2000                                  # «мышление» pro на шаге — до 1200 токенов


def test_остановка_не_по_воле_модели_пишется_в_журнал_с_причиной(monkeypatch):
    monkeypatch.setattr(st, "run_tool", _тул)

    async def прогнать(ответы):
        chat_fn = _chat(ответы)
        _, журнал = await st.tool_loop("idea-scorer", "задача", chat_fn, steps=3)
        return журнал, chat_fn

    async def flow():
        # мусор вместо JSON — одна попытка; причина, модель и обрезок ответа — в журнале прогона
        журнал, chat_fn = await прогнать([{"text": "Готово, инструментов не нужно.", "model": "flash"}])
        assert len(журнал) == 1 and журнал[0]["stop"] == "нет JSON" and журнал[0]["name"] == "остановка: нет JSON"
        assert (журнал[0]["model"], журнал[0]["ответ"], журнал[0]["input_tokens"]) == ("flash", "Готово, инструментов не нужно.", 10)
        assert len(chat_fn.бюджет) == 1
        # JSON без тула и без final
        журнал, _ = await прогнать([{"text": '{"args":{"entity":"pm_intake"}}'}])
        assert журнал[0]["stop"] == "без тула" and "tool" not in журнал[0]
        # JSON без тула, но обрезанный по бюджету (после расчёта модель пошла писать текст) — повтор спасает
        журнал, chat_fn = await прогнать([{"text": '{"итог":"сумма 19"}', "finish_reason": "length"}, {"text": '{"final": true}'}])
        assert журнал == [] and chat_fn.бюджет == [st.TOOL_MAX_TOKENS, st.TOOL_MAX_TOKENS * 3]
        # пустой, затем снова обрезанный — два вызова (бюджет и бюджет ×3), причина «обрезан по бюджету»
        журнал, chat_fn = await прогнать([{"text": "", "finish_reason": "length"},
                                          {"text": '{"tool":"x"', "finish_reason": "length"}])
        assert журнал[0]["stop"] == "обрезан по бюджету" and len(chat_fn.бюджет) == 2
        # пустой, но не по бюджету — без повтора
        журнал, chat_fn = await прогнать([{"text": "", "finish_reason": "stop"}])
        assert журнал[0]["stop"] == "пустой ответ" and len(chat_fn.бюджет) == 1
        # final — нормальное завершение: записи об остановке нет
        журнал, _ = await прогнать([{"text": '{"tool":"data_query","args":{}}'}, {"text": '{"final": true}'}])
        assert [ш["tool"] for ш in журнал] == ["data_query"]

    asyncio.run(flow())

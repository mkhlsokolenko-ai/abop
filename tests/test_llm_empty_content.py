# -*- coding: utf-8 -*-
"""Пустой content reasoning-модели (весь бюджет ушёл на «мышление») — уход к следующей модели каскада
с событием llm.cascade_fallback и без cooldown: до 20.12 уход был молчаливым, шаг инструментов оказывался
на flash без следа в журнале.

(C, слово владельца 20.12 «снять ограничения на размышления») пустой content с finish_reason=length —
это не отказ модели, а наша прижимка: та же модель повторяется с бюджетом ×4 (до потолка лимитов
ответа), и только второй пустой уходи́т по каскаду. До этого финальный текст навыка уводило на flash,
и тот писал «калькулятор недоступен» вопреки записям прогона (20.12, «Экономист»)."""
import asyncio
import json

from server import clients, model_pools, observability as obs

ТЕЛО = {
    "a": {"choices": [{"message": {"content": ""}, "finish_reason": "length"}],
          "usage": {"prompt_tokens": 10, "completion_tokens": 400}},
    "b": {"choices": [{"message": {"content": "ок"}, "finish_reason": "stop"}],
          "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
}
# пустой content по иной причине (обрыв соединения, фильтр) — бюджетом не лечится
СТОП = {"a": {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}],
              "usage": {"prompt_tokens": 10, "completion_tokens": 400}}, "b": ТЕЛО["b"]}


class _Resp:
    def __init__(self, body):
        self._body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


class _СтримОтвет:
    def __init__(self, строки):
        self._строки = строки

    def raise_for_status(self):
        pass

    async def aiter_lines(self):
        for с in self._строки:
            yield с


def _подмена(monkeypatch, тела: dict):
    """Фейк провайдера: ответ на (модель, max_tokens) из `тела` — словарь JSON либо, в стриме, список
    SSE-строк. Возвращает (вызовы [(модель, max_tokens)], события журнала)."""
    события, зов = [], []

    class _Cli:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            зов.append((json["model"], json["max_tokens"]))
            return _Resp(тела[json["model"]](json["max_tokens"]))

        def stream(self, метод, url, headers=None, json=None):
            строки = тела[json["model"]](json["max_tokens"])
            зов.append((json["model"], json["max_tokens"]))

            class _CM:
                async def __aenter__(self):
                    return _СтримОтвет(строки)

                async def __aexit__(self, *a):
                    return False
            return _CM()

    monkeypatch.setattr(obs, "log_event", lambda level, event, **fields: события.append((level, event, fields)))
    monkeypatch.setattr(clients, "_PROFILE_TS", 1.0)
    monkeypatch.setattr(clients.httpx, "AsyncClient", _Cli)
    monkeypatch.setattr(clients, "_admission", lambda: asyncio.Semaphore(4))
    monkeypatch.setattr(clients, "_route", lambda m: ("http://llm.test/v1", "k", m))
    monkeypatch.setattr(model_pools, "_COOLDOWN", {})
    return зов, события


def _sse(контент: str, финиш: str) -> list[str]:
    return ["data: " + json.dumps({"choices": [{"delta": {"content": контент}, "finish_reason": финиш}],
                                   "usage": {"prompt_tokens": 1, "completion_tokens": 1}}, ensure_ascii=False),
            "data: [DONE]"]


def test_пустой_content_не_по_длине_уходит_по_каскаду_и_пишется_в_журнал(monkeypatch):
    зов, события = _подмена(monkeypatch, {м: (lambda бюджет, т=т: т) for м, т in СТОП.items()})
    r = asyncio.run(clients.chat([{"role": "user", "content": "привет"}], cascade=["a", "b"], max_tokens=400))
    assert (r["model"], r["text"], r["finish_reason"]) == ("b", "ок", "stop") and зов == [("a", 400), ("b", 400)]
    уход = [s for s in события if s[1] == "llm.cascade_fallback"]
    assert len(уход) == 1 and уход[0][0] == "warning"
    assert уход[0][2]["model"] == "a" and уход[0][2]["base_url"] == "http://llm.test/v1"
    assert уход[0][2]["error"] == "empty content: finish_reason=stop"    # причина честная: не бюджет
    assert not [s for s in события if s[1] == "llm.reasoning_escalation"]    # не длина — бюджет ни при чём
    assert model_pools._COOLDOWN == {}                            # бюджет лечится бюджетом, не отстоем


def test_все_модели_пустые_честный_отказ_с_причиной(monkeypatch):
    _подмена(monkeypatch, {"a": (lambda бюджет: СТОП["a"])})
    try:
        asyncio.run(clients.chat([{"role": "user", "content": "привет"}], cascade=["a"], max_tokens=400))
        raised = ""
    except RuntimeError as ex:
        raised = str(ex)
    assert "недоступны" in raised and "пустой content (finish_reason=stop)" in raised


# ── (C) пустой content по длине: повтор той же модели с бюджетом ×4, каскад — потом ───────────────

def test_бюджет_эскалация_x4_до_потолка():
    э = clients._бюджет_эскалация
    assert э(400) == 1600 and э(2000) == 8000 and э(16000) == 32000
    assert э(10000) == 32000 and э(32000) is None and э(40000) is None   # потолок лимитов ответа
    assert э("abc") is None and э(None) is None


def test_по_длине_повторяет_ту_же_модель_потом_каскад(monkeypatch):
    """Оба раза пусто: a(400) → a(1600) → каскад на b с ИСХОДНЫМ бюджетом (эскалация — на модель, не
    на вызов); в журнале — событие эскалации и уход с конечным бюджетом в причине; cooldown нет."""
    зов, события = _подмена(monkeypatch, {м: (lambda бюджет, т=т: т) for м, т in ТЕЛО.items()})
    r = asyncio.run(clients.chat([{"role": "user", "content": "привет"}], cascade=["a", "b"], max_tokens=400))
    assert (r["model"], r["text"], r["finish_reason"]) == ("b", "ок", "stop")
    assert зов == [("a", 400), ("a", 1600), ("b", 400)]
    эскалации = [s for s in события if s[1] == "llm.reasoning_escalation"]
    assert len(эскалации) == 1 and эскалации[0][0] == "warning"
    assert (эскалации[0][2]["model"], эскалации[0][2]["было"], эскалации[0][2]["стало"]) == ("a", 400, 1600)
    уход = [s for s in события if s[1] == "llm.cascade_fallback"]
    assert len(уход) == 1 and уход[0][2]["model"] == "a" and "max_tokens=1600" in уход[0][2]["error"]
    assert model_pools._COOLDOWN == {}


def test_повтор_по_длине_приносит_текст_той_же_моделью(monkeypatch):
    """Повтор с большим бюджетом разобрался — ответ даёт исходная модель, каскада нет."""
    a = lambda бюджет: ({"choices": [{"message": {"content": "ок большим бюджетом"}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 900}} if бюджет > 400 else ТЕЛО["a"])
    зов, события = _подмена(monkeypatch, {"a": a, "b": (lambda бюджет: ТЕЛО["b"])})
    r = asyncio.run(clients.chat([{"role": "user", "content": "привет"}], cascade=["a", "b"], max_tokens=400))
    assert (r["model"], r["text"]) == ("a", "ок большим бюджетом") and зов == [("a", 400), ("a", 1600)]
    assert len([s for s in события if s[1] == "llm.reasoning_escalation"]) == 1
    assert not [s for s in события if s[1] == "llm.cascade_fallback"]


def test_эскалация_один_раз_на_модель(monkeypatch):
    """После повтора модель не крутится: второй пустой — каскад; в каскаде из одной модели — честный
    отказ с конечным бюджетом в причине."""
    зов, события = _подмена(monkeypatch, {м: (lambda бюджет, т=т: т) for м, т in ТЕЛО.items()})
    try:
        asyncio.run(clients.chat([{"role": "user", "content": "привет"}], cascade=["a"], max_tokens=400))
        raised = ""
    except RuntimeError as ex:
        raised = str(ex)
    assert "пустой content" in raised and "max_tokens=1600" in raised
    assert зов == [("a", 400), ("a", 1600)]
    assert len([s for s in события if s[1] == "llm.reasoning_escalation"]) == 1


def test_при_потолке_сразу_каскад(monkeypatch):
    """Поднимать некуда (потолок лимитов ответа) — без повтора, прямо к следующей модели."""
    зов, события = _подмена(monkeypatch, {м: (lambda бюджет, т=т: т) for м, т in ТЕЛО.items()})
    r = asyncio.run(clients.chat([{"role": "user", "content": "привет"}], cascade=["a", "b"], max_tokens=32000))
    assert r["model"] == "b" and зов == [("a", 32000), ("b", 32000)]
    assert not [s for s in события if s[1] == "llm.reasoning_escalation"]
    assert "max_tokens=32000" in [s for s in события if s[1] == "llm.cascade_fallback"][0][2]["error"]


def test_стрим_по_длине_повторяет_модель_и_потом_каскад(monkeypatch):
    """Стрим: ни одна дельта не ушла — повторить ту же модель можно честно; текст второй модели
    доходит до человека как есть. Уход — со событием в журнале, не молчаливый."""
    тела = {"a": (lambda бюджет: _sse("", "length")), "b": (lambda бюджет: _sse("ок", "stop"))}
    зов, события = _подмена(monkeypatch, тела)

    async def собрать():
        return [с async for с in clients.chat_stream([{"role": "user", "content": "привет"}], каскад=["a", "b"],
                                                     max_tokens=400)]
    события_стрима = asyncio.run(собрать())
    assert [с.get("delta") for с in события_стрима if с.get("delta")] == ["ок"]
    финал = события_стрима[-1]
    assert финал["done"] is True and финал["model"] == "b" and финал["finish_reason"] == "stop"
    assert зов == [("a", 400), ("a", 1600), ("b", 400)]
    assert len([s for s in события if s[1] == "llm.reasoning_escalation"]) == 1
    уход = [s for s in события if s[1] == "llm.cascade_fallback"]
    assert len(уход) == 1 and "reasoning исчерпал max_tokens=1600" in уход[0][2]["error"]


def test_стрим_не_по_длине_уходит_по_каскаду_со_событием(monkeypatch):
    тела = {"a": (lambda бюджет: _sse("", "content_filter")), "b": (lambda бюджет: _sse("ок", "stop"))}
    зов, события = _подмена(monkeypatch, тела)

    async def собрать():
        return [с async for с in clients.chat_stream([{"role": "user", "content": "привет"}], каскад=["a", "b"],
                                                     max_tokens=400)]
    assert [с.get("delta") for с in asyncio.run(собрать()) if с.get("delta")] == ["ок"]
    assert зов == [("a", 400), ("b", 400)]
    уход = [s for s in события if s[1] == "llm.cascade_fallback"]
    assert len(уход) == 1 and "finish_reason=content_filter" in уход[0][2]["error"]
    assert not [s for s in события if s[1] == "llm.reasoning_escalation"]

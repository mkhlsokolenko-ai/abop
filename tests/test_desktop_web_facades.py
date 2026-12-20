"""Поведение фасадов веб-версии десктопа — ручки с перекладкой контракта сайдкара поверх живых ручек
платформы (routes/desktop_chat.py; новые ручки desktop_agents.py и desktop_cabinet.py; пометка `ok`
в ловушке desktop_compat.py).

Проверяем конверт сайдкара (`ok` там, где панель читает `ok`; слово платформы в отказе), то, что
фасад отправляет наверх, и стор: чат — настоящий, в памяти. Внутренние ходы (`_json`, `_внутрь`)
подменяются ответами живых ручек — к LLM, очереди и Keycloak тесты не ходят.
"""
from __future__ import annotations

import json
import os

import pytest
from fastapi import Response
from fastapi.testclient import TestClient

os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import desktop_state_store as состояние  # noqa: E402
from server.routes import desktop_agents, desktop_cabinet, desktop_chat, desktop_compat  # noqa: E402
from server.web_api import app  # noqa: E402


class Платформа:
    """Подмена внутреннего хода фасада: ответ на (метод, путь) — фиксированный или функцией тела;
    запись того, что фасад отправил наверх. Ходы мимо списка идут в настоящий роут."""

    def __init__(self, monkeypatch, модуль, ход: str = "_json"):
        self.поймано: list[tuple[str, object, object]] = []          # (путь, тело, параметры)
        self.ответы: dict[tuple[str, str], object] = {}
        настоящий = getattr(модуль, ход)

        async def подмена(метод, путь, запрос, *арг, **кв):
            for (м, префикс), ответ in self.ответы.items():
                if м == метод and (путь == префикс or префикс.endswith("/") and путь.startswith(префикс)):
                    тело = арг[0] if арг else кв.get("тело")
                    параметры = кв.get("параметры")
                    self.поймано.append((путь, тело, параметры))
                    if callable(ответ) and not isinstance(ответ, Response):    # функцией тела — по шагу на вызов
                        return ответ(тело, параметры)
                    return ответ
            return await настоящий(метод, путь, запрос, *арг, **кв)

        monkeypatch.setattr(модуль, ход, подмена)

    def тела(self, путь: str) -> list:
        """JSON-тела ходов в `путь` — в порядке отправки."""
        return [json.loads(т) for п, т, _ in self.поймано if п == путь and т]


@pytest.fixture()
def c() -> TestClient:
    with TestClient(app) as клиент:
        _сброс(клиент)
        yield клиент
        _сброс(клиент)


def _сброс(клиент: TestClient) -> None:
    """Ждущие прогоны и ссылки PDF — где у живого сервера: без базы память, при ABOP_TEST_PG_DSN — PG
    (ход в цикл приложения: пул привязан к нему)."""
    состояние._MEM_WAITERS.clear()
    состояние._MEM_PDF.clear()
    if состояние._has_pg():
        async def очистить() -> None:
            from server import db
            async with db._conn() as conn:
                await conn.execute("TRUNCATE web_compat_waiter, web_compat_pdf RESTART IDENTITY")
        клиент.portal.call(очистить)


def _ждущие(c: TestClient, tid: int) -> list[str]:
    return [ж["job_id"] for ж in c.portal.call(состояние.ждущие_треда, tid)]


def _тред(c: TestClient, **поля) -> int:
    ответ = c.post("/api/modules/chat/threads", json={"title": "фасад", "profile": "standard", "skills": [], **поля})
    assert ответ.status_code == 200, ответ.text
    return ответ.json()["id"]


def _сообщения(c: TestClient, tid: int) -> list[dict]:
    return c.get(f"/api/modules/chat/threads/{tid}/messages").json()["messages"]


def _реплика(c: TestClient, tid: int, текст: str) -> None:
    """Вопрос пользователя — живым роутом платформы (запись в стор через /api/modules — только фасад)."""
    ответ = c.post(f"/api/chat/threads/{tid}/messages", json={"role": "user", "content": текст})
    assert ответ.status_code == 200, ответ.text


ПРОГОН = {"run_id": "r-77", "agent_name": "Оценщик", "summary_lines": ["итог один", "итог два"],
          "board": [{"kind": "finding", "text": "нет цен"}, {"kind": "note", "text": "не находка"}],
          "run_metrics": {"cost": {"input_tokens": 10, "output_tokens": 5, "rub": 0.01,
                                   "by_model": {"deepseek": {"calls": 2}}}}}


# ── чат: заметка, meta, имя ─────────────────────────────────────────────────────────────────────

def test_заметка_и_мета_сообщения_конвертом_сайдкара(c):
    """Заметка без треда — `{ok:false, error:"no_thread"}` с 200 (панель читает `ok`); meta —
    дописывается поверх store (`run_agent` сливается), чужого сообщения — 404 словом платформы."""
    tid = _тред(c)
    нет = c.post("/api/modules/chat/threads/999999/note", json={"content": "x"})
    assert нет.status_code == 200 and нет.json() == {"ok": False, "error": "no_thread"}
    заметка = c.post(f"/api/modules/chat/threads/{tid}/note",
                     json={"content": "карточка", "meta": {"pipeline_result": {"steps": []}}})
    assert заметка.status_code == 200 and заметка.json()["ok"] is True
    mid = заметка.json()["id"]
    assert [(м["role"], м["content"]) for м in _сообщения(c, tid)] == [("assistant", "карточка")]
    мета = c.patch(f"/api/modules/chat/threads/{tid}/messages/{mid}/meta",
                   json={"meta": {"run_agent": {"hitl_decision": "yes"}, "задача": "TSK-1"}})
    assert мета.status_code == 200 and мета.json()["ok"] is True
    сохранено = _сообщения(c, tid)[0]["meta"]
    assert сохранено["pipeline_result"] == {"steps": []}       # старое не затёрто
    assert сохранено["run_agent"]["hitl_decision"] == "yes" and сохранено["задача"] == "TSK-1"
    чужое = c.patch(f"/api/modules/chat/threads/{tid}/messages/{mid + 1}/meta", json={"meta": {}})
    assert чужое.status_code == 404 and "нет такого сообщения" in чужое.text


def test_автоимя_по_первым_репликам(c, monkeypatch):
    """Название — короткий вызов `/api/chat` по первым двум репликам: первая строка, без кавычек,
    ≤60 знаков; пустой тред — `empty`, отказ платформы — `abop` без раскрытия деталей наружу."""
    плат = Платформа(monkeypatch, desktop_chat)
    tid = _тред(c, title="Новый чат")
    assert c.post(f"/api/modules/chat/threads/{tid}/autotitle").json() == {"ok": False, "error": "empty"}
    for текст in ("Добрый день", "Посчитай ОДДС", "третья — лишняя"):
        _реплика(c, tid, текст)
    плат.ответы[("POST", "/api/chat")] = (200, {"text": '"Отчёт за квартал"\nпояснение'})
    ответ = c.post(f"/api/modules/chat/threads/{tid}/autotitle")
    assert ответ.status_code == 200 and ответ.json() == {"ok": True, "title": "Отчёт за квартал"}
    промпт = плат.тела("/api/chat")[0]["prompt"]
    assert "Добрый день\nПосчитай ОДДС" in промпт and "третья" not in промпт
    треды = c.get("/api/modules/chat/threads").json()["threads"]
    assert next(т["title"] for т in треды if т["id"] == tid) == "Отчёт за квартал"
    плат.ответы[("POST", "/api/chat")] = (429, {"detail": "слишком часто"})
    assert c.post(f"/api/modules/chat/threads/{tid}/autotitle").json() == {"ok": False, "error": "abop"}


# ── чат: прогон агента через очередь ───────────────────────────────────────────────────────────

def test_прогон_из_чата_через_очередь(c, monkeypatch):
    """run-agent → очередь платформы (202 + job_id, ждущий запомнен) → run-job: карточка в тред с
    `meta.run_agent` (сводка как у сайдкара) и `{ok, done:true, run}`; ждущий снят."""
    плат = Платформа(monkeypatch, desktop_chat)
    tid = _тред(c)
    _реплика(c, tid, "посчитай")
    плат.ответы[("POST", "/api/runs")] = (202, {"job_id": "j-1", "status": "queued", "position": 3, "deduped": False})
    шаги = iter([(200, {"job_id": "j-1", "status": "running", "position": 2, "progress": 0.5, "объяснение": "гоним"}),
                 (200, {"job_id": "j-1", "status": "done", "agent_id": "product-assess-2026", "run": ПРОГОН})])
    плат.ответы[("GET", "/api/runs/jobs/")] = lambda тело, параметры: next(шаги)
    старт = c.post(f"/api/modules/chat/threads/{tid}/run-agent",
                   json={"agent_id": "product-assess-2026", "context": "  ", "no_cache": True,
                         "scope": {"клиент": "  ", "период": "2026-11"}})
    assert старт.status_code == 200
    assert старт.json() == {"ok": True, "done": False, "job_id": "j-1", "status": "queued", "position": 3, "deduped": False}
    путь, тело, параметры = плат.поймано[0]
    assert путь == "/api/runs" and параметры == {"async": "1"}
    assert json.loads(тело) == {"agent_id": "product-assess-2026", "async": True, "context": "посчитай",
                                "no_cache": True, "scope": {"период": "2026-11"}}   # пустой слот = отсутствующий
    ждущий = c.portal.call(состояние.ждущего_взять, "j-1")
    assert (ждущий["thread_id"], ждущий["agent_id"]) == (tid, "product-assess-2026")
    идёт = c.get(f"/api/modules/chat/threads/{tid}/run-job/j-1?agent_id=product-assess-2026")
    assert идёт.json() == {"ok": True, "done": False, "status": "running", "position": 2, "progress": 0.5,
                           "объяснение": "гоним"}
    готово = c.get(f"/api/modules/chat/threads/{tid}/run-job/j-1?agent_id=product-assess-2026")
    assert готово.json()["done"] is True
    сводка = готово.json()["run"]
    assert сводка["run_id"] == "r-77" and сводка["agent_id"] == "product-assess-2026" and сводка["agent_name"] == "Оценщик"
    assert сводка["findings"] == ["нет цен"] and сводка["findings_total"] == 1 and сводка["tokens"] == 15
    assert сводка["model"] == "deepseek" and сводка["cost_rub"] == 0.01 and сводка["summary"] == ["итог один", "итог два"]
    карточка = _сообщения(c, tid)[-1]
    assert карточка["role"] == "assistant" and карточка["content"] == "[агент product-assess-2026] находок: 1"
    assert карточка["meta"]["run_agent"]["run_id"] == "r-77"
    assert c.portal.call(состояние.ждущего_взять, "j-1") is None


def test_прогон_из_чата_без_очереди_и_отказы(c, monkeypatch):
    """Готовый сразу (201 без job_id) — карточка и `done:true`; отказ платформы — 200 с `{ok:false,
    error}` (панель читает `ok`); failed/cancelled — `done:true` без карточки; отмена — конверт."""
    плат = Платформа(monkeypatch, desktop_chat)
    tid = _тред(c)
    _реплика(c, tid, "сразу")
    assert c.post(f"/api/modules/chat/threads/{tid}/run-agent", json={}).json() == {"ok": False, "error": "нужен agent_id"}
    плат.ответы[("POST", "/api/runs")] = (201, ПРОГОН)
    сразу = c.post(f"/api/modules/chat/threads/{tid}/run-agent", json={"agent_id": "a1", "deliver": True})
    assert сразу.json()["ok"] is True and сразу.json()["done"] is True and сразу.json()["run"]["run_id"] == "r-77"
    assert плат.тела("/api/runs")[0] == {"agent_id": "a1", "async": True, "context": "сразу", "deliver": True}
    карточка = _сообщения(c, tid)[-1]
    assert карточка["content"] == "[агент a1] находок: 1" and карточка["meta"]["run_agent"]["run_id"] == "r-77"
    assert _ждущие(c, tid) == []
    плат.ответы[("POST", "/api/runs")] = (422, {"detail": "запуск без виртуального ключа запрещён"})
    отказ = c.post(f"/api/modules/chat/threads/{tid}/run-agent", json={"agent_id": "a1"})
    assert отказ.status_code == 200
    assert отказ.json() == {"ok": False, "error": "запуск без виртуального ключа запрещён", "status": 422}
    c.portal.call(состояние.ждущего_запомнить, "j-fail", tid, "a1")
    плат.ответы[("GET", "/api/runs/jobs/")] = (200, {"status": "failed", "error": "упал", "объяснение": "модель недоступна"})
    провал = c.get(f"/api/modules/chat/threads/{tid}/run-job/j-fail")
    assert провал.json() == {"ok": False, "done": True, "status": "failed", "error": "упал", "объяснение": "модель недоступна"}
    assert c.portal.call(состояние.ждущего_взять, "j-fail") is None and len(_сообщения(c, tid)) == 2   # user + карточка
    плат.ответы[("POST", "/api/runs/jobs/")] = (200, {"status": "cancelled"})
    assert c.post(f"/api/modules/chat/threads/{tid}/run-job/j-9/cancel").json() == {"ok": True, "status": "cancelled"}
    плат.ответы[("POST", "/api/runs/jobs/")] = (403, {"detail": "чужое задание"})
    assert c.post(f"/api/modules/chat/threads/{tid}/run-job/j-9/cancel").json() == {"ok": False, "error": "чужое задание", "status": 403}


def test_догон_готовые_карточки_и_идущие(c, monkeypatch):
    """catchup при открытии чата: готовые — карточкой в тред и сняты, идущие — в `running`,
    чужие треды не трогает, исчезнувшие задания (403/404) снимаются."""
    плат = Платформа(monkeypatch, desktop_chat)
    tid, другой = _тред(c), _тред(c, title="другой")
    for job, тред, агент in (("j-done", tid, "a1"), ("j-run", tid, "a2"), ("j-gone", tid, "a3"), ("j-чужой", другой, "a4")):
        c.portal.call(состояние.ждущего_запомнить, job, тред, агент)
    плат.ответы |= {
        ("GET", "/api/runs/jobs/j-done"): (200, {"status": "done", "run": ПРОГОН}),
        ("GET", "/api/runs/jobs/j-run"): (200, {"status": "running", "position": 1}),
        ("GET", "/api/runs/jobs/j-gone"): (404, {"detail": "нет такого задания"}),
    }
    догон = c.get(f"/api/modules/chat/threads/{tid}/catchup")
    assert догон.json() == {"ok": True, "added": 1, "running": [{"job_id": "j-run", "agent_id": "a2", "status": "running"}]}
    карточка = _сообщения(c, tid)[-1]
    assert карточка["content"] == "[агент a1] находок: 1" and карточка["meta"]["run_agent"]["agent_id"] == "a1"
    assert _ждущие(c, tid) == ["j-run"] and _ждущие(c, другой) == ["j-чужой"]


# ── чат: отправка и цепочка ролей ──────────────────────────────────────────────────────────────

def test_отправка_без_стрима(c, monkeypatch):
    """Вопрос и ответ — в стор; промпт собран как в приложении (контекст первым, вопрос финальной
    строкой), `/work` вырезан и оставил `work_hint`; отказ LLM — 200 с `{ok:false, error}`."""
    плат = Платформа(monkeypatch, desktop_chat)
    нет = c.post("/api/modules/chat/threads/999999/send", json={"prompt": "?"})
    assert нет.status_code == 200 and нет.json() == {"ok": False, "error": "no_thread"}
    tid = _тред(c)
    плат.ответы[("POST", "/api/chat")] = (200, {"text": "/work сделай\nОтвет готов", "model": "фейк-модель",
                                                "input_tokens": 3, "output_tokens": 2})
    ответ = c.post(f"/api/modules/chat/threads/{tid}/send", json={"prompt": "вопрос", "context": "контекст"})
    т = ответ.json()
    assert т["ok"] is True and т["content"] == "Ответ готов"
    assert т["meta"] == {"model": "фейк-модель", "input_tokens": 3, "output_tokens": 2,
                         "work_hint": {"task": "вопрос", "kind": "work"}}
    сообщения = _сообщения(c, tid)
    assert [(м["role"], м["content"]) for м in сообщения] == [("user", "вопрос"), ("assistant", "Ответ готов")]
    запрос = плат.тела("/api/chat")[0]
    assert запрос["prompt"].startswith("Контекст поручения:\nконтекст") and запрос["prompt"].endswith("Ты: вопрос")
    assert запрос["system"].startswith("Ты — рабочий ИИ-ассистент") and запрос["max_tokens"] == 1500
    assert запрос["profile"] == "standard"
    плат.ответы[("POST", "/api/chat")] = (502, {"detail": "LLM недоступен"})
    отказ = c.post(f"/api/modules/chat/threads/{tid}/send", json={"prompt": "ещё"})
    assert отказ.status_code == 200 and отказ.json() == {"ok": False, "error": "LLM недоступен", "status": 502}


def test_цепочка_ролей_наработки_в_промпт(c, monkeypatch):
    """Мультиагенты: одна user-строка `[агенты: …] задача`, по вызову `/api/chat` на роль с
    наработками предыдущих, итог — одно сообщение с meta.agents; агент каталога — своим system."""
    плат = Платформа(monkeypatch, desktop_chat)
    assert c.post("/api/modules/chat/threads/999999/agents", json={"task": "x"}).json() == {"ok": False, "error": "no_thread"}
    tid = _тред(c)
    реплики = iter([(200, {"text": "факты"}), (200, {"text": "выводы"}), (200, {"text": "итог"})])
    плат.ответы[("POST", "/api/chat")] = lambda тело, параметры: next(реплики)
    ответ = c.post(f"/api/modules/chat/threads/{tid}/agents", json={"task": "разбери"})
    assert ответ.json()["ok"] is True
    assert ответ.json()["content"] == "### Ресёрчер\nфакты\n\n### Аналитик\nвыводы\n\n### Критик\nитог"
    сообщения = _сообщения(c, tid)
    assert сообщения[0]["content"] == "[агенты: Ресёрчер, Аналитик, Критик] разбери"
    assert сообщения[1]["meta"] == {"agents": "Ресёрчер, Аналитик, Критик"}
    промпты = плат.тела("/api/chat")
    assert промпты[0] == {"prompt": "Задача: разбери\n\n", "system": "Ты — Ресёрчер. " + desktop_cabinet.РОЛИ_АГЕНТОВ["researcher"][1],
                          "max_tokens": 1200}
    assert промпты[1]["prompt"] == "Задача: разбери\n\nНаработки предыдущих ролей:\n\n[Ресёрчер]: факты\n"
    # агент каталога — своим system из паспорта; неизвестный агент не попадает в цепочку
    tid2 = _тред(c, title="каталог")
    плат.ответы[("GET", "/api/agents/")] = (200, {"name": "Оценщик", "description": "Оценивает продукты", "skills": ""})
    плат.ответы[("POST", "/api/chat")] = (200, {"text": "оценка"})
    ответ = c.post(f"/api/modules/chat/threads/{tid2}/agents", json={"task": "оцени", "agent_ids": ["product-assess-2026"]})
    assert ответ.json()["content"] == "### Оценщик\nоценка"
    assert плат.тела("/api/chat")[-1]["system"] == "Ты — Оценщик.\n\nОценивает продукты"
    плат.ответы[("POST", "/api/chat")] = (502, {"detail": "LLM недоступен"})
    отказ = c.post(f"/api/modules/chat/threads/{tid2}/agents", json={"task": "снова", "roles": ["critic"]})
    assert отказ.status_code == 200 and отказ.json() == {"ok": False, "error": "LLM недоступен", "status": 502}


# ── отчёты и сборка агента ─────────────────────────────────────────────────────────────────────

def test_pdf_отчёт_под_одноразовой_ссылкой(c, monkeypatch):
    """UI разбирает JSON, байты из POST ему не достать: PDF собирается сразу и ждёт под токеном —
    ссылка срабатывает один раз, только для получившего, и сгорает через 10 минут."""
    плат = Платформа(monkeypatch, desktop_agents, "_внутрь")
    pdf = "%PDF-1.4 сторож".encode("utf-8")
    плат.ответы[("GET", "/api/runs/r-1/report")] = Response(pdf, status_code=200, media_type="application/pdf")
    старт = c.post("/api/modules/runs/report/r-1", json={"template": "digest"})
    assert старт.status_code == 200 and старт.json()["ok"] is True
    т = старт.json()
    assert т["имя"] == "abop_r-1.pdf" and т["bytes"] == len(pdf) and т["url"].startswith("/api/modules/report-file/")
    assert плат.поймано[0][2] == {"format": "pdf", "template": "digest"}
    файл = c.get(т["url"])
    assert файл.status_code == 200 and файл.content.startswith(b"%PDF")
    assert файл.headers["content-type"].startswith("application/pdf")
    assert файл.headers["content-disposition"] == 'attachment; filename="abop_r-1.pdf"'
    assert c.get(т["url"]).status_code == 404                                  # одноразовая
    alias = c.post("/api/modules/agents/report/r-1?template=digest", json={})
    assert alias.json()["ok"] is True and alias.json()["bytes"] > 0
    чужой = desktop_agents._PDF_ПУТЬ + c.portal.call(состояние.pdf_положить, "кто-то другой", "чужой.pdf", b"%PDF")
    assert c.get(чужой).status_code == 404                                  # не получившему — нет, и ссылка не сжглась
    assert "соберите отчёт заново" in c.get(чужой).json()["detail"]
    assert c.portal.call(состояние.pdf_забрать, чужой.rsplit("/", 1)[1], "кто-то другой") == (b"%PDF", "чужой.pdf")
    monkeypatch.setattr(состояние, "PDF_TTL", -1.0)                         # ссылка старше срока
    устаревшая = desktop_agents._PDF_ПУТЬ + c.portal.call(состояние.pdf_положить, "dev", "старый.pdf", b"%PDF")
    assert c.get(устаревшая).status_code == 404


def test_отчёты_отказ_платформы_тем_же_статусом(c, monkeypatch):
    плат = Платформа(monkeypatch, desktop_agents, "_внутрь")
    плат.ответы[("GET", "/api/runs/r-404/report")] = Response(b'{"detail": "no such run"}', status_code=404,
                                                              media_type="application/json")
    pdf = c.post("/api/modules/runs/report/r-404", json={})
    assert pdf.status_code == 404 and pdf.json() == {"ok": False, "error": "no such run", "status": 404}
    плат.ответы[("GET", "/api/runs/r-2/report")] = Response("<html>отчёт</html>", status_code=200, media_type="text/html")
    html = c.get("/api/modules/runs/report-html/r-2?template=digest")
    assert html.status_code == 200 and html.json() == {"html": "<html>отчёт</html>"}
    assert плат.поймано[-1][2] == {"template": "digest", "format": "html"}


def test_сборка_агента_конвертом_сайдкара(c, monkeypatch):
    плат = Платформа(monkeypatch, desktop_agents)
    плат.ответы[("POST", "/api/agents/author")] = (201, {"id": "authored-1", "name": "Собран"})
    ответ = c.post("/api/modules/agents/author",
                   json={"family": "product", "skills": ["a"], "name": "Собран", "profile": "x", "лишнее": 1})
    assert ответ.status_code == 200 and ответ.json() == {"ok": True, "agent": {"id": "authored-1", "name": "Собран"}}
    assert плат.тела("/api/agents/author")[0] == {"family": "product", "skills": ["a"], "name": "Собран"}
    плат.ответы[("POST", "/api/agents/author")] = (403, {"detail": "нужен уровень manager"})
    отказ = c.post("/api/modules/agents/author", json={"family": "product", "skills": ["a"]})
    assert отказ.status_code == 403 and отказ.json() == {"ok": False, "error": "нужен уровень manager", "status": 403}


# ── кабинет, соединители, пометка ok ───────────────────────────────────────────────────────────

def test_источники_кабинета_чтение_не_настройка(c):
    ответ = c.get("/api/modules/cabinet/sources")
    assert ответ.status_code == 200
    т = ответ.json()
    assert т["connectors"] == [{"id": "abop-data", "title": "ABOP Data Plane (коннекторы + рецепты)", "status": "ready"}]
    assert "веб-платформе" in т["локально"] and т["rbac"]["status"] == "enforced"


def test_соединители_полями_сайдкара(c, monkeypatch):
    плат = Платформа(monkeypatch, desktop_cabinet)
    плат.ответы[("GET", "/api/data/connectors")] = (200, {"connectors": [
        {"id": "1c", "title": "1С", "system": {"kind": "erp", "egress": "inner"}, "allowed": False, "access_reason": "роль"},
        {"id": "edge", "adapter": "http://edge", "allowed": True}]})
    плат.ответы[("GET", "/api/data/recipes")] = (200, {"recipes": [{"name": "продажи", "title": "Продажи", "entity": "sale", "note": "по дням"}]})
    т = c.get("/api/modules/connectors/list").json()
    assert т["connectors"] == [
        {"id": "1c", "title": "1С", "kind": "abop", "note": "erp · inner", "status": "blocked", "allowed": False, "access_reason": "роль"},
        {"id": "edge", "title": "edge", "kind": "abop", "note": "http://edge", "status": "ready", "allowed": True, "access_reason": None}]
    assert т["recipes"] == [{"id": "продажи", "title": "Продажи", "entity": "sale", "note": "по дням", "status": "ready"}]
    assert т["local"] == [] and т["abop_error"] is None
    плат.ответы[("GET", "/api/data/connectors")] = (500, {"detail": "Data Plane недоступен"})
    т = c.get("/api/modules/connectors/list").json()
    assert т["abop_error"] == "Data Plane недоступен" and т["connectors"] == []


def test_пометка_ok_только_где_её_ждут(c, monkeypatch):
    """Сайдкар оборачивал в `ok` реестры clients/findings/kb; `findings/list` — исключение: он
    отдаёт список без конверта, и панель читает его как есть."""
    плат = Платформа(monkeypatch, desktop_compat, "_внутрь")
    плат.ответы[("GET", "/api/findings")] = Response(b'[{"id": "f1"}]', status_code=200, media_type="application/json")
    плат.ответы[("GET", "/api/data/canon")] = Response(b'{"canon": []}', status_code=200, media_type="application/json")
    плат.ответы[("GET", "/api/clients")] = Response(b'{"clients": []}', status_code=200, media_type="application/json")
    плат.ответы[("GET", "/api/runs/r-9")] = Response(b'{"run": {"id": "r-9"}}', status_code=200, media_type="application/json")
    assert c.get("/api/modules/findings/list").json() == [{"id": "f1"}]
    assert c.get("/api/modules/findings/canon").json() == {"ok": True, "canon": []}
    assert c.get("/api/modules/clients/registry").json() == {"ok": True, "clients": []}
    assert c.get("/api/modules/runs/item/r-9").json() == {"run": {"id": "r-9"}}     # карта без пометки — как есть

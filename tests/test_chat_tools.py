# -*- coding: utf-8 -*-
"""Инструмент в чате (server/chat_tools.py): каталог с контрактами, тела навыков в промпте, цикл
вызовов в /api/chat/stream и его передача веб-релеем.

Механизм «без пересборок» (слово владельца 19.12): платформа владеет каталогом и контрактом,
клиенты только отдают выбор человека. Здесь то, что держит контракт обеих поверхностей: карточка
тула несёт форму/иконку/флаг чата; в разговор попадают только чтение и расчёты и только то, что
человек подключил; события tool_start/tool_done идут до первого токена; наблюдение — данные в
user-ходе, а правила инструмента — в system только на шаге решения; веб-релей пишет журнал в meta.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

os.environ["ABOP_DEV_AUTH"] = "1"

from server import chat_tools  # noqa: E402
from server import skill_tools
from server.web_api import app  # noqa: E402   # сначала приложение: оно готовит sys.path для cli
from server.routes import chat as чат  # noqa: E402

КОРЕНЬ = Path(__file__).resolve().parents[1]
_СОБЫТИЯ = lambda текст: [json.loads(л[5:]) for л in текст.splitlines() if л.startswith("data:")]  # noqa: E731


def _подмена_llm(monkeypatch, решения, ответ="Ответ по данным."):
    """Решения модели по шагам (текст шага), стрим ответа — фикс дельты; ловим сообщения обоих."""
    лов = {"шаги": [], "стрим": []}
    n = {"i": 0}

    async def фейк_chat(**kw):
        лов["шаги"].append(kw["messages"])
        текст = решения[min(n["i"], len(решения) - 1)]
        n["i"] += 1
        return {"text": текст, "model": "фейк", "input_tokens": 5, "output_tokens": 3}

    async def фейк_stream(**kw):
        лов["стрим"].append(kw["messages"])
        yield {"delta": ответ}
        yield {"done": True, "model": "фейк", "finish_reason": "stop", "input_tokens": 7, "output_tokens": 2}

    monkeypatch.setattr(чат.clients, "chat", фейк_chat)
    monkeypatch.setattr(чат.clients, "chat_stream", фейк_stream)
    return лов


# ── каталог ─────────────────────────────────────────────────────────────────────────────────────

def test_каталог_с_контрактом():
    """/api/tools — каждая карточка несёт контракт: источник, иконка, форму, флаг чата, артефакты."""
    with TestClient(app) as c:
        инструменты = c.get("/api/tools").json()["tools"]
    поля = {"id", "название", "описание", "контракт", "источник", "иконка", "args_schema", "чат", "артефакты"}
    assert all(поля <= set(т) for т in инструменты)
    assert all("sid" not in т and "промпт" not in т for т in инструменты), "внутреннее не утекает"


def test_чат_каталог_только_чтение():
    """?чат=1 — тулы отдела + ядро без действий и песочницы; схема ядра — из примера в описании."""
    with TestClient(app) as c:
        инструменты = c.get("/api/tools", params={"чат": "1"}).json()["tools"]
    ids = {т["id"] for т in инструменты}
    ядро = {т["id"] for т in инструменты if т["источник"] == "ядро"}
    assert {"calc", "dates", "convert", "validate", "text", "data_query"} <= ядро
    запрет = {"email_send", "bus_publish", "redmine_create_issue", "bookstack_publish",
              "sandbox_python", "sandbox_open", "worktree_edit", "run_tool", "search_tools"}
    assert not ids & запрет
    assert all(т["чат"] for т in инструменты)
    расчёт = next(т for т in инструменты if т["id"] == "calc")
    assert расчёт["иконка"] == "ml"
    assert расчёт["args_schema"]["выражение"] == {"тип": "text", "название": "выражение", "пример": "vat(1200)"}
    assert расчёт["args_schema"]["прописью"] == {"тип": "choice", "название": "прописью", "варианты": [True, False]}
    assert расчёт["args_schema"]["округлить"]["тип"] == "number" and расчёт["args_schema"]["переменные"]["тип"] == "json"


def test_каталог_тир1_без_дублей_в_чате():
    """Тир 1 в человеческом каталоге (шторка «Инструменты») и ровно один раз — в каталоге чата."""
    кат = [т["id"] for т in chat_tools.каталог("audit")]
    assert {"calc", "dates", "convert", "validate", "text"} <= set(кат) and len(кат) == len(set(кат))
    чат = [т["id"] for т in chat_tools.чат_каталог("audit")]
    assert чат.count("calc") == 1 and чат.count("data_query") == 1


def test_человеческие_названия_и_описания_всех_инструментов():
    """Слово владельца 19.12: в меню «Инструменты» у КАЖДОГО инструмента — человеческое название
    и однострочное описание, как у первых тулов отдела; технический текст «— args:» человеку не
    показывается (он остаётся в промпте/контракте), а запись реестра без описания не пустует."""
    for name in skill_tools.DESCRIPTIONS:
        к = chat_tools.карточка_ядра(name)
        assert к["название"] != name, f"ядро {name}: в шторке сырой id"
        assert к["описание"] and "args:" not in к["описание"] and "— args" not in к["описание"], f"ядро {name}: техтекст человеку"
        assert к["промпт"] == skill_tools.DESCRIPTIONS[name] and к["контракт"], f"ядро {name}: модель осталась без техтекста"
    with TestClient(app) as c:
        инструменты = c.get("/api/tools", params={"чат": "1"}).json()["tools"]
    for т in инструменты:
        if т["источник"] == "ядро":
            assert т["название"] and т["название"] != т["id"], f"{т['id']}: сырой id вместо названия"
        assert т["описание"] and "args:" not in т["описание"], f"{т['id']}: нет нормального описания"
    # запись реестра без «описание»/«название» получает запасные из каталога (сид), а не пустоту
    к = chat_tools.карточка_тула({"id": "расчёт-python"})
    assert к["название"] == "Расчёт Python (наука)" and к["описание"] == "расчёт кодом на Python: scipy, duckdb, or-tools"


def test_форма_записи_выигрывает_у_каталогной():
    """Рукописный тул несёт args_schema в записи (словарь или список форм); без своей — форма каталога
    (переехала из panel.js); у неизвестного — пустая (клиент даст запасное JSON-поле)."""
    rec = {"id": "веб-запрос", "название": "Веб-запрос", "описание": "о", "контракт": "к",
           "args_schema": [{"k": "url", "label": "Адрес", "type": "text", "ph": "https://x", "req": True}]}
    к = chat_tools.карточка_тула(rec)
    assert (к["иконка"], к["источник"], к["чат"], к["артефакты"]) == ("search", "реестр", True, [])
    assert к["args_schema"] == {"url": {"тип": "text", "название": "Адрес", "пример": "https://x", "обязательно": True}}
    assert "метод" in chat_tools.карточка_тула({"id": "веб-запрос"})["args_schema"]
    тихий = chat_tools.карточка_тула({"id": "рукописный", "чат": False, "артефакты": ["csv", ""]})
    assert тихий["args_schema"] == {} and тихий["чат"] is False and тихий["артефакты"] == ["csv"] and тихий["иконка"] == ""


def test_разрешить_только_подключённое_и_своё(monkeypatch):
    """Выбор человека → исполнится только то, что есть у отдела и что можно в разговор: чужой тул
    не существует, действие ядра не предлагается, повтор не удваивается; навык открывает своё ядро."""
    from server import department_tools
    записи = [{"id": "тул-x", "отдел": "общий", "название": "X", "описание": "о"},
              {"id": "чужой", "отдел": "маркетинг", "название": "Ч"},
              {"id": "тихий", "отдел": "общий", "название": "Т", "чат": False}]
    monkeypatch.setattr(department_tools, "записи", lambda: записи)
    u = {"sub": "u1", "name": "Тест", "department": "продукт"}
    тулы = asyncio.run(chat_tools.разрешить(u, ["тул-x", "чужой", "тихий", "email_send", "calc", "calc", "нет-такого"], []))
    assert [т["id"] for т in тулы] == ["тул-x", "calc"]
    assert [т["sid"] for т in тулы] == ["чат", "чат"]
    с_навыком = asyncio.run(chat_tools.разрешить(u, ["web_search", "sandbox_python"], ["researcher"]))
    assert [т["id"] for т in с_навыком] == ["web_search"] and с_навыком[0]["sid"] == "researcher"
    assert [т["id"] for т in asyncio.run(chat_tools.разрешить(u, ["web_search"], []))] == [], "без навыка источников нет"


@pytest.mark.parametrize("текст,исход", [
    ('{"value": 42}', "ok"),
    ("dry_run: «email_send» подготовлено, не выполнено", "dry_run"),
    ('{"guardrail": "заблокировано", "почему": "x"}', "blocked"),
    ("инструмент «x» не разрешён навыку чат; доступны: —", "denied"),
    ("ошибка инструмента calc: деление на ноль", "error"),
    ('{"error": "нет копии"}', "error"),
])
def test_исход_по_тексту_наблюдения(текст, исход):
    assert chat_tools._исход(текст) == исход


def test_артефакты_из_наблюдения():
    наблюдение = json.dumps({"ok": True, "артефакты": [{"id": "a1", "имя": "x.csv"}, "мимо"]}, ensure_ascii=False)
    assert chat_tools._артефакты(наблюдение) == [{"id": "a1", "имя": "x.csv"}]
    assert chat_tools._артефакты("не json") == [] and chat_tools._артефакты("[1, 2]") == []


# ── цикл в /api/chat/stream ────────────────────────────────────────────────────────────────────

def test_цикл_инструмента_до_стрима(monkeypatch):
    """Подключённый calc: шаг решения → tool_start/tool_done → ответ стримится с наблюдением.
    Правила инструмента — в system только шага решения; наблюдение — данные в user-ходе ответа."""
    лов = _подмена_llm(monkeypatch, ['{"tool":"calc","args":{"выражение":"2*21"}}', '{"final":true}'])
    with TestClient(app) as c:
        ответ = c.post("/api/chat/stream", json={"prompt": "сколько будет 2*21?", "tools": ["calc"]})
    assert ответ.status_code == 200, ответ.text
    события = _СОБЫТИЯ(ответ.text)
    assert list(события[0]) == ["tool_start"] and list(события[1]) == ["tool_done"], "события — до первого токена"
    старт, готово = события[0]["tool_start"], события[1]["tool_done"]
    assert старт == {"n": 1, "tool": "calc", "название": "Калькулятор", "args": {"выражение": "2*21"}}
    assert готово["исход"] == "ok" and "42" in готово["результат"] and готово["артефакты"] == []
    assert готово["название"] == "Калькулятор" and готово["иконка"] == "ml", "итог несёт лицо тулa: история рисует его без каталога"
    assert события[-2] == {"delta": "Ответ по данным."} and события[-1]["done"] is True
    шаг = лов["шаги"][0]
    assert шаг[0]["content"].startswith(чат.CHAT_GUARD[:40]) and "ИНСТРУМЕНТЫ, ПОДКЛЮЧЁННЫЕ ЧЕЛОВЕКОМ" in шаг[0]["content"]
    assert шаг[-1]["content"].startswith("сколько будет 2*21?") and шаг[-1]["content"].endswith(chat_tools._РЕШЕНИЕ)
    стрим = лов["стрим"][0]
    assert "ИНСТРУМЕНТЫ, ПОДКЛЮЧЁННЫЕ" not in стрим[0]["content"], "в ответе правил инструмента нет — только журнал"
    assert стрим[-2] == {"role": "assistant", "content": '{"tool": "calc", "args": {"выражение": "2*21"}}'}
    финал = стрим[-1]
    assert финал["role"] == "user" and "РЕЗУЛЬТАТ ИНСТРУМЕНТА «calc»" in финал["content"] and "42" in финал["content"]
    assert "Теперь ответь человеку текстом" in финал["content"]


def test_авто_каталог_без_выдачи_прав(monkeypatch):
    from server.routes import skills
    assert len(chat_tools.ОБЩИЕ) == 18
    assert {t['id'] for t in chat_tools.авто_каталог({}, [])} == set(chat_tools.ОБЩИЕ)
    monkeypatch.setattr(skills, '_skill_visible', lambda *_: False)
    assert 'web_search' not in {t['id'] for t in chat_tools.авто_каталог({}, ['researcher'])}
    monkeypatch.setattr(skills, '_skill_visible', lambda *_: True)
    assert 'web_search' in {t['id'] for t in chat_tools.авто_каталог({}, ['researcher'])}


def test_авто_без_чипа_и_без_истории(monkeypatch):
    лог = _подмена_llm(monkeypatch, ['{"tool":"calc","args":{"выражение":"2*21"}}', '{"final":true}'])
    with TestClient(app) as c:
        tid = c.post('/api/modules/chat/threads', json={'title': 'авто'}).json()['id']
        ответ = c.post(f'/api/modules/chat/threads/{tid}/send-stream', json={
            'prompt': 'Посчитай 2 на 21', 'auto_tools': True, 'context': 'скрытая деталь'})
    assert _СОБЫТИЯ(ответ.text)[1]['tool_done']['исход'] == 'ok'
    assert 'скрытая деталь' not in str(лог['шаги']) and 'скрытая деталь' in str(лог['стрим'])
    assert '42' in str(лог['стрим'])


def test_обязательные_источники(monkeypatch):
    from server.routes import skills
    monkeypatch.setattr(skills, '_skill_visible', lambda *_: True)
    лог = _подмена_llm(monkeypatch, ['{"final":true}'])
    with TestClient(app) as c:
        ответ = c.post('/api/chat/stream', json={'skills': ['competitive-analysis'], 'auto_tools': True,
                                                'prompt': 'Сравни конкурентов'})
    assert 'missing_tools' in ответ.text and not лог['стрим']
    assert chat_tools.исход_вызова('web_search', 'web_search «test»: 0 результатов') == 'error'
    assert chat_tools.исход_вызова('web_reader', 'web_reader url: страница пустая') == 'error'


def test_qr_в_событии_но_не_в_контексте_модели(monkeypatch):
    лог = _подмена_llm(monkeypatch, ['{"tool":"qr","args":{"текст":"пример"}}', '{"final":true}'])
    with TestClient(app) as c:
        ответ = c.post('/api/chat/stream', json={'prompt': 'QR для примера', 'tools': ['qr']})
    итог = _СОБЫТИЯ(ответ.text)[1]['tool_done']
    assert итог['png_base64'].startswith('iVBOR') and итог['результат'] == 'QR-код создан'
    assert 'iVBOR' not in str(лог['стрим'])


def test_не_подключённый_инструмент_не_исполняется(monkeypatch):
    """Модель назвала то, чего человек не подключал (действие!) — не исполняем: отказ наблюдением
    в следующий шаг, лимит шагов держится, промпт ответа не меняется."""
    решения = ['{"tool":"email_send","args":{"run":true}}', '{"tool":"email_send","args":{}}', '{"final":true}']
    лов = _подмена_llm(monkeypatch, решения)
    with TestClient(app) as c:
        ответ = c.post("/api/chat/stream", json={"prompt": "отправь письмо", "tools": ["calc"]})
    события = _СОБЫТИЯ(ответ.text)
    assert not any("tool_start" in с for с in события)
    assert len(лов["шаги"]) == 3 and "к вопросу не подключён" in лов["шаги"][1][-1]["content"]
    assert len(лов["стрим"][0]) == 2, "вызова не было — промпт ответа не меняется"


def test_решение_final_без_вызова(monkeypatch):
    лов = _подмена_llm(monkeypatch, ['{"final":true}'])
    with TestClient(app) as c:
        ответ = c.post("/api/chat/stream", json={"prompt": "привет", "tools": ["calc"]})
    assert [next(iter(с)) for с in _СОБЫТИЯ(ответ.text)] == ["delta", "done"]
    assert len(лов["шаги"]) == 1 and len(лов["стрим"][0]) == 2, "без вызова промпт ответа не меняется"


def test_без_чипов_как_раньше(monkeypatch):
    лов = _подмена_llm(monkeypatch, ['{"final":true}'])
    with TestClient(app) as c:
        ответ = c.post("/api/chat/stream", json={"prompt": "привет"})
    assert "tool_" not in ответ.text and лов["шаги"] == [], "без чипов шага решения нет — лишнего вызова LLM нет"


def test_тело_навыка_в_промпте(monkeypatch):
    """Чип навыка → тело SKILL.md в system (без frontmatter); неизвестный навык тела не даёт."""
    лов = _подмена_llm(monkeypatch, ['{"final":true}'])
    with TestClient(app) as c:
        c.post("/api/chat/stream", json={"prompt": "исследуй рынок", "skills": ["researcher"]})
        c.post("/api/chat/stream", json={"prompt": "х", "skills": ["нет-такого-навыка"]})
    system = лов["стрим"][0][1]["content"]   # рамка чата — первым system, методики — вторым
    assert "МЕТОДИКИ НАВЫКОВ" in system and "Навык «researcher»" in system
    assert "# Desk-исследование (Researcher)" in system and "families: [analytics" not in system, "frontmatter не едет"
    assert len(лов["стрим"][1]) == 2, "неизвестный навык — без второго system"


# ── веб-релей ──────────────────────────────────────────────────────────────────────────────────

def test_веб_релей_отдаёт_события_и_пишет_журнал(monkeypatch):
    """send-stream в вебе: чипы уходят платформе, tool_start/tool_done — как есть, журнал — в meta ответа."""
    _подмена_llm(monkeypatch, ['{"tool":"calc","args":{"выражение":"2*21"}}', '{"final":true}'], ответ="Сорок два.")
    with TestClient(app) as c:
        tid = c.post("/api/modules/chat/threads", json={"title": "сторож инструмента", "skills": []}).json()["id"]
        ответ = c.post(f"/api/modules/chat/threads/{tid}/send-stream", json={"prompt": "посчитай", "tools": ["calc"]})
        assert '"tool_start"' in ответ.text and '"исход": "ok"' in ответ.text and '"delta": "Сорок два."' in ответ.text
        мета = c.get(f"/api/modules/chat/threads/{tid}/messages").json()["messages"][-1]["meta"]
    assert [з["tool"] for з in мета["tools"]] == ["calc"] and мета["model"] == "фейк"


def test_веб_каталог_возможности_запуск():
    """Веб держит контракт сайдкара: каталог с параметрами, возможности релея, запуск тула путём."""
    with TestClient(app) as c:
        воз = c.get("/api/modules/chat/capabilities")
        assert воз.status_code == 200 and воз.json() == {"tools": True, "skills": True}
        каталог = c.get("/api/modules/chat/abop-tools", params={"чат": "1"})
        assert каталог.status_code == 200 and any(т["источник"] == "ядро" for т in каталог.json()["tools"]), "параметры доходят"
        запуск = c.post("/api/modules/chat/abop-tools/run", json={"тул": "нет-такого", "вход": {}})
        assert запуск.status_code == 404 and "не найден" in запуск.text
        assert c.post("/api/modules/chat/abop-tools/run", json={"вход": {}}).status_code == 422


# ── навык по слову вызова (grill-me; слово владельца 20.12 «навык грилл-ме не приходит в чат викториной») ──

АДМИН = {"sub": "u1", "name": "админ", "roles": ["admin"], "level": "admin", "department": "*"}
ЧУЖОЙ = {"sub": "u2", "name": "бухгалтер", "roles": ["analyst"], "level": "analyst", "department": "finance"}
СЛОВА = ["grill me", "grill-me", "прожар", "допроси", "стресс-тест заявки"]


def test_слова_вызова_из_frontmatter(monkeypatch):
    """`chat_triggers:` читается и из [скобок через запятую], и из YAML-списка строками; без поля — пусто."""
    from cli import ape
    chat_tools.слова_вызова.cache_clear()
    assert chat_tools.слова_вызова("grill-me") == tuple(СЛОВА)
    assert chat_tools.слова_вызова("researcher") == (), "навык без поля слова не объявляет"
    monkeypatch.setattr(ape, "load_skill_body", lambda sid: (
        "---\nname: x\nchat_triggers:\n  - прожарь меня\n  - 'grill'\n---\n# тело\n"
        if sid == "x" else ("---\nname: y\nother: 1\n---\n# тело\n" if sid == "y" else "# без frontmatter\n")))
    chat_tools.слова_вызова.cache_clear()
    assert chat_tools.слова_вызова("x") == ("прожарь меня", "grill")
    assert chat_tools.слова_вызова("y") == () and chat_tools.слова_вызова("z") == ()
    chat_tools.слова_вызова.cache_clear()


def test_навыки_по_слову_только_видимые():
    """Слово вызова подключает навык лишь тому, кто его видит (ABAC семей — как /api/skills):
    чужой навык в промпт не попадает; без слова — как раньше."""
    найти = lambda u, текст: asyncio.run(chat_tools.навыки_по_слову(u, текст))  # noqa: E731
    assert найти(АДМИН, "Прожарь меня по этой заявке") == ["grill-me"]
    assert найти(АДМИН, "сделаем grill me?") == ["grill-me"]
    assert найти(АДМИН, "оцени идею") == [] and найти(АДМИН, "  ") == []
    assert найти(ЧУЖОЙ, "прожарь меня") == [], "навык чужой семьи — не подключается"


def test_стрим_подхватывает_навык_по_слову(monkeypatch):
    """«прожарь меня» без чипа навыка: методика grill-me едет в system сама — иначе вопрос уходил в общий
    ответ модели, и викторина не приходила никогда."""
    лов = _подмена_llm(monkeypatch, ['{"final":true}'])
    with TestClient(app) as c:
        ответ = c.post("/api/chat/stream", json={"prompt": "прожарь меня"})
        assert ответ.status_code == 200
        system = лов["стрим"][0][1]["content"]
        assert "Навык «grill-me»" in system and "Вопрос N из M" in system, "методика допроса викториной"
        c.post("/api/chat/stream", json={"prompt": "оцени идею"})
    assert "grill-me" not in лов["стрим"][1][1]["content"], "без слова навык не навязывается"


def test_веб_отправка_держит_слово_в_нити(monkeypatch):
    """Веб-релей: слово вызывает навык не только в этом ответе — он остаётся в составе нити (ответы
    «Б)» слова не несут, а допрос — разговор на много ходов)."""
    пойманные = []

    async def фейк_llm(**kw):
        пойманные.append(kw)
        yield {"delta": "Вопрос 1 из 7 · Режим"}
        yield {"done": True, "model": "фейк", "input_tokens": 1, "output_tokens": 1}

    monkeypatch.setattr(чат.clients, "chat_stream", фейк_llm)
    with TestClient(app) as c:
        tid = c.post("/api/modules/chat/threads", json={"title": "допрос", "skills": []}).json()["id"]
        ответ = c.post(f"/api/modules/chat/threads/{tid}/send-stream", json={"prompt": "прожарь меня"})
        assert ответ.status_code == 200 and "Вопрос 1 из 7" in ответ.text
        нить = next(т for т in c.get("/api/chat/threads").json()["threads"] if т["id"] == tid)
        assert нить["skills"] == ["grill-me"], "слово оставляет навык в нити"
        c.post(f"/api/modules/chat/threads/{tid}/send-stream", json={"prompt": "Б)"})
    assert "Навык «grill-me»" in пойманные[0]["messages"][1]["content"]
    assert "Навык «grill-me»" in пойманные[1]["messages"][1]["content"], "ответ буквой — методика при нём"


def test_слова_вызова_в_каталогах():
    """Клиент берёт слова из каталогов: веб-чипы (`triggers`) и платформа (`chat_triggers`)."""
    with TestClient(app) as c:
        веб = {s["id"]: s for s in c.get("/api/modules/chat/skills").json()}
        плат = {s["id"]: s for s in c.get("/api/skills", params={"all": "1"}).json()["skills"]}
    assert веб["grill-me"]["triggers"] == СЛОВА and плат["grill-me"]["chat_triggers"] == СЛОВА
    assert веб["researcher"]["triggers"] == [] and плат["researcher"]["chat_triggers"] == []

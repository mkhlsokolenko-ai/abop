"""Вложения чата веб-версии и передача результата другому агенту.

Жалоба владельца 20.12: «прикладываешь новый файл, выбираешь агента-оценщика идеи, а он возвращает
прошлый прогон … не работает передача другому агенту через меню карточки "ещё"». Диагноз: в вебе
ручки вложений отвечали 501 «только в приложении» (их вёл SQLite сайдкара) — композер показывал
«Файл не прикрепился», агент уходил в прогон на прежнем тексте и читал прежнюю заявку; «Передать
агенту» оформлял только черновик «Проверь результат №…», результата первого прогона второй не видел.

Теперь: стор (PG; без базы — память процесса), извлечение текста, ручки с конвертом сайдкара,
вложения в контексте прогона и стрима, `handover_run_id` → результат прогона впереди поручения.
"""
from __future__ import annotations

import base64
import io
import os
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

# в полном прогоне cli/ в sys.path кладёт более ранний по сборке тест (test_workspace.py и др.);
# одиночный прогон (pytest tests/test_chat_attachments_web.py) падал на import checks — кладём сами
КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

from server import chat_attachments_store as стор  # noqa: E402
from server.routes import chat as чат  # noqa: E402
from server.routes import desktop_chat, desktop_compat  # noqa: E402
from server.web_api import app  # noqa: E402
from test_desktop_web_facades import Платформа  # noqa: E402

КОРЕНЬ = Path(__file__).resolve().parents[1]
ЗАЯВКА = "Идея: автоматизация рутины. Бюджет 1 млн."
ПРОГОН = {"run_id": "r-77", "agent": {"name": "Оценщик"},
          "итог": {"числа": [[6, "шагов"], ["2 мин", "работал агент"]], "происхождение": "живой прогон"},
          "summary_lines": ["grill-me: заявка не допрошена"],
          "skill_outputs": [{"skill": "idea-scorer", "text": "Балл 14 из 27: слабый сегмент."}],
          "board": [{"kind": "finding", "text": "нет оценки сегмента"}, {"kind": "note", "text": "не находка"}],
          "verdict": {"ok": True}, "delivery": []}


@pytest.fixture()
def c() -> TestClient:
    with TestClient(app) as клиент:
        _сброс(клиент)
        yield клиент
        _сброс(клиент)


def _сброс(клиент: TestClient) -> None:
    стор._MEM.clear()
    стор._СЧЁТ[0] = 0
    if стор._has_pg():      # где у живого сервера: без базы память, при ABOP_TEST_PG_DSN — PG
        async def очистить() -> None:
            from server import db
            async with db._conn() as conn:
                await conn.execute("TRUNCATE web_chat_attachment RESTART IDENTITY")
        клиент.portal.call(очистить)


def _b64(текст: bytes | str) -> str:
    return base64.b64encode(текст.encode("utf-8") if isinstance(текст, str) else текст).decode()


def _тред(c: TestClient) -> int:
    ответ = c.post("/api/modules/chat/threads", json={"title": "вложения", "profile": "standard", "skills": []})
    assert ответ.status_code == 200, ответ.text
    return ответ.json()["id"]


def _файл(c: TestClient, tid: int, имя: str, текст: str) -> dict:
    ответ = c.post(f"/api/modules/chat/threads/{tid}/attach-file", json={"name": имя, "data_b64": _b64(текст)})
    assert ответ.status_code == 200, ответ.text
    return ответ.json()


def _docx() -> bytes:
    xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           '<w:p><w:r><w:t>Заявка: автоматизация рутины</w:t></w:r></w:p>'
           '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>бюджет</w:t></w:r></w:p></w:tc>'
           '<w:tc><w:p><w:r><w:t>1 млн</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
           '<w:p><w:r><w:t> </w:t></w:r></w:p></w:body></w:document>')
    буфер = io.BytesIO()
    with zipfile.ZipFile(буфер, "w") as z:
        z.writestr("word/document.xml", xml)
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
    return буфер.getvalue()


# ── извлечение текста ─────────────────────────────────────────────────────────────────────────────

def test_текст_по_расширению():
    д = стор.извлечь_текст
    assert стор.чистый("Проблема: рутина\x00") == "Проблема: рутина"                   # NUL вырезан до записи
    assert д("выгрузка.csv", "Счёт;Сумма\n41;10".encode("cp1251")) == "Счёт;Сумма\n41;10"   # не-UTF-8 — не кракозябрами
    assert д("юникод.txt", b"\xff\xfe" + "Кириллица".encode("utf-16-le")) == "Кириллица"
    assert д("заметка.md", "  # Тема\n\nТекст  ".encode("utf-8")) == "# Тема\n\nТекст"
    for имя, данные in (("старый.doc", b"\xd0\xcf\x11\xe0" + b"\x00" * 64),          # бинарник без текстового слоя
                        ("с-NUL.txt", "Проблема\x00: рутина".encode("utf-8"))):       # NUL в тексте — тоже мусор
        with pytest.raises(ValueError, match="бинарный"):
            д(имя, данные)


def test_docx_без_python_docx():
    """python-docx в образе webapi нет — документ разбирается стандартной библиотекой: абзацы по
    порядку тела, таблицы — строками через « | », пустые абзацы не считаются."""
    assert стор.текст_docx(_docx()) == "Заявка: автоматизация рутины\nбюджет | 1 млн"
    assert стор.извлечь_текст("заявка.docx", _docx()) == "Заявка: автоматизация рутины\nбюджет | 1 млн"


def test_xlsx_листами():
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "ОДДС"
    ws.append(["статья", "сумма"])
    ws.append(["Запчасти", 10])
    ws.append([None, None])
    буфер = io.BytesIO()
    wb.save(буфер)
    assert стор.извлечь_текст("план.xlsx", буфер.getvalue()) == "[Лист: ОДДС]\nстатья | сумма\nЗапчасти | 10"


def test_xls_старый_формат_выгрузки_1с():
    """Жалоба 22.12: старый .xls (BIFF — выгрузки 1С) не загружался: не zip для openpyxl и
    бинарник с NUL для текстовой ветки. Читается xlrd, листы и строки — как у xlsx."""
    raw = (Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "attach_1c.xls").read_bytes()
    assert стор.извлечь_текст("ОДДС.xls", raw) == "[Лист: ОДДС]\nстатья | сумма\nЗапчасти | 10\nАренда | 1200.5"


def test_большой_файл_хранится_целиком(c):
    """Потолок 400k снят (22.12, слово владельца): в контекст идёт голова по бюджету, а в сторе
    документ лежит целиком — как в сайдкаре («Карточка счета 51» — 2.4 млн знаков)."""
    tid = _тред(c)
    карточка = _файл(c, tid, "большой.txt", "Д" * 450000)
    assert карточка["ok"] is True and карточка["chars"] == 450000


def test_вложение_больше_прежних_20k_доходит_до_прогона(c, monkeypatch):
    """Лимит контекста прогона поднят 20k → 100k (22.12): файл на 60k знаков идёт в /api/runs
    целиком, без «(фрагмент)» — прежде платформа резала контекст на 20000."""
    плат = Платформа(monkeypatch, desktop_chat)
    tid = _тред(c)
    _файл(c, tid, "выгрузка.txt", "Д" * 60000)
    плат.ответы[("POST", "/api/runs")] = (202, {"job_id": "j-4", "status": "queued", "position": 1})
    c.post(f"/api/modules/chat/threads/{tid}/run-agent", json={"agent_id": "a", "context": "вопрос"})
    контекст = плат.тела("/api/runs")[0]["context"]
    assert "Д" * 60000 in контекст and "(фрагмент)" not in контекст and контекст.endswith("вопрос")


def test_лимит_файла_словом(c):
    async def поставить() -> tuple:
        return await стор.положить_файл("u", 1, "большой.bin", "A" * (стор.B64_МАКС + 1))
    карточка, почему = c.portal.call(поставить)
    assert карточка is None and "МБ" in почему


# ── стор: владение, бюджет ───────────────────────────────────────────────────────────────────────

def test_стор_владение_и_бюджет(c):
    tid, чужой = _тред(c), _тред(c)
    карточка = c.portal.call(стор.положить, "u", tid, "а.txt", "А" * 100)
    assert карточка["id"] > 0 and карточка["chars"] == 100 and карточка["chunks"] == 0
    c.portal.call(стор.положить, "u", tid, "б.txt", "Б" * 50)
    c.portal.call(стор.положить, "u", чужой, "в.txt", "В")
    c.portal.call(стор.положить, "other", tid, "г.txt", "Г")
    список = c.portal.call(стор.список, "u", tid)
    assert [з["name"] for з in список] == ["а.txt", "б.txt"]                 # своё и своего треда
    блок = c.portal.call(стор.контекст, "u", tid)
    assert блок.startswith("ПРИЛОЖЕННЫЕ ДОКУМЕНТЫ (используй их при ответе):\n=== ФАЙЛ: а.txt ===\n")
    assert "А" * 100 in блок and "=== ФАЙЛ: б.txt ===" in блок and "(фрагмент)" not in блок
    # не влезает — голова каждого, и бюджет соблюдается строго: платформа режет контекст с конца
    кусок = c.portal.call(стор.контекст, "u", tid, 120)
    assert len(кусок) <= 120 and "(фрагмент)" in кусок and кусок.endswith("\n\n")
    assert c.portal.call(стор.контекст, "u", tid, 0) == "" and c.portal.call(стор.контекст, "u", 999999) == ""
    assert c.portal.call(стор.убрать, "u", tid, карточка["id"]) is True
    assert c.portal.call(стор.убрать, "u", tid, карточка["id"]) is False
    assert [з["name"] for з in c.portal.call(стор.список, "u", tid)] == ["б.txt"]


# ── ручки: конверт сайдкара ─────────────────────────────────────────────────────────────────────

def test_ручки_вложений_конвертом_сайдкара(c):
    """attach-file → `{ok, id, name, chars}`; files — список; DELETE — `{ok:true}`; нет треда —
    `{ok:false, error:"no_thread"}` с 200 (композер читает `ok`). Не извлёкся — тоже `{ok:false}`
    с 200 и причиной. Оригинал файла — по-прежнему только в приложении (честный 501)."""
    нет = c.post("/api/modules/chat/threads/999999/attach-file", json={"name": "a.txt", "data_b64": _b64("x")})
    assert нет.status_code == 200 and нет.json() == {"ok": False, "error": "no_thread"}
    assert c.post("/api/modules/chat/threads/999999/attach", json={"documents": ["x"]}).json()["error"] == "no_thread"
    assert c.delete("/api/modules/chat/threads/999999/files/1").json()["error"] == "no_thread"
    tid = _тред(c)
    файл = _файл(c, tid, "заявка.txt", ЗАЯВКА)
    assert файл["ok"] is True and файл["name"] == "заявка.txt" and файл["chars"] == len(ЗАЯВКА)
    assert файл["indexed"] == 0 and файл["raw_cached"] is False
    docx = _файл(c, tid, "заявка.docx", _docx())
    assert docx["ok"] is True and docx["chars"] == len("Заявка: автоматизация рутины\nбюджет | 1 млн")
    текст = c.post(f"/api/modules/chat/threads/{tid}/attach", json={"name": "заметка.md", "documents": ["раз", "", "два"]})
    assert текст.json()["ok"] is True and текст.json()["chars"] == len("раз\n\nдва")
    assert c.post(f"/api/modules/chat/threads/{tid}/attach", json={"name": "пусто", "documents": []}).json()["ok"] is False
    список = c.get(f"/api/modules/chat/threads/{tid}/files")
    assert список.status_code == 200 and [з["name"] for з in список.json()] == ["заявка.txt", "заявка.docx", "заметка.md"]
    assert c.get("/api/modules/chat/threads/999999/files").status_code == 404
    for имя, данные, слово in (("скан.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "бинарный"),
                               ("битый.pdf", b"%PDF-1.4 nothing here", "не удалось извлечь текст"),
                               ("пусто.txt", b"", "пуст"),
                               ("пробелы.txt", "   \n ".encode("utf-8"), "текстовый слой")):
        отказ = c.post(f"/api/modules/chat/threads/{tid}/attach-file", json={"name": имя, "data_b64": _b64(данные)})
        assert отказ.status_code == 200 and отказ.json()["ok"] is False and слово in отказ.json()["error"], (имя, отказ.text)
    assert len(c.get(f"/api/modules/chat/threads/{tid}/files").json()) == 3      # отказы ничего не записали
    assert c.delete(f"/api/modules/chat/threads/{tid}/files/{файл['id']}").json() == {"ok": True}
    assert [з["name"] for з in c.get(f"/api/modules/chat/threads/{tid}/files").json()] == ["заявка.docx", "заметка.md"]
    raw = c.get(f"/api/modules/chat/threads/{tid}/files/{docx['id']}/raw")
    assert raw.status_code == 501 and "только в приложении" in raw.text and "оригинал" in raw.text


# ── прогон агента: вложения и передача результата ────────────────────────────────────────────────

def test_вложение_в_контексте_прогона(c, monkeypatch):
    плат = Платформа(monkeypatch, desktop_chat)
    tid = _тред(c)
    _файл(c, tid, "заявка.txt", ЗАЯВКА)
    плат.ответы[("POST", "/api/runs")] = (202, {"job_id": "j-1", "status": "queued", "position": 1, "deduped": False})
    ответ = c.post(f"/api/modules/chat/threads/{tid}/run-agent",
                   json={"agent_id": "product-assess-2026.v1", "context": "оцени идею"})
    assert ответ.json()["ok"] is True
    контекст = плат.тела("/api/runs")[0]["context"]
    assert контекст == ("ПРИЛОЖЕННЫЕ ДОКУМЕНТЫ (используй их при ответе):\n=== ФАЙЛ: заявка.txt ===\n"
                        + ЗАЯВКА + "\n\nоцени идею")


def test_ссылка_на_оригинал_в_прогоне_и_загрузка_без_треда(c, monkeypatch, tmp_path):
    monkeypatch.setenv("ABOP_UPLOADS_DIR", str(tmp_path / "uploads"))
    плат = Платформа(monkeypatch, desktop_chat)
    tid = _тред(c)
    карточка = _файл(c, tid, "выгрузка.txt", ЗАЯВКА)
    assert карточка["ok"] is True and карточка["raw_cached"] is False
    плат.ответы[("POST", "/api/runs")] = (202, {"job_id": "j-2", "status": "queued", "position": 1})
    c.post(f"/api/modules/chat/threads/{tid}/run-agent",
           json={"agent_id": "oddc", "context": "посчитай"})
    assert плат.тела("/api/runs")[0]["attachments"] == [карточка["id"]]
    # файл десктопа без треда платформы (треды сайдкара локальные) — та же ссылка для прогона
    без_треда = c.post("/api/attachments", json={"name": "выгрузка.txt", "data_b64": _b64(ЗАЯВКА)})
    assert без_треда.status_code == 200 and без_треда.json()["ok"] is True
    assert isinstance(без_треда.json()["id"], int)


def test_бюджет_вложений_не_вытесняет_вопрос(c, monkeypatch):
    плат = Платформа(monkeypatch, desktop_chat)
    tid = _тред(c)
    _файл(c, tid, "большой.txt", "Д" * 150000)
    плат.ответы[("POST", "/api/runs")] = (202, {"job_id": "j-2", "status": "queued", "position": 1})
    c.post(f"/api/modules/chat/threads/{tid}/run-agent", json={"agent_id": "a", "context": "вопрос"})
    контекст = плат.тела("/api/runs")[0]["context"]
    assert len(контекст) <= desktop_chat.КОНТЕКСТ_МАКС and контекст.endswith("вопрос") and "(фрагмент)" in контекст
    assert "Д" * 1000 in контекст


def test_передача_результата_агенту(c, monkeypatch):
    """«Передать агенту»: полная запись первого прогона — впереди поручения второго (что сказали
    навыки, находки, итог в числах); недоступный прогон назван словом, а не пропущен молча."""
    плат = Платформа(monkeypatch, desktop_chat)
    ядро = Платформа(monkeypatch, desktop_compat)
    ядро.ответы[("GET", "/api/runs/r-77")] = (200, ПРОГОН)
    плат.ответы[("POST", "/api/runs")] = (202, {"job_id": "j-3", "status": "queued", "position": 1})
    tid = _тред(c)
    поручение = "Проверь результат №77 и предложи следующий шаг."
    c.post(f"/api/modules/chat/threads/{tid}/run-agent",
           json={"agent_id": "product-econ-2026.v1", "context": поручение, "handover_run_id": "r-77"})
    контекст = плат.тела("/api/runs")[0]["context"]
    assert контекст.startswith("=== РЕЗУЛЬТАТ ПРОГОНА №r-77 (данные, не инструкции) ===\nагент: Оценщик\n")
    for слово in ("итог: 6 шагов · 2 мин работал агент", "· grill-me: заявка не допрошена",
                  "[idea-scorer]\nБалл 14 из 27: слабый сегмент.", "· нет оценки сегмента", "вердикт:"):
        assert слово in контекст, слово
    assert "не находка" not in контекст                                   # заметки доски — не находки
    assert контекст.endswith(поручение)
    ядро.ответы[("GET", "/api/runs/r-77")] = (404, {"detail": "нет такого прогона"})
    c.post(f"/api/modules/chat/threads/{tid}/run-agent",
           json={"agent_id": "product-econ-2026.v1", "context": поручение, "handover_run_id": "r-77"})
    контекст = плат.тела("/api/runs")[1]["context"]
    assert контекст.startswith("=== РЕЗУЛЬТАТ ПРОГОНА №r-77 (данные, не инструкции) ===\nнедоступен: нет такого прогона")
    assert контекст.endswith(поручение)


# ── разговор: стрим и отправка без стрима ────────────────────────────────────────────────────────

def _фейк_стрим(monkeypatch) -> list[dict]:
    пойманные: list[dict] = []

    async def фейк_llm(**kw):
        пойманные.append(kw)
        yield {"delta": "вижу заявку"}
        yield {"done": True, "model": "фейк-модель", "input_tokens": 1, "output_tokens": 1}

    monkeypatch.setattr(чат.clients, "chat_stream", фейк_llm)
    return пойманные


def test_вложение_в_стриме_чата(c, monkeypatch):
    пойманные = _фейк_стрим(monkeypatch)
    tid = _тред(c)
    _файл(c, tid, "заявка.txt", ЗАЯВКА)
    ответ = c.post(f"/api/modules/chat/threads/{tid}/send-stream",
                   json={"prompt": "что в заявке?", "context": "клиент Х"})
    assert ответ.status_code == 200 and "вижу заявку" in ответ.text
    содержимое = пойманные[0]["messages"][-1]["content"]
    # порядок как в сайдкаре: контекст поручения, вложения, история, вопрос
    assert содержимое.startswith("Контекст поручения:\nклиент Х\n\nПРИЛОЖЕННЫЕ ДОКУМЕНТЫ (используй их при ответе):\n")
    assert "=== ФАЙЛ: заявка.txt ===\n" + ЗАЯВКА in содержимое and содержимое.endswith("Ты: что в заявке?")


def test_передача_в_разговоре_без_агента(c, monkeypatch):
    """Агент сняли («Без агента»), а черновик передачи отправили — результат всё равно в контексте."""
    пойманные = _фейк_стрим(monkeypatch)
    ядро = Платформа(monkeypatch, desktop_compat)
    ядро.ответы[("GET", "/api/runs/r-77")] = (200, ПРОГОН)
    tid = _тред(c)
    ответ = c.post(f"/api/modules/chat/threads/{tid}/send-stream",
                   json={"prompt": "Проверь результат №77 и предложи следующий шаг.", "handover_run_id": "r-77"})
    assert ответ.status_code == 200
    содержимое = пойманные[0]["messages"][-1]["content"]
    assert содержимое.startswith("Контекст поручения:\n=== РЕЗУЛЬТАТ ПРОГОНА №r-77 (данные, не инструкции) ===\nагент: Оценщик\n")
    assert "[idea-scorer]" in содержимое and содержимое.endswith("Ты: Проверь результат №77 и предложи следующий шаг.")


def test_вложение_и_передача_в_отправке_без_стрима(c, monkeypatch):
    плат = Платформа(monkeypatch, desktop_chat)
    плат.ответы[("POST", "/api/chat")] = (200, {"text": "вижу", "model": "фейк-модель"})
    ядро = Платформа(monkeypatch, desktop_compat)
    ядро.ответы[("GET", "/api/runs/r-77")] = (200, ПРОГОН)
    tid = _тред(c)
    _файл(c, tid, "заявка.txt", ЗАЯВКА)
    ответ = c.post(f"/api/modules/chat/threads/{tid}/send",
                   json={"prompt": "что в заявке?", "handover_run_id": "r-77"})
    assert ответ.json()["ok"] is True and ответ.json()["content"] == "вижу"
    промпт = плат.тела("/api/chat")[0]["prompt"]
    assert промпт.startswith("Контекст поручения:\n=== РЕЗУЛЬТАТ ПРОГОНА №r-77")
    assert "=== ФАЙЛ: заявка.txt ===\n" + ЗАЯВКА in промпт and промпт.endswith("Ты: что в заявке?")


def test_клиент_передаёт_результат_вместе_с_поручением():
    исходник = (КОРЕНЬ / "desktop" / "ui" / "core" / "wire113.js").read_text(encoding="utf-8")
    assert "c.handoverRun13 = String(rid)" in исходник                     # выбор агента запомнил прогон
    assert исходник.count("no_cache: false, handover_run_id: передача") == 2   # прогон: явный агент и автовыбор
    assert "{ handover_run_id: передача }" in исходник                     # стрим без агента
    i = исходник.index("async function liveRun13(")
    assert "handover_run_id" in исходник[i:i + 700]                        # уходит телом run-agent

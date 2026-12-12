# -*- coding: utf-8 -*-
"""Тулы отделов: реестр как данные, отдел-скоуп, эфемерное исполнение (решение владельца
14.11.2026). Главные гарантии: чужой тул для агента НЕ СУЩЕСТВУЕТ (ни в подсказке, ни в
исполнении — конверт отдела не расширяется изнутри); docker-тул поднимается на время вызова
и умирает после; отказ среды назван по-отдельности от отказа тулa.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))

РЕЕСТР = [
    {"id": "pdf-разбор", "название": "Разбор PDF", "отдел": "audit", "тип": "docker",
     "образ": "registry:5000/abop/pdf-inspector:1.2", "команда": ["python", "inspect.py"],
     "таймаут": 30, "память": "256m", "цпу": "0.5", "описание": "классифицирует PDF и вынимает текст"},
    {"id": "курсы-цб", "название": "Курсы ЦБ", "отдел": "общий", "тип": "docker",
     "образ": "registry:5000/abop/cbr-rates:1.0", "сеть": "bridge",
     "описание": "курсы ЦБ на дату"},
]


def _реестр(monkeypatch, строки=None):
    from server import dataplane_records as dr
    monkeypatch.setattr(dr, "query", lambda *a, **kw: list(РЕЕСТР if строки is None else строки))


def test_свой_и_общий_видны_чужой_нет(monkeypatch):
    from server import department_tools as dt
    _реестр(monkeypatch)
    имена_аудита = [t["id"] for t in dt.тулы_для("audit")]
    assert "pdf-разбор" in имена_аудита and "курсы-цб" in имена_аудита
    имена_менеджмента = [t["id"] for t in dt.тулы_для("management")]
    assert "pdf-разбор" not in имена_менеджмента, "чужой тул не должен существовать для другого отдела"
    assert "курсы-цб" in имена_менеджмента


def test_найти_чужой_тул_есть_несуществующий(monkeypatch):
    from server import department_tools as dt
    _реестр(monkeypatch)
    assert dt.найти("pdf-разбор", "audit") is not None
    assert dt.найти("pdf-разбор", "management") is None, "чужой = несуществующий, неразличимо и намеренно"


def test_подсказка_показывает_только_свои(monkeypatch):
    from server import skill_tools
    _реестр(monkeypatch)
    блок = skill_tools.prompt_block("audit1c-extract", family="audit")
    assert "pdf-разбор" in блок and "курсы-цб" in блок
    блок_другого = skill_tools.prompt_block("mail-triage", family="management")
    assert "pdf-разбор" not in блок_другого and "курсы-цб" in блок_другого


def test_исполнение_эфемерное_без_сети_и_с_лимитами(monkeypatch):
    from server import department_tools as dt
    _реестр(monkeypatch)
    вызовы: list = []

    class _Пр:
        returncode = 0
        stdout = json.dumps({"страниц": 3, "тип": "УПД"}).encode()
        stderr = b""

    def _run(cmd, **kw):
        вызовы.append((cmd, kw))
        return _Пр()

    monkeypatch.setattr(subprocess, "run", _run)
    тул = dt.найти("pdf-разбор", "audit")
    out = dt.вызвать_эфемерно(тул, {"путь": "/tmp/x.pdf"})
    assert out == {"страниц": 3, "тип": "УПД"}
    cmd, kw = вызовы[0]
    assert cmd[0:4] == ["docker", "run", "--rm", "--interactive"]
    assert "--network" in cmd and "none" in cmd
    assert "--memory" in cmd and "256m" in cmd
    assert kw.get("timeout") == 30
    assert kw.get("input")   # аргументы — JSON в stdin, не в argv/env


def test_тул_с_сетью_получает_мост(monkeypatch):
    from server import department_tools as dt
    _реестр(monkeypatch)
    вызовы: list = []

    class _Пр:
        returncode = 0
        stdout = b"{}"
        stderr = b""

    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: (вызовы.append(cmd) or _Пр()))
    dt.вызвать_эфемерно(dt.найти("курсы-цб", "finance"), {"дата": "2026-11-14"})
    assert "bridge" in вызовы[0], "сеть: true в реестре — осознанное исключение, видимое в команде"


def test_таймаут_убивает_вызов_с_внятным_отказом(monkeypatch):
    from server import department_tools as dt
    _реестр(monkeypatch)

    def _run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=30)

    monkeypatch.setattr(subprocess, "run", _run)
    try:
        dt.вызвать_эфемерно(dt.найти("pdf-разбор", "audit"), {})
        raise AssertionError("ожидали отказ по таймауту")
    except RuntimeError as ex:
        assert "30 с" in str(ex) and "убит" in str(ex)


def test_docker_недоступен_отказ_среды(monkeypatch):
    from server import department_tools as dt
    _реестр(monkeypatch)

    def _run(cmd, **kw):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(subprocess, "run", _run)
    try:
        dt.вызвать_эфемерно(dt.найти("pdf-разбор", "audit"), {})
        raise AssertionError("ожидали отказ среды")
    except RuntimeError as ex:
        assert "docker недоступен" in str(ex)


def test_run_tool_чужой_тул_не_исполняется(monkeypatch):
    import asyncio
    from server import skill_tools
    from server import department_tools as dt
    _реестр(monkeypatch)
    звали: list = []

    def _run(cmd, **kw):
        звали.append(cmd)
        raise AssertionError("эфемерный вызов не должен был случиться")

    monkeypatch.setattr(subprocess, "run", _run)
    ответ = asyncio.run(skill_tools.run_tool("mail-triage", "pdf-разбор", {}, family="management"))
    assert "не разрешён" in ответ and not звали

    class _Пр:
        returncode = 0
        stdout = json.dumps({"страниц": 3, "тип": "УПД"}).encode()
        stderr = b""

    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: _Пр())
    свой = asyncio.run(skill_tools.run_tool("audit1c-extract", "pdf-разбор", {}, family="audit"))
    assert "страниц" in свой and "УПД" in свой


def test_файлы_вход_уходят_в_контейнер_выход_возвращаются(monkeypatch):
    """Контракт файлов (ADR-101): вход `файлы: {имя: base64}` пишется в рабочую папку
    (том -v, НЕ в argv), тул кладёт результат в /work/out — он возвращается ключом
    `файлы` в результате. Мок-docker честно пишет файл в смонтированный tmp."""
    import base64
    from server import department_tools as dt
    _реестр(monkeypatch)
    увидели: dict = {}

    class _Пр:
        returncode = 0
        stdout = json.dumps({"страниц": 3}).encode()
        stderr = b""

    def _run(cmd, **kw):
        mount = cmd[cmd.index("-v") + 1]
        tmp = mount[: mount.rfind(":/work")]   # не split(":"): в пути Windows двоеточие диска
        with open(tmp + "/scan.pdf", "rb") as f:
            увидели["вход"] = f.read()          # мок-контейнер читает входной файл
        os.makedirs(tmp + "/out", exist_ok=True)
        open(tmp + "/out/текст.txt", "wb").write("привет из тулa".encode("utf-8"))
        return _Пр()

    monkeypatch.setattr(subprocess, "run", _run)
    тул = dt.найти("pdf-разбор", "audit")
    out = dt.вызвать_эфемерно(тул, {"файлы": {"scan.pdf": base64.b64encode(b"%PDF-1.4").decode()}})
    assert увидели["вход"] == b"%PDF-1.4", "файл не доехал до рабочей папки контейнера"
    assert out["страниц"] == 3
    assert out["файлы"]["текст.txt"] == base64.b64encode("привет из тулa".encode()).decode()


def test_файлы_не_словарь_отказ_внятный(monkeypatch):
    from server import department_tools as dt
    _реестр(monkeypatch)
    try:
        dt.вызвать_эфемерно(dt.найти("pdf-разбор", "audit"), {"файлы": ["не-то"]})
        raise AssertionError("ожидали отказ контракта файлов")
    except RuntimeError as ex:
        assert "файлы" in str(ex)


def test_раннер_недоступен_это_отказ_среды(monkeypatch):
    """Прод-путь: раннер мёртв → «среда не готова», не «тул сломался» (чинят разные люди)."""
    from server import department_tools as dt
    from server import sandbox
    _реестр(monkeypatch)
    monkeypatch.setattr(sandbox, "RUNNER", "http://127.0.0.1:9/x")

    class _Err(Exception):
        pass

    import httpx as _h

    class _C:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def post(self, *a, **kw): raise _Err("connection refused")

    monkeypatch.setattr(_h, "Client", _C)
    try:
        dt.вызвать_эфемерно(dt.найти("pdf-разбор", "audit"), {})
        raise AssertionError("ожидали отказ среды")
    except RuntimeError as ex:
        assert "среда не готова" in str(ex) and "runner" in str(ex)


def test_раннер_исполняет_тул_и_возвращает_файлы(monkeypatch):
    """Прод-путь живой: раннер ответил — результат и файлы маппятся один в один."""
    import base64
    from server import department_tools as dt
    from server import sandbox
    _реестр(monkeypatch)
    monkeypatch.setattr(sandbox, "RUNNER", "http://127.0.0.1:8790")
    запросы: list = []

    class _R:
        status_code = 200
        def json(self):
            return {"stdout": json.dumps({"страниц": 3}, ensure_ascii=False), "exit_code": 0,
                    "секунд": 1.2, "файлы": {"текст.txt": base64.b64encode("ок".encode()).decode()}}

    import httpx as _h

    class _C:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def post(self, url, headers=None, json=None):
            запросы.append((url, json))
            return _R()

    monkeypatch.setattr(_h, "Client", _C)
    out = dt.вызвать_эфемерно(dt.найти("pdf-разбор", "audit"), {"путь": "x.pdf"})
    url, payload = запросы[0]
    assert url.endswith("/run") and payload["образ"].endswith("pdf-inspector:1.2")
    assert payload["вход"] == {"путь": "x.pdf"} and payload["сеть"] is False
    assert payload["память"] == "256m" and payload["таймаут"] == 30
    assert out["страниц"] == 3 and out["файлы"]["текст.txt"]


def test_run_tool_файлы_становятся_артефактами(monkeypatch):
    """Срез 2 (ADR-101): наблюдение тулa несёт КАРТОЧКИ артефактов, а не base64 — байты не
    переживают лимит наблюдения (4000), id — переживают. Следующий навык берёт файл
    data_get("артефакт", id), человек — GET /api/artifacts/{id}."""
    import asyncio
    import base64
    from server import artifacts, dataplane_records as dr, skill_tools
    from server import department_tools as dt
    monkeypatch.setattr(dt, "записи", lambda: list(РЕЕСТР))   # реестр тулов подменяем, Data Plane — честный
    dr._сброс_для_тестов()

    class _Пр:
        returncode = 0
        stdout = json.dumps({"страниц": 3}).encode()
        stderr = b""

    def _run(cmd, **kw):
        mount = cmd[cmd.index("-v") + 1]
        tmp = mount[: mount.rfind(":/work")]
        os.makedirs(tmp + "/out", exist_ok=True)
        open(tmp + "/out/текст.txt", "wb").write("привет из тулa".encode("utf-8"))
        return _Пр()

    monkeypatch.setattr(subprocess, "run", _run)
    ответ = asyncio.run(skill_tools.run_tool(
        "audit1c-extract", "pdf-разбор",
        {"файлы": {"scan.pdf": base64.b64encode(b"%PDF").decode()}}, family="audit"))
    из = json.loads(ответ)
    арт = из["артефакты"][0]
    assert арт["имя"] == "текст.txt" and арт["id"].startswith("арт-")
    b64_тула = base64.b64encode("привет из тулa".encode()).decode()
    assert "файлы" not in из and b64_тула not in ответ, \
        "base64 результата не должен ехать в наблюдение — он не переживёт лимит"
    rec = artifacts.получить(арт["id"])
    assert base64.b64decode(rec["b64"]).decode() == "привет из тулa"
    assert rec["отдел"] == "audit" and rec["тул"] == "pdf-разбор"


# ── встроенные тулы (`тип: "встроенный"`, вид outline): забор НСИ без песочницы ──────────────
ОУТЛАЙН = [
    {"id": "outline_search", "название": "НСИ Outline · поиск", "отдел": "общий", "тип": "встроенный",
     "вид": "outline", "операция": "поиск", "описание": "поиск документов НСИ по названию"},
    {"id": "outline_doc", "название": "НСИ Outline · документ", "отдел": "общий", "тип": "встроенный",
     "вид": "outline", "операция": "документ", "описание": "текст документа НСИ"},
]


def _outline_жив(monkeypatch, доки=None, текст="тело документа"):
    import asyncio as _a
    from server import outline_client as oc
    monkeypatch.setattr(oc, "подключён", lambda: True)
    monkeypatch.setattr(oc, "документы", lambda limit=100: _a.sleep(0, result=list(доки or [])))
    monkeypatch.setattr(oc, "экспорт", lambda doc_id: _a.sleep(0, result=текст))
    _реестр(monkeypatch, строки=РЕЕСТР + ОУТЛАЙН)


def test_встроенный_поиск_по_подстроке_названия(monkeypatch):
    import asyncio
    from server import department_tools as dt
    _outline_жив(monkeypatch, доки=[
        {"id": "doc-1", "title": "ФСБУ 28/2023 Инвентаризация", "updatedAt": "2026-12-10T09:00:00Z"},
        {"id": "doc-2", "title": "ОДДС бланк 0710005", "updatedAt": "2026-12-09T09:00:00Z"}])
    out = asyncio.run(dt.вызвать_встроенно(dt.найти("outline_search", "finance"), {"запрос": "инвентар"}))
    assert out == {"найдено": 1, "документы": [{"документ": "doc-1", "название": "ФСБУ 28/2023 Инвентаризация",
                                                "обновлён": "2026-12-10"}]}


def test_встроенный_документ_с_потолком(monkeypatch):
    import asyncio
    from server import department_tools as dt
    _outline_жив(monkeypatch, текст="н" * 9000)
    out = asyncio.run(dt.вызвать_встроенно(dt.найти("outline_doc", "audit"), {"документ": "doc-9"}))
    assert len(out["текст"]) == 6000 and out["полная_длина"] == 9000 and out["документ"] == "doc-9"


def test_встроенный_через_run_tool_без_песочницы(monkeypatch):
    """Тот же фасад, что у docker-тулов: отдел-скоуп и guardrails отработали в run_tool,
    docker-раннер не поднимается — встроенный тул это HTTP, а не контейнер."""
    import asyncio
    from server import skill_tools
    _outline_жив(monkeypatch, доки=[{"id": "doc-1", "title": "НК гл.21", "updatedAt": "x"}])
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("песочница не нужна")))
    ответ = asyncio.run(skill_tools.run_tool("audit1c-explain", "outline_search",
                                             {"запрос": "нк"}, family="finance"))
    из = json.loads(ответ)
    assert из["найдено"] == 1 and из["документы"][0]["название"] == "НК гл.21"


def test_встроенный_отказы_внятные(monkeypatch):
    import asyncio
    from server import department_tools as dt
    _outline_жив(monkeypatch)
    for тул, args, кусок in (
            ("outline_doc", {}, "документ"),
            ({"id": "x", "тип": "встроенный", "вид": "чужой"}, {}, "неизвестный встроенный")):
        t = тул if isinstance(тул, dict) else dt.найти(тул, "audit")
        try:
            asyncio.run(dt.вызвать_встроенно(t, args))
            raise AssertionError("ожидали отказ")
        except RuntimeError as ex:
            assert кусок in str(ex)
    from server import outline_client as oc
    monkeypatch.setattr(oc, "подключён", lambda: False)
    try:
        asyncio.run(dt.вызвать_встроенно(dt.найти("outline_search", "audit"), {}))
        raise AssertionError("ожидали отказ по ключу")
    except RuntimeError as ex:
        assert "OUTLINE_API_KEY" in str(ex)


def test_встроенный_виден_в_подсказке_и_поиске_фасада(monkeypatch):
    import asyncio
    from server import skill_tools
    _outline_жив(monkeypatch)
    блок = skill_tools.prompt_block("audit1c-explain", family="finance")
    assert "outline_search" in блок and "outline_doc" in блок
    карточки = asyncio.run(skill_tools.поиск("инвентаризация НСИ", семья="finance"))
    assert any(к["id"] == "outline_search" for к in карточки["кандидаты"])


def test_разворот_шаблона_в_записи(monkeypatch):
    from server import department_tools as dt
    ряд = dt.развернуть_шаблон("outline", {"отдел": "finance", "предел": 3}, автор="методолог")
    assert [r["id"] for r in ряд] == ["outline_search", "outline_doc"]
    assert all(r["тип"] == "встроенный" and r["вид"] == "outline"
               and r["отдел"] == "finance" and r["шаблон"] == "outline" for r in ряд)
    assert ряд[0]["предел"] == 3 and ряд[0]["автор"] == "методолог"
    try:
        dt.развернуть_шаблон("нету", {}, автор="x")
        raise AssertionError("ожидали отказ по неизвестному шаблону")
    except KeyError:
        pass


def test_предел_поиска_по_умолчанию_из_записи_тула(monkeypatch):
    """Настройка шаблона доезжает до исполнения: предел в записи — дефолт поиска,
    когда сам вызов его не принёс (аргумент вызова сильнее — как лимиты у docker-тула)."""
    import asyncio
    from server import department_tools as dt
    _outline_жив(monkeypatch, доки=[{"id": f"d{i}", "title": f"док {i}", "updatedAt": "x"}
                                    for i in range(10)])
    тул = dict(dt.найти("outline_search", "audit"))     # копия: не мутировать модульный ОУТЛАЙН
    тул["предел"] = 3
    out = asyncio.run(dt.вызвать_встроенно(тул, {}))
    assert out["найдено"] == 3


def test_тулы_для_не_видят_отключённых(monkeypatch):
    """Отключение — версия записи («отключен»: true), не удаление: Data Plane append-only,
    но каталог и подсказки видят только живых."""
    from server import department_tools as dt
    _реестр(monkeypatch, строки=РЕЕСТР + [
        {"id": "мёртвый", "название": "Отключён", "отдел": "audit", "отключен": True}])
    имена = [t["id"] for t in dt.тулы_для("audit")]
    assert "мёртвый" not in имена and "pdf-разбор" in имена

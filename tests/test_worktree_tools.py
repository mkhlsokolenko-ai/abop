# -*- coding: utf-8 -*-
"""Срез P1-1: агентская правка кода в рабочей копии подзадачи.

Приёмка: навык code-fix инструментами worktree_files/read/edit/diff правит СВОЮ копию
(правка = коммит в ветку подзадачи, слияние — заявкой HITL), чужой отдел копии не видит,
выход за пределы пути отсекается. Настоящий git во временном каталоге, без сети —
как test_worktrees.py.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))   # `ape` импортирует `checks` по имени, а не пакетом
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import skill_tools, worktrees  # noqa: E402


def _git(каталог: str, *арг: str) -> None:
    пр = subprocess.run(["git", "-C", каталог, *арг], capture_output=True)
    assert пр.returncode == 0, (арг, (пр.stderr or b"").decode(errors="replace")[:300])


@pytest.fixture()
def репо(monkeypatch):
    """Репозиторий с одним коммитом + короткий корень worktree'ов (лимит длины пути Windows)."""
    короткий = tempfile.mkdtemp(prefix="abop-wtt-")
    monkeypatch.setattr(worktrees, "_КОРЕНЬ", os.path.join(короткий, "wt-root"))
    исток = os.path.join(короткий, "src-repo")
    os.makedirs(исток)
    with open(os.path.join(исток, "a.txt"), "w", encoding="utf-8") as f:
        f.write("база\nстрока для правки\n")
    _git(исток, "init", "-b", "main")
    _git(исток, "config", "user.email", "t@abop")
    _git(исток, "config", "user.name", "тест")
    _git(исток, "add", ".")
    _git(исток, "commit", "-m", "база")
    yield исток
    shutil.rmtree(короткий, ignore_errors=True)


@pytest.fixture(autouse=True)
def _чисто():
    worktrees._MEM.clear()
    yield
    worktrees._MEM.clear()


def _вызов(name: str, args: dict, family: str = "dev") -> str:
    return asyncio.run(skill_tools.run_tool("code-fix", name, args, actor="агент",
                                            family=family, safety={"mode": "write"}))


def _json(s: str) -> dict:
    return json.loads(s)


def test_навык_видит_ровно_тул_копии():
    """Frontmatter code-fix даёт 4 инструмента; посторонний навык их не имеет."""
    туры = skill_tools.tools_for("code-fix")
    assert {"worktree_files", "worktree_read", "worktree_edit", "worktree_diff"} <= set(туры)
    assert "worktree_edit" not in skill_tools.tools_for("mail-triage")
    assert "code-fix" not in skill_tools._DEFAULTS, "набор объявлен frontmatter, не классом"


def test_правка_чтение_дифф_и_слияние_одной_копией(репо):
    """Полный путь среза: правка коммитится в ветку, diff её видит, слияние — ок."""
    в = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-1"))

    out = _json(_вызов("worktree_files", {"копия": в["id"]}))
    assert out["файлов"] >= 1 and "a.txt" in out["список"]

    r = _json(_вызов("worktree_read", {"копия": в["id"], "путь": "a.txt"}))
    assert "строка для правки" in r["текст"] and r["строк_всего"] == 2

    e = _json(_вызов("worktree_edit", {"копия": в["id"], "путь": "a.txt",
                                       "старый": "строка для правки", "новый": "строка исправлена"}))
    assert e.get("ок") and e.get("коммит"), e

    d = _json(_вызов("worktree_diff", {"копия": в["id"]}))
    assert "строка исправлена" in d["diff"] and "изменений" in d

    r2 = _json(_вызов("worktree_read", {"копия": в["id"], "путь": "a.txt"}))
    assert "исправлена" in r2["текст"]

    assert asyncio.run(worktrees.слить(в["id"]))["ок"]
    base = Path(worktrees._КОРЕНЬ) / worktrees._safe(репо) / "base"
    assert "исправлена" in (base / "a.txt").read_text(encoding="utf-8")


def test_новый_файл_содержимым_появляется_и_коммитится(репо):
    в = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-2"))
    e = _json(_вызов("worktree_edit", {"копия": в["id"], "путь": "src/new.py",
                                       "содержимое": "print('hello')\n"}))
    assert e.get("ок")
    f = _json(_вызов("worktree_files", {"копия": в["id"], "фильтр": "new.py"}))
    assert f["список"] == ["src/new.py"]
    r = _json(_вызов("worktree_read", {"копия": в["id"], "путь": "src/new.py"}))
    assert "hello" in r["текст"]


def test_чужой_отдел_копию_не_видит(репо):
    """ABAC: копия отдела dev для finance — «не найдена», факт существования не раскрыт."""
    в = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-3"))
    for name, args in (("worktree_files", {"копия": в["id"]}),
                       ("worktree_read", {"копия": в["id"], "путь": "a.txt"}),
                       ("worktree_diff", {"копия": в["id"]})):
        out = _json(_вызов(name, args, family="finance"))
        assert "не найдена" in out.get("error", ""), (name, out)


def test_путь_вне_копии_отклоняется(репо):
    в = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-4"))
    for путь in ("../base/a.txt", "..\\..\\x", "/etc/passwd"):
        out = _json(_вызов("worktree_read", {"копия": в["id"], "путь": путь}))
        assert out.get("error"), (путь, out)
    e = _json(_вызов("worktree_edit", {"копия": в["id"], "путь": "../b.txt", "содержимое": "x"}))
    assert e.get("error")


def test_неуникальный_фрагмент_и_непрочитанный_файл_отклоняются(репо):
    в = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-5"))
    (Path(в["путь"]) / "b.txt").write_text("dup\ndup\n", encoding="utf-8")
    _git(в["путь"], "add", "b.txt")
    _git(в["путь"], "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "b")

    e = _json(_вызов("worktree_edit", {"копия": в["id"], "путь": "b.txt",
                                       "старый": "dup", "новый": "x"}))
    assert "встречается 2" in e.get("error", ""), e
    assert (Path(в["путь"]) / "b.txt").read_text(encoding="utf-8") == "dup\ndup\n"

    e2 = _json(_вызов("worktree_edit", {"копия": в["id"], "путь": "нету.py",
                                        "старый": "a", "новый": "b"}))
    assert "worktree_read" in e2.get("error", ""), e2


def test_навык_без_прав_и_без_копии_отвергаются(репо):
    out = asyncio.run(skill_tools.run_tool("mail-triage", "worktree_edit",
                                           {"копия": "wt-x", "путь": "a.txt", "содержимое": "x"},
                                           actor="агент", family="dev", safety={"mode": "write"}))
    assert "не разрешён навыку" in out

    в = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-6"))
    out = _вызов("worktree_read", {"путь": "a.txt"})   # копия не указана
    assert "не указана копия" in out


def test_подзадача_с_мусором_в_ид_отклоняется(репо):
    """Аудит 06.12: подзадача уходит в путь и ветку — только безопасные символы."""
    for мусор in ("../evil", "a b", "a\tb", "", "x" * 65):
        with pytest.raises(ValueError):
            asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача=мусор))


def test_слияние_без_глобального_git_конфига(monkeypatch):
    """Прод-грабля 06.12: в контейнере нет user.name/email в глобальном конфиге — merge-коммит
    не создавался, слияние падало и маскировалось под «конфликт». Идентичность — флагами -c.

    Git изолируем с ПЕРВОЙ команды (без autocrlf и identity), как в контейнере: включать
    изоляцию посреди репо, созданного с autocrlf, нельзя — CRLF-файлы становятся «грязными».
    Путь короткий (mkdtemp): лимит длины пути Windows (см. докстринг фикстуры репо).
    """
    короткий = tempfile.mkdtemp(prefix="abop-wtm-")
    try:
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
        monkeypatch.setattr(worktrees, "_КОРЕНЬ", os.path.join(короткий, "wt-root"))
        репо = os.path.join(короткий, "repo")
        os.makedirs(репо)
        with open(os.path.join(репо, "a.txt"), "w", encoding="utf-8") as f:
            f.write("база\n")
        _git(репо, "init", "-b", "main")
        _git(репо, "add", ".")
        # коммит исходного репо — единственный, где identity разрешаем явно (сид сценария)
        _git(репо, "-c", "user.name=сид", "-c", "user.email=сид@abop", "commit", "-m", "база")

        в = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-8"))
        e = _json(_вызов("worktree_edit", {"копия": в["id"], "путь": "a.txt",
                                           "старый": "база\n", "новый": "исправлено\n"}))
        assert e.get("ок"), e

        итог = asyncio.run(worktrees.слить(в["id"]))
        assert итог["ок"], итог
        base = Path(worktrees._КОРЕНЬ) / worktrees._safe(репо) / "base"
        assert "исправлено" in (base / "a.txt").read_text(encoding="utf-8")
    finally:
        shutil.rmtree(короткий, ignore_errors=True)


def test_контекст_подзадачи_называет_копию(репо, monkeypatch):
    """Супервайзер кладёт в контекст id копии — инструмент адресуется им, не текстом пути."""
    from server import supervisor
    в = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-7"))
    monkeypatch.setattr(worktrees, "открыть", lambda **к: asyncio.sleep(0, result=dict(в)))
    monkeypatch.setattr(supervisor, "_исполнитель_для", lambda *а: asyncio.sleep(
        0, result={"id": "ag-1", "family": "dev"}))

    async def _публикация(job, trace):
        return None

    monkeypatch.setattr(supervisor.run_bus.bus(), "publish_request", _публикация)

    captured: dict = {}

    async def _enq(**к):
        captured.update(к)
        return {"id": "job-7"}

    monkeypatch.setattr(supervisor.run_queue, "enqueue", _enq)

    from server import dept_tasks
    dept_tasks._MEM_T["t7"] = [{"id": "task-7", "отдел": "dev", "текст": "правь код",
                                "предмет": {"репо": репо}, "статус": "в работе", "создал": "шеф",
                                "подзадач": 0}]
    под = {"id": "sub-7", "task_id": "task-7", "навык": "code-fix", "вид": "код",
           "попытка": 0, "статус": "в очереди"}
    итог = asyncio.run(supervisor.запустить_подзадачу("dev", "task-7", под,
                                                      {"репо": репо}, "шеф"))
    assert итог["статус"] == "в очереди"
    контекст = captured["payload"]["user_context"]
    assert f"копия: {в['id']}" in контекст
    assert "worktree_files/read/edit/diff" in контекст

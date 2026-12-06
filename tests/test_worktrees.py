# -*- coding: utf-8 -*-
"""P1-8: git-worktree на подзадачу — изоляция и слияние через HITL.

Приёмка: две подзадачи одного репозитория закрываются без конфликтов и ручных
разборов (у каждой своя копия — файлы не затираются), слияние — только заявкой
HITL. Настоящий git во временном каталоге: клон по локальному пути, без сети.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(_k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import supervisor, worktrees  # noqa: E402


def _git(каталог: str, *арг: str) -> None:
    пр = subprocess.run(["git", "-C", каталог, *арг], capture_output=True)
    assert пр.returncode == 0, (арг, (пр.stderr or b"").decode(errors="replace")[:300])


@pytest.fixture()
def репо(monkeypatch):
    """Исходный репозиторий с одним коммитом + корень worktree'ов рядом.

    Путь — КОРОТКИЙ (mkdtemp), не pytest-tmp: кириллический домашний каталог + длинное
    имя теста + внутренности .git/worktrees упираются в лимит длины пути Windows, и git
    честно отвечает «Filename too long» (проверено; на Linux-проде лимита нет).
    """
    короткий = tempfile.mkdtemp(prefix="abop-wt-")
    monkeypatch.setattr(worktrees, "_КОРЕНЬ", os.path.join(короткий, "wt-root"))
    исток = os.path.join(короткий, "src-repo")
    os.makedirs(исток)
    with open(os.path.join(исток, "a.txt"), "w", encoding="utf-8") as f:
        f.write("база\n")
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


def _коммит_в(путь: str, имя: str, текст: str, сообщение: str) -> None:
    (Path(путь) / имя).write_text(текст, encoding="utf-8")
    _git(путь, "add", ".")
    _git(путь, "config", "user.email", "t@abop")
    _git(путь, "config", "user.name", "тест")
    _git(путь, "commit", "-m", сообщение)


def test_две_подзадачи_одного_репо_не_конфликтуют_файлами(репо):
    """Ядро P1-8: у каждой подзадачи своя копия — запись одного не видна другому,
    файлы не затираются. Обе правят ОДИН И ТОТ ЖЕ файл независимо."""
    в1 = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-1", задача="task-1"))
    в2 = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-2", задача="task-1"))
    assert в1["путь"] != в2["путь"] and в1["ветка"] != в2["ветка"]

    _коммит_в(в1["путь"], "a.txt", "правка первого\n", "sub-1")
    _коммит_в(в2["путь"], "a.txt", "правка второго\n", "sub-2")

    # изоляция: в копии второй подзадачи нет работы первой (и наоборот)
    пр = subprocess.run(["git", "-C", в2["путь"], "log", "--oneline"], capture_output=True)
    assert "sub-1" not in (пр.stdout or b"").decode()
    assert (Path(в1["путь"]) / "a.txt").read_text(encoding="utf-8") == "правка первого\n"


def test_слияние_первой_проходит_второй_даёт_честный_конфликт(репо):
    в1 = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-1"))
    в2 = asyncio.run(worktrees.открыть(отдел="dev", репо=репо, подзадача="sub-2"))
    _коммит_в(в1["путь"], "a.txt", "первый\n", "sub-1")
    _коммит_в(в2["путь"], "a.txt", "второй\n", "sub-2")

    итог1 = asyncio.run(worktrees.слить(в1["id"]))
    assert итог1["ок"], "первое слияние конфликтом быть не должно"

    итог2 = asyncio.run(worktrees.слить(в2["id"]))
    assert not итог2["ок"] and итог2["файлы"] == ["a.txt"]
    в2 = asyncio.run(worktrees.get(в2["id"]))
    assert в2["статус"] == "конфликт", "конфликт — статус записи, не исключение"

    # ручной разбор короткий: подтянуть базу в копию (конфликт — ожидаемый код 1),
    # разрешить конфликт В КОПИИ, затем слить
    пр = subprocess.run(["git", "-C", в2["путь"], "merge", в2["база"]], capture_output=True)
    assert пр.returncode == 1, "ожидаем конфликт при подтягивании базы в копию"
    (Path(в2["путь"]) / "a.txt").write_text("первый и второй\n", encoding="utf-8")
    _git(в2["путь"], "add", ".")
    _git(в2["путь"], "commit", "-m", "sub-2: конфликт разрешён")
    итог2б = asyncio.run(worktrees.слить(в2["id"]))
    assert итог2б["ок"]
    base = Path(worktrees._КОРЕНЬ) / worktrees._safe(репо) / "base"
    assert "первый и второй" in (base / "a.txt").read_text(encoding="utf-8")


def test_заявка_слияния_из_подзадачи_и_approve_сливает(репо):
    """DoD-успех подзадачи с открытой копией → HITL-заявка (kind=worktree); approve
    в routes/hitl.py сливает. Путь приёмки «слияние через HITL» — целиком."""
    в = asyncio.run(worktrees.открыть(отдел="audit", репо=репо, подзадача="sub-9"))
    _коммит_в(в["путь"], "b.txt", "новый файл\n", "sub-9")

    from server import dept_tasks, hitl_store
    dept_tasks._MEM_T["t"] = [{"id": "task-9", "отдел": "audit", "текст": "задача",
                               "предмет": {}, "статус": "в работе", "создал": "шеф"}]
    под = {"id": "sub-9", "task_id": "task-9", "навык": "n", "агент": "ag-1",
           "прогон": "job-1", "попытка": 1, "статус": "в очереди", "вид": "код"}
    asyncio.run(supervisor._заявка_слияния(под, "job-1"))
    заявки = [з for з in hitl_store._MEM.values()
              if (з.get("payload") or {}).get("kind") == "worktree"]
    assert len(заявки) == 1
    з = заявки[0]
    assert з["channel"] == "merge" and з["family"] == "audit"
    assert "b.txt" in (з["payload"]["diff"]) and з["state"] == "pending"

    # approve: через живой роутер (живой web_api — тот же обработчик, что на проде)
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        r = c.post(f"/api/hitl/{з['id']}/approve", json={"decision": "approve"})
        assert r.status_code == 200, r.text
        assert "слита" in r.json()["delivery"]
    в = asyncio.run(worktrees.get(в["id"]))
    assert в["статус"] == "слита"
    assert hitl_store._MEM[з["id"]]["state"] == "approved"


def test_reject_закрывает_копию_без_слияния(репо):
    в = asyncio.run(worktrees.открыть(отдел="audit", репо=репо, подзадача="sub-r"))
    _коммит_в(в["путь"], "c.txt", "x\n", "sub-r")
    from server import hitl_store
    з = asyncio.run(hitl_store.create(
        run_id="", agent_id="", family="audit", node="merge",
        title="слить", channel="merge", to_addr="",
        payload={"kind": "worktree", "worktree": в["id"], "ветка": в["ветка"],
                 "база": в["база"], "репо": в["репо"], "diff": ""},
        requested_by="тест"))
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        r = c.post(f"/api/hitl/{з['id']}/approve", json={"decision": "reject", "reason": "не готово"})
        assert r.status_code == 200
    в = asyncio.run(worktrees.get(в["id"]))
    assert в["статус"] == "отклонена"
    assert not os.path.isdir(в["путь"]), "рабочая копия убрана"
    base = Path(worktrees._КОРЕНЬ) / worktrees._safe(репо) / "base"
    assert not (base / "c.txt").exists(), "отклонение не сливает ничего"


def test_конфликтная_копия_закрывается(репо):
    """Фикс аудита 06.12: копия в «конфликт» обязана закрываться (reject заявки или
    DELETE-ручкой) — раньше закрытие шло только для «открыта», и конфликтная копия
    висела на диске навсегда: merge-заявку для неё создать нельзя (409)."""
    в1 = asyncio.run(worktrees.открыть(отдел="audit", репо=репо, подзадача="sub-c1"))
    в2 = asyncio.run(worktrees.открыть(отдел="audit", репо=репо, подзадача="sub-c2"))
    _коммит_в(в1["путь"], "a.txt", "первый\n", "sub-c1")
    _коммит_в(в2["путь"], "a.txt", "второй\n", "sub-c2")
    assert asyncio.run(worktrees.слить(в1["id"]))["ок"]
    assert not asyncio.run(worktrees.слить(в2["id"]))["ок"]
    в2 = asyncio.run(worktrees.get(в2["id"]))
    assert в2["статус"] == "конфликт"

    # DELETE-ручка (тот же путь, что reject заявки): копия убрана, статус «закрыта»
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        r = c.delete(f"/api/worktrees/{в2['id']}")
        assert r.status_code == 200 and r.json()["статус"] == "закрыта", r.text
    в2 = asyncio.run(worktrees.get(в2["id"]))
    assert not os.path.isdir(в2["путь"]), "конфликтная копия убрана с диска"
    base = Path(worktrees._КОРЕНЬ) / worktrees._safe(репо) / "base"
    assert (base / "a.txt").read_text(encoding="utf-8") == "первый\n", "закрытие не сливает ничего"


def test_роуты_слияние_только_заявкой_и_abac(репо):
    """POST /merge СОЗДАЁТ заявку (не сливает); список — ABAC; закрытие — manager+."""
    в = asyncio.run(worktrees.открыть(отдел="audit", репо=репо, подзадача="sub-3"))
    _коммит_в(в["путь"], "d.txt", "y\n", "sub-3")
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        список = c.get("/api/worktrees").json()   # dev = admin, department='*'
        assert any(х["id"] == в["id"] for х in список["worktrees"])
        мерж = c.post(f"/api/worktrees/{в['id']}/merge")
        assert мерж.status_code == 200
        ид = мерж.json()["hitl"]
        # merge-ручка не сливает: статус записи остаётся «открыта», а заявка ждёт
        assert asyncio.run(worktrees.get(в["id"]))["статус"] == "открыта"
        закрыт = c.delete(f"/api/worktrees/{в['id']}")
        assert закрыт.status_code == 200 and закрыт.json()["статус"] == "закрыта"
        # закрытую нельзя ни сливать, ни перезакрыть
        assert c.post(f"/api/worktrees/{в['id']}/merge").status_code == 409
        from server import hitl_store
        hitl_store._MEM.pop(ид, None)


def test_supervisor_открывает_копию_и_кладёт_путь_в_контекст(репо, monkeypatch):
    """Предмет с ключом «репо» → run_queue получает user_context с путём копии."""
    from server import dept_tasks, run_queue
    dept_tasks._MEM_T["t"] = [{"id": "task-5", "отдел": "dev", "текст": "работа с репо",
                              "предмет": {}, "статус": "в работе", "создал": "шеф"}]
    пойманный: dict = {}

    async def _enqueue(**kw):
        пойманный.update(kw)
        return {"id": "job-5"}

    monkeypatch.setattr(run_queue, "enqueue", _enqueue)
    monkeypatch.setattr(supervisor, "_исполнитель_для",
                        lambda отдел, навык: asyncio.sleep(0, result={"id": "ag-1", "family": "dev"}))
    под = {"id": "sub-5", "task_id": "task-5", "навык": "audit1c-checks", "вид": "код"}
    итог = asyncio.run(supervisor.запустить_подзадачу(
        "dev", "task-5", под, {"репо": репо}, "шеф"))
    подзаписи = [x for x in dept_tasks._MEM_S.get("s", []) if x.get("id") == "sub-5"]
    assert итог["статус"] == "в очереди", (итог, подзаписи)
    assert "РАБОЧАЯ КОПИЯ РЕПОЗИТОРИЯ" in пойманный["payload"]["user_context"]
    assert "abop/sub-5" in пойманный["payload"]["user_context"]
    в = asyncio.run(worktrees.для_подзадачи("sub-5"))
    assert в and в["отдел"] == "dev" and os.path.isdir(в["путь"])

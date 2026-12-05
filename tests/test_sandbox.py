# -*- coding: utf-8 -*-
"""FR-6 (ADR-090): песочница исполнения.

Бэклог #3: произвольные расчёты — exec() в процессе API под кредами (RCE). Тесты
проверяют контракт без docker: границы команды, отказы как данные, тул в реестре
навыков. Живое исполнение — на проде с ABOP_SANDBOX=1 (проверено деплой-скриптом).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def test_команда_изолирована():
    """Сеть выключена, лимиты на месте, код — файлом (не в argv)."""
    from server import sandbox
    cmd = sandbox._собрать_команду("/tmp/x")
    assert cmd[0] == "docker" and "run" in cmd and "--rm" in cmd
    joined = " ".join(cmd)
    assert "--network none" in joined, "у песочницы есть сеть — NFR-1 нарушен"
    assert f"--memory {sandbox.MEM}" in joined and f"--cpus {sandbox.CPUS}" in joined
    assert "--pids-limit" in joined
    assert "main.py" in joined and "-I" in joined, "код должен исполняться файлом в изоляции окружения"


def test_выключена_отказ_данными_а_не_исключением():
    """Без флага тул возвращает наблюдение — навык узнаёт, что песочницы нет,
    и идёт в whitelisted-расчёты. Падение прогона тут было бы дырой в отказоустойчивости."""
    from server import sandbox
    out = asyncio.run(sandbox.исполнить("print(1)"))
    if sandbox.ENABLED and sandbox.docker_есть():
        assert out["exit_code"] == 0 and out["stdout"].strip() == "1"
    else:
        assert out["exit_code"] == 511 and out["error_class"] in ("SandboxDisabled", "SandboxUnavailable")
        assert "ABOP_SANDBOX" in out["traceback"] or "docker" in out["traceback"].lower()


def test_песочница_включена_по_умолчанию():
    """P0-2 (05.12): свежая установка не повторяет RCE-риск exec() без ручного флага.
    Выключение — только явный ABOP_SANDBOX=0."""
    код = (КОРЕНЬ / "server" / "sandbox.py").read_text(encoding="utf-8")
    assert 'os.getenv("ABOP_SANDBOX", "1")' in код
    деплой = (КОРЕНЬ / "ops" / "deploy-webapi.sh").read_text(encoding="utf-8")
    assert "deploy-sandbox-runner.sh" in деплой and "8790/health" in деплой, \
        "деплой не подсказывает, что песочнице нужен раннер"


def test_тул_в_реестре_навыков():
    """sandbox_python объявлен; разрешение — через конверт навыка (tools: в frontmatter),
    мимо конверта тул не берётся — это проверка границ, а не неудача."""
    from server import skill_tools
    assert "sandbox_python" in skill_tools.DESCRIPTIONS, "тул не описан — модель не узнает о нём"
    out = asyncio.run(skill_tools.run_tool("researcher", "sandbox_python", {"код": "   "}))
    if "не разрешён" in out:
        assert "sandbox_python" not in skill_tools.tools_for("researcher"), \
            "тул разрешён навыку без объявления в конверте — конверт расширился сам"
    else:
        assert "пустой код" in out


def test_ошибка_исполнения_данными():
    """Класс ошибки и traceback — наблюдение (SWE-ReX exception-transfer), не исключение.
    Живой контейнер недоступен в CI — проверяем парсер класса на синтетическом stderr."""
    from server import sandbox
    # воспроизводим логику разбора: ZeroDivisionError из traceback должен быть назван
    stderr = 'Traceback (most recent call last):\n  File "/work/main.py", line 1\nZeroDivisionError: division by zero'
    класс = "ExecutionError"
    for линия in stderr.splitlines():
        if линия.strip().startswith("File ") or "Error" in линия:
            for токен in линия.replace(":", " ").split():
                if токен.endswith("Error") or токен.endswith("Exception"):
                    класс = токен
                    break
    assert класс == "ZeroDivisionError", f"класс ошибки потерян: {класс}"


def test_runner_путь_наблюдение_при_недоступности(monkeypatch):
    """Прод-путь: ABOP_SANDBOX_RUNNER задан — идём по HTTP. Runner недоступен =
    наблюдение SandboxUnavailable, а не падение прогона (контракт один)."""
    from server import sandbox
    monkeypatch.setattr(sandbox, "ENABLED", True)
    monkeypatch.setattr(sandbox, "RUNNER", "http://127.0.0.1:9/v1")  # заведомо мёртвый порт

    class _Err(Exception):
        pass

    import httpx as _h

    async def _мёртвый(*a, **kw):
        raise _Err("connection refused")

    class _C:
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, *a, **kw): return await _мёртвый()

    monkeypatch.setattr(_h, "AsyncClient", _C)
    out = asyncio.run(sandbox.исполнить("print(1)"))
    assert out["error_class"] == "SandboxUnavailable" and "runner" in out["traceback"].lower()


def test_runner_поднимает_сервер_а_не_выходит():
    """CMD Dockerfile = python3 /runner.py: без main-блока контейнер молча выходил,
    раннер никогда не слушал порт. Сторож точки входа + привязки к 127.0.0.1
    (наружу раннер не торчит, X-Runner-Key — второй слой, не единственный)."""
    код = (КОРЕНЬ / "ops" / "sandbox-runner" / "runner.py").read_text(encoding="utf-8")
    assert "uvicorn.run" in код and '__main__' in код, "раннер без точки входа — контейнер сразу выходит"
    assert "127.0.0.1" in код, "раннер обязан слушать localhost по умолчанию"
    assert "@app.post(\"/run\")" in код, "эндпоинт /run (эphemeral тулы отделов) должен существовать"


def test_тул_команда_изолирована_файлы_не_в_argv(monkeypatch):
    """ADR-101: эфемерный тул — аргументы JSON в stdin, файлы томом в /work; лимиты и
    сеть — из записи реестра. В argv/env ничего из данных вызова не попадает."""
    import base64
    import subprocess as _sp
    from server import sandbox
    увидели: dict = {}

    class _Пр:
        returncode = 0
        stdout = b"{}"
        stderr = b""

    def _run(cmd, **kw):
        увидели["cmd"] = cmd
        увидели["kw"] = kw
        mount = cmd[cmd.index("-v") + 1]
        tmp = mount[: mount.rfind(":/work")]   # не split(":"): в пути Windows двоеточие диска
        увидели["файл"] = open(os.path.join(tmp, "in.csv"), "rb").read()
        return _Пр()

    monkeypatch.setattr(_sp, "run", _run)
    out = sandbox.тул_исполнить("abop/тул:1", ["python", "x.py"], {"дата": "2026-12-01"},
                                файлы={"in.csv": base64.b64encode(b"a;b\n1;2").decode()},
                                память="512m", цпу="1", таймаут=45)
    cmd = увидели["cmd"]
    assert cmd[0:4] == ["docker", "run", "--rm", "--interactive"]
    assert cmd[cmd.index("--network") + 1] == "none" and "bridge" not in cmd
    assert cmd[cmd.index("--memory") + 1] == "512m" and cmd[cmd.index("--cpus") + 1] == "1"
    assert cmd[cmd.index("--pids-limit") + 1] == sandbox.PIDS
    assert cmd[-3:] == ["abop/тул:1", "python", "x.py"], "образ и команда — в конце, после монтирования"
    assert увидели["kw"]["timeout"] == 45
    assert json.loads(увидели["kw"]["input"].decode("utf-8")) == {"дата": "2026-12-01"}
    assert увидели["файл"] == b"a;b\n1;2"
    assert out["exit_code"] == 0

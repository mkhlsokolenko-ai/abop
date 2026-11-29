# -*- coding: utf-8 -*-
"""Песочница исполнения произвольного кода (FR-6, ADR-090).

Бэклог #3 прямо называет риск: произвольные расчёты сегодня — это exec() в процессе
API под кредами пользователя (с Identity Map это RCE). Здесь — docker-бэкенд по
контракту SWE-ReX-стиля: разовое исполнение и сессии с файлами в рабочей папке,
ошибки как данные (класс + traceback), тайм-аут и код возврата — решения вызывающего.

Границы (NFR-1): сеть выключена, файлы хоста недоступны, память и pids лимитированы.
Whitelisted-расчёты (compute.py) остаются быстрым путём — песочница для того, чего
в наборе нет (pandas/numpy и прочее). Флаг ABOP_SANDBOX: пусто — тул честно говорит,
что песочница не включена; без docker тул отказывает, а не падает.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import time

ENABLED = os.getenv("ABOP_SANDBOX", "0").strip().lower() not in ("0", "", "нет", "off", "false")
# Прод: HTTP-runner (ADR-090) — API-контейнер не получает docker-socket. Пусто →
# локальный docker (dev/тесты). Секрет общий: ABOP_RUNNER_KEY.
RUNNER = os.getenv("ABOP_SANDBOX_RUNNER", "").strip().rstrip("/")
RUNNER_KEY = os.getenv("ABOP_RUNNER_KEY", "")
IMAGE = os.getenv("ABOP_SANDBOX_IMAGE", "python:3.11-slim")
MEM = os.getenv("ABOP_SANDBOX_MEM", "512m")
CPUS = os.getenv("ABOP_SANDBOX_CPUS", "1")
PIDS = os.getenv("ABOP_SANDBOX_PIDS", "128")
TIMEOUT = max(5, int(os.getenv("ABOP_SANDBOX_TIMEOUT", "60")))

def docker_есть() -> bool:
    return bool(shutil.which("docker"))


def _статус() -> dict:
    return {"включена": ENABLED and docker_есть(), "флаг": ENABLED,
            "docker": docker_есть(), "образ": IMAGE, "память": MEM, "cpu": CPUS,
            "тайм-аут": TIMEOUT}


def _собрать_команду(каталог: str) -> list[str]:
    """docker run --rm --network none с лимитами; код — файлом в рабочей папке,
    не аргументом (в argv он виден в ps и режется длиной)."""
    return ["docker", "run", "--rm", "--network", "none",
            "--memory", MEM, "--cpus", CPUS, "--pids-limit", PIDS,
            "-v", f"{каталог}:/work", "-w", "/work", IMAGE,
            "python", "-I", "/work/main.py"]


async def исполнить(код: str, *, файлы: dict[str, str] | None = None,
                    таймаут: int | None = None) -> dict:
    """Исполнить код в изолированном контейнере. Возвращает данные, не исключения:

    {stdout, stderr, exit_code, секунд} | {error_class, traceback, exit_code, секунд}
    Ошибка исполнения — тоже наблюдение навыка, а не падение прогона.
    """
    if not ENABLED:
        return {"error_class": "SandboxDisabled",
                "traceback": "песочница не включена (ABOP_SANDBOX); whitelisted-расчёты — тул compute",
                "exit_code": 511, "секунд": 0}
    # Прод-путь: HTTP-runner (API без docker-socket). Наблюдение — те же данные,
    # что и у локального docker: контракт один, исполнитель — настройкой.
    if RUNNER:
        import httpx as _httpx
        заголовки = {"X-Runner-Key": RUNNER_KEY} if RUNNER_KEY else {}
        try:
            async with _httpx.AsyncClient(timeout=max(5, min(таймаут or TIMEOUT, 300)) + 10) as c:
                r = await c.post(RUNNER + "/exec", headers=заголовки,
                                 json={"код": код, "файлы": файлы or {}, "таймаут": таймаут})
            if r.status_code == 200:
                return r.json()
            return {"error_class": "SandboxRunnerError",
                    "traceback": f"runner ответил {r.status_code}: {r.text[:200]}",
                    "exit_code": 511, "секунд": 0}
        except Exception as ex:  # noqa: BLE001 — runner недоступен = наблюдение, не падение
            return {"error_class": "SandboxUnavailable",
                    "traceback": f"runner недоступен: {type(ex).__name__}: {str(ex)[:120]}",
                    "exit_code": 511, "секунд": 0}
    if not docker_есть():
        return {"error_class": "SandboxUnavailable",
                "traceback": "docker недоступен в контейнере API — песочница не может исполнять",
                "exit_code": 511, "секунд": 0}
    тайм = max(5, min(таймаут or TIMEOUT, 300))
    tmp = tempfile.mkdtemp(prefix="abop-sandbox-")
    try:
        main = (файлы or {}).get("__main__") or код
        with open(os.path.join(tmp, "main.py"), "w", encoding="utf-8") as f:
            f.write(str(main or ""))
        for имя, текст in (файлы or {}).items():
            if имя == "__main__":
                continue
            with open(os.path.join(tmp, str(имя)), "w", encoding="utf-8") as f:
                f.write(str(текст or ""))
        t0 = time.monotonic()
        cmd = _собрать_команду(tmp)
        try:
            p = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                out, err = await asyncio.wait_for(p.communicate(), timeout=тайм)
            except asyncio.TimeoutError:
                try:
                    p.kill()
                except ProcessLookupError:
                    pass
                return {"error_class": "SandboxTimeout", "traceback": f"превышен тайм-аут {тайм} с",
                        "exit_code": 511, "секунд": round(time.monotonic() - t0, 1)}
        except FileNotFoundError as ex:
            return {"error_class": "SandboxUnavailable", "traceback": f"docker не найден: {ex}",
                    "exit_code": 511, "секунд": 0}
        сек = round(time.monotonic() - t0, 1)
        stdout = out.decode("utf-8", errors="replace")
        stderr = err.decode("utf-8", errors="replace")
        if p.returncode == 0:
            return {"stdout": stdout[:16000], "stderr": stderr[:2000] if stderr.strip() else "",
                    "exit_code": 0, "секунд": сек}
        # ошибка исполнения — класс и traceback данными (SWE-ReX exception-transfer)
        класс = "ExecutionError"
        for линия in stderr.splitlines():
            if линия.strip().startswith("File ") or "Error" in линия:
                for токен in линия.replace(":", " ").split():
                    if токен.endswith("Error") or токен.endswith("Exception"):
                        класс = токен
                        break
        return {"error_class": класс, "traceback": stderr[:4000], "exit_code": p.returncode,
                "секунд": сек, "stdout": stdout[:4000]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

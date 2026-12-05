# -*- coding: utf-8 -*-
"""Песочница исполнения произвольного кода (FR-6, ADR-090).

Бэклог #3 прямо называет риск: произвольные расчёты сегодня — это exec() в процессе
API под кредами пользователя (с Identity Map это RCE). Здесь — docker-бэкенд по
контракту SWE-ReX-стиля: разовое исполнение и сессии с файлами в рабочей папке,
ошибки как данные (класс + traceback), тайм-аут и код возврата — решения вызывающего.

Границы (NFR-1): сеть выключена, файлы хоста недоступны, память и pids лимитированы.
Whitelisted-расчёты (compute.py) остаются быстрым путём — песочница для того, чего
в наборе нет (pandas/numpy и прочее). Песочница включена ПО УМОЛЧАНИЮ (05.12, P0-2):
чистая установка не исполняет код в процессе API. ABOP_SANDBOX=0 — осознанное выключение;
без docker/раннера тул отказывает данными, а не падает.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager

# P0-2: включена по умолчанию; выключение — явный ABOP_SANDBOX=0.
ENABLED = os.getenv("ABOP_SANDBOX", "1").strip().lower() not in ("0", "", "нет", "off", "false")
# Прод: HTTP-runner (ADR-090) — API-контейнер не получает docker-socket. Пусто →
# локальный docker (dev/тесты). Секрет общий: ABOP_RUNNER_KEY.
RUNNER = os.getenv("ABOP_SANDBOX_RUNNER", "").strip().rstrip("/")
RUNNER_KEY = os.getenv("ABOP_RUNNER_KEY", "")
IMAGE = os.getenv("ABOP_SANDBOX_IMAGE", "python:3.11-slim")
MEM = os.getenv("ABOP_SANDBOX_MEM", "512m")
CPUS = os.getenv("ABOP_SANDBOX_CPUS", "1")
PIDS = os.getenv("ABOP_SANDBOX_PIDS", "128")
TIMEOUT = max(5, int(os.getenv("ABOP_SANDBOX_TIMEOUT", "60")))

# Квота параллелизма (срез 3): все исполнения — разовые, сессии, тулы — это контейнеры
# ОДНОГО докер-хоста. Счётчик в процессе API (прод — один воркер): отказ по квоте —
# данные (SandboxQuota), вызывающий повторяет шаг, а не роняет прогон.
ПАРАЛЛЕЛЬ = max(1, int(os.getenv("ABOP_SANDBOX_PARALLEL", "4") or 4))
_занято = 0
_замок = threading.Lock()

# Срез 4: секреты тулов — значения живут у раннера, API передаёт только имена.
# Локально (dev) — свой каталог, контракт тот же: нет файла = отказ fail-closed.
СЕКРЕТЫ_КАТ = os.getenv("ABOP_SANDBOX_SECRETS_DIR", "")
РЕ_ИМЕНИ_СЕКРЕТА = re.compile(r"^[A-Za-zА-Яа-яЁё0-9._-]{1,64}$")   # имя файла, не путь


def занять_слот() -> bool:
    global _занято
    with _замок:
        if _занято >= ПАРАЛЛЕЛЬ:
            return False
        _занято += 1
        return True


def освободить_слот() -> None:
    global _занято
    with _замок:
        _занято = max(0, _занято - 1)


@contextmanager
def слот():
    """Занять слот исполнения; yield говорит, получилось ли (нет — отказ данными)."""
    if not занять_слот():
        yield False
        return
    try:
        yield True
    finally:
        освободить_слот()


def _квота() -> dict:
    return {"error_class": "SandboxQuota",
            "traceback": f"занято {ПАРАЛЛЕЛЬ} из {ПАРАЛЛЕЛЬ} слотов исполнения — "
                         "подождите и повторите", "exit_code": 511, "секунд": 0}


def чистое_имя(имя) -> str | None:
    """Имя файла вызова без выхода из рабочей папки: '..'-сегменты и абсолютные пути —
    мимо. Имена приходит от модели, а пишем мы их на диск (локально — на машине API)."""
    н = str(имя or "").replace("\\", "/").strip("/")
    if not н or ".." in н.split("/"):
        return None
    return н


def класс_ошибки(stderr: str) -> str:
    """Класс ошибки исполнения из traceback — наблюдение данными (SWE-ReX)."""
    класс = "ExecutionError"
    for линия in str(stderr or "").splitlines():
        if линия.strip().startswith("File ") or "Error" in линия:
            for токен in линия.replace(":", " ").split():
                if токен.endswith("Error") or токен.endswith("Exception"):
                    класс = токен
                    break
    return класс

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
                "traceback": "песочница выключена (ABOP_SANDBOX=0); whitelisted-расчёты — тул compute",
                "exit_code": 511, "секунд": 0}
    with слот() as есть_место:
        if not есть_место:
            return _квота()
        return await _исполнить_в_слоте(код, файлы=файлы, таймаут=таймаут)


async def _исполнить_в_слоте(код: str, *, файлы: dict[str, str] | None = None,
                             таймаут: int | None = None) -> dict:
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
        отклонены = []
        for имя, текст in (файлы or {}).items():
            if имя == "__main__":
                continue
            н = чистое_имя(имя)
            if н is None:      # имя рвётся из рабочей папки — не пишем и честно сообщаем
                отклонены.append(str(имя))
                continue
            with open(os.path.join(tmp, н), "w", encoding="utf-8") as f:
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
        return {"error_class": класс_ошибки(stderr), "traceback": stderr[:4000],
                "exit_code": p.returncode, "секунд": сек, "stdout": stdout[:4000]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


ВЫХ_КАТ = "out"                       # контракт тулов: выходные файлы — в /work/out
ВЫХ_КАП_ФАЙЛ = 5 * 1024 * 1024        # один файл
ВЫХ_КАП_ВСЕГО = 8 * 1024 * 1024       # все файлы вызова


def _выход_файлы(корень: str) -> dict:
    """Файлы результата из рабочей папки: {имя: base64}. Превышшие кап — имя со значением
    None (факт есть, содержимого нет): тула просят положить большие файлы в Data Plane
    по частям, молча терять результат нельзя. Ходим и в подпапки: распаковка архивов
    кладёт содержимое в out/<архив>/… — иначе результат возвращал бы только имена."""
    out: dict = {}
    всего = 0
    if not os.path.isdir(корень):
        return out
    плоско = sorted(os.path.relpath(os.path.join(дир, имя), корень).replace(os.sep, "/")
                    for дир, _, имена in os.walk(корень) for имя in имена)
    for отн in плоско:
        путь = os.path.join(корень, отн)
        размер = os.path.getsize(путь)
        if размер > ВЫХ_КАП_ФАЙЛ or всего + размер > ВЫХ_КАП_ВСЕГО:
            out[отн] = None
            continue
        всего += размер
        with open(путь, "rb") as f:
            out[отн] = base64.b64encode(f.read()).decode("ascii")
    return out


def _секреты_в_env(имена: list) -> str | dict:
    """Имена секретов из записи тулa → временный env-файл для docker run --env-file
    (значения не в argv и не в журнале). Значения API не знает и не узнает: у раннера
    их подкладывает раннер, локально — этот каталог (ABOP_SANDBOX_SECRETS_DIR, dev).
    Нет каталога/файла = отказ fail-closed, тул не поднимается."""
    if not СЕКРЕТЫ_КАТ:
        return {"error_class": "SecretMissing",
                "traceback": "локальный каталог секретов не задан (ABOP_SANDBOX_SECRETS_DIR) — "
                             "секреты тулов доступны через раннер", "exit_code": 511, "секунд": 0}
    строки: list[str] = []
    for имя in (имена or []):
        if not РЕ_ИМЕНИ_СЕКРЕТА.match(str(имя or "")) or ".." in str(имя):
            return {"error_class": "SecretMissing", "traceback": f"плохое имя секрета «{имя}»",
                    "exit_code": 511, "секунд": 0}
        путь = os.path.join(СЕКРЕТЫ_КАТ, str(имя))
        if not os.path.isfile(путь):
            return {"error_class": "SecretMissing",
                    "traceback": f"секрета «{имя}» нет в {СЕКРЕТЫ_КАТ} (файл KEY=VALUE кладёт владелец)",
                    "exit_code": 511, "секунд": 0}
        with open(путь, encoding="utf-8") as f:
            строки += [л.strip() for л in f if л.strip() and not л.lstrip().startswith("#")]
    fd, env_файл = tempfile.mkstemp(prefix="abop-env-", suffix=".env")
    os.write(fd, "\n".join(строки).encode("utf-8"))
    os.close(fd)
    os.chmod(env_файл, 0o600)
    return env_файл


def тул_исполнить(образ: str, команда: list, вход: dict | None = None, *,
                  файлы: dict[str, str] | None = None, сеть: bool | str = False,
                  домены: list | None = None, секреты: list | None = None,
                  память: str = "256m", цпу: str = "0.5",
                  таймаут: int = 60) -> dict:
    """Эфемерный docker-тул отдела (ADR-101: раннер — единый исполнитель). Контейнер
    умирает после ответа; аргументы — JSON в stdin (не в argv/env); файлы — base64 в
    рабочую папку; выходные тул кладёт в /work/out. Контракт наблюдений — как у
    исполнить(): ошибки данными (error_class + traceback + exit_code), не исключения.

    Образ и команда — из записи реестра `тул` (данные, пишет методолог), не из args
    модели: произвольный запуск контейнера моделью невозможен по построению.

    Срез 4: `секреты` — имена из записи тулa (значения подкладывает исполнитель в env
    контейнера, модель их не видит); `сеть` — False | True (egress по `доменам`) |
    "bridge" (полный, осознанное исключение записи).
    """
    if not занять_слот():
        return _квота()
    try:
        return _тул_в_слоте(образ, команда, вход, файлы=файлы, сеть=сеть,
                            домены=домены, секреты=секреты,
                            память=память, цпу=цпу, таймаут=таймаут)
    finally:
        освободить_слот()


def _тул_в_слоте(образ: str, команда: list, вход: dict | None = None, *,
                 файлы: dict[str, str] | None = None, сеть: bool | str = False,
                 домены: list | None = None, секреты: list | None = None,
                 память: str = "256m", цпу: str = "0.5",
                 таймаут: int = 60) -> dict:
    список_доменов = [str(д) for д in (домены or [])]
    имена_секретов = [str(s) for s in (секреты or [])]
    if (сеть is True or (isinstance(сеть, str) and сеть.strip().lower() == "true")) \
            and not список_доменов:
        return {"error_class": "NetworkPolicy",
                "traceback": "сеть=true требует домены в записи тулa — egress пропускает "
                             "только домены из записи, «всё наружу» это сеть:\"bridge\"",
                "exit_code": 511, "секунд": 0}
    if RUNNER:
        import httpx as _httpx
        заголовки = {"X-Runner-Key": RUNNER_KEY} if RUNNER_KEY else {}
        try:
            with _httpx.Client(timeout=max(5, min(таймаут, 300)) + 10) as c:
                r = c.post(RUNNER + "/run", headers=заголовки,
                           json={"образ": str(образ), "команда": [str(x) for x in команда or []],
                                 "вход": вход or {}, "файлы": файлы or {}, "сеть": сеть,
                                 "домены": список_доменов, "секреты": имена_секретов,
                                 "память": str(память), "цпу": str(цпу), "таймаут": int(таймаут)})
            if r.status_code == 200:
                return r.json()
            return {"error_class": "SandboxRunnerError",
                    "traceback": f"runner ответил {r.status_code}: {r.text[:200]}",
                    "exit_code": 511, "секунд": 0}
        except Exception as ex:  # noqa: BLE001 — runner недоступен = отказ среды, не тулa
            return {"error_class": "SandboxUnavailable",
                    "traceback": f"runner недоступен: {type(ex).__name__}: {str(ex)[:120]}",
                    "exit_code": 511, "секунд": 0}
    if (сеть is True or (isinstance(сеть, str) and сеть.strip().lower() == "true")):
        # egress-whitelist (squid per-call) поднимает раннер; локальный путь это dev-
        # среда без периметра — честный отказ, а не «выполню без whitelist»
        return {"error_class": "NetworkPolicy",
                "traceback": "egress-сеть (сеть:true + домены) поднимает раннер — "
                             "локально укажите ABOP_SANDBOX_RUNNER или тестируйте с сеть:\"bridge\"",
                "exit_code": 511, "секунд": 0}
    env_файл = ""
    if имена_секретов:
        от = _секреты_в_env(имена_секретов)
        if not isinstance(от, str):
            return от
        env_файл = от
    тайм = max(5, min(int(таймаут) or 60, 300))
    tmp = tempfile.mkdtemp(prefix="abop-tool-")
    try:
        отклонены = []
        for имя, b64 in (файлы or {}).items():
            н = чистое_имя(имя)
            if н is None:      # имя рвётся из рабочей папки — не пишем и честно сообщаем
                отклонены.append(str(имя))
                continue
            with open(os.path.join(tmp, н), "wb") as f:
                f.write(base64.b64decode(str(b64 or "")))
        os.makedirs(os.path.join(tmp, ВЫХ_КАТ), exist_ok=True)
        cmd = ["docker", "run", "--rm", "--interactive",
               "--memory", str(память), "--cpus", str(цпу), "--pids-limit", PIDS,
               "-v", f"{tmp}:/work", "-w", "/work"]
        if env_файл:
            cmd += ["--env-file", env_файл]
        cmd += ["--network", "bridge" if сеть else "none",
                str(образ)] + [str(c) for c in (команда or [])]
        t0 = time.monotonic()
        try:
            пр = subprocess.run(cmd, input=json.dumps(вход or {}, ensure_ascii=False).encode("utf-8"),
                                capture_output=True, timeout=тайм)
        except subprocess.TimeoutExpired:
            return {"error_class": "SandboxTimeout",
                    "traceback": f"тул не ответил за {тайм} с", "exit_code": 511,
                    "секунд": round(time.monotonic() - t0, 1)}
        except FileNotFoundError as ex:
            return {"error_class": "SandboxUnavailable",
                    "traceback": f"docker недоступен в этой среде — тул подъять нельзя (это отказ среды, не тулa): {ex}",
                    "exit_code": 511, "секунд": 0}
        сек = round(time.monotonic() - t0, 1)
        файлы_выход = _выход_файлы(os.path.join(tmp, ВЫХ_КАТ))
        stdout = (пр.stdout or b"").decode("utf-8", errors="replace")
        stderr = (пр.stderr or b"").decode("utf-8", errors="replace")
        if пр.returncode == 0:
            return {"stdout": stdout[:16000], "stderr": stderr[:2000] if stderr.strip() else "",
                    "exit_code": 0, "секунд": сек, "файлы": файлы_выход,
                    **({"отклонены": отклонены} if отклонены else {})}
        return {"error_class": класс_ошибки(stderr), "traceback": stderr[:4000],
                "exit_code": пр.returncode, "секунд": сек, "stdout": stdout[:4000],
                **({"отклонены": отклонены} if отклонены else {})}
    finally:
        if env_файл:
            try:
                os.remove(env_файл)
            except OSError:
                pass
        shutil.rmtree(tmp, ignore_errors=True)

# -*- coding: utf-8 -*-
"""Сессии песочницы (ADR-101, срез 3): /work живёт МЕЖДУ шагами.

Разовое исполнение (sandbox.исполнить) теряет папку с ответом — каждый шаг начинался
с чистого /tmp. Для многошаговой работы (разобрать файл → посчитать → собрать отчёт)
это заставляло модель гонять файлы через base64 в собственном контексте. Сессия —
том с именем: шаг пишет в /work, следующий шаг читает отт же, результаты копятся
в /work/out и забираются при закрытии.

Жизненный цикл: открыть → исполнить×N → закрыть. Хранение:
  прод    — docker-том на раннере (у API нет сокета), /session/* у раннера;
  локально — папка на диске API (docker есть под рукой, том не нужен).
Контракт данных один: отказы — {error_class, traceback, exit_code}, не исключения.

Сессия — запись сущности `сессия` в Data Plane: отдел (ABAC как у артефактов —
чужой несуществует), владелец, истекает_в (TTL скользящий: каждый шаг отодвигает),
статус. Протухшие закрывает ЖНЕЦ: файлы из /work/out уходят в сущность `артефакт`
(_арт.сохранить), сессия помечается закрытой — урожай не теряется, даже если
владелец ушёл, не попрощавшись.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

from . import sandbox
from .config import settings

СУЩНОСТЬ = "сессия"

TTL_СЕК = max(300, int(os.getenv("ABOP_SANDBOX_SESSION_TTL", "3600") or 3600))
TTL_МАКС = max(TTL_СЕК, int(os.getenv("ABOP_SANDBOX_SESSION_TTL_MAX", "86400") or 86400))
ДЕП_ЛИМИТ = max(1, int(os.getenv("ABOP_SANDBOX_SESSIONS_DEPT", "4") or 4))
ЛИМИТ = max(ДЕП_ЛИМИТ, int(os.getenv("ABOP_SANDBOX_SESSIONS", "16") or 16))

# локальный путь: сессия = папка (том тут не нужен, docker монтирует папку как /work)
_КОРЕНЬ = os.getenv("ABOP_SANDBOX_SESSION_DIR", "") or os.path.join(
    tempfile.gettempdir(), "abop-sessions")


def _отказ(класс: str, текст: str) -> dict:
    return {"error_class": класс, "traceback": текст, "exit_code": 511, "секунд": 0}


def _чистое_имя(имя: str) -> str | None:
    """Имя файла вызова без выхода из /work: '..'-сегменты и абсолютные пути — мимо.
    Имена приходит от модели — писать по ним на диск раннера можно только после проверки."""
    н = str(имя or "").replace("\\", "/").strip("/")
    if not н or ".." in н.split("/"):
        return None
    return н


# ── запись в Data Plane ──────────────────────────────────────────────────────────────────────────

def _записать(rec: dict) -> dict:
    """Состояние сессии — новой версией той же записи (последняя версия не протухает).
    fetched_at в provenance — метка версии: без неё DISTINCT ON не отличит старую от новой."""
    from . import dataplane_records as dr
    rec = dict(rec)
    rec["provenance"] = {"fetched_at": time.time(), "recipe": "сессия"}
    rec.setdefault("ttl_sec", 30 * 86400)
    dr.append(СУЩНОСТЬ, [rec])
    return rec


def _получить(ид: str) -> dict | None:
    from . import dataplane_records as dr
    return dr.get(СУЩНОСТЬ, str(ид or "").strip())


def _открытые(отдел: str = "") -> list[dict]:
    from . import dataplane_records as dr
    ряд = [r for r in dr.query(СУЩНОСТЬ, {"статус": "открытая"}, None, 500)
           if str(r.get("статус")) == "открытая"]
    if отдел:
        ряд = [r for r in ряд if str(r.get("отдел") or "общий") == str(отдел)]
    return ряд


def _доступна(rec: dict, отдел_читателя: str) -> bool:
    """ABAC как у артефактов: общая сессия видна всем, чужого отдела — НЕ СУЩЕСТВУЕТ."""
    отдел = str(rec.get("отдел") or "общий")
    читатель = str(отдел_читателя or "").strip()
    return отдел == "общий" or читатель in (отдел, "*")


# ── исполнитель: раннер (прод) / локально ─────────────────────────────────────────────────────────

def _раннер(путь: str, данные: dict) -> dict:
    """POST к раннеру с ключом. Ошибки транспорта — данными (контракт песочницы)."""
    import httpx as _httpx
    заголовки = {"X-Runner-Key": sandbox.RUNNER_KEY} if sandbox.RUNNER_KEY else {}
    try:
        with _httpx.Client(timeout=320) as c:
            r = c.post(sandbox.RUNNER + путь, headers=заголовки, json=данные)
        return r.json() if r.status_code == 200 else \
            {"error_class": "SandboxRunnerError",
             "traceback": f"раннер ответил {r.status_code}: {r.text[:200]}", "exit_code": 511, "секунд": 0}
    except Exception as ex:  # noqa: BLE001 — недоступность раннера = отказ среды, не падение
        return {"error_class": "SandboxUnavailable",
                "traceback": f"раннер недоступен: {type(ex).__name__}: {str(ex)[:120]}",
                "exit_code": 511, "секунд": 0}


# ── жизненный цикл ────────────────────────────────────────────────────────────────────────────────

def открыть(*, отдел: str, владелец: str, прогон: str = "", ttl_sec: int | None = None) -> dict:
    """Новая сессия. Квоты: отдел ≤ ДЕП_ЛИМИТ открытых, всего ≤ ЛИМИТ — сессии это
    долгоживущий ресурс одного докер-хоста, отказ по квоте — данные, не исключение."""
    if not sandbox.ENABLED:
        return _отказ("SandboxDisabled", "песочница выключена (ABOP_SANDBOX=0)")
    свои = [r for r in _открытые() if str(r.get("отдел") or "общий") == str(отдел or "общий")]
    if len(свои) >= ДЕП_ЛИМИТ:
        return _отказ("SessionQuota", f"у отдела «{отдел}» уже {len(свои)} открытых сессий "
                                      f"(лимит {ДЕП_ЛИМИТ}) — закройте лишнюю (sandbox_close) и повторите")
    if len(_открытые()) >= ЛИМИТ:
        return _отказ("SessionQuota", f"открыто {ЛИМИТ} сессий — предел установки; закройте свободные")
    ttl = max(300, min(int(ttl_sec or TTL_СЕК), TTL_МАКС))
    ид = "sbx-" + uuid.uuid4().hex[:10]
    if sandbox.RUNNER:
        вых = _раннер("/session/open", {"session": ид, "ttl_sec": ttl})
        if вых.get("error_class"):
            return вых
    else:
        try:
            os.makedirs(os.path.join(_КОРЕНЬ, ид), exist_ok=True)
        except OSError as ex:
            return _отказ("SandboxUnavailable", f"не создать папку сессии: {ex}")
    rec = _записать({"id": ид, "отдел": str(отдел or "общий"), "владелец": str(владелец or ""),
                     "прогон": str(прогон or ""), "статус": "открытая", "шаги": 0,
                     "создано": time.time(), "истекает_в": time.time() + ttl, "ttl_sec": ttl})
    return {"сессия": ид, "истекает_в": rec["истекает_в"], "ttl_sec": ttl,
            "путь": "/work (файлы шагов сохраняются, результаты — в /work/out)"}


def исполнить(ид: str, *, код: str, файлы: dict | None = None,
              таймаут: int | None = None, отдел_читателя: str = "") -> dict:
    """Шаг сессии: тот же контракт данных, что у sandbox.исполнить. TTL скользящий —
    активная сессия не протухает, умирает только забытая."""
    rec = _получить(ид)
    if not rec or not _доступна(rec, отдел_читателя):
        return _отказ("SessionNotFound", f"сессии «{ид}» нет — она чужого отдела или закрыта")
    if str(rec.get("статус")) != "открытая":
        return _отказ("SessionClosed", f"сессия «{ид}» закрыта ({rec.get('причина') or 'владельцем'}) — откройте новую")
    if not sandbox.ENABLED:
        return _отказ("SandboxDisabled", "песочница выключена (ABOP_SANDBOX=0)")
    if not str(код or "").strip():
        return _отказ("ПустойКод", "пустой код — нечего исполнять")
    if not sandbox.занять_слот():
        return _отказ("SandboxQuota", f"занято {sandbox.ПАРАЛЛЕЛЬ} из {sandbox.ПАРАЛЛЕЛЬ} "
                                      "слотов исполнения — подождите и повторите шаг")
    отклонены = []
    чистые: dict = {}
    for имя, b64 in (файлы or {}).items():
        н = _чистое_имя(имя)
        if н is None:
            отклонены.append(str(имя))
        else:
            чистые[н] = str(b64 or "")
    try:
        if sandbox.RUNNER:
            вых = _раннер("/session/exec", {"session": str(ид), "код": str(код),
                                            "файлы": чистые, "таймаут": таймаут})
        else:
            вых = _локально_исполнить(str(ид), str(код), чистые, таймаут)
    finally:
        sandbox.освободить_слот()
    if отклонены:
        вых["отклонены_файлы"] = отклонены
    # TTL скользящий: шаг отодвигает срок; шаги — счётчик для журнала
    _записать({**rec, "шаги": int(rec.get("шаги") or 0) + 1,
               "истекает_в": time.time() + int(rec.get("ttl_sec") or TTL_СЕК)})
    return вых


def закрыть(ид: str, *, отдел_читателя: str = "", причина: str = "") -> dict:
    """Закрыть сессию: /work/out → сущность `артефакт` (карточки в ответе), том/папка — в утиль.
    Идемпотентность: закрытая закрывается без ошибки, урожая у неё уже нет."""
    rec = _получить(ид)
    if not rec or not _доступна(rec, отдел_читателя):
        return _отказ("SessionNotFound", f"сессии «{ид}» нет — она чужого отдела или закрыта")
    if str(rec.get("статус")) != "открытая":
        return {"сессия": str(ид), "статус": "уже закрыта", "артефакты": [], "потеряны": []}
    if sandbox.RUNNER:
        вых = _раннер("/session/close", {"session": str(ид)})
        if вых.get("error_class") in ("SandboxUnavailable", "SandboxRunnerError"):
            return вых   # среда не готова: сессия остаётся открытой, жнец попробует снова
        файлы = dict(вых.get("файлы") or {})
        как = str(вых.get("как") or "закрыта")
    else:
        файлы, как = _локально_закрыть(str(ид))
    карточки, потеряны = [], []
    if файлы:
        from . import artifacts as _арт
        сохр = _арт.сохранить(файлы, отдел=str(rec.get("отдел") or "общий"), тул="сессия",
                              прогон=str(rec.get("прогон") or ""), actor=str(rec.get("владелец") or ""))
        карточки, потеряны = сохр["артефакты"], сохр["потеряны"]
    _записать({**rec, "статус": "закрытая", "закрыта": time.time(),
               "причина": причина or "владельцем", "шаги": int(rec.get("шаги") or 0)})
    return {"сессия": str(ид), "статус": "закрыта", "как": как,
            "артефакты": карточки, "потеряны": потеряны}


def список(отдел: str = "", предел: int = 20) -> list[dict]:
    """Открытые сессии, видимые отделу (жнец и отладка; для модели — через инструмент)."""
    ряд = []
    for r in _открытые():
        if not _доступна(r, отдел):
            continue
        ряд.append({k: r.get(k) for k in ("id", "отдел", "владелец", "прогон", "шаги", "истекает_в")})
    return ряд[:max(1, int(предел or 20))]


# ── локальный исполнитель (docker на машине разработки) ───────────────────────────────────────────

def _локально_исполнить(ид: str, код: str, файлы: dict, таймаут: int | None) -> dict:
    папка = os.path.join(_КОРЕНЬ, ид)
    if not os.path.isdir(папка):
        return _отказ("SessionNotFound", f"папки сессии «{ид}» нет (перезапуск API?)")
    тайм = max(5, min(int(таймаут or sandbox.TIMEOUT), 300))
    t0 = time.monotonic()
    try:
        with open(os.path.join(папка, "main.py"), "w", encoding="utf-8") as f:
            f.write(str(код))
        for имя, b64 in (файлы or {}).items():
            with open(os.path.join(папка, имя), "wb") as f:
                f.write(base64.b64decode(str(b64 or "")))
        cmd = ["docker", "run", "--rm", "--network", "none",
               "--memory", sandbox.MEM, "--cpus", sandbox.CPUS, "--pids-limit", sandbox.PIDS,
               "-v", f"{папка}:/work", "-w", "/work", sandbox.IMAGE,
               "python", "-I", "/work/main.py"]
        пр = subprocess.run(cmd, capture_output=True, timeout=тайм)
    except subprocess.TimeoutExpired:
        return _отказ("SandboxTimeout", f"шаг не ответил за {тайм} с")
    except FileNotFoundError as ex:
        return _отказ("SandboxUnavailable", f"docker недоступен: {ex}")
    сек = round(time.monotonic() - t0, 1)
    stdout = (пр.stdout or b"").decode("utf-8", errors="replace")
    stderr = (пр.stderr or b"").decode("utf-8", errors="replace")
    if пр.returncode == 0:
        return {"stdout": stdout[:16000], "stderr": stderr[:2000] if stderr.strip() else "",
                "exit_code": 0, "секунд": сек}
    return {"error_class": sandbox.класс_ошибки(stderr), "traceback": stderr[:4000],
            "exit_code": пр.returncode, "секунд": сек, "stdout": stdout[:4000]}


def _локально_закрыть(ид: str) -> tuple[dict, str]:
    """Урожай локальной сессии читается с диска напрямую — контейнер не нужен."""
    папка = os.path.join(_КОРЕНЬ, ид)
    out = os.path.join(папка, "out")
    файлы = sandbox._выход_файлы(out) if os.path.isdir(out) else {}
    shutil.rmtree(папка, ignore_errors=True)
    return файлы, "закрыта"


# ── жнец ──────────────────────────────────────────────────────────────────────────────────────────

def жнец_раз() -> int:
    """Закрыть протухшие сессии. Файлы — в артефакты (урожай не теряется), запись — закрытая
    с причиной «ttl». Возвращает число закрытых — цикл пишет его в журнал только когда >0."""
    закрыто = 0
    for rec in _открытые():
        if float(rec.get("истекает_в") or 0) > time.time():
            continue
        вых = закрыть(str(rec.get("id")), отдел_читателя=str(rec.get("отдел") or "общий"), причина="ttl")
        if str(вых.get("статус")) in ("закрыта", "уже закрыта"):
            закрыто += 1
            from . import observability as _obs
            _obs.log_event("info", "sessions.reaped", session=rec.get("id"),
                           отдел=rec.get("отдел"), шагов=rec.get("шаги") or 0,
                           артефакты=len(вых.get("артефакты") or []),
                           как=вых.get("как") or "")
    return закрыто


async def жнец_loop(период: int = 60) -> None:  # pragma: no cover — цикл фоновый
    while True:
        await asyncio.sleep(период)
        try:
            n = await asyncio.to_thread(жнец_раз)
            if n:
                from . import observability as _obs
                _obs.log_event("info", "sessions.reaper_pass", closed=n)
        except asyncio.CancelledError:
            raise
        except BaseException as ex:  # noqa: BLE001 — жнец не имеет права уронить API
            from . import observability as _obs
            _obs.log_event("warning", "sessions.reaper_failed", error=str(ex)[:200])

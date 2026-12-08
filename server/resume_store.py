# -*- coding: utf-8 -*-
"""Возобновление прогонов: resume-токен и eligibility (FR-11, ADR-096).

PRD: «прогон, переживший рестарт узла, возобновляется с resume-токена провайдера
и снапшота blackboard; токен и факт возобновления видны в RunMetrics. Гибернация
возможна только при eligibility: нет незакрытого Dispatch (FR-5), живых субагентов
и активной заявки HITL. При неприменимости токена — честный холодный старт».

Наш слой правды уже есть: run_parts_store хранит ГОТОВЫЕ ЧАСТИ прогона по заданию
(кэш попытки), run_queue.checkpoint — прогресс, blackboard — выводы ветвей. Здесь
добавляется недостающее:

1. eligibility: закрытые попытки (dispatch не active), нет awaiting_hitl, нет
   живых субагентов — иначе возобновление сломает чужую работу;
2. resume-токен последнего LLM-вызова: провайдер, где поддерживается (vLLM
   prefix-cache даёт почти бесплатное продолжение того же промпта), отдаёт
   маркер сессии; сохраняем с частией, валидируем при возврате;
3. факт и экономия — в RunMetrics: возобновился/нет, сколько частей спасено.
"""
from __future__ import annotations

import json
import os
import re

from . import run_queue

SCHEMA = """
CREATE TABLE IF NOT EXISTS run_resume (
    job_id     TEXT PRIMARY KEY,
    token      TEXT NOT NULL DEFAULT '',      -- маркер сессии провайдера (vLLM), если дал
    provider   TEXT NOT NULL DEFAULT '',
    model      TEXT NOT NULL DEFAULT '',
    parts      INT  NOT NULL DEFAULT 0,      -- сколько готовых частей на момент паузы
    saved_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    used       BOOLEAN NOT NULL DEFAULT FALSE,
    used_at    TIMESTAMPTZ,
    note       TEXT NOT NULL DEFAULT ''
);
"""

TOKEN_MAX = 256   # PRD: валидация (длина, размер, недопустимые символы)

# Фолбэк без Postgres: тот же вид данных, только в процессе (тесты, локальный запуск).
_MEM: dict[str, dict] = {}


def валиден_токен(токен: str) -> bool:
    """Токен — opaque-строка провайдера: длина и алфавит. PRD прямо требует
    валидацию: невалидный — честный холодный старт, а не падение посреди попытки."""
    т = str(токен or "").strip()
    return bool(т) and len(т) <= TOKEN_MAX and bool(re.fullmatch(r"[0-9A-Za-z._:/=-]+", т))


def _has_pg() -> bool:
    from .config import settings
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


async def сохранить(job_id: str, *, токен: str = "", provider: str = "", model: str = "",
                    частей: int = 0, note: str = "") -> bool:
    """Записать resume-токен на момент паузы. Токен не обязателен: без него
    возобновление всё равно спасает готовые части (это уже экономия)."""
    if not job_id:
        return False
    if токен and not валиден_токен(токен):
        токен = ""   # невалидный — не спасаем в базу, холодный старт честнее битого токена
    if not _has_pg():
        _MEM[job_id] = {"token": токен, "provider": provider[:60], "model": model[:80],
                        "parts": int(частей or 0), "used": False, "note": note[:200]}
        return True
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO run_resume(job_id, token, provider, model, parts, note) "
            "VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT (job_id) DO UPDATE SET "
            "token=EXCLUDED.token, provider=EXCLUDED.provider, model=EXCLUDED.model, "
            "parts=EXCLUDED.parts, note=EXCLUDED.note, saved_at=now(), used=FALSE, used_at=NULL",
            (job_id, токен, provider[:60], model[:80], int(частей or 0), note[:200]))
    return True


async def eligible(job_id: str, *, except_dispatch: str = "") -> dict:
    """Можно ли возобновлять: незакрытых попыток нет (FR-5), задание не ждёт HITL,
    активных субагентов нет (у нас субагенты = задания той же группы — считаем).

    `except_dispatch` — попытка, которая исполняет задание СЕЙЧАС. Её активный Dispatch
    не препятствие: она и есть продолжение. Без исключения правила отказывали бы в
    возобновлении ровно тому прогону, который его просит."""
    причины: list[str] = []
    j = await run_queue.get(job_id) or {}
    if not j:
        return {"можно": False, "почему": ["задания нет"]}
    if j.get("status") == "awaiting_hitl":
        причины.append("активная заявка HITL — возобновление сломало бы ожидание оператора")
    if j.get("group_id"):
        # живые субагенты той же группы: чужая работа не должна погибнуть в тени
        try:
            активные = await run_queue.list_jobs(None, limit=300)
            братья = [x for x in активные
                      if x.get("group_id") == j.get("group_id")
                      and x.get("status") in ("queued", "running", "awaiting_hitl")
                      and x.get("id") != job_id]
            if братья:
                причины.append(f"живых субагентов группы: {len(братья)}")
        except Exception:  # noqa: BLE001 — реестра нет — считаем пустым
            pass
    from . import run_queue as rq
    if getattr(rq, "FENCING", False):
        # незакрытая попытка: dispatch active у мёртвого задания — возобновление закроет чужое.
        # Своя текущая попытка исключается: продолжает как раз она.
        try:
            if not _has_pg():
                живых = sum(1 for d in rq._MEM_DISPATCHES.values()
                            if d.get("job_id") == job_id and d.get("status") == "active"
                            and d.get("dispatch_id") != except_dispatch)
            else:
                from .db import _conn
                async with _conn() as conn:
                    if except_dispatch:
                        cur = await conn.execute(
                            "SELECT count(*) FROM run_dispatches WHERE job_id=%s AND status='active' "
                            "AND dispatch_id<>%s", (job_id, except_dispatch))
                    else:
                        cur = await conn.execute(
                            "SELECT count(*) FROM run_dispatches WHERE job_id=%s AND status='active'", (job_id,))
                    живых = (await cur.fetchone())[0]
            if живых:
                причины.append(f"незакрытых попыток: {живых} (FR-5)")
        except Exception:  # noqa: BLE001
            pass
    return {"можно": not причины, "почему": причины}


async def взять(job_id: str) -> dict | None:
    """Достать сохранённое состояние (токен + счётчик частей). Одноразово не
    помечаем: попытки бывают повторные, а used — отметка факта, не замок."""
    if not _has_pg():
        r = _MEM.get(job_id)
        return dict(r) if r else None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT token, provider, model, parts, used FROM run_resume WHERE job_id=%s", (job_id,))
        r = await cur.fetchone()
    if not r:
        return None
    return {"token": r[0] or "", "provider": r[1] or "", "model": r[2] or "",
            "parts": int(r[3] or 0), "used": bool(r[4])}


async def отметить_использование(job_id: str) -> None:
    if not _has_pg():
        if job_id in _MEM:
            _MEM[job_id]["used"] = True
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute("UPDATE run_resume SET used=TRUE, used_at=now() WHERE job_id=%s", (job_id,))


def метрики_возобновления(часть: dict | None, спасено_частей: int,
                          причины: list[str] | None = None) -> dict:
    """Блок для RunMetrics: факт, экономия, честность деградации — словами.
    `причины` — почему eligibility не разрешил возобновление: готовые части были, но
    продолжать нельзя, и человек должен прочитать это, а не гадать по счёту."""
    часть = часть or {}
    токен = часть.get("token") or ""
    why = list(причины or [])
    return {"resume": {"продолжен": bool(токен or спасено_частей),
                       "токен_применим": bool(токен),
                       "частей_спасено": int(спасено_частей or 0),
                       "провайдер": часть.get("provider") or "",
                       "деградация": ("возобновление не разрешено: " + "; ".join(why)
                                      + " — честный холодный старт (PRD FR-11)") if why else
                       ("" if (токен or спасено_частей) else
                        "токен неприменим — честный холодный старт (PRD FR-11)")}}


async def гибернация(job_id: str, *, actor: str = "", admin: bool = False) -> dict:
    """Снятие задания в спячку (P2-1, Orca hibernation): ТОЛЬКО по eligibility — нет
    незакрытого Dispatch (FR-5), живых субагентов и активного HITL. Снятое исчезает из
    очереди (воркер не берёт, дедюп не держит), чекпоинт и resume-маркер сохранены.
    Будит возобновление()."""
    e = await eligible(job_id)
    if not e["можно"]:
        return {"снято": False, "почему": e["почему"], "статус": (await run_queue.get(job_id) or {}).get("status")}
    res = await run_queue.hibernate(job_id, actor=actor or None, admin=admin)
    if not res:
        return {"снято": False, "почему": ["задания нет"]}
    if res.get("denied"):
        return {"снято": False, "почему": ["чужое задание"], "статус": res.get("status")}
    if res.get("status") != "hibernated":
        # гонка: воркер забрал задание между проверкой и переводом — отдаём честную причину
        return {"снято": False, "почему": [res.get("отказ") or f"статус стал {res.get('status')}"],
                "статус": res.get("status")}
    await сохранить(job_id, note="гибернация (P2-1)")
    return {"снято": True, "статус": "hibernated", "почему": []}


async def возобновление(job_id: str, *, actor: str = "", admin: bool = False) -> dict:
    """Будит из спячки (P2-1): hibernated → queued, тоже только по eligibility — за время
    сна могли остаться живые субагенты группы или висеть чужие попытки. Готовые части и
    токен подберёт исполнитель при следующем взятии (P1-2)."""
    e = await eligible(job_id)
    if not e["можно"]:
        return {"разбужено": False, "почему": e["почему"], "статус": (await run_queue.get(job_id) or {}).get("status")}
    res = await run_queue.wake(job_id, actor=actor or None, admin=admin)
    if not res:
        return {"разбужено": False, "почему": ["задания нет"]}
    if res.get("denied"):
        return {"разбужено": False, "почему": ["чужое задание"], "статус": res.get("status")}
    if res.get("status") != "queued":
        return {"разбужено": False, "почему": [res.get("отказ") or f"статус стал {res.get('status')}"],
                "статус": res.get("status")}
    await отметить_использование(job_id)
    return {"разбужено": True, "статус": "queued", "почему": []}

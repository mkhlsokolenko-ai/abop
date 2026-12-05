# -*- coding: utf-8 -*-
"""Почему прогон стоит, ждёт или упал (P0-5, бэклог 05.12).

Доска «нужен человек» (`status_board`) отвечает на «сколько»; руководитель спрашивал
«почему именно этот прогон молчит». Здесь — машиночитаемое объяснение на ОДИН прогон:
правило запуска (откуда он взялся и почему такой приоритет), отклонённые кандидаты
подбора (если вызывающая сторона их передала), открытая заявка человека и следующий шаг.

Ничего не додумываем: нет следа подбора — так и говорим, нет открытой заявки при
статусе awaiting_hitl — называем это расхождением, а не выдумываем причину.
"""
from __future__ import annotations

from . import approval_store, failure_codes, hitl_store, run_queue

_ПОЧЕМУ_КЛАСС = {
    1: "человек ждёт ответ в чате — раньше всех",
    3: "продолжение после решения человека",
    5: "человек нажал «запустить»",
    7: "работа отдела — человек раньше крона",
}


def _правило(job: dict) -> dict:
    p = job.get("payload") or {}
    tr = p.get("trigger")
    if isinstance(tr, dict):
        источник = str(tr.get("title") or tr.get("type") or "триггер")
    elif isinstance(tr, str) and tr.strip():
        источник = tr.strip()
    elif str(p.get("источник") or "").strip():
        # P0-5: поверхность сама называет, откуда запуск (чат, подзадача, конвейер).
        источник = str(p["источник"]).strip()
    elif (job.get("kind") or "run") == "pipeline":
        источник = "конвейер отдела"
    elif job.get("group_id"):
        источник = "веер по предмету"
    else:
        источник = "ручной запуск"
    prio = int(job.get("priority") or 5)
    return {"источник": источник,
            "класс": run_queue.PRIORITY_CLASSES.get(prio, str(prio)),
            "почему_класс": _ПОЧЕМУ_КЛАСС.get(prio, "")}


def _кандидаты(payload: dict) -> dict:
    """След подбора, если он был передан при постановке задания.

    Контракт payload["explain"] (передаёт чат/подбор):
    {"выбран": {...}, "отклонены": [{...}], "почему": ["строка", ...]}.
    Нет следа — не рисуем пустой список как «никого не отвергли».
    """
    ex = payload.get("explain")
    if isinstance(ex, dict):
        return {"выбран": ex.get("выбран") or ex.get("chosen") or {},
                "отклонены": ex.get("отклонены") or ex.get("rejected") or [],
                "почему": ex.get("почему") or ex.get("why") or []}
    return {"выбран": {}, "отклонены": [],
            "почему_пусто": "подбор шёл до постановки задания и следа не передал — "
                            "смотрите карточку решения в чате"}


async def _заявки(job_id: str) -> list[dict]:
    out: list[dict] = []
    try:
        for з in await approval_store.список(True):
            if str(з.get("job_id") or "") != str(job_id):
                continue
            aid = str(з.get("approval_id") or "")
            out.append({"тип": "заявка подтверждения", "id": aid,
                        "предмет": str(з.get("subject") or "")[:120],
                        "срок": з.get("expires_at"),
                        "ответить": f"/api/approvals/{aid}/answer"})
    except Exception:  # noqa: BLE001 — хранилище заявок опционально
        pass
    return out


async def _заявки_прогона(run_id: str) -> list[dict]:
    out: list[dict] = []
    try:
        for и in await hitl_store.list_pending():
            if str(и.get("run_id") or "") != str(run_id):
                continue
            out.append({"тип": "HITL-карточка", "id": и.get("id"), "предмет": str(и.get("title") or "")[:120],
                        "карточка": f"/api/hitl/{и.get('id')}"})
    except Exception:  # noqa: BLE001
        pass
    return out


async def _шаг(job: dict, заявки: list[dict]) -> str:
    ст = str(job.get("status") or "")
    if ст == "queued":
        pos = await run_queue.position(job["id"])
        return f"в очереди, место {pos}: ждёт слота воркера" if pos else "в очереди"
    if ст == "running":
        пр = (job.get("checkpoint") or {}).get("run") or {}
        навыки = пр.get("skills") or {}
        готово = sum(1 for v in навыки.values() if str((v or {}).get("state")) in ("done", "error"))
        return (f"идёт: фаза «{пр.get('phase') or 'исполнение'}», "
                f"навыков готово {готово} из {пр.get('total') or len(навыки)}")
    if ст == "awaiting_hitl":
        if заявки:
            return "ждёт ответа человека: " + ", ".join(з["id"] for з in заявки[:3])
        return "ждёт человека, но открытой заявки нет — смотрите чекпоинт задания"
    if ст == "failed":
        код = str(job.get("failure_code") or "unknown")
        повтор = "повторяется автоматически" if failure_codes.retriable(код) else "не повторяется автоматически"
        return f"упал: код {код} ({повтор}) — {job.get('error') or 'без текста'}"
    if ст == "done":
        return f"завершён, прогон {job.get('run_id') or '—'}"
    if ст == "cancelled":
        return "отменён человеком"
    return ст


async def объяснить_задание(job_id: str, job: dict | None = None) -> dict | None:
    job = job or await run_queue.get(job_id)
    if not job:
        return None
    заявки = await _заявки(job_id)
    p = job.get("payload") or {}
    return {"задание": job["id"], "агент": job.get("agent_id"), "статус": job.get("status"),
            "правило": _правило(job), "попытка": f"{job.get('attempts') or 0} из {run_queue.MAX_ATTEMPTS}",
            "trace_id": p.get("trace_id") or "",
            "кандидаты": _кандидаты(p),
            "ждёт_человека": заявки,
            "следующий_шаг": await _шаг(job, заявки)}


async def объяснить_прогон(run_id: str) -> dict | None:
    from . import run_store
    r = await run_store.get(run_id)
    if not r:
        return None
    tr = r.get("trigger")
    правило = ({"источник": str(tr.get("title") or tr.get("type") or "триггер"),
                "класс": "триггер", "почему_класс": "запуск по расписанию/событию"}
               if isinstance(tr, dict) else
               {"источник": "ручной запуск", "класс": "", "почему_класс": ""})
    заявки = await _заявки_прогона(run_id)
    rm = r.get("run_metrics") or {}
    return {"прогон": run_id, "агент": r.get("agent_id"), "правило": правило,
            "кандидаты": _кандидаты({"explain": r.get("explain")}),
            "стоимость": rm.get("cost") or {}, "токены": r.get("tokens_total") or rm.get("tokens_total") or 0,
            "ждёт_человека": заявки,
            "следующий_шаг": ("ждёт ответа человека: " + ", ".join(з["id"] for з in заявки[:3]))
            if заявки else "прогон завершён"}


def коротко(job: dict) -> str:
    """Одна строка для статуса задания: по какому правилу и что дальше."""
    пр = _правило(job)
    return f"Правило «{пр['источник']}» ({пр['класс']}); попытка {job.get('attempts') or 0} из {run_queue.MAX_ATTEMPTS}"

"""Очередь заданий исполнения (гейт масштабирования, Фаза 1 → блок 1 доработок).

Задание (`run_jobs`) — это прогон агента (`kind=run`) ИЛИ цепочка агентов (`kind=pipeline`).
Исполняет пул воркеров (`ABOP_RUN_WORKERS`), захват через `FOR UPDATE SKIP LOCKED` — работает на
нескольких репликах API без брокера (Kafka — драйвер `run_bus.KafkaBus`, Фаза 2).

Правила честной очереди:
  * не больше ABOP_USER_CONCURRENT (по умолчанию 1) одновременных заданий на пользователя;
  * дедуп: одинаковое задание (dedupe_key), пока оно ждёт/выполняется, возвращается повторно;
  * бэкпрешер по памяти: воркер не берёт задание, пока RSS процесса выше ABOP_RUN_MEM_SOFT_MB;
  * таймаут ABOP_RUN_TIMEOUT на попытку; heartbeat; зависшие перекладываются один раз, затем failed;
  * отмена: queued → cancelled сразу; running → cancel_requested (навыки, что не начались, не стартуют);
  * HITL-возобновление: задание может уйти в `awaiting_hitl` с чекпоинтом (цепочка: индекс шага и
    контекст) — решение оператора по заявке возвращает его в очередь, воркер продолжает с чекпоинта.
Статусы: queued → running → done | failed | cancelled | awaiting_hitl (→ queued).
Спячка (P2-1): queued → hibernated (→ queued): снятое задание не берётся воркером и не держит
дедюп, чекпоинт и resume-маркер сохранены; снятие/будёж — только по eligibility (resume_store).
Память-фолбэк без Postgres — для локальной разработки.
"""
from __future__ import annotations

import asyncio
import contextvars
import datetime as _dt
import json
import os
import secrets
import time

from . import observability as obs
from . import tenancy
from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS run_jobs (
    id            TEXT PRIMARY KEY,
    kind          TEXT NOT NULL DEFAULT 'run',       -- run | pipeline
    agent_id      TEXT NOT NULL,
    actor         TEXT NOT NULL,
    dedupe_key    TEXT,
    payload       JSONB NOT NULL,
    checkpoint    JSONB,                             -- прогресс/точка возобновления (цепочка)
    status        TEXT NOT NULL DEFAULT 'queued',    -- queued | running | awaiting_hitl | done | failed | cancelled
    priority      INT NOT NULL DEFAULT 5,
    attempts      INT NOT NULL DEFAULT 0,
    locked_by     TEXT,
    heartbeat_at  TIMESTAMPTZ,
    cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
    run_id        TEXT,
    error         TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at    TIMESTAMPTZ,
    finished_at   TIMESTAMPTZ
);
ALTER TABLE run_jobs ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'run';
ALTER TABLE run_jobs ADD COLUMN IF NOT EXISTS checkpoint JSONB;
CREATE INDEX IF NOT EXISTS idx_run_jobs_status ON run_jobs (status, priority, created_at);
CREATE INDEX IF NOT EXISTS idx_run_jobs_actor ON run_jobs (actor, status);
CREATE INDEX IF NOT EXISTS idx_run_jobs_dedupe ON run_jobs (dedupe_key) WHERE status IN ('queued','running','awaiting_hitl');
ALTER TABLE run_jobs ADD COLUMN IF NOT EXISTS group_id TEXT;
-- FR-7 (ADR-088): стабильный код отказа из словаря + флаг retriable в auto-requeue.
ALTER TABLE run_jobs ADD COLUMN IF NOT EXISTS failure_code TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_run_jobs_group ON run_jobs(group_id);
-- FR-5 (ADR-089): фенсинг попыток. Dispatch = ОДНА попытка задания на воркере;
-- завершение засчитывается только парой job+dispatch. Устаревший повтор не может
-- закрыть чужую попытку — он попадает в журнал разногласий.
CREATE TABLE IF NOT EXISTS run_dispatches (
    dispatch_id TEXT PRIMARY KEY,
    job_id      TEXT NOT NULL,
    worker_id   TEXT NOT NULL DEFAULT '',
    attempt_no  INT  NOT NULL DEFAULT 1,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    status      TEXT NOT NULL DEFAULT 'active',  -- active|settled|stop_unknown|abandoned
    note        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_run_dispatches_job ON run_dispatches (job_id, status);
-- Лимиты по отделам (§9): семья берётся с заданием при постановке, claim считает живые по семье.
ALTER TABLE run_jobs ADD COLUMN IF NOT EXISTS family TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_run_jobs_family ON run_jobs (family, status);
"""

# Ноль — законное значение: «этот процесс прогоны не исполняет». Нужно, чтобы развести API и
# счёт по разным процессам (см. ABOP_ROLE в web_api): на одном процессе прогон отнимает у API
# время, и человек видит «Нет связи с ABOP» там, где сервер просто занят. Раньше здесь стоял
# max(1, …), и выключить исполнение было нечем — даже ABOP_RUN_WORKERS=0 давал одного воркера.
WORKERS = max(0, int(os.getenv("ABOP_RUN_WORKERS", "2")))
USER_CONCURRENT = max(1, int(os.getenv("ABOP_USER_CONCURRENT", "1")))
RUN_TIMEOUT = max(30, int(os.getenv("ABOP_RUN_TIMEOUT", "600")))
MEM_SOFT_MB = max(0, int(os.getenv("ABOP_RUN_MEM_SOFT_MB", "1500")))
STALE_AFTER = max(60, int(os.getenv("ABOP_RUN_STALE_SEC", str(RUN_TIMEOUT + 120))))
MAX_ATTEMPTS = 2
# Приоритетные классы (§9): лестница фиксирована, произвольный int из запроса — ошибка валидации.
# Меньше число — раньше: человек, ждущий ответ в чате, не должен стоять за кроном отдела.
PRIORITY_CLASSES = {1: "интерактив", 3: "hitl", 5: "ручной", 7: "отдел"}
# Лимит одновременных прогонов на отдел (семью агентов); 0 — выключен. Задания без семьи
# (цепочки) лимитом не считаются: у них нет «отдела», который мог бы выжать чужую очередь.
FAMILY_CONCURRENT = max(0, int(os.getenv("ABOP_FAMILY_CONCURRENT", "4")))
# P2-8: лимит параллельности НА ИНСТАЛЛЯЦИЮ, настраиваемый в админке без рестарта.
# Источник: admin_config ключ `runConcurrency` → env ABOP_RUN_CONCURRENCY → 0 (нет доп. лимита;
# пул воркеров остаётся верхней границей). Лишние задания ЖДУТ в очереди (queued), а не падают —
# claim просто не берёт сверх лимита, воркеры простаивают до освобождения слота.
INSTALL_CONCURRENCY_KEY = "runConcurrency"
INSTALL_CONCURRENCY_ENV = "ABOP_RUN_CONCURRENCY"
_INSTALL_LIMIT_CACHE: dict = {"value": None, "ts": 0.0}
_INSTALL_LIMIT_TTL = 15.0   # сек: воркеры зовут claim часто, БД на каждый вызов не нужна


def инвалидация_лимита() -> None:
    """Сбросить кэш лимита — зовётся ручкой админки после сохранения (эффект без рестарта)."""
    _INSTALL_LIMIT_CACHE.update({"value": None, "ts": 0.0})


def _лимит_из_env() -> int:
    try:
        return max(0, int(os.getenv(INSTALL_CONCURRENCY_ENV, "0")))
    except ValueError:
        return 0


async def install_concurrency() -> int:
    """Действующий лимит одновременных прогонов на инсталляцию (0 — без дополнительного).

    Значение админки перебивает env; кэш 15 с, чтобы claim не ходил в БД на каждый вызов.
    Ошибка чтения конфига не блокирует исполнение: падаем на env, затем на 0.
    """
    now = time.monotonic()
    if _INSTALL_LIMIT_CACHE["value"] is not None and now - _INSTALL_LIMIT_CACHE["ts"] < _INSTALL_LIMIT_TTL:
        return int(_INSTALL_LIMIT_CACHE["value"])
    value = _лимит_из_env()
    try:
        from . import admin_store
        cfg = (await admin_store.all()) or {}
        raw = cfg.get(INSTALL_CONCURRENCY_KEY)
        if isinstance(raw, dict):        # защита от обеих форм: значение или {value, editor}
            raw = raw.get("value")
        if raw not in (None, ""):
            value = max(0, min(64, int(raw)))
    except Exception:  # noqa: BLE001 — конфиг недоступен: действует env/0, прогоны не стоят
        pass
    _INSTALL_LIMIT_CACHE.update({"value": value, "ts": now})
    return value


async def лимит_и_занято() -> tuple[int, int]:
    """(лимит, сколько сейчас running на инсталляции) — для ручки статуса и тестов."""
    limit = await install_concurrency()
    if not _has_pg():
        busy = sum(1 for x in _MEM.values() if x["status"] == "running")
        return limit, busy
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute("SELECT count(*) FROM run_jobs WHERE status='running'")
        r = await cur.fetchone()
    return limit, int((r or [0])[0] or 0)
# FR-5 (ADR-089): фенсинг попыток включён ПО УМОЛЧАНИЮ (05.12, P0-1). Флаг остаётся
# выключателем для отладки: ABOP_DISPATCH_FENCING=0 возвращает прежнее поведение.
FENCING = os.getenv("ABOP_DISPATCH_FENCING", "1").strip().lower() not in ("0", "", "нет", "off", "false")
_MEM_DISPATCHES: dict[str, dict] = {}
CURRENT_DISPATCH: contextvars.ContextVar[str | None] = contextvars.ContextVar("abop_current_dispatch", default=None)
CURRENT_WORKER: contextvars.ContextVar[str | None] = contextvars.ContextVar("abop_current_worker", default=None)
ACTIVE = ("queued", "running", "awaiting_hitl")

# текущее задание в контексте исполнения (execute_agent_run → доставка → HITL-заявка знает job_id)
CURRENT_JOB: contextvars.ContextVar[str | None] = contextvars.ContextVar("abop_current_job", default=None)

_MEM: dict[str, dict] = {}
_MEM_LOCK = asyncio.Lock()
_CANCEL_FLAGS: set[str] = set()


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _iso(v) -> str | None:
    if v is None:
        return None
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def rss_mb() -> float:
    """RSS текущего процесса в МБ (Linux /proc; иначе resource; иначе psutil; иначе 0)."""
    try:
        with open("/proc/self/statm", encoding="ascii") as f:
            pages = int(f.read().split()[1])
        return pages * (os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096) / 1048576
    except Exception:  # noqa: BLE001
        pass
    try:
        import resource  # type: ignore
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    except Exception:  # noqa: BLE001
        pass
    try:
        import psutil  # type: ignore
        return psutil.Process().memory_info().rss / 1048576
    except Exception:  # noqa: BLE001
        return 0.0


def memory_pressure() -> bool:
    return MEM_SOFT_MB > 0 and rss_mb() > MEM_SOFT_MB


def cancel_requested(job_id: str | None) -> bool:
    return bool(job_id) and job_id in _CANCEL_FLAGS


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


_COLS = ("id,kind,agent_id,actor,dedupe_key,payload,checkpoint,status,priority,attempts,locked_by,heartbeat_at,group_id,"
         "cancel_requested,run_id,error,failure_code,created_at,started_at,finished_at,family")
_KEYS = _COLS.split(",")


def _row(r) -> dict:
    d = dict(zip(_KEYS, r))
    for k in ("heartbeat_at", "created_at", "started_at", "finished_at"):
        d[k] = _iso(d.get(k))
    return d


async def enqueue(*, agent_id: str, actor: str, payload: dict, dedupe_key: str | None = None,
                  priority: int = 5, kind: str = "run", group_id: str | None = None,
                  family: str = "", actor_sub: str = "") -> dict:
    """Положить задание. Если такое же (dedupe_key) уже активно — вернуть его (deduped).

    `priority` — только класс из PRIORITY_CLASSES (лестница §9), `family` — отдел агента для
    лимита одновременных прогонов (пустая строка = без лимита, у цепочек отдела нет).
    `actor_sub` — устойчивый id инициатора (sub из JWT); лежит в payload одним ключом у всех
    источников прогона (шаг 4 прав) — воркер по нему перепроверяет права на момент исполнения.
    """
    priority = int(priority)
    if priority not in PRIORITY_CLASSES:
        raise ValueError(f"приоритет {priority} — не класс из лестницы: {sorted(PRIORITY_CLASSES)}")
    if dedupe_key:
        cur = await find_active(dedupe_key)
        if cur:
            cur["deduped"] = True
            return cur
    jid = "job-" + secrets.token_hex(6)
    # Арендатор кладётся в задание ЗДЕСЬ, пока мы ещё внутри запроса и контекст известен.
    # Воркер поставит его обратно перед исполнением (`worker_loop`).
    payload = dict(payload or {})
    payload.setdefault("tenant", tenancy.текущий())
    payload["actor_sub"] = str(actor_sub or payload.get("actor_sub") or "").strip()
    family = str(family or "")[:40]
    if not _has_pg():
        async with _MEM_LOCK:
            _MEM[jid] = {"id": jid, "kind": kind, "agent_id": agent_id, "actor": actor, "dedupe_key": dedupe_key,
                         "payload": payload, "checkpoint": None, "status": "queued", "priority": priority,
                         "attempts": 0, "locked_by": None, "heartbeat_at": None, "cancel_requested": False,
                         "run_id": None, "error": None, "group_id": group_id, "family": family,
                         "created_at": _iso(_now()), "started_at": None, "finished_at": None}
            return dict(_MEM[jid])
    from .db import _conn, без_nul
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO run_jobs (id,kind,agent_id,actor,dedupe_key,payload,priority,group_id,family) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (jid, kind, agent_id, actor, dedupe_key,
             json.dumps(без_nul(payload), ensure_ascii=False),  # NUL из вложений валит jsonb (см. db.без_nul)
             priority, group_id, family))
    return await get(jid)


async def find_active(dedupe_key: str) -> dict | None:
    if not _has_pg():
        for j in _MEM.values():
            if j.get("dedupe_key") == dedupe_key and j["status"] in ACTIVE:
                return dict(j)
        return None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            f"SELECT {_COLS} FROM run_jobs WHERE dedupe_key=%s AND status IN ('queued','running','awaiting_hitl') "
            "ORDER BY created_at LIMIT 1", (dedupe_key,))
        r = await cur.fetchone()
    return _row(r) if r else None


async def get(job_id: str) -> dict | None:
    if not _has_pg():
        j = _MEM.get(job_id)
        return dict(j) if j else None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(f"SELECT {_COLS} FROM run_jobs WHERE id=%s", (job_id,))
        r = await cur.fetchone()
    return _row(r) if r else None


async def position(job_id: str) -> int:
    """Место в очереди (1 = следующий). 0 — не в очереди."""
    j = await get(job_id)
    if not j or j["status"] != "queued":
        return 0
    if not _has_pg():
        q = sorted([x for x in _MEM.values() if x["status"] == "queued"], key=lambda x: (x["priority"], x["created_at"]))
        return next((i + 1 for i, x in enumerate(q) if x["id"] == job_id), 0)
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT count(*) FROM run_jobs WHERE status='queued' AND (priority, created_at) <= "
            "(SELECT priority, created_at FROM run_jobs WHERE id=%s)", (job_id,))
        r = await cur.fetchone()
    return int(r[0] or 0)


def _конфликт(dispatch_id: str, job_id: str, worker_id: str, где: str) -> None:
    """Журнал разногласий: завершение устаревшей попытки. Это не ошибка воркера —
    это гонка requeue; но молча принять её значило бы закрыть чужую попытку (FR-5)."""
    try:
        obs.inc("abop_dispatch_conflicts_total")
        obs.log_event("warn", "dispatch.conflict", dispatch=dispatch_id, job=job_id,
                      worker=worker_id, где=где)
        from . import audit_store
        import asyncio as _a
        try:
            loop = _a.get_running_loop()
        except RuntimeError:
            loop = None
        if loop:
            loop.create_task(audit_store.record("система", "dispatch.conflict", dispatch_id,
                                                {"job": job_id, "worker": worker_id, "где": где}))
    except Exception:  # noqa: BLE001 — журнал не роняет очередь
        pass


async def _закрыть_диспатч(dispatch_id: str, статус: str = "settled", note: str = "") -> bool:
    """Атомарно закрыть попытку. Только active закрывается: второе завершение той же
    попытки (дубль, опоздание) — False, а не второй исход."""
    if not _has_pg():
        d = _MEM_DISPATCHES.get(dispatch_id)
        if not d or d["status"] != "active":
            return False
        d.update({"status": статус, "finished_at": _iso(_now()), "note": note[:200]})
        return True
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "UPDATE run_dispatches SET status=%s, finished_at=now(), note=%s "
            "WHERE dispatch_id=%s AND status='active' RETURNING job_id",
            (статус, note[:200], dispatch_id))
        r = await cur.fetchone()
        return bool(r)


def _владелец_жив(job: dict, worker_id: str) -> bool:
    """Задание всё ещё принадлежит этому воркеру? requeue/отмена снимают владельца —
    опоздавший ответ обязан увидеть это и не закрыть чужую попытку."""
    return bool(job) and job.get("status") == "running" and job.get("locked_by") == worker_id


async def _итог_попытки(job_id: str, статус: str, note: str, где: str) -> bool:
    """Засчитать завершение только живому владельцу попытки.

    Обычный путь — закрыть свой dispatch (active → settled). Если dispatch нет (задание
    взято воркером до включения фенсинга / старый процесс), падаем на проверку владельца
    задания: чужая попытка всё равно не закрывается, а своя не остаётся в running навсегда."""
    did = CURRENT_DISPATCH.get() or ""
    if did:
        if await _закрыть_диспатч(did, статус, note):
            return True
        _конфликт(did, job_id, CURRENT_WORKER.get() or "", где)
        return False
    j = await get(job_id)
    if _владелец_жив(j, CURRENT_WORKER.get() or ""):
        return True
    _конфликт("", job_id, CURRENT_WORKER.get() or "", где + ":без-dispatch")
    return False


def преамбула_попытки(job: dict, dispatch_id: str) -> str:
    """Префейс воркеру (PRD FR-5): идентификаторы попытки, её границы и запрет
    побочных действий. Едет в user_context — модель видит ЧЬЮ попытку она исполняет."""
    NL = chr(10)
    return (NL * 2 + "=== ПОПЫТКА ИСПОЛНЕНИЯ ===" + NL
            + f"dispatch {dispatch_id} · задание {job.get('id')} · попытка {job.get('attempts')} из {MAX_ATTEMPTS}" + NL
            + "Завершение засчитывается только этой попытке. Действий сверх задачи не предпринимай; "
            "готовность — структурированный выход навыка с провенансом.")


async def claim(worker_id: str) -> dict | None:
    """Забрать следующее задание с учётом лимита на пользователя, лимита отдела (§9)
    и лимита параллельности инсталляции (P2-8). Атомарно (SKIP LOCKED). Порядок — класс
    приоритета, затем время постановки. Сверх лимита инсталляции задания НЕ берутся —
    остаются queued (ждут), а не падают."""
    def _fam_ok(running_fam: dict, job: dict) -> bool:
        fam = job.get("family") or ""
        return not fam or FAMILY_CONCURRENT == 0 or running_fam.get(fam, 0) < FAMILY_CONCURRENT

    install_limit = await install_concurrency()

    if not _has_pg():
        async with _MEM_LOCK:
            running_by: dict = {}
            running_fam: dict = {}
            running_total = 0
            for x in _MEM.values():
                if x["status"] == "running":
                    running_total += 1
                    running_by[x["actor"]] = running_by.get(x["actor"], 0) + 1
                    if x.get("family"):
                        running_fam[x["family"]] = running_fam.get(x["family"], 0) + 1
            if install_limit and running_total >= install_limit:
                return None
            q = sorted([x for x in _MEM.values() if x["status"] == "queued"], key=lambda x: (x["priority"], x["created_at"]))
            for x in q:
                if running_by.get(x["actor"], 0) < USER_CONCURRENT and _fam_ok(running_fam, x):
                    x.update({"status": "running", "locked_by": worker_id, "attempts": x["attempts"] + 1,
                              "started_at": x.get("started_at") or _iso(_now()), "heartbeat_at": _iso(_now())})
                    j = dict(x)
                    if FENCING:  # FR-5: попытка — отдельная сущность, не счётчик в задании
                        did = "dsp-" + secrets.token_hex(5)
                        _MEM_DISPATCHES[did] = {"dispatch_id": did, "job_id": x["id"], "worker_id": worker_id,
                                                "attempt_no": x["attempts"], "started_at": _iso(_now()),
                                                "finished_at": None, "status": "active", "note": ""}
                        j["dispatch_id"] = did
                    return j
            return None
    from .db import _conn
    async with _conn() as conn:
        async with conn.transaction():
            fam_cap = "" if FAMILY_CONCURRENT == 0 else \
                "AND (j.family='' OR (SELECT count(*) FROM run_jobs r2 WHERE r2.family=j.family AND r2.status='running') < %s) "
            # P2-8: лимит инсталляции. 0 — без дополнительного ограничения (пул воркеров сверху).
            install_cap = "" if not install_limit else \
                "AND (SELECT count(*) FROM run_jobs ri WHERE ri.status='running') < %s "
            params = [p for p in (USER_CONCURRENT, FAMILY_CONCURRENT, install_limit) if p]
            cur = await conn.execute(
                "SELECT id FROM run_jobs j WHERE status='queued' AND "
                "(SELECT count(*) FROM run_jobs r WHERE r.actor=j.actor AND r.status='running') < %s "
                + fam_cap + install_cap +
                "ORDER BY priority, created_at LIMIT 1 FOR UPDATE SKIP LOCKED",
                tuple(params))
            r = await cur.fetchone()
            if not r:
                return None
            jid = r[0]
            await conn.execute(
                "UPDATE run_jobs SET status='running', locked_by=%s, attempts=attempts+1, "
                "started_at=COALESCE(started_at, now()), heartbeat_at=now() WHERE id=%s", (worker_id, jid))
            j = await get(jid)
            if FENCING and j:
                did = "dsp-" + secrets.token_hex(5)
                await conn.execute(
                    "INSERT INTO run_dispatches(dispatch_id,job_id,worker_id,attempt_no) VALUES(%s,%s,%s,%s)",
                    (did, jid, worker_id, j.get("attempts") or 1))
                j["dispatch_id"] = did
            return j


async def heartbeat(job_id: str) -> bool:
    """Продлить lock; False — если запрошена отмена."""
    if not _has_pg():
        j = _MEM.get(job_id)
        if j:
            j["heartbeat_at"] = _iso(_now())
            return not j.get("cancel_requested")
        return True
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute("UPDATE run_jobs SET heartbeat_at=now() WHERE id=%s RETURNING cancel_requested", (job_id,))
        r = await cur.fetchone()
    return not (r and r[0])


async def set_progress(job_id: str, progress: dict) -> None:
    """Прогресс ОДНОГО прогона (фаза, навыки: running/done/error, тайминги) — виден в статусе задания,
    чтобы UI показывал не спиннер, а «навыки 3/7 · сейчас: audit1c-explain». Хранится в checkpoint.run
    (JSONB-merge: чекпоинт цепочки не трогаем)."""
    if not _has_pg():
        j = _MEM.get(job_id)
        if j:
            j["checkpoint"] = {**(j.get("checkpoint") or {}), "run": progress}
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute("UPDATE run_jobs SET checkpoint = COALESCE(checkpoint, '{}'::jsonb) || %s::jsonb WHERE id=%s",
                           (json.dumps({"run": progress}, ensure_ascii=False), job_id))


async def set_checkpoint(job_id: str, checkpoint: dict) -> None:
    """Сохранить прогресс (цепочка: пройденные шаги) — виден в статусе, переживает рестарт воркера."""
    if not _has_pg():
        j = _MEM.get(job_id)
        if j:
            j["checkpoint"] = checkpoint
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute("UPDATE run_jobs SET checkpoint=%s WHERE id=%s", (json.dumps(checkpoint, ensure_ascii=False), job_id))


async def finish(job_id: str, run_id: str | None, checkpoint: dict | None = None) -> None:
    """Принять завершение. Фенсинг (FR-5): только владелец ЖИВОЙ попытки — задание всё
    ещё running за этим воркером, а его dispatch ещё active. Опоздавший повтор (после
    requeue/отмены) уходит в журнал разногласий, а не закрывает чужую попытку."""
    if FENCING and not await _итог_попытки(job_id, "settled", f"run={run_id or '-'}", "finish"):
        return
    if not _has_pg():
        j = _MEM.get(job_id)
        if j:
            j.update({"status": "done", "run_id": run_id, "finished_at": _iso(_now()), "locked_by": None})
            if checkpoint is not None:
                j["checkpoint"] = checkpoint
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute("UPDATE run_jobs SET status='done', run_id=%s, finished_at=now(), locked_by=NULL, "
                           "checkpoint=COALESCE(%s, checkpoint) WHERE id=%s",
                           (run_id, json.dumps(checkpoint, ensure_ascii=False) if checkpoint is not None else None, job_id))


async def fail(job_id: str, error: str, *, requeue: bool = False) -> None:
    """Отказ задания — со стабильным кодом из словаря (FR-7, ADR-088).

    Auto-requeue живёт флагом retriable кода: неповторяемый (ключ отозван, бюджет,
    unknown) не повторяется вовсе — раньше он молча крутился попытками и падал тем же
    лицом. Отказ без кода невозможен: несовпало с матчером — «unknown», и это тоже
    на разбор, а не тихая строка в логе."""
    from . import failure_codes as _fc
    from . import observability as _obs
    код = _fc.классифицировать(error)
    requeue = bool(requeue and _fc.retriable(код))
    status = "queued" if requeue else "failed"
    _obs.inc("abop_run_failures_total", code=код)
    if FENCING and not await _итог_попытки(job_id, "settled", f"ошибка: {код}", "fail:" + код):
        # FR-5: своя попытка закрывается честно (ошибкой); чужая/протухшая — конфликт.
        return
    if requeue:
        # FR-11 (ADR-096): точка паузы фиксируется там, где попытка останавливается — таймаут
        # или сбой воркера, а не только протухший heartbeat. Иначе карточка продолжения
        # молчала бы о том, что задание уже перезапускалось.
        try:
            from . import resume_store as _rs
            await _rs.сохранить(job_id, note="попытка остановлена — продолжим с готовых частей")
        except Exception:  # noqa: BLE001 — запись не критична: части и так в сторе
            pass
    if not _has_pg():
        j = _MEM.get(job_id)
        if j:
            j.update({"status": status, "error": error[:1000], "locked_by": None,
                      "failure_code": код,
                      "finished_at": None if requeue else _iso(_now())})
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "UPDATE run_jobs SET status=%s, error=%s, failure_code=%s, locked_by=NULL, "
            "finished_at=CASE WHEN %s THEN NULL ELSE now() END WHERE id=%s",
            (status, error[:1000], код, requeue, job_id))


def _уведомить_о_прогоне(job: dict, итог: str, detail: str = "") -> None:
    """Слой 3 уведомлений: push инициатору о завершении/провале прогона (вкладка может быть
    закрыта). Ошибка уведомления не должна влиять на судьбу задания — глушим и пишем в лог."""
    try:
        from . import push_send
        p = job.get("payload") or {}
        токены = [x for x in (p.get("actor_sub"), job.get("actor")) if str(x or "").strip()]
        if not токены:
            return
        агент = str(p.get("agent_name") or job.get("agent_id") or "агент")
        if итог == "done":
            push_send.уведомить_фоном(
                токены, tenant=str(p.get("tenant") or ""), заголовок="Прогон завершён",
                тело=агент + " · журнал «Прогоны»", go="go:runs", вид="прогон",
                тег="job-" + str(job.get("id") or ""))
        else:
            push_send.уведомить_фоном(
                токены, tenant=str(p.get("tenant") or ""), заголовок="Прогон не удался",
                тело=агент + (" · " + detail[:140] if detail else ""), go="go:runs",
                вид="прогон", тег="job-" + str(job.get("id") or ""))
    except Exception:  # noqa: BLE001 — уведомление — не критичный путь прогона
        import logging
        logging.getLogger("abop.run_queue").exception("push: уведомление о прогоне не отправлено")


async def await_hitl(job_id: str, checkpoint: dict) -> None:
    """Задание ждёт решения оператора: слот воркера освобождается, чекпоинт сохранён."""
    if not _has_pg():
        j = _MEM.get(job_id)
        if j:
            j.update({"status": "awaiting_hitl", "checkpoint": checkpoint, "locked_by": None})
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute("UPDATE run_jobs SET status='awaiting_hitl', checkpoint=%s, locked_by=NULL WHERE id=%s",
                           (json.dumps(checkpoint, ensure_ascii=False), job_id))


async def resume(job_id: str, decision: str, hitl_id: str = "") -> dict | None:
    """Решение по HITL-заявке возвращает задание из awaiting_hitl в очередь; решение кладётся в чекпоинт."""
    j = await get(job_id)
    if not j or j["status"] != "awaiting_hitl":
        return j
    cp = dict(j.get("checkpoint") or {})
    dec = dict(cp.get("hitl_decisions") or {})
    if hitl_id:
        dec[hitl_id] = decision
    cp["hitl_decisions"] = dec
    cp["resumed_at"] = _iso(_now())
    if not _has_pg():
        _MEM[job_id].update({"status": "queued", "checkpoint": cp})
        return dict(_MEM[job_id])
    from .db import _conn
    async with _conn() as conn:
        await conn.execute("UPDATE run_jobs SET status='queued', checkpoint=%s WHERE id=%s AND status='awaiting_hitl'",
                           (json.dumps(cp, ensure_ascii=False), job_id))
    obs.inc("abop_run_jobs_total", status="resumed")
    return await get(job_id)


async def hibernate(job_id: str, actor: str | None = None, admin: bool = False) -> dict | None:
    """Спячка (P2-1): queued → hibernated. Живое (running) и ждущее HITL не снимается — их
    снимет только завершение/отмена/решение оператора. Только автор или admin.
    Снятое не берётся воркером и не держит дедюп; будит wake()."""
    j = await get(job_id)
    if not j:
        return None
    if not admin and actor and j["actor"] != actor:
        return {"id": job_id, "status": j["status"], "denied": True}
    if j["status"] != "queued":
        почему = ("живая попытка — дай ей завершиться или отмени" if j["status"] == "running"
                  else "активная заявка HITL — сначала решение оператора" if j["status"] == "awaiting_hitl"
                  else "задание уже не в очереди")
        return {"id": job_id, "status": j["status"], "отказ": почему}
    if not _has_pg():
        _MEM[job_id].update({"status": "hibernated", "locked_by": None})
    else:
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(
                "UPDATE run_jobs SET status='hibernated', locked_by=NULL WHERE id=%s AND status='queued'",
                (job_id,))
    obs.inc("abop_run_jobs_total", status="hibernated")
    return await get(job_id)


async def wake(job_id: str, actor: str | None = None, admin: bool = False) -> dict | None:
    """Будит из спячки: hibernated → queued. Попытка не растёт, чекпоинт на месте;
    готовые части подберёт исполнитель (P1-2). Только автор или admin."""
    j = await get(job_id)
    if not j:
        return None
    if not admin and actor and j["actor"] != actor:
        return {"id": job_id, "status": j["status"], "denied": True}
    if j["status"] != "hibernated":
        return {"id": job_id, "status": j["status"], "отказ": "задание не в спячке"}
    if not _has_pg():
        _MEM[job_id].update({"status": "queued"})
    else:
        from .db import _conn
        async with _conn() as conn:
            await conn.execute("UPDATE run_jobs SET status='queued' WHERE id=%s AND status='hibernated'", (job_id,))
    obs.inc("abop_run_jobs_total", status="woken")
    return await get(job_id)


async def cancel(job_id: str, actor: str | None = None, admin: bool = False) -> dict | None:
    """queued/awaiting_hitl → cancelled; running → cancel_requested. Только автор или admin."""
    j = await get(job_id)
    if not j:
        return None
    if not admin and actor and j["actor"] != actor:
        return {"id": job_id, "status": j["status"], "denied": True}
    if j["status"] in ("queued", "awaiting_hitl"):
        if not _has_pg():
            _MEM[job_id].update({"status": "cancelled", "finished_at": _iso(_now())})
            if FENCING:  # FR-5: попытка брошена человеком, а не воркером
                for d in _MEM_DISPATCHES.values():
                    if d["job_id"] == job_id and d["status"] == "active":
                        d.update({"status": "abandoned", "finished_at": _iso(_now()), "note": "отмена"})
        else:
            from .db import _conn
            async with _conn() as conn:
                await conn.execute("UPDATE run_jobs SET status='cancelled', finished_at=now() WHERE id=%s "
                                   "AND status IN ('queued','awaiting_hitl')", (job_id,))
                if FENCING:
                    await conn.execute(
                        "UPDATE run_dispatches SET status='abandoned', finished_at=now(), note='отмена' "
                        "WHERE job_id=%s AND status='active'", (job_id,))
        return await get(job_id)
    if j["status"] == "running":
        if not _has_pg():
            _MEM[job_id]["cancel_requested"] = True
        else:
            from .db import _conn
            async with _conn() as conn:
                await conn.execute("UPDATE run_jobs SET cancel_requested=TRUE WHERE id=%s", (job_id,))
        return await get(job_id)
    return j


async def cancel_group(group_id: str, actor: str = "") -> int:
    """Отменить все незавершённые задания группы. Веер по предмету — это десятки заданий, и отменять
    их по одному нельзя: человек нажимает «стоп» на всей работе, а не на каждой ветви."""
    gid = str(group_id or "").strip()
    if not gid:
        return 0
    if not _has_pg():
        n = 0
        for j in _MEM.values():
            if j.get("group_id") == gid and j.get("status") in ("queued", "running", "awaiting_hitl"):
                j["cancel_requested"] = True
                _CANCEL_FLAGS.add(j["id"])
                n += 1
        return n
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "UPDATE run_jobs SET cancel_requested=true WHERE group_id=%s "
            "AND status IN ('queued','running','awaiting_hitl') RETURNING id", (gid,))
        rows = await cur.fetchall()
    for r in rows:
        _CANCEL_FLAGS.add(r[0])
    return len(rows)


async def group_status(group_id: str) -> dict:
    """Состояние группы: сколько заданий в каком статусе и что уже стоило."""
    gid = str(group_id or "").strip()
    jobs: list[dict] = []
    if not _has_pg():
        jobs = [dict(j) for j in _MEM.values() if j.get("group_id") == gid]
    else:
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(f"SELECT {_COLS} FROM run_jobs WHERE group_id=%s ORDER BY created_at", (gid,))
            jobs = [_row(r) for r in await cur.fetchall()]
    by: dict[str, int] = {}
    for j in jobs:
        by[j.get("status") or "?"] = by.get(j.get("status") or "?", 0) + 1
    return {"group_id": gid, "jobs": len(jobs), "by_status": by,
            "done": by.get("done", 0), "failed": by.get("failed", 0),
            "items": [{"id": j["id"], "agent_id": j.get("agent_id"), "status": j.get("status"),
                       "error": j.get("error"), "run_id": j.get("run_id")} for j in jobs]}


async def requeue_stale() -> int:
    """running без heartbeat дольше STALE_AFTER: первая попытка → назад в очередь, потом failed.

    FR-5: попытки этих заданий переходят в stop_unknown — опоздавший ответ их воркера
    уже не засчитается (dispatch не active)."""
    if not _has_pg():
        n = 0
        cutoff = _now() - _dt.timedelta(seconds=STALE_AFTER)
        for j in _MEM.values():
            if j["status"] == "running" and (j.get("heartbeat_at") or j.get("started_at")) and _dt.datetime.fromisoformat(j.get("heartbeat_at") or j["started_at"]) < cutoff:
                j.update({"status": "queued" if j["attempts"] < MAX_ATTEMPTS else "failed",
                          "error": "воркер не отвечал (heartbeat протух)", "locked_by": None})
                if FENCING:
                    for d in _MEM_DISPATCHES.values():
                        if d["job_id"] == j["id"] and d["status"] == "active":
                            d.update({"status": "stop_unknown", "finished_at": _iso(_now()),
                                      "note": "heartbeat протух"})
                n += 1
        return n
    from .db import _conn
    async with _conn() as conn:
        async with conn.transaction():
            if FENCING:
                await conn.execute(
                    "UPDATE run_dispatches SET status='stop_unknown', finished_at=now(), "
                    "note='heartbeat протух' WHERE status='active' AND job_id IN ("
                    "SELECT id FROM run_jobs WHERE status='running' AND "
                    "COALESCE(heartbeat_at, started_at, created_at) < now() - make_interval(secs => %s))",
                    (STALE_AFTER,))
            cur = await conn.execute(
                "UPDATE run_jobs SET status=CASE WHEN attempts < %s THEN 'queued' ELSE 'failed' END, "
                "error='воркер не отвечал (heartbeat протух)', locked_by=NULL, "
                "finished_at=CASE WHEN attempts < %s THEN NULL ELSE now() END "
                "WHERE status='running' AND COALESCE(heartbeat_at, started_at, created_at) < now() - make_interval(secs => %s)",
                (MAX_ATTEMPTS, MAX_ATTEMPTS, STALE_AFTER))
            # FR-11 (ADR-096): возобновляемые (requeued) запоминают точку остановки —
            # готовые части и прогресс уже в стора́х, здесь фиксируем сам факт паузы.
            try:
                if cur.rowcount:
                    await conn.execute(
                        "INSERT INTO run_resume(job_id, token, note) "
                        "SELECT id, '', 'heartbeat протух — попытка возобновится с готовых частей' "
                        "FROM run_jobs WHERE status='queued' "
                        "AND COALESCE(heartbeat_at, started_at, created_at) < now() - make_interval(secs => %s) "
                        "ON CONFLICT (job_id) DO NOTHING",
                        (STALE_AFTER,))
            except Exception:  # noqa: BLE001 — запись не критична: части и так в сторе
                pass
            return cur.rowcount or 0


async def purge(*, states: tuple[str, ...] = ("done", "failed", "cancelled")) -> int:
    """Убрать завершённые задания из очереди. Активные (queued/running/awaiting_hitl) не трогаем:
    удалить задание, которое сейчас исполняется, значит потерять его результат на полпути."""
    if not _has_pg():
        ids = [k for k, j in _MEM.items() if j.get("status") in states]
        for k in ids:
            _MEM.pop(k, None)
        return len(ids)
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute("DELETE FROM run_jobs WHERE status = ANY(%s)", (list(states),))
        return int(cur.rowcount or 0)


async def stats() -> dict:
    if not _has_pg():
        by: dict = {}
        for j in _MEM.values():
            by[j["status"]] = by.get(j["status"], 0) + 1
        return {"by_status": by, "workers": WORKERS, "user_concurrent": USER_CONCURRENT, "timeout_sec": RUN_TIMEOUT,
                "avg_wait_sec_1h": 0.0, "rss_mb": round(rss_mb(), 1), "mem_soft_mb": MEM_SOFT_MB,
                "memory_pressure": memory_pressure()}
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute("SELECT status, count(*) FROM run_jobs GROUP BY status")
        rows = await cur.fetchall()
        cur2 = await conn.execute(
            "SELECT COALESCE(EXTRACT(EPOCH FROM avg(started_at - created_at)),0) FROM run_jobs "
            "WHERE started_at IS NOT NULL AND created_at > now() - interval '1 hour'")
        w = await cur2.fetchone()
    return {"by_status": {r[0]: int(r[1]) for r in rows}, "workers": WORKERS, "user_concurrent": USER_CONCURRENT,
            "timeout_sec": RUN_TIMEOUT, "avg_wait_sec_1h": round(float(w[0] or 0), 1),
            "rss_mb": round(rss_mb(), 1), "mem_soft_mb": MEM_SOFT_MB, "memory_pressure": memory_pressure()}


async def publish_gauges() -> None:
    """Глубина очереди/RSS/воркеры → Prometheus gauge (для Grafana и алертов)."""
    st = await stats()
    for s in ("queued", "running", "awaiting_hitl", "done", "failed", "cancelled"):
        obs.gauge("abop_run_queue_jobs", st["by_status"].get(s, 0), status=s)
    obs.gauge("abop_run_queue_depth", st["by_status"].get("queued", 0))
    obs.gauge("abop_run_workers", st["workers"])
    obs.gauge("abop_process_rss_mb", st["rss_mb"])
    obs.gauge("abop_run_memory_pressure", 1 if st["memory_pressure"] else 0)
    obs.gauge("abop_run_queue_avg_wait_seconds_1h", st.get("avg_wait_sec_1h") or 0)


async def gauges_loop(period: float = 15.0) -> None:
    """Метрики каждые period с; раз в минуту — переклад «протухших» running (воркер умер/контейнер
    перезапущен): иначе они висят вечно и блокируют лимит ABOP_USER_CONCURRENT их автора."""
    tick = 0
    while True:
        try:
            await publish_gauges()
            tick += 1
            if tick % max(1, int(60 / period)) == 0:
                n = await requeue_stale()
                if n:
                    obs.log_event("warn", "run_queue.requeued_stale", count=n)
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(period)


async def list_jobs(actor: str | None = None, limit: int = 50) -> list[dict]:
    if not _has_pg():
        rows = [dict(j) for j in _MEM.values() if not actor or j["actor"] == actor]
        rows.sort(key=lambda x: x["created_at"] or "", reverse=True)
        return rows[:limit]
    from .db import _conn
    async with _conn() as conn:
        if actor:
            cur = await conn.execute(f"SELECT {_COLS} FROM run_jobs WHERE actor=%s ORDER BY created_at DESC LIMIT %s", (actor, limit))
        else:
            cur = await conn.execute(f"SELECT {_COLS} FROM run_jobs ORDER BY created_at DESC LIMIT %s", (limit,))
        rows = await cur.fetchall()
    return [_row(r) for r in rows]


async def find_awaiting_by_hitl(hitl_id: str) -> dict | None:
    """Задание, ждущее решения по этой заявке (по чекпоинту)."""
    if not _has_pg():
        for j in _MEM.values():
            if j["status"] == "awaiting_hitl" and hitl_id in ((j.get("checkpoint") or {}).get("hitl_ids") or []):
                return dict(j)
        return None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            f"SELECT {_COLS} FROM run_jobs WHERE status='awaiting_hitl' AND checkpoint->'hitl_ids' ? %s LIMIT 1", (hitl_id,))
        r = await cur.fetchone()
    return _row(r) if r else None


def public(job: dict, position_: int = 0) -> dict:
    """Ответ клиенту без внутренностей (payload/locked_by)."""
    cp = job.get("checkpoint") or {}
    return {"job_id": job["id"], "kind": job.get("kind") or "run", "status": job["status"], "agent_id": job["agent_id"],
            "run_id": job.get("run_id"), "error": job.get("error"), "position": position_,
            "created_at": job.get("created_at"), "started_at": job.get("started_at"), "finished_at": job.get("finished_at"),
            "cancel_requested": bool(job.get("cancel_requested")), "attempts": job.get("attempts", 0),
            "progress": {"step": cp.get("step"), "steps_total": cp.get("steps_total"),
                         "steps_done": len(cp.get("steps") or []), "awaiting_hitl": cp.get("hitl_ids") or [],
                         "run": cp.get("run")} if cp else None}


async def worker_loop(worker_id: str, handler, *, on_done=None, on_error=None, on_await=None) -> None:
    """Вечный цикл воркера. handler(job) → {"run_id"?, "checkpoint"?} | {"await_hitl": checkpoint}.
    Не падает на ошибках задания; таймаут, heartbeat и отмена — здесь.
    on_done/on_error/on_await — события завершения/финального провала/остановки на HITL:
    супервайзер отдела подписывается на них событийной DoD-проверкой (FR-2, ADR-086) вместо
    опроса журнала."""
    import logging
    log = logging.getLogger("abop.run_queue")
    idle = 0.0
    while True:
        try:
            if memory_pressure():
                obs.inc("abop_run_backpressure_total")
                await asyncio.sleep(3)
                continue
            job = await claim(worker_id)
            if not job:
                idle = min(3.0, idle + 0.25)
                await asyncio.sleep(idle)
                continue
            idle = 0.0
            try:
                created = _dt.datetime.fromisoformat(job["created_at"]) if job.get("created_at") else None
                if created:
                    obs.observe("abop_run_queue_wait_seconds", max(0.0, (_now() - created).total_seconds()))
            except Exception:  # noqa: BLE001
                pass
            t0 = time.perf_counter()
            hb_task = None
            tok = CURRENT_JOB.set(job["id"])
            tok_w = CURRENT_WORKER.set(worker_id)
            tok_d = CURRENT_DISPATCH.set(job.get("dispatch_id"))
            # FR-5 (ADR-089): преамбула попытки — модель знает, ЧЬЮ попытку она исполняет,
            # сколько попыток у задания и что действий сверх задачи быть не должно.
            if FENCING and job.get("dispatch_id") and (job.get("kind") or "run") == "run":
                p = dict(job.get("payload") or {})
                p["user_context"] = str(p.get("user_context") or "") + преамбула_попытки(job, job["dispatch_id"])
                job["payload"] = p
            # Арендатор задания — на весь контекст исполнения. Очередь сквозная (воркер берёт
            # следующее задание любой компании), поэтому изоляцию даёт именно эта постановка:
            # без неё прогон компании А считался бы по данным арендатора по умолчанию.
            tok_t = tenancy.установить((job.get("payload") or {}).get("tenant")
                                       or job.get("tenant") or tenancy.ПО_УМОЛЧАНИЮ)
            try:
                async def _hb():
                    while True:
                        await asyncio.sleep(15)
                        try:
                            if not await heartbeat(job["id"]):
                                _CANCEL_FLAGS.add(job["id"])
                        except Exception:  # noqa: BLE001
                            pass
                hb_task = asyncio.create_task(_hb())
                out = await asyncio.wait_for(handler(job), timeout=RUN_TIMEOUT) or {}
                if out.get("await_hitl"):
                    await await_hitl(job["id"], out["await_hitl"])
                    obs.inc("abop_run_jobs_total", status="awaiting_hitl")
                    if on_await:
                        try:
                            await on_await(job, out)
                        except Exception:  # noqa: BLE001 — подписчик не роняет воркера
                            pass
                else:
                    await finish(job["id"], out.get("run_id"), out.get("checkpoint"))
                    obs.inc("abop_run_jobs_total", status="done")
                    _уведомить_о_прогоне(job, "done")
                    if on_done:
                        try:
                            await on_done(job, out)
                        except Exception:  # noqa: BLE001
                            pass
            except asyncio.TimeoutError:
                # Таймаут попытки — не конец работы. Готовые части навыков лежат в кэше задания
                # (run_parts_store), поэтому следующая попытка продолжит с того места, где встала,
                # а не начнёт десятиминутный прогон заново. Раньше длинная цепочка теряла ВСЁ:
                # и отработавшие навыки, и оплаченные токены.
                rq = job.get("attempts", 1) < MAX_ATTEMPTS
                msg = (f"таймаут ({RUN_TIMEOUT} с)"
                       + (" — продолжим с готовых частей" if rq else " — попытки исчерпаны"))
                await fail(job["id"], msg, requeue=rq)
                obs.inc("abop_run_jobs_total", status="requeued" if rq else "failed")
                if not rq:
                    _уведомить_о_прогоне(job, "failed", msg)
                if on_error and not rq:
                    try:
                        await on_error(job, msg)
                    except Exception:  # noqa: BLE001
                        pass
            except Exception as ex:  # noqa: BLE001
                msg = f"{type(ex).__name__}: {ex}"
                log.exception("job failed: %s", job["id"])
                rq = job.get("attempts", 1) < MAX_ATTEMPTS
                await fail(job["id"], msg, requeue=rq)
                obs.inc("abop_run_jobs_total", status="requeued" if rq else "failed")
                if not rq:
                    _уведомить_о_прогоне(job, "failed", msg)
                if on_error and not rq:
                    try:
                        await on_error(job, msg)
                    except Exception:  # noqa: BLE001
                        pass
            finally:
                tenancy.вернуть(tok_t)
                CURRENT_JOB.reset(tok)
                CURRENT_WORKER.reset(tok_w)
                CURRENT_DISPATCH.reset(tok_d)
                if hb_task:
                    hb_task.cancel()
                _CANCEL_FLAGS.discard(job["id"])
                obs.observe("abop_run_job_seconds", time.perf_counter() - t0, kind=job.get("kind") or "run")
                log.info("job %s (%s) finished in %.1fs", job["id"], job.get("kind"), time.perf_counter() - t0)
        except Exception:  # noqa: BLE001 — сам цикл не умирает
            log.exception("worker loop error")
            await asyncio.sleep(2)

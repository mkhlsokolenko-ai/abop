# -*- coding: utf-8 -*-
"""Пулы моделей и лимиты по скоупам (FR-12, ADR-097).

Каскад «свой vLLM → RouteAI» эволюционирует в пулы с failover по ТИПАМ ошибок и
cooldown; участник пула никогда не переключается посреди ответа — vLLM/провайдер
держит prompt-cache, смена модели в генерации его теряет и рвёт стрим. Вводятся
hard/soft лимиты стоимости по скоупам (пользователь/отдел/агент): soft —
предупреждение ДО превышения, hard — код 402 (лимит стоимости) или 429 (квота) с
Retry-After. Всё это — данные (ADR-053): пул и лимиты правятся без деплоя.

Границы v1: лимиты считаются по фактическим ₽ (pricing + реестр провайдеров
ADR-091), окно — сутки скользящая; координатор — admission-семафор клиентов
(переключение посреди ответа не делаем вовсе — это проще и точнее гарантии).
"""
from __future__ import annotations

import json
import os
import time

from . import observability as obs

SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_limits (
    scope_kind TEXT NOT NULL,             -- user | dept | agent | global
    scope_id   TEXT NOT NULL DEFAULT '',  -- sub / family / agent_id / ''
    soft_rub   NUMERIC,
    hard_rub   NUMERIC,
    window_sec INT NOT NULL DEFAULT 86400,
    updated_by TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (scope_kind, scope_id)
);
CREATE TABLE IF NOT EXISTS llm_spend_log (
    at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    rub      NUMERIC NOT NULL DEFAULT 0,
    provider TEXT NOT NULL DEFAULT '',
    model    TEXT NOT NULL DEFAULT '',
    scope_kind TEXT NOT NULL DEFAULT 'user',
    scope_id   TEXT NOT NULL DEFAULT '',
    run_id     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_llm_spend_window ON llm_spend_log (at, scope_kind, scope_id);
"""

COOLDOWN_SEC = max(30, int(os.getenv("ABOP_LLM_COOLDOWN_SEC", "300")))


def _has_pg() -> bool:
    from .config import settings
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


# ── cooldown участников пула по типам ошибок ───────────────────────────────────────────────
_COOLDOWN: dict[str, float] = {}   # модель → unix-до


def за_ошибку(модель: str, код: str) -> None:
    """Провал участника — уход в cooldown. По ТИПУ (FR-7): retriable (таймаут,
    перегруз) — короткий отстой; неповторяемый (ключ) — надолго: повтор того же
    лица бессмыслен, пока человек не заменит ключ."""
    from . import failure_codes as fc
    долго = not fc.retriable(код)
    _COOLDOWN[str(модель)] = time.time() + (COOLDOWN_SEC * 6 if долго else COOLDOWN_SEC)
    obs.log_event("warn", "llm.pool.cooldown", model=модель, код=код,
                  секунд=COOLDOWN_SEC * (6 if долго else 1))


def в_cooldown(модель: str) -> bool:
    до = _COOLDOWN.get(str(модель), 0)
    if до < time.time():
        _COOLDOWN.pop(str(модель), None)
        return False
    return True


def каскад_без_cooldown(каскад: list[str]) -> list[str]:
    """Пул = каскад без остывающих участников; если вымерли все — каскад целиком:
    лучше попытка с cooldown, чем отказ в работе (soft-деградация, не жёсткая)."""
    живые = [м for м in каскад if not в_cooldown(м)]
    return живые or list(каскад)


# ── §5.6: пул как каскад (порядок вызова) и маршрут прогонов — единое место ──────────────────

_РОТАЦИЯ: list[int] = [0]      # «по кругу»: общий счётчик вызовов, как вызывали — так и крутим


def каскад_пула(пул: dict) -> list[str]:
    """Члены пула в порядке вызова. failover=False — только первая: при её отказе запрос
    останавливается (честный отказ, не тихая подмена). round — старт по счётчику. Одно
    место для v1-эндпоинта и прогонов: порядок обязан совпадать, иначе «тот же пул» на
    экране и в прогоне — два разных маршрута."""
    члены = [str(м or "") for м in ((пул or {}).get("members") or []) if str(м or "").strip()]
    if not члены:
        return []
    if (пул or {}).get("strategy") == "round" and len(члены) > 1:
        _РОТАЦИЯ[0] += 1
        к = _РОТАЦИЯ[0] % len(члены)
        члены = члены[к:] + члены[:к]
    if (пул or {}).get("failover") is False:
        члены = члены[:1]
    return члены


async def маршрут_прогонов() -> dict:
    """Куда идут прогоны и чат: admin_config `llmRunRoute` {mode: profiles|pool, pool}.
    Дефолт — profiles (граница v1 из §5.6): пул ведает внешними вызовами и вирт-ключами,
    а прогоны — на профилях. Перевод на пул — осознанное решение владельца этой ручкой,
    не молчаливое следствие того, что пул завели."""
    from . import admin_store
    конф = (await admin_store.all()).get("llmRunRoute") or {}
    mode = "pool" if str(конф.get("mode") or "") == "pool" else "profiles"
    return {"mode": mode, "pool": str(конф.get("pool") or "")}


async def каскад_маршрута_прогонов() -> list[str] | None:
    """Каскад, если прогоны переведены на пул. None — профильный путь (дефолт).
    Пул сняли/стёрли — тоже None: честно вернуться к профилям, а не ронять прогоны."""
    from . import admin_store
    м = await маршрут_прогонов()
    if м["mode"] != "pool" or not м["pool"]:
        return None
    пулы = (await admin_store.all()).get("llmPools") or []
    пул = next((p for p in пулы if str(p.get("id")) == м["pool"]), None)
    if not пул:
        return None
    return каскад_пула(пул)


# ── лимиты по скоупам: soft предупреждает, hard отказывает 402/429 ───────────────────────
async def лимиты_скоупа(kind: str, id_: str) -> dict | None:
    if not _has_pg():
        return None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT soft_rub, hard_rub, window_sec FROM llm_limits "
            "WHERE scope_kind=%s AND scope_id=%s", (kind, id_))
        r = await cur.fetchone()
    if not r or (r[0] is None and r[1] is None):
        return None
    return {"soft_rub": float(r[0]) if r[0] is not None else None,
            "hard_rub": float(r[1]) if r[1] is not None else None,
            "window_sec": int(r[2] or 86400)}


async def потрачено(kind: str, id_: str, окно_сек: int = 86400) -> float:
    if not _has_pg():
        return 0.0
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT COALESCE(SUM(rub),0) FROM llm_spend_log "
            "WHERE scope_kind=%s AND scope_id=%s AND at > now() - make_interval(secs => %s)",
            (kind, id_, окно_сек))
        return float((await cur.fetchone())[0] or 0)


async def записать_трату(*, руб: float, provider: str = "", model: str = "",
                         scope_kind: str = "user", scope_id: str = "",
                         run_id: str = "") -> None:
    """Факт потраченного — основа лимитов. Пишем всегда: без журнала трат лимит
    считается по домыслу."""
    if not _has_pg() or руб <= 0:
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO llm_spend_log(rub, provider, model, scope_kind, scope_id, run_id) "
            "VALUES(%s,%s,%s,%s,%s,%s)",
            (float(руб), provider[:60], model[:80], scope_kind, scope_id, run_id[:60]))


class LimitExceeded(Exception):
    """Hard-лимит: 402 (стоимость) / 429 (квота) + Retry-After. Ветка пула —
    деградация на следующего участника НЕ делается: лимит скоупа не лечится
    другой моделью — лечится решением человека."""
    def __init__(self, kind: str, id_: str, что: str, retry_after: int):
        self.status = 402 if "стоим" in что else 429
        self.retry_after = retry_after
        super().__init__(f"лимит {kind}:{id_} — {что}; повтор через {retry_after} с")


async def проверить_скоуп(kind: str, id_: str) -> dict | None:
    """Вернуть {уровень, потрачено, лимит} для soft-предупреждения; поднять
    LimitExceeded при hard. None — скоуп без лимита, работать как раньше."""
    лим = await лимиты_скоупа(kind, id_)
    if not лим:
        return None
    окно = лим["window_sec"]
    потрачено_ = await потрачено(kind, id_, окно)
    if лим["hard_rub"] is not None and потрачено_ >= лим["hard_rub"]:
        obs.log_event("warn", "llm.limit.hard", scope=kind + ":" + id_,
                      spent=round(потрачено_, 2), hard=лим["hard_rub"])
        raise LimitExceeded(kind, id_, "лимит стоимости исчерпан",
                            retry_after=max(60, окно - int(time.time() % окно)))
    if лим["soft_rub"] is not None and потрачено_ >= лим["soft_rub"]:
        obs.log_event("info", "llm.limit.soft", scope=kind + ":" + id_,
                      spent=round(потрачено_, 2), soft=лим["soft_rub"])
        return {"уровень": "soft", "потрачено": round(потрачено_, 2), "лимит": лим["soft_rub"],
                "окно_с": окно}
    return None

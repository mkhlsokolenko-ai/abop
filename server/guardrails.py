# -*- coding: utf-8 -*-
"""Guardrails-лайт: метки Trust × Audience на вызовы тулов (FR-9, ADR-094).

Проблема (Archestra OpenAPPA, перенос механики без кода — AGPL): action-гейт
различает только «можно/нельзя» по scope семьи. Он не отличает «данные из письма
внешнего контрагента» от «ведомости клиента»: письмо контрагента может нести
инъекцию, и тул, исполненный по его словам, уводит данные наружу под видом работы.

Здесь — лайт-версия: сессия прогона несёт метку из двух осей:

- Trust (доверие источника): кто написал текст, который повлиял на этот вызов —
  пользователь (highest), внутренняя система, внешний контрагент/письмо (low);
- Audience (аудитория данных): кому можно видеть результат — внутренние, клиент,
  внешний мир.

Каждый тул объявляет delta (как результат меняет метку) и requires (какая метка
нужна на входе). Несовпадение — блокировка ДО вызова, детерминированным кодом
вне цикла агента: инъекция в контент не влияет на решение. Блокировка не тупик:
remedies — human-approval на конкретный вызов (стык с ADR-087), санитайзер
(server/safety.py), attest-schema. Правила — данные в PG с валидацией перед
сменой (неработающее изменение не выключает действующую политику).
"""
from __future__ import annotations

import json
import os

from . import audit_store

TRUST_LEVELS = {"user": 3, "system": 2, "internal": 2, "counterparty": 1, "letter": 1}
AUDIENCE_LEVELS = {"internal": 2, "client": 1, "external": 0}

# Тул → {delta_audience: насколько ПОВЫШАЕТ (ограничивает) аудиторию результата,
#         min_trust: минимальное доверие источника на входе,
#         max_audience_delta: потолок снижения аудитории}
# v1 — лайт: три осмысленных правила, остальное — данные в PG (rules_store).
TOOL_RULES: dict[str, dict] = {
    # письмо/публикация наружу: результат виден внешнему миру — аудитория падает до external,
    # доверие источника не ниже system (по письму контрагента писать наружу нельзя)
    "email_send":        {"max_audience": "external", "min_trust": "system"},
    "bookstack_publish": {"max_audience": "client",   "min_trust": "system"},
    # команда системе: наружу уходит структура — аудитория external
    "bus_publish":       {"max_audience": "external", "min_trust": "user"},
    # чтение данных: не меняет аудиторию, требует любого доверия
    "data_query":        {"max_audience": "internal", "min_trust": "counterparty"},
    # песочница: исполняет код — код мог родиться из недоверенного текста
    "sandbox_python":    {"max_audience": "internal", "min_trust": "user"},
    # сессии песочницы (срез 3): тот же исполняемый код, только многошаговый
    "sandbox_open":      {"max_audience": "internal", "min_trust": "user"},
    "sandbox_exec":      {"max_audience": "internal", "min_trust": "user"},
    "sandbox_close":     {"max_audience": "internal", "min_trust": "user"},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS guardrail_rules (
    tool       TEXT PRIMARY KEY,
    rule       JSONB NOT NULL DEFAULT '{}'::jsonb,   -- {max_audience, min_trust, почему}
    enabled    BOOLEAN NOT NULL DEFAULT TRUE,
    updated_by TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

_MEM_RULES: dict[str, dict] = {}


def _has_pg() -> bool:
    from .config import settings
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)
    await перезагрузить()


async def перезагрузить() -> None:
    """Правила из PG ложатся ПОВЕРХ зашитых: правило данных сильнее кода (ADR-053)."""
    global _MEM_RULES
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT tool, rule, enabled FROM guardrail_rules WHERE enabled=TRUE")
            _MEM_RULES = {r[0]: (r[1] if isinstance(r[1], dict) else json.loads(r[1] or "{}"))
                          for r in await cur.fetchall()}


def _правило(тул: str) -> dict:
    """Действующее правило тула: PG-правило поверх зашитого; нет ни того ни другого —
    консервативное «только чтение» (min_trust=system, audience=internal)."""
    if тул in _MEM_RULES:
        return _MEM_RULES[тул]
    return TOOL_RULES.get(тул, {"max_audience": "internal", "min_trust": "system"})


def оценить(тул: str, *, trust: str, audience: str) -> dict:
    """Решение по вызову. Чистая функция — тестируется без БД и без модели.

    Возвращает {allowed, почему, remedy} — блокировка несёт путь решения, а не голый отказ.
    """
    правило = _правило(тул)
    тр = str(trust or "user").lower()
    ауд = str(audience or "internal").lower()
    мин_тр = str(правило.get("min_trust") or "system").lower()
    макс_ауд = str(правило.get("max_audience") or "internal").lower()
    если = TRUST_LEVELS.get(тр, 3), TRUST_LEVELS.get(мин_тр, 2)
    if если[0] < если[1]:
        return {"allowed": False,
                "почему": f"источник «{тр}» недостоверен для «{тул}»: нужно «{мин_тр}» — "
                          f"текст внешнего источника не может приказывать этот вызов "
                          f"(инъекция не влияет: решает код, не модель)",
                "remedy": "human-approval: подтвердите вызов руками (заявка со сроком) "
                          "или заведите источник как доверенный в правилах"}
    if AUDIENCE_LEVELS.get(ауд, 2) < AUDIENCE_LEVELS.get(макс_ауд, 2):
        return {"allowed": False,
                "почему": f"аудитория «{ауд}» уже разрешённого потолка «{макс_ауд}» для «{тул}»",
                "remedy": "сузьте аудиторию сессии или поднимите потолок правила (данные, не код)"}
    return {"allowed": True,
            "новая_аудитория": макс_ауд if AUDIENCE_LEVELS.get(макс_ауд, 2) < AUDIENCE_LEVELS.get(ауд, 2) else ауд,
            "почему": ""}


async def проверить_вызов(тул: str, *, trust: str, audience: str, actor: str = "система",
                          контекст: str = "") -> dict:
    """Обёртка для run_tool: решение + журнал блокировок. Блокировка — тоже событие,
    источник настройки правил (какие тулы кем блокируются) — сами данные журнала."""
    решение = оценить(тул, trust=trust, audience=audience)
    if not решение.get("allowed"):
        try:
            await audit_store.record(actor, "guardrail.block", тул,
                                     {"trust": trust, "audience": audience,
                                      "почему": решение.get("почему", ""),
                                      "контекст": контекст[:120]})
        except Exception:  # noqa: BLE001 — журнал не роняет вызов
            pass
    return решение


def метка_источника(откуда: str) -> str:
    """Человекочитаемый источник → Trust. Письмо/контрагент — недоверенные по умолчанию;
    пользователь и внутренние системы — доверенные. Это правило, а не догадка."""
    о = str(откуда or "").lower()
    if "письм" in о or "mail" in о or "контрагент" in о or "counterparty" in о or "эдо" in о:
        return "counterparty"
    if "пользовател" in о or "user" in о or "чат" in о:
        return "user"
    return "system"

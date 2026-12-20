# -*- coding: utf-8 -*-
"""Модельная политика шлюза LLM (FR-EF-03; R-01/R-02/R-06 референса — анти-паттерны).

Шлюз не пускает вызов «мимо политики»: у ключа/роли/отдела есть allowlist моделей,
каскад СУЖАЕТСЯ пересечением с ним (переход только внутри разрешённого — анти-R01),
а «нет политики или нет пула» — честный 403 с причиной, не тихий уход к глобальному
маршруту (анти-R02). Слои пересекаются: глобал ∩ роль ∩ отдел ∩ ключ — каждый пустой
слой не ограничивает; все пустые = политики нет (разрешено всё, как до R-04).

Хранение — admin_config `llmModelPolicy` рядом с llmPools/llmRouting (конфигурация
инсталляции, ADR-053: правится без деплоя):
    {"failClosed": bool, "default": [...], "roles": {"manager": [...]},
     "departments": {"audit": [...]}}
Per-key список живёт в llm_keys.allowed_models (JSONB) — ключ сужает дальше.
"""
from __future__ import annotations

from . import observability as obs

КЛЮЧ_КОНФИГА = "llmModelPolicy"


async def политика() -> dict:
    """Политика инсталляции — нормализованная. failClosed по умолчанию выключен:
    включение — осознанное решение (мягкая посадка существующих вызовов)."""
    конф = (await _конфиг()).get(КЛЮЧ_КОНФИГА) or {}
    if not isinstance(конф, dict):
        конф = {}
    роли = {str(k): _список(конф.get("roles", {}).get(k) if isinstance(конф.get("roles"), dict) else None)
            for k in ("analyst", "manager", "support", "admin")}
    отделы = {str(k): _список(v) for k, v in (конф.get("departments") or {}).items()
              if isinstance(v, (list, tuple))}
    return {"failClosed": bool(конф.get("failClosed")),
            "default": _список(конф.get("default")),
            "roles": {k: v for k, v in роли.items() if v},
            "departments": {k: v for k, v in отделы.items() if v}}


async def сохранить(тело: dict, editor: str) -> dict:
    """PUT /api/llm/model-policy: валидация + запись. Модели-кандидаты не сверяем жёстко —
    реестр живой (свой бокс добавляется без правки политики), лишнее имя в allowlist безвредно:
    разрешение не даёт вызвать несуществующую модель."""
    из_тела = тело or {}
    try:
        п = {"failClosed": bool(из_тела.get("failClosed")),
             "default": _список(из_тела.get("default")),
             "roles": {},
             "departments": {}}
        роли = из_тела.get("roles") or {}
        if isinstance(роли, dict):
            п["roles"] = {str(k).strip(): _список(роли.get(k))
                          for k in ("analyst", "manager", "support", "admin")
                          if _список(роли.get(k))}
        отделы = из_тела.get("departments") or {}
        if isinstance(отделы, dict):
            п["departments"] = {str(k).strip(): _список(v) for k, v in отделы.items()
                                if _список(v)}
    except (TypeError, ValueError):
        raise ValueError("llmModelPolicy: default/roles/departments — списки имён моделей")
    await _save(КЛЮЧ_КОНФИГА, п, editor=editor)
    return п


def разрешённые_слоями(пол: dict, *, level: str = "", department: str = "",
                       allowed_key: list[str] | None = None) -> list[str] | None:
    """Пересечение слоёв политики. None — политики нет (разрешено всё); список —
    allowlist (может быть широким, но непустым: пустое пересечение непустых слоёв
    означает запрет, а не «без политики»)."""
    слои = [пол.get("default") or [],
            (пол.get("roles") or {}).get(str(level or "")) or [],
            (пол.get("departments") or {}).get(str(department or "")) or [],
            [str(m) for m in (allowed_key or [])]]
    непустые = [s for s in слои if s]
    if not непустые:
        return None
    итог = set(непустые[0])
    for s in непустые[1:]:
        итог &= set(s)
    return sorted(итог)


async def разрешённые(u: dict | None = None, ключ: dict | None = None) -> list[str] | None:
    """Эффективный allowlist для человека (JWT) и/или виртуального ключа.
    Внешний вызов по ключу — роли нет (нет JWT): работают global ∩ department(ключа) ∩ ключ.
    Шаг 6 прав (G3): через гейт `models` — рядом со старой политикой считается allowlist по виду
    `models` эффекта субъекта (у ключа — его владельца); в enforce отдаёт он."""
    пол = await политика()
    legacy = разрешённые_слоями(
        пол,
        level=str((u or {}).get("level") or ""),
        department=str((u or {}).get("department") or (ключ or {}).get("department") or ""),
        allowed_key=(ключ or {}).get("allowed_models") if ключ else None)
    from .rights import gates
    if (await gates.modes()).get("models", "off") == "off":
        return legacy
    eff = gates.effect()                                             # эффект задачи запроса (deps.user → prepare)
    if eff is None:
        if u is not None:
            eff = await gates.caller_effect(u)
        elif (ключ or {}).get("sub"):
            eff = await gates.subject_effect(str(ключ["sub"]))
    return gates.models_gate(legacy, eff=eff)


def сузить(каскад: list[str] | None, allow: list[str] | None) -> list[str] | None:
    """Каскад не расширяет разрешение (анти-R01): итог — пересечение в ПОРЯДКЕ каскада.
    allow=None — политики нет, каскад как есть; пустой итог при заданном allow — запрет
    (вызывающий обязан ответить 403, а не подменой)."""
    if allow is None:
        return каскад
    ра = set(allow)
    return [m for m in (каскад or []) if m in ра]


async def видимый_каскад(u: dict | None, каскад: list[str] | None) -> list[str]:
    """Витрина для человека — баннер (/api/llm/status) и /api/models: каскад ∩ его allowlist,
    ровно то, чем ответит чат (routes/chat.py сужает тем же сузить). Политики нет — каскад
    как есть; пусто — человек видит честное «нет моделей», а не первую модель, которая ему
    откажет. Модель и маршрут не выбирает — только срезает запретное."""
    return list(сузить(каскад or [], await разрешённые(u=u)) or [])


async def _конфиг() -> dict:
    from . import admin_store
    return await admin_store.all()


async def _save(key: str, value, editor: str) -> None:
    from . import admin_store
    await admin_store.save(key, value, editor=editor)


def _список(значение) -> list[str]:
    if not isinstance(значение, (list, tuple)):
        return []
    out = [str(m or "").strip() for m in значение if str(m or "").strip()]
    return list(dict.fromkeys(out))


def алерт_80(ключ_id: str, потрачено: float, лимит: float | None) -> None:
    """Алерты 80% (задача R-04): событие в наблюдаемость — панель/канал подключат позже."""
    if not лимит or лимит <= 0:
        return
    if потрачено >= 0.8 * лимит:
        obs.log_event("warn", "llm.key.quota80", key=ключ_id,
                      потрачено=round(потрачено, 2), лимит=лимит,
                      процентов=round(100 * потрачено / лимит, 1))

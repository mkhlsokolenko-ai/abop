# -*- coding: utf-8 -*-
"""Реестр LLM-провайдеров: любая модель по API-ключу, без кода (ADR-091).

Сегодня `_route` в clients.py делит мир на два — свой бокс и RouteAI. Хотите Claude,
Kimi, GLM, DeepSeek напрямую — только через RouteAI-каскад и только если он их везёт.
Реестр делает источник моделей ДАННЫМИ: провайдер = base_url + ключ + модели с ценами;
подключение — в интерфейсе (Настройки → Модели, рядом с адресом бокса), без деплоя.

Кэш ин-процесс (как навыки): clients._route синхронный и горячий — PG на каждом
вызове модели был бы безумием. Инвалидация — cachebus-ом (правка в одной реплике
долетает до всех), загрузка — на старте.

Ключи: в ответах API — только маска; полный ключ читает исключительно clients._route.
"""
from __future__ import annotations

import json
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_providers (
    id        TEXT PRIMARY KEY,
    name      TEXT NOT NULL DEFAULT '',
    base_url  TEXT NOT NULL,
    api_key   TEXT NOT NULL DEFAULT '',
    enabled   BOOLEAN NOT NULL DEFAULT TRUE,
    models    JSONB NOT NULL DEFAULT '[]'::jsonb,   -- [{id, input_rub, output_rub}]
    note      TEXT NOT NULL DEFAULT '',
    added_by  TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS llm_accounts (
    id          TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL,
    api_key     TEXT NOT NULL DEFAULT '',
    enabled     BOOLEAN NOT NULL DEFAULT TRUE,
    note        TEXT NOT NULL DEFAULT '',
    added_by    TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_llm_accounts_provider ON llm_accounts (provider_id);
"""

_MEM: list[dict] = []          # кэш: [{id, name, base_url, api_key, enabled, models, accounts}]
_LOADED: float = 0.0
_ACCT_COOLDOWN: dict[str, float] = {}   # «провайдер/учётка» → unix-до (P2-7)
_RR: dict[str, int] = {}                # round-robin: провайдер → следующее смещение


def _has_pg() -> bool:
    from .config import settings
    return bool(settings.pg_dsn)


def маска(ключ: str) -> str:
    к = str(ключ or "")
    if len(к) <= 8:
        return "***" if к else ""
    return к[:4] + "***" + к[-4:]


async def перезагрузить() -> list[dict]:
    """Загрузить реестр в кэш. Пустой PG — пустой реестр: мир как раньше, два маршрута."""
    global _MEM, _LOADED
    if _has_pg():
        from .db import _conn
        rows = []
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT id,name,base_url,api_key,enabled,models FROM llm_providers ORDER BY id")
            for r in await cur.fetchall():
                rows.append({"id": r[0], "name": r[1], "base_url": r[2], "api_key": r[3],
                             "enabled": bool(r[4]), "models": r[5] if isinstance(r[5], list) else []})
            # P2-7: учётки пула едут в кэш тем же выстрелом — _route горячий, PG на нём был бы безумием
            cur = await conn.execute(
                "SELECT id,provider_id,api_key,enabled,note FROM llm_accounts ORDER BY id")
            учётки: dict[str, list[dict]] = {}
            for r in await cur.fetchall():
                учётки.setdefault(r[1], []).append(
                    {"id": r[0], "api_key": r[2], "enabled": bool(r[3]), "note": r[4] or ""})
            for row in rows:
                row["accounts"] = учётки.get(row["id"], [])
        _MEM = rows
    _LOADED = time.time()
    return _MEM


def все_включённые() -> list[dict]:
    return [п for п in _MEM if п.get("enabled")]


def найти_модель(модель: str) -> dict | None:
    """Провайдер для имени модели: точное совпадение id модели или префикс «провайдер/…».
    Первый включённый выигрывает — порядок в реестре и есть приоритет."""
    м = str(модель or "").strip()
    if not м:
        return None
    for п in все_включённые():
        if м.startswith(str(п["id"]) + "/"):
            return {**п, "real_model": м.split("/", 1)[1]}
    for п in все_включённые():
        for м2 in (п.get("models") or []):
            if str(м2.get("id")) == м:
                return {**п, "real_model": м}
    return None


# ── P2-7: пул учёток провайдера ─────────────────────────────────────────────────────────────
def за_ошибку_учётки(acct: str, код: str) -> None:
    """Провал учётки — уход в cooldown. Тот же масштаб, что у моделей (FR-7):
    квота (retriable) — короткий отстой, ключ отвергнут — надолго: повтор того же
    лица бессмыслен, пока человек не заменит ключ."""
    from . import failure_codes as fc
    from . import model_pools as mp
    долго = not fc.retriable(код)
    _ACCT_COOLDOWN[str(acct)] = time.time() + mp.COOLDOWN_SEC * (6 if долго else 1)
    try:
        from . import observability as obs
        obs.log_event("warn", "llm.account.cooldown", учётка=acct, код=код,
                      секунд=mp.COOLDOWN_SEC * (6 if долго else 1))
    except Exception:  # noqa: BLE001 — лог не причина остывать
        pass


def учётка_в_cooldown(acct: str) -> bool:
    до = _ACCT_COOLDOWN.get(str(acct), 0)
    if до < time.time():
        _ACCT_COOLDOWN.pop(str(acct), None)
        return False
    return True


def пул_модели(модель: str) -> dict | None:
    """Живые ключи модели: {base_url, real_model, ключи:[{key, acct}]}.

    Пул учёток (P2-7) ротируется round-robin — каждый вызов начинает со следующей
    учётки, нагрузка размазывается, отказ одной не рвёт запрос (clients.chat
    перебирает ключи до первой удачи). Учётки есть — пул только из них; нет — ключ
    провайдера единственным участником (мир до пула, совместимость данных).
    Остывшие (cooldown) учётки в пул не входят. None — модель не из реестра
    (local/RouteAI): пул не участвует, живёт прежний маршрут.
    """
    п = найти_модель(модель)
    if not п:
        return None
    from . import secrets as _sec
    pid = str(п["id"])
    учётки = [а for а in (п.get("accounts") or []) if а.get("enabled")]
    ключи = []
    if учётки:
        for а in учётки:
            acct = f"{pid}/{а['id']}"
            if учётка_в_cooldown(acct):
                continue
            ключи.append({"key": _sec.разрешить(а.get("api_key")), "acct": acct})
    else:
        ключ = _sec.разрешить(п.get("api_key"))
        if ключ:
            ключи = [{"key": ключ, "acct": f"{pid}/-"}]
    n = len(ключи)
    if n > 1:  # ротация со смещения: где закончили в прошлый раз — оттуда и начнём
        смещ = _RR.get(pid, 0)
        _RR[pid] = смещ + 1
        ключи = ключи[смещ % n:] + ключи[:смещ % n]
    return {"base_url": п["base_url"], "real_model": п.get("real_model") or модель, "ключи": ключи}


def цены(модель: str) -> tuple[float, float] | None:
    """Тариф модели из реестра (₽/1M токенов вход/выход) — кормит FR-7 без правки кода.

    Имя приходит в двух написаниях: журнал вызовов пишет с префиксом провайдера
    («deepseek/deepseek-v4-pro»), интерфейс и реестр — без («deepseek-v4-pro»).
    Сравниваем оба, как `найти_модель` делает для выбора провайдера: тариф не должен
    зависеть от того, как назвали модель в журнале.
    """
    м = str(модель or "")
    кандидаты = {м, м.split("/", 1)[1]} if "/" in м else {м}
    for п in все_включённые():
        for м2 in (п.get("models") or []):
            if str(м2.get("id")) in кандидаты and м2.get("input_rub") is not None:
                return (float(м2["input_rub"]), float(м2["output_rub"]))
    return None


async def список_для_api() -> list[dict]:
    """Реестр для интерфейса: ключи маской, реальный ключ не покидает сервер.
    Для ссылки `vault:<имя>` маска не раскрывает даже префикс ключа — только склад."""
    from . import secrets as _sec
    await _ensure()
    return [{"id": п["id"], "name": п["name"], "base_url": п["base_url"],
             "ключ": "***" if _sec.это_ссылка(п.get("api_key")) else маска(п.get("api_key")),
             "секрет_в": "vault" if _sec.это_ссылка(п.get("api_key")) else "pg",
             "enabled": п["enabled"],
             "учётки": [{"id": а["id"],
                         "ключ": "***" if _sec.это_ссылка(а.get("api_key")) else маска(а.get("api_key")),
                         "enabled": а.get("enabled", True), "note": а.get("note", "")}
                        for а in (п.get("accounts") or [])],
             "модели": п.get("models") or [], "note": п.get("note", "")}
            for п in _MEM]


async def сохранить(провайдер: dict, кем: str = "dev") -> dict:
    """Создать/обновить. Пустой api_key при обновлении — ключ НЕ меняется (не гоняем
    секрет туда-сюда: интерфейс шлёт маску, реальный ключ живёт в PG)."""
    import secrets as _secrets
    if not _has_pg():
        raise RuntimeError("реестр провайдеров требует Postgres")
    from . import secrets as _sec
    from .db import _conn
    pid = str(провайдер.get("id") or "").strip() or ("prov-" + _secrets.token_hex(3))
    base = str(провайдер.get("base_url") or "").strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ValueError("base_url обязан начинаться с http(s)://")
    модели = провайдер.get("модели") or провайдер.get("models") or []
    модели = [{"id": str(м.get("id") or ""), "input_rub": м.get("input_rub"),
               "output_rub": м.get("output_rub")} for м in модели if str(м.get("id") or "").strip()]
    async with _conn() as conn:
        ключ = str(провайдер.get("api_key") or "").strip()
        if ключ and (маскирован(ключ) or _sec.это_ссылка(ключ) or not ключ):
            ключ = ""   # маска/ссылка/пусто — не трогаем существующий ключ
        if ключ and _sec.бэкенд() == "vault":
            # P0-4: значение — в менеджер, в PG — только ссылка. Нет Vault — ошибка
            # сохраняется как есть (fail-closed), ключ в базу не попадает.
            ключ = _sec.записать(f"providers/{pid}", ключ)
        if ключ:
            await conn.execute(
                "INSERT INTO llm_providers(id,name,base_url,api_key,enabled,models,note,added_by) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, base_url=EXCLUDED.base_url, "
                "api_key=EXCLUDED.api_key, enabled=EXCLUDED.enabled, models=EXCLUDED.models, note=EXCLUDED.note",
                (pid, str(провайдер.get("name") or pid), base, ключ, bool(провайдер.get("enabled", True)),
                 json.dumps(модели, ensure_ascii=False), str(провайдер.get("note") or ""), кем))
        else:
            await conn.execute(
                "INSERT INTO llm_providers(id,name,base_url,api_key,enabled,models,note,added_by) "
                "VALUES(%s,%s,%s,'',%s,%s,%s,%s) "
                "ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, base_url=EXCLUDED.base_url, "
                "enabled=EXCLUDED.enabled, models=EXCLUDED.models, note=EXCLUDED.note",
                (pid, str(провайдер.get("name") or pid), base, bool(провайдер.get("enabled", True)),
                 json.dumps(модели, ensure_ascii=False), str(провайдер.get("note") or ""), кем))
    await перезагрузить()
    try:
        from . import cachebus
        await cachebus.notify("providers")
    except Exception:  # noqa: BLE001 — кэш-шина опциональна
        pass
    return {"id": pid, "base_url": base}


def маскирован(ключ: str) -> bool:
    к = str(ключ or "")
    return "***" in к


async def удалить(pid: str) -> None:
    if not _has_pg():
        return
    from . import secrets as _sec
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute("SELECT api_key FROM llm_providers WHERE id=%s", (pid,))
        r = await cur.fetchone()
        # учётки пула (P2-7) уходят вместе с провайдером — не оставлять сирот
        cur = await conn.execute(
            "SELECT id,api_key FROM llm_accounts WHERE provider_id=%s", (pid,))
        учётки = await cur.fetchall()
        await conn.execute("DELETE FROM llm_accounts WHERE provider_id=%s", (pid,))
        await conn.execute("DELETE FROM llm_providers WHERE id=%s", (pid,))
    # Секрет провайдера в менеджере удаляем вместе с записью; ошибка склада не
    # отменяет удаление из реестра (иначе запись осталась бы висеть).
    if r and _sec.это_ссылка(r[0]):
        try:
            _sec.удалить(str(r[0])[len("vault:"):])
        except Exception as ex:  # noqa: BLE001
            from . import observability as _obs
            _obs.log_event("warn", "secrets.delete_failed", provider=pid, error=str(ex)[:120])
    await перезагрузить()
    try:
        from . import cachebus
        await cachebus.notify("providers")
    except Exception:  # noqa: BLE001 — кэш-шина опциональна
        pass
    for а in учётки:
        if _sec.это_ссылка(а[1]):
            try:
                _sec.удалить(str(а[1])[len("vault:"):])
            except Exception:  # noqa: BLE001 — реестр важнее склада
                pass


async def учётка_сохранить(pid: str, тело: dict, кем: str = "dev") -> dict:
    """Добавить/обновить учётку пула (P2-7). Пустой/замаскированный api_key при
    обновлении — ключ не меняется (как у провайдера: интерфейс шлёт маску).
    Ключ — в менеджер секретов, если он бэкенд: в PG только ссылка (P0-4)."""
    import secrets as _secrets
    if not _has_pg():
        raise RuntimeError("пул учёток требует Postgres")
    from . import secrets as _sec
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute("SELECT 1 FROM llm_providers WHERE id=%s", (pid,))
        if not await cur.fetchone():
            raise ValueError(f"провайдер {pid} не найден")
        aid = str((тело or {}).get("id") or "").strip() or ("acct-" + _secrets.token_hex(3))
        ключ = str((тело or {}).get("api_key") or "").strip()
        if ключ and (маскирован(ключ) or _sec.это_ссылка(ключ)):
            ключ = ""   # маска/ссылка — не трогаем существующий ключ
        if ключ and _sec.бэкенд() == "vault":
            ключ = _sec.записать(f"providers/{pid}/accounts/{aid}", ключ)
        if ключ:
            await conn.execute(
                "INSERT INTO llm_accounts(id,provider_id,api_key,enabled,note,added_by) "
                "VALUES(%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (id) DO UPDATE SET api_key=EXCLUDED.api_key, enabled=EXCLUDED.enabled, note=EXCLUDED.note",
                (aid, pid, ключ, bool((тело or {}).get("enabled", True)),
                 str((тело or {}).get("note") or ""), кем))
        else:
            await conn.execute(
                "INSERT INTO llm_accounts(id,provider_id,api_key,enabled,note,added_by) "
                "VALUES(%s,%s,'',%s,%s,%s) "
                "ON CONFLICT (id) DO UPDATE SET enabled=EXCLUDED.enabled, note=EXCLUDED.note",
                (aid, pid, bool((тело or {}).get("enabled", True)),
                 str((тело or {}).get("note") or ""), кем))
    await перезагрузить()
    try:
        from . import cachebus
        await cachebus.notify("providers")
    except Exception:  # noqa: BLE001 — кэш-шина опциональна
        pass
    return {"id": aid, "provider_id": pid}


async def учётка_удалить(pid: str, aid: str) -> None:
    if not _has_pg():
        return
    from . import secrets as _sec
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT api_key FROM llm_accounts WHERE id=%s AND provider_id=%s", (aid, pid))
        r = await cur.fetchone()
        await conn.execute("DELETE FROM llm_accounts WHERE id=%s AND provider_id=%s", (aid, pid))
    if r and _sec.это_ссылка(r[0]):
        try:
            _sec.удалить(str(r[0])[len("vault:"):])
        except Exception as ex:  # noqa: BLE001
            from . import observability as _obs
            _obs.log_event("warn", "secrets.delete_failed", account=aid, error=str(ex)[:120])
    await перезагрузить()
    try:
        from . import cachebus
        await cachebus.notify("providers")
    except Exception:  # noqa: BLE001 — кэш-шина опциональна
        pass


async def _ensure() -> None:
    if _LOADED:
        return
    await перезагрузить()


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)
    await перезагрузить()

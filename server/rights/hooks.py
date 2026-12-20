# -*- coding: utf-8 -*-
"""Крючки шага 5 плана прав (docs/ACCESS_RIGHTS_IMPL_PLAN.md §5): «отзыв одним действием» по сторонним
сторам и закрытие сессий при смене роли или отдела.

Каждый стор обрабатывается отдельно: упавший стор не оставляет субъекта с половиной отзыва — в результат
он попадает как "error", остальные обрабатываются. Без владельца по sub крючок не трогает: рабочие копии
репозиториев принадлежат подзадаче и отделу (`worktrees.py`), расписания не выключаются вручную — их держит
гейт `schedule` (шаг 4): владелец без права или отключённый в realm → срабатывание пропускается.
"""
from __future__ import annotations

import logging

from .. import kc_admin
from . import store, subjects

log = logging.getLogger("abop.rights.hooks")

# что в записи человека меняет права: лестничная роль, отдел, включён ли аккаунт
_КЛЮЧИ_ПРАВ = ("roles", "department", "enabled")


async def close_sessions(kind: str, rec: dict) -> bool:
    """Эпоха сессий субъекта + logout в Keycloak (для человека). Выпущенный токен с iat < эпохи
    отклоняется первым же запросом (401 stale_token). True — Keycloak гасил живые входы."""
    await store.bump_epoch(kind=kind, subject_id=rec["id"], dept_id=rec.get("dept_id") or rec.get("family"))
    if kind != "user" or not kc_admin.configured():
        return False
    r = await kc_admin.call("POST", f"/admin/realms/{kc_admin.realm()}/users/{rec['id']}/logout")
    return 200 <= r.status < 300


def identity_changed(before: dict, after: dict) -> list[str]:
    """Какие из влияющих на права полей поменялись (`roles`, `department`, `enabled`); пусто — права те же.
    Роль — множеством: порядок в realm не значим."""
    out: list[str] = []
    for k in _КЛЮЧИ_ПРАВ:
        a, b = before.get(k), after.get(k)
        if k == "roles":
            a, b = sorted(a or []), sorted(b or [])
        if a != b:
            out.append(k)
    return out


async def on_identity_change(uid: str, before: dict, after: dict, *, by: str) -> list[str]:
    """Смена роли, отдела или отключение аккаунта (правка в Keycloak, SCIM) → закрыть сессии:
    эпоха + logout, аудит `session_close`. Возвращает то, что поменялось (пусто — ничего не сделано)."""
    changed = identity_changed(before, after)
    if not changed:
        return []
    await close_sessions("user", {"id": uid, "dept_id": after.get("dept_id") or ""})
    await store.audit(actor_sub=by, action="session_close", subject_kind="user", subject_id=uid,
                      after={"changed": changed}, reason="смена роли/отдела/статуса в realm")
    return changed


async def revoke_keys(sub: str, by: dict) -> int:
    """Все активные ключи `vk-` субъекта погашены (история трат остаётся). `by` — админ, от чьего имени отзыв."""
    from .. import llm_keys
    n = 0
    for r in await llm_keys._все():
        if r.get("sub") == sub and r.get("active") and await llm_keys.отозвать(r["id"], by):
            n += 1
    return n


async def revoke_channel_tokens(sub: str) -> int:
    """Привязки каналов субъекта (Telegram и др.) отозваны и сняты из кэша."""
    from .. import channel_tokens
    n = 0
    for r in await channel_tokens.мои(sub):
        if await channel_tokens.отозвать(sub, r["id"]):
            n += 1
    return n


async def revoke_client(cid: str, by: dict, reason: str) -> int:
    """Сам клиент (субъект `service`): аккаунт отключён, токен больше не выдаётся (410)."""
    from ..routes.mcp_gateways import client_revoke
    await client_revoke(cid, {"reason": reason}, by)
    return 1


async def revoke_mcp_clients(sub: str, by: dict, reason: str) -> int:
    """OAuth-клиенты шлюза, заведённые субъектом (G8: `created_by_sub` сервис-аккаунта), отозваны —
    аккаунт отключён, открытые сессии клиента гаснут при следующем вызове."""
    n = 0
    for s in await subjects.services():
        if (s.get("created_by_sub") or "") != sub:
            continue
        try:
            n += await revoke_client(str(s.get("client_id") or ""), by, reason)
        except Exception:  # noqa: BLE001 — один клиент не останавливает отзыв остальных
            log.warning("rights.hooks: клиент MCP %s не отозван", s.get("client_id"), exc_info=True)
    return n


async def revoke_stores(kind: str, rec: dict, *, by: dict, reason: str) -> dict:
    """Отзыв субъекта по сторонним сторам: `{стор: сколько отозвано}`, упавший стор — "error".
    `by` — админ, от чьего имени идёт отзыв (ключи и клиенты проверяют уровень)."""
    sub = str(rec.get("id") or "")
    if kind == "user":
        шаги = (("llm_keys", lambda: revoke_keys(sub, by)),
                ("channel_tokens", lambda: revoke_channel_tokens(sub)),
                ("mcp_clients", lambda: revoke_mcp_clients(sub, by, reason)))
    elif kind == "service":
        шаги = (("mcp_client", lambda: revoke_client(str(rec.get("client_id") or ""), by, reason)),)
    else:
        шаги = ()
    out: dict = {}
    for имя, шаг in шаги:
        try:
            out[имя] = await шаг()
        except Exception:  # noqa: BLE001 — стор за стором; ошибка видна в результате
            log.warning("rights.hooks: стор %s не отозван (%s %s)", имя, kind, sub, exc_info=True)
            out[имя] = "error"
    return out

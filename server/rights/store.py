"""Стор прав: таблицы `rights_*` в PostgreSQL, CRUD с ключом арендатора, ревизия в той же транзакции.

Без Postgres (тесты, CLI) — те же операции в памяти; ключи памяти включают арендатора. Чтение
эффекта (`effective()`) — резолвер с кэшем ≤60 с по ревизии: смена ревизии (любая запись) меняет
ключ, окно реакции на отзыв — до TTL. План прав: docs/ACCESS_RIGHTS_IMPL_PLAN.md §3.2–3.3 (шаг 0);
заявки — шаг 3, строки тени гейтов — `gates.py` (шаг 1); уборка срока по расписанию — следующие шаги.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import date, datetime, timedelta, timezone

from ..config import settings
from ..tenancy import текущий
from . import resolver
from .resolver import Effect

# Реестры — новый вид ресурса = строка реестра + гейт (план §3.2)
RESOURCE_KINDS = ("role", "dept", "system", "tool", "models", "llm_key", "channel", "mcp_client", "agent", "workspace")
SUBJECT_KINDS = ("org", "dept", "role", "user", "agent", "service")
ACTIONS = resolver.GRANT_ACTIONS + ("narrow", "deny")
SOURCES = ("migration", "admin", "request", "seed")
AUDIT_ACTIONS = ("grant", "revoke", "expire", "request", "decide", "revoke_all", "ceiling_edit", "gate_switch",
                 "gate_deny", "session_close", "dept_edit")   # dept_edit — реестр отдела (шаг 2): руководитель, статус, кадр. ключ
STATES = ("active", "expired", "revoked")
TTL = 60.0  # кэш эффекта, секунды

SCHEMA = """
CREATE TABLE IF NOT EXISTS rights_grants (
    id            TEXT PRIMARY KEY,
    tenant        TEXT NOT NULL,
    subject_kind  TEXT NOT NULL,
    subject_id    TEXT NOT NULL DEFAULT '',
    dept_id       TEXT,
    resource_kind TEXT NOT NULL,
    resource_id   TEXT NOT NULL,
    action        TEXT NOT NULL,
    scope         JSONB NOT NULL DEFAULT '{}'::jsonb,
    source        TEXT NOT NULL,
    request_id    TEXT,
    basis         TEXT,
    granted_by    TEXT NOT NULL,
    granted_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    till          DATE,
    never         BOOLEAN NOT NULL DEFAULT false,
    state         TEXT NOT NULL DEFAULT 'active',
    revoked_by    TEXT,
    revoked_at    TIMESTAMPTZ,
    revoke_reason TEXT,
    CHECK (till IS NOT NULL OR never),
    CHECK (state IN ('active', 'expired', 'revoked'))
);
CREATE INDEX IF NOT EXISTS rights_grants_subject_idx ON rights_grants (tenant, subject_kind, subject_id, state);
CREATE INDEX IF NOT EXISTS rights_grants_resource_idx ON rights_grants (tenant, resource_kind, resource_id, state);

CREATE TABLE IF NOT EXISTS rights_requests (
    id            TEXT PRIMARY KEY,
    tenant        TEXT NOT NULL,
    subject_kind  TEXT NOT NULL,
    subject_id    TEXT NOT NULL,
    dept_id       TEXT,
    resource_kind TEXT NOT NULL,
    resource_id   TEXT NOT NULL,
    action        TEXT NOT NULL,
    scope         JSONB NOT NULL DEFAULT '{}'::jsonb,
    state         TEXT NOT NULL DEFAULT 'open',
    requested_by  TEXT NOT NULL,
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    basis         TEXT,
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    deny_reason   TEXT,
    grant_id      TEXT,
    CHECK (state IN ('open', 'granted', 'denied', 'cancelled'))
);
CREATE INDEX IF NOT EXISTS rights_requests_subject_idx ON rights_requests (tenant, subject_kind, subject_id, state);

CREATE TABLE IF NOT EXISTS rights_audit (
    id            BIGSERIAL PRIMARY KEY,
    tenant        TEXT NOT NULL,
    ts            TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor_sub     TEXT NOT NULL,
    action        TEXT NOT NULL,
    subject_kind  TEXT,
    subject_id    TEXT,
    resource_kind TEXT,
    resource_id   TEXT,
    "before"      JSONB,
    "after"       JSONB,
    reason        TEXT,
    gate          TEXT
);
CREATE INDEX IF NOT EXISTS rights_audit_tenant_idx ON rights_audit (tenant, ts);
CREATE OR REPLACE FUNCTION rights_audit_no_touch() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'rights_audit append-only: % forbidden', TG_OP USING ERRCODE = 'restrict_violation';
END $$ LANGUAGE plpgsql;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'rights_audit_ro' AND tgrelid = 'rights_audit'::regclass) THEN
        CREATE TRIGGER rights_audit_ro BEFORE UPDATE OR DELETE ON rights_audit
            FOR EACH ROW EXECUTE FUNCTION rights_audit_no_touch();
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS rights_subjects (
    tenant  TEXT NOT NULL,
    kind    TEXT NOT NULL,
    id      TEXT NOT NULL,
    dept_id TEXT,
    epoch   TIMESTAMPTZ,
    PRIMARY KEY (tenant, kind, id)
);

CREATE TABLE IF NOT EXISTS rights_meta (
    tenant   TEXT PRIMARY KEY,
    revision BIGINT NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS rights_shadow (
    id            BIGSERIAL PRIMARY KEY,
    tenant        TEXT NOT NULL,
    ts            TIMESTAMPTZ NOT NULL DEFAULT now(),
    gate          TEXT NOT NULL,
    subject_kind  TEXT,
    subject_id    TEXT,
    dept_id       TEXT,
    resource_kind TEXT,
    resource_id   TEXT,
    action        TEXT,
    legacy        BOOLEAN,
    verdict       BOOLEAN,
    code          TEXT,
    revision      BIGINT
);
CREATE INDEX IF NOT EXISTS rights_shadow_tenant_idx ON rights_shadow (tenant, ts);

CREATE TABLE IF NOT EXISTS rights_notify (
    id            BIGSERIAL PRIMARY KEY,
    tenant        TEXT NOT NULL,
    created       TIMESTAMPTZ NOT NULL DEFAULT now(),
    to_sub        TEXT NOT NULL,
    event         TEXT NOT NULL,
    flag          TEXT NOT NULL,
    subject_kind  TEXT,
    subject_id    TEXT,
    resource_kind TEXT,
    resource_id   TEXT,
    text          TEXT NOT NULL,
    payload       JSONB NOT NULL DEFAULT '{}'::jsonb,
    dedup         TEXT,
    sent_at       TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS rights_notify_dedup_idx ON rights_notify (tenant, dedup) WHERE dedup IS NOT NULL;
CREATE INDEX IF NOT EXISTS rights_notify_pending_idx ON rights_notify (to_sub, tenant, sent_at) WHERE sent_at IS NULL;
"""

_COLS = ("id tenant subject_kind subject_id dept_id resource_kind resource_id action scope source request_id basis "
         "granted_by granted_at till never state revoked_by revoked_at revoke_reason").split()
_AUDIT_COLS = ("tenant actor_sub action subject_kind subject_id resource_kind resource_id before after reason gate").split()

_MEM: dict = {}      # арендатор → {"grants": {id: строка}, "revision": int, "audit": [записи]}
_CACHE: dict = {}    # ключ эффекта → (monotonic, Effect)


def _has_pg() -> bool:
    return bool(getattr(settings, "pg_dsn", ""))


def _mem(tenant: str) -> dict:
    return _MEM.setdefault(tenant, {"grants": {}, "revision": 0, "audit": []})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _jsonable(row: dict) -> dict:
    """Копия для JSONB и памяти: даты (till, granted_at, revoked_at) — ISO-строками."""
    return {k: v.isoformat() if isinstance(v, date) else v for k, v in row.items()}


def _validate(*, subject_kind, subject_id, resource_kind, resource_id, action, source, basis, till, never) -> tuple:
    if subject_kind not in SUBJECT_KINDS:
        raise ValueError(f"subject_kind {subject_kind!r} не из реестра {SUBJECT_KINDS}")
    if resource_kind not in RESOURCE_KINDS:
        raise ValueError(f"resource_kind {resource_kind!r} не из реестра {RESOURCE_KINDS}")
    if action not in ACTIONS:
        raise ValueError(f"action {action!r} не из {ACTIONS}")
    if source not in SOURCES:
        raise ValueError(f"source {source!r} не из {SOURCES}")
    if subject_kind == "org":
        if subject_id:
            raise ValueError("строка org: subject_id пустой")
    elif not subject_id:
        raise ValueError(f"subject_kind {subject_kind}: нужен subject_id")
    if not resource_id and resource_kind != "models":
        raise ValueError(f"resource_kind {resource_kind}: нужен resource_id")
    if never:
        till = None
    elif not till:
        if source not in ("migration", "seed"):  # снапшот и сид — без срока; личные выдачи — по лестнице срока
            raise ValueError("нужен срок: till или never")
        never = True
    if source in ("admin", "request") and not str(basis or "").strip():
        raise ValueError(f"источник {source}: нужно основание (basis)")
    if resource_kind == "role" and resource_id == "admin" and subject_kind not in ("org", "dept"):
        raise ValueError("admin строками не выдаётся — только admin из Keycloak или потолок отдела")
    if till is not None and not hasattr(till, "isoformat"):
        till = date.fromisoformat(str(till)[:10])
    return till, bool(never)


async def init() -> None:
    """Создать таблицы rights_* (идемпотентно). Без Postgres — память, делать нечего."""
    if not _has_pg():
        return
    from ..db import _conn
    async with _conn() as conn:
        async with conn.transaction():
            await conn.execute(SCHEMA)


# ── чтение ────────────────────────────────────────────────────────────────────────────────────

async def revision(tenant: str | None = None) -> int:
    tenant = tenant or текущий()
    if not _has_pg():
        return _mem(tenant)["revision"]
    from ..db import _conn
    async with _conn() as conn:
        cur = await conn.execute("SELECT revision FROM rights_meta WHERE tenant=%s", (tenant,))
        rec = await cur.fetchone()
        return int(rec[0]) if rec else 0


async def rows_for(tenant: str, kind: str, subject_id: str, dept_ids=(), roles=()) -> list[dict]:
    """Действующие строки всех слоёв, нужных резолверу для субъекта (org, его отделы, его роли, он сам)."""
    dept_ids, roles = list(dept_ids or ()), list(roles or ())
    if not _has_pg():
        return [dict(r) for r in _mem(tenant)["grants"].values() if r["state"] == "active" and (
            r["subject_kind"] == "org"
            or (r["subject_kind"] == "dept" and r["subject_id"] in dept_ids)
            or (r["subject_kind"] == "role" and r["subject_id"] in roles)
            or (r["subject_kind"] == kind and r["subject_id"] == subject_id))]
    from ..db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT " + ", ".join(_COLS) + " FROM rights_grants "
            "WHERE tenant=%s AND state='active' AND (subject_kind='org'"
            " OR (subject_kind='dept' AND subject_id = ANY(%s))"
            " OR (subject_kind='role' AND subject_id = ANY(%s))"
            " OR (subject_kind=%s AND subject_id=%s))",
            (tenant, dept_ids, roles, kind, subject_id))
        return await _rows(cur)


async def list_grants(tenant: str | None = None, **filters) -> list[dict]:
    """Строки грантов арендатора с фильтрами по колонкам (для UI, снимка и гейтов)."""
    tenant = tenant or текущий()
    extra = set(filters) - set(_COLS)
    if extra:
        raise ValueError(f"фильтр по незнакомым колонкам: {sorted(extra)}")
    if not _has_pg():
        return [dict(r) for r in _mem(tenant)["grants"].values()
                if all(r.get(k) == v for k, v in filters.items())]
    where, params = ["tenant=%s"], [tenant]
    for k, v in filters.items():
        where.append(f"{k}=%s")
        params.append(v)
    from ..db import _conn
    async with _conn() as conn:
        cur = await conn.execute("SELECT " + ", ".join(_COLS) + " FROM rights_grants WHERE " + " AND ".join(where)
                                 + " ORDER BY granted_at, id", params)
        return await _rows(cur)


async def list_audit(tenant: str | None = None, limit: int = 100) -> list[dict]:
    tenant = tenant or текущий()
    if not _has_pg():
        return [dict(a) for a in _mem(tenant)["audit"][::-1][:limit]]
    from ..db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            'SELECT id, tenant, ts, actor_sub, action, subject_kind, subject_id, resource_kind, resource_id, '
            '"before", "after", reason, gate FROM rights_audit WHERE tenant=%s ORDER BY id DESC LIMIT %s',
            (tenant, limit))
        return await _rows(cur)


# ── запись ────────────────────────────────────────────────────────────────────────────────────

async def add_grant(tenant: str | None = None, *, subject_kind: str, subject_id: str, resource_kind: str,
                    resource_id: str, action: str, source: str, granted_by: str, scope: dict | None = None,
                    basis: str | None = None, dept_id: str | None = None, till=None, never: bool = False,
                    request_id: str | None = None, actor_sub: str | None = None) -> dict:
    """Выдать строку: грант + аудит `grant` + ревизия — в одной транзакции. Проверки реестров и срока."""
    tenant = tenant or текущий()
    till, never = _validate(subject_kind=subject_kind, subject_id=subject_id, resource_kind=resource_kind,
                            resource_id=resource_id, action=action, source=source, basis=basis, till=till, never=never)
    row = {"id": "grant-" + uuid.uuid4().hex[:12], "tenant": tenant, "subject_kind": subject_kind,
           "subject_id": subject_id or "", "dept_id": dept_id or None, "resource_kind": resource_kind,
           "resource_id": resource_id or "", "action": action, "scope": scope or {}, "source": source,
           "request_id": request_id, "basis": basis, "granted_by": granted_by, "granted_at": _now(),
           "till": till, "never": never, "state": "active", "revoked_by": None, "revoked_at": None,
           "revoke_reason": None}
    audit = _audit_entry(tenant, actor_sub or granted_by, "grant", row, before=None, reason=basis)
    if not _has_pg():
        m = _mem(tenant)
        m["grants"][row["id"]] = _jsonable(dict(row))
        m["revision"] += 1
        _mem_audit(m, audit)
        return dict(row)
    from ..db import _conn
    async with _conn() as conn:
        async with conn.transaction():
            await _insert_grant(conn, row)
            await _bump_revision(conn, tenant)
            await _insert_audit(conn, audit)
    _drop_cache(tenant)
    return dict(row)


async def revoke(tenant: str | None = None, grant_id: str = "", *, by: str, reason: str | None = None,
                 actor_sub: str | None = None) -> dict | None:
    """Отозвать действующую строку (state=revoked + аудит `revoke` + ревизия). Нет такой — None."""
    tenant = tenant or текущий()
    now = _now()
    if not _has_pg():
        m = _mem(tenant)
        old = m["grants"].get(grant_id)
        if not old or old["state"] != "active":
            return None
        new = {**old, "state": "revoked", "revoked_by": by, "revoked_at": now.isoformat(), "revoke_reason": reason}
        m["grants"][grant_id] = new
        m["revision"] += 1
        _mem_audit(m, _audit_entry(tenant, actor_sub or by, "revoke", new, before=old, reason=reason))
        return dict(new)
    from ..db import _conn
    async with _conn() as conn:
        async with conn.transaction():
            cur = await conn.execute(
                "UPDATE rights_grants SET state='revoked', revoked_by=%s, revoked_at=%s, revoke_reason=%s "
                "WHERE tenant=%s AND id=%s AND state='active' RETURNING " + ", ".join(_COLS),
                (by, now, reason, tenant, grant_id))
            rec = await cur.fetchone()
            if rec is None:
                return None
            new = dict(zip(_COLS, rec))
            old = {**new, "state": "active", "revoked_by": None, "revoked_at": None, "revoke_reason": None}
            await _bump_revision(conn, tenant)
            await _insert_audit(conn, _audit_entry(tenant, actor_sub or by, "revoke", new, before=old, reason=reason))
    _drop_cache(tenant)
    return new


async def amend(tenant: str | None = None, grant_id: str = "", *, action: str | None = None,
                scope: dict | None = None, by: str, reason: str | None = None,
                actor_sub: str | None = None) -> dict | None:
    """Сузить строку, сменить операцию или лимит — срок не трогается (продление = новая строка с новым
    основанием, §5 плана). Аудит `grant` с before/after, ревизия. Нет такой или не активна — None."""
    tenant = tenant or текущий()
    if not _has_pg():
        m = _mem(tenant)
        old = m["grants"].get(grant_id)
        if not old or old["state"] != "active":
            return None
        new = {**old, "action": action or old["action"], "scope": scope if scope is not None else old["scope"]}
        m["grants"][grant_id] = _jsonable(dict(new))
        m["revision"] += 1
        _mem_audit(m, _audit_entry(tenant, actor_sub or by, "grant", new, before=old, reason=reason))
        return dict(new)
    from ..db import _conn
    async with _conn() as conn:
        async with conn.transaction():
            cur = await conn.execute(
                "SELECT " + ", ".join(_COLS) + " FROM rights_grants WHERE tenant=%s AND id=%s "
                "AND state='active' FOR UPDATE", (tenant, grant_id))
            rec = await cur.fetchone()
            if rec is None:
                return None
            old = dict(zip(_COLS, rec))
            new = {**old, "action": action or old["action"], "scope": scope if scope is not None else old["scope"]}
            await conn.execute("UPDATE rights_grants SET action=%s, scope=%s::jsonb WHERE tenant=%s AND id=%s",
                               (new["action"], json.dumps(new["scope"]), tenant, grant_id))
            await _bump_revision(conn, tenant)
            await _insert_audit(conn, _audit_entry(tenant, actor_sub or by, "grant", new, before=old, reason=reason))
    _drop_cache(tenant)
    return new


async def bump_epoch(tenant: str | None = None, kind: str = "", subject_id: str = "", dept_id: str | None = None) -> int:
    """Закрыть сессии субъекта: эпоха = сейчас в `rights_subjects` (токен с iat < эпохи — 401 stale_token,
    §5 плана). Возвращает число секунд эпохи."""
    tenant = tenant or текущий()
    now = _now()
    if not _has_pg():
        m = _mem(tenant)
        m.setdefault("subjects", {})[(kind, subject_id)] = {"dept_id": dept_id, "epoch": now.isoformat()}
        return int(now.timestamp())
    from ..db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO rights_subjects (tenant, kind, id, dept_id, epoch) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant, kind, id) DO UPDATE SET epoch = EXCLUDED.epoch, dept_id = EXCLUDED.dept_id",
            (tenant, kind, subject_id, dept_id, now))
    return int(now.timestamp())


async def epoch_of(tenant: str | None = None, kind: str = "", subject_id: str = "") -> datetime | None:
    tenant = tenant or текущий()
    if not _has_pg():
        rec = _mem(tenant).get("subjects", {}).get((kind, subject_id))
        return datetime.fromisoformat(rec["epoch"]) if rec else None
    from ..db import _conn
    async with _conn() as conn:
        cur = await conn.execute("SELECT epoch FROM rights_subjects WHERE tenant=%s AND kind=%s AND id=%s",
                                 (tenant, kind, subject_id))
        rec = await cur.fetchone()
    return rec[0] if rec else None


async def expire_due(tenant: str | None = None, *, today: date | None = None, actor_sub: str = "sweeper") -> list[str]:
    """Уборка срока: active с till < сегодня → expired (аудит `expire`, ревизия). Резолвер и так не
    считает истёкшую строку с полуночи — здесь только порядок в таблице."""
    tenant = tenant or текущий()
    today = today or date.today()
    if not _has_pg():
        m, ids = _mem(tenant), []
        for gid, old in list(m["grants"].items()):
            if old["state"] == "active" and not old["never"] and old["till"] and date.fromisoformat(old["till"]) < today:
                new = {**old, "state": "expired", "revoked_by": actor_sub, "revoked_at": _now().isoformat(),
                       "revoke_reason": "till"}
                m["grants"][gid] = new
                ids.append(gid)
                _mem_audit(m, _audit_entry(tenant, actor_sub, "expire", new, before=old))
        if ids:
            m["revision"] += 1
        return ids
    from ..db import _conn
    async with _conn() as conn:
        async with conn.transaction():
            cur = await conn.execute(
                "UPDATE rights_grants SET state='expired' WHERE tenant=%s AND state='active' AND NOT never "
                "AND till < %s RETURNING " + ", ".join(_COLS), (tenant, today))
            recs = await _rows(cur)
            for new in recs:
                old = {**new, "state": "active"}
                await _insert_audit(conn, _audit_entry(tenant, actor_sub, "expire", new, before=old, reason="till"))
            if recs:
                await _bump_revision(conn, tenant)
    if recs:
        _drop_cache(tenant)
    return [r["id"] for r in recs]


async def audit(tenant: str | None = None, *, actor_sub: str, action: str, subject_kind: str | None = None,
                subject_id: str | None = None, resource_kind: str | None = None, resource_id: str | None = None,
                before=None, after=None, reason: str | None = None, gate: str | None = None) -> int:
    """Запись в журнал прав (только INSERT). Сама по себе прав не меняет — ревизию не трогает."""
    if action not in AUDIT_ACTIONS:
        raise ValueError(f"action {action!r} не из {AUDIT_ACTIONS}")
    tenant = tenant or текущий()
    entry = {"tenant": tenant, "ts": _now(), "actor_sub": actor_sub, "action": action, "subject_kind": subject_kind,
             "subject_id": subject_id, "resource_kind": resource_kind, "resource_id": resource_id,
             "before": _jsonable(before) if isinstance(before, dict) else before,
             "after": _jsonable(after) if isinstance(after, dict) else after, "reason": reason, "gate": gate}
    if not _has_pg():
        return _mem_audit(_mem(tenant), entry)
    from ..db import _conn
    async with _conn() as conn:
        return await _insert_audit(conn, entry)


# ── заявки (шаг 3) ───────────────────────────────────────────────────────────────────────────
# Заявка не меняет эффект, поэтому ревизию не трогает; решением админа рождается строка гранта
# (source=request, та же транзакция у `decide_request` в routes — выдача через `add_grant`).

_REQ_COLS = ("id tenant subject_kind subject_id dept_id resource_kind resource_id action scope state requested_by "
             "requested_at basis decided_by decided_at deny_reason grant_id").split()
REQ_STATES = ("open", "granted", "denied", "cancelled")


async def add_request(tenant: str | None = None, *, subject_kind: str, subject_id: str, resource_kind: str,
                      resource_id: str, action: str, requested_by: str, scope: dict | None = None,
                      basis: str | None = None, dept_id: str | None = None, actor_sub: str | None = None) -> dict:
    """Подать заявку: строка `rights_requests` (state=open) + аудит `request`."""
    tenant = tenant or текущий()
    if subject_kind not in SUBJECT_KINDS:
        raise ValueError(f"subject_kind {subject_kind!r} не из реестра {SUBJECT_KINDS}")
    if resource_kind not in RESOURCE_KINDS:
        raise ValueError(f"resource_kind {resource_kind!r} не из реестра {RESOURCE_KINDS}")
    if action not in ACTIONS:
        raise ValueError(f"action {action!r} не из {ACTIONS}")
    if resource_kind == "role" and resource_id == "admin" and subject_kind not in ("org", "dept"):
        raise ValueError("admin строками не выдаётся — только admin из Keycloak или потолок отдела")
    row = {"id": "req-" + uuid.uuid4().hex[:12], "tenant": tenant, "subject_kind": subject_kind,
           "subject_id": subject_id or "", "dept_id": dept_id or None, "resource_kind": resource_kind,
           "resource_id": resource_id or "", "action": action, "scope": scope or {}, "state": "open",
           "requested_by": requested_by, "requested_at": _now().isoformat(), "basis": basis,
           "decided_by": None, "decided_at": None, "deny_reason": None, "grant_id": None}
    entry = _audit_entry(tenant, actor_sub or requested_by, "request", row, reason=basis)
    if not _has_pg():
        m = _mem(tenant)
        m.setdefault("requests", {})[row["id"]] = _jsonable(dict(row))
        _mem_audit(m, entry)
        return dict(row)
    from ..db import _conn
    async with _conn() as conn:
        async with conn.transaction():
            await conn.execute("INSERT INTO rights_requests (" + ", ".join(_REQ_COLS) + ") VALUES ("
                               + ", ".join(["%s::jsonb" if c == "scope" else "%s" for c in _REQ_COLS]) + ")",
                           [json.dumps(row[c]) if c == "scope" else row[c] for c in _REQ_COLS])
            await _insert_audit(conn, entry)
    return dict(row)


async def list_requests(tenant: str | None = None, **filters) -> list[dict]:
    """Заявки арендатора с фильтрами по колонкам, новые сверху."""
    tenant = tenant or текущий()
    extra = set(filters) - set(_REQ_COLS)
    if extra:
        raise ValueError(f"фильтр по незнакомым колонкам: {sorted(extra)}")
    if not _has_pg():
        return [dict(r) for r in reversed(list(_mem(tenant).get("requests", {}).values()))
                if all(r.get(k) == v for k, v in filters.items())]
    where, params = ["tenant=%s"], [tenant]
    for k, v in filters.items():
        where.append(f"{k}=%s")
        params.append(v)
    from ..db import _conn
    async with _conn() as conn:
        cur = await conn.execute("SELECT " + ", ".join(_REQ_COLS) + " FROM rights_requests WHERE "
                                 + " AND ".join(where) + " ORDER BY requested_at DESC, id", params)
        return await _rows(cur)


async def set_request(tenant: str | None = None, request_id: str = "", *, state: str, by: str,
                      grant_id: str | None = None, deny_reason: str | None = None,
                      actor_sub: str | None = None) -> dict | None:
    """Сменить состояние заявки (granted | denied | cancelled) + аудит `decide`. Нет такой или уже
    решена — None. Грант при `granted` создаёт вызывающий (`add_grant(request_id=…)`) — это две
    записи одного решения; здесь только заявка."""
    tenant = tenant or текущий()
    if state not in REQ_STATES[1:]:
        raise ValueError(f"state {state!r} не из {REQ_STATES[1:]}")
    now = _now()
    if not _has_pg():
        m = _mem(tenant)
        old = m.get("requests", {}).get(request_id)
        if not old or old["state"] != "open":
            return None
        new = {**old, "state": state, "decided_by": by, "decided_at": now.isoformat(),
               "deny_reason": deny_reason, "grant_id": grant_id}
        m["requests"][request_id] = _jsonable(dict(new))
        _mem_audit(m, _audit_entry(tenant, actor_sub or by, "decide", new, before=old, reason=deny_reason))
        return dict(new)
    from ..db import _conn
    async with _conn() as conn:
        async with conn.transaction():
            cur = await conn.execute(
                "UPDATE rights_requests SET state=%s, decided_by=%s, decided_at=%s, deny_reason=%s, grant_id=%s "
                "WHERE tenant=%s AND id=%s AND state='open' RETURNING " + ", ".join(_REQ_COLS),
                (state, by, now, deny_reason, grant_id, tenant, request_id))
            rec = await cur.fetchone()
            if rec is None:
                return None
            new = dict(zip(_REQ_COLS, rec))
            old = {**new, "state": "open", "decided_by": None, "decided_at": None, "deny_reason": None,
                   "grant_id": None}
            await _insert_audit(conn, _audit_entry(tenant, actor_sub or by, "decide", new, before=old,
                                                   reason=deny_reason))
    return new


# ── эффект субъекта ──────────────────────────────────────────────────────────────────────────

async def effective(tenant: str | None = None, *, kind: str, subject_id: str, dept_ids=(), roles=(),
                    base_level: str | None = None, owner: Effect | None = None,
                    today: date | None = None) -> Effect:
    """Эффект субъекта из базы через резолвер, с кэшем: ключ (арендатор, вид, id, ревизия, отделы,
    роли); смена ревизии — сразу, отзыв виден не позднее TTL. `owner` — эффект владельца агента."""
    tenant = tenant or текущий()
    rev = await revision(tenant)
    dept_ids = [str(d) for d in (dept_ids or ()) if d]
    roles = sorted({str(r) for r in (roles or ()) if r})
    key = (tenant, kind, subject_id, rev, tuple(dept_ids), tuple(roles), base_level,
           owner.key if owner is not None else None, today)
    hit = _CACHE.get(key)
    if hit and time.monotonic() - hit[0] < TTL:
        return hit[1]
    rows = await rows_for(tenant, kind, subject_id, dept_ids, roles)
    eff = resolver.effective(rows, kind=kind, subject_id=subject_id, dept_ids=dept_ids, roles=roles,
                             base_level=base_level, owner=owner, tenant=tenant, today=today, revision=rev)
    now = time.monotonic()
    for k in [k for k, (ts, _) in _CACHE.items() if now - ts >= TTL]:
        _CACHE.pop(k, None)
    if owner is None or owner.key is not None:  # эффект без ключа (собран руками) в ключ не входит — не кэшируем
        eff.key = key
        _CACHE[key] = (now, eff)
    return eff


def clear_cache() -> None:
    _CACHE.clear()


def _drop_cache(tenant: str) -> None:
    for k in [k for k in _CACHE if k[0] == tenant]:
        _CACHE.pop(k, None)


# ── тень (шаг 1) ──────────────────────────────────────────────────────────────────────────────
# Расхождение старого и нового вердиктов гейта. Пишет gates.py только в режиме shadow и только при
# расхождении; отчёт гейтов считает строки за 7 и 30 дней; старше 30 дней убирает shadow_prune.

_SHADOW_COLS = ("id tenant ts gate subject_kind subject_id dept_id resource_kind resource_id action legacy verdict "
                "code revision").split()
_SHADOW_INS = tuple(c for c in _SHADOW_COLS if c != "id")   # id — BIGSERIAL


async def shadow_add(tenant: str | None = None, *, gate: str, subject_kind: str = "user", subject_id: str = "",
                     dept_id: str | None = None, resource_kind: str | None = None, resource_id: str | None = None,
                     action: str | None = None, legacy: bool = False, verdict: bool = False, code: str = "",
                     revision: int | None = None, ts: datetime | None = None) -> int:
    tenant = tenant or текущий()
    row = {"tenant": tenant, "ts": ts or _now(), "gate": gate, "subject_kind": subject_kind,
           "subject_id": subject_id, "dept_id": dept_id, "resource_kind": resource_kind,
           "resource_id": resource_id, "action": action, "legacy": bool(legacy), "verdict": bool(verdict),
           "code": code, "revision": revision}
    if not _has_pg():
        shadow = _mem(tenant).setdefault("shadow", [])
        shadow.append({**row, "id": len(shadow) + 1})
        return len(shadow)
    from ..db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "INSERT INTO rights_shadow (" + ", ".join(_SHADOW_INS) + ") VALUES ("
            + ", ".join(["%s"] * len(_SHADOW_INS)) + ") RETURNING id", [row[c] for c in _SHADOW_INS])
        return int((await cur.fetchone())[0])


async def shadow_rows(tenant: str | None = None, *, gate: str = "", since: datetime | None = None,
                      limit: int | None = None) -> list[dict]:
    """Строки тени арендатора, новые первыми; отбор по гейту и дате."""
    tenant = tenant or текущий()
    if not _has_pg():
        rows = [r for r in _mem(tenant).get("shadow", [])
                if (not gate or r["gate"] == gate) and (since is None or r["ts"] >= since)]
        return [dict(r) for r in reversed(rows)][:limit]
    sql = ("SELECT " + ", ".join(_SHADOW_COLS) + " FROM rights_shadow WHERE tenant=%s")
    args: list = [tenant]
    if gate:
        sql += " AND gate=%s"
        args.append(gate)
    if since is not None:
        sql += " AND ts>=%s"
        args.append(since)
    sql += " ORDER BY id DESC"
    if limit is not None:
        sql += " LIMIT %s"
        args.append(int(limit))
    from ..db import _conn
    async with _conn() as conn:
        cur = await conn.execute(sql, args)
        return await _rows(cur)


async def shadow_prune(tenant: str | None = None, days: int = 30) -> int:
    """Убрать строки тени старше `days`; возвращает, сколько убрано."""
    tenant = tenant or текущий()
    before = _now() - timedelta(days=days)
    if not _has_pg():
        shadow = _mem(tenant).get("shadow", [])
        keep = [r for r in shadow if r["ts"] >= before]
        _mem(tenant)["shadow"] = keep
        return len(shadow) - len(keep)
    from ..db import _conn
    async with _conn() as conn:
        cur = await conn.execute("DELETE FROM rights_shadow WHERE tenant=%s AND ts<%s", (tenant, before))
        return cur.rowcount or 0


# ── аутбокс уведомлений (шаг 5, §5) ────────────────────────────────────────────────────────────
# «кому, что, создано, отправлено»: строку рождает событие прав, забирает адресат (бот в чате —
# GET /api/me/notify) и отмечает отправку. `dedup` — «не чаще одного» (срок кончается — раз на строку).

_NOTIFY_COLS = ("id tenant created to_sub event flag subject_kind subject_id resource_kind resource_id text "
                "payload dedup sent_at").split()
_NOTIFY_INS = tuple(c for c in _NOTIFY_COLS if c != "id")   # id — BIGSERIAL
NOTIFY_EVENTS = ("request_open", "request_decided", "expiring", "revoked", "expired")


async def notify_add(tenant: str | None = None, *, to_sub: str, event: str, flag: str, text: str,
                     subject_kind: str | None = None, subject_id: str | None = None,
                     resource_kind: str | None = None, resource_id: str | None = None,
                     payload: dict | None = None, dedup: str | None = None) -> int | None:
    """Строка аутбокса: кому, что, создано. Тот же `dedup` у арендатора уже был — None (повтор не пишется)."""
    tenant = tenant or текущий()
    if event not in NOTIFY_EVENTS:
        raise ValueError(f"event {event!r} не из {NOTIFY_EVENTS}")
    row = {"tenant": tenant, "created": _now(), "to_sub": to_sub, "event": event, "flag": flag,
           "subject_kind": subject_kind, "subject_id": subject_id, "resource_kind": resource_kind,
           "resource_id": resource_id, "text": text, "payload": payload or {}, "dedup": dedup, "sent_at": None}
    if not _has_pg():
        box = _mem(tenant).setdefault("notify", [])
        if dedup and any(r.get("dedup") == dedup for r in box):
            return None
        box.append(_jsonable(dict(row)) | {"id": len(box) + 1})
        return len(box)
    from ..db import _conn
    vals = [json.dumps(row[c]) if c == "payload" else row[c] for c in _NOTIFY_INS]
    marks = ", ".join("%s::jsonb" if c == "payload" else "%s" for c in _NOTIFY_INS)
    async with _conn() as conn:
        cur = await conn.execute(
            "INSERT INTO rights_notify (" + ", ".join(_NOTIFY_INS) + ") VALUES (" + marks + ") "
            "ON CONFLICT (tenant, dedup) WHERE dedup IS NOT NULL DO NOTHING RETURNING id", vals)
        rec = await cur.fetchone()
    return int(rec[0]) if rec else None


async def notify_pending(tenant: str | None = None, *, to_sub: str, events=(), limit: int = 50) -> list[dict]:
    """Неотправленные строки адресата в порядке событий (старые первыми); `events` — отбор по событиям."""
    tenant = tenant or текущий()
    if not _has_pg():
        return [dict(r) for r in _mem(tenant).get("notify", [])
                if r["to_sub"] == to_sub and not r.get("sent_at") and (not events or r["event"] in events)][:limit]
    from ..db import _conn
    sql = ("SELECT " + ", ".join(_NOTIFY_COLS) + " FROM rights_notify WHERE tenant=%s AND to_sub=%s AND sent_at IS NULL")
    args: list = [tenant, to_sub]
    if events:
        sql += " AND event = ANY(%s)"
        args.append(list(events))
    async with _conn() as conn:
        cur = await conn.execute(sql + " ORDER BY id LIMIT %s", args + [int(limit)])
        return await _rows(cur)


async def notify_sent(tenant: str | None = None, *, ids: list[int], to_sub: str = "") -> int:
    """Отметить отправку; с `to_sub` — только строки адресата (чужие не трогаются). Сколько отмечено."""
    tenant = tenant or текущий()
    ids = [int(i) for i in ids if isinstance(i, int) and not isinstance(i, bool)]
    if not ids:
        return 0
    now = _now()
    if not _has_pg():
        n = 0
        for r in _mem(tenant).get("notify", []):
            if r["id"] in ids and not r.get("sent_at") and (not to_sub or r["to_sub"] == to_sub):
                r["sent_at"] = now.isoformat()
                n += 1
        return n
    from ..db import _conn
    sql = "UPDATE rights_notify SET sent_at=%s WHERE tenant=%s AND id = ANY(%s) AND sent_at IS NULL"
    args: list = [now, tenant, ids]
    if to_sub:
        sql += " AND to_sub=%s"
        args.append(to_sub)
    async with _conn() as conn:
        cur = await conn.execute(sql, args)
        return cur.rowcount or 0


async def notify_prune(tenant: str | None = None, days: int = 30) -> int:
    """Убрать строки старше `days` (отправленные и осевшие без подписки): история живёт в `rights_audit`."""
    tenant = tenant or текущий()
    before = _now() - timedelta(days=days)
    if not _has_pg():
        box = _mem(tenant).get("notify", [])
        keep = [r for r in box if r["created"] >= before.isoformat()]
        _mem(tenant)["notify"] = keep
        return len(box) - len(keep)
    from ..db import _conn
    async with _conn() as conn:
        cur = await conn.execute("DELETE FROM rights_notify WHERE tenant=%s AND created<%s", (tenant, before))
        return cur.rowcount or 0


# ── SQL и память: внутренние ────────────────────────────────────────────────────────────────

def _audit_entry(tenant: str, actor_sub: str, action: str, row: dict, *, before=None, reason=None) -> dict:
    return {"tenant": tenant, "ts": _now(), "actor_sub": actor_sub, "action": action,
            "subject_kind": row.get("subject_kind"), "subject_id": row.get("subject_id"),
            "resource_kind": row.get("resource_kind"), "resource_id": row.get("resource_id"),
            "before": _jsonable(before) if isinstance(before, dict) else before,
            "after": _jsonable(row), "reason": reason, "gate": None}


def _mem_audit(m: dict, entry: dict) -> int:
    m["audit"].append({**entry, "id": len(m["audit"]) + 1})
    return len(m["audit"])


async def _rows(cur) -> list[dict]:
    names = [d.name for d in cur.description]
    return [dict(zip(names, r)) for r in await cur.fetchall()]


async def _insert_grant(conn, row: dict) -> None:
    vals = [json.dumps(row["scope"]) if c == "scope" else row[c] for c in _COLS]
    await conn.execute("INSERT INTO rights_grants (" + ", ".join(_COLS) + ") VALUES ("
                       + ", ".join(["%s::jsonb" if c == "scope" else "%s" for c in _COLS]) + ")", vals)


async def _bump_revision(conn, tenant: str) -> int:
    cur = await conn.execute(
        "INSERT INTO rights_meta (tenant, revision) VALUES (%s, 1) "
        "ON CONFLICT (tenant) DO UPDATE SET revision = rights_meta.revision + 1 RETURNING revision", (tenant,))
    return int((await cur.fetchone())[0])


async def _insert_audit(conn, entry: dict) -> int:
    vals = [json.dumps(entry[c]) if c in ("before", "after") and entry[c] is not None else entry[c]
            for c in _AUDIT_COLS]
    marks = ", ".join("%s::jsonb" if c in ("before", "after") else "%s" for c in _AUDIT_COLS)
    cur = await conn.execute(
        "INSERT INTO rights_audit (" + ", ".join(_AUDIT_COLS) + ") VALUES (" + marks + ") RETURNING id", vals)
    return int((await cur.fetchone())[0])

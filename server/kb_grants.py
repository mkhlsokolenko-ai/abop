"""Дополнительные источники RAG. Отдел — family, временный доступ — конкретной версии агента."""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from . import agent_store, audit_store, families_store, slava, tenancy
from .config import settings

# Это публикуемые общие индексы. Перечень sLAVA сам по себе прав не даёт.
SHARED = frozenset({
    "slava_audit1c_norms", "slava_reglament_ru", "slava_pm_body", "slava_kd_norms",
    "slava_spravka", "slava_tz_reference", "outline", "slava_corpus2", "slava_baza_znanyi",
})
_MEM = {}
MAX_MINUTES = 30 * 24 * 60


def now():
    return datetime.now(timezone.utc)


def enabled():
    # До появления отдельного маршрута sLAVA для каждого tenant.
    return tenancy.текущий() == tenancy.ПО_УМОЛЧАНИЮ


async def active(family=None, agent_id=""):
    """None — административный список. Вызов от семьи никогда не включает чужие гранты."""
    if not enabled():
        return []
    tenant = tenancy.текущий()
    if not settings.pg_dsn:
        rows = [(c, f, a, end) for (t, c, f, a), end in _MEM.items()
                if t == tenant and (family is None or (f == family and a in ("", agent_id)))
                and (end is None or end > now())]
    else:
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                """SELECT collection, family, agent_id, expires_at FROM kb_collection_grants
                   WHERE tenant=%s AND (expires_at IS NULL OR expires_at > now())
                     AND (%s::text IS NULL OR (family=%s AND agent_id IN ('',%s)))""",
                (tenant, family, family, agent_id))
            rows = await cur.fetchall()
    return [{"collection": c, "family": f, "agent_id": a,
             "expires_at": end.isoformat() if end else None}
            for c, f, a, end in rows if c in SHARED and (not a or end is not None)]


async def own_allowed(family):
    """Семьи с дефисом и подчёркиванием могут дать одно имя sLAVA."""
    if not enabled() or not family or family == "*":
        return False
    collection = slava.fam_collection(family)
    if collection == "slava_fam_shared":
        return False
    if "_" not in family and "-" not in family and collection == "slava_fam_" + family:
        return True
    owners = [f for f in await families_store.all()
              if slava.fam_collection(f.get("id")) == collection]
    return len(owners) == 1 and owners[0]["id"] == family and usable(owners[0])


async def extra(family, agent_id=""):
    if not enabled() or not family or family == "*":
        return set()
    rows = await active(family, agent_id)
    if not rows or not usable(await families_store.get(family)):
        return set()
    allowed = {r["collection"] for r in rows if not r["agent_id"]}
    if agent_id and any(r["agent_id"] for r in rows):
        agent = await agent_store.get(agent_id)
        if agent and agent.get("family") == family and agent.get("status") in ("deployed", "tested"):
            allowed.update(r["collection"] for r in rows if r["agent_id"] == agent_id)
    return allowed


def usable(family):
    return bool(family and family.get("id") not in (None, "", "*")
                and family.get("status", "active") == "active")


def backend(row):
    # Не выдавать источник загрузки за место хранения вектора.
    known = {"postgres": "PostgreSQL", "postgresql": "PostgreSQL", "qdrant": "Qdrant",
             "slava": "sLAVA", "obsidian": "Obsidian"}
    raw = row.get("storage") or row.get("backend") or row.get("database")
    return known.get(str(raw).lower(), "Не указано") if raw else "Qdrant"


async def catalog(department, manage):
    if not enabled():
        return {"collections": {"collections": []}, "department": department, "manage": False,
                "warning": "Для этого контура не настроен отдельный каталог sLAVA"}
    try:
        cols = (await slava.collections()).get("collections", [])
        warning = ""
    except Exception:
        if not manage:
            raise HTTPException(503, "Каталог sLAVA недоступен")
        # Действующую выдачу можно отозвать и при недоступности каталога.
        cols, warning = [], "Каталог недоступен. Доступен только отзыв назначений."
    registry = await families_store.all()
    families = [f for f in registry if usable(f)]
    ids = {f["id"] for f in families}
    owners = {}
    for fid in (f["id"] for f in registry):
        owners.setdefault(slava.fam_collection(fid), []).append(fid)
    grants = await active() if manage else []
    visible = await extra(department) if not manage else set()
    found = {c["name"]: c for c in cols if isinstance(c, dict) and isinstance(c.get("name"), str)}
    rows = []
    for name in sorted(set(found) | {g["collection"] for g in grants}):
        owner = owners.get(name, [])
        if name not in SHARED and (len(owner) != 1 or owner[0] not in ids or name == "slava_fam_shared"):
            continue
        if not manage and name not in visible and department not in owner:
            continue
        row = found.get(name, {})
        rows.append({"name": name, "storage": backend(row) if row else "Недоступно",
                     "service": "sLAVA", "points": row.get("points"),
                     "owner": owner[0] if owner else "", "missing": name not in found,
                     "editable": manage and name in SHARED and name in found,
                     "grants": [g for g in grants if g["collection"] == name]})
    agents = await agent_store.list_for(limit=10000) if manage else []
    return {"collections": {"collections": rows}, "manage": manage, "warning": warning,
            "department": department,
            "families": [{"id": f["id"], "name": f.get("title") or f["id"]}
                         for f in families] if manage else [],
            "agents": [{"id": a["id"], "name": a.get("name") or a["id"],
                        "family": a["family"], "version": a.get("version")}
                       for a in agents if a.get("status") in ("deployed", "tested")
                       and a.get("family") in ids]}


async def change(body, actor):
    if not enabled():
        raise HTTPException(403, "Источник не настроен для этого арендатора")
    name, family = body.get("collection"), body.get("family")
    aid, minutes, read = body.get("agent_id", ""), body.get("minutes"), body.get("read")
    if (not isinstance(name, str) or name not in SHARED or type(read) is not bool
            or not isinstance(family, str) or family in ("", "*") or not isinstance(aid, str)
            or (body.get("target"), bool(aid)) not in (("agent", True), ("family", False))):
        raise HTTPException(422, "Проверьте общий индекс и получателя")
    end = None
    if read:
        if (aid or minutes is not None) and (type(minutes) is not int or not 1 <= minutes <= MAX_MINUTES):
            raise HTTPException(422, "Укажите срок от одной минуты до 30 дней")
        if not usable(await families_store.get(family)):
            raise HTTPException(404, "Активный отдел не найден")
        if aid:
            a = await agent_store.get(aid)
            if not a or a.get("family") != family or a.get("status") not in ("deployed", "tested"):
                raise HTTPException(422, "Нужна действующая версия агента выбранного отдела")
        try:
            cols = await slava.collections()
        except Exception:
            raise HTTPException(503, "Каталог sLAVA недоступен")
        if not any(r.get("name") == name for r in cols.get("collections", [])):
            raise HTTPException(404, "Индекс не найден")
        if minutes:
            end = now() + timedelta(minutes=minutes)
    key = (tenancy.текущий(), name, family, aid)
    if not settings.pg_dsn:
        if read:
            _MEM[key] = end
        else:
            _MEM.pop(key, None)
    else:
        from .db import _conn
        async with _conn() as conn:
            if read:
                await conn.execute(
                    """INSERT INTO kb_collection_grants (tenant,collection,family,agent_id,expires_at,editor)
                       VALUES (%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (tenant,collection,family,agent_id) DO UPDATE SET
                         expires_at=EXCLUDED.expires_at,editor=EXCLUDED.editor,updated_at=now()""",
                    (*key, end, actor))
            else:
                await conn.execute("""DELETE FROM kb_collection_grants
                    WHERE tenant=%s AND collection=%s AND family=%s AND agent_id=%s""", key)
    detail = {"tenant": key[0], "family": family, "agent_id": aid, "read": read,
              "expires_at": end.isoformat() if end else None}
    await audit_store.record(actor, "knowledge.grant" if read else "knowledge.revoke", name, detail)
    return {"ok": True, **detail}


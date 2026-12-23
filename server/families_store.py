"""Реестр семей (Families Registry) — ЕДИНЫЙ источник семей в Postgres. Раньше семьи были
константой `ape.AGENT_FAMILIES` в коде, а «отдел» (department из Keycloak-JWT) сопоставлялся с
именем семьи ПО СОГЛАШЕНИЮ (совпадение имён), без общего списка. Теперь семья определяется в одном
месте: этот стор — и список валидных семей/отделов (ABAC `department==family`), и ростер (роли→навыки).

Сид — из `ape.AGENT_FAMILIES` при первом старте (код = дефолт-роспись). Дальше семьи правятся/создаются
из UI (POST) — включая СВОИ (кастомные, напр. sales/hr), которые становятся валидными отделами для ABAC
и тегами навыков. Встроенные семьи сохраняют code-ростер для сборки агентов (build_agent_spec); у
кастомных ростера нет — они работают как ось доступа (department==family) и теги.

families{id, title, mission, profile, kind(business|engineering|custom), members(JSON role→[title,[skills]]),
builtin(bool), editor, updated_at, head_sub, status(active|archived), hr_key}.

Поля реестра отдела (шаг 2 плана прав, docs/ACCESS_RIGHTS_IMPL_PLAN.md §6): head_sub — руководитель
(sub в Keycloak), status — действующий или в архиве, hr_key — значение атрибута `department` из
кадров/SCIM, которым человек попадает в этот отдел. Их правит только админ через `set_registry`:
обычный `save` из конструктора семьи при обновлении эти поля не трогает.
"""
from __future__ import annotations

import json

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS families (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    mission     TEXT,
    profile     TEXT DEFAULT 'research',
    kind        TEXT DEFAULT 'custom',
    members     JSONB NOT NULL DEFAULT '{}'::jsonb,
    builtin     BOOLEAN NOT NULL DEFAULT false,
    динамическая_автономия BOOLEAN NOT NULL DEFAULT false,
    -- ADR-099: профиль рабочего места (бывш. оболочка вертикали): разделы/термины/
    -- начальный_экран/панели. Живёт в СЕМЬЕ — доступ по department из JWT, без установки.
    профиль_места JSONB NOT NULL DEFAULT '{}'::jsonb,
    -- реестр отдела (шаг 2 плана прав): руководитель, статус, кадровый ключ
    head_sub    TEXT,
    status      TEXT NOT NULL DEFAULT 'active',
    hr_key      TEXT,
    editor      TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Отдельная таблица: назначение не должно редактироваться через общий app_config.
CREATE TABLE IF NOT EXISTS kb_collection_grants (
    tenant TEXT NOT NULL,
    collection TEXT NOT NULL,
    family TEXT NOT NULL REFERENCES families(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL DEFAULT '',
    expires_at TIMESTAMPTZ,
    editor TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant,collection,family,agent_id),
    CHECK (agent_id = '' OR expires_at IS NOT NULL)
);
"""

_MEM: dict[str, dict] = {}
_COLS = ("id,title,mission,profile,kind,members,builtin,editor,updated_at,динамическая_автономия,профиль_места,"
         "head_sub,status,hr_key")
REG_FIELDS = ("head_sub", "status", "hr_key")   # правит только set_registry
_НЕТ = object()                                 # «поле не передано» — отличить от None (очистить)


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


def _row(r) -> dict:
    return {"id": r[0], "title": r[1], "mission": r[2], "profile": r[3], "kind": r[4],
            "members": r[5] or {}, "builtin": bool(r[6]), "editor": r[7],
            "динамическая_автономия": bool(r[9]) if len(r) > 9 else False,
            "профиль_места": (r[10] if len(r) > 10 and isinstance(r[10], dict) else {}) or {},
            "head_sub": r[11] if len(r) > 11 else None,
            "status": (r[12] if len(r) > 12 and r[12] else "active"),
            "hr_key": r[13] if len(r) > 13 else None,
            "updated_at": r[8].isoformat() if r[8] else None}


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)
        # существующая таблица семьи колонку не получит от CREATE IF NOT EXISTS — ALTER
        await conn.execute("ALTER TABLE families ADD COLUMN IF NOT EXISTS динамическая_автономия BOOLEAN NOT NULL DEFAULT false")
        await conn.execute("ALTER TABLE families ADD COLUMN IF NOT EXISTS профиль_места JSONB NOT NULL DEFAULT '{}'::jsonb")
        await conn.execute("ALTER TABLE families ADD COLUMN IF NOT EXISTS head_sub TEXT")
        await conn.execute("ALTER TABLE families ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active'")
        await conn.execute("ALTER TABLE families ADD COLUMN IF NOT EXISTS hr_key TEXT")
        # кадровый ключ один на отдел: по нему человек из кадров попадает в свой отдел
        await conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS families_hr_key_uq ON families (hr_key) WHERE hr_key IS NOT NULL")


async def all() -> list[dict]:
    if not _has_pg():
        return sorted(_MEM.values(), key=lambda f: f["id"])
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(f"SELECT {_COLS} FROM families ORDER BY id")
        return [_row(r) for r in await cur.fetchall()]


async def get(fid: str) -> dict | None:
    if not _has_pg():
        return _MEM.get(fid)
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(f"SELECT {_COLS} FROM families WHERE id=%s", (fid,))
        r = await cur.fetchone()
    return _row(r) if r else None


async def ids() -> set[str]:
    return {f["id"] for f in await all()}


async def save(fid: str, spec: dict, editor: str = "dev", builtin: bool = False) -> dict:
    spec = spec or {}
    card = {"id": fid, "title": spec.get("title") or fid, "mission": spec.get("mission") or "",
            "profile": spec.get("profile") or "research", "kind": spec.get("kind") or "custom",
            "members": spec.get("members") or {}, "builtin": builtin,
            "динамическая_автономия": bool(spec.get("динамическая_автономия")),
            "профиль_места": spec.get("профиль_места") or {}}
    if not _has_pg():
        old = _MEM.get(fid) or {}
        # поля реестра отдела при обычном сохранении сохраняются, новой семьёй берутся из spec
        card.update({k: old.get(k, spec.get(k)) for k in REG_FIELDS})
        card["status"] = card.get("status") or "active"
        card["editor"] = editor
        _MEM[fid] = card
        return card
    from .db import _conn
    async with _conn() as conn:
        # поля реестра отдела идут только в INSERT (новая семья); при обновлении строка их не трогает
        await conn.execute(
            "INSERT INTO families (id,title,mission,profile,kind,members,builtin,editor,updated_at,динамическая_автономия,профиль_места,"
            "head_sub,status,hr_key) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,now(),%s,%s,%s,%s,%s) "
            "ON CONFLICT (id) DO UPDATE SET title=EXCLUDED.title, mission=EXCLUDED.mission, "
            "profile=EXCLUDED.profile, kind=EXCLUDED.kind, members=EXCLUDED.members, editor=EXCLUDED.editor, "
            "динамическая_автономия=EXCLUDED.динамическая_автономия, профиль_места=EXCLUDED.профиль_места, updated_at=now()",
            (fid, card["title"], card["mission"], card["profile"], card["kind"],
             json.dumps(card["members"]), builtin, editor, card["динамическая_автономия"],
             json.dumps(card["профиль_места"], ensure_ascii=False),
             spec.get("head_sub") or None, spec.get("status") or "active", spec.get("hr_key") or None))
    return await get(fid)


async def set_registry(fid: str, *, head_sub=_НЕТ, status=_НЕТ, hr_key=_НЕТ) -> dict | None:
    """Поля реестра отдела — руководителя, статус, кадровый ключ — правит только админ («Права доступа» →
    «Настроить»). Переданное None очищает поле, не переданное — остаётся как было; `editor` не меняется
    (это правка реестра, не росписи семьи — сид из кода продолжает её догонять). Отдела нет — None."""
    new = {k: v for k, v in zip(REG_FIELDS, (head_sub, status, hr_key)) if v is not _НЕТ}
    cur = await get(fid)
    if cur is None or not new:
        return cur
    if not _has_pg():
        cur.update(new)
        _MEM[fid] = cur
        return cur
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(f"UPDATE families SET {', '.join(k + '=%s' for k in new)}, updated_at=now() WHERE id=%s",
                           (*new.values(), fid))
    return await get(fid)


async def delete(fid: str) -> bool:
    """Удалить кастомную семью. Встроенные (builtin) удалять нельзя (защита ростера)."""
    cur = await get(fid)
    if not cur or cur.get("builtin"):
        return False
    if not _has_pg():
        from . import kb_grants
        for key in list(kb_grants._MEM):
            if key[2] == fid:
                kb_grants._MEM.pop(key, None)
        _MEM.pop(fid, None)
        return True
    from .db import _conn
    async with _conn() as conn:
        await conn.execute("DELETE FROM families WHERE id=%s", (fid,))
    return True


async def seed_from_code(agent_families: dict, biz: set) -> dict:
    """Догнать реестр семей до состава в коде. Возвращает отчёт о том, что добавилось.

    Семья, которой в реестре нет, создаётся целиком. У семьи ПОСТАВКИ (editor=seed) добавляются
    недостающие роли и недостающие навыки в уже существующих ролях — порядок навыков сохраняем,
    новые дописываем в конец. Ничего не удаляем: навык, убранный из кода, мог остаться в реестре
    осознанно. Семью, которую правил человек, не трогаем совсем — его роспись важнее нашей.

    Раньше посев был одноразовым («если реестр пуст»), и навык, добавленный в семью позже, не
    попадал в конструктор агентов никогда: его просто не предлагали выбрать.
    """
    report: dict = {"создано": [], "дополнено": {}, "пропущено_ручных": []}
    try:
        stored = {f["id"]: f for f in (await all() or [])}
        for fid, fam in (agent_families or {}).items():
            members = {mk: [mt, list(sk)] for mk, (mt, sk) in (fam.get("members") or {}).items()}
            cur = stored.get(fid)
            if not cur:
                await save(fid, {"title": fam.get("title"), "mission": fam.get("mission"),
                                 "profile": fam.get("profile") or "research",
                                 "kind": "business" if fid in (biz or set()) else "engineering",
                                 "members": members}, editor="seed", builtin=True)
                report["создано"].append(fid)
                continue
            if (cur.get("editor") or "seed") != "seed":
                report["пропущено_ручных"].append(fid)
                continue
            have = dict(cur.get("members") or {})
            added: list[str] = []
            for mk, (mt, skills) in members.items():
                row = have.get(mk)
                if not row:
                    have[mk] = [mt, list(skills)]
                    added.append(f"роль {mk}")
                    continue
                title = row[0] if isinstance(row, (list, tuple)) and row else mt
                cur_sk = list(row[1]) if isinstance(row, (list, tuple)) and len(row) > 1 else []
                miss = [x for x in skills if x not in cur_sk]
                if miss:
                    have[mk] = [title, cur_sk + miss]
                    added += miss
            if added:
                await save(fid, {"title": cur.get("title") or fam.get("title"),
                                 "mission": cur.get("mission") or fam.get("mission"),
                                 "profile": cur.get("profile") or fam.get("profile") or "research",
                                 "kind": cur.get("kind") or ("business" if fid in (biz or set()) else "engineering"),
                                 "members": have}, editor="seed", builtin=True)
                report["дополнено"][fid] = added
    except Exception:  # noqa: BLE001 — сид опционален, не валим старт
        pass
    return report

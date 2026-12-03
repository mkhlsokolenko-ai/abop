# -*- coding: utf-8 -*-
"""Рука «супервайзер → инструкция агента» (мост методолог→супервайзер, шаги 5–8 «Отделов
агентов», решение владельца 02.12): заявка патруля, из которой правка видна КОДОМ,
становится новой версией агента — но не молча: заявкой в HITL, применяет человек.

Правка v1 детерминирована и берётся только из заявок «назначение» аудита назначения
(assignment_audit): warn — добавить недостающие навыки роли; crit — привести граф к
объявленной роли целиком (агент делает чужую работу). Заявки «методология»/«качество»/
«способ» инструкции не меняют: у них нет машинного перевода в граф, их читает человек.
LLM-свобода методолога — рост v2, как и у декомпозиции супервайзера (ADR-083).

Guard осцилляции (§12 плана): две применённые правки без роста ИКА — третью не делаем,
вместо неё правка-эскалация человеку. ИКА, которого нет (None — нет данных), провалом
роста не считается: отдел без измеримой работы не должен потерять право на починку.
"""
from __future__ import annotations

import json
import time as _time

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS instruction_edits (
    id          TEXT PRIMARY KEY,
    отдел       TEXT NOT NULL,
    агент       TEXT NOT NULL,
    заявка_тип  TEXT NOT NULL DEFAULT 'назначение',
    причина     TEXT NOT NULL DEFAULT '',
    дифф        JSONB NOT NULL DEFAULT '[]'::jsonb,
    граф_новый  JSONB,
    статус      TEXT NOT NULL DEFAULT 'ждёт подтверждения',
    версия      INT,
    ика_до      REAL,
    approval_id TEXT NOT NULL DEFAULT '',
    created_by  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    answered_by TEXT,
    answered_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_instruction_edits ON instruction_edits (отдел, created_at);
CREATE INDEX IF NOT EXISTS idx_instruction_agent ON instruction_edits (агент, статус);
"""

_MEM: list[dict] = []

ОТКРЫТ = "ждёт подтверждения"
_КОЛОНКИ = ("id", "отдел", "агент", "заявка_тип", "причина", "дифф", "граф_новый", "статус",
            "версия", "ика_до", "approval_id", "created_by", "created_at", "answered_by",
            "answered_at")


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


def _row(r) -> dict:
    out = dict(zip(_КОЛОНКИ, r))
    for k in ("дифф", "граф_новый"):
        v = out.get(k)
        if isinstance(v, str):
            try:
                out[k] = json.loads(v)
            except Exception:  # noqa: BLE001
                out[k] = v
    return out


async def создать(*, отдел: str, агент: str, причина: str, дифф: dict, граф: dict,
                  кем: str = "супервайзер", заявка_тип: str = "назначение",
                  эскалация: bool = False) -> dict:
    """Открыть правку. Дедуп: открытая правка того же агента возвращается, а не плодится —
    повторный прогон моста не создаёт вторую очередь на того же агента."""
    существующая = next((п for п in await правки()
                         if п.get("агент") == агент and п.get("статус") in (ОТКРЫТ, "эскалация")), None)
    if существующая:
        return dict(существующая, дубликат=True)
    ика_до = None
    try:
        from . import ika
        ика_до = (await ika.ика(отдел)).get("ика")
    except Exception:  # noqa: BLE001 — ИКА не считает — правка всё равно нужна, копим None
        ика_до = None
    import uuid
    eid = "ins-" + uuid.uuid4().hex[:10]
    правка = {"id": eid, "отдел": отдел, "агент": агент, "заявка_тип": заявка_тип,
              "причина": str(причина)[:400], "дифф": дифф, "граф_новый": граф,
              "статус": "эскалация" if эскалация else ОТКРЫТ, "версия": None,
              "ика_до": ика_до, "approval_id": "", "created_by": кем,
              "created_at": _time.strftime("%Y-%m-%dT%H:%M:%S"),
              "answered_by": None, "answered_at": None}
    approval_id = ""
    if not эскалация:
        from . import approval_store
        subject = ("правка инструкции агента %s — %s" % (агент, str(причина)[:160])
                   if заявка_тип != "ростер" else
                   "правка ростера отдела «%s»: объявить роль «%s» — %s"
                   % (отдел, ", ".join(sorted((дифф or {}).get("ростер") or {})),
                      str(причина)[:120]))
        з = await approval_store.создать(
            job_id=eid, kind="instruction",
            subject=subject,
            кем=кем, payload={"edit_id": eid, "агент": агент, "отдел": отдел,
                              "дифф": дифф})
        approval_id = з["approval_id"]
        правка["approval_id"] = approval_id
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(
                "INSERT INTO instruction_edits(id,отдел,агент,заявка_тип,причина,дифф,граф_новый,"
                "статус,версия,ика_до,approval_id,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (eid, отдел, агент, заявка_тип, правка["причина"], json.dumps(дифф, ensure_ascii=False),
                 json.dumps(граф, ensure_ascii=False), правка["статус"], None, ика_до,
                 approval_id, кем))
    else:
        _MEM.append(dict(правка))
    from . import audit_store
    await audit_store.record(кем, "instruction.open", eid,
                             {"агент": агент, "отдел": отдел, "эскалация": эскалация})
    return правка


async def правки(отдел: str | None = None, только_открытые: bool = False,
                 limit: int = 100) -> list[dict]:
    if not _has_pg():
        out = [dict(п) for п in _MEM
               if (not отдел or п.get("отдел") == отдел)
               and (not только_открытые or п.get("статус") in (ОТКРЫТ, "эскалация"))]
        return out[:limit]
    from .db import _conn
    sql = f"SELECT {','.join(_КОЛОНКИ)} FROM instruction_edits "
    conds, args = [], []
    if отдел:
        conds.append("отдел=%s"); args.append(отдел)
    if только_открытые:
        conds.append("статус IN ('%s','эскалация')" % ОТКРЫТ)
    if conds:
        sql += "WHERE " + " AND ".join(conds) + " "
    sql += "ORDER BY created_at DESC LIMIT %s"
    args.append(int(limit))
    async with _conn() as conn:
        cur = await conn.execute(sql, tuple(args))
        return [_row(r) for r in await cur.fetchall()]


async def взять(eid: str) -> dict | None:
    if not _has_pg():
        return next((dict(п) for п in _MEM if п.get("id") == eid), None)
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            f"SELECT {','.join(_КОЛОНКИ)} FROM instruction_edits WHERE id=%s", (eid,))
        r = await cur.fetchone()
    return _row(r) if r else None


async def _обновить(eid: str, **поля) -> dict | None:
    if not _has_pg():
        for п in _MEM:
            if п.get("id") == eid:
                п.update(поля)
                return dict(п)
        return None
    изм = ", ".join(f"{k}=%s" for k in поля)
    args = [json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
            for v in поля.values()]
    args.append(eid)
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(f"UPDATE instruction_edits SET {изм} WHERE id=%s", tuple(args))
    return await взять(eid)


async def дифф_назначения(агент: dict, вердикт: dict) -> dict | None:
    """Детерминированный перевод вердикта аудита назначения в правку графа.

    warn — добавить недостающие навыки роли (посев ничего не удаляет, а ростер может
    отставать: лишнее не трогаем). crit — граф = объявленная роль целиком: агент делает
    чужую работу, полумеры её не прекращают. Эталона роли нет (роль не объявлена в
    ростере) — None: править не по чему, заявку читает человек.
    """
    граф = (агент or {}).get("graph") or {}
    узлы = [n for n in (граф.get("nodes") or []) if isinstance(n, dict)]
    серьёзность = str((вердикт or {}).get("серьёзность") or "")
    отсутствуют = sorted(set(вердикт.get("отсутствуют") or []))
    лишние = sorted(set(вердикт.get("лишние") or []))
    if серьёзность not in ("warn", "crit") or (серьёзность == "warn" and not отсутствуют):
        return None
    if серьёзность == "crit":
        if not отсутствуют and not лишние:
            return None
        роль_навыки = sorted((set(отсутствуют)
                              | ({str(n.get("skill")) for n in узлы
                                 if n.get("kind") == "skill" and n.get("skill")} - set(лишние))))
        if not роль_навыки:
            return None
        новые_узлы = [{"id": "n-" + s, "kind": "skill", "skill": s} for s in роль_навыки]
        дифф = {"добавлены": sorted(set(роль_навыки)
                                    - {str(n.get("skill")) for n in узлы if n.get("kind") == "skill"}),
                "убраны": list(лишние)}
    else:
        новые_узлы = узлы + [{"id": "n-" + s, "kind": "skill", "skill": s} for s in отсутствуют]
        дифф = {"добавлены": отсутствуют, "убраны": []}
    живые = {n["id"] for n in новые_узлы}
    рёбра = [e for e in (граф.get("edges") or [])
             if isinstance(e, dict) and e.get("from") in живые and e.get("to") in живые]
    новый_граф = {"nodes": новые_узлы, "edges": рёбра}
    if новый_граф == граф:
        return None
    return {"дифф": дифф, "граф": новый_граф}


async def дифф_ростера(агент: dict, вердикт: dict) -> dict | None:
    """Правка РОСТЕРА отдела для вердикта «роль не объявлена в ростере своей семьи» —
    автохилл пропуска моста: конфигурация лечится заявкой, а не тупиком.

    Навыки объявляемой роли — навыки живого графа агента (машинный факт: граф прошёл врата
    назначения). Копировать ростер похожей чужой роли не берём — «как у соседа» это суждение
    методолога, а не факт. Вердикт здесь только сигнал (фактическая_семья), расчёт не влияет.
    """
    from . import assignment_audit
    навыки = sorted(assignment_audit.навыки_графа((агент or {}).get("graph")))
    роль = str((агент or {}).get("role") or "").strip()
    if not навыки or not роль:
        return None
    return {"дифф": {"ростер": {роль: навыки}}, "граф": {}}


async def осцилляция(агент: str, отдел: str) -> dict:
    """Guard §12: две применённые правки без роста ИКА — стоп, эскалация человеку."""
    применённые = [п for п in await правки() if п.get("агент") == агент
                   and п.get("статус") == "применена"]
    if len(применённые) < 2:
        return {"стоп": False, "почему": ""}
    последние = применённые[:2]
    окна = [п.get("ика_до") for п in последние if п.get("ика_до") is not None]
    if len(окна) < 2:
        return {"стоп": False, "почему": "у прошлых правок ИКА не было — роста нечем мерить"}
    сейчас = None
    try:
        from . import ika
        сейчас = (await ika.ика(отдел)).get("ика")
    except Exception:  # noqa: BLE001
        сейчас = None
    if сейчас is None:
        return {"стоп": False, "почему": "ИКА сейчас не считается — осцилляцию не видно"}
    если = min(окна)
    if сейчас <= если:
        return {"стоп": True,
                "почему": "две правки (%s) не подняли ИКА отдела (было ≥ %s, стало %s) — "
                          "правки не лечат, эскалация человеку"
                          % (", ".join(п["id"] for п in последние), если, сейчас)}
    return {"стоп": False, "почему": "ИКА вырос: %s > %s" % (сейчас, если)}


async def применить(eid: str, кем: str) -> dict:
    """Применить подтверждённую правку: новая версия агента → deployed (через врата
    назначения), прежняя — в Лимб. Атрибуция: правку готовил супервайзер, подтвердил человек."""
    правка = await взять(eid)
    if not правка or правка.get("статус") != ОТКРЫТ:
        return {"применено": False, "почему": "правки нет или она уже решена"}
    if правка.get("заявка_тип") == "ростер":
        return await _применить_ростер(правка, кем)
    from . import agent_store, approval_store, assignment_audit, audit_store
    агент = await agent_store.get(правка["агент"])
    if not агент or агент.get("status") == "retired":
        return {"применено": False, "почему": "агент исчез или уже в Лимбе"}
    граф = правка.get("граф_новый") or {}
    блок = await assignment_audit.проверка(граф, агент.get("family") or "", агент.get("role") or "")
    if блок["серьёзность"] == "crit":
        return {"применено": False,
                "почему": "правка не проходит врата назначения: " + assignment_audit.текст(блок)}
    версия = await agent_store.next_version(агент["contract_audit_id"])
    новая = await agent_store.save(
        name=агент.get("name") or "агент", audit_id=агент["contract_audit_id"], version=версия,
        graph=граф, autonomy_max=агент.get("autonomy_max") or "A1",
        created_by="супервайзер · подтвердил: " + кем,
        family=агент.get("family") or "", role=агент.get("role") or "",
        transitions=агент.get("transitions"), source="authored",
        verification={"verified": True, "mode": "system-bridge",
                      "почему": "правка инструкции из заявки патруля (мост методолог→супервайзер), "
                                "применена по подтверждению человека"})
    await agent_store.set_status(новая["id"], "deployed")
    await agent_store.set_status(агент["id"], "retired")
    await _обновить(eid, статус="применена", версия=версия, answered_by=кем,
                    answered_at=_time.strftime("%Y-%m-%dT%H:%M:%S"))
    if правка.get("approval_id"):
        await approval_store.ответить(правка["approval_id"], "approve", кем)
    await audit_store.record(кем, "instruction.apply", eid,
                             {"агент": правка["агент"], "новая_версия": новая["id"],
                              "старая": агент["id"]})
    return {"применено": True, "новая_версия": новая["id"], "старая_в_лимбе": агент["id"]}


async def _применить_ростер(правка: dict, кем: str) -> dict:
    """Применить ростер-правку: роль объявляется в ростере отдела (families_store — реестр
    сильнее сида кода, следующая сверка видит её сразу). Агент и его версия не трогаются.
    Как у методолога: семья уходит из сида кода в ручной режим состава."""
    from . import approval_store, audit_store, families_store
    ростер = ((правка.get("дифф") or {}).get("ростер")) or {}
    fam = await families_store.get(правка["отдел"])
    if not fam or not ростер:
        return {"применено": False, "почему": "отдел исчез или правка пуста"}
    members = dict(fam.get("members") or {})
    for роль, навыки in ростер.items():
        был = members.get(роль)
        титул = (был[0] if isinstance(был, (list, tuple)) and был else None) or роль
        members[роль] = [титул, list(навыки or [])]
    await families_store.save(правка["отдел"], {**fam, "members": members},
                              editor="мост · подтвердил: " + кем,
                              builtin=bool(fam.get("builtin")))
    await _обновить(правка["id"], статус="применена",
                    answered_by=кем, answered_at=_time.strftime("%Y-%m-%dT%H:%M:%S"))
    if правка.get("approval_id"):
        await approval_store.ответить(правка["approval_id"], "approve", кем)
    await audit_store.record(кем, "instruction.apply_roster", правка["id"],
                             {"отдел": правка["отдел"], "роли": sorted(ростер)})
    return {"применено": True, "отдел": правка["отдел"], "роли": sorted(ростер),
            "цена": "состав отдела ушёл из сида кода в ручной режим"}


async def отклонить(eid: str, кем: str, почему: str = "") -> dict:
    """Человек не согласен с правкой — заявка закрывается deny, агент не трогается."""
    правка = await взять(eid)
    if not правка or правка.get("статус") not in (ОТКРЫТ, "эскалация"):
        return {"отклонено": False, "почему": "правки нет или она уже решена"}
    from . import approval_store, audit_store
    if правка.get("approval_id"):
        await approval_store.ответить(правка["approval_id"], "deny", кем)
    await _обновить(eid, статус="отклонена", answered_by=кем,
                    answered_at=_time.strftime("%Y-%m-%dT%H:%M:%S"))
    await audit_store.record(кем, "instruction.deny", eid,
                             {"агент": правка["агент"], "почему": почему[:200]})
    return {"отклонено": True}


async def решено(approval_id: str, ответ: str, кем: str) -> dict:
    """Продолжение ответа на HITL-заявку kind=instruction (из approvals_answer): ответ
    человека — не только отметка в очереди, он приводит правку в действие."""
    for п in await правки(только_открытые=True):
        if п.get("approval_id") == approval_id:
            return await применить(п["id"], кем) if ответ == "approve" \
                else await отклонить(п["id"], кем)
    return {"применено": False, "почему": "правки с этой заявкой нет"}

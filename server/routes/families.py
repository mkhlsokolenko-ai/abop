# -*- coding: utf-8 -*-
"""Семьи ролей: единый реестр отделов и корпус знаний семьи.

Домен вынесен из монолита (ADR-052, docs/RASKLADKA_SERVERA.md). Семья в ABOP — одновременно
онтология (Семья→Роль→Навык, ADR-005) и единица ABAC: отдел человека сверяется с семьёй агента.
Поэтому реестр один и живёт в БД (families-registry), а не дублируется константой на фронте.

Корпус знаний семьи набирается из sLAVA под нормативные запросы `_FAMILY_NORM_QUERY`. Число таких
запросов невелико и это видно в ответе: «законодательная база семьи» из четырёх поисков — не
законодательная база, и выдавать её за таковую нельзя (ADR-016).

Зависимости наружу: `server/deps`, сторы и ядро `ape`; `web_api` не импортируется.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from cli import ape

from .. import kb_grants, access, audit_store, families_store, ika, slava
from ..deps import уровень_не_ниже, _uid_of, can_see_family, require_level, сквозной, user

router = APIRouter()

# Деление на бизнесовые и инженерные семьи: первым нужен корпус норм и ABAC по отделу, вторым —
# доступ к системам разработки. Константа живёт здесь, у реестра семей, а не в приложении.
BIZ_FAMILIES = {"analytics", "finance", "credit", "architecture", "management", "product"}


@router.get("/api/family/collections")
async def family_collections(u: dict = Depends(user)) -> dict:
    """Коллекции sLAVA (в т.ч. slava_fam_<family>) + доступность текущему отделу (ABAC)."""
    return await kb_grants.catalog(u.get("department"), уровень_не_ниже(u, "admin"))


@router.put("/api/family/collections/grants")
async def collection_grant(body: dict, u: dict = Depends(user)) -> dict:
    """Выдать, обновить срок или отозвать одно дополнительное право чтения."""
    require_level(u, "admin")
    return await kb_grants.change(body, str(u.get("sub") or u.get("name") or "admin"))


@router.post("/api/family/seed")
async def family_seed(body: dict, u: dict = Depends(user)) -> dict:
    """Наполнить корпуса семей РЕАЛЬНЫМ знанием из каталога навыков: тело каждого навыка (методика .md)
    → slava_fam_<family> той семьи, что несёт навык. Тело: {family?} (пусто ⇒ все семьи). Admin-уровень."""
    require_level(u, "admin")
    only = str((body or {}).get("family") or "").strip()
    out = {}
    for fid, fam in ape.AGENT_FAMILIES.items():
        if only and fid != only:
            continue
        col = slava.fam_collection(fid)
        sids = []
        for _mk, (_mt, sk) in (fam.get("members") or {}).items():
            for s in sk:
                if s not in sids:
                    sids.append(s)
        n = 0
        for sid in sids:
            if sid not in ape.SKILLS:
                continue
            title, short, _instr = ape.SKILLS[sid]
            try:
                body_txt = (ape.load_skill_body(sid) or "")[:4000]
            except Exception:  # noqa: BLE001
                body_txt = ""
            text = f"[{fam.get('title', fid)}] Навык «{title}». {short}\n\n{body_txt}".strip()
            if len(text) < 20:
                continue
            try:
                await slava.ingest(col, f"{sid}.md", text, tenant="abop", replace=False, doc_id=sid)
                n += 1
            except Exception:  # noqa: BLE001 — пропускаем сбойный навык, продолжаем
                pass
        out[fid] = {"collection": col, "skills_ingested": n}
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "family.seed", only or "all",
                             {"families": len(out)})
    return {"seeded": out, "families": len(out)}


# СПЕЦИФИЧНЫЕ под-запросы (sLAVA отсекает широкие/generic по релевантности — нужны точные темы норм)
_FAMILY_NORM_QUERY = {
    "finance": ["вычет НДС при наличии счёта-фактуры", "признание выручки и себестоимости ФСБУ",
                "налог на прибыль расходы уменьшают доход", "уточнённая декларация по НДС"],
    "audit": ["реализация без счёта-фактуры выданного НДС", "поступление без счёта-фактуры вычет НДС",
              "переходящая операция разные периоды", "сделки взаимозависимых лиц деловая цель"],
    "credit": ["резервы на возможные потери по ссудам", "оценка кредитоспособности заёмщика",
               "обеспечение по кредиту залог"],
    "analytics": ["финансовые показатели отчётность", "оценка эффективности рентабельность"],
    "management": ["договорные условия сроки ответственность", "регламент бизнес-процесса"],
    "architecture": ["требования к интеграции API", "стандарты проектирования систем"],
    "engineering": ["требования к разработке тестирование", "качество кода стандарты"],
    "research": ["методология исследования источники", "анализ данных достоверность"],
    "critic": ["контроль соответствия требованиям", "проверка качества результата"],
    "decisions": ["полномочия и согласование решений", "governance принятие решений"],
}


@router.post("/api/family/seed-norms")
async def family_seed_norms(body: dict, u: dict = Depends(user)) -> dict:
    """Раздать ЗАКОНОДАТЕЛЬНЫЕ НОРМЫ по корпусам семей из большого корпуса регламента (slava_reglament_ru):
    семантический запрос по домену семьи → top-N чанков → в slava_fam_<family>. Тело: {family?, query?,
    count?, source?}. Пусто family ⇒ норм-релевантные семьи (finance/audit/credit). Admin-уровень.
    NB: запускать ПО ОДНОЙ семье с паузой (sLAVA cooldown)."""
    require_level(u, "admin")
    src = str((body or {}).get("source") or "slava_reglament_ru").strip()
    count = int((body or {}).get("count") or 6)
    fam = str((body or {}).get("family") or "").strip()
    fams = [fam] if fam else ["finance", "audit", "credit"]
    out = {}
    for fid in fams:
        qs = ([str((body or {}).get("query"))] if (body or {}).get("query")
              else _FAMILY_NORM_QUERY.get(fid, [fid]))
        seen_txt, chunks = set(), []
        for q in qs:  # специфичные под-запросы: собираем уникальные чанки
            try:
                for s in (await slava.query(src, q, top_k=max(2, count // len(qs)), tenant="abop")).get("sources") or []:
                    txt = (s.get("text") or "").strip()
                    if len(txt) >= 30 and txt[:120] not in seen_txt:
                        seen_txt.add(txt[:120])
                        chunks.append(txt)
            except Exception:  # noqa: BLE001
                pass
        col = slava.fam_collection(fid)
        n = 0
        for i, txt in enumerate(chunks[:count * 2]):
            try:
                await slava.ingest(col, f"norm_reg_{i}.txt", "[закон/норма] " + txt, tenant="abop",
                                   replace=False, doc_id=f"reg_{fid}_{i}")
                n += 1
            except Exception:  # noqa: BLE001
                pass
        out[fid] = {"collection": col, "norms_ingested": n, "from": src, "subqueries": len(qs)}
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "family.seed_norms", fam or "norm-fams",
                             {"families": len(out)})
    return {"seeded_norms": out}


@router.post("/api/family/ingest")
async def family_ingest(body: dict, u: dict = Depends(user)) -> dict:
    """Загрузить знание/регламент в корпус СЕМЬИ (slava_fam_<family>) через sLAVA. ABAC: отдел = семья
    (или admin/support). Тело: {family, text, filename?, replace?}. §graph-RAG по семьям."""
    require_level(u, "manager")
    family = str((body or {}).get("family") or "").strip()
    text = str((body or {}).get("text") or "").strip()
    if not family or not text:
        raise HTTPException(422, "нужны family и text")
    if not access.can_reach_family(u.get("department"), family):
        await access.audit_denial(u.get("name") or u.get("sub") or "dev", u.get("department"),
                                  slava.fam_collection(family), "family.ingest", "отдел ≠ семья")
        raise HTTPException(403, f"нет доступа к корпусу семьи «{family}» (изоляция знания)")
    col = slava.fam_collection(family)
    try:
        res = await slava.ingest(col, str((body or {}).get("filename") or f"{family}.txt"), text,
                                 tenant="abop", replace=bool((body or {}).get("replace")))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(502, f"sLAVA ingest не удался: {ex}")
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "family.ingest", col, {"family": family})
    return {"family": family, "collection": col, "result": res}


@router.post("/api/family/query")
async def family_query(body: dict, u: dict = Depends(user)) -> dict:
    """RAG-поиск по корпусу СЕМЬИ (slava_fam_<family>) через sLAVA. ABAC-изоляция: отдел = семья
    (аналитик не читает корпус архитектуры). Тело: {family, query, top_k?}."""
    family = str((body or {}).get("family") or "").strip()
    q = str((body or {}).get("query") or "").strip()
    if not family or not q:
        raise HTTPException(422, "нужны family и query")
    if not access.can_reach_family(u.get("department"), family):
        await access.audit_denial(u.get("name") or u.get("sub") or "dev", u.get("department"),
                                  slava.fam_collection(family), "family.query", "отдел ≠ семья")
        raise HTTPException(403, f"нет доступа к корпусу семьи «{family}» (изоляция знания)")
    col = body.get("collection", slava.fam_collection(family))
    if col == slava.fam_collection(family) and not await kb_grants.own_allowed(family):
        raise HTTPException(403, "Источник не настроен или владелец неоднозначен")
    if col != slava.fam_collection(family) and (
            not isinstance(col, str) or col not in await kb_grants.extra(family)):
        raise HTTPException(403, "Источник не подключён к отделу")
    try:
        res = await slava.query(col, q, top_k=int((body or {}).get("top_k") or 5), tenant="abop")
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(502, f"sLAVA query не удался: {ex}")
    return {"family": family, "collection": col, "result": res}

@router.get("/api/families")
async def families(u: dict = Depends(user)) -> dict:
    """Ростер Семья→Роль→Навык из ЕДИНОГО реестра families_store (сид из кода, правки/кастомные в БД).
    §4/§6 ABOP_SCREENS. Единый источник семей/отделов (ABAC department==family)."""
    reg = await families_store.all()
    if not reg:                          # реестр ещё не засеян (первый старт до seed) → отдаём код
        reg = [{"id": fid, "title": fam["title"], "profile": fam["profile"], "mission": fam["mission"],
                "kind": "business" if fid in BIZ_FAMILIES else "engineering",
                "members": {mk: [mt, sk] for mk, (mt, sk) in fam["members"].items()}}
               for fid, fam in ape.AGENT_FAMILIES.items()]
    out = []
    for f in reg:
        mem = f.get("members") or {}
        members = [{"key": mk, "title": (v[0] if isinstance(v, (list, tuple)) else mk),
                    "skills": (v[1] if isinstance(v, (list, tuple)) and len(v) > 1 else [])}
                   for mk, v in mem.items()]
        out.append({"id": f["id"], "title": f.get("title") or f["id"], "profile": f.get("profile") or "research",
                    "mission": f.get("mission") or "", "kind": f.get("kind") or "custom",
                    "builtin": bool(f.get("builtin")), "members": members})
    return {"families": out}


@router.get("/api/families/{fid}/ika")
async def family_ika(fid: str, дней: int = 30, u: dict = Depends(user)) -> dict:
    """ИКА отдела (шаг 2 «Отделов агентов», docs/OTDELY_AGENTOV.md §7): индекс качества агентов
    из машинных фактов, которые уже пишутся — принятие человеком и доведение (реестр находок),
    first-time-right (очередь), формат (структуры навыков). Слагаемое без данных не ноль, а
    «не покрыто, почему»; веса — данные вертикали (`ika_weight`) или умолчания, и источник
    назван. Читается по ABAC семьи: чужой отдел не считается."""
    if not can_see_family(u, fid):
        raise HTTPException(403, "семья другого отдела")
    return await ika.ика(fid, дней=max(1, min(дней, 365)))


@router.post("/api/families")
async def family_save(body: dict, u: dict = Depends(user), request: Request = None) -> dict:
    """Создать/править семью (в т.ч. СВОЮ кастомную) в едином реестре. Кастомная семья = валидный
    отдел для ABAC (department==family) и тег навыка. Тело: {id, title?, mission?, profile?, members?}.
    id — slug [a-z0-9_-]. Admin-уровень (реестр семей = чувствительно к доступу).

    Новая семья сразу получает свой MCP-шлюз (§5.14 фаза 3): отделу не нужно знать про
    витрину шлюзов, чтобы агенты семьи ходили наружу через свой `/mcp/<gid>`. Семейный
    разрез правил НЕ сеется пустышкой: он рождается первой правкой методолога отдела —
    до того набор семьи = общий (каскад «пакет ← общий ← семья» в rules_store)."""
    require_level(u, "admin")
    import re as _re
    fid = _re.sub(r"[^a-z0-9_-]", "", str((body or {}).get("id") or "").strip().lower())
    if not fid:
        raise HTTPException(422, "нужен id семьи (slug a-z0-9_-)")
    if slava.fam_collection(fid) == "slava_fam_shared" or any(
            row["id"] != fid and slava.fam_collection(row["id"]) == slava.fam_collection(fid)
            for row in await families_store.all()):
        raise HTTPException(409, "Имя корпуса уже занято или зарезервировано")
    existing = await families_store.get(fid)
    kind = "custom" if not existing else (existing.get("kind") or "custom")
    editor = u.get("name") or u.get("sub") or "dev"
    card = await families_store.save(fid, {"title": (body or {}).get("title") or fid,
                                           "mission": (body or {}).get("mission") or "",
                                           "profile": (body or {}).get("profile") or "research",
                                           "kind": kind, "members": (body or {}).get("members") or (existing or {}).get("members") or {}},
                                     editor=editor, builtin=bool(existing and existing.get("builtin")))
    await audit_store.record(editor, "family.save", fid, {"title": card.get("title")})
    шлюз = None
    if not existing:
        from . import mcp_gateways as _gw
        app = getattr(request, "app", None)
        шлюз = await _gw.создать_для_семьи(app, fid, str(card.get("title") or fid), editor)
    return {**card, **({"шлюз": шлюз} if шлюз else {})}


@router.delete("/api/families/{fid}")
async def family_delete(fid: str, u: dict = Depends(user)) -> dict:
    """Удалить кастомную семью (встроенные защищены). Admin-уровень."""
    require_level(u, "admin")
    ok = await families_store.delete(fid)
    if not ok:
        raise HTTPException(400, "нельзя удалить (нет такой или встроенная семья)")
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "family.delete", fid, {})
    return {"ok": True}


# ── ADR-099: рабочее место = отдел. Профиль места живёт в семье, доступ — department из JWT ──
# 21.12 (слово владельца «переключение»): мест у человека может быть несколько — отдел из JWT и
# отделы личных строк прав с `dept` (доп роль из другого отдела); администратору открыты все.
# Текущее место — личный выбор (prefs, переживает устройство), смена — в шапке тонкого клиента.
_КЛЮЧ_МЕСТА = "abop113.dept"


async def _места(u: dict) -> list[dict]:
    """Список мест субъекта [{id, title}]: department из JWT ∪ отделы эффекта прав; admin — весь
    реестр. Неизвестные реестру id не входят: пульт по ним всё равно пуст. JWT-отдел — первым:
    без личного выбора место определяется доступом, не установкой."""
    from ..rights import gates
    if сквозной(u):                              # G12: полный рейл — admin, «*» у не-админа — через гейт level
        return [{"id": f["id"], "title": f.get("title") or f["id"]} for f in await families_store.all()]
    eff = gates.effect()
    ids: list[str] = []
    for d in [str(u.get("department") or "").strip()] + [str(x) for x in ((eff.depts if eff else None) or [])]:
        d = d.strip()
        if d and d != "*" and d not in ids:
            ids.append(d)
    места = []
    for d in ids:
        fam = await families_store.get(d)
        if fam:
            места.append({"id": d, "title": fam.get("title") or d})
    return места


async def _выбор_места(u: dict) -> str:
    """Личный выбор места из prefs (пусто — не выбирал). Стор недоступен — как не выбирал."""
    from .. import prefs_store
    try:
        return str(((await prefs_store.все(_uid_of(u))) or {}).get(_КЛЮЧ_МЕСТА) or "")
    except Exception:  # noqa: BLE001 — prefs — удобство, место определяется доступом
        return ""


@router.get("/api/me/workspace")
async def me_workspace(u: dict = Depends(user)) -> dict:
    """Профиль рабочего места: у пользователя с department=pm — разделы, термины, начальный
    экран, панели отдела. Всё как у вертикали, но БЕЗ установки: место приходит доступом.
    `отделы` — все места человека, `отдел` — текущее (личный выбор, иначе отдел из JWT).
    Администратор (department=*) получает полный рейл — профиль места не назначается, но
    список мест у него весь реестр и выбор тоже личный (чей пульт открыть)."""
    места = await _места(u)
    ids = [м["id"] for м in места]
    выбор = await _выбор_места(u)
    if сквозной(u):
        текущий = выбор if выбор in ids else ""
        return {"отдел": текущий, "отделы": места, "профиль": None,
                "почему": "полный рейл", "полный_рейл": True, "ика": None}
    dept = str(u.get("department") or "").strip()
    текущий = выбор if выбор in ids else (ids[0] if ids else dept)
    if not текущий:
        return {"отдел": "", "отделы": места, "профиль": None,
                "почему": "отдел не назначен — только общее (fail-closed, решение 17.12)",
                "полный_рейл": False, "ика": None}
    fam = await families_store.get(текущий)
    if not fam:
        return {"отдел": текущий, "отделы": места, "профиль": None, "почему": "отдел не найден",
                "полный_рейл": False, "ика": None}
    проф = fam.get("профиль_места") or {}
    return {"отдел": текущий, "название": fam.get("title") or текущий, "отделы": места,
            "профиль": проф or None,
            "полный_рейл": not проф,
            "почему": "" if проф else "профиль места не задан — полный рейл",
            "ика": None}   # ИКА подтянется пультом отдельно; здесь только место


@router.post("/api/me/workspace")
async def me_workspace_choose(body: dict, u: dict = Depends(user)) -> dict:
    """Личный выбор места из списка (`отдел`: id семьи; пусто — сброс). Право решает список:
    чужой отдел не примется. Пишется в prefs — переживает устройство; ответ как у GET."""
    места = await _места(u)
    fid = str((body or {}).get("отдел") or "").strip()
    if fid and fid not in {м["id"] for м in места}:
        raise HTTPException(409, "это место вам не назначено")
    from .. import prefs_store
    await prefs_store.записать(_uid_of(u), _КЛЮЧ_МЕСТА, fid)
    return await me_workspace(u)


@router.put("/api/families/{fid}/workspace")
async def family_workspace_set(fid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Задать профиль места отдела: разделы/термины/начальный_экран/панели — тот же
    формат, что оболочка вертикали; `коннекторы` — читающие ленты экрана (ADR-104:
    redmine/openproject «проект», почта «ящик»). Администратор+ (методолог собирает
    место). Пустой профиль = полный рейл (сброс)."""
    require_level(u, "manager")
    from .. import audit_store
    fam = await families_store.get(fid)
    if not fam:
        raise HTTPException(404, "семьи нет")
    проф = (body or {}).get("профиль") or {}
    # формат тот же, что _профиль вертикали — не выдумываем второй
    if not (проф.get("разделы") or проф.get("термины") or проф.get("панели")
            or проф.get("начальный_экран") or проф.get("раскладка")
            or проф.get("коннекторы")):
        # пустой профиль = полный рейл (сброс), а не «место без разделов»
        await families_store.save(fid, {**fam, "профиль_места": {}}, editor=u.get("name") or "dev")
        await audit_store.record(u.get("name") or u.get("sub") or "dev", "family.workspace", fid,
                                 {"сброс": True})
        return {"ок": True, "профиль": None, "почему": "профиль пуст — полный рейл"}
    чистый = {"разделы": [str(р) for р in (проф.get("разделы") or [])],
              "начальный_экран": str(проф.get("начальный_экран") or ""),
              "термины": {str(k): str(v) for k, v in (проф.get("термины") or {}).items()},
              "панели": [{"id": str(п.get("id") or ""), "title": str(п.get("title") or ""),
                          "icon": str(п.get("icon") or "vertical"), "order": int(п.get("order") or 50)}
                         for п in (проф.get("панели") or []) if str(п.get("id") or "")],
              "название": str(проф.get("название") or fam.get("title") or fid)}
    # P1-9: раскладка экрана отдела — тоже профиль места: имя из реестра блоков или своя.
    заявлена = проф.get("раскладка")
    if isinstance(заявлена, str) and заявлена.strip():
        чистый["раскладка"] = заявлена.strip()
    elif isinstance(заявлена, dict) and заявлена:
        чистый["раскладка"] = заявлена
    # ADR-104: читающие коннекторы экрана — только известные системы, только строковые
    # параметры; мусор не теряется молча, а отторгается (422)
    if проф.get("коннекторы") is not None:
        заявлены = проф["коннекторы"]
        if not isinstance(заявлены, dict) or not заявлены:
            raise HTTPException(422, "коннекторы: нужен объект {система: {параметр: значение}}")
        поля = {"redmine": {"проект"}, "openproject": {"проект"}, "почта": {"ящик"}}
        чистые = {}
        for система, спека in заявлены.items():
            разрешённые = поля.get(str(система))
            if not разрешённые:
                raise HTTPException(422, f"коннекторы: система «{система}» не из {sorted(поля)}")
            if not isinstance(спека, dict) or not спека:
                raise HTTPException(422, f"коннекторы.{система}: нужен объект с полем из {sorted(разрешённые)}")
            лишние = set(спека) - разрешённые
            if лишние:
                raise HTTPException(422, f"коннекторы.{система}: неизвестные поля {sorted(лишние)}")
            чистые[str(система)] = {str(k): str(v) for k, v in спека.items() if str(v or "").strip()}
        чистый["коннекторы"] = чистые
    await families_store.save(fid, {**fam, "профиль_места": чистый}, editor=u.get("name") or "dev")
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "family.workspace", fid,
                             {"разделы": чистый["разделы"]})
    return {"ок": True, "профиль": чистый}

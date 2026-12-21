# -*- coding: utf-8 -*-
"""Навыки: карточка, контракт, источники данных и покрытие каталога.

Навык — методика одного шага: что сделать и что считать результатом. Домен отдаёт карточки,
правит их поверх поставочных (оверлей в БД, репо не трогаем) и показывает, какие сущности данных
навык объявил и чем они закрыты.

Правило домена: правка навыка — это ОВЕРЛЕЙ поверх версии из репозитория, а не замена файла.
Поэтому «вернуть версию репо» всегда возможно, а обновление поставки не затирает правки заказчика.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException

from cli import ape

from .. import dataplane_records
from .. import agent_store, audit_store, cachebus, families_store, schema_store, skill_contract, skill_store
from .. import skill_tools

from ..deps import can_see_family, require_level, user

router = APIRouter()


# поля навыка, которые оператор правит в UI и которые оверрайдятся из Postgres (skill_store.patch)
_SKILL_TEXT_FIELDS = ("title", "short", "flow", "when", "method", "dod", "anti")


# output — формат вывода навыка (structured|freeform), редактируется в UI. mode/egress/cite —
# отображаются, но governance-безопасность узла берётся авторитетно из каталога (assembly), не из правок.
_SKILL_SAFETY_FIELDS = ("mode", "egress", "cite", "output", "schema_template_id")


async def _refresh_skill_ds_cache() -> None:
    """Подтянуть data-need + флаг формата вывода (output) оверрайды из Postgres → инжект в ape."""
    try:
        # ЧИТАТЕЛИ, а не снимки: правка навыка принадлежит арендатору (см. рецепты и ADR-055).
        ape.set_skill_ds_overrides(dataplane_records.правки_источников)
        ape.set_skill_output_overrides(dataplane_records.правки_вывода)
    except Exception:  # noqa: BLE001
        pass


def _skill_families() -> dict:
    in_fam: dict = {}
    for fid, fam in ape.AGENT_FAMILIES.items():
        for _mk, (_mt, sk) in fam["members"].items():
            for s in sk:
                in_fam.setdefault(s, []).append(fid)
    return {k: sorted(set(v)) for k, v in in_fam.items()}


def _skill_base_card(sid: str, fam: dict, cards: list | None = None,
                     overrides: dict | None = None, outputs: dict | None = None) -> dict:
    from .. import chat_tools
    title, short, _instr = ape.SKILLS[sid]
    parsed = ape.parse_skill_md(sid)   # секции/шаги — чтобы drawer не был пустым
    return {"id": sid, "title": title, "short": short,
            "safety": ape.skill_safety(sid, outputs=outputs), "scope": ape.skill_scope(sid),
            "chat_triggers": list(chat_tools.слова_вызова(sid)),   # слова вызова в чате (frontmatter)
            "families": fam.get(sid, []),
            "sections": parsed["sections"], "flow": parsed["flow"],
            "when": parsed["when"], "method": parsed["method"],
            "dod": parsed["dod"], "anti": parsed["anti"],
            "datasources": ape.skill_datasources_resolved(sid, cards=cards, overrides=overrides)}


def _custom_card(sid: str, ov: dict) -> dict:
    """§5.15: карточка ПОЛЬЗОВАТЕЛЬСКОГО навыка (создан в UI, живёт в PG, .md-базы нет).
    Исполнение в прогонах требует .md в образе — карточка честно помечена custom: интерфейс
    показывает черновик-навык, а не притворяется каталоговым."""
    patch = ov.get("patch") or {}
    saf = {"mode": patch.get("mode") or "read", "egress": patch.get("egress") or "internal",
           "cite": True}
    for k in _SKILL_SAFETY_FIELDS:
        if k in patch:
            saf[k] = patch[k]
    return {"id": sid, "title": patch.get("title") or sid, "short": patch.get("short") or "",
            "safety": saf, "scope": {},
            "families": sorted(set(patch.get("families") or [])),
            "sections": [], "flow": patch.get("flow") or [],
            "when": patch.get("when") or "", "method": patch.get("method") or "",
            "dod": patch.get("dod") or "", "anti": patch.get("anti") or "",
            "datasources": ov.get("datasources") or [],
            "custom": True,
            "version": ov.get("version"), "editor": ov.get("editor"),
            "edited_at": ov.get("updated_at")}


def _overlay_skill(card: dict, ov: dict | None) -> dict:
    """Наложить сохранённые в Postgres правки навыка (общие для всех) поверх базового каталога (.md).
    Governance-безопасность узла берётся АВТОРИТЕТНО из базового каталога (assembly), а не из правок."""
    if ov:
        patch = ov.get("patch") or {}
        for k in _SKILL_TEXT_FIELDS:
            if k in patch and patch[k]:
                card[k] = patch[k]
        saf = dict(card.get("safety") or {})
        for k in _SKILL_SAFETY_FIELDS:
            if k in patch:
                saf[k] = patch[k]
        card["safety"] = saf
        # привязка навыка к семьям из UI (тег семьи): PG-список перекрывает вычисленный из ростера.
        # Влияет на ABAC-видимость (_skill_visible) и фильтр по семьям на экране навыков.
        if isinstance(patch.get("families"), list):
            card["families"] = sorted(set(patch["families"]))
            card["families_edited"] = True
        card["version"] = ov.get("version")
        card["editor"] = ov.get("editor")
        card["edited_at"] = ov.get("updated_at")
        # какой шаблон извлечения реально применяется к навыку: без этого поля привязка видна только
        # в UI, и сверка «ответ в схеме» шла не с той схемой (мы так потеряли 4 поля у разбора почты)
        if patch.get("schema_template_id"):
            card["schema_template_id"] = patch["schema_template_id"]
    else:
        card["version"] = "v1.0"
        card["editor"] = None
        card["edited_at"] = None
    return card


def _skill_visible(u: dict, card: dict) -> bool:
    """ABAC для навыков: admin/support (область *) видят все; общий навык (вне семей) виден всем;
    иначе — только если ХОТЯ БЫ одна семья навыка совпадает с отделом пользователя (department == family).
    Так менеджер видит менеджерские навыки, финансист — финансовые (изоляция периметра по данным)."""
    fams = card.get("families") or []
    if not fams:                      # навык вне семей — общий инструмент, доступен всем ролям
        return True
    return any(can_see_family(u, f) for f in fams)


@router.get("/api/skills")
async def skills(u: dict = Depends(user), all: bool = False) -> dict:
    """Каталог навыков (.md) + PG-правки. По умолчанию ФИЛЬТРУЕТСЯ по ABAC (навыки своей семьи +
    общие); `?all=1` — полный каталог (инженерная платформа/сборка агентов). §4."""
    fam = _skill_families()
    # Читатели рецептов/правок ходят в PG синхронно: читаем ОДИН раз на запрос и в потоке, иначе
    # на каждый из ~70 навыков каталог делал ~68 запросов в цикле событий (27 с на /api/skills, 20.12).
    rec_cards, ds_прв, out_прв = await asyncio.gather(
        asyncio.to_thread(ape.data_recipes_cards),
        asyncio.to_thread(dataplane_records.правки_источников),
        asyncio.to_thread(dataplane_records.правки_вывода))
    overrides = await skill_store.all()
    usage = await agent_store.skill_usage()   # телеметрия «Uses»: навык в сборке у N агентов
    cards = [_overlay_skill(_skill_base_card(sid, fam, rec_cards, ds_прв, out_прв),
                            overrides.get(sid)) for sid in ape.SKILLS]
    # §5.15: пользовательские навыки (созданы в UI, хранятся в PG) — в списке рядом с каталогом
    cards += [_custom_card(sid, ov) for sid, ov in sorted(overrides.items())
              if sid not in ape.SKILLS and (ov.get("patch") or {}).get("custom")]
    for c in cards:
        c["used_by"] = usage.get(c.get("id") or "", 0)
    total = len(cards)
    if not all:
        cards = [c for c in cards if _skill_visible(u, c)]
    return {"skills": cards, "count": len(cards), "total": total}


# ── §5.15-ио: обмен навыками с внешним миром (SKILL.md) ────────────────────────────────────
# Формат — тот же, что у внешних скиллов (frontmatter name/description + markdown-тело):
# скачанный из интернета скилл импортируется, свой — выгружается. Доработка — LLM профиля
# standard: внешний английский скилл перекладывается в структуру навыка ABOP без ручной возни.

import re as _re_io

from fastapi.responses import PlainTextResponse


def _parse_frontmatter(md: str) -> tuple[dict, str]:
    """--- name: x / description: y --- + тело → ({name, description…}, тело).
    Простые однострочные ключи — YAML-парсер ради двух полей не тащим."""
    if md.startswith("---"):
        end = md.find("\n---", 3)
        if end != -1:
            head, rest = md[3:end], md[end + 4:].lstrip("\n")
            fields: dict = {}
            for ln in head.splitlines():
                m = _re_io.match(r"([A-Za-z0-9_-]+):\s*(.*)", ln)
                if m:
                    fields[m.group(1).lower()] = m.group(2).strip().strip("'\"")
            return fields, rest
    return {}, md


def _sanitize_sid(name: str) -> str:
    """Имя из внешнего скилла → id навыка ABOP: kebab-case, [a-z0-9_-]{2,64}."""
    s = _re_io.sub(r"[^a-z0-9_-]+", "-", str(name or "").strip().lower()).strip("-")
    return s[:64]


@router.get("/api/skills/{sid}/export")
async def skill_export(sid: str, u: dict = Depends(user)) -> PlainTextResponse:
    """Выгрузить навык как SKILL.md (attachment). Каталог — файл как есть; пользовательский —
    сборка из правок PG. Формат совместим с внешними скиллами: выгруженный можно доработать
    снаружи (или другой моделью) и вернуть импортом. ABAC — как у GET /api/skills/{sid}."""
    if sid in ape.SKILLS:
        fam = _skill_families()
        card = _overlay_skill(_skill_base_card(sid, fam), await skill_store.get(sid))
        if not _skill_visible(u, card):
            raise HTTPException(403, "навык чужой семьи — выгрузка как чтение")
        md = ape.load_skill_body(sid)
    else:
        ov = await skill_store.get(sid)
        if not ov or not (ov.get("patch") or {}).get("custom"):
            raise HTTPException(404, "нет навыка")
        card = _custom_card(sid, ov)
        if not _skill_visible(u, card):
            raise HTTPException(403, "навык чужой семьи — выгрузка как чтение")
        p = card
        секции = [(h, p[k]) for h, k in
                  (("Когда применять", "when"), ("Метод", "method"),
                   ("Definition of Done", "dod"), ("Анти-паттерны", "anti"))
                  if p.get(k)]
        md = "---\nname: %s\ndescription: %s\n---\n\n# %s\n%s" % (
            sid, (p.get("short") or p.get("title") or "")[:300].replace("\n", " "),
            p.get("title") or sid,
            "".join("\n\n## %s\n\n%s" % (h, t) for h, t in секции))
    return PlainTextResponse(
        md, media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="%s.md"' % sid})


_ПРИВАТНЫЕ_ХОСТЫ = ("localhost", "127.", "0.0.", "10.", "192.168.", "169.254.", "::1", "172.16.", "172.17.", "172.18.")


@router.post("/api/skills/import")
async def skill_import(body: dict, u: dict = Depends(user)) -> dict:
    """Завести внешний скилл (SKILL.md) как пользовательский навык: {url} | {md}, опции
    {polish: доработать LLM профиля standard, sid: задать id}. Имя — из frontmatter `name`
    (или параметр sid). Конфликт с каталогом — 409: каталог ведёт методолог в репозитории.
    Доработка LLM — транзитная: без ответа модели импорт НЕ заводится (502), а не
    «заведём как есть, вдруг сойдёт» — просили доработанный."""
    require_level(u, "manager")           # analyst — только чтение, как у правки навыка
    url = str((body or {}).get("url") or "").strip()
    md = str((body or {}).get("md") or "").strip()
    polish = bool((body or {}).get("polish"))
    want_sid = str((body or {}).get("sid") or "").strip()
    if not url and not md:
        raise HTTPException(422, "дайте url скилла или вставьте текст SKILL.md")
    if url:
        low = url.lower()
        if not low.startswith(("http://", "https://")):
            raise HTTPException(422, "url должен начинаться с http(s)://")
        if any(h in low for h in _ПРИВАТНЫЕ_ХОСТЫ):
            raise HTTPException(422, "внутренние адреса не импортируются — только внешние скиллы")
        import httpx
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
                r = await c.get(url)
        except Exception as ex:  # noqa: BLE001 — сеть/таймаут словами, а не трейсбеком
            raise HTTPException(502, "скилл не скачался: %s: %s" % (type(ex).__name__, str(ex)[:120]))
        if r.status_code != 200:
            raise HTTPException(502, "скилл не скачался: HTTP %d" % r.status_code)
        if len(r.content) > 2_000_000:
            raise HTTPException(422, "скилл больше 2 МБ — это не SKILL.md")
        md = r.text.strip()
    if len(md) > 500_000:
        raise HTTPException(422, "текст больше 500 000 знаков — это не SKILL.md")

    fm, body_md = _parse_frontmatter(md)
    sid = _sanitize_sid(want_sid or fm.get("name") or "")
    if not sid:
        raise HTTPException(422, "id навыка не получился: задайте sid или name во frontmatter")
    if sid in ape.SKILLS:
        raise HTTPException(409, "id «%s» занят навыком каталога — задайте свой sid" % sid)
    существующий = await skill_store.get(sid)
    if существующий and not (существующий.get("patch") or {}).get("custom"):
        raise HTTPException(409, "id «%s» занят — задайте свой sid" % sid)

    поля: dict = {}
    if polish:
        из_llm = await _доработать_llм(fm, body_md)
        поля = из_llm
    else:
        поля = {"title": str(fm.get("name") or sid)[:120],
                "short": str(fm.get("description") or "")[:600],
                "method": body_md.strip()}
    if not str(поля.get("title") or "").strip():
        raise HTTPException(422, "навыку нужно название — LLM не дала title или frontmatter пуст")

    editor = u.get("name") or u.get("sub") or "dev"
    patch = {k: v for k, v in поля.items() if v}
    patch["custom"] = True
    ov = await skill_store.save_patch(sid, patch, editor=editor)
    await cachebus.notify("skills")
    await audit_store.record(editor, "skill.import", sid,
                             {"источник": url or "вставка", "llm": polish,
                              "version": ov.get("version")})
    card = _custom_card(sid, ov)
    card["imported_from"] = url or "вставка"
    card["polished"] = polish
    return card


async def _доработать_llм(fm: dict, body_md: str) -> dict:
    """LLM профиля standard перекладывает внешний скилл в структуру навыка ABOP.
    Возвращает {title, short, when, method, dod, anti}; ответ не JSON — 502 словами."""
    from .. import clients
    текст = "---\n%s\n---\n\n%s" % (
        "\n".join("%s: %s" % (k, v) for k, v in fm.items()), body_md)[:30000]
    промпт = (
        "Ты редактор навыков агентов. Ниже — внешний скилл (SKILL.md). Переработай его "
        "в навык ABOP на русском, сохранив суть, порядок шагов и упомянутые инструменты. "
        "Ответь СТРОГО одним JSON-объектом без markdown-обёртки, поля: "
        '"title" (короткое имя, до 60 знаков), "short" (что делает и КОГДА применять, '
        "1–2 предложения), \"when\" (когда применять, списком через перевод строки), "
        "\"method\" (метод: пошагово, нумерованный список), \"dod\" (критерии готовности), "
        "\"anti\" (анти-паттерны: чего навык делать не должен). Если во внешнем скилле "
        "какого-то раздела нет — выведи его сам по смыслу.\n\n" + текст)
    try:
        out = await clients.chat([{"role": "user", "content": промпт}],
                                 profile="standard", temperature=0.2, max_tokens=3000)
    except Exception as ex:  # noqa: BLE001 — каскад/сеть недоступны: честный отказ, импорт не заводим
        raise HTTPException(502, "LLM не доработала скилл: %s" % str(ex)[:160])
    t = str(out.get("text") or "")
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        raise HTTPException(502, "LLM ответила не JSON — повторите импорт или уберите доработку")
    import json as _json
    try:
        j = _json.loads(t[a:b + 1])
    except ValueError:
        raise HTTPException(502, "LLM ответила битым JSON — повторите импорт или уберите доработку")
    return {k: str(j.get(k) or "")[:20000] for k in ("title", "short", "when", "method", "dod", "anti")}

@router.get("/api/skills/{sid}")
async def skill(sid: str, u: dict = Depends(user)) -> dict:
    """Полное тело навыка (progressive disclosure = use_skill) + PG-правки. §4 drawer."""
    if sid not in ape.SKILLS:
        # §5.15: пользовательский навык — тело = правки из PG, .md-базы нет
        ov = await skill_store.get(sid)
        if not ov or not (ov.get("patch") or {}).get("custom"):
            raise HTTPException(404, "нет навыка")
        card = _custom_card(sid, ov)
        card["body"] = ""
        card["intro"] = (ov.get("patch") or {}).get("short") or ""
        card["tools"] = []
        return card
    card = _overlay_skill(_skill_base_card(sid, _skill_families()), await skill_store.get(sid))
    parsed = ape.parse_skill_md(sid)
    card["body"] = ape.load_skill_body(sid)
    card["intro"] = parsed["intro"]
    _out = card
    try:
        _out["tools"] = skill_tools.tools_for(sid)
    except Exception:  # noqa: BLE001
        _out["tools"] = []
    return _out


@router.post("/api/skills/{sid}")
async def skill_save(sid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Сохранить правки навыка НОВОЙ версией в Postgres (общие для всех пользователей, переживают
    перенакат/рестарт — не localStorage). Редактор = текущий пользователь. Тело: {title?, short?,
    mode?, egress?, cite?, flow?, when?, method?, dod?, anti?}. §БД-фаза (persistence-localstorage-hole)."""
    require_level(u, "manager")  # analyst — только чтение
    if sid not in ape.SKILLS:
        # §5.15: НОВЫЙ навык — upsert карточки целиком в PG (раньше POST на новый sid падал
        # 404 и createSkill жил только в памяти вкладки, теряясь при перезагрузке).
        import re as _re
        if not _re.fullmatch(r"[a-z0-9_-]{2,64}", sid or ""):
            raise HTTPException(422, "id навыка: строчные буквы/цифры/-/_ , 2–64 знака")
        if not str((body or {}).get("title") or "").strip() and not (await skill_store.get(sid)):
            raise HTTPException(422, "новому навыку нужно название (title)")
    allowed = set(_SKILL_TEXT_FIELDS) | set(_SKILL_SAFETY_FIELDS)
    patch = {k: v for k, v in (body or {}).items() if k in allowed}
    # тег семьи навыка: привязка к семьям из ЕДИНОГО реестра (известным ИЛИ своей кастомной через «＋»).
    # Кастомные — slug [a-z0-9_-] (для корректного ABAC: department==family).
    if isinstance((body or {}).get("families"), list):
        import re as _re
        known = await families_store.ids() or set(ape.AGENT_FAMILIES.keys())
        fams = []
        for f in body["families"]:
            f = str(f).strip()
            if not f:
                continue
            if f in known:
                fams.append(f)                       # семья из реестра
            else:
                slug = _re.sub(r"[^a-z0-9_-]", "", f.lower())  # кастомная — санитизируем в slug
                if slug:
                    fams.append(slug)
        patch["families"] = sorted(set(fams))
    if not patch:
        raise HTTPException(422, "нет полей для сохранения")
    if sid not in ape.SKILLS:
        patch["custom"] = True      # маркер пользовательского навыка (список/GET/DELETE по нему)
    editor = u.get("name") or u.get("sub") or "dev"
    ov = await skill_store.save_patch(sid, patch, editor=editor)
    if "output" in patch or "families" in patch:  # формат вывода / привязка семьи → на другие реплики
        await _refresh_skill_ds_cache()
        await cachebus.notify("skills")
    await audit_store.record(editor, "skill.save", sid,
                             {"version": ov.get("version"), "fields": sorted(patch.keys())})
    if sid not in ape.SKILLS:
        return _custom_card(sid, ov)   # каталоговой базы нет — карточка целиком из PG
    return _overlay_skill(_skill_base_card(sid, _skill_families()), ov)


@router.delete("/api/skills/{sid}")
async def skill_delete(sid: str, u: dict = Depends(user)) -> dict:
    """§5.15: удалить ПОЛЬЗОВАТЕЛЬСКИЙ навык (создан в UI → хранится в skill_overrides).
    Навык каталога (.md, его ведёт методолог в skills/) из интерфейса не удаляется — 409
    с пояснением: правки описания/источников доступны, сам каталог — нет."""
    require_level(u, "manager")
    if sid in ape.SKILLS:
        raise HTTPException(409, "навык каталога ведёт методолог в репозитории skills/ — "
                                 "из интерфейса только правки описания и источников")
    ov = await skill_store.get(sid)
    if not ov or not (ov.get("patch") or {}).get("custom"):
        raise HTTPException(404, "нет навыка")
    await skill_store.delete(sid)
    await cachebus.notify("skills")
    editor = u.get("name") or u.get("sub") or "dev"
    await audit_store.record(editor, "skill.delete", sid, {"version": ov.get("version")})
    return {"deleted": sid}




@router.post("/api/skills/{sid}/datasources")
async def skill_datasources_set(sid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Оператор правит data-need навыка (ADR-032): какие сущности/поля берёт навык → Postgres. §4 drawer.
    Тело: {datasources:[{entity, fields[], kind?, note?}]}. Возвращает резолвнутые (с рецептом по entity)."""
    require_level(u, "manager")
    if sid not in ape.SKILLS:
        ov = await skill_store.get(sid)
        if not ov or not (ov.get("patch") or {}).get("custom"):
            raise HTTPException(404, "нет навыка")   # §5.15: источники custom-навыка — тоже PG
    norm = ape.normalize_skill_datasources((body or {}).get("datasources") or [])
    editor = u.get("name") or u.get("sub") or "dev"
    await skill_store.save_datasources(sid, norm, editor=editor)
    await _refresh_skill_ds_cache()   # чтобы build_agent_spec/lineage сразу видели новые источники
    await cachebus.notify("skills")   # инвалидировать кэш навык-источников на других репликах
    await audit_store.record(editor, "skill.datasources", sid, {"count": len(norm)})
    return {"id": sid, "datasources": ape.skill_datasources_resolved(sid)}


@router.get("/api/catalog/fields")
async def catalog_fields(u: dict = Depends(user)) -> dict:
    """Словарь понятий: канонические имена полей, их синонимы и употребление в каталоге.

    По нему интерфейс подсказывает автору навыка каноническое имя и показывает, где в каталоге
    одно понятие названо по-разному (из-за этого шаги цепочки не соединялись)."""
    used: dict[str, set] = {}

    def walk(node, sid):
        if not isinstance(node, dict):
            return
        for k, v in (node.get("properties") or {}).items():
            used.setdefault(k, set()).add(sid)
            if isinstance(v, dict):
                walk(v, sid)
                walk(v.get("items") or {}, sid)

    for t in await schema_store.all():
        walk(t.get("json_schema") or {}, t.get("id"))

    rows = []
    for canon, syns in sorted(skill_contract.CANON.items()):
        alts = [{"name": a, "skills": sorted(used.get(a, []))} for a in syns if a in used]
        rows.append({"canon": canon, "skills": sorted(used.get(canon, [])),
                     "synonyms": sorted(syns), "used_synonyms": alts,
                     "split": bool(alts and used.get(canon))})
    return {"fields": rows, "unique_names": len(used),
            "split_count": sum(1 for r in rows if r["split"])}


@router.get("/api/skills/{sid}/slots")
async def skill_slots(sid: str, u: dict = Depends(user)) -> dict:
    """Какие предметы навык обязан получить до запуска (из шаблона извлечения)."""
    if sid not in ape.SKILLS:
        raise HTTPException(404, "нет навыка")
    ov = ((await skill_store.get(sid)) or {}).get("patch") or {}
    tid = ov.get("schema_template_id") or sid
    tpl = await schema_store.get(tid) or await schema_store.get(sid) or {}
    slots = tpl.get("slots") or (tpl.get("spec") or {}).get("slots") or []
    return {"skill": sid, "template_id": tpl.get("id") or tid, "slots": slots}


@router.get("/api/skills/{sid}/contract")
async def skill_contract_get(sid: str, u: dict = Depends(user)) -> dict:
    """Контракт навыка: чем кормить (inputs), что отдаёт (produces), какой предмет уточнять (slots).

    По нему сборка агента считает покрытие входов, а планировщик цепочки понимает, можно ли поставить
    навык после другого. До контракта вход навыка был описан только прозой в инструкции."""
    if sid not in ape.SKILLS:
        raise HTTPException(404, "нет навыка")
    ov = ((await skill_store.get(sid)) or {}).get("patch") or {}
    tid = ov.get("schema_template_id") or sid
    tpl = await schema_store.get(tid) or await schema_store.get(sid) or {}
    inputs = tpl.get("inputs") or {}
    ds = []
    try:
        ds = [d.get("entity") for d in (ape.skill_datasources_resolved(sid) or []) if d.get("entity")]
    except Exception:  # noqa: BLE001 — область данных опциональна
        ds = []
    return {"skill": sid, "template_id": tpl.get("id") or tid,
            "inputs": inputs, "produces": tpl.get("produces") or {}, "slots": tpl.get("slots") or [],
            "delivery": tpl.get("delivery") or None, "entities": ds,
            "has_schema": bool((tpl.get("json_schema") or {}).get("properties")),
            "errors": skill_contract.validate_contract(tpl),
            "field_hints": skill_contract.field_warnings(tpl)}


@router.get("/api/catalog/coverage")
async def catalog_coverage(u: dict = Depends(user)) -> dict:
    """Готовность каталога к сборке: у скольких навыков есть схема, контракт входа, область данных,
    слоты и доставка. Отчёт, по которому видно, что ещё предстоит привести к единому виду."""
    tpls = {t["id"]: t for t in await schema_store.all()}
    ov = await skill_store.all()
    rows, totals = [], {"всего": 0, "схема": 0, "вход": 0, "выход": 0, "данные": 0, "слоты": 0, "доставка": 0}
    for sid in sorted(ape.SKILLS):
        patch = (ov.get(sid) or {}).get("patch") or {}
        tid = patch.get("schema_template_id") or sid
        t = tpls.get(tid) or tpls.get(sid) or {}
        try:
            ents = [d.get("entity") for d in (ape.skill_datasources_resolved(sid) or []) if d.get("entity")]
        except Exception:  # noqa: BLE001
            ents = []
        ref = sid in getattr(ape, "SKILL_REFERENCE", frozenset())
        r = {"skill": sid, "template_id": t.get("id") or "", "reference": ref,
             "схема": bool((t.get("json_schema") or {}).get("properties")),
             "вход": bool((t.get("inputs") or {}).get("required") or (t.get("inputs") or {}).get("optional")),
             "выход": bool(t.get("produces")),
             "данные": bool(ents), "слоты": bool(t.get("slots")), "доставка": bool(t.get("delivery")),
             "ошибки": skill_contract.validate_contract(t)}
        totals["всего"] += 1
        if ref:
            # справочные навыки (стилевые гайды) в цепочку не встраиваются: считаем отдельно, иначе
            # покрытие каталога вечно будет выглядеть незакрытым
            totals["справочные"] = totals.get("справочные", 0) + 1
            rows.append(r)
            continue
        for k in ("схема", "вход", "выход", "данные", "слоты", "доставка"):
            totals[k] += 1 if r[k] else 0
        rows.append(r)
    return {"totals": totals, "skills": rows}

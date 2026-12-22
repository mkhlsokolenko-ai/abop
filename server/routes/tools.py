# -*- coding: utf-8 -*-
"""Тулы отдела для ЧЕЛОВЕКА (ADR-101, срез 2 UI): каталог и запуск из шторки чата.

Ядро то же, что у навыка и MCP: гейт — department_tools.найти (чужой тул для отдела
не существует, а не «запрещён»), исполнитель — вызвать_эфемерно (песочница с лимитами),
файлы результата — артефакты Data Plane (байты отдельно: GET /api/artifacts/{id}).
Отличие от агентного пути (skill_tools.run_tool) — осознанное: человек не проходит
guardrails/dry_run, они защищают наблюдения МОДЕЛИ; уровней не вводим — как у чтений
Data Plane, доступ определяет отдел из JWT (квоты — срез 3).
"""
from __future__ import annotations

import asyncio
import re

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import artifacts as _арт
from .. import audit_store, department_tools
from .. import dataplane_records as dr
from ..deps import require_level, user, уровень_не_ниже

router = APIRouter(prefix="/api/tools")

# id тулa — машинное имя каталога; сид и методолог пишут и кириллицу («ocr-скан»),
# но не пробелы/заглавные хаотично: первый символ — буква или цифра
_ID_RE = re.compile(r"^\w[\w.-]{1,63}$", re.UNICODE)


@router.get("")
async def tools_list(запрос: Request, u: dict = Depends(user)) -> dict:
    """Каталог тулов, видимых отделу пользователя: общие + своего отдела — с контрактом
    (источник, иконка, args_schema, флаг «чат»; см. server/chat_tools.py). Это единственный
    источник для шторки и для чипов чата обеих поверхностей: инструмент, заведённый на
    платформе, появляется в вебе и в десктопе без правки клиента.
    `?чат=1&навыки=a,b` — подмножество для чипов чата: тулы отдела + ядро, разрешённое навыкам."""
    from .. import chat_tools
    семья = str(u.get("department") or "")
    if str(запрос.query_params.get("чат") or "") == "1":
        навыки = [s for s in str(запрос.query_params.get("навыки") or "").split(",") if s.strip()]
        return {"tools": chat_tools.чат_каталог(семья, навыки)}
    return {"tools": chat_tools.каталог(семья)}


@router.post("")
async def tool_create(body: dict, u: dict = Depends(user)) -> dict:
    """Завести тул (§5.9, мокап scr-tools «＋ Завести инструмент»): запись сущности
    «тул» в Data Plane — рукописный тул методолога. Сид каталога (scripts/seed_tools.py,
    reset по recipe «каталог-тулов») рукописные записи не трогает.

    Право: manager — тул СВОЕГО отдела (конверт отдела изнутри не расширяется),
    общий или чужой отдел требует admin — как seed семей. Образ обязателен: без него
    карточка есть, а «тест» всегда отказ среды — репорт 02.12 («Пустить ничего не
    делает»). Домены — осознанное egress-исключение (ADR-102), их видно в записи.
    Тело: {id, название, описание?, контракт?, образ, отдел?, таймаут?, память?, цпу?, домены?,
    args_schema?, иконка?, чат?, артефакты?} — последние четыре видны каталогу обеих поверхностей.
    """
    require_level(u, "manager")
    b = body if isinstance(body, dict) else {}
    id = str(b.get("id") or "").strip()
    название = str(b.get("название") or "").strip()
    образ = str(b.get("образ") or "").strip()
    if not _ID_RE.match(id):
        raise HTTPException(422, "id: машинное имя 2-64, [a-z0-9-._], с буквы/цифры")
    if not название:
        raise HTTPException(422, "название не задано")
    if not образ or " " in образ:
        raise HTTPException(422, "образ обязателен (например abop-toolbox-X:1) — без него тул неисполним")
    # пустой отдел = свой отдел (дефолт модалки); у '*' (глобальный admin) — общий
    свой = str(u.get("department") or "")
    отдел = str(b.get("отдел") or "").strip() or (свой if свой and свой != "*" else "общий")
    if отдел != свой:
        require_level(u, "admin")  # общий и чужой отдел — расширение конверта, не изнутри
    if any(t.get("id") == id for t in department_tools.записи()):
        raise HTTPException(409, f"тул {id} уже есть в реестре установки")

    try:
        таймаут = int(b.get("таймаут") or 120)
    except (TypeError, ValueError):
        таймаут = 120
    rec = {
        "id": id, "название": название, "отдел": отдел, "тип": "docker",
        "образ": образ, "команда": ["python", "/tool.py"],
        "таймаут": max(5, min(таймаут, 900)),
        "память": str(b.get("память") or "512m"), "цпу": str(b.get("цпу") or "0.5"),
        "описание": str(b.get("описание") or "")[:600],
        "контракт": str(b.get("контракт") or "")[:800],
        "автор": str(u.get("name") or u.get("sub") or "методолог"),
    }
    # контракт для клиента: форма запуска и иконка — из записи, чип в чате — по флагу (chat_tools)
    from .. import chat_tools
    if isinstance(b.get("args_schema"), (dict, list)):
        rec["args_schema"] = chat_tools._норма_схемы(b["args_schema"])
    if b.get("иконка"):
        rec["иконка"] = str(b["иконка"])[:32]
    if b.get("чат") is not None:
        rec["чат"] = bool(b["чат"])
    if isinstance(b.get("артефакты"), list):
        rec["артефакты"] = [str(a)[:32] for a in b["артефакты"] if str(a).strip()][:12]
    домены = [str(d).strip() for d in (b.get("домены") or []) if str(d).strip()]
    if домены:
        rec["сеть"] = True
        rec["домены"] = домены[:12]
    await asyncio.to_thread(dr.append, "тул", [rec])
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "tool.create", id,
                             {"отдел": отдел, "образ": образ})
    return {"ok": True, "тул": rec, "виден": "всем отделам" if отдел == "общий" else f"отделу {отдел}"}


@router.get("/templates")
async def templates_list(u: dict = Depends(user)) -> dict:
    """Каталог шаблонов встроенных тулов — по нему UI рисует форму настроек (шаблон несёт
    схему настроек и список тулов, которые он развернёт)."""
    return {"шаблоны": [
        {"шаблон": имя, "название": str(т.get("название") or ""),
         "описание": str(т.get("описание") or ""),
         "настройки": т.get("настройки") or {},
         "тулы": [{"id": ш.get("id"), "название": ш.get("название"),
                   "описание": str(ш.get("описание") or "")[:300]}
                  for ш in (т.get("тулы") or [])]}
        for имя, т in department_tools.ШАБЛОНЫ.items()]}


@router.post("/templates/{tpl}")
async def template_instantiate(tpl: str, body: dict, u: dict = Depends(user)) -> dict:
    """Встроить тулы по шаблону (решение владельца 12.12): append записей сущности «тул»
    в Data Plane. Повторная встройка — новые версии тех же id, последняя выигрывает;
    физического удаления в Data Plane нет. Право — дверца рукописного заведения:
    manager своего отдела, общий или чужой — admin.
    Тело: {"настройки": {"отдел"?, "предел"?}} (можно и плоско, без «настройки»)."""
    require_level(u, "manager")
    т = department_tools.ШАБЛОНЫ.get(tpl)
    if not т:
        raise HTTPException(404, f"шаблона «{tpl}» нет")
    b = body if isinstance(body, dict) else {}
    н = b.get("настройки") if isinstance(b.get("настройки"), dict) else b
    свой = str(u.get("department") or "")
    отдел = str(н.get("отдел") or "").strip() or (свой if свой and свой != "*" else "общий")
    if отдел != свой:
        require_level(u, "admin")   # общий и чужой отдел — конверт изнутри не расширяется
    ряд = department_tools.развернуть_шаблон(
        tpl, {**н, "отдел": отдел}, автор=str(u.get("name") or u.get("sub") or "методолог"))
    await asyncio.to_thread(dr.append, "тул", ряд)
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "tool.template", tpl,
                             {"отдел": отдел, "тулы": [r["id"] for r in ряд]})
    return {"ok": True,
            "встроено": [{"id": r["id"], "операция": r["операция"], "вид": r["вид"]} for r in ряд],
            "виден": "всем отделам" if отдел == "общий" else f"отделу {отдел}"}


@router.delete("/{id}")
async def tool_disable(id: str, u: dict = Depends(user)) -> dict:
    """Отключить тул: append последней версии записи с «отключен»: true — из каталогов
    (тулы_для) и подсказок он исчезает, из истории Data Plane нет. Чужой тул для не-admin
    НЕ СУЩЕСТВУЕТ (404); общий виден всем, но отключать его — только admin (его видят
    все отделы); свой — manager."""
    свой = str(u.get("department") or "")
    тул = next((t for t in department_tools.записи() if str(t.get("id") or "") == id), None)
    if тул is None or тул.get("отключен"):
        raise HTTPException(404, "тул не найден")
    отдел_тула = str(тул.get("отдел") or "общий")
    if отдел_тула not in ("общий", свой) and not уровень_не_ниже(u, "admin"):
        raise HTTPException(404, "тул не найден: видны общие и тулы вашего отдела")
    require_level(u, "manager" if отдел_тула == свой else "admin")
    rec = {**тул, "отключен": True, "автор": str(u.get("name") or u.get("sub") or "dev")}
    await asyncio.to_thread(dr.append, "тул", [rec])
    await audit_store.record(rec["автор"], "tool.disable", id,
                             {"отдел": отдел_тула}, severity="warn")
    return {"ok": True, "отключён": id}


@router.post("/{id}/run")
async def tool_run(id: str, body: dict, u: dict = Depends(user)) -> dict:
    """Запуск тулa человеком. Тело: {вход: {...}, файлы: {имя: base64}}.

    Отказ среды (раннер/докер) и отказ тула не исключение, а данные: человек в чате
    должен увидеть текст, а не 500.
    """
    семья = str(u.get("department") or "")
    from .. import chat_tools, common_tools, skill_tools, tier2
    if id in tier2.SPECS and not department_tools.найти(id, семья):
        if id in tier2.EXTERNAL and body.get('external_confirmed') is not True:
            raise HTTPException(403, 'Подтвердите передачу аргументов внешнему источнику')
        вход = body.get('вход') or {}
        if not isinstance(вход, dict):
            raise HTTPException(422, 'Ожидается объект аргументов')
        text = await skill_tools.run_tool('чат', id, вход, actor=str(u.get('sub') or 'чат'), family=семья)
        return tier2.response(text)
    if id in skill_tools.COMMON:
        # тир 1 — в процессе, без песочницы и сети: мгновенный расчётный ответ человеку
        вход = dict(body.get("вход") if isinstance(body.get("вход"), dict) else {})
        actor = str(u.get("name") or u.get("sub") or "чат")
        текст = await asyncio.to_thread(common_tools.run, id, вход, sid="чат", actor=actor,
                                         family=семья)
        return {"ok": True, "результат": {"текст": текст}, "артефакты": [], "потеряны": []}
    тул = department_tools.найти(id, семья)
    if тул is None:
        raise HTTPException(404, "тул не найден: видны общие и тулы вашего отдела")
    вход = dict(body.get("вход") if isinstance(body.get("вход"), dict) else {})
    файлы = body.get("файлы") if isinstance(body.get("файлы"), dict) else None
    if файлы:
        вход["файлы"] = файлы
    actor = str(u.get("name") or u.get("sub") or "чат")
    try:
        out = await asyncio.to_thread(department_tools.вызвать_эфемерно, тул, вход)
    except RuntimeError as ex:
        return {"ok": False, "ошибка": str(ex)[:800], "артефакты": []}
    if ошибка := chat_tools.ошибка_ответа(out):
        return {"ok": False, "ошибка": ошибка, "артефакты": []}
    вых = out.pop("файлы", None) or {}
    карточки, потеряны = [], []
    if вых:
        сохр = await asyncio.to_thread(
            _арт.сохранить, вых, отдел=семья or "общий", тул=str(id), actor=actor)
        карточки, потеряны = сохр["артефакты"], сохр["потеряны"]
    return {"ok": True, "результат": out, "артефакты": карточки, "потеряны": потеряны}

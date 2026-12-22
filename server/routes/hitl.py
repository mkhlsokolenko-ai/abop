# -*- coding: utf-8 -*-
"""Подтверждения человека: очередь заявок, решение и продолжение прогона.

Внешнее действие (письмо, задача, публикация) не уходит, пока человек не увидел, ЧТО
именно уйдёт, и не сказал «да» (ADR-014). Здесь очередь таких заявок, решение по ним и
продолжение остановленного прогона после подтверждения.

Правило домена: отказ — такой же законный исход, как согласие, и он тоже попадает в
журнал. Молча «передумать» нельзя ни человеку, ни среде.
"""
from __future__ import annotations

import re
import time as _time

from fastapi import APIRouter, Depends, HTTPException

from fastapi.responses import JSONResponse

from .. import agent_store, audit_store, channel_tokens, decisions, hitl_store, levels, run_bus, run_queue, run_store, systems_store

from .registry import access_check
from ..deps import can_see_family, require_level, user

from .. import observability as obs
from ..run_exec import _send_channel

router = APIRouter()


# Каталог каналов OUT-узла: объявлен РЯДОМ с кодом, который их исполняет (`_send_channel`), и
# отдаётся интерфейсу. Раньше список жил в вёрстке канвы и разошёлся с рантаймом: предлагался
# YouGile, которого нет на стенде, и отсутствовал Redmine, в который уходит аудит 1С.
# `to` описывает, что именно спрашивать у человека для адреса: у вики это номер книги, у почты
# адрес, у файла имя. Эти подписи тоже были тремя тернарниками в вёрстке.
OUT_CHANNELS = [
    {"id": "redmine",   "label": "Redmine — задача",        "system": "redmine",
     "to": {"label": "проект трекера", "placeholder": "demo", "kind": "text"}},
    {"id": "bookstack", "label": "BookStack — страница вики", "system": "bookstack",
     "to": {"label": "книга BookStack (book_id)", "placeholder": "1", "kind": "int", "field": "book_id"}},
    {"id": "email",     "label": "Почта стенда (Mailpit) — наружу не уходит", "system": "mailpit",
     "to": {"label": "адрес получателя", "placeholder": "glavbuh@demo.local", "kind": "email"}},
    {"id": "yandex",    "label": "Яндекс.Почта — реальная отправка", "system": "mailpit",
     "to": {"label": "адрес получателя", "placeholder": "user@yandex.ru", "kind": "email"}},
    {"id": "yougile",   "label": "YouGile — задача",        "system": "yougile",
     "to": {"label": "колонка YouGile (column_id)", "placeholder": "ID колонки", "kind": "text"}},
    {"id": "pdf",       "label": "PDF-файл",                "system": None,
     "to": {"label": "имя файла", "placeholder": "report", "kind": "text"}},
    {"id": "file",      "label": "Файл",                    "system": None,
     "to": {"label": "имя файла", "placeholder": "report", "kind": "text"}},
]


@router.get("/api/out-channels")
async def out_channels(family: str = "", u: dict = Depends(user)) -> dict:
    """Куда узел вывода может доставить результат — по факту, а не по списку в вёрстке.

    Канал показывается всегда (чтобы было видно, что платформа умеет), но помечается: есть ли его
    система в реестре и открыт ли к ней доступ отделу. Собирать узел на систему, которой нет, —
    та же ошибка, что показывать демо-данные как настоящие.
    """
    known = {s.get("id"): s for s in (await systems_store.all() or [])}
    fam = str(family or "").strip()
    out = []
    for c in OUT_CHANNELS:
        sysid = c.get("system")
        entry = {**c, "registered": True, "allowed": True, "note": ""}
        if sysid:
            sysrec = known.get(sysid)
            entry["registered"] = bool(sysrec)
            if not sysrec:
                entry["allowed"] = False
                entry["note"] = f"системы «{sysid}» нет в реестре — узел соберётся, но доставки не будет"
            elif fam:
                try:
                    chk = await access_check({"family": fam, "system_id": sysid}, u)
                    entry["allowed"] = bool(chk.get("allowed"))
                    if not entry["allowed"]:
                        entry["note"] = str(chk.get("reason") or "отделу закрыт доступ к этой системе")
                except Exception:  # noqa: BLE001 — проверка доступа усиление, а не условие показа
                    pass
        else:
            entry["note"] = "локальный файл, наружу не уходит"
        out.append(entry)
    return {"channels": out, "family": fam}


@router.get("/api/hitl/queue")
async def hitl_queue(u: dict = Depends(user), mine: str = "", client: str = "") -> dict:
    """Решения, ждущие человека: что готово, не отправлено и чьего слова ждёт (ABAC по семье).

    `?mine=1` — только мои решения: адресованные мне (`addressed_to`) плюс рождённые моими
    прогонами. Это и есть раздел «Решения» (PRD, 5.4): У2 решает тот, чей прогон, У3 — владелец
    операции, и смотреть каждому надо своё, а не всё, что видно отделу. Без фильтра — прежнее
    поведение, нужное руководителю и дежурному.

    `?client=<имя>` — фильтр по клиенту прогона (F12 «очередь исключений»): заявки без
    заявленного клиента фильтр скрывает, список клиентов едет рядом. Изоляцию делают этажи
    выше — семья (ABAC) и арендатор (стор); клиент лишь режет уже видимое.

    Адресованное мне идёт ПЕРВЫМ в списке: это то, где ждут именно меня, а своё я и так знаю.
    """
    items = await hitl_store.list_pending()
    видно = [i for i in items if can_see_family(u, i.get("family"))]
    # Имя параметра латиницей намеренно: кириллица в строке запроса уехала бы процентной
    # кодировкой в каждый вызов клиента, а однажды на этом уже обожглись — Starlette принимает
    # кириллический параметр ПУТИ за литерал, и маршрут молча не совпадал.
    if str(mine or "").lower() in ("1", "true", "yes"):
        кто = {str(u.get("name") or ""), str(u.get("sub") or "")} - {""}
        мне = [i for i in видно if str(i.get("addressed_to") or "") in кто]
        моё = [i for i in видно if str(i.get("addressed_to") or "") not in кто
               and str(i.get("requested_by") or "") in кто]
        видно = мне + моё
    клиенты = sorted({str(i.get("клиент") or "").strip() for i in видно} - {""})
    if str(client or "").strip():
        видно = [i for i in видно if str(i.get("клиент") or "").strip() == client.strip()]
    return {"queue": видно, "всего": len(видно), "клиенты": клиенты,
            "клиент_фильтр": str(client or "").strip()}


# ── предпросмотр содержимого заявки ─────────────────────────────────────────────────────────
#
# Отчёт агента — целый HTML-документ со своим оформлением. Отдавать его наружу как есть нельзя
# по двум причинам, и вторая дороже первой:
#
# 1. документ длинный, и резать его по длине значит резать посреди тега;
# 2. его `<style>` — ЧУЖОЙ для приложения: попав в окно подтверждения, он переписывает шрифты и
#    цвета всего экрана. Именно это и случилось 29.10.2026 — разрез пришёлся внутрь `<style>`,
#    закрывающего тега не осталось, браузер счёл стилями весь остаток: предпросмотр стал пустым,
#    а приложение серым («сливается с фоном по шрифтам, что подтверждать не раскрывается»).
#
# Поэтому наружу уходит ТЕЛО документа без головы, стилей и скриптов: подтверждают содержание,
# а не вёрстку. Если тело пришлось укоротить — об этом сказано полем, а не молчанием.

_ПРЕДЕЛ_ПРЕДПРОСМОТРА = 20000


def _тело_документа(html: str):
    """Тело html-документа без головы, стилей и скриптов. Возвращает (тело, обрезано ли)."""
    текст = str(html or "")
    if not текст.strip():
        return "", False
    # Скрипты и стили убираем ВМЕСТЕ с незакрытыми: обрывок «<style> без конца» опаснее целого.
    for тег in ("script", "style"):
        текст = re.sub(r"<%s\b[\s\S]*?</%s\s*>" % (тег, тег), "", текст, flags=re.I)
        текст = re.sub(r"<%s\b[\s\S]*$" % тег, "", текст, flags=re.I)
    тело = re.search(r"<body[^>]*>([\s\S]*?)</body\s*>", текст, flags=re.I)
    if тело:
        текст = тело.group(1)
    else:
        текст = re.sub(r"<!DOCTYPE[^>]*>", "", текст, flags=re.I)
        текст = re.sub(r"</?(?:html|head|body)\b[^>]*>", "", текст, flags=re.I)
        текст = re.sub(r"<title\b[^>]*>[\s\S]*?</title\s*>", "", текст, flags=re.I)
        текст = re.sub(r"<(?:meta|link|base)\b[^>]*>", "", текст, flags=re.I)
    текст = текст.strip()
    if len(текст) <= _ПРЕДЕЛ_ПРЕДПРОСМОТРА:
        return текст, False
    # Режем по границе тега, а не по счётчику байт: обрывок разметки — это снова незакрытый тег.
    кусок = текст[:_ПРЕДЕЛ_ПРЕДПРОСМОТРА]
    граница = кусок.rfind("><")
    return (кусок[:граница + 1] if граница > 0 else кусок), True


@router.get("/api/hitl/{item_id}")
async def hitl_item(item_id: str, u: dict = Depends(user)) -> dict:
    """Одна HITL-заявка с содержимым доставки (html/cfg) — превью перед подтверждением
    (UX-аудит 25.09 D-C3: подтверждали письмо, не видя его текста)."""
    item = await hitl_store.get(item_id)
    if not item:
        raise HTTPException(404, "нет такой HITL-заявки")
    if not can_see_family(u, item.get("family")):
        raise HTTPException(403, "нет доступа к семье заявки")
    payload = item.get("payload") or {}
    cfg = payload.get("cfg") or {}
    cp = payload.get("payload") if payload.get("kind") == "command" and isinstance(payload.get("payload"), dict) else {}
    # Команда в систему (задача трекера, страница вики) шла на подтверждение без текста: html пуст,
    # и человек видел «Содержимое не приложено». Отдаём тело и остальные поля команды — подтверждают
    # ровно то, что уйдёт.
    _body, _fields = "", []
    if cp:
        for _k in ("description", "body", "text", "content", "comment", "message", "html"):
            _v = cp.get(_k)
            if isinstance(_v, str) and _v.strip():
                _body = _тело_документа(_v)[0]
                break
        for _k, _v in cp.items():
            if _k in ("description", "body", "text", "content", "comment", "message", "html"):
                continue
            if isinstance(_v, (str, int, float, bool)) and str(_v).strip():
                _fields.append([_k, str(_v)[:300]])
        _fields = _fields[:12]
    _предпросмотр = _тело_документа(payload.get("html") or "")
    # История повторных прогонов того же действия (F12): чем кончали прошлые заявки этого узла.
    # Прогон повторяют, пока исключение висит, и «отправляем третьим прогоном одно и то же»
    # должно быть видно решающему, а не выясняться по получателю.
    повторы = await hitl_store.повторы(str(item.get("agent_id") or ""), str(item.get("node") or ""),
                                       item_id)
    return {"body": _body, "command_fields": _fields,
            "id": item.get("id"), "state": item.get("state"), "agent_id": item.get("agent_id"),
            "agent_name": payload.get("agent_name"), "title": item.get("title"), "channel": item.get("channel"),
            "to": item.get("to_addr"), "format": cfg.get("format") or ("command" if cp else None),
            "subject": cfg.get("subject") or cfg.get("title") or cp.get("subject") or cp.get("title"),
            "html": _предпросмотр[0], "html_обрезан": _предпросмотр[1],
            "html_почему": ("показано начало документа — он длиннее предела предпросмотра"
                            if _предпросмотр[1] else ""),
            "created_at": item.get("created_at"),
            "requested_by": item.get("requested_by"),
            "kind": payload.get("kind") or "report", "system": payload.get("system"), "type": payload.get("type"),
            "command_id": payload.get("command_id"), "result_state": payload.get("result_state"),
            # Д4: статусная машина словами — «отправлено» и «результат уточняется» это разные
            # ответы на «где мой документ», и карточка обязана их различать, а не молчать.
            "статус_доставки": _статус_доставки(item),
            "result": payload.get("result"), "source": payload.get("source"),
            "клиент": payload.get("клиент") or "", "сумма": payload.get("сумма"),
            "риск": payload.get("риск") or "",
            "повторы": повторы, "повторов": len(повторы)}


async def _записать_исход(item: dict, item_id: str, mode: str, result: str) -> None:
    """Записать исход доставки в прогон. Сбой записи не отменяет уже случившуюся отправку.

    Письмо ушло — это факт, и ронять ответ человеку из-за неудачной пометки в журнале нельзя.
    Поэтому промах здесь пишется предупреждением: расхождение видно в логе, а не теряется.
    """
    run_id = str(item.get("run_id") or "")
    if not run_id:
        return
    try:
        if not await run_store.обновить_доставку(run_id, hitl_id=item_id, mode=mode, result=result):
            obs.log_event("warn", "hitl.run_not_marked", run_id=run_id, item_id=item_id,
                          reason="в прогоне нет записи доставки с этой заявкой")
    except Exception as ex:  # noqa: BLE001 — отправка уже произошла, ответ человеку важнее
        obs.log_event("warn", "hitl.run_mark_fail", run_id=run_id, item_id=item_id,
                      error=f"{type(ex).__name__}: {ex}")


def _статус_доставки(item: dict) -> str:
    """Статусная машина доставки словами (Д4): подготовлено → согласовано → отправлено →
    результат уточняется → создано / не создано. Одно место перевода: карточка, ручки и
    тесты говорят одними словами, и «результат уточняется» не притворяется «неизвестно»."""
    state = str(item.get("state") or "")
    payload = item.get("payload") or {}
    if payload.get("kind") == "material":
        return {"pending": "подготовлено", "requested": "запрошено у владельца материала",
                "approved": "запрошено", "rejected": "отклонено"}.get(
            str(payload.get("result_state") or state), state)
    if payload.get("kind") != "command":
        return ""
    rs = str(payload.get("result_state") or "")
    if state == "pending":
        return "подготовлено: ждёт решения человека"
    if rs == "done":
        return "создано: " + str(payload.get("result") or "")[:200]
    if rs == "failed":
        return "не создано: " + str((payload.get("result") or {}).get("error") or "коннектор отказал")[:200]
    if rs == "sent":
        return ("отправлено в шину — результат уточняется (команда %s, дедуп-ключ %s)"
                % (payload.get("command_id") or "—", payload.get("dedup_key") or "—"))
    return "согласовано"


def _уровень_заявки(item: dict) -> int:
    """Уровень действия, которого ждёт заявка (PRD, раздел 2).

    Класс считаем по каналу и АДРЕСАТУ заявки, а не по каналу одному: письмо коллеге — У1, то же
    письмо клиенту — У2. Объявление класса у узла доехало в `payload.cfg` и сильнее таблицы.
    """
    cfg = ((item or {}).get("payload") or {}).get("cfg") or {}
    класс = levels.класс_действия(str(item.get("channel") or ""),
                                  адресат=str(item.get("to_addr") or ""),
                                  объявлен=levels.объявленный_класс(cfg))
    return levels.уровень(класс)


def _можно_решать(u: dict, item: dict, decision: str) -> None:
    """Кто вправе подтвердить заявку. Решает УРОВЕНЬ действия, а не должность человека.

    Канал (бот в мессенджере) имеет уровень `analyst` и мутации не проходит. Но тогда он не смог бы
    отправить письмо коллеге, а это ровно то, зачем он нужен (решение владельца 13.10). Поэтому
    исключение — точное и в одном месте:

    * заявка должна быть по каналу, который каналу вообще позволен (почта), — а не по трекеру;
    * заявка должна быть СВОЕЙ: её запросил тот же человек, что подтверждает. Иначе бот становился
      бы пультом для чужих отправок;
    * получатель обязан быть коллегой: перечень доменов задаёт `ABOP_COLLEAGUE_DOMAINS`, и без него
      отправка из канала закрыта. Ограничение без перечня — предложение, а не ограничение.

    Отклонить (`reject`) каналу можно всегда: отказ от отправки необратимым не бывает.

    **Почему не «любая заявка требует manager», как было до 13.10.** Такое правило делает
    руководителя нажимателем кнопок: отправку КП подтверждал бы не тот, в чьи обязанности она
    входит, а тот, у кого выше уровень доступа. Владелец это отверг прямо, и лестница ставит
    решение туда, где лежит ответственность: У2 — исполнитель прогона, У3 — `manager+`.

    Отдел заявки уже проверен вызывающим (`can_see_family`), поэтому «свой прогон» здесь — это
    про конкретного человека, а не про доступ.
    """
    if not u.get("channel"):
        кто = {str(u.get("name") or ""), str(u.get("sub") or "")} - {""}
        адресат = str(item.get("addressed_to") or "")
        if адресат:
            # Заявка адресована ЧЕЛОВЕКУ (ADR-063). Он решает сам, независимо от уровня доступа:
            # владелец операции может быть `analyst`, и требовать от него `manager` значило бы
            # вернуть размывание ответственности, от которого и уходили.
            if адресат in кто:
                return
            require_level(u, "manager")   # не ему адресовано — закрывает отвечающий за отдел
            return
        if _уровень_заявки(item) >= 3:
            # У3 без владельца в карте: адресовать некому, решает отвечающий за отдел. Это и есть
            # честный фолбэк решения 1 — лучше отдел, чем выдуманный адресат.
            require_level(u, "manager")
            return
        if str(item.get("requested_by") or "") not in кто:
            # Чужую заявку закрывает тот, кто вправе отвечать за отдел: человек ушёл в отпуск, а
            # письмо осталось. Это не «эскалация по умолчанию» — своя заявка руководителя не ждёт.
            require_level(u, "manager")
        return
    канал_заявки = str(item.get("channel") or "")
    if канал_заявки not in channel_tokens.КАНАЛЫ_ДОСТАВКИ:
        raise HTTPException(403, f"из канала «{u.get('channel')}» нельзя подтверждать действия в "
                            f"«{канал_заявки}»: подтвердите в приложении, там видно последствия")
    кто = u.get("name") or u.get("sub") or ""
    if str(item.get("requested_by") or "") not in (кто, str(u.get("sub") or "")):
        raise HTTPException(403, "это не ваша заявка: из канала подтверждают только своё")
    if decision == "reject":
        return
    можно, почему = channel_tokens.адрес_коллеги(str(item.get("to_addr") or ""))
    if not можно:
        raise HTTPException(403, почему)


@router.post("/api/hitl/{item_id}/approve")
async def hitl_approve(item_id: str, body: dict = None, u: dict = Depends(user)) -> JSONResponse:
    """Одобрить/отклонить HITL-заявку. Тело: {decision: approve|reject, reason?}. При approve —
    выполняется РЕАЛЬНАЯ доставка отчёта в канал OUT-узла. manager+ (analyst — только чтение).

    Исключение для канала в мессенджере — в `_можно_решать`: своя заявка по почте коллеге."""
    item = await hitl_store.get(item_id)
    if not item:
        raise HTTPException(404, "нет такой HITL-заявки")
    if not can_see_family(u, item.get("family")):
        raise HTTPException(403, "нет доступа к семье заявки")
    if item.get("state") != "pending":
        raise HTTPException(409, f"заявка уже обработана: {item.get('state')}")
    decision = str((body or {}).get("decision", "approve")).lower()
    # Права проверяем ПОСЛЕ чтения заявки: решение зависит от канала заявки и её адресата, а не
    # только от уровня человека. До чтения такой проверки не существует.
    _можно_решать(u, item, decision)
    reason = str((body or {}).get("reason", ""))
    actor = u.get("name") or u.get("sub") or "operator"
    payload = item.get("payload") or {}
    if decision == "reject":
        # P1-8: отказ слияния закрывает рабочую копию (ветка остаётся в клоне — история жива)
        if payload.get("kind") == "worktree":
            from .. import worktrees as _wt
            try:
                await _wt.закрыть(str(payload.get("worktree") or ""),
                                 причина=reason or "человек отказался от слияния", статус="отклонена")
            except ValueError:
                pass
        await hitl_store.decide(item_id, "rejected", actor, reason)
        await _записать_исход(item, item_id, "rejected", reason or "человек отказался от отправки")
        await audit_store.record(actor, "hitl.reject", item_id,
                                 {"agent_id": item.get("agent_id"), "channel": item.get("channel")}, severity="warn")
        obs.inc("abop_hitl_total", decision="reject")
        resumed = await _resume_job_after_hitl(item_id, payload, "reject")
        return JSONResponse({"id": item_id, "state": "rejected", "resumed_job": resumed})
    # approve: слияние ветки подзадачи (P1-8). Конфликт — НЕ закрытие заявки: человек видит
    # файлы, правит копию, повторяет решение. Слияние молча не бывает никогда.
    if payload.get("kind") == "worktree":
        from .. import worktrees as _wt
        try:
            итог = await _wt.слить(str(payload.get("worktree") or ""), actor)
        except ValueError as ex:
            raise HTTPException(409, str(ex))
        if not итог.get("ок"):
            await hitl_store.update_payload(item_id, {"конфликт_файлы": итог.get("файлы") or []})
            raise HTTPException(409, "конфликт слияния: " + ", ".join(итог.get("файлы") or [])
                                + " — правьте рабочую копию подзадачи и повторите решение")
        await hitl_store.decide(item_id, "approved", actor, reason)
        await hitl_store.update_payload(item_id, {"слито": True})
        await audit_store.record(actor, "worktree.merge", str(payload.get("worktree") or ""),
                                 {"ветка": payload.get("ветка"), "база": payload.get("база")}, severity="warn")
        obs.inc("abop_hitl_total", decision="approve")
        obs.log_event("info", "worktree.merged", worktree=str(payload.get("worktree") or ""),
                      ветка=str(payload.get("ветка") or ""))
        await _записать_исход(item, item_id, "real",
                              f"ветка {payload.get('ветка')} слита в {payload.get('база')}")
        return JSONResponse({"id": item_id, "state": "approved",
                             "delivery": f"ветка {payload.get('ветка')} слита в {payload.get('база')}"})
    # approve: заявка на ЗАПУСК (триггер с HITL-на-создание) → прогон в очередь заданий
    if payload.get("kind") == "spawn":
        ag = await agent_store.get(item.get("agent_id") or "")
        if not ag:
            raise HTTPException(404, "агент заявки не найден")
        # Заявка на запуск по лестнице (У3) несёт исходный запрос: предмет работы, контекст и выбор
        # доставки. Без этого подтверждённый прогон уходил с пустым контекстом — то есть делал не
        # то, что подтвердили, и это было бы хуже отказа.
        запуск = payload.get("запуск") if isinstance(payload.get("запуск"), dict) else {}
        чей = str(запуск.get("actor") or "") or actor
        # Прогон — прогон инициатора, а не подтвердившего: sub едет с заявкой; у заявок, созданных
        # до шага 4 прав, его нет — инициатор автономного запуска владелец агента (шаг 4 прав).
        from ..rights import subjects as _subjects
        _sub_запуска = str(запуск.get("actor_sub") or "") or await _subjects.owner_sub_of(ag)
        job = await run_queue.enqueue(agent_id=ag["id"], actor=чей, kind="run", priority=3,
                                      family=str(ag.get("family") or ""),
                                      payload={"contract_audit_id": запуск.get("contract_audit_id")
                                               or ag.get("contract_audit_id"), "use_cache": False,
                                               "user_context": str(запуск.get("user_context") or ""),
                                               "attachments": запуск.get("attachments") or None,
                                               "deliver_filter": str(запуск.get("deliver_filter") or ""),
                                               "actor_sub": _sub_запуска,
                                               "trigger": payload.get("trigger_node"), "trace_id": obs.current_trace_id()})
        await run_bus.bus().publish_request(job, obs.current_trace_id())
        await hitl_store.decide(item_id, "approved", actor, reason)
        await audit_store.record(actor, "hitl.approve", item_id, {"agent_id": ag["id"], "channel": "spawn", "job_id": job["id"]})
        obs.inc("abop_hitl_total", decision="approve")
        return JSONResponse({"id": item_id, "state": "approved", "job_id": job["id"], "delivery": "прогон поставлен в очередь"})
    # approve: запрос материала (F10) — доставки нет: подтверждают, что запрос ушёл руками.
    # Материал приедет снаружи (почта клиента, банк-клиент), проверка вернётся повторным
    # прогоном; заявка держит дверь открытой и помнит, что уже запрошено.
    if payload.get("kind") == "material":
        await hitl_store.decide(item_id, "approved", actor, reason)
        await hitl_store.update_payload(item_id, {"result_state": "requested", "запрошено": True})
        await audit_store.record(actor, "hitl.material", item_id,
                                 {"agent_id": item.get("agent_id"),
                                  "что": str(payload.get("что") or "")[:200],
                                  "у_кого": payload.get("у_кого")}, severity="info")
        obs.inc("abop_hitl_total", decision="approve")
        await _записать_исход(item, item_id, "requested",
                              "материал запрошен: " + str(payload.get("что") or "")[:200])
        return JSONResponse({"id": item_id, "state": "approved",
                             "delivery": "материал помечен запрошенным"})
    # approve: команда навыка (канал command) → в шину, исполнит коннектор-воркер
    if payload.get("kind") == "command":
        if not getattr(run_bus.bus(), "active", False):
            raise HTTPException(503, "шина не подключена — команду некуда публиковать")
        res = await run_bus.publish_command(str(payload.get("system") or ""), str(payload.get("type") or "command"),
                                            payload.get("payload") if isinstance(payload.get("payload"), dict) else {},
                                            actor=actor, trace_id=str(payload.get("trace_id") or obs.current_trace_id()))
        await hitl_store.decide(item_id, "approved", actor, reason)
        # Д4, статусная машина доставки: подготовлено → согласовано (тут) → отправлено
        # (result_state=sent, результат уточняется) → создано/не создано (command.done/failed
        # из шины). Промежуточный статус обязан существовать: пока коннектор молчит, карточка
        # говорит «результат уточняется», а не «неизвестно».
        await hitl_store.update_payload(item_id, {"command_id": (res.get("command") or {}).get("id"),
                                                  "topic": res.get("topic"),
                                                  "dedup_key": (res.get("command") or {}).get("dedup_key"),
                                                  "result_state": "sent", "sent_ms": int(_time.time() * 1000)})
        await audit_store.record(actor, "hitl.approve", item_id, {"agent_id": item.get("agent_id"), "channel": "command",
                                                                  "topic": res.get("topic"), "command_id": (res.get("command") or {}).get("id")})
        obs.inc("abop_hitl_total", decision="approve")
        # Исход — в прогон, ровно как у канала ниже. Без этой строки подтверждённая команда
        # навсегда оставалась в карточке прогона «ожидает подтверждения оператора»: заявка уже
        # решена, очередь пуста, кнопки нет — человек видит тупик и не может понять, ушло или нет.
        # Поймано на прогоне run-plan-pr2930.v1-d4bf39: четыре задачи в OpenProject подтверждены,
        # а карточка показывала ожидание.
        await _записать_исход(item, item_id, "real",
                              "команда отправлена в " + str(res.get("topic") or "шину")
                              + " — исполняет коннектор")
        resumed = await _resume_job_after_hitl(item_id, payload, "approve")
        return JSONResponse({"id": item_id, "state": "approved", "delivery": "команда опубликована в " + str(res.get("topic")),
                             "command_id": (res.get("command") or {}).get("id"), "resumed_job": resumed})
    # approve → реальная отправка в канал
    cfg = payload.get("cfg") or {}
    # Имя файла — то, что посчитал прогон и положил в заявку: подтверждают то, что видели.
    # Пересчёт здесь дал бы другой файл, если прогон успели переименовать или данные изменились.
    out = await _send_channel(cfg, payload.get("agent_name"), payload.get("html") or "", real=True,
                              имя_файла=str(payload.get("имя_файла") or ""))
    await hitl_store.decide(item_id, "approved", actor, reason)
    await audit_store.record(actor, "hitl.approve", item_id,
                             {"agent_id": item.get("agent_id"), "channel": item.get("channel"),
                              "result": str(out)[:200]}, severity="info")
    obs.inc("abop_hitl_total", decision="approve")
    obs.log_event("info", "hitl.approved", item_id=item_id, channel=item.get("channel"))
    # Исход — в прогон: иначе карточка в журнале навсегда показывает «ожидает подтверждения» у
    # давно отправленного письма, и то же неверное говорят отчёт и выгрузка.
    await _записать_исход(item, item_id, "real", str(out)[:400])
    resumed = await _resume_job_after_hitl(item_id, payload, "approve")
    return JSONResponse({"id": item_id, "state": "approved", "delivery": str(out)[:400], "resumed_job": resumed})


async def _resume_job_after_hitl(item_id: str, payload: dict, decision: str) -> str | None:
    """Вернуть ждущее заявку задание цепочки в очередь.

    Сама работа живёт в `server/decisions`: её зовёт и этот маршрут, и фоновый проход по срокам, а
    фоновому проходу импортировать HTTP-домен незачем. Имя оставлено — по нему зовут из четырёх
    мест этого файла.
    """
    return await decisions.возобновить_задание(item_id, payload, decision)

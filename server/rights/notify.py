# -*- coding: utf-8 -*-
"""Аутбокс уведомлений прав (шаг 5 плана прав, docs/ACCESS_RIGHTS_IMPL_PLAN.md §5).

Заявка подана → admin; решена → подавшему; срок кончается через 7 дней → субъекту; доступ отозван или
истёк → субъекту. Канал — бот в чате (решение владельца 18.12, викторина №4): бот кабинета читает свои
строки `GET /api/me/notify` по подпискам привязки (`prefs`, `PATCH /api/bot/me`) и отмечает отправку
`POST /api/me/notify/sent`. Строка пишется и без привязки у адресата: привяжет бота позже — получит
непрочитанное (строки старше 30 дней снимает уборщик).

Уведомление — побочный эффект действия с правами: ошибка здесь идёт в журнал и не роняет действие.
«Кому» для строки права: человек — сам, агент — владелец, сервис-аккаунт — заведший; отдел и
организация — никому (их строки меняет admin, история — в журнале прав)."""
from __future__ import annotations

import logging
from datetime import date, timedelta

from . import store, subjects

log = logging.getLogger("abop.rights.notify")

DECISIONS, RIGHTS = "decisions", "rights"     # флаги подписки привязки бота (bot_links.ФЛАГИ_УВЕДОМЛЕНИЙ)
EVENTS = {"request_open": DECISIONS, "request_decided": DECISIONS, "expiring": RIGHTS, "revoked": RIGHTS,
          "expired": RIGHTS}
SOON = 7                                       # дней до конца срока — «срок кончается»

_KINDS = {"role": "роль", "dept": "доступ к отделу", "system": "система", "tool": "инструмент",
          "models": "модели", "llm_key": "ключ LLM", "channel": "канал", "mcp_client": "клиент MCP",
          "agent": "агент", "workspace": "воркспейс"}
_TO = {"user": "пользователю", "agent": "агенту", "service": "клиенту"}


def _что(kind: str, resid: str, action: str = "") -> str:
    хвост = f" ({action})" if action and action != "allow" else ""
    return f"{_KINDS.get(kind, kind)} {resid}".strip() + хвост


def _till(g: dict) -> date:
    return date.fromisoformat(str(g["till"])[:10])


async def _emit(event: str, *, to_sub: str, text: str, dedup: str | None = None, **поля) -> int:
    if not to_sub:
        return 0
    try:
        return 1 if await store.notify_add(to_sub=to_sub, event=event, flag=EVENTS[event], text=text,
                                           dedup=dedup, **поля) else 0
    except Exception:  # noqa: BLE001 — уведомление не роняет действие с правами
        log.warning("rights.notify: %s → %s не записано", event, to_sub, exc_info=True)
        return 0


async def person_of(kind: str, sid: str) -> str:
    """Адресат события строки права (см. модуль): пусто — адресата нет."""
    if kind == "user":
        return sid
    if kind == "agent":
        a = await subjects.agent(sid)
        return await subjects.owner_sub_of(a) if a else ""
    if kind == "service":
        return str((await subjects.service(sid) or {}).get("created_by_sub") or "")
    return ""


async def request_open(req: dict, who: str, people: list[dict] | None = None) -> int:
    """Заявка подана → каждому действующему admin, кроме подавшего (свою он видит в «Мои права»)."""
    people = people if people is not None else await subjects.users()
    кому = "себе" if (req["subject_kind"], req["subject_id"]) == ("user", req["requested_by"]) \
        else f"{_TO.get(req['subject_kind'], req['subject_kind'])} {req['subject_id']}"
    text = (f"ABOP: заявка {req['id']} от {who} — {_что(req['resource_kind'], req['resource_id'], req['action'])} "
            f"{кому}." + (f" Основание: {req['basis']}." if req.get("basis") else "") + " Решить: Права доступа → Заявки.")
    поля = {"subject_kind": req["subject_kind"], "subject_id": req["subject_id"],
            "resource_kind": req["resource_kind"], "resource_id": req["resource_id"], "payload": {"request_id": req["id"]}}
    n = 0
    for p in people:
        if p.get("enabled", True) and p.get("level") == "admin" and p["id"] != req["requested_by"]:
            n += await _emit("request_open", to_sub=p["id"], text=text, dedup=f"request_open:{req['id']}", **поля)
    return n


async def request_decided(req: dict, new: dict, who: str) -> int:
    """Заявка решена → подавшему: выдана (до какой даты) или отклонена (причина)."""
    что = _что(req["resource_kind"], req["resource_id"], req["action"])
    if new["state"] == "granted":
        g = (await store.list_grants(id=new["grant_id"]) or [{}])[0]
        срок = "бессрочно" if g.get("never") else f"до {_till(g).strftime('%d.%m.%Y')}" if g.get("till") else "?"
        text = f"ABOP: заявка {req['id']} выдана — {что}, {срок}."
    elif new["state"] == "denied":
        text = f"ABOP: заявка {req['id']} отклонена ({who}). Причина: {new.get('deny_reason') or '—'}."
    else:
        return 0                                    # отменена подавшим — ему и так известно
    return await _emit("request_decided", to_sub=req["requested_by"], text=text, dedup=f"request_decided:{req['id']}",
                       subject_kind=req["subject_kind"], subject_id=req["subject_id"],
                       resource_kind=req["resource_kind"], resource_id=req["resource_id"],
                       payload={"request_id": req["id"], "state": new["state"]})


async def revoked(g: dict, reason: str | None, who: str) -> int:
    """Строка отозвана → субъекту (человеку; агенту — владельцу)."""
    text = f"ABOP: право отозвано ({who}) — {_что(g['resource_kind'], g['resource_id'], g['action'])}." \
        + (f" Причина: {reason}." if reason else "")
    return await _emit("revoked", to_sub=await person_of(g["subject_kind"], g["subject_id"]), text=text,
                       dedup=f"revoked:{g['id']}", subject_kind=g["subject_kind"], subject_id=g["subject_id"],
                       resource_kind=g["resource_kind"], resource_id=g["resource_id"], payload={"reason": reason})


async def revoked_all(kind: str, sid: str, count: int, reason: str, who: str) -> int:
    """«Отозвать доступ» одним действием — одно уведомление, а не по строке."""
    text = f"ABOP: все права отозваны ({who}) — {count} стр." + (f" Причина: {reason}." if reason else "")
    return await _emit("revoked", to_sub=await person_of(kind, sid), text=text, subject_kind=kind, subject_id=sid,
                       payload={"reason": reason, "count": count})


async def expiring(g: dict, today: date) -> int:
    """Срок кончается через `SOON` дней — раз на строку (dedup). Продление — новая строка: заявка админу."""
    text = (f"ABOP: срок права истекает {_till(g).strftime('%d.%m.%Y')} (через {(_till(g) - today).days} дн.) — "
            f"{_что(g['resource_kind'], g['resource_id'], g['action'])}. Продление — заявка админу.")
    return await _emit("expiring", to_sub=await person_of(g["subject_kind"], g["subject_id"]), text=text,
                       dedup=f"expiring:{g['id']}", subject_kind=g["subject_kind"], subject_id=g["subject_id"],
                       resource_kind=g["resource_kind"], resource_id=g["resource_id"])


async def expired(g: dict) -> int:
    text = f"ABOP: срок права истёк {_till(g).strftime('%d.%m.%Y')} — {_что(g['resource_kind'], g['resource_id'], g['action'])} больше не действует."
    return await _emit("expired", to_sub=await person_of(g["subject_kind"], g["subject_id"]), text=text,
                       dedup=f"expired:{g['id']}", subject_kind=g["subject_kind"], subject_id=g["subject_id"],
                       resource_kind=g["resource_kind"], resource_id=g["resource_id"])


async def sweep(*, today: date | None = None, expired_ids=()) -> dict:
    """Проход уборщика: active с till в (сегодня; сегодня + SOON] → «срок кончается»; строки, которые
    `store.expire_due` только что перевёл в expired (`expired_ids`), → «срок истёк». Сколько записано."""
    today = today or date.today()
    out = {"expiring": 0, "expired": 0}
    for g in await store.list_grants(state="active"):
        if g.get("never") or not g.get("till"):
            continue
        if today < _till(g) <= today + timedelta(days=SOON):
            out["expiring"] += await expiring(g, today)
    for gid in expired_ids:
        hit = await store.list_grants(id=gid)
        if hit:
            out["expired"] += await expired(hit[0])
    return out


def wanted(prefs: dict | None, event: str) -> bool:
    """Подписка адресата: режим off — ничего, decisions — только заявки, иначе по флагам привязки.
    Без prefs (не бот: веб, десктоп) — всё."""
    if prefs is None:
        return True
    mode = prefs.get("mode") or "all"
    if mode == "off":
        return False
    flag = EVENTS[event]
    return flag == DECISIONS if mode == "decisions" else bool(prefs.get(flag, True))

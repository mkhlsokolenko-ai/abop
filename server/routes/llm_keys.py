# -*- coding: utf-8 -*-
"""Виртуальные ключи LLM (§5.7, мокап scr-llm «виртуальные ключи»).

Четыре ручки вокруг одного вопроса: «чьи деньги тратит этот прогон».

* `GET /api/llm/keys` — видимые ключи + политика «разрешать без ключа» одним ответом:
  экран рисует реестр и переключатель вместе, политика без реестра не показывается;
* `POST /api/llm/keys` — выдать ключ СЕБЕ (manager+). Строка ключа в ответе ЕДИНСТВЕННЫЙ
  РАЗ: сервер хранит хэш, повторного показа не существует — «вспомнить ключ» = отозвать
  и выдать новый;
* `POST /api/llm/keys/{id}/revoke` — отзыв: новые запуски по ключу 404, траты остаются;
* `POST /api/llm/keys/policy` — «разрешать без вирт-ключа» (admin). При запрете запуск
  без ключа = 422 до очереди.

Имена параметров пути — латиницей: Starlette не признаёт кириллический параметр
маршрутом (см. шапку `routes/channels.py`). Списание — в `run_exec`/`engine_acp` после
`run_store.save`: атрибуция там, где известна итоговая цена. Чат и интерактивные туры
остаются на пользователе (граница v1). Выдача «на другого» — после внешнего эндпоинта
§5.8: сейчас владелец ключа очевиден, это тот, кто его выдал.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from .. import admin_store, audit_store, llm_keys
from .. import observability as obs
from ..deps import require_level, user

router = APIRouter()


async def разрешён_запуск_без_ключа() -> bool:
    """Дефолт — да: иначе существующие запуски сломались бы в момент выката фичи.
    Запрет — осознанное решение инсталляции (admin_config `llmAllowNoKey`)."""
    return (await admin_store.all()).get("llmAllowNoKey") is not False


async def _пул_доступен(pool: str, u: dict) -> bool | None:
    """Срез-2 §5.6 (11.12): пул существует и выдан отделу этого человека — scope пуст
    выдаётся всем, admin обходит (политика среды). None — пула с таким id нет. Проверка
    стоит на выдаче и переводе ключа: ключ с чужим пулом не заводится, а уже выданные
    ключи не отваливаются при правке scope (выдано — выдано, снятие через отзыв пула)."""
    if not pool:
        return True
    пулы = (await admin_store.all()).get("llmPools") or []
    пул = next((p for p in пулы if str(p.get("id")) == pool), None)
    if пул is None:
        return None
    if str(u.get("level") or "") == "admin":
        return True
    области = [str(x or "").strip() for x in (пул.get("scope") or [])]
    if not области:
        return True
    return str(u.get("department") or "") in области


async def _гейт_пула(pool: str, u: dict) -> None:
    """Честный отказ словами, а не тихое игнорирование пула в ключе."""
    доступен = await _пул_доступен(pool, u)
    if доступен is None:
        raise HTTPException(404, "пул не найден — возможно, его сняли")
    if not доступен:
        raise HTTPException(403, "пул не выдан вашему отделу — админ расширит scope или выдаст другой")


@router.get("/api/llm/keys")
async def список(u: dict = Depends(user)) -> dict:
    """Ключи, видимые по ABAC (свои — всем; отдел — manager/support; всё — admin),
    с тратами за текущие сутки и политикой запуска без ключа. `mine` ставит сервер:
    фронт не знает свой sub и не должен."""
    from ..deps import _sub
    sub = _sub(u)
    rows = await llm_keys.видимые(u)
    for r in rows:
        r["mine"] = (r.get("sub") == sub)
    return {"keys": rows, "allow_no_key": await разрешён_запуск_без_ключа()}


@router.post("/api/llm/keys")
async def выдать(body: dict, u: dict = Depends(user)) -> dict:
    """Завести ключ. Строка ключа в ответе — один раз, дальше только хэш. Срок (G9 плана прав): `term`
    обязателен — лестница 7·30·90·180·365 или дата до года. Гейт `keys` в `off`/`shadow` отдаёт ключ
    без срока как прежде (тень пишет строку `term_required`), в `enforce` — 422 `term_required`."""
    from ..rights import gates, terms
    require_level(u, "manager")
    name = str((body or {}).get("name") or "").strip()
    if not name:
        raise HTTPException(422, "задайте имя ключа: по нему узнают, на что тратится")
    try:
        лимит = float((body or {}).get("limit_rub_day") or 0)
    except (TypeError, ValueError):
        raise HTTPException(422, "limit_rub_day: дневной лимит в рублях (число)")
    if лимит < 0:
        raise HTTPException(422, "limit_rub_day: не бывает отрицательного дневного лимита")
    try:
        срок, _ = terms.parse(body)                      # ошибка в сроке — 422 в любом режиме гейта
    except terms.TermError as ош:
        raise HTTPException(422, f"{ош.code}: {ош.why}")
    if срок is None and gates.term_gate("llm_key", name[:80]):
        raise HTTPException(422, "term_required: укажите срок ключа — term: {days: 7|30|90|180|365} "
                                 "или {date: 'YYYY-MM-DD'}, не дольше года")
    pool = str((body or {}).get("pool") or "").strip()
    await _гейт_пула(pool, u)
    модели = [str(m or "").strip() for m in ((body or {}).get("allowed_models") or [])
              if str(m or "").strip()]
    if any("," in m or " " in m for m in модели):
        raise HTTPException(422, "allowed_models: список имён моделей, каждое — отдельный элемент")
    rec = await llm_keys.выдать(u, name, лимит or None, pool, модели or None, till=срок or "")
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "llm.key.create",
                             rec["id"], {"имя": name, "лимит_день": лимит or None, "пул": pool,
                                         "allowed_models": модели, "срок": срок or "без срока"})
    obs.log_event("info", "llm.key.create", id=rec["id"], who=u.get("name") or u.get("sub"))
    return rec


@router.post("/api/llm/keys/{id}/models")
async def назначить_модели(id: str, body: dict, u: dict = Depends(user)) -> dict:
    """Модельный allowlist ключа (R-04): какие модели/пулы каскада этому ключу разрешены.
    Правит владелец или админ; пустой список = ключ не сужает политику (общая остаётся).
    Политика инсталляции (fail-closed, роли/отделы) — отдельной ручкой /api/llm/model-policy."""
    модели = [str(m or "").strip() for m in ((body or {}).get("allowed_models") or [])
              if str(m or "").strip()]
    if any("," in m or " " in m for m in модели):
        raise HTTPException(422, "allowed_models: список имён моделей, каждое — отдельный элемент")
    if not await llm_keys.назначить_модели(id, модели, u):
        raise HTTPException(404, "ключ не найден, отозван — или модели назначает владелец "
                                 "(админ — любой)")
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "llm.key.models", id,
                             {"allowed_models": модели})
    return {"ok": True, "allowed_models": модели}


@router.post("/api/llm/keys/{id}/pool")
async def сменить_пул(id: str, body: dict, u: dict = Depends(user)) -> dict:
    """Перевести ключ на другой пул (владелец или админ): маршрут его внешних вызовов.
    Перевод на чужой по scope пул — 403: выдача отделами (срез-2 §5.6) обязана
    действовать и здесь, иначе гейт выдачи обходится переводом."""
    pool = str((body or {}).get("pool") or "").strip()
    await _гейт_пула(pool, u)
    if not await llm_keys.перевести_на_пул(id, pool, u):
        raise HTTPException(404, "ключ не найден, отозван — или переводит владелец (админ — любой)")
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "llm.key.pool", id, {"пул": pool})
    return {"ok": True, "pool": pool}


@router.post("/api/llm/keys/{id}/revoke")
async def отозвать(id: str, u: dict = Depends(user)) -> dict:
    """Отзыв: запуски по ключу больше не проходят (404 на старте), журнал трат не трогаем."""
    ok = await llm_keys.отозвать(id, u)
    if not ok:
        raise HTTPException(404, "ключ не найден, уже отозван — или отзывать может владелец "
                                 "(админ — любой)")
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "llm.key.revoke", id, {})
    obs.log_event("info", "llm.key.revoke", id=id, who=u.get("name") or u.get("sub"))
    return {"ok": True}


@router.post("/api/llm/keys/policy")
async def политика(body: dict, u: dict = Depends(user)) -> dict:
    """«Разрешать без виртуального ключа» — политика инсталляции, правит админ."""
    require_level(u, "admin")
    разрешать = bool((body or {}).get("allow_no_key"))
    editor = u.get("name") or u.get("sub") or "dev"
    await admin_store.save("llmAllowNoKey", разрешать, editor=editor)
    await audit_store.record(editor, "llm.key.policy", "llmAllowNoKey",
                             {"allow_no_key": разрешать})
    return {"ok": True, "allow_no_key": разрешать}

# -*- coding: utf-8 -*-
"""Пулы моделей и внешний эндпоинт LLM (§5.6+§5.8, мокап scr-llm: вкладки «Пулы моделей»/«Маршрутизация»).

* Пул — публичное имя над упорядоченным каскадом моделей: балансировка (приоритет/круг),
  фейловер, дневной лимит ₽, выдача отделам, локальный контур. Стор — admin_config
  `llmPools`/`llmRouting` (конфигурация инсталляции, не данные арендатора). Вызов —
  `clients.chat(cascade=члены)`: те же гейты, пулы учёток и cooldown, что у прогонов —
  второго пути к провайдеру не появляется.
* Эндпоинт `/api/llm/v1` (§5.8) — OpenAI-совместимый: `POST /v1/chat/completions`,
  `GET /v1/models`. Аутентификация — виртуальным ключом (Bearer vk-…, §5.7): находим
  запись хэшем, атрибуция и дневной лимит на ключе, списание — в llm_spend_log (scope
  'key' и 'pool', окно суток одно на всех). `model` = имя пула | «auto» (автороутинг:
  лёгкое/сложное по объёму запроса) | точная модель. Без ключа — 401, если политика
  `llmAllowNoKey` не разрешает.
* Границы v1 (честные, DEPLOY-журнал 11.12): стрим не поддержан (stream=true → 422);
  прогоны по дефолту на профилях, перевод на пул — осознанная ручка
  `PUT /api/llm/runs-route` (11.12, «полный пункт 2»); исчерпан дневной бюджет пула →
  downgrade на локальную модель (если есть), не отказ.
"""
from __future__ import annotations

import re
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import admin_store, audit_store, clients, llm_keys, observability as obs
from ..deps import require_level, user

router = APIRouter()

_ИМЯ = re.compile(r"^[\w\- а-яёА-ЯЁ.]{2,120}$")
STRATEGIES = ("priority", "round")


def _пул_моего_отдела(пул: dict, u: dict) -> bool:
    """Выдан ли пул отделу этого человека: scope пуст = всем; admin — любой (это
    политика среды, срез-2 §5.6: витрина списка полная, выдача ключа — только на свой)."""
    if str(u.get("level") or "") == "admin":
        return True
    области = [str(x or "").strip() for x in (пул.get("scope") or [])]
    if not области:
        return True
    return str(u.get("department") or "") in области


def _кто(u: dict) -> str:
    return str(u.get("name") or u.get("sub") or "dev")


async def _пулы() -> list[dict]:
    return list((await admin_store.all()).get("llmPools") or [])


async def _сохр(пулы: list[dict], editor: str) -> None:
    await admin_store.save("llmPools", пулы, editor=editor)


async def _роутинг() -> dict:
    конф = (await admin_store.all()).get("llmRouting") or {}
    return {"on": конф.get("on") is not False, "fast": str(конф.get("fast") or ""),
            "complex": str(конф.get("complex") or "")}


def _кандидаты() -> list[str]:
    """Модели, которые можно класть в пул: включённые из реестра (ADR-091) + свой бокс
    (local/) + каскад .env. Ровно те, что реально ответят на вызове."""
    out: list[str] = []
    from .. import providers_store as ps
    for п in ps.все_включённые():
        out += [str(м.get("id") or "") for м in (п.get("models") or []) if м.get("id")]
    act = clients.llm_active()
    if act.get("base_url"):
        лок = "local/" + str(act.get("model") or "qwen")
        if лок not in out:
            out.append(лок)
    from ..config import settings
    for профиль in ("standard", "research", "code"):
        for м in settings.cascade_for(профиль):
            if м not in out:
                out.append(м)
    return out


def _норм(тело: dict, прочие: list[dict]) -> dict:
    """Валидация тела пула. Дефолт один: перенос помечаем здесь, применяет вызывающий."""
    имя = str((тело or {}).get("name") or "").strip()
    if not _ИМЯ.match(имя):
        raise HTTPException(422, "имя пула: 2–120 символов")
    if any(str(p.get("name") or "").strip().lower() == имя.lower() for p in прочие):
        raise HTTPException(409, "пул с таким именем уже есть")
    члены = [str(m or "").strip() for m in ((тело or {}).get("members") or []) if str(m or "").strip()]
    члены = list(dict.fromkeys(члены))          # дубль в каскаде — второй раз тот же ключ
    if not члены:
        raise HTTPException(422, "пул без моделей не работает: добавьте хотя бы одну")
    лок = bool((тело or {}).get("local"))
    if лок and not all(m.startswith("local/") for m in члены):
        raise HTTPException(422, "локальный контур — только local/-модели, без выхода наружу")
    стратегия = str((тело or {}).get("strategy") or "priority")
    if стратегия not in STRATEGIES:
        raise HTTPException(422, "strategy: priority или round")
    try:
        лимит = float((тело or {}).get("limit_rub_day") or 0)
    except (TypeError, ValueError):
        raise HTTPException(422, "limit_rub_day: дневной лимит в рублях (число)")
    if лимит < 0:
        raise HTTPException(422, "limit_rub_day: не бывает отрицательного дневного лимита")
    области = [str(x or "").strip() for x in ((тело or {}).get("scope") or []) if str(x or "").strip()]
    return {"name": имя, "members": члены, "strategy": стратегия,
            "failover": (тело or {}).get("failover") is not False,
            "limit_rub_day": (лимит or None), "scope": list(dict.fromkeys(области)),
            "local": лок, "default": bool((тело or {}).get("default"))}


async def _потрачено_пул(id_: str) -> float:
    from .. import model_pools as mp
    return await mp.потрачено("pool", id_, 86400)


def _каскад_пула(пул: dict) -> list[str]:
    """Порядок членов пула — общий с прогонами (server/model_pools.каскад_пула):
    v1-эндпоинт, прогоны и экран обязаны звать один маршрут, не две копии логики."""
    from .. import model_pools as mp
    return mp.каскад_пула(пул)


@router.get("/api/llm/pools")
async def список(u: dict = Depends(user)) -> dict:
    """Пулы, автороутинг, маршрут прогонов и кандидаты для редактора одним ответом:
    экран рисует витрину и «＋ Пул» из одних данных. Видеть — любой вход: это маршрут
    среды. `могу` на каждом пуле — срез-2 (§5.6): этим отделам пул выдан, чужой в
    выпадающем списке ключа не появится."""
    пулы = await _пулы()
    for п in пулы:
        п["потрачено_за_день"] = round(await _потрачено_пул(п["id"]), 2)
        п["могу"] = _пул_моего_отдела(п, u)
    from .. import model_pools as mp
    return {"pools": пулы, "routing": await _роутинг(), "candidates": _кандидаты(),
            "runs_route": await mp.маршрут_прогонов()}


@router.post("/api/llm/pools")
async def создать(body: dict, u: dict = Depends(user)) -> dict:
    """Создать пул (manager+): имя, каскад моделей, параметры, выдача отделам. Дефолт
    переносится со старого — дефолтный пул ровно один."""
    require_level(u, "manager")
    пулы = await _пулы()
    п = _норм(body, пулы)
    п.update({"id": "pool-" + secrets.token_hex(4),
              "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "createdBy": _кто(u)})
    if п["default"]:
        for другой in пулы:
            другой["default"] = False
    пулы.append(п)
    await _сохр(пулы, _кто(u))
    await audit_store.record(_кто(u), "llm.pool.create", п["id"],
                             {"имя": п["name"], "каскад": " → ".join(п["members"])})
    return п


@router.put("/api/llm/pools/{id}")
async def править(id: str, body: dict, u: dict = Depends(user)) -> dict:
    """Правка пула (manager+): каскад, параметры, выдача, перенос дефолта."""
    require_level(u, "manager")
    пулы = await _пулы()
    ix = next((i for i, p in enumerate(пулы) if str(p.get("id")) == id), None)
    if ix is None:
        raise HTTPException(404, "нет такого пула")
    п = _норм(body, [p for i, p in enumerate(пулы) if i != ix])
    п.update({"id": пулы[ix]["id"], "created": пулы[ix].get("created") or "",
              "createdBy": пулы[ix].get("createdBy") or ""})
    if п["default"]:
        for другой in пулы:
            другой["default"] = False
    пулы[ix] = п
    await _сохр(пулы, _кто(u))
    await audit_store.record(_кто(u), "llm.pool.update", п["id"],
                             {"имя": п["name"], "каскад": " → ".join(п["members"])})
    return п


@router.delete("/api/llm/pools/{id}")
async def удалить(id: str, u: dict = Depends(user)) -> dict:
    """Снять пул (manager+). Дефолтный не снимается: сначала назначьте другой — маршрут
    «без явного пула» не может повиснуть в воздухе."""
    require_level(u, "manager")
    пулы = await _пулы()
    п = next((p for p in пулы if str(p.get("id")) == id), None)
    if not п:
        raise HTTPException(404, "нет такого пула")
    if п.get("default"):
        raise HTTPException(422, "пул «" + п["name"] + "» назначен по умолчанию — сначала дефолт другому")
    await _сохр([p for p in пулы if str(p.get("id")) != id], _кто(u))
    await audit_store.record(_кто(u), "llm.pool.delete", id, {"имя": п["name"]})
    return {"ok": True}


@router.put("/api/llm/routing")
async def роутинг(body: dict, u: dict = Depends(user)) -> dict:
    """Автороутинг (admin): лёгкие/сложные запросы → пулы. Применяется к model="auto"
    на эндпоинте; выключен — без явного пула идёт дефолтный."""
    require_level(u, "admin")
    пулы = {str(p.get("id")) for p in await _пулы()}
    тек = await _роутинг()
    out = {"on": bool((body or {}).get("on")),
           "fast": str((body or {}).get("fast") or тек["fast"]),
           "complex": str((body or {}).get("complex") or тек["complex"])}
    for k in ("fast", "complex"):
        if out[k] and out[k] not in пулы:
            raise HTTPException(422, f"pool для «{k}» не найден")
    await admin_store.save("llmRouting", out, editor=_кто(u))
    await audit_store.record(_кто(u), "llm.routing", "llmRouting", out)
    return out


@router.put("/api/llm/runs-route")
async def маршрут_прогонов_put(body: dict, u: dict = Depends(user)) -> dict:
    """Прогоны через пул или на профилях (admin): admin_config `llmRunRoute`. Дефолт —
    профили (граница v1 §5.6); перевод на пул меняет LLM-маршрут всех прогонов —
    поэтому ручка админская и пишется в журнал."""
    require_level(u, "admin")
    mode = str((body or {}).get("mode") or "").strip()
    if mode not in ("profiles", "pool"):
        raise HTTPException(422, "mode: profiles (как сейчас) или pool (каскадом пула)")
    pool = str((body or {}).get("pool") or "").strip()
    if mode == "pool":
        if not pool:
            raise HTTPException(422, "для mode=pool укажите пул")
        if pool not in {str(p.get("id")) for p in await _пулы()}:
            raise HTTPException(404, "пул не найден")
    else:
        pool = ""           # обратно на профили — пул не нужен, не тянем мёртвую ссылку
    out = {"mode": mode, "pool": pool}
    await admin_store.save("llmRunRoute", out, editor=_кто(u))
    await audit_store.record(_кто(u), "llm.runs_route", "llmRunRoute", out)
    return out


# ── §5.8: внешний OpenAI-совместимый эндпоинт — своя авторизация (Bearer vk-…) ──────────────

async def _ключ_запроса(request: Request) -> dict | None:
    auth = str(request.headers.get("authorization") or "")
    токен = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not токен:
        return None
    import hashlib
    return await llm_keys.найти_по_хэшу(hashlib.sha256(токен.encode("utf-8")).hexdigest())


async def _гейт(request: Request) -> dict | None:
    """Ключ запроса или честный 401. Аноним — только если политика это разрешает
    (без атрибуции лимиты и квоты не работают — мокап предупреждает тем же текстом)."""
    ключ = await _ключ_запроса(request)
    if ключ:
        return ключ
    from .llm_keys import разрешён_запуск_без_ключа
    if await разрешён_запуск_без_ключа():
        return None
    raise HTTPException(401, "нужен виртуальный ключ: Authorization: Bearer vk-…")


@router.get("/api/llm/v1/models")
async def v1_models(request: Request) -> dict:
    """OpenAI-совместимый список: пулы и модели. Пул помечен owned_by=abop-pool."""
    await _гейт(request)
    data = [{"id": str(p["name"]), "object": "model", "owned_by": "abop-pool"}
            for p in await _пулы()]
    data += [{"id": м, "object": "model", "owned_by": "abop"} for м in _кандидаты()]
    return {"object": "list", "data": data}


@router.post("/api/llm/v1/chat/completions")
async def v1_chat(body: dict, request: Request) -> dict:
    """Chat completion. model: имя пула (каскад его членов) | «auto» (автороутинг:
    лёгкое/сложное по объёму запроса — до ~6 000 символов промпта считается лёгким) |
    точная модель | пусто → дефолтный пул. Ответ — OpenAI-формат, usage честный."""
    ключ = await _гейт(request)
    if (body or {}).get("stream"):
        raise HTTPException(422, "стрим пока не поддержан — повторите с stream=false")
    сообщения = []
    for m in ((body or {}).get("messages") or []):
        if not isinstance(m, dict):
            continue
        контент = m.get("content")
        if isinstance(контент, list):     # мультимодальный формат OpenAI: text-части конкатенацией
            контент = "".join(str(ч.get("text") or "") for ч in контент if isinstance(ч, dict))
        сообщения.append({"role": str(m.get("role") or "user"), "content": str(контент or "")})
    if not [m for m in сообщения if m["content"] or m["role"] != "system"]:
        raise HTTPException(422, "messages: хотя бы одно сообщение с content")

    model = str((body or {}).get("model") or "").strip()
    пулы = await _пулы()
    явный = bool(model) and model.lower() != "auto"
    пул = next((p for p in пулы if p["id"] == model or str(p.get("name") or "").lower() == model.lower()), None) if явный else None
    if not явный:
        роут = await _роутинг()
        if model.lower() == "auto" and роут["on"]:
            объём = sum(len(m["content"]) for m in сообщения)
            вид = "fast" if объём < 6000 else "complex"
            пул = next((p for p in пулы if p["id"] == роут[вид]), None)
        if пул is None:
            пул = next((p for p in пулы if p.get("default")), пулы[0] if пулы else None)
        model = (пул or {}).get("name") or model

    if ключ:
        if await llm_keys.исчерпан(ключ):
            raise HTTPException(402, f"дневной лимит ключа «{ключ['name']}» исчерпан — решает владелец лимита")
        if явный and пул and ключ.get("pool") and ключ["pool"] != пул["id"]:
            raise HTTPException(403, f"ключ «{ключ['name']}» приписан к пулу «{ключ['pool']}», а не к этому")
        if not явный and ключ.get("pool"):
            # ключ приписан к пулу — его вызовы без явной модели идут каскадом СВОЕГО пула;
            # автороутинг/дефолт его не перекрывают, иначе атрибуция теряет смысл
            свой = next((p for p in пулы if p["id"] == ключ["pool"]), None)
            if свой:
                пул = свой
                model = свой.get("name") or model

    каскад: list[str] | None = None
    if пул:
        лимит = float(пул.get("limit_rub_day") or 0)
        if лимит and (await _потрачено_пул(пул["id"])) >= лимит:
            # Мокап: «после — downgrade, не отказ». Дешёвый контур — свой бокс; его нет —
            # честный 503 словами, а не молчаливая трата сверх бюджета.
            лок = [м for м in _кандидаты() if м.startswith("local/")]
            if not лок:
                raise HTTPException(503, f"дневной бюджет пула «{пул['name']}» исчерпан")
            каскад = лок
            model = (пул.get("name") or "") + " · downgrade → local"
        else:
            каскад = _каскад_пула(пул)
            model = пул.get("name") or model

    try:
        out = await clients.chat(
            сообщения, cascade=каскад, model=(None if каскад else (model or None)),
            temperature=float((body or {}).get("temperature") or 0.2),
            max_tokens=int((body or {}).get("max_tokens") or 4096))
    except RuntimeError as ex:      # весь каскад недоступен — честный 502
        raise HTTPException(502, f"LLM не ответил: {str(ex)[:200]}") from ex

    from ..pricing import cost_rub
    руб = float(cost_rub(str(out.get("model") or ""), int(out.get("input_tokens") or 0),
                         int(out.get("output_tokens") or 0)) or 0)
    if руб > 0:
        if ключ:
            await llm_keys.списать(ключ["id"], руб)
        if пул:
            from .. import model_pools as mp
            await mp.записать_трату(руб=руб, scope_kind="pool", scope_id=пул["id"])
    if ключ:
        await llm_keys.отметить_использование(ключ["id"])
    obs.log_event("info", "llm.v1.chat", model=str(out.get("model") or ""),
                  key=(ключ or {}).get("id", "no-key"), rub=round(руб, 4))
    return {
        "id": "chatcmpl-" + secrets.token_hex(8),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model or str(out.get("model") or ""),
        "choices": [{"index": 0,
                     "message": {"role": "assistant", "content": str(out.get("text") or "")},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": int(out.get("input_tokens") or 0),
                  "completion_tokens": int(out.get("output_tokens") or 0),
                  "total_tokens": int(out.get("input_tokens") or 0) + int(out.get("output_tokens") or 0),
                  # ₽ рядом с токенами: клиент шлюза (LUDA Д8) показывает «сколько стоило»
                  # без второго запроса в биллинг; не-OpenAI поля игнорируются клиентами
                  "cost_rub": round(руб, 4)},
    }

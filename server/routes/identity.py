# -*- coding: utf-8 -*-
"""Сквозной ID и личное: кто я, мои аккаунты во внешних системах, мои сценарии и память.

Домен вынесен из монолита (ADR-052, docs/RASKLADKA_SERVERA.md). Связывает мастер-UID человека с
его учётками в почте, трекере, CRM и 1С — тот самый адресный контекст, который наследует агент,
запущенный от имени пользователя (crosscutting-identity).

Правило домена: чужую связку видит только тот, у кого область `*`. Иначе карта аккаунтов стала бы
способом узнать, под каким именем коллега ходит в учётную систему.

Зависимости наружу: `server/deps` (личность и гейты) и сторы; `web_api` не импортируется.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

import datetime as _dt

from .. import audit_store, identity_store, personal_kb, userdata_store
from ..deps import _uid_of, require_level, user

from .. import admin_store, agent_store, run_store
from ..deps import can_see_family, user

router = APIRouter()


def _parse_rub(v, default: float) -> float:
    """Число рублей из значения квоты ('4 000 ₽' → 4000). Пусто/мусор → default."""
    if isinstance(v, (int, float)):
        return float(v)
    import re as _re
    digits = _re.sub(r"[^\d]", "", str(v or ""))
    return float(digits) if digits else default




@router.get("/api/me")
def me(u: dict = Depends(user)) -> dict:
    return {"user": u}


@router.get("/api/identity/me")
async def identity_me(u: dict = Depends(user)) -> dict:
    """Сквозной профиль ТЕКУЩЕГО пользователя: мастер-UID + department/roles (ABAC/RBAC из JWT) +
    карта его аккаунтов во внешних системах (почта/Redmine/CRM/1С). Это адресный контекст, который
    наследует агент, запущенный от имени пользователя."""
    return await identity_store.bundle(_uid_of(u), department=u.get("department"), roles=u.get("roles"))


@router.get("/api/identity/{uid}")
async def identity_get(uid: str, u: dict = Depends(user)) -> dict:
    """Сквозной профиль пользователя по UID. Свой профиль — всем; чужой — только admin/support (*)."""
    if uid != _uid_of(u) and u.get("department") not in ("*", None):
        raise HTTPException(403, "нет доступа к чужой идентичности")
    return await identity_store.bundle(uid)


@router.post("/api/identity/{uid}")
async def identity_link(uid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Привязать/обновить внешний аккаунт пользователя (account-linking). Admin-уровень.
    Тело: {system, external_id?, display?, attrs?}. Пример: {"system":"redmine","external_id":"pm.manager","attrs":{"assignee_id":4}}."""
    require_level(u, "admin")
    system = str((body or {}).get("system") or "").strip()
    if not system:
        raise HTTPException(422, "нужен system")
    editor = _uid_of(u) or "dev"
    row = await identity_store.link(uid, system, str((body or {}).get("external_id") or ""),
                                    str((body or {}).get("display") or ""),
                                    (body or {}).get("attrs") or {}, editor=editor)
    await audit_store.record(editor, "identity.link", f"{uid}:{system}", {"external_id": row.get("external_id")})
    return row


@router.delete("/api/identity/{uid}/{system}")
async def identity_unlink(uid: str, system: str, u: dict = Depends(user)) -> dict:
    """Отвязать аккаунт пользователя в системе. Admin-уровень."""
    require_level(u, "admin")
    await identity_store.unlink(uid, system)
    await audit_store.record(_uid_of(u) or "dev", "identity.unlink", f"{uid}:{system}", {})
    return {"ok": True}


@router.get("/api/me/scenarios")
async def my_scenarios(u: dict = Depends(user)) -> dict:
    """Черновики агентов ТЕКУЩЕГО пользователя (per-user, ключ = JWT sub) из Postgres — не localStorage,
    не видны другим. §БД-фаза (persistence-localstorage-hole)."""
    return {"scenarios": await userdata_store.get_scenarios(u.get("sub") or "")}


@router.post("/api/me/scenarios")
async def my_scenarios_save(body: dict, u: dict = Depends(user)) -> dict:
    """Сохранить черновики агентов текущего пользователя в Postgres. Тело: {scenarios:{key:scenario}}."""
    data = (body or {}).get("scenarios")
    if not isinstance(data, dict):
        raise HTTPException(422, "нужен объект scenarios")
    saved = await userdata_store.save_scenarios(u.get("sub") or "", data)
    return {"scenarios": saved}

@router.get("/api/memory/{scope}")
async def memory_get(scope: str, u: dict = Depends(user)) -> dict:
    """Память агента/процесса (per-АГЕНТ, ОБЩАЯ для всех — не пер-юзер, не localStorage). scope =
    сценарий/процесс. None ⇒ клиент берёт свой сид. §БД-фаза (persistence-localstorage-hole)."""
    mem = await userdata_store.get_memory(scope)
    return {"scope": scope, "memory": mem, "seeded": mem is not None}


@router.post("/api/memory/{scope}")
async def memory_save(scope: str, body: dict, u: dict = Depends(user)) -> dict:
    """Сохранить память агента/процесса в Postgres (общая для всех операторов). Тело: {memory:[...]}."""
    require_level(u, "manager")
    data = (body or {}).get("memory")
    if not isinstance(data, list):
        raise HTTPException(422, "нужен массив memory")
    saved = await userdata_store.save_memory(scope, data)
    return {"scope": scope, "memory": saved}


_РАЗРЕЗЫ = ("агент", "отдел", "модель", "пользователь")


def _строки_разреза(разрез: str, видимые: list) -> list:
    """Ledger «Расходов»: строка = кто потратил. Модель строки — самая дорогая из его прогонов,
    отдел — семья агента (в «пользователе» — семьи прогоняемых агентов). Сортировка по ₽."""
    if разрез not in _РАЗРЕЗЫ:
        return []
    счёт: dict[str, dict] = {}
    for aid, ag, it in видимые:
        c = it.get("cost") or {}
        руб = float(c.get("rub") or 0)
        ток = int(c.get("input_tokens") or 0) + int(c.get("output_tokens") or 0)
        вызовов = int(c.get("calls") or 0)
        кэш = int(c.get("cache_read_tokens") or 0)
        отдел = str(ag.get("family") or "—")
        if разрез == "агент":
            ключ = str(ag.get("name") or aid or "—")
        elif разрез == "отдел":
            ключ = отдел
        elif разрез == "пользователь":
            ключ = str(it.get("started_by") or "—")
        else:
            ключ = max((c.get("by_model") or {}).items(),
                       key=lambda kv: float(kv[1].get("rub") or 0), default=("", {}))[0] or "—"
        строка = счёт.setdefault(ключ, {"имя": ключ, "отдел": отдел, "модель": "", "прогонов": 0,
                                        "токены": 0, "руб": 0.0, "_по_модели": {},
                                        "вызовов": 0, "вход_токены": 0, "кэш_токены": 0})
        строка["прогонов"] += 1
        строка["токены"] += ток
        строка["руб"] = round(строка["руб"] + руб, 4)
        строка["вызовов"] += вызовов
        строка["вход_токены"] += int(c.get("input_tokens") or 0)
        строка["кэш_токены"] += кэш
        for м, бм in (c.get("by_model") or {}).items():
            строка["_по_модели"][м] = round(строка["_по_модели"].get(м, 0.0) + float(бм.get("rub") or 0), 4)
    for строка in счёт.values():
        по_модели = строка.pop("_по_модели")
        if по_модели:
            строка["модель"] = max(по_модели, key=по_модели.get)
        # tpc-монитор (cache health): «ток./вызов» ловит всплески, которые руками видны только
        # по выгрузке; кэш-hit rate показывает, когда промпт-кэш провайдера перестал срабатывать
        # и каждый вызов понёс полный контекст (150K+ на вызов).
        вызовов = строка["вызовов"]
        строка["ток_на_вызов"] = (round(строка["токены"] / вызовов) if вызовов else None)
        вход = строка.pop("вход_токены", 0)
        кэш = строка.pop("кэш_токены", 0)
        строка["кэш_hit_rate"] = (round(100 * кэш / вход, 1) if (вход and кэш) else None)
    return sorted(счёт.values(), key=lambda строка: -строка["руб"])


_ПОРА_ДОРОЖЕ = 2.0   # ×N роста ₽/вызов за неделю, после которого строка становится алертом


def _tpc_алерты(видимые: list) -> list:
    """«Агент стал дороже ×N за неделю»: средняя ₽/вызов этой недели против прошлой.

    Порог ×2: дешевле — оптимизация, дороже вдвое — изменение поведения агента (распухший
    промпт, сломанный кэш, новый дорогой навык), и его ловит строка на экране «Расходы»,
    а не разбор выгрузки задним числом. Прогонов в обеих неделях ≥2 и ≥1: ×N из одного
    прогона — шум, а не тренд. Дата прогона не разобралась — прогон в алерт не идёт
    (неизвестное окно честнее угаданного)."""
    теперь = _dt.datetime.now(_dt.timezone.utc)
    нед = _dt.timedelta(days=7)
    по_агентам: dict[str, dict] = {}
    for aid, ag, it in видимые:
        c = it.get("cost") or {}
        вызовов = int(c.get("calls") or 0)
        if not вызовов:
            continue
        сырьё = (it.get("created_at") or "").replace("Z", "+00:00")
        try:
            когда = _dt.datetime.fromisoformat(сырьё) if сырьё else None
        except ValueError:
            когда = None
        if когда is None:
            continue
        if когда.tzinfo is None:
            когда = когда.replace(tzinfo=_dt.timezone.utc)
        возраст = теперь - когда
        окно = 0 if возраст <= нед else (1 if возраст <= 2 * нед else None)
        if окно is None:
            continue
        имя = str(ag.get("name") or aid or "—")
        s = по_агентам.setdefault(имя, {"отдел": str(ag.get("family") or "—"),
                                        "руб": [0.0, 0.0], "вызовов": [0, 0], "прогонов": [0, 0]})
        s["руб"][окно] += float(c.get("rub") or 0)
        s["вызовов"][окно] += вызовов
        s["прогонов"][окно] += 1
    алерты = []
    for имя, s in по_агентам.items():
        if not (s["вызовов"][0] and s["вызовов"][1]) or s["прогонов"][0] < 2 or s["прогонов"][1] < 1:
            continue
        было = s["руб"][1] / s["вызовов"][1]
        стало = s["руб"][0] / s["вызовов"][0]
        рост = стало / было if было > 0 else 0.0
        if рост >= _ПОРА_ДОРОЖЕ:
            алерты.append({"агент": имя, "отдел": s["отдел"],
                           "было_₽_за_вызов": round(было, 4), "стало_₽_за_вызов": round(стало, 4),
                           "дороже_в": round(рост, 1), "прогонов": s["прогонов"]})
    return sorted(алерты, key=lambda a: -a["дороже_в"])


@router.get("/api/billing")
async def billing(дней: int = 0, разрез: str = "", u: dict = Depends(user)) -> dict:
    """Реальный биллинг (7.1, БД-фаза): расход ₽/токенов из RunMetrics.cost всех прогонов (реальные
    токены RouteAI × тариф pricing — не хардкод 1240₽/0.42₽/0.14₽) + недельная квота из admin_config.
    ABAC: не-admin видит только прогоны агентов своего отдела.

    `дней` (1/7/30) режет выборку по created_at — экран «Расходы» (v9 #6) всегда передаёт период;
    без параметра — все прогоны, как раньше (пилл «Обзора» не меняет поведения).
    `разрез` (агент|отдел|модель|пользователь) добавляет `строки` — ledger экрана «Расходы»:
    кто потратил, а не только сколько (§5.5: разрез по пользователю теперь не отдельная ручка).
    Вместе со строками выбрасываем и `пользователи` (тот же разрез всегда): блок «кто тратит»
    на экране постоянный, а не появляется только на чипе — один fetch вместо двух."""
    items = await run_store.list_runs(limit=500)
    if дней > 0:
        грань = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=дней)

        def _когда(it: dict) -> _dt.datetime | None:
            сырьё = (it.get("created_at") or "").replace("Z", "+00:00")
            try:
                return _dt.datetime.fromisoformat(сырьё) if сырьё else None
            except ValueError:
                return None

        items = [it for it in items if (в := _когда(it)) is None or в >= грань]
    total_rub = 0.0
    tin = tout = calls = tcache = 0
    by_model: dict = {}
    by_run: list = []
    _fam_cache: dict = {}
    видимые: list = []
    for it in items:
        aid = it.get("agent_id")
        if aid not in _fam_cache:
            ag = await agent_store.get(aid) if aid else None
            _fam_cache[aid] = ag or {}
        ag = _fam_cache[aid]
        if not can_see_family(u, ag.get("family")):
            continue
        видимые.append((aid, ag, it))
        c = it.get("cost") or {}
        rub = float(c.get("rub") or 0)
        total_rub += rub
        tin += int(c.get("input_tokens") or 0)
        tout += int(c.get("output_tokens") or 0)
        calls += int(c.get("calls") or 0)
        tcache += int(c.get("cache_read_tokens") or 0)
        for m, bm in (c.get("by_model") or {}).items():
            agg = by_model.setdefault(m, {"input_tokens": 0, "output_tokens": 0, "rub": 0.0,
                                          "calls": 0, "cache_read_tokens": 0})
            agg["input_tokens"] += int(bm.get("input_tokens") or 0)
            agg["output_tokens"] += int(bm.get("output_tokens") or 0)
            agg["rub"] = round(agg["rub"] + float(bm.get("rub") or 0), 4)
            agg["calls"] += int(bm.get("calls") or 0)
            agg["cache_read_tokens"] += int(bm.get("cache_read_tokens") or 0)
        if rub > 0 or c.get("calls"):
            by_run.append({"id": it["id"], "agent_name": ag.get("name") or aid,
                           "rub": round(rub, 4), "input_tokens": int(c.get("input_tokens") or 0),
                           "output_tokens": int(c.get("output_tokens") or 0),
                           "when": (it.get("created_at") or "").replace("T", " ")[:16],
                           "by": it.get("started_by")})
    cfg = await admin_store.all()
    quota = _parse_rub(cfg.get("quotaLimit"), 4000.0)
    total_rub = round(total_rub, 4)
    # Токен-квота: на self-host стоимость≈0, но токены списываем с квоты — чтобы пользователь видел
    # ОСТАТОК (сколько ещё может отработать) и это был повод для оптимизации. Лимит из
    # admin_config.tokenQuota (по умолчанию 30M — прежние 5M быстро выжигались, #3).
    tok_quota = int(_parse_rub(cfg.get("tokenQuota"), 30_000_000.0))
    tokens = tin + tout
    return {"spent_rub": total_rub, "quota_limit_rub": quota,
            "quota_pct": min(100, round(total_rub / quota * 100)) if quota else 0,
            "input_tokens": tin, "output_tokens": tout, "tokens": tokens,
            "token_quota": tok_quota, "tokens_remaining": max(0, tok_quota - tokens),
            "tokens_pct": min(100, round(tokens / tok_quota * 100)) if tok_quota else 0,
            "calls": calls, "avg_call_rub": round(total_rub / calls, 4) if calls else 0.0,
            # tpc-монитор (cache health): ток./вызов + кэш-hit rate + алерт подорожания
            "avg_call_tokens": (round(tokens / calls) if calls else 0),
            "cache_read_tokens": tcache,
            "cache_hit_rate": (round(100 * tcache / tin, 1) if (tin and tcache) else None),
            "tpc_alerts": _tpc_алерты(видимые),
            "by_model": by_model, "by_run": by_run[:12], "source": "run_metrics",
            "прогонов": len(видимые),
            "строки": _строки_разреза(разрез, видимые),
            "пользователи": _строки_разреза("пользователь", видимые) if разрез else []}


# ── Личное пространство человека ──────────────────────────────────────────────────────────────
# Зачем: навыки вроде `bft-draft` объявляют вход «из контекста» — расшифровку интервью может
# принести только человек, вставив её в чат. Личное пространство кладёт этот материал на сервер,
# и агент находит его сам. Чужое личное не видно НИКОМУ, включая администратора: область `*` даёт
# право на системы организации, а не на чужие черновики.


@router.get("/api/me/kb")
async def my_kb(u: dict = Depends(user)) -> dict:
    """Мои личные документы (без текста) и имя личной коллекции."""
    sub = _uid_of(u)
    документы = await personal_kb.documents(sub)
    return {"документы": [personal_kb.карточка_для_ui(d) for d in документы],
            "коллекция": personal_kb.collection_for(sub),
            "правило": "личное годится, чтобы сформулировать и составить; считать и сверять по нему нельзя"}


@router.post("/api/me/kb")
async def my_kb_add(body: dict, u: dict = Depends(user)) -> dict:
    """Положить документ в личное пространство: {name, text, kind?, source?}."""
    sub = _uid_of(u)
    try:
        карточка = await personal_kb.add(sub, str((body or {}).get("name") or ""),
                                         str((body or {}).get("text") or ""),
                                         kind=str((body or {}).get("kind") or "note"),
                                         source=str((body or {}).get("source") or "desktop"))
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    except Exception as ex:  # noqa: BLE001 — хранилище знаний недоступно: честный отказ, не «ок»
        raise HTTPException(502, f"личное хранилище не приняло документ: {type(ex).__name__}")
    await audit_store.record(u.get("name") or sub, "me.kb.add", карточка["id"],
                             {"символов": карточка["chars"], "вид": карточка["kind"]})
    return {"документ": personal_kb.карточка_для_ui(карточка)}


@router.post("/api/me/kb/search")
async def my_kb_search(body: dict | None = None, u: dict = Depends(user)) -> dict:
    """Поиск по моему личному пространству: {q, top_k?}. Имя документа едет вместе с куском."""
    sub = _uid_of(u)
    тело = body or {}
    куски = await personal_kb.search(sub, str(тело.get("q") or ""),
                                     top_k=max(1, min(int(тело.get("top_k") or 4), 20)))
    return {"куски": куски, "сколько": len(куски)}


@router.delete("/api/me/kb/{doc_id}")
async def my_kb_remove(doc_id: str, u: dict = Depends(user)) -> dict:
    """Убрать свой документ из личного пространства."""
    sub = _uid_of(u)
    убрано = await personal_kb.remove(sub, doc_id)
    if not убрано:
        raise HTTPException(404, "нет такого документа в вашем личном пространстве")
    await audit_store.record(u.get("name") or sub, "me.kb.remove", doc_id, {})
    return {"id": doc_id, "удалён": True}


# ── Личные списки десктопа: перенос localStorage → PG (14.12) ────────────────────────────────
# Избранное/шаблоны/проекты/булавки — организация работы человека. Один ключ — один JSON,
# ключи из whitelist prefs_store.КЛЮЧИ: десктоп шлёт запись при каждом изменении
# (fire-and-forget), читает всё на старте; сервер сильнее локальной копии, пустой сервер
# миграционно принимает локальную (клиент поднимает её сам, один раз).

@router.get("/api/me/prefs")
async def my_prefs(u: dict = Depends(user)) -> dict:
    """Мои личные списки одним ответом {prefs: {ключ: значение}}."""
    from .. import prefs_store
    return {"prefs": await prefs_store.все(_uid_of(u))}


@router.put("/api/me/prefs")
async def my_prefs_put(body: dict, u: dict = Depends(user)) -> dict:
    """Положить одну запись: {key, value}. Ключ — из whitelist, объём ≤ 256 КБ."""
    from .. import prefs_store
    b = body or {}
    key = str(b.get("key") or "")
    if key not in prefs_store.КЛЮЧИ:
        raise HTTPException(422, f"неизвестный ключ личных списков: {key[:60]}")
    value = b.get("value")
    if prefs_store.объём_значения(value) > prefs_store._МАКС_БАЙТ:
        raise HTTPException(422, "значение больше 256 КБ — личные списки не склад отзывов")
    await prefs_store.записать(_uid_of(u), key, value)
    return {"ок": True}


@router.get("/api/me/quota")
async def my_quota(u: dict = Depends(user)) -> dict:
    """Мои лимиты стоимости (FR-12, ADR-097): скоупы user/dept/global из llm_limits.
    «Потрачено» — по моим прогонам (RunMetrics.cost) за окно лимита: траты прогона
    попадают в llm_spend_log только скоупами key/pool, юзер-скоупа там нет — считаем
    честно из прогонов, как экран «Расходы» веба. Десктоп рисует личную квоту; без
    лимитов ручка отвечает «назначено: false» — клиент держит честную строку
    «квоту назначает администратор в вебе»."""
    from .. import model_pools as _mp
    sub = _uid_of(u)
    dept = str(u.get("department") or "")
    скоупы = [("user", sub)]
    if dept and dept != "*":
        скоупы.append(("dept", dept))
    скоупы.append(("global", "*"))
    лимиты: list[dict] = []
    try:
        for kind, id_ in скоупы:
            лим = await _mp.лимиты_скоупа(kind, id_)
            if not лим:
                continue
            окно = int(лим.get("window_sec") or 86400)
            ряд = {"скоуп": kind, "soft_₽": лим.get("soft_rub"), "hard_₽": лим.get("hard_rub"),
                   "окно_с": окно,
                   "потрачено_₽": (round(await _потрачено_прогонами(u, окно, разрез=kind), 2)
                                   if kind != "global" else None)}
            if kind == "global":
                ряд["пометка"] = "сумма по установке видна администратору в вебе"
            лимиты.append(ряд)
    except Exception:  # noqa: BLE001 — без PG лимитов нет: «назначено: false», не ошибка
        лимиты = []
    return {"назначено": bool(лимиты), "лимиты": лимиты,
            "мой_расход_₽": round(await _потрачено_прогонами(u, 86400, разрез="user"), 2)}


async def _потрачено_прогонами(u: dict, окно_сек: int, *, разрез: str = "user") -> float:
    """Сумма cost.rub прогонов за скользящее окно: своих (user) или видимого отдела (dept).
    Источник — те же записи прогонов, что читает /api/billing; ABAC соблюдён выборкой видимых."""
    грань = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(seconds=окно_сек)
    items = await run_store.list_runs(limit=500)
    _fam: dict = {}
    итог = 0.0
    for it in items:
        if разрез == "user":
            if str(it.get("started_by") or "") not in (str(u.get("name") or ""), str(u.get("sub") or "")):
                continue
        else:  # dept: прогоны агентов моего отдела (видимость — как в биллинге)
            aid = it.get("agent_id")
            if aid not in _fam:
                ag = await agent_store.get(aid) if aid else None
                _fam[aid] = ag or {}
            if not can_see_family(u, _fam[aid].get("family")):
                continue
        сырьё = (it.get("created_at") or "").replace("Z", "+00:00")
        try:
            когда = _dt.datetime.fromisoformat(сырьё) if сырьё else None
        except ValueError:
            когда = None
        if когда is None or когда < грань:
            continue
        итог += float((it.get("cost") or {}).get("rub") or 0)
    return итог

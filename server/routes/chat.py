# -*- coding: utf-8 -*-
"""Переписка: треды и сообщения.

Домен вынесен из монолита (п.23 исследования 08.10). Самодостаточен целиком: один стор, владение
по `sub` из токена, никаких пересечений с прогонами и картой. Карточки прогонов хранятся в `meta`
сообщения — это данные переписки, а не ссылка в чужой домен.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from .. import chat_store
from ..deps import _sub, user

from .. import clients
from ..config import settings
from ..deps import user
from .runs import _rate_check

router = APIRouter()

@router.get("/api/chat/threads")
async def chat_threads(u: dict = Depends(user)) -> dict:
    return {"threads": await chat_store.threads(_sub(u))}


@router.post("/api/chat/threads")
async def chat_thread_create(body: dict, u: dict = Depends(user)) -> dict:
    t = await chat_store.create(_sub(u), title=str((body or {}).get("title") or "Новый чат"),
                                profile=str((body or {}).get("profile") or "standard"),
                                skills=(body or {}).get("skills") or [])
    return t


@router.patch("/api/chat/threads/{thread_id}")
async def chat_thread_patch(thread_id: int, body: dict, u: dict = Depends(user)) -> dict:
    t = await chat_store.patch(_sub(u), thread_id, title=(body or {}).get("title"),
                               profile=(body or {}).get("profile"), skills=(body or {}).get("skills"),
                               favorite=(body or {}).get("favorite"))
    if not t:
        raise HTTPException(404, "нет такого чата")
    return t


@router.delete("/api/chat/threads/{thread_id}")
async def chat_thread_delete(thread_id: int, u: dict = Depends(user)) -> dict:
    if not await chat_store.delete(_sub(u), thread_id):
        raise HTTPException(404, "нет такого чата")
    return {"ok": True}


@router.get("/api/chat/threads/{thread_id}/messages")
async def chat_messages(thread_id: int, u: dict = Depends(user)) -> dict:
    if not await chat_store.owns(_sub(u), thread_id):
        raise HTTPException(404, "нет такого чата")
    return {"messages": await chat_store.messages(_sub(u), thread_id)}


@router.post("/api/chat/threads/{thread_id}/messages")
async def chat_message_add(thread_id: int, body: dict, u: dict = Depends(user)) -> dict:
    m = await chat_store.add(_sub(u), thread_id, str((body or {}).get("role") or "user"),
                             str((body or {}).get("content") or ""), (body or {}).get("meta") or {})
    if not m:
        raise HTTPException(404, "нет такого чата")
    return m


@router.patch("/api/chat/threads/{thread_id}/messages/{message_id}")
async def chat_message_patch(thread_id: int, message_id: int, body: dict, u: dict = Depends(user)) -> dict:
    m = await chat_store.patch_meta(_sub(u), thread_id, message_id, (body or {}).get("meta") or {})
    if not m:
        raise HTTPException(404, "нет такого сообщения")
    return m


# Свободный ответ в чате — это РАЗГОВОР, а не работа. Без этой рамки модель берётся отчитываться за
# систему: 04.10 в чате появились «цепочка выполнена», «отчёт собран в PDF», имя файла и путь
# «docs/…» — ничего из этого не существовало. Это худший вид отказа: не ошибка, а правдоподобный
# отчёт о несделанном, под которым стоит подпись модели и ноль рублей.
# Рамка добавляется НА СЕРВЕРЕ, а не в клиенте: правило про границы рантайма обязано действовать в
# любом канале, а не только в той версии десктопа, которую успели обновить.
CHAT_GUARD = (
    "Ты отвечаешь ТЕКСТОМ и не выполняешь действий: не запускаешь агентов, не собираешь отчёты, "
    "не создаёшь файлы, не отправляешь письма и не заводишь задачи. Никогда не утверждай, что "
    "что-то выполнено, собрано, сохранено, прикреплено или отправлено, и не выдумывай имена файлов, "
    "пути, ссылки и идентификаторы. Если просят сделать работу — дай текстом то, что можешь дать "
    "сам (разбор, план, вопросы по существу), а про запуск исполнителя скажи ОДНОЙ короткой "
    "строкой в конце: «агента можно запустить прямо из чата — карточка появится сама». НИКОГДА "
    "не выводи команду с текстом задачи внутри и не цитируй задачу человека обратно вместо "
    "ответа: человек уже написал её, переписывать её ему не нужно. Команды человеку не предлагай. "
    # 28.11.2026. Поток стал нативным: каждое сообщение чата уходит оркестратору ДО свободного
    # ответа, и карточка запуска появляется сама (или честная карточка «исполнителя нет»).
    # Прежняя строка «запустить исполнителя — команда /work» отправляла человека набирать
    # заклинание, которого больше не существует.
    "За готовым отчётом прогона отправляй к команде «/report» — она соберёт настоящий файл. "
    "О том, что уже сделано, человек узнаёт из карточек прогона, а не из твоего пересказа. "
    # 13.11.2026. Рамка выше запрещала ОТЧИТЫВАТЬСЯ за систему, но прямо разрешала «дай текстом
    # то, что можешь дать сам (разбор…)». На двух приложенных актах сверки это вышло так: модель
    # сличила суммы глазами и выдала «Вывод: расхождений в данных между актами нет. Оба документа
    # согласованы» — абзацем, неотличимым от результата расчёта. Для бухгалтера это и ЕСТЬ
    # результат: он не знает, что числа никто не проверял правилами и что провенанса за ними нет.
    # Отказ человек замечает, а такой ответ — нет, и цена ошибки здесь — пересдача отчётности.
    "ОСОБО про приложенные документы и числа: не сверяй, не сопоставляй и не считай по ним. "
    "Не выноси вердикт «совпадает», «расхождений нет», «суммы сходятся» и подобный — ни по "
    "документам, ни по выгрузкам, ни по таблицам. Такой ответ человек не отличит от результата "
    "расчёта, а он им не является: за ним нет ни правил, ни проверки источников, ни документа. "
    "Вместо вердикта назови, ЧТО видишь (какие документы, за какой период, какие стороны) и "
    "скажи, что сверку делает агент. Считать по данным — его работа, не твоя. "
    # Qwen на длинной системной рамке иногда вставляет иероглифы в середину русской фразы —
    # проверено живым ответом. Язык объявляем явно, это дешевле, чем чистить вывод.
    "Отвечай по-русски."
)


@router.post("/api/chat")
async def chat_freeform(body: dict, u: dict = Depends(user)) -> dict:
    """Свободный LLM-ответ под JWT пользователя — единый рантайм-канал для desktop-чата,
    цепочек графа и распознавания (тот же self-host каскад, что и у агентов). Отвязка от
    курсового шлюза: desktop больше НЕ ходит в MCP/portal курса. Rate-limit по пользователю."""
    prompt = str((body or {}).get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(422, "нужен prompt")
    actor = u.get("name") or u.get("sub") or "dev"
    if not _rate_check(actor):
        raise HTTPException(429, "слишком часто — попробуйте чуть позже")
    system = str((body or {}).get("system") or "").strip()
    context = str((body or {}).get("context") or "").strip()
    profile = str((body or {}).get("profile") or "standard").strip() or "standard"
    max_tokens = min(int((body or {}).get("max_tokens") or 1200), 4096)
    messages: list[dict] = [{"role": "system", "content": CHAT_GUARD}]
    if system:
        messages.append({"role": "system", "content": system})
    user_content = (f"Контекст:\n{context}\n\n" if context else "") + prompt
    messages.append({"role": "user", "content": user_content})
    # R-04: чат уважает модельную политику роли (глобал ∩ роль ∩ отдел). Пересечение пусто
    # и политика задана — 403 ДО вызова; выбор юзера вне allowlist просто не срабатывает
    # (каскад сужается, fallback внутри разрешённого).
    from .. import llm_policy as _lp
    allow = await _lp.разрешённые(u=u)
    if allow is not None and not set(clients.каскад_профиля(profile)) & set(allow):
        raise HTTPException(403, f"модели чата вне политики вашей роли — разрешены: {', '.join(allow[:6])}")
    try:
        resp = await clients.chat(messages=messages, profile=profile, allow=allow, max_tokens=max_tokens)
    except clients.LLMPolicyError as ex:
        raise HTTPException(403, str(ex))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(502, f"LLM недоступен: {ex}")
    # учёт расхода чата (15.12, статистика дней в ЛК): что прислал провайдер — то и записано
    try:
        _ti, _to = int(resp.get("input_tokens") or 0), int(resp.get("output_tokens") or 0)
        if _ti or _to:
            from .. import pricing as _pr, usage_store as _us
            await _us.record(_sub(u), "chat", resp.get("model") or "", _ti, _to,
                             _pr.cost_rub(str(resp.get("model") or ""), _ti, _to))
    except Exception:  # noqa: BLE001 — учёт не роняет ответ
        pass
    return {"text": resp.get("text") or "", "model": resp.get("model"),
            "input_tokens": resp.get("input_tokens"), "output_tokens": resp.get("output_tokens")}


@router.post("/api/chat/stream")
async def chat_freeform_stream(body: dict, u: dict = Depends(user)):
    """Стриминг свободного ответа (SSE): токены-дельты по мере генерации — настоящий стрим для
    desktop-чата (не псевдо-нарезка на сайдкаре). Формат строк: `data: {"delta": "..."}` и финал
    `data: {"done": true, "model": ...}`. Тот же self-host каскад, что и /api/chat.
    Тело может нести `skills` (тела навыков → system) и `tools` (id чипов человека): тогда до
    стрима идут `data: {"tool_start": {...}}` / `data: {"tool_done": {...}}` (server/chat_tools.py)."""
    import json as _json
    from fastapi.responses import StreamingResponse
    prompt = str((body or {}).get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(422, "нужен prompt")
    actor = u.get("name") or u.get("sub") or "dev"
    if not _rate_check(actor):
        raise HTTPException(429, "слишком часто — попробуйте чуть позже")
    system = str((body or {}).get("system") or "").strip()
    context = str((body or {}).get("context") or "").strip()
    profile = str((body or {}).get("profile") or "standard").strip() or "standard"
    # Чипы композера (слово владельца 19.12): навыки — телом в system (чат отвечает по методике
    # навыка, а не по статической подсказке), инструменты — циклом вызовов до стрима ответа
    # (server/chat_tools.py: решения модели коротким JSON-шагом, исполнение через run_tool).
    from .. import chat_tools
    навыки = [str(s).strip() for s in ((body or {}).get("skills") or []) if str(s).strip()]
    # Слово вызова навыка («grill me», «прожарь меня» — frontmatter chat_triggers): методика
    # подключается сама, первым в составе — иначе вопрос без чипа уходил в общий ответ модели (20.12).
    try:
        навыки = [s for s in await chat_tools.навыки_по_слову(u, prompt) if s not in навыки] + навыки
    except Exception:  # noqa: BLE001 — каталог недоступен: чат отвечает без методики
        pass
    выбор = body.get("tools") or []
    авто = body.get("auto_tools") is True and not выбор
    вопрос = str(body.get("auto_question") or prompt).strip() if авто else ""
    try:
        тулы = chat_tools.авто_каталог(u, навыки) if авто else await chat_tools.разрешить(u, выбор, навыки)
    except Exception:  # noqa: BLE001 — каталог недоступен: чат отвечает без инструментов
        тулы = []
    required = []
    if навыки:
        try:
            тела = await chat_tools.тела_навыков(u, навыки, required=required)
        except Exception:  # noqa: BLE001
            тела = ""
        if тела:
            system = (system + "\n\n" + тела) if system else тела
    # присылал 1500 «по умолчанию», и длинный ответ обрывался на полуслове без признака обрыва.
    # «Усиленный» (deep: true, тогл в композере чата) поднимает лимит ответа и рассуждения втрое:
    # встроенный потолок душит разбор длинной задачи, и человек платит за это пересказом по частям.
    deep = bool((body or {}).get("deep"))
    max_tokens = settings.chat_max_tokens * (3 if deep else 1)
    messages: list[dict] = [{"role": "system", "content": CHAT_GUARD}]
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": (f"Контекст:\n{context}\n\n" if context else "") + prompt})
    # R-04: стрим уважает ту же политику роли, что /api/chat — проверка ДО первого токена,
    # иначе SSE уже отдал бы 200 и отказ пришёл бы в середину ответа.
    from .. import llm_policy as _lp
    allow = await _lp.разрешённые(u=u)
    if allow is not None and not set(clients.каскад_профиля(profile)) & set(allow):
        raise HTTPException(403, f"модели чата вне политики вашей роли — разрешены: {', '.join(allow[:6])}")

    async def gen():
        журнал: list[dict] = []
        try:
            if тулы:   # события tool_start/tool_done — до первого токена ответа; релеи отдают их как есть
                async for событие in chat_tools.шаги(u=u, profile=profile, allow=allow, messages=messages,
                                                     тулы=тулы, журнал=журнал, required=required, авто_вопрос=вопрос):
                    yield "data: " + _json.dumps(событие, ensure_ascii=False) + "\n\n"
            missing = chat_tools.skill_tools.missing_tools(required, журнал)
            if missing:
                reason = 'Исследование не выполнено. Нет данных: ' + ', '.join(missing)
                yield 'data: ' + _json.dumps({'delta': reason}, ensure_ascii=False) + '\n\n'
                yield 'data: {"done":true,"finish_reason":"missing_tools"}\n\n'
                return
            async for ev in clients.chat_stream(messages=messages, profile=profile, allow=allow,
                                                max_tokens=max_tokens):
                if ev.get("done") and (ev.get("input_tokens") or ev.get("output_tokens")):
                    # учёт расхода стрима (15.12): usage приходит в последнем чанке провайдера
                    try:
                        from .. import pricing as _pr, usage_store as _us
                        await _us.record(_sub(u), "chat", str(ev.get("model") or ""),
                                         int(ev.get("input_tokens") or 0), int(ev.get("output_tokens") or 0),
                                         _pr.cost_rub(str(ev.get("model") or ""),
                                                      int(ev.get("input_tokens") or 0),
                                                      int(ev.get("output_tokens") or 0)))
                    except Exception:  # noqa: BLE001 — учёт не роняет стрим
                        pass
                yield "data: " + _json.dumps(ev, ensure_ascii=False) + "\n\n"
        except Exception as ex:  # noqa: BLE001
            yield "data: " + _json.dumps({"error": f"LLM: {ex}"}, ensure_ascii=False) + "\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

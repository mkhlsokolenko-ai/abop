"""Фасад ручек чата с перекладкой контракта для веб-версии десктопа.

В приложении эти ручки вёл сайдкар из своего местного стора (заметки, догон, вложения) и
очереди прогонов; в вебе их роль выполняют серверный стор `/api/chat/*` и очередь `/api/runs/jobs`.
Контракт — конверт сайдкара `{ok, …}`; там, где он отвечал 200 с `{ok:false, error}`, веб отвечает
так же (UI читает `ok`, а не статус). Стрим чата и вход — в desktop_compat (ядро).
"""
from __future__ import annotations

import urllib.parse

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from .. import chat_attachments_store as _вложения
from .. import desktop_state_store as _состояние
from ..deps import _sub, user
from .desktop_cabinet import _РОЛИ_ПО_УМОЛЧАНИЮ, РОЛИ_АГЕНТОВ
from .desktop_compat import (НАВЫКИ, _вырезать_команду, _деталь, _json, _json_ответ, _промпт, результат_прогона,
                             _система, _тело_как_json, _отказ_200)

router = APIRouter()

# Ожидающие прогоны чата: job_id → {thread_id, agent_id, created_at}. В приложении эту таблицу вёл
# сайдкар в своём SQLite (pending_runs) — по ней догон дописывает карточку, чей опрос оборвался.
# Веб держит её в desktop_state_store (PG; без базы — память процесса): перезапуск сервера ждущих
# не теряет.


async def _тред(запрос: Request, tid: int) -> dict | None:
    """Шапка треда тем же Bearer: чужого треда для платформы не существует — None."""
    код, данные = await _json("GET", "/api/chat/threads", запрос, параметры={})
    if код >= 400:
        raise HTTPException(код, _деталь(код, данные))
    return next((т for т in ((данные or {}).get("threads") or []) if str(т.get("id")) == str(tid)), None)


async def _сообщения(запрос: Request, tid: int) -> list[dict]:
    """Переписка треда; нет или чужой тред — 404 словом платформы, её же статусом."""
    код, данные = await _json("GET", f"/api/chat/threads/{tid}/messages", запрос, параметры={})
    if код >= 400:
        raise HTTPException(код, _деталь(код, данные))
    return list(данные.get("messages") or []) if isinstance(данные, dict) else []


async def _записать(запрос: Request, tid: int, роль: str, текст: str, мета: dict | None = None) -> dict:
    код, данные = await _json("POST", f"/api/chat/threads/{tid}/messages", запрос, параметры={}, тело=_тело_как_json(
        {"role": роль, "content": текст, "meta": мета or {}}))
    if код >= 400:
        raise HTTPException(код, _деталь(код, данные))
    return данные if isinstance(данные, dict) else {}


async def _задание(запрос: Request, job_id: str) -> tuple[int, dict]:
    """Статус задания очереди платформы: автор видит своё, admin/support — любое (404/403 — её же)."""
    код, данные = await _json("GET", f"/api/runs/jobs/{urllib.parse.quote(job_id)}", запрос, параметры={})
    return код, данные if isinstance(данные, dict) else {}


def _сводка_прогона(agent_id: str, run: dict) -> dict:
    """Компактная сводка прогона для карточки в чате — копия `_run_summary` сайдкара (chat/module.py)."""
    run = run.get("run", run) if isinstance(run, dict) else run
    findings = [ (b.get("text") or "") for b in (run.get("board") or []) if b.get("kind") == "finding" ]
    # hitl_id обязателен: подтверждение в чате идёт строго по заявке (D-C3), а не «всё pending агента»
    delivery = [ {"channel": d.get("channel"), "to": d.get("to"), "mode": d.get("mode"),
                  "hitl_id": d.get("hitl_id"), "title": d.get("title"), "subject": d.get("subject"),
                  "result": (d.get("result") or "")[:200]}
                 for d in (run.get("delivery") or []) ]
    шаги = [{"skill": so.get("skill"), "sources": so.get("sources") or {},
             "mode": so.get("sources_mode") or ""}
            for so in (run.get("skill_outputs") or []) if so.get("skill")]
    стоимость = (run.get("run_metrics") or {}).get("cost") or {}
    return {
        "steps_sources": шаги,
        "agent_id": agent_id,
        "agent_name": (run.get("agent") or {}).get("name") if isinstance(run.get("agent"), dict) else run.get("agent_name"),
        "run_id": run.get("run_id") or run.get("id") or (run.get("saved") or {}).get("id"),
        "oddc_review": bool(run.get("oddc_questions")),
        "trace_id": run.get("trace_id"),
        "cached": run.get("cached"),
        "summary": [str(x)[:400] for x in (run.get("summary_lines") or [])][:4],
        "findings": findings[:8],
        "findings_total": (run.get("findings_summary") or {}).get("total") or len(findings),
        "investigations_total": (run.get("investigations_summary") or {}).get("total"),
        "delivery": delivery,
        "verdict": run.get("verdict") if isinstance(run.get("verdict"), dict) else None,
        "tokens": int(стоимость.get("input_tokens") or 0) + int(стоимость.get("output_tokens") or 0),
        "model": (sorted((стоимость.get("by_model") or {}).items(),
                         key=lambda kv: -(kv[1].get("calls") or 0))[0][0]
                  if (стоимость.get("by_model") or {}) else None),
        "cost_rub": стоимость.get("rub"),
        "итог": run.get("итог") if isinstance(run.get("итог"), dict) else None,
        "budget_stopped": [str(x) for x in (((run.get("run_metrics") or {}).get("budget") or {}).get("stopped_skills") or [])],
        "arbitration": (lambda a: {"total": a.get("total"), "by_rule": a.get("by_rule"),
                                   "needs_human": a.get("needs_human"), "open": a.get("open") or [],
                                   "note": a.get("note")} if a and a.get("total") else None)(
            (run.get("run_metrics") or {}).get("arbitration") or {}),
    }


async def _карточку_в_тред(запрос: Request, tid: int, агент: str, сводка: dict) -> bool:
    """Карточка — служебное сообщение ассистента с meta.run_agent (`_persist_run` сайдкара).
    Тред тем временем удалили — карточку писать некуда, ждущего снимаем и молчим."""
    try:
        await _записать(запрос, tid, "assistant", f"[агент {агент}] находок: {сводка['findings_total']}",
                        {"run_agent": сводка})
    except HTTPException:
        return False
    return True


@router.post("/api/modules/chat/threads/{thread_id}/note")
async def заметка_веб(thread_id: int, тело: dict, запрос: Request) -> Response:
    """Служебное сообщение ассистента (карточка цепочки/решения/уведомление) — в историю треда.
    Нет треда — `{ok:false, error:"no_thread"}` с 200, как у сайдкара: панель читает `ok`."""
    try:
        м = await _записать(запрос, thread_id, "assistant", str((тело or {}).get("content") or ""),
                            (тело or {}).get("meta") or {})
    except HTTPException as e:
        return _json_ответ({"ok": False, "error": "no_thread"}) if e.status_code == 404 else _отказ_200(e.status_code, {"detail": e.detail})
    return _json_ответ({"ok": True, "id": м.get("id")})


@router.patch("/api/modules/chat/threads/{thread_id}/messages/{message_id}/meta")
async def мета_сообщения_веб(thread_id: int, message_id: int, тело: dict, запрос: Request) -> Response:
    """Дописать поля в meta сообщения (решение по заявке, номер заведённой задачи), чтобы решение
    пережило переоткрытие чата. Слияние — в сторе платформы, то же, что store.set_meta сайдкара:
    `run_agent` дополняется, остальные поля заменяются. Нет сообщения — 404 его словом."""
    код, данные = await _json("PATCH", f"/api/chat/threads/{thread_id}/messages/{message_id}", запрос,
                              тело=_тело_как_json({"meta": (тело or {}).get("meta") or {}}), параметры={})
    if код >= 400:
        raise HTTPException(код, _деталь(код, данные))     # как сайдкар: статус и слово платформы, без конверта
    return _json_ответ({"ok": True, "meta": данные.get("meta") or {}})


@router.post("/api/modules/chat/threads/{thread_id}/autotitle")
async def автоимя_веб(thread_id: int, запрос: Request) -> Response:
    """Название темы по первым двум репликам пользователя: короткий вызов модели и переименование
    треда (промпт и ужимка — как у сайдкара). Пусто — `{ok:false, error:"empty"}`."""
    реплики = [str(м.get("content") or "") for м in await _сообщения(запрос, thread_id) if м.get("role") == "user"][:2]
    if not реплики:
        return _json_ответ({"ok": False, "error": "empty"})
    код, ответ = await _json("POST", "/api/chat", запрос, параметры={}, тело=_тело_как_json({
        "prompt": "Придумай короткое название темы чата (3-5 слов, без кавычек и точки) по началу диалога:\n"
                  + "\n".join(реплики)[:800],
        "system": "Верни ТОЛЬКО название, без пояснений.", "max_tokens": 30}))
    if код >= 400:
        return _json_ответ({"ok": False, "error": "abop"})
    строки = (str(ответ.get("text") or "")).strip().splitlines() or [""]
    название = строки[0].strip().strip('"«»').strip()[:60] or "Новый чат"
    await _json("PATCH", f"/api/chat/threads/{thread_id}", запрос, тело=_тело_как_json({"title": название}), параметры={})
    return _json_ответ({"ok": True, "title": название})


КОНТЕКСТ_МАКС = 100000     # потолок контекста прогона (`/api/runs`: user_context[:100000]); было 20000 (слово владельца 22.12)


# ── вложения: скрепка композера → текст файла в контексте разговора (стор — chat_attachments_store) ──

@router.post("/api/modules/chat/threads/{thread_id}/attach-file")
async def вложение_файла_веб(thread_id: int, тело: dict, запрос: Request, u: dict = Depends(user)) -> Response:
    """Прикрепить файл (pdf/docx/xlsx/txt…): текст извлекается и кладётся в контекст разговора —
    конверт сайдкара `{ok, id, name, chars}` (`indexed` = 0: векторизации нет и не обещается).
    Нет треда, не извлёкся, скан без текстового слоя — `{ok:false, error}` с 200: композер читает `ok`."""
    if await _тред(запрос, thread_id) is None:
        return _json_ответ({"ok": False, "error": "no_thread"})
    имя = str((тело or {}).get("name") or "документ").strip()[:255] or "документ"
    карточка, почему = await _вложения.положить_файл(_sub(u), thread_id, имя, (тело or {}).get("data_b64"))
    if карточка is None:
        return _json_ответ({"ok": False, "error": почему})
    return _json_ответ({"ok": True, **карточка, "indexed": 0, "raw_cached": False})


@router.post("/api/attachments")
async def вложение_платформы(тело: dict, u: dict = Depends(user)) -> Response:
    """Загрузка файла-вложения без привязки к треду платформы (десктоп хранит треды локально):
    оригинал доступен прогону по id в `attachments`; тред-специфичные ручки остаются выше."""
    имя = str((тело or {}).get("name") or "документ").strip()[:255] or "документ"
    карточка, почему = await _вложения.положить_файл(_sub(u), 0, имя, (тело or {}).get("data_b64"))
    if карточка is None:
        return _json_ответ({"ok": False, "error": почему})
    return _json_ответ({"ok": True, **карточка, "indexed": 0, "raw_cached": False})


@router.post("/api/modules/chat/threads/{thread_id}/attach")
async def вложение_текста_веб(thread_id: int, тело: dict, запрос: Request, u: dict = Depends(user)) -> Response:
    """Прикрепить документ уже текстом (`documents` склеиваются) — тот же конверт, что у файла."""
    if await _тред(запрос, thread_id) is None:
        return _json_ответ({"ok": False, "error": "no_thread"})
    документы = [str(д) for д in ((тело or {}).get("documents") or []) if str(д or "").strip()]
    if not документы:
        return _json_ответ({"ok": False, "error": "пустой документ"})
    имя = str((тело or {}).get("name") or "документ").strip()[:255] or "документ"
    карточка = await _вложения.положить(_sub(u), thread_id, имя, "\n\n".join(документы))
    return _json_ответ({"ok": True, **карточка, "indexed": 0})


@router.get("/api/modules/chat/threads/{thread_id}/files")
async def вложения_веб(thread_id: int, запрос: Request, u: dict = Depends(user)) -> Response:
    """Вложения треда — что сейчас в контексте разговора; список как у сайдкара, без конверта.
    `chunks` всегда 0: поле осталось от замысла RAG и сохранено, чтобы не ломать формат клиенту."""
    if await _тред(запрос, thread_id) is None:
        raise HTTPException(404, "нет такого чата")
    return _json_ответ(await _вложения.список(_sub(u), thread_id))


@router.delete("/api/modules/chat/threads/{thread_id}/files/{att_id}")
async def вложение_убрать_веб(thread_id: int, att_id: int, запрос: Request, u: dict = Depends(user)) -> Response:
    """Убрать вложение из контекста разговора — `{ok:true}`, как у сайдкара; чужой тред — no_thread."""
    if await _тред(запрос, thread_id) is None:
        return _json_ответ({"ok": False, "error": "no_thread"})
    await _вложения.убрать(_sub(u), thread_id, att_id)
    return _json_ответ({"ok": True})


@router.post("/api/modules/chat/oddc-review")
async def oddc_review(тело: dict, запрос: Request, u: dict = Depends(user)) -> Response:
    код, данные = await _json("POST", "/api/runs/oddc-review", запрос,
                              тело=_тело_как_json(тело), параметры={})
    return _отказ_200(код, данные) if код >= 400 else _json_ответ(данные)


@router.post("/api/modules/chat/threads/{thread_id}/run-agent")
async def прогон_из_чата_веб(thread_id: int, тело: dict, запрос: Request, u: dict = Depends(user)) -> Response:
    """Запуск агента из чата — через очередь платформы (202 + job_id; UI поллит run-job). Контекст —
    результат передаваемого прогона (`handover_run_id`), вложения нити и подсказка из треда или
    последний текст пользователя, ≤ 20 000 знаков, как режет сайдкар.
    Прогон, готовый сразу (201 без очереди), — карточка в тред и `{ok, done:true, run}`."""
    тело = тело or {}
    агент = str(тело.get("agent_id") or "").strip()
    if not агент:
        return _json_ответ({"ok": False, "error": "нужен agent_id"})
    контекст = str(тело.get("context") or "").strip()
    if not контекст:
        контекст = next((str(м.get("content") or "") for м in reversed(await _сообщения(запрос, thread_id))
                         if м.get("role") == "user"), "")
    # «Передать агенту» (карточка → «Ещё»): результат первого прогона — впереди поручения. Без этого
    # второй агент получал только «Проверь результат №…» и работал вслепую (жалоба владельца 20.12).
    передача = str(тело.get("handover_run_id") or "").strip()
    шапка = ""
    if передача:
        try:
            шапка = await результат_прогона(запрос, передача)
        except Exception:  # noqa: BLE001 — прогон недоступен: поручение уходит без него, словами
            шапка = f"=== РЕЗУЛЬТАТ ПРОГОНА №{передача} === недоступен\n\n"
    # вложения нити — как в приложении (`_run_context`); бюджет — остаток от потолка платформы после
    # результата и поручения: иначе она режет с конца, и выпадает сам вопрос
    бюджет = КОНТЕКСТ_МАКС - len(шапка) - len(контекст) - 200
    try:
        вложения = await _вложения.контекст(_sub(u), thread_id, бюджет) if бюджет > 0 else ""
    except Exception:  # noqa: BLE001 — стор недоступен: прогон уходит без вложений
        вложения = ""
    контекст = (шапка + вложения + контекст).strip()
    тело_платформы: dict = {"agent_id": агент, "async": True}
    if контекст:
        тело_платформы["context"] = контекст[:КОНТЕКСТ_МАКС]
    # Внешние данные из чата: оригиналы вложений нити едут в прогон ссылками (id) — платформа сама
    # достанет сохранённые файлы по владельцу и загрузит их рецептами, объявившими `вложения`.
    try:
        файлы_нити = await _вложения.файлы(_sub(u), thread_id=thread_id)
    except Exception:  # noqa: BLE001 — стор недоступен: прогон уходит как раньше
        файлы_нити = []
    if файлы_нити:
        тело_платформы["attachments"] = [a["id"] for a in файлы_нити]
    if тело.get("column_quiz") and (файлы_нити or тело.get("column_choices")):
        тело_платформы.update(column_quiz=True, column_choices=тело.get("column_choices", {}))
    for ключ in ("no_cache", "deliver"):
        if тело.get(ключ):
            тело_платформы[ключ] = тело[ключ]
    # предмет работы — ГРАНИЦА РАСЧЁТА структурой {слот: id}; пустой слот = отсутствующий
    предмет = {str(к): str(з) for к, з in (тело.get("scope") or {}).items() if str(з or "").strip()}
    if предмет:
        тело_платформы["scope"] = предмет
    код, данные = await _json("POST", "/api/runs", запрос, параметры={"async": "1"}, тело=_тело_как_json(тело_платформы))
    if код >= 400:
        return _отказ_200(код, данные)
    if данные.get("column_question"):
        return _json_ответ(данные)
    if данные.get("run_id") and not данные.get("job_id"):
        сводка = _сводка_прогона(агент, данные)
        await _карточку_в_тред(запрос, thread_id, агент, сводка)
        return _json_ответ({"ok": True, "done": True, "run": сводка})
    if данные.get("job_id"):
        await _состояние.ждущего_запомнить(str(данные["job_id"]), thread_id, агент)
    return _json_ответ({"ok": True, "done": False, "job_id": данные.get("job_id"), "status": данные.get("status"),
                        "position": данные.get("position"), "deduped": bool(данные.get("deduped"))})


@router.get("/api/modules/chat/threads/{thread_id}/run-job/{job_id}")
async def статус_задания_веб(thread_id: int, job_id: str, запрос: Request, agent_id: str = "") -> Response:
    """Один шаг поллинга: done → карточка пишется в тред и возвращается run; failed/cancelled →
    `{ok:false, done:true}`. Секундного кэша сайдкара здесь нет: статус — внутренний ход без сети,
    а кэш по job_id выдавал бы одному человеку статус задания, которое опрашивает другой."""
    код, задание = await _задание(запрос, job_id)
    if код >= 400:
        return _отказ_200(код, задание)
    статус = str(задание.get("status") or "")
    if статус == "done" and задание.get("run"):
        агент = agent_id or str(((await _состояние.ждущего_взять(job_id)) or {}).get("agent_id")
                               or задание.get("agent_id") or "")
        сводка = _сводка_прогона(агент, задание["run"])
        await _карточку_в_тред(запрос, thread_id, агент, сводка)
        await _состояние.ждущего_снять(job_id)
        return _json_ответ({"ok": True, "done": True, "run": сводка})
    if статус in ("failed", "cancelled"):
        await _состояние.ждущего_снять(job_id)
        return _json_ответ({"ok": False, "done": True, "status": статус,
                            "error": задание.get("error") or ("прогон отменён" if статус == "cancelled" else "прогон не выполнен"),
                            "объяснение": задание.get("объяснение") or ""})
    return _json_ответ({"ok": True, "done": False, "status": статус, "position": задание.get("position") or 0,
                        "progress": задание.get("progress"), "объяснение": задание.get("объяснение") or ""})


@router.get("/api/modules/chat/threads/{thread_id}/catchup")
async def догон_веб(thread_id: int, запрос: Request) -> Response:
    """Догнать прогоны, чей опрос оборвался: дописать готовые карточки, сообщить о ещё идущих.
    Вызывается при открытии чата — без этого результат пропадал вместе с закрытой вкладкой."""
    добавлено, идущие = 0, []
    for жду in await _состояние.ждущие_треда(thread_id):
        job_id = жду["job_id"]
        код, задание = await _задание(запрос, job_id)
        if код >= 400:
            if код in (403, 404):      # задания больше нет (или оно чужое) — из очереди догона долой
                await _состояние.ждущего_снять(job_id)
            continue                   # сервер недоступен — задание останется в очереди догона
        статус = str(задание.get("status") or "")
        if статус == "done" and задание.get("run"):
            if await _карточку_в_тред(запрос, thread_id, жду["agent_id"], _сводка_прогона(жду["agent_id"], задание["run"])):
                добавлено += 1
            await _состояние.ждущего_снять(job_id)
        elif статус in ("failed", "cancelled"):
            await _состояние.ждущего_снять(job_id)
        else:
            идущие.append({"job_id": job_id, "agent_id": жду["agent_id"], "status": статус})
    return _json_ответ({"ok": True, "added": добавлено, "running": идущие})


@router.post("/api/modules/chat/threads/{thread_id}/run-job/{job_id}/cancel")
async def работу_агента_отменить_веб(thread_id: int, job_id: str, запрос: Request) -> Response:
    код, данные = await _json("POST", f"/api/runs/jobs/{urllib.parse.quote(job_id)}/cancel", запрос,
                              тело=b"{}", параметры={})
    if код >= 400:
        return _отказ_200(код, данные)
    return _json_ответ({"ok": True, **(данные if isinstance(данные, dict) and данные else {"результат": данные})})


@router.post("/api/modules/chat/threads/{thread_id}/send")
async def отправка_веб(thread_id: int, тело: dict, запрос: Request, u: dict = Depends(user)) -> Response:
    """Отправка без стрима: вопрос — в стор, ответ модели (`/api/chat`: рамка CHAT_GUARD, политика
    моделей и лимиты — платформенные) — в стор с meta. Сборка промпта — та же, что в стриме ядра
    (`_промпт`, `_система`): вложения нити и результат передаваемого прогона — в промпте; личная
    база в вебе в промпт не подмешивается."""
    тело = тело or {}
    вопрос = str(тело.get("prompt") or "")
    тред = await _тред(запрос, thread_id)
    if тред is None:
        return _json_ответ({"ok": False, "error": "no_thread"})
    await _записать(запрос, thread_id, "user", вопрос)
    контекст = str(тело.get("context") or "")
    передача = str(тело.get("handover_run_id") or "").strip()
    if передача:       # «Передать агенту» без агента: результат первого прогона — в контекст поручения
        try:
            контекст = (await результат_прогона(запрос, передача)) + контекст
        except Exception:  # noqa: BLE001
            pass
    try:
        вложения = await _вложения.контекст(_sub(u), thread_id)
    except Exception:  # noqa: BLE001
        вложения = ""
    код, ответ = await _json("POST", "/api/chat", запрос, параметры={}, тело=_тело_как_json({
        "prompt": _промпт(await _сообщения(запрос, thread_id), вопрос, контекст, вложения),
        "system": _система(list(тред.get("skills") or []), str(тело.get("persona") or "")),
        "profile": str(тред.get("profile") or "standard"), "max_tokens": 1500}))
    if код >= 400:
        return _отказ_200(код, ответ)
    текст, вид = _вырезать_команду(str(ответ.get("text") or ""))
    мета = {"model": ответ.get("model"), "input_tokens": ответ.get("input_tokens"),
            "output_tokens": ответ.get("output_tokens")}
    if вид:
        мета["work_hint"] = {"task": вопрос[:2000], "kind": вид}
    сохранено = await _записать(запрос, thread_id, "assistant", текст, мета)
    return _json_ответ({"ok": True, "id": сохранено.get("id"), "content": текст, "meta": мета})


def _система_каталога(а: dict) -> str:
    """System-промпт агента из каталога (методика в полях) — копия `_catalog_system` сайдкара."""
    части = [f"Ты — {а.get('name') or 'агент'}."]
    if а.get("description"):
        части.append(str(а["description"]))
    for поле, шапка in (("steps", "Методика (шаги):\n"), ("dod", "Definition of Done:\n"),
                        ("antipatterns", "Избегай (анти-паттерны):\n")):
        if а.get(поле):
            части.append(шапка + str(а[поле]))
    подсказки = [f"[{s}] {НАВЫКИ[s]}" for s in str(а.get("skills") or "").split(",") if s in НАВЫКИ]
    if подсказки:
        части.append("Методики-скиллы:\n" + "\n".join(подсказки))
    return "\n\n".join(части)


@router.post("/api/modules/chat/threads/{thread_id}/agents")
async def цепочка_ролей_веб(thread_id: int, тело: dict, запрос: Request) -> Response:
    """Мультиагенты в тред: агенты каталога (`agent_ids`) или быстрые роли (`roles`) — цепочкой,
    наработки предыдущих ролей — в промпт следующей; итог — одно сообщение с meta.agents."""
    тело = тело or {}
    задача = str(тело.get("task") or "")
    if await _тред(запрос, thread_id) is None:
        return _json_ответ({"ok": False, "error": "no_thread"})
    спецификации: list[tuple[str, str]] = []
    for ид in [str(а) for а in (тело.get("agent_ids") or []) if str(а).strip()]:
        код, агент = await _json("GET", f"/api/agents/{urllib.parse.quote(ид)}", запрос, параметры={})
        if код < 400 and isinstance(агент, dict):
            спецификации.append((str(агент.get("name") or ид), _система_каталога(агент)))
    if not спецификации:
        роли = [р for р in (тело.get("roles") or _РОЛИ_ПО_УМОЛЧАНИЮ) if р in РОЛИ_АГЕНТОВ] or list(_РОЛИ_ПО_УМОЛЧАНИЮ)
        спецификации = [(РОЛИ_АГЕНТОВ[р][0], f"Ты — {РОЛИ_АГЕНТОВ[р][0]}. {РОЛИ_АГЕНТОВ[р][1]}") for р in роли]
    имена = ", ".join(имя for имя, _ in спецификации)
    await _записать(запрос, thread_id, "user", f"[агенты: {имена}] {задача}")
    ответы, наработки = [], ""
    for имя, система in спецификации:
        код, р = await _json("POST", "/api/chat", запрос, параметры={}, тело=_тело_как_json({
            "prompt": f"Задача: {задача}\n\n" + ("Наработки предыдущих ролей:\n" + наработки if наработки else ""),
            "system": система, "max_tokens": 1200}))
        if код >= 400:
            return _отказ_200(код, р)
        т = str(р.get("text") or "")
        ответы.append(f"### {имя}\n{т}")
        наработки += f"\n[{имя}]: {т}\n"
    итог = "\n\n".join(ответы)
    сохранено = await _записать(запрос, thread_id, "assistant", итог, {"agents": имена})
    return _json_ответ({"ok": True, "id": сохранено.get("id"), "content": итог})

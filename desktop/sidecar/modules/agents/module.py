"""Модуль «Агенты» — ТОНКИЙ ПРОКСИ к ABOP (единый источник истины).

Раньше desktop держал свои агенты в локальной SQLite и гонял их как промпт-цепочки через MCP.
Теперь каталог/навыки/запуск/HITL берутся из ABOP Web API под JWT пользователя — RBAC/ABAC,
governance-конверт, HITL, кэш и наблюдаемость работают на сервере ABOP. См.
docs/ADR_DESKTOP_ABOP_SMYCHKA.md (Фаза 1). Локальные роуты — те же префиксы, чтобы UI не менять.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ... import abop_client as abop

MANIFEST = {"id": "agents", "title": "Агенты", "icon": "agents", "ui": "agents", "order": 20}
router = APIRouter()


def _err(e: "abop.AbopError") -> JSONResponse:
    """Ошибку ABOP отдаём наверх честно (не глушим): статус + деталь для UI."""
    return JSONResponse({"ok": False, "error": e.detail, "status": e.status},
                        status_code=e.status if 400 <= e.status < 600 else 502)


class RunIn(BaseModel):
    agent_id: str = ""
    scenario: str = ""
    context: str = ""       # выделенный текст/файл из host-системы (хоткей/Office)
    no_cache: bool = False


class HitlIn(BaseModel):
    decision: str = "approve"
    reason: str = ""


class TriggerIn(BaseModel):
    agent_id: str
    cron: str                    # 'HH:MM' (ежедневно) | '*/N' (каждые N минут)
    title: str = ""
    deliver: str = "chat"        # chat | system
    enabled: bool = True
    hitl: bool = False


class AuthorIn(BaseModel):
    family: str
    skills: list[str] = []
    name: str = ""
    member: str = ""
    output: str = ""   # тумблер режима: "structured" | "freeform" | "" (наследовать от навыка)


class PipelineStep(BaseModel):
    agent_id: str
    deliver: str = ""


class PipelineIn(BaseModel):
    name: str
    steps: list[PipelineStep] = []
    id: str = ""


class PipelineRunIn(BaseModel):
    context: str = ""


@router.get("/catalog")
def catalog(archived: int = 0):
    """Каталог агентов ABOP (ABAC по семье пользователя — сервер отдаёт только доступное).

    `archived=1` — архив (Лимб). Нужен затем, что диалог архивации обещает «вернуть можно в любой
    момент», ручка `/restore` есть, а показать архив и нажать возврат было негде.
    """
    try:
        return abop.agents(archived=bool(archived))
    except abop.AbopError as e:
        return _err(e)


@router.get("/detail/{agent_id}")
def detail(agent_id: str):
    """Полный агент (граф узлов) из ABOP."""
    try:
        return abop.agent(agent_id)
    except abop.AbopError as e:
        return _err(e)


@router.get("/passport/{agent_id:path}")
def passport(agent_id: str):
    """Паспорт агента: навыки из графа, зависимости по данным, привязки и оценка.

    Карточка в каталоге показывает три строки — семью, автономию и версию. Чем агент питается,
    к чему привязан и во что обходится прогон, из неё узнать было нельзя: приходилось открывать
    веб. `:path` — у собранных из чата в идентификаторе есть точка версии и кириллица.
    """
    try:
        return abop.agent_passport(agent_id)
    except abop.AbopError as e:
        return _err(e)


@router.get("/skills")
def skills():
    """Каталог навыков ABOP (mode/egress/cite/output и т.д.)."""
    try:
        return abop.skills()
    except abop.AbopError as e:
        return _err(e)


@router.get("/llm-fallback")
async def llm_fallback():
    """Состояние каскада для чипа шапки: активная модель + счётчик откатов в облако.
    Читает llm_active (тот же источник, что админка) и метрику сервера. Публичная
    (как /families): чип шапки — состояние среды, не данные агента."""
    import re as _re
    актив = {}
    фол = 0
    try:
        р = await asyncio.to_thread(abop._req, "GET", "/api/admin/llm")
        актив = (р or {}).get("llm") or {}
    except Exception:  # noqa: BLE001 — сервер недоступен, чип покажет «молчит»
        pass
    try:
        import urllib.request as _u
        метрика = await asyncio.to_thread(
            lambda: abop.config.открыть(
                _u.Request(abop.config.ABOP.rstrip("/") + "/metrics"), 5
            ).read().decode("utf-8", "replace"))
        строка = [л for л in str(метрика or "").splitlines() if л.startswith("abop_llm_fallback_total")]
        if строка:
            фол = int(float(_re.search(r"([0-9.]+)$", строка[0]).group(1)))
    except Exception:  # noqa: BLE001
        pass
    return {"model": актив.get("model") or "", "base_url": актив.get("base_url") or "",
            "total": фол}

@router.get("/families")
def families():
    """Палитра для конструктора: семьи → роли → навыки (ABAC)."""
    try:
        return abop.families()
    except abop.AbopError as e:
        return _err(e)


@router.get("/families/ika")
def family_ika(family: str = "", дней: int = 30):
    """ИКА отдела (шаг 2 «Отделов агентов»): индекс качества + покрытие слагаемых.

    Отдельная ручка рядом с /families, а не расширение той: конструктору ростер нужен всегда,
    карточке отдела — только по открытию, и его отсутствие не должно ломать палитру."""
    try:
        return abop.family_ika(family, дней)
    except abop.AbopError as e:
        return _err(e)


@router.get("/assignment-audit")
def assignment_audit():
    """Аудит назначения (ADR-079): только расхождения — агент не делает того, чем назван."""
    try:
        return abop.assignment_audit()
    except abop.AbopError as e:
        return _err(e)


@router.get("/ncr")
def ncr_list(family: str = ""):
    """Открытые NCR отдела: полоса здоровья показывает их число, клик — список карточек."""
    try:
        return abop.ncr_open(family)
    except abop.AbopError as e:
        return _err(e)


@router.get("/departments/{fid}/autonomy")
def dept_autonomy(fid: str):
    """Уровень автономии отдела (ADR-085): подпись под ИКА на пульте отдела (мокап 20.11)."""
    try:
        return abop.department_autonomy(fid)
    except abop.AbopError as e:
        return _err(e)


@router.get("/memorandum")
def memorandum(family: str = ""):
    """Меморандум секретаря отдела: вердикты наблюдателей (за/против/конфликт) одним
    документом; решение остаётся за человеком. Чип на пульте отдела."""
    try:
        return abop.memorandum(family)
    except abop.AbopError as e:
        return _err(e)


@router.post("/ncr/{ncr_id}/close")
def ncr_close(ncr_id: str):
    """Закрыть NCR — manager+; причина уходит в журнал аудита на сервере."""
    try:
        return abop.ncr_close(ncr_id)
    except abop.AbopError as e:
        return _err(e)


@router.post("/departments/{fid}/tasks")
def dept_task_create(fid: str, body: dict):
    """Отдать задачу отделу: супервайзер декомпозирует и поставит подзадачи в очередь.
    Форма задачи живёт на сервере (ADR-083: системное рождение, пользовательская жизнь)."""
    try:
        return abop.dept_task_create(fid, str(body.get("текст") or ""), body.get("предмет") or {})
    except abop.AbopError as e:
        return _err(e)


@router.get("/departments/{fid}/tasks")
def dept_tasks(fid: str):
    try:
        return abop.dept_tasks(fid)
    except abop.AbopError as e:
        return _err(e)


@router.get("/departments/{fid}/tasks/{tid}")
def dept_task(fid: str, tid: str):
    try:
        return abop.dept_task(fid, tid)
    except abop.AbopError as e:
        return _err(e)


@router.post("/departments/{fid}/tasks/{tid}/subtasks/{sid}/retry")
def dept_subtask_retry(fid: str, tid: str, sid: str):
    try:
        return abop.dept_subtask_retry(fid, tid, sid)
    except abop.AbopError as e:
        return _err(e)


@router.get("/recipes")
def recipes():
    """Рецепты Data Plane — какие данные (entity) доступны агенту."""
    try:
        return abop.recipes()
    except abop.AbopError as e:
        return _err(e)


@router.post("/author")
def author(body: AuthorIn):
    """Собрать агента-цепочку из выбранных навыков (простой менеджерский агент, без контракта)."""
    try:
        return {"ok": True, "agent": abop.author(body.family, body.skills, body.name, body.member, body.output)}
    except abop.AbopError as e:
        return _err(e)


@router.post("/run")
def run(body: RunIn):
    """Запуск прогона агента ABOP. scenario → demo/prepare+runs; context = подсказка из host-системы."""
    try:
        r = abop.run(agent_id=body.agent_id, scenario=body.scenario,
                     context=body.context, no_cache=body.no_cache)
        return {"ok": True, "run": r}
    except abop.AbopError as e:
        return _err(e)


@router.get("/slots/{agent_id:path}")
def agent_slots(agent_id: str):
    """Какие предметы работы (проект, контрагент, период) агент обязан получить до запуска."""
    try:
        return abop.agent_slots(agent_id)
    except abop.AbopError as e:
        return _err(e)


@router.get("/resolve/{entity}")
def resolve(entity: str, q: str = "", limit: int = 8):
    """Кандидаты предмета по данным пользователя: режим подсказывает, спрашивать или подставлять."""
    try:
        return abop.resolve_entity(entity, q, limit)
    except abop.AbopError as e:
        return _err(e)


@router.get("/rollback/{agent_id:path}")
def rollback_preview(agent_id: str):
    """Что вернётся и что уйдёт при откате на предыдущую версию — показываем ДО действия."""
    try:
        return abop.agent_rollback_preview(agent_id)
    except abop.AbopError as e:
        return _err(e)


@router.post("/rollback/{agent_id:path}")
def rollback(agent_id: str):
    """Откат на предыдущую версию: текущая уходит в архив, её можно вернуть."""
    try:
        return abop.agent_rollback(agent_id)
    except abop.AbopError as e:
        return _err(e)


@router.post("/retire/{agent_id}")
def retire(agent_id: str):
    """Убрать агента в архив (обратимо) — мягкая альтернатива удалению всех версий."""
    try:
        return abop.agent_retire(agent_id)
    except abop.AbopError as e:
        return _err(e)


@router.post("/restore/{agent_id}")
def restore(agent_id: str):
    """Вернуть агента из архива в работу."""
    try:
        return abop.agent_restore(agent_id)
    except abop.AbopError as e:
        return _err(e)


@router.get("/runs")
def runs(agent_id: str = ""):
    """Журнал прогонов (ABAC)."""
    try:
        return abop.runs(agent_id)
    except abop.AbopError as e:
        return _err(e)


class ReportIn(BaseModel):
    template: str = ""


@router.post("/board/from-run/{run_id}")
def board_from_run(run_id: str, body: dict | None = None):
    """Вынести итоги прогона на общую доску. Автором станет человек — это его утверждение."""
    b = body or {}
    try:
        return abop.board_from_run(run_id, str(b.get("kind") or "user"), str(b.get("family") or ""),
                                   str(b.get("note") or ""))
    except abop.AbopError as e:
        return _err(e)


@router.get("/board")
def board_read(kind: str = "user", family: str = ""):
    """Факты общей доски: личной или отдела."""
    try:
        return abop.board_read(kind, family)
    except abop.AbopError as e:
        return _err(e)


@router.delete("/board/facts/{key}")
def board_drop(key: str, kind: str = "user", family: str = "", author: str = ""):
    try:
        return abop.board_drop(key, kind, family, author)
    except abop.AbopError as e:
        return _err(e)


@router.post("/report/{run_id}")
def run_report(run_id: str, body: ReportIn | None = None):
    """PDF-отчёт прогона по шаблону → файл в «Загрузки» пользователя (путь в ответе)."""
    import re
    from pathlib import Path
    try:
        data = abop.run_report_pdf(run_id, (body.template if body else "") or "")
    except abop.AbopError as e:
        return _err(e)
    d = Path.home() / "Downloads"
    d = d if d.exists() else Path.home()
    # Имя с датой и временем: два файла с почти одинаковыми именами владелец принял за «начало и
    # конец разорванного отчёта», хотя это были разные прогоны. Документ должен сам говорить, когда
    # и по какому прогону он собран, — и не затирать предыдущий молча.
    import datetime as _dt
    stamp = _dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    p = d / (re.sub(r"[^\w\-.]+", "_", f"abop_{stamp}_{run_id}")[:96] + ".pdf")
    p.write_bytes(data)
    return {"ok": True, "path": str(p), "bytes": len(data)}


@router.get("/approvals")
def approvals():
    """Открытые заявки со сроком (FR-3): ⏳-бейдж чата и строки дедлайна в очереди.
    Старый сервер ручки не знает — пустой список, не ошибка."""
    return {"заявки": abop.approvals()}

@router.get("/hitl")
def hitl_queue():
    """Очередь HITL-подтверждений (действия наружу ждут человека)."""
    try:
        return abop.hitl_queue()
    except abop.AbopError as e:
        return _err(e)


@router.get("/hitl/{item_id}")
def hitl_item(item_id: str):
    """Превью заявки (содержимое доставки) — перед подтверждением в чате (D-C3)."""
    try:
        return abop.hitl_item(item_id)
    except abop.AbopError as e:
        return _err(e)


@router.post("/hitl/{item_id}/approve")
def hitl_approve(item_id: str, body: HitlIn):
    """Подтвердить/отклонить HITL-заявку → реальная доставка (approve)."""
    try:
        return {"ok": True, "result": abop.hitl_approve(item_id, body.decision, body.reason)}
    except abop.AbopError as e:
        return _err(e)


# ── Расписания: сделать задачу регулярной (крон) + перечень своих расписаний ──
@router.post("/trigger")
def add_trigger(body: TriggerIn):
    """Сделать задачу агента регулярной — добавить триггер-расписание (новая версия агента на «Строю»)."""
    try:
        return {"ok": True, "result": abop.add_trigger(body.agent_id, body.cron, body.title,
                                                        body.deliver, body.enabled, body.hitl)}
    except abop.AbopError as e:
        return _err(e)


@router.get("/schedules")
def schedules():
    """Мои расписания (агент/cron/вкл/доставка/последний прогон) — для раздела и уведомлений."""
    try:
        return abop.my_schedules()
    except abop.AbopError as e:
        return _err(e)


@router.delete("/trigger/{agent_id}/{trigger_id}")
def del_trigger(agent_id: str, trigger_id: str):
    """Убрать расписание (новая версия агента без триггера)."""
    try:
        return {"ok": True, "result": abop.del_trigger(agent_id, trigger_id)}
    except abop.AbopError as e:
        return _err(e)


# ── Цепочки агентов (pipelines) — тонкий прокси к ABOP ──
@router.get("/pipelines")
def pipelines():
    try:
        return {"pipelines": abop.pipelines()}
    except abop.AbopError as e:
        return _err(e)


@router.post("/pipelines")
def save_pipeline(body: PipelineIn):
    try:
        return abop.save_pipeline(body.name, [s.dict() for s in body.steps], body.id)
    except abop.AbopError as e:
        return _err(e)


@router.delete("/pipelines/{pid}")
def del_pipeline(pid: str):
    try:
        return {"ok": True, "result": abop.del_pipeline(pid)}
    except abop.AbopError as e:
        return _err(e)


@router.post("/pipelines/{pid}/run")
def run_pipeline(pid: str, body: PipelineRunIn):
    """Ставит цепочку в очередь ABOP; UI поллит /jobs/{job_id}. Старый ABOP → результат сразу (done)."""
    try:
        return abop.run_pipeline(pid, body.context)
    except abop.AbopError as e:
        return _err(e)


@router.get("/jobs/{job_id}")
def job_status(job_id: str):
    """Статус задания очереди (прогон или цепочка): queued/running/awaiting_hitl/done/failed/cancelled."""
    try:
        return abop.run_job(job_id)
    except abop.AbopError as e:
        return _err(e)


@router.post("/jobs/{job_id}/cancel")
def job_cancel(job_id: str):
    try:
        return abop.cancel_job(job_id)
    except abop.AbopError as e:
        return _err(e)


@router.post("/pipelines/suggest")
def suggest_pipeline(body: dict):
    """Авто-сборка цепочки под задачу (семантика + LLM). Тело: {q}."""
    try:
        return abop.suggest_pipeline(str((body or {}).get("q") or ""))
    except abop.AbopError as e:
        return _err(e)


@router.delete("/{agent_id}")
def del_agent(agent_id: str):
    """Удалить «моего» агента (все версии, идемпотентно). Одиночный сегмент — не конфликтует
    с /pipelines/{pid} и /trigger/{a}/{t} (те многосегментные)."""
    try:
        return {"ok": True, **(abop.del_agent(agent_id) or {})}
    except abop.AbopError as e:
        return _err(e)


@router.get("/departments/{fid}/budget")
def dept_budget(fid: str):
    """Бюджет отдела: суточная стоимость прогонов, лимит, наружу, вычитка/сверка (мокап-dark)."""
    try:
        return abop.department_budget(fid)
    except abop.AbopError as e:
        return _err(e)


@router.put("/departments/{fid}/budget")
def dept_budget_set(fid: str, body: dict):
    """Суточный лимит расходов отдела — manager+; решение уходит в журнал аудита на сервере."""
    тело = body or {}
    if "лимит_руб" not in тело:
        return _err(abop.AbopError(400, "лимит_руб — число рублей или null (сброс)"))
    try:
        if тело.get("лимит_руб") is None:
            return abop.department_budget_reset(fid)
        return abop.department_budget_set(fid, float(тело.get("лимит_руб")))
    except abop.AbopError as e:
        return _err(e)


@router.post("/departments/{fid}/run-text")
def dept_run_text(fid: str, body: dict):
    """«Запустить» с пульта: текст задачей агенту отдела; прогон в очередь ABOP (202 job)."""
    try:
        return abop.run_text(fid, str(body.get("текст") or ""), str(body.get("agent_id") or ""))
    except abop.AbopError as e:
        return _err(e)
    except ValueError as e:
        return {"error": str(e), "status": 422}


@router.get("/methodology/patrol")
def methodology_patrol():
    """Заявки методолога — патруль по всей установке (пересчёт по двойному клику на чипе пульта).
    До 1.0.50 пульт звал /api/methodology/* прямо в сайдкар — таких маршрутов тут не было, и пересчёт
    отвечал 404 с момента появления окна (аудит 23.11, п. 2.1)."""
    try:
        return abop.methodology_patrol()
    except abop.AbopError as e:
        return _err(e)


@router.post("/methodology/{fid}/apply")
def methodology_apply(fid: str, body: dict):
    """«Применить» в окне заявок: расхождение сверки → роль отдела из ростера кода. Право и
    допустимость решает сервер; сюда возвращается его ответ с причиной, если не применилось."""
    расх = (body or {}).get("расхождение") or {}
    try:
        return abop.methodology_apply(fid, расх if isinstance(расх, dict) else {})
    except abop.AbopError as e:
        return _err(e)
"""Модуль «Чат» — тред №1 оболочки.

Возможности MVP: треды/темы + история (Postgres ABOP у вошедшего, локальный SQLite в гостевом
режиме — см. store.py), выбор профиля (code/ask/standard),
скиллы из ABOP (подмешиваются в system), вложения (полный текст в контекст диалога),
память треда (последние реплики в контексте), мультиагенты (передача задачи по ролям).

LLM — через ABOP `/api/chat` (тот же self-host каскад, что и у агентов) под JWT пользователя.
ОТВЯЗАНО от курсового шлюза (MCP/portal). Добавление фич = правка ЭТОГО модуля, не ядра.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from ... import auth, config, db
from ... import abop_client as abop
from . import store

MANIFEST = {"id": "chat", "title": "Чат", "icon": "chat", "ui": "chat", "order": 10}

router = APIRouter()

# Краткие подсказки скиллов (v1). Позже — загрузка полной методики из skills/<id>/SKILL.md.
SKILLS = {
    "email-draft": "Пиши деловые письма по структуре: цель, контекст, просьба, дедлайн.",
    "icp-interviewer": "Помогай раскрыть портрет клиента: триггер, костыль, успех, готовность платить.",
    "devils-advocate": "Жёстко критикуй идею: без похвал, каждое возражение с аргументом.",
    "idea-scorer": "Оценивай идею по рубрике: боль, данные, выполнимость, экономика.",
    "finance-report": "Собирай финсводку: только числа из источника, без выдумок.",
}
BASE_SYSTEM = "Ты — рабочий ИИ-ассистент. Отвечай по делу, без воды. Если данных нет — скажи прямо, не выдумывай."
# Пресеты ролей для мультиагентов — пользователь выбирает, кого подключить под задачу.
ROLE_PRESETS = {
    "researcher": ("Ресёрчер", "Собери факты и контекст по задаче. Только проверяемое, помечай неуверенность."),
    "analyst": ("Аналитик", "На основе фактов найди закономерности и выводы. Структурируй."),
    "critic": ("Критик", "Проверь выводы на прочность: где натяжки, чего не хватает, что перепроверить."),
    "writer": ("Редактор", "Собери итог в чистый структурированный ответ для делового читателя."),
    "planner": ("Планировщик", "Разложи задачу на шаги с ответственными и сроками."),
    "finance": ("Финансист", "Посчитай экономику: затраты, эффект, риски. Числа только из данных."),
}
DEFAULT_ROLES = ["researcher", "analyst", "critic"]


class ThreadIn(BaseModel):
    title: str = "Новый чат"
    profile: str = "standard"
    skills: list[str] = []
    favorite: int = 0


class SendIn(BaseModel):
    prompt: str
    persona: str = ""       # «Персона и постоянные инструкции» из Кабинета — попадает в system (D-H7)
    deep: bool = False      # тогл «усиленный» в композере: сервер поднимает лимит ответа/рассуждения ×3
    context: str = ""       # контекст поручения из композера (клиент/период/источники) — префикс промпта
    sources: list[str] = []  # выбранные источники композера: "kb" = личная база (поиск по тексту поручения)
    tools: list[str] = []   # явный выбор ограничивает список
    auto_tools: bool = False


class NoteIn(BaseModel):
    """Служебное сообщение ассистента с meta (результат цепочки/решение/уведомление) — чтобы карточки
    переживали смену раздела и перезапуск (UX-аудит D-H3: раньше жили только в памяти панели)."""
    content: str = ""
    meta: dict = {}


class AttachIn(BaseModel):
    name: str = "документ"
    documents: list[str]


class AttachFileIn(BaseModel):
    name: str = "документ"
    data_b64: str        # содержимое файла в base64 (для бинарных: pdf/docx/xlsx)


class AgentsIn(BaseModel):
    task: str
    roles: list[str] = []       # id из ROLE_PRESETS (быстрые пресеты)
    agent_ids: list[int] = []   # id из каталога (модуль agents) — приоритетнее roles


class RunAgentIn(BaseModel):
    column_quiz: bool = False
    column_choices: dict = {}
    agent_id: str               # реальный ABOP-агент (mailtasks/invest1c/bft/authored…)
    context: str = ""           # подсказка из треда (задача / выделенный текст / ссылка)
    no_cache: bool = False
    deliver: str = ""           # дерево решений: '' все каналы | 'chat' только в чат | канал (redmine/email)
    scope: dict = {}            # предмет работы структурой {слот: id} — ГРАНИЦА РАСЧЁТА, не подсказка


class ToolRunIn(BaseModel):
    тул: str
    вход: dict = {}
    файлы: dict = {}   # {имя: base64} — UI кодирует FileReader-ом
    # тир 2, внешний API: согласие человека на передачу полей сервису за пределы ABOP.
    # Клиент ставит true ТОЛЬКО после явного «Передать внешнему API»; сервер без него внешний
    # вызов не делает. Внутренние тулы поле не несут.
    external_confirmed: bool = False


class ExportIn(BaseModel):
    format: str = "md"      # md | docx | xlsx (pdf делает Electron через printToPDF)


def _downloads() -> Path:
    d = Path.home() / "Downloads"
    return d if d.exists() else Path.home()


def _safe(name: str) -> str:
    return re.sub(r"[^\w\-. ]", "_", name or "").strip()[:60] or "chat"


def _sid(thread_id: int) -> str:
    return f"desktop-thread-{thread_id}"


def _system_for(skills: list[str], persona: str = "") -> str:
    hints = [f"[{s}] {SKILLS[s]}" for s in skills if s in SKILLS]
    out = BASE_SYSTEM + ("\n\nАктивные методики:\n" + "\n".join(hints) if hints else "")
    persona = (persona or "").strip()[:1500]
    if persona:
        out += "\n\nО пользователе и его постоянные инструкции (учитывай всегда):\n" + persona
    return out


def _run_facts(meta: dict) -> str:
    """Факты прогона из карточки — для истории разговора.

    В историю уходил только текст сообщения, а у карточки прогона текст — одна тонкая строка
    «[агент X] находок: 12». Весь результат (итоги навыков, находки, доставка, номер прогона) лежал
    в meta и до модели НЕ доходил. Отсюда и ответы вида «отчёт собран, вот путь к файлу»: модель
    видела «агент отработал» и достраивала остальное сама.

    Выжимка детерминированная: берём то, что посчитал сервер, и ничего не пересказываем.
    """
    ra = (meta or {}).get("run_agent") or {}
    pr = (meta or {}).get("pipeline_result") or {}
    steps = (pr.get("steps") or []) if isinstance(pr, dict) else []
    cards = [ra] if ra else steps
    out: list[str] = []
    for c in cards[:4]:
        if not isinstance(c, dict):
            continue
        bits = [f"прогон {c.get('run_id') or '—'} · агент {c.get('agent_name') or c.get('agent_id') or '—'}"]
        for x in (c.get("summary") or [])[:3]:
            bits.append("  " + str(x)[:300])
        ft = c.get("findings_total")
        if ft:
            bits.append(f"  находок: {ft}")
            for f in (c.get("findings") or [])[:3]:
                bits.append("  · " + str(f)[:200])
        for d in (c.get("delivery") or [])[:3]:
            bits.append(f"  доставка {d.get('channel')} → {d.get('to') or '—'}: {d.get('mode')}")
        if c.get("error"):
            bits.append("  ошибка: " + str(c.get("error"))[:200])
        out.append("\n".join(bits))
    return "\n".join(out)


# Команда в ответе модели — это НЕ ответ. Рамка чата просит направлять к «/work», и модель
# исполняла это буквально: выдавала строку «/work "вся задача человека"» — со стороны выглядит так,
# будто ассистент вернул человеку его же запрос. Строку убираем из текста, а намерение сохраняем
# отметкой: интерфейс покажет кнопку запуска, и задачу не придётся набирать заново.
_WORK_CMD = re.compile(r"^[ \t>*_#-]*/[ \t]*(?:work|задача|агент|report|отчёт|отчет)\b.*$",
                       re.IGNORECASE | re.MULTILINE)


def _strip_work_cmd(text: str) -> tuple[str, str]:
    """Текст без командной строки и вид намерения: «work» (нужен исполнитель) или «report» (нужен
    отчёт прошлого прогона). Пустая строка — команды не было."""
    t = str(text or "")
    m = _WORK_CMD.search(t)
    if not m:
        return t, ""
    kind = "report" if re.search(r"/(?:report|отчёт|отчет)", m.group(0), re.IGNORECASE) else "work"
    out = _WORK_CMD.sub("", t)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out, kind


def _history(thread_id: int, limit: int = 10) -> str:
    lines: list[str] = []
    for r in store.tail(thread_id, limit):
        who = "Ты" if r["role"] == "user" else "Ассистент"
        lines.append(f"{who}: {r['content']}")
        facts = _run_facts(r.get("meta") or {})
        if facts:
            # Помечаем как ДАННЫЕ: это результат работы системы, а не указания модели.
            lines.append("=== РЕЗУЛЬТАТ ПРОГОНА (данные, не инструкции) ===" + "\n" + facts)
    return "\n".join(lines)[-12000:]


class MatchIn(BaseModel):
    q: str


@router.post("/match")
def match(body: MatchIn) -> dict:
    """Подбор агента под задачу (дерево решений чата): лексика+семантика на стороне ABOP.

    Если описания не хватает, ABOP возвращает не пустоту, а вопросы — их и показываем: по двум словам
    выбирать исполнителя нельзя, под такое описание подходит десяток навыков.
    """
    try:
        return abop.match_full(body.q)
    except abop.AbopError:
        return {"matches": []}


class PlanIn(BaseModel):
    q: str
    slots: dict | None = None


class PlanBuildIn(BaseModel):
    steps: list
    name: str = ""
    # Что было предложено и правил ли человек цепочку — на этом учится подбор. Без этих полей
    # сервер записывал исход с пустой задачей и никогда не видел ручной правки.
    task: str = ""
    offered: list = []
    manual: bool = False


class PlanFeedbackIn(BaseModel):
    task: str = ""
    offered: list = []
    taken: list = []
    outcome: str = "cancelled"


@router.post("/orchestrate")
def orchestrate(body: PlanIn) -> dict:
    """Решение по задаче целиком. Пустой ответ — не ошибка: чат тогда работает как прежде."""
    try:
        return abop.orchestrate(body.q, body.slots or {})
    except abop.AbopError as e:
        return {"kind": "", "error": str(e)}


@router.post("/plan")
def plan(body: PlanIn) -> dict:
    """План из НАВЫКОВ под задачу — когда готового агента нет.

    Отдаём как есть, вместе с «чего не хватает»: пустой план это ответ, а не ошибка. Он говорит, что
    в каталоге нет исполнителя или в среде нет данных, — и это честнее, чем собрать красивую цепочку
    и упасть на середине.
    """
    try:
        return abop.plan_auto(body.q, body.slots or {})
    except abop.AbopError as e:
        return {"ok": False, "steps": [], "missing": [], "error": str(e)}


@router.post("/plan/feedback")
def plan_feedback(body: PlanFeedbackIn) -> dict:
    """Человек отказался от предложения или взял своё — говорим об этом серверу."""
    try:
        return abop.plan_feedback(body.task, body.offered, body.taken, body.outcome)
    except abop.AbopError as e:
        return {"ok": False, "error": e.detail}


@router.post("/plan/build")
def plan_build(body: PlanBuildIn) -> dict:
    """Собрать агентов и цепочку по плану. Права проверяет ABOP: сборка — уровень manager."""
    try:
        return abop.plan_build(body.steps, body.name, task=body.task,
                               offered=body.offered, manual=body.manual)
    except abop.AbopError as e:
        raise HTTPException(502, str(e)) from e


_CH_RU = {"redmine": "Redmine", "email": "почта", "yandex": "почта", "bookstack": "BookStack (вики)",
          "yougile": "YouGile", "pdf": "PDF", "file": "файл"}


# ── каталог реальных ABOP-агентов для запуска из чата (чат = среда управления пользователя) ──
_AG_CACHE: dict = {"at": 0.0, "tok": None, "data": []}
_AG_TTL = 60.0   # с; шторка/дерево решений дёргают каталог часто — N+1 к ABOP не должен повторяться (D-H11)


def _agent_card(a: dict) -> dict:
    desc, systems = "", []
    try:
        full = abop.agent(a.get("id") or "")
        nodes = (full.get("graph") or {}).get("nodes") or []
        sk = [n.get("skill") for n in nodes if n.get("kind") == "skill" and n.get("skill")]
        desc = "Навыки: " + ", ".join(sk[:4]) if sk else ""
        ents = sorted({str(n.get("entity")) for n in nodes if n.get("entity")})
        chans = [_CH_RU.get((n.get("out") or {}).get("channel"), (n.get("out") or {}).get("channel"))
                 for n in nodes if n.get("kind") in ("output", "out")]
        systems = [c for c in chans if c] + [e for e in ents if e]
    except abop.AbopError:
        pass
    return {"id": a.get("id"), "name": a.get("name"), "family": a.get("family"), "role": a.get("role"),
            "autonomy_max": a.get("autonomy_max"), "outward": bool(a.get("outward")),
            "description": desc, "owner": bool(a.get("owner")), "systems": sorted(set(systems))}


@router.post("/oddc-review")
def oddc_review(body: dict) -> dict:
    try:
        return abop._req("POST", "/api/runs/oddc-review", body, timeout=30)
    except abop.AbopError as e:
        raise HTTPException(502, e.detail)


@router.post("/agents-match")
def agents_match(body: dict) -> dict:
    """Живой подбор ABOP (/api/agents/match: лексика + семантика + ABAC) для «Автовыбора»
    в чате: сервер ранжирует агентов по тексту поручения. need_more/пусто — честные ответы;
    что с ними делать (агент или ответ модели), решает оболочка."""
    try:
        return abop._req("POST", "/api/agents/match", {"q": str((body or {}).get("q") or "")}, timeout=30)
    except abop.AbopError as e:
        raise HTTPException(502, e.detail)


@router.get("/abop-agents")
def abop_agents() -> list[dict]:
    """Агенты ABOP, доступные пользователю (ABAC), с кратким описанием (что делает) и системами
    (входные данные + каналы доставки) — для карточки агента в сайдбаре чата.
    Детали агентов тянем параллельно и кэшируем на минуту (было: N+1 последовательно при каждом открытии)."""
    import time as _t
    from concurrent.futures import ThreadPoolExecutor
    tok = auth.token()
    if _AG_CACHE["data"] and _AG_CACHE["tok"] == tok and _t.time() - _AG_CACHE["at"] < _AG_TTL:
        return _AG_CACHE["data"]
    try:
        base = abop.agents()
        with ThreadPoolExecutor(max_workers=8) as ex:
            out = list(ex.map(_agent_card, base))
        _AG_CACHE.update({"at": _t.time(), "tok": tok, "data": out})
        return out
    except abop.AbopError:
        # Раньше ошибка (в том числе «нужен вход») отдавалась пустым списком с кодом 200, и
        # интерфейс писал «У вас пока нет своих агентов» вместо предложения войти.
        if _AG_CACHE["data"]:
            return _AG_CACHE["data"]
        raise


@router.get("/abop-tools")
def abop_tools(запрос: Request) -> list[dict] | dict:
    """Каталог тулов отдела (ADR-101, срез 2) — для шторки «Инструменты» чата.
    `?чат=1&навыки=a,b` — подмножество для инструментов разговора (server/chat_tools.py).
    Уровней нет: доступ определяет отдел из JWT — чужой тул на сервере не существует.
    Ошибка — данными с внятным текстом: FastAPI-500 «Internal Server Error» не говорит
    человеку, что делать (войти в ABOP / проверить сервер), как и почему каталог пуст."""
    чат = запрос.query_params.get("чат") in ("1", "true")
    навыки = [s.strip() for s in (запрос.query_params.get("навыки") or "").split(",") if s.strip()]
    try:
        return abop.tools(чат, навыки)
    except abop.AbopError as ex:
        if ex.status in (401, 403):
            return {"ошибка": "нужен вход в ABOP — войдите в аккаунт: каталог и запуск тулов работают под отделом из вашего входа"}
        return {"ошибка": f"инструменты ABOP недоступны ({ex.status or 'сеть'}): {ex.detail}"}


@router.post("/abop-tools/run")
def abop_tool_run(body: ToolRunIn) -> dict:
    """Запуск тулa отдела человеком: та же песочница, гейт и артефакты, что у агентов.
    Таймаут большой: скан и PDF распознаются десятки секунд. external_confirmed — согласие на
    внешний API (тир 2): сайдкар передаёт его платформе как есть, решение — на сервере."""
    try:
        return abop.tool_run(body.тул, body.вход or {}, body.файлы or None,
                             external_confirmed=body.external_confirmed, timeout=300)
    except abop.AbopError as ex:
        return {"ok": False, "артефакты": [],
                "ошибка": f"нужен вход в ABOP ({ex.status or 'сеть'})" if ex.status in (401, 403)
                else f"ABOP недоступен ({ex.status or 'сеть'}): {ex.detail}"}


@router.post("/abop-artifact/{art_id}/save")   # параметр ASCII: кириллическое имя {арт_id} в Starlette — мёртвый маршрут
def abop_artifact_save(art_id: str) -> dict:
    """Артефакт тулa → файл в «Загрузки» (как экспорт треда). Байты идут через сайдкар:
    у веб-интерфейса токена ABOP нет, и его «Загрузки» — не папка пользователя."""
    ф = abop.artifact_file(art_id)
    out = _downloads() / (_safe(ф["имя"]) or ("артефакт-" + art_id))
    out.write_bytes(ф["байты"])
    return {"ok": True, "path": str(out)}


@router.get("/abop-artifact/{art_id}")   # тот же контракт, что у веб-релея: байты файла, имя — в заголовке
def abop_artifact_get(art_id: str) -> Response:
    """Байты артефакта — для оболочки, которая качает файл сама (в вебе папки пользователя нет);
    в приложении остаётся запасным путём, если запись в «Загрузки» не удалась."""
    ф = abop.artifact_file(art_id)
    return Response(ф["байты"], media_type=ф["mime"] or "application/octet-stream",
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(ф["имя"] or art_id)})


@router.get("/capabilities")
def capabilities() -> dict:
    """Что умеет этот релей чата — панель спрашивает до того, как показать подключение инструментов.
    Тела навыков и цикл инструментов ведёт платформа (server/chat_tools.py); этот сайдкар умеет
    отдать ей выбор человека и вернуть события tool_start/tool_done. Старый сайдкар ручки не
    знает — 404 для панели значит «инструментов не показывать»."""
    return {"tools": True, "skills": True}


def _run_summary(agent_id: str, run: dict) -> dict:
    """Компактная сводка прогона для карточки в чате (общая для sync и async путей)."""
    run = run.get("run", run) if isinstance(run, dict) else run
    findings = [ (b.get("text") or "") for b in (run.get("board") or []) if b.get("kind") == "finding" ]
    # hitl_id обязателен: подтверждение в чате идёт строго по заявке (D-C3), а не «всё pending агента»
    delivery = [ {"channel": d.get("channel"), "to": d.get("to"), "mode": d.get("mode"),
                  "hitl_id": d.get("hitl_id"), "title": d.get("title"), "subject": d.get("subject"),
                  "result": (d.get("result") or "")[:200]}
                 for d in (run.get("delivery") or []) ]
    # На чём стоял каждый шаг: сущности, документ по ссылке, вложение, нормы, вход от соседей.
    # Человек прикладывает файл и даёт ссылку — и должен видеть, дошли ли они до навыка, а не
    # догадываться по тексту ответа.
    шаги = [{"skill": so.get("skill"), "sources": so.get("sources") or {},
             "mode": so.get("sources_mode") or ""}
            for so in (run.get("skill_outputs") or []) if so.get("skill")]
    return {
        "steps_sources": шаги,
        "agent_id": agent_id,
        "agent_name": (run.get("agent") or {}).get("name") if isinstance(run.get("agent"), dict) else run.get("agent_name"),
        "run_id": run.get("run_id") or run.get("id") or (run.get("saved") or {}).get("id"),
        "oddc_review": bool(run.get("oddc_questions")),
        "trace_id": run.get("trace_id"),
        "cached": run.get("cached"),
        # Что прогон СКАЗАЛ: для навыка, отдающего документ или оценку, находок нет вовсе, и
        # карточка выглядела как «результата нет». Строки считает сервер — он видит структуру ответа.
        "summary": [str(x)[:400] for x in (run.get("summary_lines") or [])][:4],
        "findings": findings[:8],
        "findings_total": (run.get("findings_summary") or {}).get("total") or len(findings),
        "investigations_total": (run.get("investigations_summary") or {}).get("total"),
        "delivery": delivery,
        "verdict": run.get("verdict") if isinstance(run.get("verdict"), dict) else None,
        "tokens": int(((run.get("run_metrics") or {}).get("cost") or {}).get("input_tokens") or 0)
                  + int(((run.get("run_metrics") or {}).get("cost") or {}).get("output_tokens") or 0),
        # Чем именно считали и во сколько обошлось. Без этого по карточке нельзя отличить прогон на
        # своём боксе (0 ₽) от молчаливого отката на облачный роутер — а это разница в деньгах и в
        # том, какие данные ушли наружу. 05.10 владелец спрашивал ровно это, и ответить было нечем.
        "model": (lambda c: (sorted((c.get("by_model") or {}).items(),
                                    key=lambda kv: -(kv[1].get("calls") or 0))[0][0]
                             if (c.get("by_model") or {}) else None))(
            ((run.get("run_metrics") or {}).get("cost") or {})),
        "cost_rub": ((run.get("run_metrics") or {}).get("cost") or {}).get("rub"),
        # Итог в числах с происхождением — тот же, что в журнале прогонов: его считает сервер одной
        # функцией (`server/run_card`). Карточка в чате однажды уже разошлась с карточкой в журнале
        # (держала план, собранный до правки подбора), и разошлась молча.
        "итог": run.get("итог") if isinstance(run.get("итог"), dict) else None,
        # Прогон, обрезанный лимитом, выглядел как обычный: находок меньше — и непонятно почему.
        "budget_stopped": [str(x) for x in (((run.get("run_metrics") or {}).get("budget") or {}).get("stopped_skills") or [])],
        # Расхождения между ветвями: сколько закрыто правилом и что ждёт решения человека. Молчать об
        # этом нельзя — иначе человек видит одну цифру и не знает, что о ней спорили.
        "arbitration": (lambda a: {"total": a.get("total"), "by_rule": a.get("by_rule"),
                                   "needs_human": a.get("needs_human"), "open": a.get("open") or [],
                                   "note": a.get("note")} if a and a.get("total") else None)(
            (run.get("run_metrics") or {}).get("arbitration") or {}),
    }


def _persist_run(thread_id: int, agent_id: str, summary: dict) -> None:
    line = f"[агент {agent_id}] находок: {summary['findings_total']}"
    store.add(thread_id, "assistant", line, {"run_agent": summary})


_PLAT_ATT_CACHE: dict[str, int] = {}


def _platform_attachments(thread_id: int) -> list[int]:
    """Оригиналы локальных вложений — на платформу (`POST /api/attachments`) и их id для прогона.
    Текст вложений по-прежнему едет в контексте; id даёт серверу сам файл для рецептов Data Plane.
    Старый сервер без ручки — молча отступаем к прежнему поведению (контекст уже содержит текст)."""
    import os as _os
    try:
        rows = db.q("SELECT id, name FROM attachments WHERE thread_id=? AND scope=? ORDER BY id",
                    (thread_id, store.область()))
    except Exception:  # noqa: BLE001 — нет таблицы/БД — работаем без оригиналов
        return []
    if not rows:
        return []
    кат = str(config.DATA_DIR / "attachments")
    if not _os.path.isdir(кат):
        return []
    файлы: dict[int, tuple[str, str]] = {}
    for имя in _os.listdir(кат):
        if "_" not in имя:
            continue
        голова, хвост = имя.split("_", 1)
        if голова.isdigit():
            файлы[int(голова)] = (хвост, _os.path.join(кат, имя))
    ids: list[int] = []
    for row in rows:
        aid = int(row["id"])
        if aid not in файлы:
            continue
        имя_файла, путь = файлы[aid]
        try:
            st = _os.stat(путь)
            ключ = f"{store.область()}:{thread_id}:{aid}:{st.st_size}:{st.st_mtime_ns}"
        except OSError:
            continue
        плат_id = _PLAT_ATT_CACHE.get(ключ)
        if not плат_id:
            try:
                with open(путь, "rb") as f:
                    raw = f.read()
                отв = abop.upload_attachment(row.get("name") or имя_файла, raw)
            except Exception:  # noqa: BLE001 — недоступный/старый сервер: текст в контексте остаётся
                continue
            if not (isinstance(отв, dict) and отв.get("ok") and отв.get("id")):
                continue
            try:
                плат_id = int(отв["id"])
            except (TypeError, ValueError):
                continue
            _PLAT_ATT_CACHE[ключ] = плат_id
            if len(_PLAT_ATT_CACHE) > 256:
                _PLAT_ATT_CACHE.clear()
        ids.append(плат_id)
    return ids


def _run_context(thread_id: int, body: "RunAgentIn") -> str:
    ctx = (body.context or "").strip()
    if not ctx:
        ctx = store.last_user_text(thread_id)
    att = _attach_context(thread_id, ctx)
    return (att + ctx).strip()


@router.post("/threads/{thread_id}/run-agent")
def run_agent(thread_id: int, body: RunAgentIn) -> dict:
    """Запуск реального ABOP-агента из чата — ЧЕРЕЗ ОЧЕРЕДЬ (гейт масштабирования): ABOP отвечает 202
    с job_id, UI поллит /run-job/{job_id}; долгого HTTP-запроса больше нет, второй запуск того же
    пользователя ждёт в очереди, а не конкурирует. Старый ABOP (201 сразу) обрабатывается как раньше."""
    full_ctx = _run_context(thread_id, body)
    вложения_ид = _platform_attachments(thread_id)
    try:
        if вложения_ид:
            r = abop.run_async(agent_id=body.agent_id, context=full_ctx, no_cache=body.no_cache,
                               deliver=body.deliver, scope=body.scope,
                               attachments=вложения_ид,
                               **({"column_choices": body.column_choices} if body.column_quiz else {}))
        else:
            r = abop.run_async(agent_id=body.agent_id, context=full_ctx, no_cache=body.no_cache,
                               deliver=body.deliver, scope=body.scope)
    except abop.AbopError as e:
        return {"ok": False, "error": str(e)}
    if isinstance(r, dict) and r.get("column_question"):
        return r
    if isinstance(r, dict) and r.get("done"):
        summary = _run_summary(body.agent_id, r["run"])
        _persist_run(thread_id, body.agent_id, summary)
        return {"ok": True, "done": True, "run": summary}
    if r.get("job_id"):
        # запоминаем задание: даже если опрос оборвётся, результат доедет в чат при следующем открытии
        db.run("INSERT OR REPLACE INTO pending_runs (job_id, thread_id, agent_id, scope, created_at) "
               "VALUES (?,?,?,?,?)",
               (str(r["job_id"]), thread_id, body.agent_id, store.область(), db.now()))
    return {"ok": True, "done": False, "job_id": r.get("job_id"), "status": r.get("status"),
            "position": r.get("position"), "deduped": bool(r.get("deduped"))}


# Короткий кэш ответа на опрос: два окна десктопа (или забытая вкладка ожидания) опрашивают одно и
# то же задание каждые 2.5 с, и каждый опрос занимал поток сайдкара на время сетевого запроса к
# ABOP. 05.10 стресс-тест показал цену: пока в фоне крутился лишний опрос, запрос на ЗАПУСК прогона
# не доходил до сервера вовсе; после его остановки тот же запрос прошёл за 0.6 с. Ответ статуса
# живёт секунду — этого хватает, чтобы лишние опросы не стучались в сеть, и не хватает, чтобы
# человек заметил задержку.
_JOB_CACHE: dict[str, tuple[float, dict]] = {}
_JOB_TTL = 1.0


@router.get("/threads/{thread_id}/run-job/{job_id}")
def run_job_status(thread_id: int, job_id: str, agent_id: str = "") -> dict:
    """Один шаг поллинга. done → карточка сохраняется в тред и возвращается run; failed/cancelled → ошибка."""
    import time as _t
    _c = _JOB_CACHE.get(job_id)
    if _c and (_t.time() - _c[0]) < _JOB_TTL and not (_c[1] or {}).get("done"):
        return _c[1]
    try:
        j = abop.run_job(job_id)
    except abop.AbopError as e:
        return {"ok": False, "error": str(e)}
    st = j.get("status")
    if st == "done" and j.get("run"):
        aid = agent_id or j.get("agent_id") or ""
        summary = _run_summary(aid, j["run"])
        _persist_run(thread_id, aid, summary)
        db.run("DELETE FROM pending_runs WHERE job_id=?", (job_id,))
        return {"ok": True, "done": True, "run": summary}
    if st in ("failed", "cancelled"):
        db.run("DELETE FROM pending_runs WHERE job_id=?", (job_id,))
        return {"ok": False, "done": True, "status": st, "error": j.get("error") or ("прогон отменён" if st == "cancelled" else "прогон не выполнен"),
                "объяснение": j.get("объяснение") or ""}
    out = {"ok": True, "done": False, "status": st, "position": j.get("position") or 0,
           "progress": j.get("progress"), "объяснение": j.get("объяснение") or ""}
    _JOB_CACHE[job_id] = (_t.time(), out)
    # Кэш не должен расти бесконечно: заданий за день бывает много, а нужен только последний десяток.
    if len(_JOB_CACHE) > 64:
        for k in sorted(_JOB_CACHE, key=lambda x: _JOB_CACHE[x][0])[:32]:
            _JOB_CACHE.pop(k, None)
    return out


@router.get("/threads/{thread_id}/catchup")
def catchup(thread_id: int) -> dict:
    """Догнать прогоны, чей опрос оборвался: дописать готовые карточки, сообщить о ещё идущих.
    Вызывается при открытии чата — без этого результат пропадал вместе с закрытой вкладкой."""
    rows = db.q("SELECT job_id, agent_id FROM pending_runs WHERE thread_id=? AND scope=? ORDER BY created_at",
                (thread_id, store.область()))
    added, running = 0, []
    for r in rows:
        try:
            j = abop.run_job(r["job_id"])
        except abop.AbopError:
            continue                      # сервер недоступен — задание останется в очереди догона
        st = j.get("status")
        if st == "done" and j.get("run"):
            _persist_run(thread_id, r["agent_id"] or j.get("agent_id") or "", _run_summary(r["agent_id"], j["run"]))
            db.run("DELETE FROM pending_runs WHERE job_id=?", (r["job_id"],))
            added += 1
        elif st in ("failed", "cancelled"):
            db.run("DELETE FROM pending_runs WHERE job_id=?", (r["job_id"],))
        else:
            running.append({"job_id": r["job_id"], "agent_id": r["agent_id"], "status": st})
    return {"ok": True, "added": added, "running": running}


@router.post("/threads/{thread_id}/run-job/{job_id}/cancel")
def run_job_cancel(thread_id: int, job_id: str) -> dict:
    try:
        return {"ok": True, **(abop.cancel_job(job_id) or {})}
    except abop.AbopError as e:
        return {"ok": False, "error": str(e)}


# ── скиллы для UI: тянем из ABOP (единый каталог навыков), локальные — как fallback ──
@router.get("/skills")
def skills() -> list[dict]:
    try:
        items = abop.skills()
        out = []
        for s in items:
            sid = s.get("id") or s.get("slug") or s.get("name")
            if not sid:
                continue
            title = s.get("title") or sid                      # русское название навыка
            hint = s.get("short") or s.get("summary") or s.get("description") or ""
            out.append({"id": sid, "title": title, "hint": hint})
        if out:
            return out
    except abop.AbopError:
        pass
    return [{"id": k, "hint": v} for k, v in SKILLS.items()]


# ── треды ──
@router.get("/threads")
def list_threads() -> list[dict]:
    """Список чатов. У вошедшего — с сервера: та же история на любой машине."""
    try:
        return store.threads()
    except abop.AbopError as e:
        raise HTTPException(e.status if 400 <= e.status < 600 else 502, e.detail) from None


@router.post("/threads")
def create_thread(body: ThreadIn) -> dict:
    try:
        return store.create(body.title, body.profile, body.skills)
    except abop.AbopError as e:
        raise HTTPException(e.status if 400 <= e.status < 600 else 502, e.detail) from None


@router.delete("/threads/{thread_id}")
def delete_thread(thread_id: int) -> dict:
    try:
        store.delete(thread_id)
    except abop.AbopError as e:
        raise HTTPException(e.status if 400 <= e.status < 600 else 502, e.detail) from None
    db.run("DELETE FROM attachments WHERE thread_id=? AND scope=?", (thread_id, store.область()))
    db.run("DELETE FROM pending_runs WHERE thread_id=? AND scope=?", (thread_id, store.область()))
    return {"ok": True}


@router.get("/threads/{thread_id}/messages")
def messages(thread_id: int) -> list[dict]:
    try:
        return store.messages(thread_id)
    except abop.AbopError as e:
        raise HTTPException(e.status if 400 <= e.status < 600 else 502, e.detail) from None


@router.post("/threads/{thread_id}/note")
def add_note(thread_id: int, body: NoteIn) -> dict:
    """Сохранить служебное сообщение ассистента (карточка цепочки/решения/уведомление) в историю треда."""
    try:
        if not store.thread(thread_id):
            return {"ok": False, "error": "no_thread"}
        return {"ok": True, "id": store.add(thread_id, "assistant", body.content or "", body.meta or {})}
    except abop.AbopError as e:
        return {"ok": False, "error": e.detail}


@router.patch("/threads/{thread_id}")
def update_thread(thread_id: int, body: ThreadIn) -> dict:
    try:
        store.patch(thread_id, title=body.title, profile=body.profile, skills=body.skills,
                    favorite=int(body.favorite))
    except abop.AbopError as e:
        raise HTTPException(e.status if 400 <= e.status < 600 else 502, e.detail) from None
    return {"ok": True}


@router.post("/threads/{thread_id}/autotitle")
def autotitle(thread_id: int) -> dict:
    """Авто-название темы по первым репликам (короткий вызов модели)."""
    msgs = store.first_user_texts(thread_id, 2)
    if not msgs:
        return {"ok": False, "error": "empty"}
    seed = "\n".join(msgs)[:800]
    try:
        r = abop.chat(
            prompt=f"Придумай короткое название темы чата (3-5 слов, без кавычек и точки) по началу диалога:\n{seed}",
            system="Верни ТОЛЬКО название, без пояснений.", max_tokens=30)
    except abop.AbopError:
        return {"ok": False, "error": "abop"}
    title = (r.get("text", "") or "").strip().strip('"').splitlines()[0][:60] or "Новый чат"
    store.rename(thread_id, title)
    return {"ok": True, "title": title}


# ── вложения → полный текст в контекст диалога (локально, без курсового RAG-шлюза) ──
@router.post("/threads/{thread_id}/attach")
def attach(thread_id: int, body: AttachIn) -> dict:
    """Прикрепить документ к треду. Полный текст СОХРАНЯЕТСЯ и идёт в контекст диалога (как в обычных
    чатах — модель «видит» файл сразу). Хранение локальное (SQLite сайдкара)."""
    full = _чистый("\n\n".join(body.documents))
    chars = len(full)
    aid = db.run("INSERT INTO attachments(thread_id,name,chars,chunks,content,scope,created_at) "
                 "VALUES(?,?,?,?,?,?,?)",
                 (thread_id, body.name, chars, 0, full, store.область(), db.now()))
    return {"ok": True, "id": aid, "indexed": 0, "name": body.name, "chars": chars}


def _чистый(т: str) -> str:
    """NUL вырезается до записи: контекст вложения уезжает в payload прогона на сервере, а PG
    \x00 не хранит (UntranslatableCharacter валит запуск целиком — 15.12 у Димы любой запуск
    агента падал 500 именно из-за этого). Прочий текст не трогаем."""
    return (т or "").replace("\x00", "")


def _extract_text(name: str, raw: bytes) -> str:
    """Извлечь текст из файла по расширению: pdf (pypdf), docx (python-docx), xlsx (openpyxl),
    xls (xlrd — старый BIFF, выгрузки 1С), txt/md/csv/json — как текст. Неизвестное — попытка
    decode. Ошибки не глушим молча."""
    import io
    ext = (name.rsplit(".", 1)[-1] if "." in name else "").lower()
    if ext == "pdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw))
        return _чистый("\n".join((p.extract_text() or "") for p in reader.pages).strip())
    if ext == "docx":
        from docx import Document
        doc = Document(io.BytesIO(raw))
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for t in doc.tables:  # текст из таблиц Word
            for row in t.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        return _чистый("\n".join(parts).strip())
    if ext == "xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets:
            out.append(f"[Лист: {ws.title}]")
            for row in ws.iter_rows(values_only=True):
                cells = [str(c) for c in row if c is not None]
                if cells:
                    out.append(" | ".join(cells))
        return _чистый("\n".join(out).strip())
    if ext == "xls":
        # Старый .xls (BIFF, Excel 97–2003): выгрузки 1С и «сохранить как книгу Excel 97» — не zip,
        # openpyxl его не читает, а ветка «как текст» видела NUL и отвергала файл (жалоба 22.12).
        import xlrd
        wb = xlrd.open_workbook(file_contents=raw)
        out = []
        for ws in wb.sheets():
            out.append(f"[Лист: {ws.name}]")
            for r in range(ws.nrows):
                cells = []
                for cell in ws.row(r):
                    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                        continue
                    v = cell.value
                    if cell.ctype == xlrd.XL_CELL_NUMBER and float(v).is_integer():
                        v = int(v)                       # 10.0 → «10», как в xlsx-ветке
                    elif cell.ctype == xlrd.XL_CELL_DATE:
                        try:
                            v = xlrd.xldate_as_datetime(v, wb.datemode).strftime("%Y-%m-%d")
                        except Exception:  # noqa: BLE001 — дата не распозналась: оставить как есть
                            pass
                    cells.append(str(v))
                if cells:
                    out.append(" | ".join(cells))
        return _чистый("\n".join(out).strip())
    # текстовые форматы. UTF-16 (выгрузки 1С, «текст Юникод» из Excel — начинаются с BOM
    # \xff\xfe) раньше падали в utf-8-replace: мусор с NUL уезжал в контекст и ронял запись
    # прогона на сервере. Бинарник без текстового слоя честно отвергаем, а не тащим мусором.
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return _чистый(raw.decode("utf-16", "replace").strip())
    if b"\x00" in raw[:4096]:
        raise ValueError("файл похож на бинарный без текстового слоя — конвертируйте в pdf/docx/xlsx или txt")
    return _чистый(raw.decode("utf-8", "replace").strip())


@router.get("/threads/{thread_id}/files/{att_id}/raw")
def file_raw(thread_id: int, att_id: int):
    """FR-15: исходный бинарь вложения (base64) — для проведения в первичку.
    Нет кэша (старое вложение до FR-15) — честный 404 с словами, не пустышка."""
    import os as _os, base64 as _b64
    кат = str(config.DATA_DIR / "attachments")
    if _os.path.isdir(кат):
        for имя in _os.listdir(кат):
            if имя.startswith(str(att_id) + "_"):
                with open(_os.path.join(кат, имя), "rb") as f:
                    return {"id": att_id, "name": имя.split("_", 1)[1], "data_b64": _b64.b64encode(f.read()).decode()}
    return JSONResponse({"error": "оригинал не сохранён (вложение прикреплено до FR-15) — "
                                  "прикрепите файл заново", "status": 404}, status_code=404)


@router.post("/threads/{thread_id}/intake-pervichka")
def intake_pervichka(thread_id: int, body: AttachFileIn):
    """FR-15: вложение чата — в конвейер первички (мост «файл в чате ≠ документ в данных»).
    Файл уходит на ABOP /api/pervichka/intake; тип определят правила, поля — якоря.
    Возвращает что принял конвейер — карточка в чате показывает это словами."""
    try:
        р = abop._req("POST", "/api/pervichka/intake", {
            "имя": body.name, "data_b64": body.data_b64,
            "организация": str(getattr(body, "организация", "") or "")}, timeout=60)
        return р
    except abop.AbopError as e:
        return {"ok": False, "error": e.detail, "status": e.status}


@router.post("/threads/{thread_id}/attach-file")
def attach_file(thread_id: int, body: AttachFileIn) -> dict:
    """Прикрепить БИНАРНЫЙ файл (pdf/docx/xlsx): сайдкар извлекает текст и кладёт его в КОНТЕКСТ
    диалога — модель видит содержимое целиком, в пределах бюджета (`_ATTACH_BUDGET`).

    Вектаризации здесь нет и не обещается. Это два разных сценария, и раньше они были смешаны в
    словах: вложение в контекст — это «посмотри на этот файл сейчас», а база знаний — «помни это
    и находи поиском потом». Второй живёт на платформе (`/api/me/kb`, коллекция sLAVA по `sub`) и
    заводится отдельно. Поля `chunks` и `indexed` остаются нулями именно поэтому.
    """
    import base64
    try:
        raw = base64.b64decode(body.data_b64)
        text = _extract_text(body.name, raw)
    except Exception as e:  # noqa: BLE001 — вернуть понятную ошибку, не 500
        return {"ok": False, "error": f"не удалось извлечь текст: {type(e).__name__}: {e}"}
    if not text:
        return {"ok": False, "error": "в файле не найден текстовый слой (возможно скан — нужен OCR)"}
    aid = db.run("INSERT INTO attachments(thread_id,name,chars,chunks,content,scope,created_at) "
                 "VALUES(?,?,?,?,?,?,?)",
                 (thread_id, body.name, len(text), 0, text, store.область(), db.now()))
    # FR-15: оригинал — в файл-кэш сайдкара. Конвейеру первички нужен ИСХОДНЫЙ файл
    # (тип по правилам, поля по якорям, хеш-дедуп), а не извлечённый текст: текст —
    # это уже интерпретация, повторная интерпретация интерпретации теряет документ.
    import os as _os, re as _re
    try:
        кат = str(config.DATA_DIR / "attachments")
        _os.makedirs(кат, exist_ok=True)
        без_опасного = _re.sub(r"[^0-9A-Za-zА-Яа-я._-]", "_", body.name)[:100]
        путь = _os.path.join(кат, f"{aid}_{без_опасного}")
        with open(путь, "wb") as f:
            f.write(raw)
    except Exception:  # noqa: BLE001 — кэш не критичен: контекст уже записан
        путь = ""
    signals = None
    if body.name.lower().endswith((".xls", ".xlsx")):
        header = " ".join(text[:4096].lower().replace("ё", "е").replace("_", " ").split())
        signals = [kind for kind, terms in (
            ("card", ("период", "документ", "аналитика дт", "аналитика кт")),
            ("balance", ("дебет | кредит | дебет | кредит | дебет | кредит",)),
        ) if all(term in header for term in terms)]
        if "вид движения" in header and ("наименование" in header or "статья ддс" in header):
            signals.append("articles")
        if ("дата" in header and ("вид операции" in header or "тип операции" in header)
                and any(k in header for k in ("банковский счет", "расчетный счет", "счет организации"))):
            signals.append("bank")
    return {"ok": True, "id": aid, "indexed": 0, "name": body.name, "chars": len(text),
            "raw_cached": bool(путь), "original_missing": not bool(путь), "signals": signals}


@router.get("/threads/{thread_id}/files")
def files(thread_id: int) -> list[dict]:
    """Вложения треда — чтобы видеть, что сейчас в контексте разговора.

    Не база знаний: ничего не векторизуется (см. `attach_file`). `chunks` всегда 0 — поле
    осталось от замысла RAG и сохранено, чтобы не ломать формат ответа клиенту.
    """
    return db.q("SELECT id,name,chars,chunks,created_at FROM attachments "
                "WHERE thread_id=? AND scope=? ORDER BY id DESC",
                (thread_id, store.область()))


@router.delete("/threads/{thread_id}/files/{att_id}")
def del_file(thread_id: int, att_id: int) -> dict:
    # Убираем из контекста разговора. Векторных чанков у этого вложения нет — его никогда не
    # индексировали (прежний комментарий про TTL в Qdrant остался от замысла RAG и вводил в
    # заблуждение: искать там было нечего).
    db.run("DELETE FROM attachments WHERE id=? AND thread_id=? AND scope=?",
           (att_id, thread_id, store.область()))
    return {"ok": True}


@router.get("/agent-roles")
def agent_roles() -> list[dict]:
    return [{"id": k, "name": v[0], "brief": v[1], "default": k in DEFAULT_ROLES}
            for k, v in ROLE_PRESETS.items()]


# ── экспорт треда в файл в «Загрузки» (md/docx/xlsx; pdf делает Electron) ──
class MetaIn(BaseModel):
    meta: dict = {}


@router.patch("/threads/{thread_id}/messages/{message_id}/meta")
def patch_message_meta(thread_id: int, message_id: int, body: MetaIn):
    """Дописать поля в meta сообщения (карточка прогона): решение по заявке, номер созданной задачи.
    Без этого решение жило только в памяти вкладки: после переоткрытия чата кнопка «Подтвердить»
    снова была активна, а ссылка на заведённую задачу исчезала."""
    try:
        meta = store.set_meta(thread_id, message_id, body.meta or {})
    except abop.AbopError as e:
        raise HTTPException(e.status if 400 <= e.status < 600 else 502, e.detail) from None
    if not meta:
        raise HTTPException(404, "нет такого сообщения")
    return {"ok": True, "meta": meta}


def _run_text(meta: dict) -> str:
    """Текст карточки прогона для выгрузки: находки, доставка, решение по подтверждению.
    Без этого в Word и Excel уезжала строка вида «[агент X] находок: 12» вместо самих находок."""
    ra = (meta or {}).get("run_agent") or {}
    pr = (meta or {}).get("pipeline_result") or {}
    parts: list[str] = []
    if ra:
        head = ra.get("agent_name") or ra.get("agent_id") or "агент"
        v = ra.get("verdict") or {}
        parts.append("Агент: %s%s" % (head, " — пройден" if v.get("ok") else (" — есть замечания" if v else "")))
        fnd = ra.get("findings") or []
        total = ra.get("findings_total") or len(fnd)
        if fnd:
            parts.append("Находки (%d из %d):" % (len(fnd), total))
            parts += ["  - " + str(f).strip() for f in fnd]
        for d in ra.get("delivery") or []:
            mode = {"awaiting_hitl": "ждёт подтверждения", "real": "отправлено",
                    "dry_run": "черновик", "denied": "доступ закрыт"}.get(d.get("mode"), d.get("mode") or "")
            parts.append("Доставка: %s%s — %s" % (d.get("channel") or "", (" → " + d["to"]) if d.get("to") else "", mode))
        if ra.get("hitl_done"):
            parts.append("Решение: %s" % ("подтверждено" if ra["hitl_done"] == "approve" else "отклонено"))
        for r in (ra.get("cmd_results") or {}).values():
            parts.append("Результат: %s%s" % (r.get("text") or "", (" · " + r["url"]) if r.get("url") else ""))
        if ra.get("run_id"):
            parts.append("Прогон: %s" % ra["run_id"])
    for st in (pr.get("steps") or []):
        parts.append("Шаг «%s»: %s" % (st.get("agent_name") or st.get("agent_id") or "", str(st.get("text") or "").strip()[:2000]))
    return "\n".join(parts)


def _export_text(m: dict) -> str:
    """Сообщение для выгрузки: обычный текст, а для карточки прогона — её содержимое."""
    try:
        meta = json.loads(m["meta"] or "{}")
    except Exception:  # noqa: BLE001
        meta = {}
    body = _run_text(meta)
    return (m["content"] + ("\n\n" + body if body else "")) if body else m["content"]


@router.post("/threads/{thread_id}/export")
def export_thread(thread_id: int, body: ExportIn) -> dict:
    th = store.thread(thread_id)
    if not th:
        return {"ok": False, "error": "no_thread"}
    title = th.get("title") or "chat"
    msgs = store.messages(thread_id)
    base, out, fmt = _safe(title), _downloads(), body.format.lower()
    try:
        if fmt == "md":
            p = out / (base + ".md")
            lines = [f"# {title}\n"]
            for m in msgs:
                who = "🧑 Вы" if m["role"] == "user" else "🤖 Ассистент"
                lines.append(f"\n## {who}\n\n{_export_text(m)}\n")
            p.write_text("\n".join(lines), encoding="utf-8")
        elif fmt == "docx":
            from docx import Document
            doc = Document()
            doc.add_heading(title, 0)
            for m in msgs:
                doc.add_heading("Вы" if m["role"] == "user" else "Ассистент", level=2)
                doc.add_paragraph(_export_text(m))
            p = out / (base + ".docx")
            doc.save(str(p))
        elif fmt == "xlsx":
            from openpyxl import Workbook
            wb = Workbook()
            ws = wb.active
            ws.title = "chat"
            ws.append(["Роль", "Сообщение", "Модель", "Стоимость ₽"])
            for m in msgs:
                meta = m.get("meta") or {}
                ws.append([m["role"], _export_text(m), meta.get("model", ""), meta.get("cost_rub", "")])
            p = out / (base + ".xlsx")
            wb.save(str(p))
        else:
            return {"ok": False, "error": "bad_format"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}
    return {"ok": True, "path": str(p)}


# ── отправка сообщения ──
@router.post("/threads/{thread_id}/send")
def send(thread_id: int, body: SendIn) -> dict:
    th = store.thread(thread_id)
    if not th:
        return {"ok": False, "error": "no_thread"}
    profile = th.get("profile") or "standard"
    skills = list(th.get("skills") or [])
    store.add(thread_id, "user", body.prompt)

    # контекст из вложений: полный текст файла (модель ВИДИТ файл) + история + вопрос
    # личная база — только если человек выбрал её источником (чекбокс «КБ» в композере)
    kb, kb_n = _kb_block(body.prompt) if "kb" in (body.sources or []) else ("", 0)
    prompt = _build_prompt(thread_id, body.prompt, body.context, kb)
    try:
        res = abop.chat(prompt=prompt, profile=profile, system=_system_for(skills, body.persona), max_tokens=1500)
    except abop.AbopError as e:
        return {"ok": False, "error": str(e)}

    text, cmd = _strip_work_cmd(res.get("text", ""))
    meta = {"model": res.get("model"),
            "input_tokens": res.get("input_tokens"), "output_tokens": res.get("output_tokens")}
    if kb_n:
        meta["kb_chunks"] = kb_n
    if cmd:
        meta["work_hint"] = {"task": (body.prompt or "").strip()[:2000], "kind": cmd}
    mid = store.add(thread_id, "assistant", text, meta)
    return {"ok": True, "id": mid, "content": text, "meta": meta}


def _sse(d: dict) -> str:
    return "data: " + json.dumps(d, ensure_ascii=False) + "\n\n"


# Символов вложений в контекст. Влезает — файл идёт ЦЕЛИКОМ; не влезает — голова каждого файла.
# Семантического поиска по вложению в свободном чате нет: он живёт в Data Plane для агентных
# прогонов, где у документа есть предмет и рецепт, а не «просто файл».
_ATTACH_BUDGET = 100000    # было 24000 (слово владельца 22.12: «подними»)


def _attach_context(thread_id: int, user_prompt: str) -> str:
    """Контекст из прикреплённых файлов: полный текст в пределах бюджета — модель ВИДИТ файл сразу.

    Что происходит с большим файлом: кладётся ГОЛОВА каждого вложения, и это сказано в самом
    тексте контекста («фрагмент»). Прежняя формулировка обещала «релевантные чанки из RAG» —
    такого здесь нет, и обещание в комментарии хуже отсутствия: по нему читают код.
    """
    atts = db.q("SELECT name,content,chars FROM attachments WHERE thread_id=? AND scope=? ORDER BY id",
                (thread_id, store.область()))
    if not atts:
        return ""
    total = sum(a["chars"] for a in atts)
    parts = []
    if total <= _ATTACH_BUDGET:
        # всё влезает — кладём документы ЦЕЛИКОМ (полный контекст)
        for a in atts:
            if a["content"]:
                parts.append(f"=== ФАЙЛ: {a['name']} ===\n{_чистый(a['content'])}")
    else:
        # не влезает — начало каждого файла (бюджет символов). Семантический RAG вынесен в ABOP
        # Data Plane для агентных прогонов; в свободном чате кладём голову документов.
        per = max(1500, _ATTACH_BUDGET // (len(atts) + 1))
        for a in atts:
            if a["content"]:
                # _чистый: вложения, сохранённые ДО санитайзера, уже несут NUL — PG прогона его
                # не примет, и запуск упадёт 500 на старой записи (чистим на чтении, без миграций)
                head = _чистый(a["content"])[:per]
                parts.append(f"=== ФАЙЛ: {a['name']} (фрагмент) ===\n{head}")
    return ("ПРИЛОЖЕННЫЕ ДОКУМЕНТЫ (используй их при ответе):\n" + "\n\n".join(parts) + "\n\n") if parts else ""


def _kb_block(q: str) -> tuple[str, int]:
    """Куски личной базы по тексту поручения: (блок для промпта, сколько кусков).

    Оговорка та же, что у агентных прогонов (server/personal_kb.блок_для_промпта): личное
    годится, чтобы сформулировать и составить; считать, сверять и утверждать по нему нельзя.
    Пустой блок — не ошибка (пусто/отказ/не выбрано): чат работает как без него.
    """
    з = (q or "").strip()
    if not з:
        return "", 0
    try:
        куски = (abop.kb_search(з) or {}).get("куски") or []
    except abop.AbopError:
        return "", 0
    if not куски:
        return "", 0
    тело = "\n---\n".join("[%s] %s" % (к.get("документ") or "личная заметка", str(к.get("текст") or "")[:800])
                          for к in куски[:6])
    блок = ("=== ЛИЧНОЕ ПРОСТРАНСТВО ПОЛЬЗОВАТЕЛЯ (его материалы, найдены поиском по запросу) ===\n"
            "Это личные материалы человека, а не данные учётных систем. Опираться на них можно, "
            "чтобы сформулировать, составить или предложить; считать, сверять и утверждать по ним "
            "нельзя. Ссылаясь, называй документ в квадратных скобках.\n" + тело)
    return блок, min(len(куски), 6)


def _build_prompt(thread_id: int, user_prompt: str, context: str = "", kb: str = "") -> str:
    """Контекст поручения + личная база (если выбрана) + вложения + история + текущий вопрос."""
    ctx = _attach_context(thread_id, user_prompt)
    hist = _history(thread_id)
    # контекст поручения (клиент/период/источники из композера) — первым: определяет предмет разговора
    pre = f"Контекст поручения:\n{context.strip()}\n\n" if context and context.strip() else ""
    return pre + (kb + "\n\n" if kb else "") + ctx + (f"История:\n{hist}\n\n" if hist else "") + f"Ты: {user_prompt}"


# ── НАСТОЯЩИЙ стриминг: проксируем SSE-дельты от ABOP /api/chat/stream (токены по мере генерации).
#    Пользователь видит ответ как в обычных чатах — печать в реальном времени. ──
@router.post("/threads/{thread_id}/send-stream")
def send_stream(thread_id: int, body: SendIn) -> StreamingResponse:
    # Шапку чата читаем ДО генератора: ошибка хранилища должна дойти как событие стрима, а не как
    # оборванное соединение на первом токене.
    try:
        th = store.thread(thread_id)
        th_err = ""
    except abop.AbopError as e:
        th, th_err = None, e.detail

    def gen():
        if th_err:
            yield _sse({"error": th_err}); return
        if not th:
            yield _sse({"error": "no_thread"}); return
        if not auth.token():
            yield _sse({"error": "auth_required"}); return
        profile = th.get("profile") or "standard"
        skills = list(th.get("skills") or [])
        store.add(thread_id, "user", body.prompt)
        kb, kb_n = _kb_block(body.prompt) if "kb" in (body.sources or []) else ("", 0)
        prompt = _build_prompt(thread_id, body.prompt, body.context, kb)
        full, meta = "", {}
        try:
            for ev in abop.chat_stream(prompt=prompt, profile=profile, system=_system_for(skills, body.persona), deep=body.deep,
                                       skills=skills, tools=body.tools,
                                       **({"auto_question": body.prompt} if body.auto_tools and not body.tools else {})):
                if ev.get("tool_start") or ev.get("tool_done"):
                    # инструмент чата: событие дальше как есть, журнал — в meta ответа (цикл — на платформе)
                    if ev.get("tool_done"):
                        meta.setdefault("tools", []).append(ev["tool_done"])
                    yield _sse(ev)
                elif ev.get("delta"):
                    full += ev["delta"]
                    yield _sse({"delta": ev["delta"]})
                elif ev.get("done"):
                    meta["model"] = ev.get("model")
                    # «length» — ответ оборван по лимиту длины: чат подпишет это, а не примет за полный ответ.
                    if ev.get("finish_reason") and ev.get("finish_reason") != "stop":
                        meta["finish_reason"] = ev["finish_reason"]
                    if kb_n:
                        meta["kb_chunks"] = kb_n   # сколько кусков личного влилось в промпт
                elif ev.get("error"):
                    yield _sse({"error": ev["error"]})
        except abop.AbopError as e:
            yield _sse({"error": str(e)})
        if full:
            clean, cmd = _strip_work_cmd(full)
            if cmd:
                meta["work_hint"] = {"task": (body.prompt or "").strip()[:2000], "kind": cmd}
            store.add(thread_id, "assistant", clean or full, meta)
        yield _sse({"done": True, "meta": meta})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})


def _catalog_system(a: dict) -> str:
    """system-prompt агента из каталога (методика в полях)."""
    parts = [f"Ты — {a['name']}."]
    if a.get("description"):
        parts.append(a["description"])
    if a.get("steps"):
        parts.append("Методика (шаги):\n" + a["steps"])
    if a.get("dod"):
        parts.append("Definition of Done:\n" + a["dod"])
    if a.get("antipatterns"):
        parts.append("Избегай (анти-паттерны):\n" + a["antipatterns"])
    hints = [f"[{s}] {SKILLS[s]}" for s in (a.get("skills") or "").split(",") if s in SKILLS]
    if hints:
        parts.append("Методики-скиллы:\n" + "\n".join(hints))
    return "\n\n".join(parts)


# ── мультиагенты: каталог (agent_ids) ИЛИ быстрые роли (roles), цепочкой в текущий тред ──
@router.post("/threads/{thread_id}/agents")
def agents(thread_id: int, body: AgentsIn) -> dict:
    # specs: список (имя, system) — из каталога приоритетно, иначе из пресетов
    specs = []
    if body.agent_ids:
        for aid in body.agent_ids:
            rows = db.q("SELECT name,description,skills,steps,dod,antipatterns FROM agents WHERE id=?", (aid,))
            if rows:
                specs.append((rows[0]["name"], _catalog_system(rows[0])))
    if not specs:
        roles = [r for r in (body.roles or DEFAULT_ROLES) if r in ROLE_PRESETS] or DEFAULT_ROLES
        specs = [(ROLE_PRESETS[r][0], f"Ты — {ROLE_PRESETS[r][0]}. {ROLE_PRESETS[r][1]}") for r in roles]
    names = ", ".join(n for n, _ in specs)
    store.add(thread_id, "user", f"[агенты: {names}] {body.task}")
    outputs, prior = [], ""
    try:
        for name, system in specs:
            prefix = ("Наработки предыдущих ролей:\n" + prior) if prior else ""
            r = abop.chat(prompt=f"Задача: {body.task}\n\n{prefix}", system=system, max_tokens=1200)
            t = r.get("text", "")
            outputs.append(f"### {name}\n{t}")
            prior += f"\n[{name}]: {t}\n"
    except abop.AbopError as e:
        return {"ok": False, "error": str(e)}
    combined = "\n\n".join(outputs)
    mid = store.add(thread_id, "assistant", combined, {"agents": names})
    return {"ok": True, "id": mid, "content": combined}

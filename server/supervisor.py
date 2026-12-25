# -*- coding: utf-8 -*-
"""Супервайзер отдела (шаг 5 «Отделов агентов», docs/OTDELY_AGENTOV.md §4; ADR-083).

ЧЬЯ СУЩНОСТЬ — главный вопрос шага, и ответ здесь: **системный по рождению, пользовательский
по жизни**. Роль «Супервайзер отдела» сеется в ростер каждой рабочей семьи из кода; агент
создаётся платформой автоматически, когда отделу отдают первую задачу. Дальше он живёт как
ЛЮБОЙ агент: версии, Пересмотр, паспорт, аудит назначения (шаг 1 проверит «супервайзер без
навыка декомпозиции» ровно как v11), ИКА. Настроить его — может методолог/владелец; системное —
только рождение и несменяемая роль. Чисто системный оркестратор против архитектуры (не виден во
Флоте, не настраивается, не проверяется аудитом); чисто пользовательский делает отдел безнадзорным,
пока его не соберут.

ДЕКОМПОЗИЦИЯ v1 — детерминированная, кодом: план по контрактам навыков отдела (planner.plan)
рассыпается на подзадачи, где ВИД АРТЕФАКТА = produces навыка, а критерии готовности (DoD) —
стандартный набор §4.3 плана. LLM-свобода декомпозиции — рост v2 супервайзера-агента; свободой
пути уже владеет исполнитель. Это одобрено планом: «механика сопоставления написана в
планировщике — применить её к подзадаче в рантайме».

DoD — машинные критерии: прогон завершился ok, выход навыка на доске прогона структурирован,
провенанс несёт прогон. Не вышло за ДВЕ попытки — эскалация человеку (HITL), и это законный
исход, а не сбой.
"""
from __future__ import annotations

import asyncio

from . import agent_store, audit_store, blackboard, dept_tasks, planner, run_bus, run_queue
from .config import settings
from .observability import current_trace_id

# DoD по умолчанию (§4.3 плана): то, что машинно проверяемо в v1.
DOD_ПО_УМОЛЧАНИЮ = [
    "прогон завершился с вердиктом ok",
    "выход навыка структурирован (прошёл схему)",
    "артефакт на доске прогона несёт провенанс (run_id)",
]


async def супервайзер_отдела(отдел: str, actor: str = "система") -> dict:
    """Развёрнутый супервайзер отдела. Нет — создаётся из ростера семьи и сразу deployed.

    Создание пишется в журнал: у каждого супервайзера есть происхождение «рождён системой»,
    и после него он обычный агент — его можно пересматривать, откатывать, аудировать.
    """
    живые = await agent_store.list_for(None, limit=500)
    for a in живые:
        if a.get("family") == отдел and a.get("role") == "supervisor" and a.get("status") == "deployed":
            return a
    from cli import ape
    spec = ape.build_agent_spec(отдел, "supervisor")
    навыки = [s["id"] for s in spec["skills"]]
    граф = {"nodes": [{"id": "n-" + s, "kind": "skill", "skill": s} for s in навыки], "edges": []}
    новая = await agent_store.save(
        name="Супервайзер отдела · " + (spec.get("family_title") or отдел),
        audit_id=f"supervisor-{отдел}", version=await agent_store.next_version(f"supervisor-{отдел}"),
        graph=граф, autonomy_max="A1", created_by=actor,
        family=отдел, role="supervisor", source="authored",
        verification={"verified": True, "mode": "system-seed",
                      "почему": "рождён системой из ростера семьи; живёт как любой агент"})
    await agent_store.set_status(новая["id"], "deployed")
    await audit_store.record(actor, "supervisor.seed", новая["id"], {"отдел": отдел})
    return await agent_store.get(новая["id"]) or новая


async def _агенты_исполнители(отдел: str) -> list[dict]:
    """Развёрнутые агенты отдела БЕЗ супервайзера: он не считает сам (§3 плана).

    list_for отдаёт КРАТКИЕ записи без графа — а декомпозиция и выбор исполнителя смотрят в
    навыки графа. Загружаем полные записи: краткая здесь — пустой каталог и ложная эскалация
    (живой цикл 15.11: «исполнителя под такую задачу в каталоге нет» при живых сверщиках).
    """
    живые = await agent_store.list_for(None, limit=500)
    ид = [a["id"] for a in живые
          if a.get("family") == отдел and a.get("role") != "supervisor"
          and a.get("status") == "deployed"]
    полные = []
    for i in ид:
        полный = await agent_store.get(i)
        if полный and полный.get("status") == "deployed":
            полные.append(полный)
    return полные


def _навыки_агента(a: dict) -> set[str]:
    return {str(n.get("skill") or "") for n in ((a.get("graph") or {}).get("nodes") or [])
            if isinstance(n, dict) and n.get("kind") == "skill" and n.get("skill")}


async def декомпозировать(отдел: str, задача: str, предмет: dict) -> dict:
    """Разложить задачу человека на подзадачи-результаты.

    v1 — детерминированно: план по контрактам навыков ОТДЕЛА (конверт: нет навыка в отделе —
    нет подзадачи). Каждый шаг плана даёт вид артефакта (produces навыка) и критерии DoD.
    Планировщик может отказаться (need_more) — это честный возврат человеку за предметами,
    а не угадывание.
    """
    # Каталог декомпозиции — навыки ЖИВЫХ исполнителей отдела, не весь ростер семьи.
    # Иначе планировщик выберет навык, который отдел декларирует, но в проде не держит:
    # живой цикл 15.11 поймал ровно это — «сверка расхождений» превратилась в budget-forecast,
    # исполнителя нет, эскалация (машина сработала верно, план — нет).
    from cli import ape
    навыки_отдела = sorted({s for a in await _агенты_исполнители(отдел) for s in _навыки_агента(a)})
    каталог = {}
    for sid in навыки_отдела:
        if sid not in ape.SKILLS:
            continue
        каталог[sid] = {"title": ape.SKILLS[sid][0], "short": ape.SKILLS[sid][1],
                        "body": ape.load_skill_body(sid) or "", "inputs": {},
                        "produces": None, "families": [], "mode": "read"}
    план = planner.plan(задача, каталог, entities=set(), slots=set(предмет or {}), max_steps=4)
    if not план.get("ok"):
        return {"ок": False, "почему": план.get("note") or "не хватает предметов — уточните у человека"}
    шаги = [s for s in (план.get("steps") or []) if s.get("skill")]
    if not шаги:
        return {"ок": False, "почему": "планировщик не нашёл ни одного навыка отдела под задачу"}
    подзадачи = []
    for s in шаги:
        produces = ""
        m = каталог.get(s["skill"]) or {}
        подзадачи.append({"вид": produces or m.get("title") or s["skill"],
                          "навык": s["skill"], "критерии": list(DOD_ПО_УМОЛЧАНИЮ)})
    return {"ок": True, "подзадачи": подзадачи}


async def _исполнитель_для(отдел: str, навык: str) -> dict | None:
    """Исполнитель подзадачи: агент отдела, чей граф несёт нужный навык; при нескольких —
    последняя версия. Никто не умеет — None, и это эскалация человеку, а не угадывание."""
    годные = [a for a in await _агенты_исполнители(отдел) if навык in _навыки_агента(a)]
    if not годные:
        return None
    годные.sort(key=lambda a: a.get("version") or 0, reverse=True)
    return годные[0]


def _контекст_подзадачи(текст_задачи: str, предмет: dict, вид: str) -> str:
    """Что исполнитель обязан знать о задаче, которую решает (живой цикл 25.11).

    Без user_context модель видела только структуру предмета и гнала «вообще анализ» по всему,
    что лежит в Data Plane: текст задачи начальника отдела и нужный результат до неё не доезжали.
    Контекст собран из трёх честных источников — текст задачи, предмет, вид результата.
    """
    блоки = []
    if str(текст_задачи or "").strip():
        блоки.append("=== ЗАДАЧА ОТДЕЛА ===\n" + str(текст_задачи).strip())
    предмет_текст = "; ".join(f"{k}: {v}" for k, v in (предмет or {}).items() if str(v or "").strip())
    if предмет_текст:
        блоки.append("=== ПРЕДМЕТ РАБОТЫ ===\n" + предмет_текст)
    if str(вид or "").strip():
        блоки.append("=== НУЖНЫЙ РЕЗУЛЬТАТ ПОДЗАДАЧИ ===\n" + str(вид).strip())
    return "\n\n".join(блоки)


def _data_scope_отдела(предмет: dict) -> dict:
    """Предмет как data_scope прогона — ДОСЛОВНО, без расширения синонимами (живой цикл 25.11).

    Попытка приводить разговорное «клиент» к полям записей («Организация», «Контрагент»)
    обернулась отсечением ВСЕХ данных: имя клиента в задаче набирается свободным текстом и
    не обязано совпадать с представлением в записи — фильтр по несовпавшему имени выкинул
    doc1c целиком, и навыки, читающие только doc1c (rank, root-cause), молча пропустились.
    Адресность клиента доезжает словами — user_context; фильтрация по полям — дело слотов
    с точными значениями (путь чата), а не свободного текста задач отдела.
    """
    return {str(k): str(v) for k, v in (предмет or {}).items() if str(v or "").strip()}


async def запустить_подзадачу(отдел: str, task_id: str, под: dict, предмет: dict,
                              actor: str, actor_sub: str = "") -> dict:
    """Поставить подзадачу в очередь: исполнитель по навыку, предмет — структурой (data_scope)
    плюс текст задачи в контексте — адресность работы доезжает до исполнителя словами тоже.
    `actor_sub` — устойчивый id инициатора (sub из JWT): именем его подменять нельзя (шаг 4 прав).

    P1-8: предмет с ключом «репо» открывает подзадаче СВОЮ рабочую копию (git worktree,
    ветка abop/<подзадача>): два агента в одном репо не затирают файлы друг друга.
    Не открылась — эскалация с причиной: работа «в общем чекауте» молча вернула бы конфликт.
    """
    исп = await _исполнитель_для(отдел, под["навык"])
    if not исп:
        await dept_tasks.обновить_подзадачу(под["id"], статус="эскалация",
                                            причины=["в отделе нет агента с навыком «%s»" % под["навык"]])
        return {"статус": "эскалация", "почему": "нет исполнителя с навыком"}
    задача = await dept_tasks.задача(task_id) or {}
    контекст = _контекст_подзадачи(задача.get("текст") or "", предмет, под.get("вид") or "")
    if под.get("маршрут"):
        from . import dept_chain
        from .rights import gates
        try:
            if (not actor_sub or исп.get("family") != отдел or исп.get("role") == "supervisor"
                    or not (await gates.run_allowed("run_start", actor_sub, исп)).allow):
                raise ValueError("нет права запуска исполнителя")
            if под['маршрут'].get('план') == 'consult':
                from . import dept_consult
                if (not dept_consult.подходит(исп, под['навык'], отдел)
                        or исп['id'] != под['маршрут']['консультация']['исполнитель']):
                    raise ValueError('изменился сценарий консультации')
            контекст += await dept_chain.контекст(под)
        except ValueError as ex:
            await dept_tasks.обновить_подзадачу(под["id"], статус="эскалация", причины=[str(ex)])
            return {"статус": "эскалация", "почему": str(ex)}
    вход = None
    if отдел == "product":
        # Ссылки из методички — не документы, приложенные автором задания.
        вход = {"задача_отдела": task_id, "длина_задания": len(контекст),
                "план": (под.get("маршрут") or {}).get("план")}
        from . import dept_memory
        контекст += await dept_memory.инструкции(отдел, под["навык"])
    репо = str((предмет or {}).get("репо") or (предмет or {}).get("repo") or "").strip()
    if репо:
        from . import worktrees
        try:
            вт = await worktrees.открыть(отдел=отдел, репо=репо, подзадача=под["id"],
                                         задача=task_id,
                                         база=str((предмет or {}).get("база") or (предмет or {}).get("ветка_базы") or "main"),
                                         actor=actor)
            контекст += ("\n\n=== РАБОЧАЯ КОПИЯ РЕПОЗИТОРИЯ ===\n"
                         f"копия: {вт['id']}\nпуть: {вт['путь']}\nветка: {вт['ветка']} (база {вт['база']})\n"
                         "работай ТОЛЬКО в этой папке — у параллельных подзадач свои копии; "
                         "инструменты worktree_files/read/edit/diff адресуют её полем «копия»; "
                         "слияние пройдёт через подтверждение человека")
        except Exception as ex:  # noqa: BLE001 — без своей копии работа в общем чекауте
            await dept_tasks.обновить_подзадачу(под["id"], статус="эскалация",
                                                причины=[f"рабочая копия репо не открылась: {str(ex)[:200]}"])
            return {"статус": "эскалация", "почему": "worktree не открылся"}
    # runner ограничивает весь user_context, включая постановку и методики.
    if под.get("маршрут") and len(контекст) > 100_000:
        причина = "контекст шага больше 100000 знаков — нужен краткий результат"
        await dept_tasks.обновить_подзадачу(под["id"], статус="эскалация", причины=[причина])
        return {"статус": "эскалация", "почему": причина}
    job = await run_queue.enqueue(agent_id=исп["id"], actor=actor, priority=7,
                                 family=str(исп.get("family") or ""),
                                 payload={"contract_audit_id": исп.get("contract_audit_id") or "",
                                          # кэш ОТКЛЮЧЁН осознанно: подзадача с DoD считается заново —
                                          # кэш-хит старого поколения отдаёт неструктурированное
                                          # (живой цикл 15.11) и валит DoD. Переиспользование
                                          # артефактов — слои доски по точному ключу (шаг 4),
                                          # а не кэш прогонов.
                                          "user_context": контекст,
                                          **({"dept_input": вход} if вход else {}),
                                          "deliver_filter": "",
                                          "data_scope": _data_scope_отдела(предмет) or None,
                                          "budget": None, "limits": None,
                                          "actor_sub": actor_sub, "channel": "",
                                          # P0-5: объяснение прогона называет источник правды.
                                          "источник": f"подзадача отдела «{отдел}»",
                                          "trace_id": current_trace_id()})
    await dept_tasks.обновить_подзадачу(под["id"], агент=исп["id"], прогон=job["id"],
                                        попытка=int(под.get("попытка") or 0) + 1, статус="в очереди")
    await run_bus.bus().publish_request(job, current_trace_id())
    return {"статус": "в очереди", "агент": исп["id"], "job_id": job["id"]}


async def проверить_подзадачу(под: dict) -> dict:
    """DoD-проверка подзадачи по её прогону (лениво, при чтении задачи).

    done + вердикт ok + выход навыка структурирован → выполнено. Иначе попытка + 1; есть запас —
    заново в очередь; две исчерпаны — эскалация человеку с причинами. Человек решает: довести
    руками, поправить исполнителя или закрыть задачу — все исходы законны.
    """
    if (под.get('маршрут') or {}).get('план') in ('decision', 'consult') and под['статус'] != 'в очереди':
        return под
    job_id = под.get("прогон") or ""
    if not job_id:
        return под
    job = await run_queue.get(job_id)
    if not job or job.get("status") not in ("done", "failed"):
        return под
    причины: list = []
    if job.get("status") == "failed":
        причины.append("прогон завершился ошибкой: " + str(job.get("error") or "")[:200])
    else:
        run_id = str(job.get("run_id") or "")
        from . import run_store
        full = await run_store.get(run_id) if run_id else None
        выходы = [o for o in ((full or {}).get("skill_outputs") or [])
                  if isinstance(o, dict) and o.get("skill") == под.get("навык")]
        if full is not None and not (full.get("verdict") or {}).get("ok", True):
            причины.append("вердикт прогона с замечаниями")
        if not выходы:
            причины.append("навык подзадачи в прогоне не исполнялся — нет данных под предмет "
                           "или входа (живой цикл 25.11: период предмета вырезал снапшот)")
        elif not any(o.get("structured") for o in выходы):
            причины.append("выход навыка не структурирован — артефакта на доске нет")
        if not причины and под.get("маршрут"):
            from . import dept_chain
            try:
                данные = dept_chain.результат(под, full, проверка=True)
                if под['маршрут'].get('план') == 'consult':
                    from . import dept_consult
                    if (full.get('verdict') or {}).get('ok') is not True:
                        raise ValueError('нет подтверждённого результата консультации')
                    c = под['маршрут']['консультация']
                    if c['отдел'] == 'product':
                        dept_consult.свидетельства(данные['результат'], под['навык'])
                    else:
                        from . import consult_sources
                        consult_sources.проверить(данные['результат'], c['вопрос'], под['маршрут']['факт']['документы'])
                if под['маршрут'].get('план') == 'decision' and (
                        данные.get('вердикт') in ('доработать', 'no-go') or
                        под['навык'] == 'researcher' and под['маршрут'].get('история')):
                    from . import dept_feedback
                    return await dept_feedback.обработать(
                        под, job, данные, (job.get('payload') or {}).get('actor_sub', '')) or под
            except ValueError as ex:
                причины.append(str(ex))
        if причины:
            причины.append("run_id: " + (run_id or "—"))
    decision = (под.get('маршрут') or {}).get('план') in ('decision', 'consult')
    if not причины:
        if decision:
            row = await dept_tasks.переход(под, статус='выполнено', причины=[])
            if not row:
                return под
        else:
            row = await dept_tasks.обновить_подзадачу(под["id"], статус="выполнено", причины=[])
        if (под.get('маршрут') or {}).get('план') == 'consult':
            try:
                if под['маршрут']['консультация']['отдел'] == 'product':
                    await dept_consult.завершить(row)
            except ValueError as ex:
                return await dept_tasks.переход(row, статус='эскалация', причины=[str(ex)]) or row
        elif под.get("маршрут"):
            await dept_chain.следующий(под, job)
        await audit_store.record("супервайзер", "dept.dod.ok", под["id"],
                                 {"задача": под["task_id"], "прогон": job_id})
        await _заявка_слияния(под, job_id)
        return row or dict(под, статус="выполнено")
    попытка = int(под.get("попытка") or 0)
    if decision:
        return await dept_tasks.переход(под, статус='эскалация', причины=причины) or под
    if попытка >= dept_tasks.ПОПЫТОК_МАКС:
        row = await dept_tasks.обновить_подзадачу(под["id"], статус="эскалация", причины=причины)
        await audit_store.record("супервайзер", "dept.escalate", под["id"],
                                 {"задача": под["task_id"], "попытка": попытка, "причины": причины})
        return row or dict(под, статус="эскалация", причины=причины)
    # возврат на доработку: тот же исполнитель, попытка уже учтена при запуске
    row = await dept_tasks.обновить_подзадачу(под["id"], статус="возврат", причины=причины)
    return row or dict(под, статус="возврат", причины=причины)


async def возобновить(под: dict, отдел: str, предмет: dict, actor: str, actor_sub: str = "") -> dict:
    """Возврат в работу: попытки ещё есть — ставим прогон заново (запуск сам вырастит счётчик)."""
    if int(под.get("попытка") or 0) >= dept_tasks.ПОПЫТОК_МАКС:
        await dept_tasks.обновить_подзадачу(под["id"], статус="эскалация",
                                            причины=под.get("причины") or ["попытки исчерпаны"])
        return {"статус": "эскалация"}
    if под.get("маршрут"):
        from . import dept_chain
        return await dept_chain.запуск(await dept_tasks.задача(под["task_id"]), под, actor, actor_sub)
    return await запустить_подзадачу(отдел, под["task_id"], под, предмет, actor, actor_sub)


# ── FR-2 (ADR-086): событийная DoD-проверка вместо ленивого чтения ──────────────────────────
# Прежде статус подзадачи двигался только когда человек открывал карточку задачи
# (ленивое «проверить при чтении»): задание завершалось ночью — а подзадача до утра
# висела «в очереди», и aggregate/пульт врали. Теперь воркер сообщает о завершении,
# финальном провале и остановке на HITL — супервайзер проверяет DoD сразу; подметальщик
# раз в минуту подбирает пропущенное (перезапуск узла, сбой подписчика) — это и есть
# durable-inbox из PRD, только без отдельного брокера: источник правды — Postgres.

async def _заявка_слияния(под: dict, job_id: str) -> None:
    """P1-8: подзадача выполнена и у неё есть открытая рабочая копия — слияние это
    действие с историей, его подтверждает человек (HITL, приёмка P1-8). Заявка несёт
    ветку, базу и diff-статистику — подтверждают то, что видно. Слияние ОТСУТСТВУЕТ
    только если копии нет: задача без репо не порождает заявок."""
    from . import hitl_store, worktrees
    try:
        вт = await worktrees.для_подзадачи(str(под.get("id") or ""))
        if not вт:
            return
        задача = await dept_tasks.задача(str(под.get("task_id") or "")) or {}
        статистика = await worktrees.diff(вт["id"])
        item = await hitl_store.create(
            run_id=str(job_id or ""), agent_id=str(под.get("агент") or ""),
            family=str(вт.get("отдел") or задача.get("отдел") or ""),
            node="merge", title=f"Слить ветку {вт['ветка']} → {вт['база']}",
            channel="merge", to_addr="",
            payload={"kind": "worktree", "worktree": вт["id"], "ветка": вт["ветка"],
                     "база": вт["база"], "репо": вт["репо"], "diff": статистика,
                     "подзадача": под.get("id"), "вид": под.get("вид") or ""},
            requested_by="супервайзер")
        await audit_store.record("супервайзер", "worktree.merge_request", вт["id"],
                                 {"hitl": item["id"], "ветка": вт["ветка"], "база": вт["база"]},
                                 severity="warn")
    except Exception:  # noqa: BLE001 — заявка не роняет DoD-исход подзадачи
        import logging
        logging.getLogger("abop.supervisor").exception("заявка слияния: %s", под.get("id"))


async def событие_завершения(job: dict, _out: dict | None = None) -> None:
    """Джоб дошёл до done/failed (или финально сломался) — проверить его подзадачи сейчас."""
    job_id = str((job or {}).get("id") or "")
    if not job_id:
        return
    for под in await dept_tasks.подзадачи_по_прогону(job_id):
        if под.get("статус") in ("в очереди", "возврат"):
            try:
                await проверить_подзадачу(под)
            except Exception:  # noqa: BLE001 — одна подзадача не роняет событие
                import logging
                logging.getLogger("abop.supervisor").exception("DoD по событию: %s", под.get("id"))


async def событие_ожидания(job: dict, _out: dict | None = None) -> None:
    """Джоб встал на HITL — у его подзадачи появляется заявка со сроком (FR-3, ADR-087):
    без времени жизни такая заявка висела бы вечно, а подзадача — вместе с ней."""
    from . import approval_store
    job_id = str((job or {}).get("id") or "")
    if not job_id:
        return
    for под in await dept_tasks.подзадачи_по_прогону(job_id):
        await approval_store.создать(
            job_id=job_id, subtask_id=str(под.get("id") or ""),
            dispatch_id=str((job or {}).get("dispatch_id") or ""), kind="subtask",
            subject=(под.get("вид") or "подзадача") + " — ждёт подтверждения",
            кем="супервайзер")


async def dod_sweep_loop(период: int = 60) -> None:  # pragma: no cover — фоновый цикл
    """Страховка событийной подписки: подзадачи в работе, чьи задания уже завершены,
    досматриваются здесь. Переживает рестарт узла: источник — таблицы, не память."""
    import asyncio as _asyncio
    while True:
        try:
            for под in await dept_tasks.висячие():
                j = await run_queue.get(str(под.get("прогон") or ""))
                if j and j.get("status") in ("done", "failed"):
                    await событие_завершения({"id": под["прогон"]})
        except Exception:  # noqa: BLE001 — цикл не умирает
            import logging
            logging.getLogger("abop.supervisor").exception("DoD-подметальщик")
        await _asyncio.sleep(период)

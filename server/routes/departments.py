# -*- coding: utf-8 -*-
"""Задачи отделу: человек отдаёт задачу, супервайзер раскладывает на результаты.

Шаг 5 «Отделов агентов» (docs/OTDELY_AGENTOV.md §4; ADR-083). Подзадача объявляет РЕЗУЛЬТАТ
(вид артефакта + критерии готовности), а не шаги; исполнителя выбирает контрактом навыка;
не вышло за две попытки — эскалация человеку. Супервайзер отдела — агент, рождённый системой
из ростера и живущий как любой агент: его видно во Флоте, паспорт, аудит, Пересмотр.
"""
from __future__ import annotations

import datetime as _dt
import json as _json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from .. import dept_chain
from .. import audit_store, autonomy, budget_store, dept_screen, dept_tasks, ika, matrix_store, methodology, ncr_store, quality_audit, run_store, supervisor
from ..deps import _sub, can_see_family, require_level, сквозной, user

router = APIRouter()


@router.post("/api/departments/{fid}/memory/index")
async def memory_index(fid: str, u: dict = Depends(user)) -> dict:
    """Индексировать только поставленные с пакетом методики, не произвольный URL."""
    from .. import dept_memory
    require_level(u, "manager")
    if fid != "product" or not u.get("sub") or not can_see_family(u, fid):
        raise HTTPException(403, "нет доступа к методикам отдела")
    try:
        результат = await dept_memory.индексировать()
    except Exception as exc:
        raise HTTPException(502, "индексация не завершена: проверьте MinIO и sLAVA") from exc
    await audit_store.record(u["sub"], "dept.memory.index", fid, результат)
    return результат


@router.post("/api/departments/{fid}/tasks")
async def task_create(fid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Отдать задачу отделу: супервайзер разложит её на подзадачи-результаты и поставит в очередь.

    Декомпозиция v1 детерминированная (план по контрактам навыков отдела). Отказ планировщика —
    честный вопрос человеку за предметами, а не угадывание. Супервайзер отдела сеется системой,
    если его ещё нет; настраивается после как любой агент.
    """
    require_level(u, "manager")
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    текст = str((body or {}).get("текст") or "").strip()
    if not текст:
        raise HTTPException(422, "нужен текст задачи")
    предмет = {str(k): str(v) for k, v in ((body or {}).get("предмет") or {}).items() if str(v or "").strip()}
    actor = u.get("name") or u.get("sub") or "dev"
    план = str(body.get("цепочка") or "")
    if план and (fid != "product" or план not in dept_chain.ПЛАНЫ):
        raise HTTPException(422, "нет такой цепочки отдела")
    if план and (not u.get("sub") or set(предмет) != {"intake_id"}):
        raise HTTPException(422, "для цепочки нужны инициатор и предмет intake_id")
    связь = {}
    if план == 'delivery':
        решение = body.get('решение')
        if u.get('service') or u.get('bot_id') or not isinstance(решение, dict) or решение.get('одобряю') is not True:
            raise HTTPException(403, 'переход к delivery подтверждает руководитель')
        tid = str(решение.get('задача') or '')
        try:
            прогоны = await dept_chain.решение(предмет['intake_id'], tid)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if решение.get('прогоны') != прогоны:
            raise HTTPException(409, 'проверьте актуальные результаты решения')
        связь = {'решение': tid, 'прогоны': прогоны, 'одобрил': _sub(u)}
    if план:
        доступные = {s for a in await supervisor._агенты_исполнители(fid) for s in supervisor._навыки_агента(a)}
        отсутствуют = [s for s in dept_chain.ПЛАНЫ[план] if s not in доступные]
        if отсутствуют:
            raise HTTPException(409, 'Нет исполнителей для цепочки: ' + ', '.join(отсутствуют))
    суп = await supervisor.супервайзер_отдела(fid, actor)
    задача = await dept_tasks.создать_задачу(fid, текст, предмет, actor)
    if план:
        if связь:
            await audit_store.record(_sub(u), 'dept.delivery.approve', задача['id'], {**связь, **предмет})
        шаги = await dept_chain.создать(задача, план, dept_chain.ПЛАНЫ[план], _sub(u), **предмет, **связь)
        await audit_store.record(actor, "dept.chain.create", задача["id"], {"план": план, "отдел": fid})
        return {"задача": задача, "супервайзер": суп["id"], "подзадачи": шаги}
    разбор = await supervisor.декомпозировать(fid, текст, предмет)
    подзадачи: list = []
    if разбор.get("ок"):
        for п in разбор["подзадачи"]:
            под = await dept_tasks.создать_подзадачу(задача["id"], п["вид"], п["критерии"], п["навык"])
            запуск = await supervisor.запустить_подзадачу(fid, задача["id"], под, предмет, actor, _sub(u))
            подзадачи.append(dict(под, **запуск))
    else:
        # отказ декомпозиции — задача остаётся «в работе» без подзадач: человек уточняет предметы
        pass
    await audit_store.record(actor, "dept.task.create", задача["id"],
                             {"отдел": fid, "подзадач": len(подзадачи),
                              "почему": "" if разбор.get("ок") else разбор.get("почему")})
    return {"задача": задача, "супервайзер": суп["id"], "подзадачи": подзадачи,
            "почему_пусто": "" if разбор.get("ок") else разбор.get("почему")}


@router.post("/api/departments/{fid}/tasks/{tid}/handoff")
async def task_handoff(fid: str, tid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Менеджер передаёт один опубликованный факт. Адресат — отдел, а не произвольный агент.
    Для ответа адрес и исходная задача восстанавливаются из сохранённого маршрута.
    """
    from .. import blackboard, run_queue
    require_level(u, "manager")
    if not u.get("sub") or not can_see_family(u, fid):
        raise HTTPException(403, "нет доступа к отправителю")
    задача = await dept_tasks.задача(tid)
    if not задача or задача["отдел"] != fid:
        raise HTTPException(404, "задача не найдена")
    шаги = await dept_tasks.подзадачи(tid)
    шаг = next((x for x in шаги if x["id"] == body.get("шаг") and x["статус"] == "выполнено"), None)
    if not шаг:
        raise HTTPException(409, "нужен завершённый шаг этой задачи")
    связь = шаг.get("маршрут") or {}
    ответ = связь.get("план") == "handoff"
    адресат = связь["вернуть"] if ответ else str(body.get("отдел") or "").strip()
    if not адресат or адресат == fid or адресат == "*" or not can_see_family(u, адресат):
        raise HTTPException(403, "нет доступа к смежному отделу")
    job = await run_queue.get(шаг["прогон"])
    if not job or job.get("status") != "done" or not job.get("run_id"):
        raise HTTPException(409, "нет подтверждённого прогона")
    факты = [x for x in await blackboard.load(blackboard.family_scope(fid), слой="cross")
             if x["key"] == body.get("ключ") and x.get("run_id") == job["run_id"]]
    if len(факты) != 1 or факты[0].get("value") in (None, "", [], {}):
        raise HTTPException(409, "нужен один актуальный cross-факт этого прогона")
    actor = u.get("name") or u["sub"]
    факт = факты[0]
    if not ответ:
        текст = str(body.get("поручение") or "").strip()
        if not текст:
            raise HTTPException(422, "нужно поручение смежному отделу")
        план = await supervisor.декомпозировать(адресат, текст, {})
        if not план.get("ок") or not план.get("подзадачи"):
            raise HTTPException(409, "принимающий отдел не нашёл исполнителя")
    отправитель = await supervisor.супервайзер_отдела(fid, actor)
    получатель = await supervisor.супервайзер_отдела(адресат, actor)
    if ответ:
        исходная = await dept_tasks.задача(связь["источник"])
        if not исходная or исходная["отдел"] != адресат or any(x["статус"] != "выполнено" for x in шаги):
            raise HTTPException(409, "возврат пока невозможен")
        target = исходная["id"]
        await blackboard.put_fact(blackboard.family_scope(адресат), f"ответ:{target}:{tid}", факт["value"],
                                  author=получатель["id"], run_id=job["run_id"], слой="working", kind="dept_reply")
    else:
        новая = await dept_tasks.создать_задачу(адресат, текст, {}, actor)
        target = новая["id"]
        await dept_chain.создать(новая, "handoff", [x["навык"] for x in план["подзадачи"]], u["sub"],
                                 источник=tid, вернуть=fid, факт=факт["value"], ключ=факт["key"],
                                 прогон=job["run_id"], отправитель=отправитель["id"], получатель=получатель["id"])
    итог = {"от": отправитель["id"], "кому": получатель["id"], "задача": target, "ответ": ответ,
            "ключ": факт["key"], "прогон": job["run_id"]}
    await audit_store.record(actor, "dept.handoff", tid, итог)
    return итог


@router.get("/api/departments/{fid}/tasks")
async def tasks_list(fid: str, u: dict = Depends(user)) -> dict:
    """Задачи отдела: последняя сверху, с числом подзадач по статусам."""
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    задачи = []
    пары = [(t, await dept_tasks.подзадачи(t["id"])) for t in await dept_tasks.задачи_отдела(fid)]
    статусы = await dept_chain.статусы_задач(пары)
    for t, под in пары:
        по_статусу: dict = {}
        for s in под:
            по_статусу[s["статус"]] = по_статусу.get(s["статус"], 0) + 1
        задачи.append(dict(t, статус=статусы.get(t["id"], t["статус"]), подзадач=len(под), по_статусу=по_статусу))
    return {"задачи": задачи, "отдел": fid}


@router.get("/api/departments/{fid}/tasks/{tid}")
async def task_card(fid: str, tid: str, u: dict = Depends(user)) -> dict:
    """Карточка задачи с подзадачами. Чтение лениво проверяет DoD по завершённым прогонам:
    выполнено / возврат на доработку / эскалация человеку — по машинным критериям."""
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    t = await dept_tasks.задача(tid)
    if not t or t["отдел"] != fid:
        raise HTTPException(404, "задачи нет или она другого отдела")
    под = []
    for s in await dept_tasks.подзадачи(tid):
        # У цепочек проверка может запустить следующий платный шаг. GET только читает.
        if not s.get("маршрут") and s["статус"] in ("в очереди", "возврат") and s.get("прогон"):
            s = await supervisor.проверить_подзадачу(s)
        if (fid == 'product' and s['статус'] == 'вопрос' and s['навык'] == 'researcher'
                and (s.get('маршрут') or {}).get('план') == 'decision'):
            from .. import dept_consult
            try:
                карта = await dept_consult.разбор(s)
                for qid, пункт in карта.items():
                    запись = s['маршрут'].get('консультации', {}).get(qid)
                    if запись:
                        пункт['статус'] = 'ответ получен' if запись.get('ответ') else 'назначено'
                        child = запись['связь'].get('задача')
                        if child and not запись.get('ответ'):
                            задача = await dept_tasks.задача(child)
                            if (задача and задача['отдел'] == запись['связь']['отдел']
                                    and can_see_family(u, задача['отдел'])):
                                дети = await dept_tasks.подзадачи(child)
                                if len(дети) == 1 and дети[0]['маршрут'].get('консультация') == запись['связь']:
                                    статус = дети[0]['статус']
                                    if статус == 'выполнено' and задача['отдел'] != fid:
                                        статус = 'ожидается подтверждение опубликованного ответа'
                                    пункт['статус'] = статус
                    elif пункт['отдел'] in ('legal', 'architecture', 'finance'):
                        пункт['статус'] = 'требуется межотдельная передача опубликованного факта'
                    elif пункт['отдел'] == 'человек':
                        пункт['статус'] = 'вопрос руководителю'
                s = dict(s, уточнения=карта)
            except ValueError as ex:
                s = dict(s, ошибка_уточнения=str(ex))
        под.append(s)
    статусы = await dept_chain.статусы_задач([(t, под)])
    return {"задача": dict(t, статус=статусы.get(tid, t["статус"])),
            "подзадачи": под, **await dept_chain.итоги(t, под)}


@router.post('/api/departments/{fid}/tasks/{tid}/subtasks/{sid}/feedback')
async def subtask_feedback(fid: str, tid: str, sid: str, body: dict, u: dict = Depends(user)) -> dict:
    from .. import dept_feedback
    require_level(u, 'manager')
    sub = _sub(u)
    if fid != 'product' or not can_see_family(u, fid) or not sub or u.get('service') or u.get('bot_id'):
        raise HTTPException(403, 'ответить может руководитель отдела')
    t = await dept_tasks.задача(tid)
    if not t or t['отдел'] != fid:
        raise HTTPException(404, 'нет задачи отдела')
    шаг = next((s for s in await dept_tasks.подзадачи(tid) if s['id'] == sid), None)
    if not шаг or (шаг.get('маршрут') or {}).get('план') != 'decision':
        raise HTTPException(404, 'нет шага решения')
    m = шаг['маршрут']
    if not шаг.get('прогон') or body.get('job_id') != шаг['прогон']:
        raise HTTPException(409, 'прогон изменился')
    if sum(k in body for k in ('консультация', 'принять', 'ответ')) + (body.get('восстановить') is True) > 1:
        raise HTTPException(422, 'укажите одно действие для шага решения')
    if sum(k in body for k in ('консультация', 'принять', 'ответ')) + (body.get('восстановить') is True) > 1:
        raise HTTPException(422, 'укажите одно действие для шага решения')
    try:
        if (шаг['статус'] == 'возврат' and шаг['навык'] == 'idea-scorer' and not m.get('история')
                and body.get('восстановить') is True and 'остановка по оценке: нет вердикта' in шаг['причины']):
            итог = await dept_feedback.восстановить(шаг, sub)
        elif 'консультация' in body or 'принять' in body:
            from .. import dept_consult
            действие = dept_consult.принять if 'принять' in body else dept_consult.поручить
            итог = await действие(шаг, body, sub, lambda отдел: can_see_family(u, отдел))
            if not итог:
                raise HTTPException(409, 'консультация уже обработана')
            await audit_store.record(sub, 'dept.decision.consult', sid, итог)
        elif шаг['статус'] == 'вопрос' and not m.get('ответ'):
            from .. import dept_consult
            await dept_consult.ответы(шаг)
            ответ = body.get('ответ')
            источник = body.get('источник')
            if not all(isinstance(x, str) and 0 < len(x.strip()) <= 5000 for x in (ответ, источник)):
                raise HTTPException(422, 'укажите новые сведения и источник')
            m = dict(m, ответ={'текст': ответ.strip(), 'источник': источник.strip(), 'автор': sub})
            итог = await dept_feedback.назначить(шаг, m, 'idea-scorer', sub)
        else:
            raise HTTPException(409, 'шаг не ждёт ответа')
    except ValueError as ex:
        raise HTTPException(409, str(ex)) from ex
    if not итог or итог['статус'] == 'шаг уже обработан':
        raise HTTPException(409, 'шаг уже обработан')
    await audit_store.record(sub, 'dept.decision.feedback', sid, {'задача': tid, 'job_id': шаг['прогон']})
    return итог


@router.post("/api/departments/{fid}/tasks/{tid}/subtasks/{sid}/retry")
async def subtask_retry(fid: str, tid: str, sid: str, u: dict = Depends(user)) -> dict:
    """Человек решил: доработать. Возврат/эскалацию — заново в очередь, если попытки остались;
    исчерпаны — честный отказ: путь один, руками или пересмотр исполнителя."""
    require_level(u, "manager")
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    t = await dept_tasks.задача(tid)
    if not t or t["отдел"] != fid:
        raise HTTPException(404, "задачи нет или она другого отдела")
    подз = await dept_tasks.подзадачи(tid)
    под = next((s for s in подз if s["id"] == sid), None)
    if not под:
        raise HTTPException(404, "подзадачи нет в этой задаче")
    if под.get("маршрут") and под["статус"] not in ("эскалация", "возврат"):
        raise HTTPException(409, "шаг не возвращён на доработку")
    маршрут = под.get('маршрут') or {}
    if маршрут.get('план') == 'consult':
        from .. import dept_consult
        if u.get('bot_id') or u.get('service') or not _sub(u) or not can_see_family(u, 'product'):
            raise HTTPException(403, 'нет прав повторной консультации')
        try:
            await dept_consult.проверить_запуск(под, _sub(u))
        except ValueError as ex:
            raise HTTPException(409, str(ex)) from ex
    итог = await supervisor.возобновить(под, fid, t.get("предмет") or {},
                                        u.get("name") or u.get("sub") or "dev", _sub(u))
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "dept.subtask.retry", sid,
                             {"статус": итог.get("статус")})
    return итог


@router.get("/api/departments/{fid}/screen")
async def department_screen(fid: str, u: dict = Depends(user)) -> dict:
    """Данные рабочего экрана отдела для Верстака: ИКА, поручения, письма, роли, связи.

    Экран читает ОДИН эндпоинт вместо пяти и не подставляет образец: блок без живого
    источника возвращается в `не_подключено` с причиной. Только чтение сторов, ABAC семьи.
    """
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    return await dept_screen.собрать(fid, u)


@router.get("/api/methodology/patrol")
async def methodology_patrol(u: dict = Depends(user)) -> dict:
    """Заявки методолога по всей установке (автоматизация шага 6): детерминированный патруль —
    сверка отделов, дыры способов, NCR, аудит назначения. Manager+: заявки адресованы тому,
    кто правит конфигурацию и матрицу."""
    require_level(u, "manager")
    итог = await methodology.патруль()
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "methodology.patrol",
                             "установка", {"заявок": итог["всего"]})
    return итог


@router.get("/api/methodology/{fid}/sverka")
async def methodology_sverka(fid: str, u: dict = Depends(user)) -> dict:
    """Сверка методологии (шаг 6, ADR-084): регламент × матрица × конфигурация. Только расхождения
    с цитатами пунктов и непокрытые пункты — работа методолога по наращиванию матрицы."""
    require_level(u, "manager")
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    итог = await methodology.сверка_отдела(fid)
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "methodology.sverka", fid,
                             {"расхождений": len(итог["расхождения"]),
                              "непокрытых": len(итог["непокрытые_пункты"])})
    return итог


@router.get("/api/methodology/{fid}/matrix")
async def matrix_list(fid: str, u: dict = Depends(user)) -> dict:
    """Матрица методологии отдела: какие пункты регламента на какие параметры влияют."""
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    return {"отдел": fid, "строки": await matrix_store.записи(fid)}


@router.post("/api/methodology/{fid}/matrix")
async def matrix_save(fid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Объявить/править строку матрицы: пункт регламента → параметр конфигурации.
    Это СТРУКТУРА методологии, а не её применение — применение всегда заявкой через человека."""
    require_level(u, "manager")
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    b = body or {}
    try:
        row = await matrix_store.сохранить(fid, str(b.get("ключ_нси") or ""), str(b.get("параметр") or ""),
                                           str(b.get("цель") or ""), str(b.get("значение") or ""),
                                           u.get("name") or u.get("sub") or "dev")
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "methodology.matrix", row["id"],
                             {"отдел": fid, "пункт": row["ключ_нси"], "параметр": row["параметр"],
                              "цель": row["цель"], "значение": row["значение"]})
    return {"ok": True, "строка": row}


@router.delete("/api/methodology/{fid}/matrix/{rid}")
async def matrix_drop(fid: str, rid: str, u: dict = Depends(user)) -> dict:
    require_level(u, "manager")
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    ок = await matrix_store.удалить(fid, rid)
    if ок:
        await audit_store.record(u.get("name") or u.get("sub") or "dev", "methodology.matrix.drop",
                                 rid, {"отдел": fid})
    return {"ok": ок}


@router.post("/api/methodology/{fid}/apply")
async def methodology_apply(fid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Применить применимое расхождение сверки: только «роль_в_отделе» из ростера кода.
    Правило_активно машиной не включается (несуществующий набор не создаётся из воздуха) —
    отказ называет ручной шаг. Применение роли переводит семью в ручной режим — цена названа
    в ответе, иначе сид кода и ручные правки спорили бы молча. manager+, ABAC, в журнал."""
    require_level(u, "manager")
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    расх = (body or {}).get("расхождение") or {}
    if not isinstance(расх, dict) or not расх:
        raise HTTPException(422, "нужно расхождение из сверки")
    actor = u.get("name") or u.get("sub") or "dev"
    итог = await methodology.применить(fid, расх, actor)
    await audit_store.record(actor, "methodology.apply", fid,
                             {"тип": расх.get("тип"), "пункт": расх.get("пункт"), "цель": расх.get("цель"),
                              "применено": итог.get("применено"), "почему": итог.get("почему", "")})
    return итог


@router.post("/api/methodology/agent")
async def methodology_agent_seed(u: dict = Depends(user)) -> dict:
    """Сеять методолога установки (ADR-084): агент семьи «methodology», общий на установку.
    Рождается системой, живёт как любой агент. manager+."""
    require_level(u, "manager")
    агент = await methodology.методолог_агент(u.get("name") or u.get("sub") or "dev")
    return {"агент": {"id": агент["id"], "name": агент.get("name"), "family": агент.get("family"),
                      "role": агент.get("role"), "status": агент.get("status")}}


@router.post("/api/methodology/bridge")
async def methodology_bridge(u: dict = Depends(user)) -> dict:
    """Мост методолог→супервайзер (саморекурсия, шаги 5–8): заявки патруля «назначение»
    становятся правками инструкций агентов в руках супервайзеров отделов — заявкой в HITL,
    применяет человек. Guard: две правки без роста ИКА — эскалация. manager+."""
    require_level(u, "manager")
    actor = u.get("name") or u.get("sub") or "dev"
    await methodology.методолог_агент(actor)
    итог = await methodology.мост(actor=actor)
    await audit_store.record(actor, "methodology.bridge", "мост", итог)
    return итог


@router.get("/api/instruction/edits")
async def instruction_edits(fid: str = "", u: dict = Depends(user)) -> dict:
    """Правки инструкций агентов (мост методолог→супервайзер): дифф, статус, заявка HITL.
    Открытые и решённые; по отделу — если указан. manager+."""
    require_level(u, "manager")
    from .. import instruction
    if fid and not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    return {"правки": await instruction.правки(fid or None)}


@router.post("/api/instruction/edits/{eid}/apply")
async def instruction_apply(eid: str, u: dict = Depends(user)) -> dict:
    """Подтвердить правку: новая версия агента разворачивается (врата назначения внутри),
    прежняя уходит в Лимб. Ответ на заявку HITL закрывается approve. manager+, ABAC отдела."""
    require_level(u, "manager")
    from .. import instruction
    правка = await instruction.взять(eid)
    if not правка:
        raise HTTPException(404, "правки нет")
    if not can_see_family(u, правка.get("отдел") or ""):
        raise HTTPException(403, "отдел другого отдела")
    итог = await instruction.применить(eid, u.get("name") or u.get("sub") or "dev")
    if not итог.get("применено"):
        raise HTTPException(409, итог.get("почему") or "не применилось")
    return итог


@router.post("/api/instruction/edits/{eid}/deny")
async def instruction_deny(eid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Отклонить правку: агент не трогается, заявка HITL закрывается deny. manager+, ABAC."""
    require_level(u, "manager")
    from .. import instruction
    правка = await instruction.взять(eid)
    if not правка:
        raise HTTPException(404, "правки нет")
    if not can_see_family(u, правка.get("отдел") or ""):
        raise HTTPException(403, "отдел другого отдела")
    return await instruction.отклонить(eid, u.get("name") or u.get("sub") or "dev",
                                       str((body or {}).get("почему") or ""))


@router.post("/api/audit/{fid}/run")
async def audit_run(fid: str, u: dict = Depends(user)) -> dict:
    """Прогон аудита качества по отделу (шаг 7, §8 плана): формат, полнота, свежесть,
    доказательства — машинные проверки, NCR с цитатой источника. Ничего не чинит. manager+, ABAC."""
    require_level(u, "manager")
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    return await quality_audit.прогон_отдела(fid, u.get("name") or u.get("sub") or "dev")


@router.get("/api/audit/{fid}/ncr")
async def ncr_list(fid: str, статус: str = "открыто", u: dict = Depends(user)) -> dict:
    """NCR отдела: открытые по умолчанию; закрытые — по запросу (история разборов)."""
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    rows = await ncr_store.список(fid, статус or "")
    return {"отдел": fid, "ncr": rows, "открытых": sum(1 for x in rows if x["статус"] == "открыто")}


@router.get("/api/departments/{fid}/memorandum")
async def dept_memorandum(fid: str, u: dict = Depends(user)) -> dict:
    """«Меморандум секретаря» (бэклог S–M): вердикты наблюдателей отдела одним документом —
    за / против / конфликт → решать вам. Секретарь ничего не решает: только чтение живых
    сторов. manager+, ABAC."""
    require_level(u, "manager")
    if not can_see_family(u, fid):
        raise HTTPException(403, "отдел другого отдела")
    from .. import secretary
    return await secretary.меморандум(fid)


@router.post("/api/audit/ncr/{ncr_id}/close")
async def ncr_close(ncr_id: str, body: dict, u: dict = Depends(user)) -> dict:
    """Закрыть NCR: человек решает, что несоответствие устранено или принято. Аудитор не спорит:
    закрытый NCR не переоткрывается, пока провал снова не появится в новом артефакте. manager+."""
    require_level(u, "manager")
    итог = await ncr_store.закрыть(ncr_id, u.get("name") or u.get("sub") or "dev",
                                   str((body or {}).get("причина") or ""))
    if not итог:
        raise HTTPException(404, "открытого NCR с таким id нет")
    await audit_store.record(u.get("name") or u.get("sub") or "dev", "audit.ncr.close", ncr_id,
                             {"причина": str((body or {}).get("причина") or "")})
    return {"ok": True, "ncr": итог}


@router.get("/api/departments/{fid}/autonomy")
async def autonomy_status(fid: str, u: dict = Depends(user)) -> dict:
    """Статус динамической автономии отдела (шаг 8): включена ли, текущий ИКА, эффективный уровень.
    Чтение по ABAC семьи."""
    if not can_see_family(u, fid):
        raise HTTPException(403, "семья другого отдела")
    вкл = await autonomy.включена(fid)
    rep = await ika.ика(fid, дней=30)
    ика = rep.get("ика")
    if ика is None:
        уровень = "не определён (ИКА не покрыт)"
    elif ика >= 90:
        уровень = "повышенная"
    elif ика >= 70:
        уровень = "базовая"
    else:
        уровень = "суженная"
    return {"отдел": fid, "динамическая_автономия": вкл, "ика": ика, "уровень": уровень,
            "покрыто": rep.get("покрыто"), "не_покрыто": rep.get("не_покрыто")}


@router.post("/api/departments/{fid}/autonomy")
async def autonomy_toggle(fid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Включить или выключить динамическую автономию отдела (шаг 8, ADR-085).
    Включение — ОДИН РАЗ явно человеком (manager+); дальше ИКА двигает подтверждения
    в рамках контракта. Необратимое — всегда HITL. manager+, ABAC."""
    require_level(u, "manager")
    if not can_see_family(u, fid):
        raise HTTPException(403, "семья другого отдела")
    вкл = bool((body or {}).get("включить"))
    actor = u.get("name") or u.get("sub") or "dev"
    итог = await autonomy.включить(fid, вкл, actor)
    await audit_store.record(actor, "autonomy.toggle", fid,
                             {"динамическая_автономия": вкл})
    return {"ok": True, "отдел": fid, "динамическая_автономия": вкл}


@router.get("/api/departments/{fid}/budget")
async def budget_status(fid: str, u: dict = Depends(user)) -> dict:
    """Бюджет отдела на сутки (мокап-dark 21.11): стоимость прогонов за 24 ч, лимит,
    «наружу не ушло» (проведения в 1С из журнала аудита), время вычитки и сверки.
    Все числа — факты из store'ов, ничего не выдумываем."""
    if not can_see_family(u, fid):
        raise HTTPException(403, "семья другого отдела")
    граница = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=24)).isoformat()[:19]
    прогоны = [r for r in await run_store.list_runs(limit=1000)
               if r.get("family") == fid and str(r.get("created_at") or "")[:19] >= граница]
    за_сутки = round(sum(float(r.get("cost_rub") or 0) for r in прогоны), 2)
    наружу, вычитка = 0, ""
    try:
        for е in await audit_store.list_events(limit=500):
            ts = str(е.get("ts") or "")[:19]
            if not ts or ts < граница:
                continue
            if е.get("action") == "1c.post.document":
                наружу += 1
            if е.get("action") == "client.refresh" and ts > вычитка:
                вычитка = ts
    except Exception:  # noqa: BLE001 — журнал аудита не должен валить бюджет
        pass
    все = await run_store.list_runs(limit=200)
    сверка = max((str(r.get("created_at") or "")[:19] for r in все if r.get("family") == fid),
                 default="")
    return {"отдел": fid, "за_сутки_руб": за_сутки, "лимит_руб": await budget_store.лимит(fid),
            "прогонов_за_сутки": len(прогоны), "наружу_за_сутки": наружу,
            "вычитка": вычитка, "сверка": сверка}


@router.put("/api/departments/{fid}/budget")
async def budget_set(fid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Задать суточный лимит расходов отдела — manager+. `лимит_руб: null` — сбросить:
    строка уходит, пульт снова пишет «лимит не задан» (до 24.11 сброса не было — заданный
    лимит можно было только менять числом). Число не блокирует прогоны (v1): пульт
    показывает «лимит превышен» цветом, блокировка — отдельное решение владельца."""
    require_level(u, "manager")
    if not can_see_family(u, fid):
        raise HTTPException(403, "семья другого отдела")
    if "лимит_руб" not in (body or {}):
        raise HTTPException(400, "лимит_руб — число рублей или null (сброс)")
    actor = u.get("name") or u.get("sub") or "dev"
    if (body or {}).get("лимит_руб") is None:
        await budget_store.сбросить_лимит(fid)
        await audit_store.record(actor, "dept.budget.reset", fid, {"лимит_руб": None})
        return {"ok": True, "отдел": fid, "лимит_руб": None}
    try:
        руб = round(float((body or {}).get("лимит_руб")), 2)
    except (TypeError, ValueError):
        raise HTTPException(400, "лимит_руб — число рублей или null (сброс)")
    if руб < 0:
        raise HTTPException(400, "лимит — неотрицательное число рублей")
    actor = u.get("name") or u.get("sub") or "dev"
    итог = await budget_store.задать_лимит(fid, руб, actor)
    await audit_store.record(actor, "dept.budget.set", fid, {"лимит_руб": итог})
    return {"ok": True, "отдел": fid, "лимит_руб": итог}


# ── FR-3 (ADR-087): заявки подтверждения со сроком ──────────────────────────────────────────
@router.get("/api/approvals")
async def approvals_list(u: dict = Depends(user)) -> dict:
    """Открытые заявки: срок, предмет, подзадача. Первый экран «нужен человек» читает
    отсюда; истёкшие не возвращаются — их судьбу (отмена подзадачи) уже решил подметальщик."""
    if not (u.get("level") in ("manager", "support", "admin") or сквозной(u, point=True)):
        raise HTTPException(403, "заявки видит руководитель отдела и выше")
    from .. import approval_store
    return {"заявки": await approval_store.список(True)}


@router.post("/api/approvals/{aid}/answer")
async def approvals_answer(aid: str, body: dict, u: dict = Depends(user)) -> dict:
    """Ответить на заявку. Первый ответ побеждает: дубль (второй канал, повторный клик)
    получает честный отказ «уже решено», а не второй исход."""
    if not (u.get("level") in ("manager", "support", "admin") or сквозной(u, point=True)):
        raise HTTPException(403, "решение за руководителем отдела и выше")
    ответ = str((body or {}).get("ответ") or "")
    from .. import approval_store
    итог = await approval_store.ответить(aid, ответ, u.get("name") or u.get("sub") or "dev")
    if итог is None:
        return {"решено": False, "почему": "заявка уже закрыта — первый ответ побеждает (FR-3)"}
    await audit_store.record(u.get("name") or "dev", "approval.answer", aid,
                             {"исход": итог.get("answer"), "подзадача": итог.get("subtask_id")})
    # Мост методолог→супервайзер: ответ на правку инструкции — не отметка, а действие:
    # approve разворачивает новую версию агента, deny оставляет агента как есть.
    продолжение = {}
    if (итог or {}).get("kind") == "instruction":
        from .. import instruction
        продолжение = await instruction.решено(aid, итог.get("answer") or "",
                                               u.get("name") or u.get("sub") or "dev")
    return {"решено": True, **итог, "правка": продолжение or None}


# ── FR-1 (ADR-092): статусная доска — единый агрегат для десктопа, веба и бота ───────────────
@router.get("/api/status/board")
async def status_board(u: dict = Depends(user)) -> dict:
    """«Нужен человек» одним запросом: открытые заявки со сроками, возвраты/эскалации
    подзадач по отделам, что работает, что завершено за сутки с кодами провалов.
    Только чтение живых сторов — доска ничего не решает. Первый экран десктопа
    (manager+), линзы веба и Telegram-бот читают ОДИН источник."""
    require_level(u, "manager")
    from .. import status_board
    return await status_board.собрать()


@router.get("/api/events/stream")
async def events_stream(u: dict = Depends(user)) -> StreamingResponse:
    """SSE-лента событий вживую (ADR-092): dispatch.conflict, llm.cascade_fallback,
    dept.dod, run_queue.requeued_stale… — всё, что идёт через obs.log_event.
    Веб-консоль видит поток без Grafana; фильтр — query ?только=llm,dispatch.
    manager+ (эксплуатационная лента)."""
    require_level(u, "manager")
    from .. import observability as obs
    q = obs.подписаться()

    async def _gen():
        yield "retry: 5000\n\n"
        import asyncio as _a
        while True:
            try:
                rec = await _a.wait_for(q.get(), timeout=20)
            except _a.TimeoutError:
                yield ": ping\n\n"   # держим соединение живым
                continue
            yield f"data: {_json.dumps(rec, ensure_ascii=False)}\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream",
               headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

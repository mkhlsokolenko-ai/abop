# -*- coding: utf-8 -*-
"""ACP-мост (P1-1, остаток): внешний агентский движок как сменный исполнитель прогона.

Собственный движок — по умолчанию; один внешний подключается протоколом Agent Client
Protocol v1 (agentclientprotocol.com): наш процесс — ACP-клиент, внешний — сервер.
Контракты не меняются: тот же вход (контракт агента + предмет работы), тот же выход
({saved, result}), тот же журнал (runs + спаны OTel + метрики) и тот же HITL-контур —
запрос разрешения движка (session/request_permission) становится заявкой hitl_store
и ждёт решения человека. Критерий приёмки P1-1: отдел решает задачу на двух движках,
не меняя контрактов и тул-слоя; ширина (много движков, терминалы, резюм сессий) — не цель.

Гейты моста (продолжение политики skill_tools/mcp_client):
1. Внешний движок один и конфигурируется ops-ом, а не агентом: ABOP_ACP_COMMAND — команда
   запуска адаптера (shlex). Пусто — внешние прогоны невозможны: честный отказ с причиной.
2. Песочница: временный каталог на прогон, realpath-граница — как у рабочих копий подзадач.
   fs/read_text_file и fs/write_text_file только внутри неё; содержимое умирает вместе с
   песочницей, а живёт в артефактах отдела.
3. Разрешение: опции движка → заявка HITL (канал «acp»). approve = первая allow-опция,
   reject = reject-опция либо outcome «cancelled». Таймаут ожидания = отказ: сессия
   завершается, заявка остаётся в контуре для ручного решения.
Сбой моста не роняет сервис: прогон получает статус failed с причиной, как при сбое ядра.

Данные (Data Plane) в песочницу не сеются: внешний движок получает задачу-текст, а не
доступ к данным — ширина после PMF. cost: из usage_update (amount/currency); не RUB —
честно пишется с валютой, в рубли не выдумывается.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import pathlib
import shlex
import tempfile
import time

_КАП_ЧТЕНИЯ = 512_000        # байт на один fs/read_text_file — движку хватает, песочница не резиновая
_ШАГ_ОЖИДАНИЯ = 1.0          # поллинг решения/отмены: чаще некуда, реже — отклик медленнее


def команда() -> list[str]:
    """Команда запуска внешнего движка-адаптера (ABOP_ACP_COMMAND, shlex). Пусто — мост выключен."""
    строка = os.getenv("ABOP_ACP_COMMAND", "").strip()
    return shlex.split(строка) if строка else []


def выбран(agent: dict) -> bool:
    """Прогон идёт внешним движком, если у агента graph.engine = acp|external."""
    движок = str(((agent or {}).get("graph") or {}).get("engine") or "").strip().lower()
    return движок in ("acp", "external")


def таймаут_прогона() -> float:
    return max(60.0, float(os.getenv("ABOP_ACP_TIMEOUT", "900") or 900))


def таймаут_разрешения() -> float:
    return max(5.0, float(os.getenv("ABOP_ACP_PERMISSION_TIMEOUT", "300") or 300))


# ── транспорт: подпроцесс с JSON-RPC по строкам stdio (подменяется в тестах) ─────────────────

class _Транспорт:
    """asyncio-подпроцесс: readline() — строка движка (None = конец), send() — строка ему."""

    def __init__(self) -> None:
        self._proc = None

    async def старт(self, cmd: list[str], cwd: str) -> "_Транспорт":
        self._proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=cwd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)   # лог движка — его забота; наш журнал — события моста
        return self

    async def readline(self) -> str | None:
        if self._proc is None or self._proc.stdout is None:
            return None
        data = await self._proc.stdout.readline()
        return data.decode("utf-8", "replace").strip() if data else None

    def send(self, line: str) -> None:
        if self._proc is None or self._proc.stdin is None:
            return
        try:
            self._proc.stdin.write((line + "\n").encode("utf-8"))
            self._proc.stdin.flush()   # прогон короткий, буферизации не доверяем
        except Exception:   # noqa: BLE001 — мёртвый движок всплывёт таймаутом чтения
            pass

    def stop(self) -> None:
        if self._proc is None:
            return
        try:
            self._proc.terminate()
        except Exception:   # noqa: BLE001
            pass

    async def закрыть(self) -> None:
        """terminate + дождаться: неубранный подпроцесс дорабатывает в GC уже мёртвого
        цикла событий («Event loop is closed») и оставляет зомби на проде."""
        self.stop()
        if self._proc is None:
            return
        try:
            await asyncio.wait_for(self._proc.wait(), 5.0)
        except Exception:   # noqa: BLE001 — завис: добить
            try:
                self._proc.kill()
            except Exception:   # noqa: BLE001
                pass


async def _поднять_движок(cmd: list[str], cwd: str) -> _Транспорт:
    return await _Транспорт().старт(cmd, cwd)


# ── RPC-цикл ─────────────────────────────────────────────────────────────────────────────────

class _Мост:
    """JSON-RPC 2.0 к движку: наши запросы — по future по id; запросы движка — хендлерами."""

    def __init__(self, транспорт: _Транспорт, *, песочница: pathlib.Path, обработчик):
        self._tr = транспорт
        # resolve сразу: на Windows TEMP может прийти 8.3-коротким (кириллический юзер),
        # а resolve пути запроса — длинным; разные записи одного пути = ложный отказ гейта
        self._песочница = pathlib.Path(песочница).resolve()
        self._хендлер = обработчик        # async def(method, params) -> результат или _Ошибка
        self._futures: dict[int, asyncio.Future] = {}
        self._счёт = 0
        self._reader: asyncio.Task | None = None
        self.уведомления: list[dict] = []   # session/update — копим для журнала и вывода

    def _id(self) -> int:
        self._счёт += 1
        return self._счёт

    async def запустить(self) -> None:
        self._reader = asyncio.get_running_loop().create_task(self._читать())

    def _отправить(self, obj: dict) -> None:
        try:
            self._tr.send(json.dumps(obj, ensure_ascii=False))
        except Exception:   # noqa: BLE001 — транспорт умер: ответа не будет, future и так не сойдётся
            pass

    async def запрос(self, method: str, params: dict, *, таймаут: float, отменить=None) -> dict:
        """Запрос к движку. `отменить` — async bool(): отмена оператором шлёт session/cancel.
        Возвращает result или бросает RuntimeError с error.message."""
        id_ = self._id()
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._futures[id_] = fut
        self._отправить({"jsonrpc": "2.0", "id": id_, "method": method, "params": params})
        try:
            return await _ждать(fut, таймаут, отменить=отменить, мост=self, request_id=id_)
        finally:
            self._futures.pop(id_, None)

    def уведомление(self, method: str, params: dict) -> None:
        self._отправить({"jsonrpc": "2.0", "method": method, "params": params})

    async def _читать(self) -> None:
        while True:
            line = await self._tr.readline()
            if line is None:
                return   # движок закрылся: ожидания разбудятся таймаутом, прогон честно упадёт
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue   # мусор в stdout не роняет мост
            if not isinstance(msg, dict):
                continue
            if "method" in msg and "id" in msg:          # запрос ДВИЖКА к нам — обслужить
                asyncio.get_running_loop().create_task(self._обслужить(msg))
            elif "method" in msg:                        # уведомление движка
                if str(msg.get("method") or "") == "session/update":
                    self.уведомления.append(dict(msg.get("params") or {}))
            elif "id" in msg:                            # ответ на наш запрос
                fut = self._futures.get(int(msg["id"]))
                if fut is not None and not fut.done():
                    if "error" in msg:
                        fut.set_exception(RuntimeError(str((msg.get("error") or {}).get("message") or "ошибка движка")))
                    else:
                        fut.set_result(msg.get("result") or {})

    async def _обслужить(self, msg: dict) -> None:
        method = str(msg.get("method") or "")
        params = dict(msg.get("params") or {})
        try:
            результат = await self._хендлер(method, params)
            ответ = {"jsonrpc": "2.0", "id": msg["id"], "result": результат}
        except _Отказ as ex:
            ответ = {"jsonrpc": "2.0", "id": msg["id"],
                     "error": {"code": ex.code, "message": str(ex)}}
        except Exception as ex:   # noqa: BLE001 — движок видит отказ, мост живёт
            ответ = {"jsonrpc": "2.0", "id": msg["id"],
                     "error": {"code": -32000, "message": f"{type(ex).__name__}: {ex}"}}
        self._отправить(ответ)

    async def закрыть(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            try:
                await asyncio.gather(self._reader, return_exceptions=True)
            except Exception:   # noqa: BLE001 — ридер уже мёртв: не важно
                pass
        закрыть = getattr(self._tr, "закрыть", None)
        if закрыть is not None:
            await закрыть()
        else:
            self._tr.stop()

    def в_песочнице(self, path: str) -> pathlib.Path | None:
        """Гейт пути: абсолютный или относительный путь обязан оставаться в песочнице."""
        try:
            p = pathlib.Path(str(path))
            if not p.is_absolute():
                p = self._песочница / p
            rp = p.resolve()
            if rp == self._песочница or self._песочница in rp.parents:
                return rp
        except (OSError, ValueError):
            pass
        return None


class _Отказ(Exception):
    """JSON-RPC error в ответ движку (гейт пути, неизвестный метод)."""

    def __init__(self, message: str, code: int = -32000):
        super().__init__(message)
        self.code = code


async def _ждать(fut: asyncio.Future, таймаут: float, *, отменить=None, мост: _Мост, request_id: int) -> dict:
    """Ждать future с поллингом: общий таймаут и отмена оператора (session/cancel)."""
    конец = time.monotonic() + таймаут
    отменено = False
    while not fut.done():
        осталось = конец - time.monotonic()
        if осталось <= 0:
            raise TimeoutError(f"движок не уложился в {таймаут:.0f} с")
        if отменить is not None and not отменено and await отменить():
            отменено = True
            мост.уведомление("session/cancel", {"requestId": request_id})   # спека: ответ будет cancelled
        await asyncio.wait([fut], timeout=min(_ШАГ_ОЖИДАНИЯ, max(осталось, 0.01)))
    return fut.result()


# ── журналирование ───────────────────────────────────────────────────────────────────────────

def _лог(событие: str, **поля) -> None:
    try:
        from . import observability as obs
        obs.log_event("info" if not событие.endswith("failed") else "warning", событие, **поля)
    except Exception:   # noqa: BLE001 — журнал не роняет мост
        pass


def _инк(имя: str, **поля) -> None:
    try:
        from . import observability as obs
        obs.inc(имя, **поля)
    except Exception:   # noqa: BLE001
        pass


# ── срез уведомлений: что прогон скажет человеку и счётчикам ─────────────────────────────────

def _агрегат(уведомления: list[dict]) -> dict:
    """session/update → {вывод, мысли, туры, usage}: вывод движка = его message-чанки."""
    вывод, мысли, туры, usage = [], [], [], {}
    for у in уведомления:
        вид = str(((у.get("update") or {}).get("sessionUpdate")) or "")
        блок = dict((у.get("update") or {}) or {})
        контент = ((блок.get("content") or {}).get("text") or "")
        if вид == "agent_message_chunk" and контент:
            вывод.append(контент)
        elif вид == "agent_thought_chunk" and контент:
            мысли.append(контент)
        elif вид == "tool_call":
            туры.append({k: блок.get(k) for k in ("toolCallId", "title", "name", "kind", "status") if k in блок})
        elif вид == "usage_update":
            usage = {"used": блок.get("used"), "size": блок.get("size")}
            стоим = блок.get("cost") or {}
            if стоим:
                usage["cost"] = {"amount": стоим.get("amount"), "currency": стоим.get("currency") or ""}
    return {"вывод": "".join(вывод), "мысли": "\n".join(мысли).strip(),
            "туры": туры, "usage": usage}


async def _спан_тула(имя: str, исход: str, **атрибуты) -> None:
    try:
        from . import otel as _otel
        async with _otel.span("abop.tool", **{"abop.tool.name": имя, "abop.engine": "acp",
                                              "abop.tool.outcome": исход, **атрибуты}):
            pass
    except Exception:   # noqa: BLE001 — спан не важнее прогона
        pass


# ── исполнение прогона внешним движком ───────────────────────────────────────────────────────

async def execute(agent: dict, contract: dict, started_by: str, *, started_by_sub: str = "",
                  trigger: dict | None = None, user_context: str = "", job_id: str | None = None,
                  llm_key: str = "") -> dict:
    """Прогон внешним движком: тот же контракт возврата, что у _execute_agent_run ({saved, result})."""
    from . import run_store, audit_store, access

    cmd = команда()
    if not cmd:
        raise RuntimeError("прогон требует внешний движок (graph.engine=acp), но ABOP_ACP_COMMAND пуст — "
                           "внешние прогоны не настроены; запустите агента внутренним движком")
    fam_key = access.scope_key(family=agent.get("family"))
    run_id = await run_store.new_id(agent.get("id") or "")
    песочница = pathlib.Path(tempfile.mkdtemp(prefix="abop-acp-")).resolve()
    _t0 = time.perf_counter()

    async def _хендлер(method: str, params: dict):
        if method == "fs/read_text_file":
            путь = мост.в_песочнице(params.get("path") or "")
            if путь is None or not путь.is_file():
                await _спан_тула("fs.read_text_file", "denied", path=str(params.get("path") or "")[:200])
                _инк("abop_acp_fs_total", outcome="denied")
                raise _Отказ("путь вне песочницы прогона или файла нет")
            данные = путь.read_bytes()[:_КАП_ЧТЕНИЯ]
            await _спан_тула("fs.read_text_file", "ok", path=путь.name[:200])
            _инк("abop_acp_fs_total", outcome="ok")
            return {"content": данные.decode("utf-8", "replace")}
        if method == "fs/write_text_file":
            путь = мост.в_песочнице(params.get("path") or "")
            if путь is None:
                await _спан_тула("fs.write_text_file", "denied", path=str(params.get("path") or "")[:200])
                _инк("abop_acp_fs_total", outcome="denied")
                raise _Отказ("путь вне песочницы прогона")
            путь.parent.mkdir(parents=True, exist_ok=True)
            путь.write_text(str(params.get("content") or ""), encoding="utf-8", newline="\n")
            await _спан_тула("fs.write_text_file", "ok", path=путь.name[:200])
            _инк("abop_acp_fs_total", outcome="ok")
            return {}
        if method == "session/request_permission":
            return await _разрешение(agent, fam_key, started_by, run_id, params)
        raise _Отказ(f"метод {method} не поддерживается мостом", code=-32601)

    транспорт = await _поднять_движок(cmd, str(песочница))
    мост = _Мост(транспорт, песочница=песочница, обработчик=_хендлер)
    try:
        await мост.запустить()
        await мост.запрос("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"read_text_file": True, "write_text_file": True}},
            "clientInfo": {"name": "abop", "version": "1"}}, таймаут=30.0)
        sess = await мост.запрос("session/new", {"cwd": str(песочница), "mcpServers": []}, таймаут=30.0)
        session_id = str(sess.get("sessionId") or "")

        async def _отмена() -> bool:
            if not job_id:
                return False
            from . import run_queue
            return run_queue.cancel_requested(job_id)

        задача = _задача_агенту(agent, contract, user_context)
        ответ = await мост.запрос(
            "session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": задача}]},
            таймаут=таймаут_прогона(), отменить=_отмена)
        стоп = str(ответ.get("stopReason") or "end_turn")
    finally:
        await мост.закрыть()

    # Песочница → артефакты: живое содержимое прогона видно отделу и после смерти временного каталога.
    файлы = {}
    for ф in sorted(песочница.rglob("*")):
        if ф.is_file():
            имя = str(ф.relative_to(песочница)).replace("\\", "/")
            файлы[имя] = base64.b64encode(ф.read_bytes()).decode()
    артефакты: list[dict] = []
    if файлы:
        try:
            from . import artifacts
            карт = artifacts.сохранить(файлы, отдел=fam_key, тул="acp", прогон=str(run_id),
                                       actor=started_by) or {}
            артефакты = [x for x in (карт.get("артефакты") or []) if isinstance(x, dict)]
        except Exception as _ex:   # noqa: BLE001 — артефакты усиление, прогон не падает
            _лог("acp.artifacts_failed", run=str(run_id), error=f"{type(_ex).__name__}: {str(_ex)[:200]}")
    try:
        import shutil
        shutil.rmtree(песочница, ignore_errors=True)
    except Exception:   # noqa: BLE001
        pass

    агр = _агрегат(мост.уведомления)
    usage = агр.get("usage") or {}
    стоим = usage.get("cost") or {}
    рубли = float(стоим.get("amount") or 0.0) if (стоим.get("currency") or "RUB").upper() in ("RUB", "RUR", "") else 0.0
    _dur = time.perf_counter() - _t0

    result = {
        "run_id": str(run_id), "id": str(run_id),
        "agent_id": agent.get("id") or "",          # run_store.save пишет agent_id в журнал (PG-ветка)
        "contract_audit_id": agent.get("contract_audit_id") or "",
        "engine": "acp", "started_by": started_by, "family": agent.get("family") or "",
        "acp": {"вывод": агр.get("вывод") or "", "stop_reason": стоп,
                "туры": агр.get("туры") or [], "usage": usage,
                "артефакты": [{"id": a.get("id"), "имя": a.get("имя")} for a in артефакты]},
        "skill_outputs": [{"skill": "acp", "structured": {
            "вывод": (агр.get("вывод") or "")[:2000], "stop_reason": стоп,
            "туры": len(агр.get("туры") or []), "файлы": [a.get("имя") for a in артефакты]}}],
        "findings": [], "delivery": [],
        "summary_lines": [(агр.get("вывод") or "").strip()[:400] or f"внешний движок: {стоп}"],
        "run_metrics": {
            "cost": {"rub": рубли, "input_tokens": int(usage.get("used") or 0), "output_tokens": 0,
                     "валюта": стоим.get("currency") or "", "сумма": стоим.get("amount") or 0.0},
            "engine": "acp", "duration_ms": round(_dur * 1000, 1),
            "timings": {"total_ms": round(_dur * 1000, 1)}},   # run_store: seconds в журнале
    }
    if user_context:
        result["user_context"] = user_context[:2000]
    if trigger:
        result["trigger"] = {"id": trigger.get("id"), "type": (trigger.get("trig") or {}).get("type"),
                             "title": trigger.get("title")}
    _лог("acp.run.done", run=str(run_id), agent=agent.get("id"), family=agent.get("family") or "",
         stop=стоп, tours=len(агр.get("туры") or []), files=len(артефакты), ms=round(_dur * 1000, 1))
    _инк("abop_runs_total", family=agent.get("family") or "-", ok=str(стоп == "end_turn").lower())
    try:
        from . import observability as obs
        obs.observe("abop_run_seconds", _dur, family=agent.get("family") or "-")
    except Exception:   # noqa: BLE001 — метрика не важнее результата
        pass
    if рубли:
        _инк("abop_run_cost_rub_total", val=рубли)

    saved = await run_store.save(result)
    # §5.7: траты вирт-ключа — та же точка, что у внутреннего движка: после сохранения,
    # по итоговой цене прогона. Атрибуция не важнее результата.
    if llm_key:
        try:
            from . import llm_keys as _lk
            await _lk.списать(llm_key, рубли, str(saved["id"]))
            await _lk.отметить_использование(llm_key)
        except Exception as _kex:  # noqa: BLE001
            _лог("acp.key_charge_failed", run=str(saved["id"]), key=llm_key,
                 error=f"{type(_kex).__name__}: {str(_kex)[:200]}")
    await audit_store.record(started_by, "agent.run", saved["id"],
                             {"agent_id": agent.get("id"), "engine": "acp", "stop_reason": стоп,
                              "tool_calls": len(агр.get("туры") or []), "files": len(артефакты)},
                             severity="info")
    return {"saved": saved, "result": result}


def _задача_агенту(agent: dict, contract: dict, user_context: str) -> str:
    """Текст задачи движку: кто агент, его контракт, предмет работы. Данные Data Plane не едут."""
    части = [
        f"Ты — агент «{agent.get('name') or agent.get('id')}» системы ABOP, отдел: {agent.get('family') or '—'}.",
        "Реши задачу по контракту. Файлы пиши в текущий каталог — они станут артефактами прогона.",
        "КОНТРАКТ: " + json.dumps(contract or {}, ensure_ascii=False)[:6000],
    ]
    if str(user_context or "").strip():
        части.append("ПРЕДМЕТ РАБОТЫ:\n" + str(user_context)[:20000])
    return "\n\n".join(части)[:30000]


async def _разрешение(agent: dict, fam_key: str, actor: str, run_id: str, params: dict) -> dict:
    """session/request_permission → заявка HITL; ждём решения поллингом до таймаута.

    approve = первая allow-опция (allow_once/allow_always); reject = reject-опция, а если
    движок привёл только allow — outcome «cancelled» (мост отказал, движение остановлено).
    Таймаут — то же самое: движку отказ, заявка остаётся в контуре для ручного решения."""
    from . import hitl_store

    опции = [о for о in (params.get("options") or []) if isinstance(о, dict)]
    тул = dict(params.get("toolCall") or {})
    заголовок = str(тул.get("title") or тул.get("name") or "действие внешнего движка")[:200]
    описания = "; ".join(f"{о.get('optionId')}={о.get('name')} ({о.get('kind') or '?'})"
                         for о in опции)[:400] or "опций нет"
    item = await hitl_store.create(
        run_id=str(run_id), agent_id=agent.get("id") or "", family=fam_key,
        node="acp", title=f"Разрешение движка: {заголовок}", channel="acp", to_addr="",
        addressed_to=actor, requested_by=actor,
        payload={"cfg": {"options": опции, "toolCall": {k: тул.get(k) for k in ("toolCallId", "title", "name", "kind")}},
                 "agent_name": agent.get("name"), "описание": описания, "tool": "acp"})
    _лог("acp.permission_asked", run=str(run_id), hitl=item["id"], title=заголовок)

    конец = time.monotonic() + таймаут_разрешения()
    состояние = "pending"
    while time.monotonic() < конец:
        await asyncio.sleep(_ШАГ_ОЖИДАНИЯ)
        актуал = await hitl_store.get(item["id"]) or {}
        состояние = str(актуал.get("state") or "pending")
        if состояние != "pending":
            break
    if состояние == "approved":
        allow = next((о for о in опции if str(о.get("kind") or "").startswith("allow")), None)
        if allow is None:
            allow = next((о for о in опции if о.get("optionId")), None)
        if allow is None:
            return {"outcome": {"outcome": "cancelled"}}
        _лог("acp.permission_allowed", run=str(run_id), hitl=item["id"], option=str(allow.get("optionId")))
        return {"outcome": {"outcome": "selected", "optionId": str(allow.get("optionId"))}}
    if состояние == "rejected":
        reject = next((о for о in опции if str(о.get("kind") or "").startswith("reject")), None)
        if reject is None:
            return {"outcome": {"outcome": "cancelled"}}
        _лог("acp.permission_rejected", run=str(run_id), hitl=item["id"], option=str(reject.get("optionId")))
        return {"outcome": {"outcome": "selected", "optionId": str(reject.get("optionId"))}}
    _лог("acp.permission_timeout", run=str(run_id), hitl=item["id"])
    return {"outcome": {"outcome": "cancelled"}}   # заявка остаётся pending в контуре

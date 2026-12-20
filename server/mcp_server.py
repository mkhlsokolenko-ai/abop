# -*- coding: utf-8 -*-
"""MCP-сервер ABOP: чужой агент работает с процессами и данными организации под её правами.

**Зачем.** По обзору рынка 2026 первая из девяти критических способностей платформы управления
агентами — единый реестр агентов НЕЗАВИСИМО от того, где они развёрнуты. ABOP управлял только
теми, кого сам породил. ADR-028 отвечал на это замыслом «конверт НАД чужим рантаймом», но в коде
его не было. MCP — ровно тот протокол, по которому чужой агент (Claude, Copilot, LangGraph)
работает внутри нашего конверта, не переезжая в ABOP.

**Три правила, из которых следует всё остальное.**

1. *Ни одного самостоятельного обращения к сторам.* Каждый инструмент — обёртка над функцией,
   которой уже пользуется HTTP-API. Второй путь к данным означал бы второй набор проверок, то
   есть рано или поздно расхождение — ровно то, из-за чего в `server/` три недели жил чужой
   шлюз со своей аутентификацией и своей моделью пользователя.
2. *Та же аутентификация и те же гейты.* Bearer разбирает `web_api.user` — multi-issuer JWKS,
   кэш верифицированных токенов, fail-closed. ABAC по отделу отрабатывает внутри тех же функций.
   Внешний агент не получает того, чего не получает человек с тем же токеном.
3. *Наружу не действуем.* Письмо, задача, публикация идут в ABOP через OUT-узел с
   подтверждением человека; отдать их чужому агенту мимо этой цепочки значит отдать право
   действовать от имени организации. Отдельное решение и отдельный заход.

   Две записи всё же есть, и обе — в СОБСТВЕННЫЕ записи ABOP, а не во внешний мир:
   `register_agent` (агент заявляет о себе в реестр) и `report_run` (сообщает о работе на
   участке). Без них конверт над чужим рантаймом остаётся читалкой: агента некуда посадить и
   нечем подтвердить, что он работает. Отчёт помечается как отчёт и подтверждает участок слабее
   собственного прогона — эта разница доезжает до карты.

**Выключен по умолчанию** — монтируется только при `ABOP_MCP=1`. Продукт ещё не в эксплуатации
(тридцать прогонов за всё время), и новая сетевая поверхность поверх всех данных включается
осознанно, а не фактом обновления образа.
"""
from __future__ import annotations

import contextlib as _contextlib
import json
import os
from datetime import date, datetime

# Инструменты чтения берём из набора, который УЖЕ есть у внутренних агентов. Список здесь — это
# выбор «что отдаём наружу», а не второе определение инструментов: тела и описания общие.
ЧТЕНИЕ_ИЗ_НАБОРА_АГЕНТА = ("data_query", "data_get", "data_schema",
                           "audit1c_graph", "audit1c_checks",
                           # кейс открытой e-com-платформы: партнёр должен уметь спросить, что не
                           # так с его карточками, своим агентом и до отправки на витрину
                           "feed_checks", "feed_scorecard")
СВОИ = ("process_map", "process_liveness", "process_coverage", "agents_list")
# Записи в собственные записи ABOP. Наружу по-прежнему не действуем — см. докстринг и тест
# test_наружу_не_выставлено_ни_одного_действия.
ЗАПИСЬ = ("register_agent", "report_run")
# Тулы отдела и их результаты (ADR-101, срез 2). Это НЕ действия наружу: контейнер считает
# внутри, сеть по умолчанию выключена; наружу по-прежнему не уходит ни письмо, ни задача,
# ни команда мимо OUT-узлов. Исполнение — через skill_tools.run_tool: те же гейты, что у
# внутренних агентов (guardrails, отдел-скоуп тулa, артефакты как носитель результата).
ИНСТРУМЕНТЫ_ОТДЕЛА = ("dept_tools", "dept_tool_run", "artifact_get")
ПРЕДЕЛ_ОТВЕТА = 20000


def включён() -> bool:
    return (os.getenv("ABOP_MCP") or "").strip().lower() in ("1", "true", "yes")


def имена_инструментов() -> list[str]:
    """Что отдаётся наружу. Отдельной функцией — чтобы тест сверял намерение с реальностью."""
    return list(ЧТЕНИЕ_ИЗ_НАБОРА_АГЕНТА) + list(СВОИ) + list(ЗАПИСЬ) + list(ИНСТРУМЕНТЫ_ОТДЕЛА)


def _лог(событие: str, **поля) -> None:
    try:
        from . import observability as obs
        obs.log_event("info", событие, **поля)
    except Exception:  # noqa: BLE001 — наблюдаемость не вправе ронять вызов инструмента
        pass


def _ответ(данные) -> str:
    """Ответ инструмента с потолком размера — и ЧЕСТНЫМ признаком, что он сработал.

    Прежде ответ резался по символам. Для списка на 24 записи это означало обрыв посреди JSON:
    клиент получал «[{"id": "PRJ…» без закрывающей скобки, не мог его разобрать и показывал
    «записей нет». Данные были, ответ был — а выглядело как пустая сущность. Обрыв молча
    превращался во враньё, поэтому:

    * список режется ПО ЭЛЕМЕНТАМ и заворачивается в объект с признаком `truncated`, числом
      отданных и общим числом — агент видит, что выборку надо сузить;
    * остальное режется по символам, но тоже с признаком, а не молча.
    """
    if isinstance(данные, str):
        if len(данные) <= ПРЕДЕЛ_ОТВЕТА:
            return данные
        return json.dumps({"truncated": True, "limit": ПРЕДЕЛ_ОТВЕТА,
                           "hint": "ответ обрезан: сузьте запрос",
                           "text": данные[:ПРЕДЕЛ_ОТВЕТА - 200]}, ensure_ascii=False)

    целиком = json.dumps(данные, ensure_ascii=False, default=str)
    if len(целиком) <= ПРЕДЕЛ_ОТВЕТА:
        return целиком

    if isinstance(данные, list):
        влезло: list = []
        for элемент in данные:
            проба = влезло + [элемент]
            if len(json.dumps(проба, ensure_ascii=False, default=str)) > ПРЕДЕЛ_ОТВЕТА - 300:
                break
            влезло = проба
        return json.dumps({"truncated": True, "returned": len(влезло), "total": len(данные),
                           "hint": "ответ обрезан по размеру: сузьте выборку (limit, фильтр)",
                           "rows": влезло}, ensure_ascii=False, default=str)

    return json.dumps({"truncated": True, "limit": ПРЕДЕЛ_ОТВЕТА,
                       "hint": "ответ обрезан: сузьте запрос",
                       "text": целиком[:ПРЕДЕЛ_ОТВЕТА - 200]}, ensure_ascii=False)


def _кто() -> dict:
    """Пользователь из Bearer — тем же кодом, что у HTTP-API, без своей копии разбора.

    Зовём СИНХРОННЫЙ разбор и сами ставим арендатора: инструмент MCP исполняется вне
    HTTP-зависимостей, и без этой постановки он читал бы данные арендатора по умолчанию.
    Импорты внутри: без ABOP_MCP=1 fastmcp не нужен.
    """
    from fastmcp.server.dependencies import get_http_request
    from . import web_api, tenancy as _ар
    u = web_api.личность(get_http_request())
    _ар.установить(u.get("tenant_active") or u.get("tenant"))
    return u


# ── шлюзы отдела (§5.12): тонкий прокси над реестром, своей поверхности данных нет ─────────
_ПОДПРИЛ: dict[str, object] = {}    # gid → смонтированное под-приложение FastMCP
_СТЕКИ: dict[str, _contextlib.AsyncExitStack] = {}

# Журнал вызовов шлюзов (кольцевой буфер в памяти): «кто, какой тул, разрешено/отказ» —
# виден в карточке шлюза. Рестарт процесса чистит: полный след вызова живёт в observability
# (mcp.gateway.call / call_refused в docker logs) — здесь витрина для экрана настройки.
_ЖУРНАЛ: dict[str, list[dict]] = {}
_ЖУРНАЛ_ПРЕДЕЛ = 200


def _запись_журнала(gid: str, actor: str, server: str, tool: str, ok: bool, note: str = "") -> None:
    """Кольцевой буфер последних вызовов шлюза: новые сверху, старше предела — долой."""
    из = datetime.now().isoformat(timespec="seconds")
    ряд = {"ts": из, "actor": actor, "server": server, "tool": tool,
           "ok": ok, "note": note[:200]}
    lst = _ЖУРНАЛ.setdefault(str(gid or ""), [])
    lst.append(ряд)
    if len(lst) > _ЖУРНАЛ_ПРЕДЕЛ:
        del lst[:len(lst) - _ЖУРНАЛ_ПРЕДЕЛ]


def журнал_шлюза(gid: str) -> list[dict]:
    """Витрина журнала для ручки роутов: свежие записи первыми."""
    return list(reversed(_ЖУРНАЛ.get(str(gid or ""), [])))


def _привязки(шлюз: dict) -> set[tuple[str, str]] | None:
    """Набор пар (сервер, тул), доступных шлюзу. None = «все, включая новые»: шлюз наследует
    ВСЕ тулы отдела (дефолт по решению владельца 11.12: конверт отдела не сужается сам), и
    новый тул реестра становится виден без правки шлюза.

    Режим «только выбранные» (`tools_mode: selected`, Д3) возвращает МНОЖЕСТВО — возможно,
    пустое: ноль выбранных это осознанный ноль, а не тихий возврат к отделу. Снять все
    галочки и получить весь отдел — та дыра, из-за которой режимы развели: снятие галочки
    не должно расширять доступ. Непривязанный тул для шлюза не существует ни в витрине,
    ни на вызове."""
    режим = str((шлюз or {}).get("tools_mode") or "all")
    сырые = (шлюз or {}).get("tools")
    пары: set[tuple[str, str]] = set()
    for п in сырые if isinstance(сырые, list) else []:
        if not isinstance(п, dict):
            continue
        с = str(п.get("server") or "").strip()
        т = str(п.get("tool") or "").strip()
        if с and т:
            пары.add((с, т))
    if режим == "selected":
        return пары
    return пары or None


def _ворота_шлюза(шлюз: dict, u: dict) -> str:
    """Кто может пользоваться шлюзом: пустая строка = можно. Уровень доступа проверяют
    ручки создания (routes/mcp_gateways.py); здесь — только принадлежность отделу.
    admin ('*') проходит везде: это тот же человек, что видит все шлюзы в настройках.
    Шлюз «*» — общий организации; шлюз без отдела (`""`) — только admin (fail-closed, 17.12)."""
    отдел = str((шлюз or {}).get("department") or "")
    мой = str(u.get("department") or "")
    if мой == "*" or отдел == "*":
        return ""
    if отдел and мой == отдел:
        return ""
    if not отдел:
        return "шлюз без отдела: доступен только admin"
    return f"шлюз отдела «{отдел}»: ваш отдел — {мой or '—'}"


_ПОЧЕМУ_ОТКАЗ = {"no_grant": "не выдан", "denied": "запрещён", "narrowed_out": "вне сужения",
                 "ceiling": "выше потолка", "no_dept": "у вызывающего нет отдела",
                 "not_ready": "стор прав не готов"}


async def _клиент_допущен(u: dict) -> str:
    """Headless-клиент (`mcp-*`, G8) — по записи в realm на КАЖДЫЙ вызов: открытая сессия не
    переживает ни отключения, ни конца срока, ни смены отдела. Отдел берём из realm, а не из
    токена. Пустая строка = допущен, иначе текст отказа. У людей и прочих токенов — сразу пусто."""
    if not u.get("service"):
        return ""
    from .rights import subjects
    rec = await subjects.service(str(u.get("sub") or ""))
    if rec is None:
        return "сервисный аккаунт клиента не найден в realm — клиент отозван"
    if not rec.get("enabled", True):
        return "сервисный аккаунт клиента отключён"
    if str(rec.get("until") or "") and str(rec["until"]) < date.today().isoformat():
        return f"срок сервисного аккаунта истёк ({rec['until']})"
    if not rec.get("dept_id") or rec.get("dept_id") == "*":
        return "у сервисного аккаунта нет отдела-владельца"
    u["department"] = rec["dept_id"]
    return ""


class _ГейтТулов:
    """Гейт G8 по готовому эффекту вызывающего: один вердикт (`read` на `tool:<сервер>`, с сужением
    до тула) — для витрины и для вызова. Отказ вызова пишется строкой аудита, перечисление — нет:
    десять скрытых тулов ≠ десять строк."""

    def __init__(self, gates, eff):
        self._g, self._eff = gates, eff

    def проверить(self, сервер: str, тул=None, *, audit: bool = False):
        return self._g.effect_gate("mcp", self._eff, "read", "tool", сервер, True, item=тул, audit=audit)


async def _гейт_тулов(u: dict):
    """Гейт G8 (`mcp`) по эффекту вызывающего, посчитанному на этот вызов (`gates.caller_effect`).
    None — гейт выключен: живёт прежняя проверка (отдел + привязки + scope реестра), ничего не
    считается и не пишется."""
    from .rights import gates
    if (await gates.modes()).get("mcp", "off") == "off":
        return None
    return _ГейтТулов(gates, await gates.caller_effect(u))


async def _вызывающий(шлюз: dict) -> tuple[dict, str, object]:
    """Кто зовёт шлюз, пускаем ли его и гейт прав: (пользователь, отказ, гейт тулов | None)."""
    u = _кто()
    отказ = await _клиент_допущен(u)
    if not отказ:
        отказ = _ворота_шлюза(шлюз, u)
    return u, отказ, (None if отказ else await _гейт_тулов(u))


def собрать_шлюз(шлюз: dict):
    """FastMCP одного шлюза (§5.12). Тонкий прокси над утверждёнными серверами реестра:
    mcp_servers показывает серверы отдела с ценой контекста, mcp_tool зовёт через
    mcp_client — те же гейты, что у внутренних агентов (approved + видимость отдела).
    Тир S — «только посмотреть»: вызов запрещается здесь, честным текстом, без
    молчаливого понижения. Привязки `tools` (11.12): пусто — весь отдел (дефолт),
    задано — витрина точна до тула, непривязанный тул не существует для шлюза.
    Режим `tools_mode: selected` (Д3): ноль выбранных — осознанный ноль, не расширение.
    Гейт G8 плана прав (шаг 4): сервер без строки прав и тул вне сужения для вызывающего
    не существуют — и в витрине, и на вызове; эффект считается на каждый вызов."""
    from fastmcp import FastMCP

    from . import mcp_registry

    имя = str((шлюз or {}).get("name") or (шлюз or {}).get("id") or "шлюз")
    тир = str((шлюз or {}).get("tier") or "M").upper()
    привязки = _привязки(шлюз)
    gid = str(шлюз.get("id") or "")
    mcp = FastMCP(имя)

    @mcp.tool(name="mcp_servers",
              description="утверждённые MCP-серверы вашего шлюза: имя, ту́лы и цена контекста — "
                          "вызов тулa через mcp_tool")
    async def mcp_servers(args: dict | None = None) -> str:
        u, отказ, гейт = await _вызывающий(шлюз)
        if отказ:
            return _ответ({"error": отказ})
        отдел = str(шлюз.get("department") or "")
        карточки = []
        for с in mcp_registry.утверждённые_для(отдел):
            тулы = [str(t.get("name") or "") for t in (с.get("tools") or [])]
            if привязки is not None:
                # нарезанный шлюз: тулы, не привязанные к нему, для агента не существуют
                тулы = [т for т in тулы if (str(с["id"]), т) in привязки]
            if гейт is not None:
                # права доступа (G8): сервер без строки для вызывающего скрыт, тулы вне сужения отрезаны
                if not гейт.проверить(str(с["id"])).allow:
                    continue
                тулы = [т for т in тулы if гейт.проверить(str(с["id"]), т).allow]
                if not тулы:
                    continue
            if привязки is not None and not тулы:
                continue
            карточки.append({"id": с["id"], "title": с.get("title") or с["id"],
                             "tools": тулы,
                             "ctx": с.get("ctx") or mcp_registry.цена_сервера(с)})
        _лог("mcp.gateway.servers", gateway=шлюз.get("id"),
             actor=u.get("name") or u.get("sub"), department=отдел, найдено=len(карточки))
        return _ответ(карточки)

    @mcp.tool(name="mcp_tool",
              description='вызвать тул утверждённого сервера шлюза — args: {"сервер":"erp-tools",'
                          '"тул":"search","вход":{...}}. Тир S запрещает вызовы: это шлюз чтения')
    async def mcp_tool(args: dict | None = None) -> str:
        u, отказ, гейт = await _вызывающий(шлюз)
        if отказ:
            return _ответ({"error": отказ})
        if тир == "S":
            return _ответ({"error": f"шлюз «{имя}» — тир S (чтение): вызовы тулов запрещены; "
                                    "заведите шлюз тира M или L"})
        a = dict(args or {})
        сервер = str(a.get("сервер") or a.get("server") or "").strip()
        тул = str(a.get("тул") or a.get("tool") or "").strip()
        if not сервер or not тул:
            return _ответ({"error": 'args: {"сервер": id из mcp_servers, "тул": имя тула, "вход": {...}}'})
        actor = str(u.get("name") or u.get("sub") or "mcp")
        if привязки is not None and (сервер, тул) not in привязки:
            _запись_журнала(gid, actor, сервер, тул, False, "нет привязки к шлюзу")
            _лог("mcp.gateway.call_refused", gateway=gid, server=сервер, tool=тул, actor=actor)
            видно = ", ".join(sorted(f"{с}:{т}" for с, т in привязки)) or "—"
            return _ответ({"error": f"тул «{сервер}:{тул}» не привязан к шлюзу «{имя}» — "
                                    f"агентам этого шлюза видно только: {видно[:400]}"})
        if гейт is not None:
            d = гейт.проверить(сервер, тул, audit=True)
            if not d.allow:
                код = d.verdict.code if d.verdict is not None else "no_grant"
                _запись_журнала(gid, actor, сервер, тул, False, "права доступа: " + _ПОЧЕМУ_ОТКАЗ.get(код, код))
                _лог("mcp.gateway.call_denied", gateway=gid, server=сервер, tool=тул, actor=actor, code=код)
                return _ответ({"error": f"тул «{сервер}:{тул}» недоступен вам по правам доступа: "
                                        f"{_ПОЧЕМУ_ОТКАЗ.get(код, код)}", "code": код})
        from . import mcp_client
        _лог("mcp.gateway.call", gateway=шлюз.get("id"), server=сервер, tool=тул,
             actor=u.get("name") or u.get("sub"))
        _запись_журнала(gid, actor, сервер, тул, True)
        # Семья — отдел ЗВОНЯЩЕГО (гейт шлюза уже сверил его со своим): чужих прав не выдаём.
        return await mcp_client.вызвать_по_имени(
            f"mcp:{сервер}:{тул}",
            dict(a.get("вход") if isinstance(a.get("вход"), dict) else {}),
            family=str(u.get("department") or ""),
            actor=actor)
    return mcp


async def смонтировать_шлюз(app, шлюз: dict) -> bool:
    """Поднять endpoint /mcp/{id} для одного шлюза. Живой монтаж после старта: шлюз,
    созданный из UI, не должен требовать рестарта. False — выключен или не собрался."""
    if not включён():
        return False
    gid = str((шлюз or {}).get("id") or "")
    if not gid:
        return False
    try:
        # path="/" — как у базового монтирования, иначе fastmcp вешает /mcp/{gid}/mcp.
        под = собрать_шлюз(шлюз).http_app(path="/")
        app.mount(f"/mcp/{gid}", под)
        # Lifespan под-приложения (менеджер сессий) стартуем сразу: у родителя startup
        # уже отработал, событий не будет — тот же приём, что у базового подключения.
        стек = _contextlib.AsyncExitStack()
        await стек.enter_async_context(под.lifespan(под))
        _ПОДПРИЛ[gid] = под
        _СТЕКИ[gid] = стек
        _лог("mcp.gateway.mounted", gateway=gid, path=f"/mcp/{gid}")
        return True
    except Exception as ex:  # noqa: BLE001 — один шлюз не должен ронять ручку создания
        _лог("mcp.gateway.mount_fail", gateway=gid, error=f"{type(ex).__name__}: {ex}")
        return False


async def размонтировать_шлюз(app, gid: str) -> None:
    """Снять endpoint шлюза: маршрут вынимается из таблицы, lifespan закрывается."""
    gid = str(gid or "")
    app.router.routes = [r for r in app.router.routes
                         if getattr(r, "path", "") != f"/mcp/{gid}"]
    стек = _СТЕКИ.pop(gid, None)
    if стек:
        await стек.aclose()
    _ПОДПРИЛ.pop(gid, None)
    _лог("mcp.gateway.unmounted", gateway=gid)


def собрать():
    """Собрать FastMCP со всеми инструментами. Импорты внутри: без ABOP_MCP=1 они не нужны."""
    from fastmcp import FastMCP

    from cli import ape

    from . import process_store, skill_tools, web_api
    # Домены уезжают из монолита (ADR-052). Ручки карты уже там, и звать их надо по новому
    # адресу: `web_api.process_coverage` перестал существовать молча — вызов инструмента падал,
    # а статическая проверка имён этого не видела, потому что обращение идёт через точку к
    # чужому модулю. Теперь импорт явный, и его сторожит тест, который инструменты ВЫЗЫВАЕТ.
    from .routes import agents as _агенты
    from .routes import process as _процесс

    mcp = FastMCP("ABOP")

    # ── инструменты чтения, общие с внутренними агентами ────────────────────────────────────
    def _обёртка(tool_name: str):
        async def инструмент(args: dict | None = None) -> str:
            u = _кто()
            web_api.require_level(u, "analyst")   # явный гейт даже на чтении: см. тест
            fn = (ape.AGENT_TOOLS.get(tool_name) or (None,))[0]
            if fn is None:
                return _ответ({"error": "инструмент не зарегистрирован в ядре: " + tool_name})
            _лог("mcp.tool", tool=tool_name, actor=u.get("name") or u.get("sub"),
                 department=u.get("department"))
            return _ответ(fn(args or {}))
        return инструмент

    for имя in ЧТЕНИЕ_ИЗ_НАБОРА_АГЕНТА:
        mcp.tool(name=имя, description=skill_tools.DESCRIPTIONS.get(имя) or имя)(_обёртка(имя))

    # ── то, ради чего к ABOP и приходят: процесс, в который посажены агенты ──────────────────
    @mcp.tool(name="process_map",
              description='карта процессов организации: уровни, операции и посаженные на них '
                          'агенты — args: {"layer": "as-is|to-be"}, по умолчанию as-is')
    async def process_map(args: dict | None = None) -> str:
        u = _кто()
        web_api.require_level(u, "analyst")
        слой = str((args or {}).get("layer") or "as-is").lower()
        if слой not in ("as-is", "to-be"):
            return _ответ({"error": "layer: as-is или to-be"})
        # Карту целиком видят все — процесс стоит между чужими и без них не читается (ADR-045).
        # Правка чужой области закрыта, но сюда наружу правки и не выставлены.
        срез = await process_store.projection(process_store.КАРТА, layer=слой)
        _лог("mcp.tool", tool="process_map", actor=u.get("name") or u.get("sub"), layer=слой)
        return _ответ({"layer": слой, "revision": срез.get("revision"),
                       "tree": срез.get("tree"), "seats": срез.get("seats") or []})

    @mcp.tool(name="process_liveness",
              description='подтверждение карты прогонами: по каждому участку число прогонов за '
                          'окно и состояние подтверждён|тихо|осиротел — args: {"window": "24h|7d|30d"}')
    async def process_liveness(args: dict | None = None) -> str:
        from fastapi import Response
        u = _кто()
        окно = str((args or {}).get("window") or "7d")
        данные = await _процесс.process_liveness(Response(), окно, u)
        _лог("mcp.tool", tool="process_liveness", actor=u.get("name") or u.get("sub"), window=окно)
        return _ответ(данные)

    @mcp.tool(name="process_coverage",
              description='где агенты и где дыры: по каждой операции агент и состояние, '
                          'доля подтверждённых прогонами, перечень пробелов — '
                          'args: {"window": "24h|7d|30d"}')
    async def process_coverage(args: dict | None = None) -> str:
        from fastapi import Response
        u = _кто()
        окно = str((args or {}).get("window") or "7d")
        данные = await _процесс.process_coverage(Response(), окно, u)
        _лог("mcp.tool", tool="process_coverage", actor=u.get("name") or u.get("sub"))
        return _ответ(данные)

    @mcp.tool(name="agents_list",
              description="агенты, доступные вашему отделу (ABAC): имя, семья, версия, "
                          "автономия, статус развёртывания")
    async def agents_list(args: dict | None = None) -> str:
        u = _кто()
        данные = await _агенты.agents_list("", False, u)   # ABAC по отделу — внутри ручки
        _лог("mcp.tool", tool="agents_list", actor=u.get("name") or u.get("sub"))
        return _ответ(данные)

    # ── тулы отдела: тот же каталог и то же исполнение, что у внутренних агентов (ADR-101) ─────
    @mcp.tool(name="dept_tools",
              description="тулы, доступные вашему отделу (общие + вашего отдела; чужих для вас "
                          "не существует): расчёты, OCR, документы. Запуск — dept_tool_run")
    async def dept_tools(args: dict | None = None) -> str:
        u = _кто()
        web_api.require_level(u, "analyst")
        from . import department_tools as _отд
        семья = str(u.get("department") or "")
        карточки = [{"id": str(т.get("id") or ""),
                     "название": str(т.get("название") or т.get("id") or ""),
                     "описание": str(т.get("описание") or "")[:200]}
                    for т in _отд.тулы_для(семья)]
        _лог("mcp.tool", tool="dept_tools", actor=u.get("name") or u.get("sub"),
             department=семья, найдено=len(карточки))
        return _ответ(карточки)

    @mcp.tool(name="dept_tool_run",
              description='запустить тул отдела — args: {"тул":"<id из dept_tools>","вход":{...},'
                          '"файлы":{"имя": base64}}. Контейнер считает внутри ABOP, сеть выключена; '
                          'файлы результата вернутся АРТЕФАКТАМИ (id) — забрать artifact_get')
    async def dept_tool_run(args: dict | None = None) -> str:
        u = _кто()
        web_api.require_level(u, "analyst")
        a = dict(args or {})
        имя = str(a.get("тул") or a.get("tool") or "").strip()
        if not имя:
            return _ответ({"error": 'args: {"тул": id из dept_tools, "вход": {...}, "файлы": {имя: base64}}'})
        from . import department_tools as _отд
        семья = str(u.get("department") or "")
        if _отд.найти(имя, семья) is None:
            return _ответ({"error": f"тул «{имя}» не найден: видны общие и тулы вашего отдела (dept_tools)"})
        вызов = dict(a.get("вход") if isinstance(a.get("вход"), dict) else {})
        if isinstance(a.get("файлы"), dict):
            вызов["файлы"] = a["файлы"]
        _лог("mcp.tool", tool="dept_tool_run", actor=u.get("name") or u.get("sub"),
             name=имя, department=семья)
        # Через run_tool — не вторым путём: guardrails, отдел-скоуп и артефакты те же, что у
        # внутренних агентов. sid="mcp": конверта у чужого агента нет, тул разрешён отделом.
        из = await skill_tools.run_tool("mcp", имя, вызов,
                                        actor=str(u.get("name") or u.get("sub") or "mcp"),
                                        family=семья)
        return _ответ(из)

    @mcp.tool(name="artifact_get",
              description='артефакт результата тулa — args: {"id":"..."}: метаданные + base64, '
                          "если влезает в предел ответа; большие файлы — GET /api/artifacts/{id}")
    async def artifact_get(args: dict | None = None) -> str:
        u = _кто()
        web_api.require_level(u, "analyst")
        from . import artifacts as _арт
        ид = str((args or {}).get("id") or "").strip()
        к = _арт.карточка(ид, отдел_читателя=str(u.get("department") or ""))
        if к is None:
            return _ответ({"error": "артефакт не найден"})   # чужой = несуществующий, как у тулов
        rec = _арт.получить(ид)
        b64 = str((rec or {}).get("b64") or "")
        if len(b64) <= ПРЕДЕЛ_ОТВЕТА - 600:
            к["b64"] = b64
        else:
            к["b64_символов"] = len(b64)
            к["hint"] = f"файл больше предела ответа: GET /api/artifacts/{id}"
        _лог("mcp.tool", tool="artifact_get", actor=u.get("name") or u.get("sub"), id=ид)
        return _ответ(к)

    @mcp.tool(name="register_agent",
              description='заявить о себе в реестр ABOP: агент чужого рантайма получает место '
                          'в организации — args: {"name":"...","runtime":"langgraph|copilot-studio|'
                          'agentforce|bedrock|crewai|autogen|n8n|другой","family":"...",'
                          '"autonomy_max":"A0..A4","endpoint":"..."} . Конверт объявленный: '
                          'графа у ABOP нет, автоматически он не проверяется')
    async def register_agent(args: dict | None = None) -> str:
        u = _кто()
        данные = await _процесс.agents_register_external(dict(args or {}), u)
        _лог("mcp.tool", tool="register_agent", actor=u.get("name") or u.get("sub"))
        return _ответ(данные)

    @mcp.tool(name="report_run",
              description='сообщить о выполненной работе на участке карты — args: '
                          '{"audit_id":"...","op_ids":["o1"],"ok":true,"summary":"..."} . '
                          'Принимается только по операциям, на которые агент посажен; в карте '
                          'участок помечается «со слов агента»')
    async def report_run(args: dict | None = None) -> str:
        u = _кто()
        данные = await _процесс.runs_report_external(dict(args or {}), u)
        _лог("mcp.tool", tool="report_run", actor=u.get("name") or u.get("sub"))
        return _ответ(данные)

    return mcp


def подключить(app) -> bool:
    """Смонтировать MCP в основное приложение. False — выключен или не собрался."""
    if not включён():
        return False
    try:
        # path="/" — иначе fastmcp вешает свою ручку ещё раз внутри и адрес становится /mcp/mcp.
        под = собрать().http_app(path="/")
        app.mount("/mcp", под)

        # Менеджер сессий MCP живёт в lifespan СВОЕГО приложения. При монтировании в чужое
        # приложение этот lifespan не запускается сам, и первый же вызов падает с «task group was
        # not initialized». Поднимаем его событиями родителя — так же, как это делают остальные
        # фоновые части сервиса.
        стек = _contextlib.AsyncExitStack()

        @app.on_event("startup")
        async def _mcp_старт() -> None:   # noqa: ANN202
            await стек.enter_async_context(под.lifespan(под))
            _лог("mcp.lifespan_started")

        @app.on_event("shutdown")
        async def _mcp_стоп() -> None:    # noqa: ANN202
            await стек.aclose()

        _лог("mcp.mounted", tools=len(имена_инструментов()), path="/mcp")
        return True
    except Exception as ex:  # noqa: BLE001 — отсутствие fastmcp не должно ронять весь сервис
        _лог("mcp.mount_fail", error=f"{type(ex).__name__}: {ex}")
        return False

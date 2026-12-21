"""HTTP-клиенты к внешним сервисам, которые оборачивает MCP.

Всё, что уже развёрнуто на server-1 (sLAVA, 201.51.5.24), переиспользуется:
    * LLM + embeddings  -> RouteAI (routerai.ru, OpenAI-совместимый)
    * self-hosted LLM   -> vLLM на арендованной RTX 6000 (модели "local/*")
    * vector search     -> Qdrant (тот же инстанс, отдельные коллекции с префиксом)
    * reranker          -> RouteAI или /rerank живого sLAVA-API
"""
from __future__ import annotations

import asyncio
import os
from contextlib import contextmanager
from contextvars import ContextVar

import httpx

from .config import settings


# ─────── Фильтр каскада прогона (шаг 6 прав, G3): модели инициатора ───────
# `run_exec.execute_agent_run` заводит на прогон фильтр по правам инициатора, chat()/chat_stream()
# применяют его к готовой цепи — та же точка, что allow (R-04), только эффект считается вне запроса.
# Контекст копируется в дочерние задачи и потоки пула: вызовы навыков, арбитра и семантического выбора
# идут под одним фильтром. None (гейт off) — вызовы как прежде.
_ФИЛЬТР_КАСКАДА: ContextVar = ContextVar("llm_cascade_filter", default=None)


@contextmanager
def каскад_под_фильтром(фильтр):
    """Вызовы LLM внутри блока идут по цепи, которую вернул `фильтр` (цепь → цепь). None — блок ничего не меняет."""
    token = _ФИЛЬТР_КАСКАДА.set(фильтр)
    try:
        yield
    finally:
        _ФИЛЬТР_КАСКАДА.reset(token)


def _под_фильтром(цепь: list[str]) -> list[str]:
    """Сужение правами инициатора прогона; пустая цепь — ошибка политики с перечнем того, что отняли."""
    ф = _ФИЛЬТР_КАСКАДА.get()
    if ф is None:
        return цепь
    итог = list(ф(цепь) or [])
    if not итог:
        raise LLMPolicyError("права инициатора прогона: ни одна модель вызова ему не выдана ("
                             + ", ".join(str(m) for m in цепь[:6]) + ")")
    return итог


# ─────── Admission control: глобальный лимит одновременных LLM-вызовов к боксу ───────
# Семафор в runner — ПЕР-ПРОГОН; при N юзерах одновременно бокс получает N×concurrency вызовов и
# захлёбывается. Этот семафор — ПРОЦЕССНЫЙ (на все прогоны/запросы), держит нагрузку на LLM в рамках
# ёмкости бокса. Ожидающие встают в честную очередь, а не роняют инстанс. Настройка ABOP_LLM_MAX_INFLIGHT.
_INFLIGHT_MAX = max(1, int(os.getenv("ABOP_LLM_MAX_INFLIGHT", "12")))
_inflight_sem: asyncio.Semaphore | None = None


def _admission() -> asyncio.Semaphore:
    global _inflight_sem
    if _inflight_sem is None:                 # лениво: привязка к текущему event loop
        _inflight_sem = asyncio.Semaphore(_INFLIGHT_MAX)
    return _inflight_sem


def inflight_stats() -> dict:
    """Диагностика загрузки admission-семафора (для /metrics и наблюдаемости)."""
    s = _inflight_sem
    free = s._value if s is not None else _INFLIGHT_MAX  # noqa: SLF001
    return {"max": _INFLIGHT_MAX, "free": free, "busy": _INFLIGHT_MAX - free}


# ─────────────────────────── LLM (chat) ───────────────────────────

# Runtime-override LLM-эндпоинта (1-клик переключение бокса из UI, БЕЗ правки .env/рестарта).
# Задаётся POST /api/admin/llm → инжектится сюда; переживает рестарт (хранится в admin_config → PG).
# Задел под мультиноду: named-инстансы {name: {base_url, model, api_key}} → per-agent роутинг later.
_LLM_OVERRIDE: dict = {}   # {base_url, model, api_key} — перекрывает settings.local_llm_* если задан
_LLM_TIMEOUT = max(30, int(os.getenv("ABOP_LLM_TIMEOUT", "120")))               # облачный каскад
_LOCAL_LLM_TIMEOUT = max(30, int(os.getenv("ABOP_LOCAL_LLM_TIMEOUT", "300")))   # свой бокс: длинные схемы (explain 7000 ток.)


def _timeout_for(base_url: str) -> int:
    """Свой бокс отвечает дольше облака (генерация 5–7 тыс. токенов под нагрузкой) — иначе ReadTimeout
    молча откатывает каскад в RouteAI (платно)."""
    b = (base_url or "").rstrip("/")
    locals_ = {(settings.local_llm_base_url or "").rstrip("/"), str((_LLM_OVERRIDE or {}).get("base_url") or "").rstrip("/")} - {""}
    return _LOCAL_LLM_TIMEOUT if b in locals_ else _LLM_TIMEOUT


# FR-12/ADR-097 продолжение: выбор модели ПРОФИЛЯ из UI (Настройки → Модели, modelCfg в PG)
# теперь ДЕЙСТВИТЕЛЬНО определяет каскад: выбранная модель становится первой, остальной
# каскад из env — за ней (failover сохраняется). Кэш с TTL — горячий путь chat(), PG на каждый
# вызов модели был бы безумием; правка доезжает максимум за TTL или пином кэш-шины.
_PROFILE_MODELS: dict[str, str] = {}
_PROFILE_TS: float = 0.0


async def _обновить_профиль_модели() -> None:
    global _PROFILE_MODELS, _PROFILE_TS
    import time as _t
    try:
        from . import admin_store
        cfg = (await admin_store.all()).get("modelCfg") or {}
        _PROFILE_MODELS = {k: str((v or {}).get("model") or "")
                           for k, v in cfg.items() if isinstance(v, dict)}
        _PROFILE_TS = _t.time()
    except Exception:  # noqa: BLE001 — без PG дефолты из env
        _PROFILE_MODELS = {}


def start_profile_cache() -> None:
    """Фоновая задача: держать выбор профилей свежим (TTL 10 с) — правка в Настройках
    доезжает без деплоя; вызывается из startup."""
    async def _loop():
        while True:
            await _обновить_профиль_модели()
            await asyncio.sleep(10)
    asyncio.get_event_loop().create_task(_loop())


def каскад_профиля(profile: str) -> list[str]:
    """Каскад профиля: выбор человека (modelCfg) первым + дефолтный каскад env без
    дублей. Так «профиль задаёт, какая модель обслуживает класс задач» становится
    правдой: выбор в Настройках доезжает до прогонов, включая модели реестра (ADR-091)."""
    base = list(settings.cascade_for(profile))
    выбранная = _PROFILE_MODELS.get(profile, "")
    if выбранная:
        base = [выбранная] + [м for м in base if м != выбранная]
    return base


def set_llm_override(cfg: dict | None) -> None:
    global _LLM_OVERRIDE
    _LLM_OVERRIDE = dict(cfg or {})


def llm_active() -> dict:
    """Актуальный self-host LLM (override поверх env) — для /api/models и диагностики."""
    o = _LLM_OVERRIDE
    return {"base_url": o.get("base_url") or settings.local_llm_base_url,
            "model": o.get("model") or settings.local_llm_model,
            "override": bool(o.get("override") if "override" in o else o.get("base_url"))}


_LAST_FALLBACK: dict = {}     # последний откат каскада: {at, model, error} — для баннера в UI
_HEALTH: dict = {}            # кэш проверки своего бокса: {at, ok, base_url, ms, error}


def last_fallback() -> dict:
    """Последний откат каскада (своя модель не ответила → облако). Пусто — откатов не было."""
    return dict(_LAST_FALLBACK)


# ── Замены персональных данных при уходе наружу (P2-5 redaction → общий путь, 14.12) ──────────
# Мокап «Как обработаны данные» обещает: «применено N замен · прямые идентификаторы не
# передавались». Правило теперь общее: ЛОКАЛЬНОМУ боксу текст уходит как есть, внешнему
# провайдеру — обезличенным (redaction.обезличить), а ответ ВОССТАНОВЛИВАЕТСЯ по карте:
# человек видит свои значения, провайдер — нет. Карта живёт только внутри вызова.

_ПАТТЕРН_ПЛЕЙСХОЛДЕРОВ = None    # компилируется раз, из redaction.ПРАВИЛА


def _паттерн_плейсхолдеров():
    """re-паттерн «[ВИД-N]» по текущим правилам (данные, не хардкод). Общий для
    _обезличить_сообщения и потокового восстановления в chat_stream."""
    global _ПАТТЕРН_ПЛЕЙСХОЛДЕРОВ
    if _ПАТТЕРН_ПЛЕЙСХОЛДЕРОВ is None:
        import re as _re
        from . import redaction as _red
        метки = "|".join(_re.escape(п["метка"]) for п in _red.ПРАВИЛА)
        _ПАТТЕРН_ПЛЕЙСХОЛДЕРОВ = _re.compile(r"\[(" + метки + r")-\d+\]")
    return _ПАТТЕРН_ПЛЕЙСХОЛДЕРОВ


def _обезличить_сообщения(messages: list[dict]) -> tuple[list[dict], dict[str, str], dict]:
    """(сообщения с плейсхолдерами, карта «плейсхолдер → оригинал», счёт {сколько, по_видам}).
    Правила — данные (redaction.ПРАВИЛА), паттерн плейсхолдеров строим из них, а не хардкодом."""
    from . import redaction as _red
    паттерн = _паттерн_плейсхолдеров()
    нов: list[dict] = []
    карта: dict[str, str] = {}
    по_видам: dict[str, int] = {}
    for msg in messages or []:
        if not isinstance(msg, dict) or not isinstance(msg.get("content"), str):
            нов.append(msg)
            continue
        текст, карта_сообщ = _red.обезличить(msg["content"])
        карта.update(карта_сообщ)
        for вид in паттерн.findall(текст):
            по_видам[вид] = по_видам.get(вид, 0) + 1
        нов.append({**msg, "content": текст})
    return нов, карта, {"сколько": sum(по_видам.values()), "по_видам": по_видам}


def _восстановить_текст(текст: str, карта: dict[str, str]) -> str:
    """Плейсхолдеры → оригиналы в ответе модели: человек читает свои значения, провайдер их
    не видел. Модель может исказить плейсхолдер (снять скобку) — такой останется как есть,
    честнее догадок."""
    for пл, ориг in (карта or {}).items():
        текст = str(текст or "").replace(пл, ориг)
    return текст


def _восстановитель_потока(карта: dict[str, str]):
    """(кусок, флаш) — восстановление плейсхолдеров в ПОТОКЕ дельт. Плейсхолдер может
    разрезаться границей чанка («…[ИНН-2» без «]»): полный — заменяем сразу, возможное
    начало после последней «[» придерживаем до следующей дельты; флаш отдаёт остаток в
    конце ответа. Лишняя «[» в обычном тексте только задержит кусок на один чанк."""
    пл = _паттерн_плейсхолдеров()
    хвост = ""

    def кусок(текст: str) -> str:
        nonlocal хвост
        т = хвост + текст
        т = пл.sub(lambda м: карта.get(м.group(0), м.group(0)), т)
        поз = т.rfind("[")
        if поз >= 0 and len(т) - поз <= 24 and not пл.search(т[поз:]):
            хвост = т[поз:]
            return т[:поз]    # возможное НАЧАЛО плейсхолдера — не отдаём ещё
        хвост = ""
        return т

    def флаш() -> str:
        nonlocal хвост
        остаток, хвост = хвост, ""
        return остаток

    return кусок, флаш


async def local_health(ttl: float = 60.0) -> dict:
    """Доступен ли свой LLM-бокс (GET {base}/models). Результат кэшируется на ttl секунд — эндпоинт
    статуса дёргает UI часто, а бокс не должен получать лишние запросы."""
    import time as _t
    act = llm_active()
    base = (act.get("base_url") or "").rstrip("/")
    if not base:
        return {"configured": False, "ok": False, "base_url": None}
    now = _t.time()
    if _HEALTH.get("base_url") == base and (now - float(_HEALTH.get("at") or 0)) < ttl:
        return {k: v for k, v in _HEALTH.items() if k != "at"} | {"configured": True, "cached": True}
    t0 = _t.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=5) as cli:
            r = await cli.get(base + "/models")
        ok, err = r.status_code == 200, "" if r.status_code == 200 else f"HTTP {r.status_code}"
    except Exception as ex:  # noqa: BLE001
        ok, err = False, f"{type(ex).__name__}: {str(ex)[:120]}"
    _HEALTH.update({"at": now, "ok": ok, "base_url": base, "ms": round((_t.perf_counter() - t0) * 1000), "error": err})
    return {"configured": True, "ok": ok, "base_url": base, "ms": _HEALTH["ms"], "error": err}


def _route(model: str) -> tuple[str, str, str]:
    """(base_url, api_key, real_model) по имени модели.

    "local/<name>" -> self-host vLLM: runtime-override (UI) → иначе LOCAL_LLM_* из env.
    Реестр провайдеров (ADR-091) -> любая модель по своему ключу: «anthropic/claude-opus-4-8»
    или точное имя модели из реестра идут напрямую к провайдеру — Claude/Kimi/GLM/DeepSeek
    без посредника, подключение из интерфейса, без деплоя. Остальное -> RouteAI.
    """
    if model.startswith("local/") or model == "local":
        o = _LLM_OVERRIDE
        base = o.get("base_url") or settings.local_llm_base_url
        key = o.get("api_key") or settings.local_llm_api_key
        real = o.get("model") or settings.local_llm_model or model.removeprefix("local/")
        return base, key, real
    п = None
    try:
        from . import providers_store as _ps
        п = _ps.найти_модель(model)
    except Exception:  # noqa: BLE001 — реестра нет/пуст — мир как раньше
        pass
    if п:
        # P0-4: в реестре может лежать ссылка vault:<имя> — значение берём в менеджере.
        # Недоступен менеджер → SecretStoreError (fail-closed), а не тихий откат на другой ключ.
        from . import secrets as _sec
        ключ = _sec.разрешить(п.get("api_key"))
        return п["base_url"], ключ, п.get("real_model") or model
    return settings.routeai_base_url, settings.routeai_api_key, model


class LLMPolicyError(RuntimeError):
    """Каскад вымер после сужения модельной политикой (R-04): лечится политикой,
    не перебором провайдеров — коду выше отвечать 403, а не 502."""


# (C, слово владельца 20.12 «снять ограничения на размышления») Эскалация бюджета reasoning-модели:
# пустой content с finish_reason=length — «мышление» съело max_tokens, а не модель отказала. Тот же
# маршрут повторяется с бюджетом ×4 (не выше потолка лимитов ответа — runner.LIMIT_FIELDS), и только
# затем каскад: раньше финальный текст навыка уводило на flash/gpt, и тот писал «калькулятор недоступен»
# вопреки записям прогона (20.12, «Экономист» 5e9a9e). Один раз на модель каскада.
ЭСКАЛАЦИЯ_БЮДЖЕТА = 4
БЮДЖЕТ_ПОТОЛОК = 32000


def _бюджет_эскалация(бюджет: int) -> int | None:
    """Бюджет ×4 до потолка; None — поднимать некуда (уже потолок или не число)."""
    try:
        было = int(бюджет)
    except (TypeError, ValueError):
        return None
    новый = min(было * ЭСКАЛАЦИЯ_БЮДЖЕТА, БЮДЖЕТ_ПОТОЛОК)
    return новый if новый > было else None


def _причина_пустого(finish, бюджет: int) -> str:
    """Причина пустого content одной строкой — одна и та же в отказе вызова и в событии каскада."""
    return f"reasoning исчерпал max_tokens={бюджет}" if finish == "length" else f"finish_reason={finish}"


def _событие_эскалации(m: str, base_url: str, было: int, стало: int) -> None:
    try:
        from . import observability as _obs
        _obs.log_event("warning", "llm.reasoning_escalation", model=m, base_url=base_url,
                       было=было, стало=стало)
        _obs.inc("abop_llm_reasoning_escalation_total", model=m)
    except Exception:  # noqa: BLE001 — событие не должно мешать повтору
        pass


async def chat(
    messages: list[dict],
    *,
    profile: str = "standard",
    model: str | None = None,
    cascade: list[str] | None = None,
    allow: list[str] | None = None,
    temperature: float = 0.2,
    max_tokens: int = 4096,
    response_format: dict | None = None,
) -> dict:
    """Chat completion с каскадным fallback по профилю.

    Возвращает {text, model, input_tokens, output_tokens}. Пробегает каскад
    (code->Qwen, research->DeepSeek, ...) — первая ответившая модель выигрывает.
    Пул (§5.6) — готовый каскад: его порядок и есть маршрут, env-добивка не нужна.
    allow (R-04) — модельная политика: каскад СУЖАЕТСЯ пересечением (переход только
    внутри разрешённого), вымерший каскад — LLMPolicyError.
    """
    if _PROFILE_TS == 0.0:
        await _обновить_профиль_модели()
    # Пул — готовый каскад; явно заданная model — разовый вызов с точной моделью;
    # иначе каскад профиля: выбор человека из Настроек первым, env-каскад за ним.
    if cascade:
        цепь: list[str] = [str(m) for m in cascade if str(m or "").strip()]
    else:
        цепь = [model] if model else каскад_профиля(profile)
    if allow is not None:
        цепь = [m for m in цепь if m in set(allow)]
        if not цепь:
            raise LLMPolicyError(
                f"модельная политика: в каскаде профиля «{profile}» нет разрешённых моделей "
                f"({', '.join(allow[:6])})")
    цепь = _под_фильтром(цепь)
    # FR-12 (ADR-097): пул = каскад без остывающих участников (cooldown по типу ошибки
    # FR-7). Участник посреди ответа не переключается — по умолчанию; это точнее гарантии.
    from . import model_pools as _mp
    цепь = _mp.каскад_без_cooldown(list(цепь))
    last_err: Exception | None = None

    for m in цепь:
        # P2-7: пул учёток провайдера — отказ ключа/квоты НЕ рвёт запрос: та же модель
        # пробует следующую учётку, агент этого не замечает. Пул есть только у модели
        # из реестра; local/RouteAI живут прежним маршрутом _route.
        пул = None
        try:
            from . import providers_store as _ps
            пул = _ps.пул_модели(m)
        except Exception:  # noqa: BLE001 — реестра нет/пуст — мир как раньше
            pass
        # Замены персональных данных (14.12): внешний провайдер получает обезличенный
        # текст, локальный бокс — исходный. Считаем один раз на модель каскада: если
        # каскад свалился на внешний резерв после локального, замены применятся к нему.
        _заменено: tuple | None = None
        пробовали: set[str] = set()
        бюджет = max_tokens                     # эскалация (C) — на модель каскада, не на весь вызов
        _эскалировали = False
        while True:
            if пул:
                след = next((к for к in пул["ключи"] if к["key"] not in пробовали), None)
                if след is None:
                    break  # пул вымер — к следующей модели каскада
                base_url, api_key, real_model = пул["base_url"], след["key"], пул["real_model"]
                учётка = след["acct"]
            else:
                base_url, api_key, real_model = _route(m)
                учётка = ""
                if not base_url:
                    break  # local не сконфигурен — пропускаем
                if api_key in пробовали:
                    break  # не-пул: один ключ на модель, повтора нет
            if api_key:
                пробовали.add(api_key)
            # «внешний» = не свой бокс: локальный бокс не сконфигурен → RouteAI/реестр
            # тоже внешний (замены работают), совпал адрес локального → текст как есть.
            _внешний = not (settings.local_llm_base_url
                            and base_url.rstrip("/") == settings.local_llm_base_url.rstrip("/"))
            _сообщ = messages
            if _внешний:
                if _заменено is None:
                    _заменено = _обезличить_сообщения(messages)
                _сообщ = _заменено[0]
            payload: dict = {
                "model": real_model,
                "messages": _сообщ,
                "temperature": temperature,
                "max_tokens": бюджет,
            }
            if response_format:
                payload["response_format"] = response_format
            # Self-hosted Qwen3.8 — reasoning-модель: гасим "мышление вслух" в контенте,
            # чтобы кодовый агент получал чистый код (vLLM пробрасывает в chat template).
            if base_url == settings.local_llm_base_url and settings.local_llm_base_url:
                payload["chat_template_kwargs"] = {"enable_thinking": False}
            from . import otel as _otel
            try:
                # P1-7: спан инференса — модель, токены и стоимость в рублях прямо в трейсе Tempo.
                async with _otel.span("gen_ai.chat",
                                      **{"gen_ai.operation.name": "chat",
                                         "gen_ai.request.model": m,
                                         "abop.provider": ("local" if m.startswith("local/") else "routeai")}) as _sp:
                    # admission control: глобальный лимит одновременных вызовов к LLM (защита бокса)
                    async with _admission():
                        async with httpx.AsyncClient(timeout=_timeout_for(base_url)) as cli:
                            r = await cli.post(
                                f"{base_url}/chat/completions",
                                headers={"Authorization": f"Bearer {api_key}"},
                                json=payload,
                            )
                            r.raise_for_status()
                            data = r.json()
                    usage = data.get("usage", {})
                    choice = data["choices"][0]
                    text = choice["message"].get("content") or ""
                    _ti, _to = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
                    # Промпт-кэш провайдера (cache health): DeepSeek-совместимые отдают
                    # prompt_cache_hit_tokens, Anthropic-совместимые — cache_read_input_tokens.
                    # Ноль у провайдера без кэша — честное «кэша нет», а не потеря данных.
                    _cache = (int(usage.get("prompt_cache_hit_tokens", 0) or 0)
                              + int(usage.get("cache_read_input_tokens", 0) or 0))
                    _sp.set(**{
                        "gen_ai.usage.input_tokens": _ti,
                        "gen_ai.usage.output_tokens": _to,
                        "gen_ai.response.finish_reasons": [choice.get("finish_reason", "")],
                    })
                    if _ti or _to:
                        try:
                            from . import pricing as _pr
                            _sp.set(**{"abop.cost_rub": _pr.cost_rub(m, _ti, _to)})
                        except Exception:  # noqa: BLE001 — тариф недоступен, спан всё равно полезен
                            pass
                    # Reasoning-модели (DeepSeek-V4-pro) иногда тратят весь бюджет на "мышление"
                    # и возвращают пустой content (не ошибка). Трактуем как провал -> следующая модель.
                    if not text.strip():
                        _sp.set(**{"abop.empty_content": True})
                        # Бюджет кончился ВНУТРИ «мышления» (finish=length) — это наша прижимка, а не
                        # отказ модели: тот же маршрут с бюджетом ×4 раньше, чем смена модели (C).
                        finish = choice.get("finish_reason")
                        новый = _бюджет_эскалация(бюджет) if finish == "length" else None
                        if новый is not None and not _эскалировали:
                            _эскалировали, бюджет = True, новый
                            пробовали.clear()                      # та же модель первой учёткой — снова
                            _событие_эскалации(m, base_url, max_tokens, бюджет)
                            continue
                        причина = _причина_пустого(finish, бюджет)
                        last_err = RuntimeError(f"{m}: пустой content ({причина})")
                        # уход молчал: в журнале не было ни события, ни счётчика — шаг инструментов оказывался
                        # на flash без следа (прогон 20.12 10:45). cooldown не ставим: бюджет лечится бюджетом.
                        try:
                            from . import observability as _obs0
                            _obs0.log_event("warning", "llm.cascade_fallback", model=m, base_url=base_url,
                                            error=f"empty content: {причина}")
                            _obs0.inc("abop_llm_fallback_total", model=m)
                        except Exception:  # noqa: BLE001 — событие не должно мешать каскаду
                            pass
                        break
                    # Замены: ответ восстанавливается по карте (человек видит свои значения),
                    # счёт уезжает в run_metrics — экран «Как обработаны данные».
                    _замены = (_заменено[2] if _заменено else {"сколько": 0, "по_видам": {}})
                    if _внешний and _заменено:
                        text = _восстановить_текст(text, _заменено[1])
                        try:
                            from . import observability as _obs3
                            _obs3.inc("abop_redaction_replacements_total",
                                      int(_замены.get("сколько") or 0))
                        except Exception:  # noqa: BLE001 — метрика не должна ронять ответ
                            pass
                    return {
                        "text": text,
                        "model": m,
                        "input_tokens": _ti,
                        "output_tokens": _to,
                        "cache_read_tokens": _cache,
                        "finish_reason": choice.get("finish_reason", ""),
                        "замены": _замены,
                        "внешняя": bool(_внешний),
                    }
            except Exception as e:  # noqa: BLE001 — каскад: падаем к следующей модели, но НЕ молча
                last_err = e
                # P2-7: отказ ключа/квоты УЧЁТКИ — сначала следующая учётка того же провайдера;
                # таймаут/сеть лечатся не сменой лица (FR-7: повтор того же ключа бессмысленен)
                менять_учётку = False
                if пул and учётка:
                    try:
                        from . import failure_codes as _fc3
                        код = _fc3.классифицировать(e, base_url=base_url)
                        менять_учётку = код in ("provider_auth", "provider_overloaded") and any(
                            к["key"] not in пробовали for к in пул["ключи"])
                        if менять_учётку:
                            from . import providers_store as _ps2
                            _ps2.за_ошибку_учётки(учётка, код)
                            from . import observability as _obs2
                            _obs2.log_event("warning", "llm.account_switch",
                                            model=m, учётка=учётка, код=код)
                    except Exception:  # noqa: BLE001 — переключение учётки — не причина падать
                        pass
                if менять_учётку:
                    continue
                try:
                    from . import observability as _obs
                    _obs.log_event("warning", "llm.cascade_fallback", model=m, base_url=base_url, error=f"{type(e).__name__}: {str(e)[:160]}")
                    # FR-12: провалившийся участник уходит в cooldown по типу ошибки
                    try:
                        from . import failure_codes as _fc2
                        _mp.за_ошибку(m, _fc2.классифицировать(e, base_url=base_url))
                    except Exception:  # noqa: BLE001
                        pass
                    _obs.inc("abop_llm_fallback_total", model=m)
                    import datetime as _dt
                    _LAST_FALLBACK.update({"at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
                                           "model": m, "error": f"{type(e).__name__}: {str(e)[:160]}"})
                except Exception:  # noqa: BLE001
                    pass
                break  # пул вымер или ошибка не про учётку — к следующей модели каскада

    raise RuntimeError(f"Все модели каскада {цепь} недоступны: {last_err}")


async def chat_stream(
    messages: list[dict],
    *,
    profile: str = "standard",
    model: str | None = None,
    allow: list[str] | None = None,
    temperature: float = 0.2,
    max_tokens: int = 1500,
    каскад: list[str] | None = None,
):
    """Стриминг chat completion (SSE от OpenAI-совместимого бэкенда, stream=true). Отдаёт токены-дельты
    по мере генерации. Каскад: первая модель с доступным base_url. yield {delta} по кускам, в конце —
    {done, model, ...}. Для десктоп-чата (настоящий стрим ответа, не псевдо-нарезка).
    allow (R-04) — та же модельная политика, что у chat(): каскад сужается пересечением —
    стрим уважает политику, выбор юзера из modelCfg вне allowlist не срабатывает.
    каскад (16.12) — внешний список (v1-шлюз: каскад пула) вместо профиля/одной модели;
    allow сюда НЕ передаём: шлюз уже сузил каскад политикой ключа до нас."""
    import json as _json
    # Каскад — через каскад_профиля (выбор человека из modelCfg первым): стрим — путь чата
    # десктопа И веба, голый env-каскад здесь игнорировал «Настройки → Модели» (15.12:
    # «у Димы Qwen, у меня DeepSeek» — env держал local/qwen первым, выбор не доезжал).
    # v1-шлюз передаёт готовый каскад пула — его и катаем.
    cascade = list(каскад) if каскад else ([model] if model else каскад_профиля(profile))
    if allow is not None:
        cascade = [m for m in cascade if m in set(allow)]
        if not cascade:
            yield {"error": "модельная политика: в каскаде чата нет разрешённых моделей "
                            f"({', '.join(allow[:6])})"}
            return
    try:
        cascade = _под_фильтром(cascade)
    except LLMPolicyError as _pol:
        yield {"error": str(_pol)}
        return
    for m in cascade:
        # P2-7: пул учёток и в стриме — переключение ТОЛЬКО до первого токена: посреди
        # ответа учётку не меняют (ADR-097), дельты уже у клиента.
        пул = None
        try:
            from . import providers_store as _ps
            пул = _ps.пул_модели(m)
        except Exception:  # noqa: BLE001 — реестра нет/пуст — мир как раньше
            pass
        пробовали: set[str] = set()
        бюджет = max_tokens                     # эскалация (C) — на модель каскада, не на весь вызов
        _эскалировали = False
        any_text = False
        # Замены персональных данных (14.12), как в chat(): обезличиваем раз на весь каскад
        # (правила детерминированы), восстанавливаем по карте. «Внешний» решается по
        # base_url внутри цикла — адрес модели известен только там.
        _заменено = None
        while True:
            if пул:
                след = next((к for к in пул["ключи"] if к["key"] not in пробовали), None)
                if след is None:
                    break  # пул вымер — к следующей модели каскада
                base_url, api_key, real_model = пул["base_url"], след["key"], пул["real_model"]
                учётка = след["acct"]
            else:
                base_url, api_key, real_model = _route(m)
                учётка = ""
                if not base_url or api_key in пробовали:
                    break  # local не сконфигурен / ключ уже пробован — к следующей модели
            if api_key:
                пробовали.add(api_key)
            _внешний = not (settings.local_llm_base_url
                            and base_url.rstrip("/") == settings.local_llm_base_url.rstrip("/"))
            _сообщ = messages
            if _внешний:
                if _заменено is None:
                    _заменено = _обезличить_сообщения(messages)
                _сообщ = _заменено[0]
            payload: dict = {
                "model": real_model, "messages": _сообщ, "temperature": temperature,
                "max_tokens": бюджет, "stream": True,
            }
            # usage в стриме (15.12, статистика расходов чата): OpenAI-совместимые провайдеры
            # присылают usage в последнем чанке только по этому флагу. Провайдер, который флага
            # не знает, ответит 400 — каскад уйдёт к следующей модели (заметно в llm.cascade_fallback).
            # Выключается ABOP_STREAM_USAGE=0, если основной провайдер внезапно окажется строгим.
            if os.getenv("ABOP_STREAM_USAGE", "1") != "0":
                payload["stream_options"] = {"include_usage": True}
            if base_url == settings.local_llm_base_url and settings.local_llm_base_url:
                payload["chat_template_kwargs"] = {"enable_thinking": False}
            # Потоковое восстановление (карта пуста → нечего восстанавливать, текст как есть)
            _карта = _заменено[1] if (_заменено and _внешний) else {}
            _кусок = _флаш = None
            if _карта:
                _кусок, _флаш = _восстановитель_потока(_карта)
            _usage = None

            try:
                async with _admission():
                    async with httpx.AsyncClient(timeout=_timeout_for(base_url)) as cli:
                        async with cli.stream("POST", f"{base_url}/chat/completions",
                                              headers={"Authorization": f"Bearer {api_key}"},
                                              json=payload) as r:
                            r.raise_for_status()
                            any_text = False
                            finish = None
                            async for line in r.aiter_lines():
                                if not line or not line.startswith("data:"):
                                    continue
                                chunk = line[5:].strip()
                                if chunk == "[DONE]":
                                    break
                                try:
                                    d = _json.loads(chunk)
                                    choice = (d.get("choices") or [{}])[0]
                                    delta = choice.get("delta", {}).get("content") or ""
                                    finish = choice.get("finish_reason") or finish
                                    if d.get("usage"):
                                        _usage = d["usage"]
                                except Exception:  # noqa: BLE001
                                    continue
                                if delta:
                                    any_text = True
                                    кусок = _кусок(delta) if _кусок else delta
                                    if кусок:
                                        yield {"delta": кусок}
                if any_text:
                    # флаш прижатого хвоста (обрыв ответа без новой дельты не должен его съедать)
                    if _флаш:
                        остаток = _флаш()
                        if остаток:
                            yield {"delta": остаток}
                    # finish_reason уходит дальше: «length» — ответ оборван по лимиту, а не закончен.
                    _зам = _заменено[2] if (_заменено and _внешний) else {"сколько": 0, "по_видам": {}}
                    if _внешний and _зам["сколько"]:
                        try:
                            from . import observability as _obs3
                            _obs3.inc("abop_redaction_replacements_total", _зам["сколько"])
                        except Exception:  # noqa: BLE001 — метрика не ломает стрим
                            pass
                    yield {"done": True, "model": m, "finish_reason": finish,
                           "замены": _зам, "внешняя": bool(_внешний),
                           **({"input_tokens": int(_usage.get("prompt_tokens") or 0),
                               "output_tokens": int(_usage.get("completion_tokens") or 0)}
                              if _usage else {})}
                    return
                # Текста нет и ни одна дельта не ушла — повторить ту же модель с бюджетом ×4 можно
                # честно (C): reasoning исчерпал max_tokens (finish=length). Раньше уход к следующей
                # модели был здесь молчаливым — в журнале не было ни события, ни причины.
                новый = _бюджет_эскалация(бюджет) if finish == "length" else None
                if новый is not None and not _эскалировали:
                    _эскалировали, бюджет = True, новый
                    пробовали.clear()
                    _событие_эскалации(m, base_url, max_tokens, бюджет)
                    continue
                try:
                    from . import observability as _obs0
                    _obs0.log_event("warning", "llm.cascade_fallback", model=m, base_url=base_url,
                                    error=f"empty content: {_причина_пустого(finish, бюджет)}")
                    _obs0.inc("abop_llm_fallback_total", model=m)
                except Exception:  # noqa: BLE001 — событие не должно мешать каскаду
                    pass
            except Exception as e:  # noqa: BLE001 — каскад: к следующей модели, но НЕ молча
                # 29.11 (FR-7): стрим глушит причину падения каждой модели каскада — при
                # «LLM недоступен (все модели)» в логах не было ПОЧЕМУ. Зеркалим log_event
                # из chat(): тот же словарь причин, что и у обычного (нестримового) пути.
                менять_учётку = False
                if пул and учётка and not any_text:
                    try:
                        from . import failure_codes as _fc3
                        код = _fc3.классифицировать(e, base_url=base_url)
                        менять_учётку = код in ("provider_auth", "provider_overloaded") and any(
                            к["key"] not in пробовали for к in пул["ключи"])
                        if менять_учётку:
                            from . import providers_store as _ps2
                            _ps2.за_ошибку_учётки(учётка, код)
                            from . import observability as _obs2
                            _obs2.log_event("warning", "llm.account_switch",
                                            model=m, учётка=учётка, код=код)
                    except Exception:  # noqa: BLE001 — переключение учётки — не причина падать
                        pass
                if менять_учётку:
                    continue
                try:
                    from . import observability as _obs
                    _obs.log_event("warning", "llm.cascade_fallback", model=m, base_url=base_url,
                                   error=f"{type(e).__name__}: {str(e)[:160]}")
                    _obs.inc("abop_llm_fallback_total", model=m)
                except Exception:  # noqa: BLE001
                    pass
            break  # нормальный выход (без текста) или провал — к следующей модели
    yield {"error": "LLM недоступен (все модели каскада)"}


# ─────────────────────────── Embeddings ───────────────────────────

async def embed(texts: list[str]) -> list[list[float]]:
    """Векторы для смыслового подбора. Бэкенд — настройкой, как у реранкера.

    `routeai` (по умолчанию) — облако: так было с самого начала. `local` — свой OpenAI-совместимый
    сервис (TEI, Infinity) по `EMBED_BASE_URL`. Подбор исполнителя зовёт эту функцию на каждом
    запросе чата, то есть внешний сервис стоит в горячем пути: его задержка становится нашей, а
    его недоступность — нашей недоступностью.

    Ответ в обоих случаях OpenAI-совместимый, поэтому разбор общий.
    """
    if (settings.embed_backend or "").strip().lower() == "local":
        url = f"{(settings.embed_base_url or '').rstrip('/')}/embeddings"
        headers: dict[str, str] = {}
        payload = {"model": settings.embed_model_local, "input": texts}
    else:
        url = f"{settings.routeai_base_url}/embeddings"
        headers = {"Authorization": f"Bearer {settings.routeai_api_key}"}
        payload = {"model": settings.embed_model, "input": texts}
    async with httpx.AsyncClient(timeout=settings.embed_timeout) as cli:
        r = await cli.post(url, headers=headers, json=payload)
        r.raise_for_status()
        data = r.json()
    return [item["embedding"] for item in data["data"]]


# ─────────────────────────── Reranker ───────────────────────────

async def rerank(query: str, documents: list[str], top_n: int) -> list[dict]:
    """Возвращает [{index, score}] по убыванию релевантности.

    backend=routerai -> BGE-reranker через RouteAI; backend=slava -> /rerank sLAVA.
    """
    if settings.reranker_backend == "slava":
        url = f"{settings.slava_api_base_url}/rerank"
        payload = {"query": query, "documents": documents, "top_n": top_n}
        headers = {}
    else:
        url = f"{settings.routeai_base_url}/rerank"
        payload = {
            "model": settings.reranker_model,
            "query": query,
            "documents": documents,
            "top_n": top_n,
        }
        headers = {"Authorization": f"Bearer {settings.routeai_api_key}"}

    async with httpx.AsyncClient(timeout=60) as cli:
        r = await cli.post(url, headers=headers, json=payload)
        r.raise_for_status()
        data = r.json()
    results = data.get("results", data.get("data", []))
    return [
        {"index": item["index"], "score": item.get("relevance_score", item.get("score", 0.0))}
        for item in results
    ]


# ─────────────────────────── Qdrant ───────────────────────────

async def qdrant_ensure(collection: str, dim: int) -> None:
    """Создаёт коллекцию, если её нет (cosine)."""
    async with httpx.AsyncClient(timeout=30) as cli:
        r = await cli.get(_qurl(f"/collections/{collection}"), headers=_qheaders())
        if r.status_code == 200:
            return
        await cli.put(
            _qurl(f"/collections/{collection}"),
            headers=_qheaders(),
            json={"vectors": {"size": dim, "distance": "Cosine"}},
        )


async def qdrant_upsert(collection: str, points: list[dict]) -> None:
    async with httpx.AsyncClient(timeout=60) as cli:
        r = await cli.put(
            _qurl(f"/collections/{collection}/points?wait=true"),
            headers=_qheaders(),
            json={"points": points},
        )
        r.raise_for_status()


async def qdrant_search(collection: str, vector: list[float], limit: int) -> list[dict]:
    async with httpx.AsyncClient(timeout=30) as cli:
        r = await cli.post(
            _qurl(f"/collections/{collection}/points/search"),
            headers=_qheaders(),
            json={"vector": vector, "limit": limit, "with_payload": True},
        )
        r.raise_for_status()
        return r.json()["result"]


def _qurl(path: str) -> str:
    return f"{settings.qdrant_url}{path}"


def _qheaders() -> dict:
    return {"api-key": settings.qdrant_api_key} if settings.qdrant_api_key else {}

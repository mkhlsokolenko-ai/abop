# -*- coding: utf-8 -*-
"""Читающие коннекторы экрана отдела (ADR-104): трекер, карта графика, портфель, почта.

Экран отдела до сих пор читал только внутренние сторы, и секции «график/портфель/
сегодня» честно висели в `не_подключено`. Здесь — второй вид источников: внешние
системы, но ТОЛЬКО чтение (GET): экран ничего не решает и ничего не пишет наружу.

Адрес и ключ — из реестра систем (`systems_store`): карточка называет base_url и
auth_ref (имя ключа), значение — лестницей env → менеджер секретов (KV
`abop/connectors`, тот же путь, что читает коннектор-воркер). Хардкода URL в коде
нет — переезд стенда лечится правкой реестра. ABAC двойной: маршрут экрана
уже проверил семью пользователя, здесь дополнительно проверяется scope системы
(отдел не в scope — секция «не подключено» с причиной, запроса в сеть нет).

Отказ коннектора не валит экран: секция остаётся в `не_подключено` с причиной
словами (нет ключа / недоступна / вне области). Кэш на (отдел, источник) 30 с:
экран открывают несколько человек, а трекер — чужой сервис, долбить его на каждый
рефреш нельзя. Числа не выдумываем: прогноз и резерв вехи считает расчёт пути
(прогон навыка), читающий коннектор отдаёт только план и факт.

Конфиг — профиль места семьи (`профиль_места.коннекторы`): {"redmine": {"проект":
…}, "openproject": {"проект": …}, "почта": {"ящик": …}}. Нет конфига — секции,
как раньше, не подключены. Календаря среди лент нет: системы на стенде нет, и
«сегодня» остаётся честным «не подключено», пока она не появится.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import time
from urllib.parse import quote

import httpx

from . import systems_store

TIMEOUT = 5.0            # экран живой: система обязана ответить быстро или честно уйти в «не подключено»
TTL = 30.0               # сек на (отдел, источник)
_КЭШ: dict[tuple[str, str], tuple[float, dict]] = {}
ВЕХА_ТИПЫ = {"milestone", "веха"}   # локали OpenProject: тип вехи называется так
HORIZONT_ВЕХ = 6         # сколько ближайших вех показываем


class Не_подключено(RuntimeError):
    """Причина словами для `не_подключено` — текст секции, а не стектрейс."""


def сброс_кэша() -> None:
    """Тесты и смена реестра/ключа на живом процессе: ленты читают заново."""
    _КЭШ.clear()


def _гейт_адрес(url: str) -> str:
    """Анти-SSRF как у рецептов (cli/ape._guard_url): только http/https, без link-local."""
    from urllib.parse import urlparse
    у = urlparse(str(url or ""))
    if у.scheme not in ("http", "https") or not у.hostname:
        raise Не_подключено(f"адрес «{url}» не http/https")
    хост = у.hostname.lower()
    if хост.startswith("169.254.") or хост in ("metadata", "metadata.google.internal"):
        raise Не_подключено(f"host {хост} заблокирован (SSRF: link-local/metadata)")
    return url


async def _система(fid: str, sid: str) -> dict:
    """Карточка системы для чтения: реестр → ABAC отдела → адрес. Отказ — словами."""
    карточка = await systems_store.get(sid)
    if not карточка:
        raise Не_подключено(f"системы «{sid}» нет в реестре")
    if not systems_store.allowed_for(карточка, fid):
        raise Не_подключено(f"система «{sid}» вне области отдела")
    if not str(карточка.get("base_url") or "").strip():
        raise Не_подключено(f"у системы «{sid}» нет адреса в реестре")
    return карточка


_ИЗ_МЕНЕДЖЕРА: dict | None = None    # плоский «env-имя → значение» из KV, один раз на процесс


def _менеджер_секретов(имя: str) -> str:
    """Значение ключа из внешнего менеджера (KV `abop/connectors` — тот же путь, что читает
    коннектор-воркер). Синхронно: вызывается через to_thread. Один запрос на процесс;
    включённый бэкенд без менеджера — ошибка словами, не тихий пустой ключ."""
    global _ИЗ_МЕНЕДЖЕРА
    if os.getenv("ABOP_SECRETS_BACKEND", "db").strip().lower() != "vault":
        return ""
    if _ИЗ_МЕНЕДЖЕРА is None:
        addr = os.getenv("VAULT_ADDR", "").strip().rstrip("/")
        token = os.getenv("VAULT_TOKEN", "").strip()
        mount = os.getenv("ABOP_VAULT_MOUNT", "secret").strip().strip("/") or "secret"
        prefix = os.getenv("ABOP_VAULT_PREFIX", "abop").strip().strip("/")
        путь = os.getenv("ABOP_CONNECTOR_VAULT_PATH", "connectors").strip().strip("/")
        if not addr or not token:
            raise Не_подключено("ABOP_SECRETS_BACKEND=vault, но VAULT_ADDR/VAULT_TOKEN не заданы")
        try:
            r = httpx.get(f"{addr}/v1/{mount}/data/{prefix}/{путь}",
                          headers={"X-Vault-Token": token}, timeout=10)
        except httpx.HTTPError as ex:
            raise Не_подключено(f"менеджер секретов недоступен: {type(ex).__name__}")
        if r.status_code == 404:
            _ИЗ_МЕНЕДЖЕРА = {}
        elif r.status_code != 200:
            raise Не_подключено(f"менеджер секретов отказал: {r.status_code}")
        else:
            data = ((r.json() or {}).get("data") or {}).get("data") or {}
            _ИЗ_МЕНЕДЖЕРА = {str(k): str(v) for k, v in data.items()}
    return _ИЗ_МЕНЕДЖЕРА.get(имя, "")


async def _ключ(карточка: dict) -> str:
    """Значение ключа системы: env (dev/локально) → менеджер секретов (прод).

    Пустой auth_ref — система без авторизации (Mailpit)."""
    имя = str(карточка.get("auth_ref") or "").strip()
    if not имя:
        return ""
    значение = str(os.environ.get(имя) or "").strip()
    if not значение and os.getenv("ABOP_SECRETS_BACKEND", "db").strip().lower() == "vault":
        значение = (await asyncio.to_thread(_менеджер_секретов, имя)).strip()
    if not значение:
        raise Не_подключено(f"нет ключа: ни env {имя}, ни менеджера секретов "
                            f"(система «{карточка.get('id')}»)")
    return значение


async def _get(url: str, headers: dict):
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as c:
        r = await c.get(_гейт_адрес(url), headers=headers)
    r.raise_for_status()
    return r.json()


def _дата(значение) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(значение or "")[:10])
    except ValueError:
        return None


def _срок(due: str) -> tuple[str, str]:
    """(текст срока, состояние) по дате: просроченные — «было 02.12» и полоса «просрочено»."""
    д = _дата(due)
    if not д:
        return "—", ""
    текст = д.strftime("%d.%m")
    if д < dt.date.today():
        return f"было {текст}", "просрочено"
    return ("сегодня" if д == dt.date.today() else текст), ""


def _заголовки_оп(токен: str) -> dict:
    import base64
    return {"Authorization": "Basic " + base64.b64encode(f"apikey:{токен}".encode()).decode(),
            "Accept": "application/json"}


def _имя(ссылка: dict) -> str:
    """_links.<x>.title у OpenProject — локализованное имя (статус, тип, исполнитель)."""
    return str((((ссылка or {}).get("title")) or "")).strip()


async def _лента(fid: str, источник: str, фабрика) -> dict:
    """Одна лента: кэш 30 с, успех — данные блока, любой отказ — {"причина": словами}."""
    попадание = _КЭШ.get((fid, источник))
    if попадание and time.monotonic() - попадание[0] < TTL:
        return попадание[1]
    try:
        данные = await фабрика()
    except Не_подключено as ex:
        данные = {"причина": str(ex)}
    except httpx.HTTPError as ex:
        данные = {"причина": f"{источник} недоступен: {type(ex).__name__}"}
    except ValueError as ex:
        данные = {"причина": f"{источник} ответил не JSON: {ex}"}
    if len(_КЭШ) > 128:
        _КЭШ.clear()            # рост не копим: редкий сброс дешевле учётного списка
    _КЭШ[(fid, источник)] = (time.monotonic(), данные)
    return данные


# ── трекер (Redmine): поручения со сроками ───────────────────────────────────────────────────

async def _тело_трекера(fid: str, конф: dict) -> dict:
    карточка = await _система(fid, "redmine")
    проект = str((конф or {}).get("проект") or "").strip()
    if not проект:
        raise Не_подключено("проект трекера не задан в профиле места (коннекторы.redmine.проект)")
    url = (f"{str(карточка['base_url']).rstrip('/')}/issues.json"
           f"?project_id={quote(проект)}&status_id=open&limit=20")
    ответ = await _get(url, {"X-Redmine-API-Key": await _ключ(карточка)})
    строки, просрочено = [], 0
    for з in (ответ.get("issues") or []):
        срок, состояние = _срок(з.get("due_date"))
        просрочено += 1 if состояние == "просрочено" else 0
        строки.append({
            "что": str(з.get("subject") or ""),
            "источник": f"источник: трекер · Redmine #{з.get('id')}",
            "кто": str((з.get("assigned_to") or {}).get("name") or "—"),
            "срок": срок,
            "статус": str((з.get("status") or {}).get("name") or "открыта"),
            "состояние": состояние,
        })
    строки.sort(key=lambda с: с["состояние"] != "просрочено")   # просрочка сверху (реестр блоков)
    return {"строки": строки, "просрочено": просрочено, "задач": len(строки)}


async def трекер(fid: str, конф: dict) -> dict:
    return await _лента(fid, "трекер", lambda: _тело_трекера(fid, конф))


# ── карта графика (OpenProject): ближайшие вехи с планом ─────────────────────────────────────

async def _тело_графика(fid: str, конф: dict) -> dict:
    карточка = await _система(fid, "openproject")
    проект = str((конф or {}).get("проект") or "").strip()
    if not проект:
        raise Не_подключено("проект графика не задан в профиле места (коннекторы.openproject.проект)")
    заголовки = _заголовки_оп(await _ключ(карточка))
    url = (f"{str(карточка['base_url']).rstrip('/')}/api/v3/projects/{quote(проект)}"
           f"/work_packages?pageSize=200")
    элементы = ((await _get(url, заголовки)).get("_embedded") or {}).get("elements") or []

    вехи = [э for э in элементы if _имя((э.get("_links") or {}).get("type")).lower() in ВЕХА_ТИПЫ]
    снимок = "вехи типа Milestone из карты OpenProject"
    if not вехи:   # вех-типа нет — показываем ближайшие даты задач, честно назвав снимок
        вехи = [э for э in элементы if э.get("dueDate")]
        снимок = "вех-типа Milestone в проекте нет — показаны ближайшие даты задач"

    ряд = []
    for э in вехи:
        план = _дата(э.get("dueDate")) or _дата(э.get("startDate"))
        if план:
            ряд.append({"имя": str(э.get("subject") or ""), "дата": план})
    today = dt.date.today()
    ряд.sort(key=lambda в: в["дата"])          # просроченная веха — первая строка, не свалка
    ряд = ряд[:HORIZONT_ВЕХ]

    таблица = [{"имя": в["имя"], "план": в["дата"].strftime("%d.%m"), "прогноз": "—",
                "резерв": "—", "путь": "—",
                "тон": "внимание" if в["дата"] < today else ""} for в in ряд]
    return {"заголовок": f"график · {проект} · ближайшие вехи", "вехи": таблица,
            "примечание": f"{снимок}; прогноз, резерв и путь считает справка о смещении "
                          f"(расчёт пути) — коннектор читает только план",
            "почему_пусто": "вех рядом нет: у графика нет ближайших дат"}


async def график(fid: str, конф: dict) -> dict:
    return await _лента(fid, "график", lambda: _тело_графика(fid, конф))


# ── портфель (OpenProject): проекты с дедлайнами ─────────────────────────────────────────────

async def _тело_портфеля(fid: str, конф: dict) -> dict:
    карточка = await _система(fid, "openproject")
    заголовки = _заголовки_оп(await _ключ(карточка))
    base = str(карточка["base_url"]).rstrip("/")
    проекты = ((await _get(f"{base}/api/v3/projects?pageSize=100", заголовки))
               .get("_embedded") or {}).get("elements") or []
    пакеты = ((await _get(f"{base}/api/v3/work_packages?pageSize=500", заголовки))
              .get("_embedded") or {}).get("elements") or []

    по_проекту: dict[str, list] = {}
    for п in пакеты:
        ид = str(((п.get("_links") or {}).get("project") or {}).get("href") or "").rsplit("/", 1)[-1]
        по_проекту.setdefault(ид, []).append(п)

    карточки, today = [], dt.date.today()
    for п in проекты:
        ид = str(п.get("id") or "")
        задачи = по_проекту.get(ид) or []
        даты = sorted(д for д in (_дата(э.get("dueDate")) for э in задачи
                                  if _имя((э.get("_links") or {}).get("type")).lower() in ВЕХА_ТИПЫ)
                      if д)
        ближайшая = next((д for д in даты if д >= today), даты[0] if даты else None)
        дедлайн = ближайшая.strftime("%d.%m") if ближайшая else "—"
        карточки.append({
            "имя": str(п.get("name") or ид),
            "факты": f"дедлайн {дедлайн} · задач {len(задачи)} · вех {len(даты)}",
            "ждёт": 0, "тон": "внимание" if даты and даты[0] < today else "",
        })
    карточки.sort(key=lambda к: (-1 if к["тон"] else 0, к["имя"]))
    return {"заголовок": f"портфель · {len(карточки)} проектов", "проекты": карточки,
            "почему_пусто": "в портфеле нет проектов: ни один не виден ключу API"}


async def портфель(fid: str, конф: dict) -> dict:
    return await _лента(fid, "портфель", lambda: _тело_портфеля(fid, конф))


# ── почта (Mailpit): дайджест писем отдела за сутки ──────────────────────────────────────────

def _нашим_адресатом(письмо: dict, ящик: str) -> bool:
    for к in ("To", "Cc"):
        for а in (письмо.get(к) or []):
            if str((а or {}).get("Address") or "").lower() == ящик:
                return True
    return False


async def _тело_почты(fid: str, конф: dict) -> dict:
    карточка = await _система(fid, "mailpit")
    ящик = str((конф or {}).get("ящик") or "").strip().lower()
    if not ящик:
        raise Не_подключено("почтовый ящик отдела не задан в профиле места (коннекторы.почта.ящик)")
    base = str(карточка["base_url"]).rstrip("/")
    письма = ((await _get(f"{base}/api/v1/messages?limit=50", {})).get("messages") or [])
    наши = [п for п in письма if _нашим_адресатом(п, ящик)]

    сутки = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)).isoformat()
    свежие = [п for п in наши if str(п.get("Created") or "")[:19] >= сутки[:19]]
    темы = [str(п.get("Subject") or "") for п in свежие[:3]]
    текст = (" · ".join(т for т in темы if т)) or "новых писем за сутки нет"
    return {"дайджест": {
        "ушло": dt.datetime.now().strftime("%H:%M"),
        "писем": str(len(свежие)),
        # задач из писём предлагает «Дайджест задач» (прогон навыка) — коннектор только читает
        "задач": "—",
        "текст": текст + " · календарь не подключён: встреч в списке нет",
    }}


async def почта(fid: str, конф: dict) -> dict:
    return await _лента(fid, "почта", lambda: _тело_почты(fid, конф))


# ── все ленты разом ──────────────────────────────────────────────────────────────────────────

async def ленты(fid: str, конф: dict) -> dict:
    """Четыре ленты concurrently: экран ждёт самую медленную, а не сумму. Отказы — словами."""
    конф = конф or {}
    тр, гр, пф, пч = await asyncio.gather(
        трекер(fid, конф.get("redmine") or {}),
        график(fid, конф.get("openproject") or {}),
        портфель(fid, конф.get("openproject") or {}),
        почта(fid, конф.get("почта") or {}),
    )
    return {"трекер": тр, "график": гр, "портфель": пф, "почта": пч}

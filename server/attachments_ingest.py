# -*- coding: utf-8 -*-
"""Вложения чата как внешние данные для ЛЮБОГО агента (не только ОДДС).

Пользователь кидает файл в чат и запускает агента — файл ещё не лежит в системах, подключённых
коннекторами. Схема: оригинал сохранён (`chat_attachments_store.файлы`), рецепт Data Plane сам
объявляет, какие файлы он умеет читать и откуда взять параметры запуска:

    "вложения": {
      "маски": ["*карточка счета*"],
      "параметры": {
        "path": {"поле": "path"},
        "счёт": {"регекс": "сч[её]т\\w*\\s*(\\d+(?:\\.\\d+)*)", "источник": "имя"}
      },
      "подготовить": ["oddc_form_lines", "oddc_form_rules"]
    }

Рецепты с `"после_загрузки": true` запускаются после загрузки файлов и производных расчётов
(например, готовая раскладка ОДДС) — их параметры берутся из периода в поручении/имени файла
или из дат только что загруженных записей. Данные из систем за коннекторами по-прежнему
забираются политиками извлечения (адаптеры/коннекторы), а не вложениями.

Модуль запускает только рецепты, у которых есть блок `вложения`, и производные `computed`-
рецепты от загруженных сущностей. Best-effort: ошибка загрузки не валит прогон, а пишется в
журнал и возвращается в сводке.
"""
from __future__ import annotations

import asyncio
import fnmatch
import re

try:
    from cli import ape
except ImportError:  # без пакета cli в пути — ядро доступно по имени ape
    import ape

from . import observability as obs


def _лог(уровень: str, событие: str, **поля) -> None:
    try:
        obs.log_event(уровень, событие, **поля)
    except Exception:  # noqa: BLE001 — журнал не важнее загрузки данных
        pass


# ── разбор периода из поручения / имени файла ───────────────────────────────────────────────────

_МЕСЯЦЫ = (
    ("январ", 1), ("феврал", 2), ("март", 3), ("апрел", 4), ("май", 5), ("мая", 5),
    ("июн", 6), ("июл", 7), ("август", 8), ("сентябр", 9), ("октябр", 10),
    ("ноябр", 11), ("декабр", 12),
)
_МЕСЯЦ_РЕГЕКС = r"(январ\w*|феврал\w*|март\w*|апрел\w*|ма[йя]|июн\w*|июл\w*|август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*)"
_КВАРТАЛЫ = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "1": 1, "2": 2, "3": 3, "4": 4}


def _месяц_номер(слово: str) -> int:
    с = str(слово or "").lower()
    for корень, номер in _МЕСЯЦЫ:
        if с.startswith(корень):
            return номер
    return 0


def _дата_iso(д: str, м: str, г: str) -> str:
    год = int(г)
    if год < 100:
        год += 2000
    return f"{год:04d}-{int(м):02d}-{int(д):02d}"


def _дата_из_строки(с: str) -> str:
    """`01.01.2025`, `1/1/25`, `2025-01-01` → `YYYY-MM-DD`; не дата → пусто."""
    с = str(с or "").strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", с)
    if m:
        return _дата_iso(m.group(3), m.group(2), m.group(1))
    m = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})", с)
    if m:
        return _дата_iso(m.group(1), m.group(2), m.group(3))
    return ""


def _последнее(текст: str, шаблон: str, флаги: int = re.IGNORECASE):
    найдено = list(re.finditer(шаблон, текст, флаги))
    return найдено[-1] if найдено else None


def _границы_месяца(год: int, месяц: int) -> tuple[str, str]:
    if месяц == 12:
        return f"{год:04d}-12-01", f"{год:04d}-12-31"
    следующий = f"{год + (месяц == 12):04d}-{месяц % 12 + 1:02d}-01"
    import datetime as _d
    посл = _d.date.fromisoformat(следующий) - _d.timedelta(days=1)
    return f"{год:04d}-{месяц:02d}-01", посл.isoformat()


def разобрать_период(текст: str) -> dict:
    """Явные границы периода из текста: `{начало, конец, на_дату}` в ISO. Чего нет — ключа нет.
    Формат «за YYYY», «за <месяц> YYYY», «за N квартал YYYY», «с … по …», «на …»."""
    т = str(текст or "").replace("\xa0", " ")
    res: dict = {}
    m = _последнее(т, r"(?:с|от)\s*(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})\s*(?:по|до|[-—–])\s*"
                      r"(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})")
    if not m:
        m = _последнее(т, r"(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})\s*[-—–]\s*(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})")
    if not m:
        m = _последнее(т, r"(\d{4}-\d{2}-\d{2})\s*(?:по|[-—–])\s*(\d{4}-\d{2}-\d{2})")
    if m:
        н, к = _дата_из_строки(m.group(1)), _дата_из_строки(m.group(2))
        if н and к:
            res["начало"], res["конец"] = н, к
    if "начало" not in res:
        m = _последнее(т, r"за\s+([1-4]|I{1,3}|IV)\s+квартал\s+(\d{4})")
        if m:
            кв = _КВАРТАЛЫ.get(m.group(1).lower(), 0)
            if кв:
                res["начало"], res["конец"] = _границы_месяца(int(m.group(2)), кв * 3 - 2)[0], \
                    _границы_месяца(int(m.group(2)), кв * 3)[1]
    if "начало" not in res:
        m = _последнее(т, r"за\s+" + _МЕСЯЦ_РЕГЕКС + r"\s+(\d{4})")
        if m:
            мес = _месяц_номер(m.group(1))
            if мес:
                res["начало"], res["конец"] = _границы_месяца(int(m.group(2)), мес)
    if "начало" not in res:
        m = _последнее(т, r"(?:за|по)\s+(\d{4})\s*(?:год|г\.?|г\b)?")
        if m:
            год = int(m.group(1))
            res["начало"], res["конец"] = f"{год:04d}-01-01", f"{год:04d}-12-31"
    m = _последнее(т, r"(?:на|по\s+состоянию\s+на)\s+(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d{2}-\d{2})")
    if m:
        д = _дата_из_строки(m.group(1))
        if д:
            res["на_дату"] = д
    return res


def разобрать_контекст(user_context: str, вложения: list[dict]) -> dict:
    """Период из поручения; чего не хватает — из имён файлов (стандартные имена выгрузок 1С)."""
    res = разобрать_период(user_context)
    for a in вложения or []:
        if all(k in res for k in ("начало", "конец", "на_дату")):
            break
        из_имени = разобрать_период(str(a.get("name") or ""))
        for к, v in из_имени.items():
            res.setdefault(к, v)
    if "на_дату" not in res and res.get("начало"):
        res["на_дату"] = res["начало"]
    return res


def _период_из_данных(сущности: set[str]) -> dict:
    """Последний резерв периода: даты только что загруженных записей. Начало — первое число
    месяца минимальной даты (отчётный период обычно месяц/год, а первая проводка бывает 9-го)."""
    даты: list[str] = []
    for e in sorted(сущности):
        try:
            записи = ape.записи_без_демо(e, None, 5000)
        except Exception:  # noqa: BLE001 — нет сущности/API — пропускаем
            continue
        for з in записи:
            for поле in ("дата", "date"):
                сыр = з.get(поле)
                if not сыр:
                    continue
                д = _дата_из_строки(str(сыр)[:10])
                if д:
                    даты.append(д)
                    break
    if not даты:
        return {}
    мн, мх = min(даты), max(даты)
    return {"начало": мн[:8] + "01", "конец": мх, "на_дату": мн[:8] + "01"}


# ── привязка рецепт ↔ файл ───────────────────────────────────────────────────────────────────────

def _норм(с: str) -> str:
    return str(с or "").lower().replace("ё", "е")


def _подходит(имя: str, маски) -> bool:
    if isinstance(маски, str):
        маски = [маски]
    if not маски:
        return False
    и = _норм(имя)
    for м in маски:
        if м and fnmatch.fnmatchcase(и, _норм(м)):
            return True
    return False


def _из_контекста(ключ: str, контекст: dict) -> str:
    к = _норм(ключ).strip()
    if к in ("начало_периода", "начало", "period_start", "с", "дата_с"):
        return str(контекст.get("начало") or "")
    if к in ("конец_периода", "конец", "period_end", "по", "дата_по"):
        return str(контекст.get("конец") or "")
    if к in ("на_дату", "дата", "date", "as_of"):
        return str(контекст.get("на_дату") or контекст.get("начало") or "")
    return str(контекст.get(ключ) or "")


def _параметр(spec, вложение: dict | None, контекст: dict) -> str:
    if spec is None:
        return ""
    if isinstance(spec, (str, int, float)):
        return _из_контекста(str(spec), контекст) if isinstance(spec, str) else str(spec)
    if isinstance(spec, list):
        for s in spec:
            v = _параметр(s, вложение, контекст)
            if str(v or "").strip():
                return str(v)
        return ""
    if not isinstance(spec, dict):
        return ""
    if "константа" in spec:
        return str(spec.get("константа") if spec.get("константа") is not None else "")
    if "или" in spec:
        return _параметр(spec.get("или") or [], вложение, контекст)
    if "поле" in spec:
        поле = _норм(spec.get("поле"))
        if not вложение:
            return ""
        if поле in ("path", "путь"):
            return str(вложение.get("path") or "")
        if поле in ("name", "имя", "имя_файла"):
            return str(вложение.get("name") or "")
        if поле == "ext":
            return str(вложение.get("ext") or "")
        if поле == "id":
            return str(вложение.get("id") or "")
        return str(вложение.get(поле) or "")
    if "контекст" in spec:
        return _из_контекста(str(spec.get("контекст") or ""), контекст)
    if "регекс" in spec:
        источник = _норм(spec.get("источник") or "имя")
        if источник in ("имя", "name", "имя_файла"):
            текст = str((вложение or {}).get("name") or "")
        elif источник in ("путь", "path"):
            текст = str((вложение or {}).get("path") or "")
        elif источник in ("контекст", "текст", "text"):
            текст = str(контекст.get("текст") or "")
        else:
            текст = str((вложение or {}).get(источник) or "")
        if not текст:
            return ""
        флаги = re.IGNORECASE if spec.get("игнорировать_регистр") else 0
        try:
            найдено = list(re.finditer(str(spec.get("регекс") or ""), текст, флаги))
        except re.error:
            return ""
        if not найдено:
            return ""
        m = найдено[-1]  # контекст: поручение пользователя идёт после текста файлов — берём последнее
        try:
            группа = int(spec.get("группа", 1))
            значение = m.group(группа) if группа <= (m.lastindex or 0) else m.group(0)
        except (IndexError, ValueError):
            значение = m.group(0)
        return str(значение or "").strip()
    return ""


def _параметры(вл: dict, вложение: dict | None, контекст: dict) -> dict:
    out = {}
    for имя, spec in (вл.get("параметры") or {}).items():
        v = _параметр(spec, вложение, контекст)
        if str(v or "").strip() != "":
            out[str(имя)] = v
    if "path" not in out and вложение and вложение.get("path") and not вл.get("без_path"):
        out["path"] = вложение["path"]
    return out


# ── загрузка ─────────────────────────────────────────────────────────────────────────────────────

def _карта_рецептов() -> dict:
    карта: dict = {}
    try:
        имена = ape.data_recipes()
    except Exception:  # noqa: BLE001
        return карта
    for name in имена:
        try:
            r = ape.data_load_recipe(name)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(r, dict):
            карта[str(name)] = r
    return карта


def _запустить(name: str, параметры: dict | None = None) -> tuple:
    """data_run в отдельном потоке — синхронный разбор xlsx не должен блокировать цикл событий."""
    if параметры:
        return ape.data_run(name, reset=True, параметры=параметры)
    return ape.data_run(name, reset=True)


async def _в_потоке(name: str, параметры: dict | None = None) -> tuple:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _запустить, name, параметры)


async def загрузить_вложения(agent: dict, user_context: str = "",
                             вложения: list[dict] | None = None,
                             нужные_сущности: set[str] | None = None) -> dict:
    """Загрузить внешние файлы чата рецептами, объявившими `вложения`, и пересчитать производные.

    Возвращает сводку `{загружено, обновлено, ошибки, пропущено}` — её пишет журнал прогона.
    """
    сводка = {"загружено": [], "обновлено": [], "подготовлено": [], "ошибки": [], "пропущено": []}
    файлы = [a for a in (вложения or []) if isinstance(a, dict) and a.get("path")]
    if not файлы:
        return сводка
    рецепты = _карта_рецептов()
    привязанные = {имя: r for имя, r in рецепты.items()
                   if isinstance(r.get("вложения"), dict)
                   and str(имя) not in getattr(ape, "_ДЕМО_РЕЦЕПТЫ", set())}
    if not привязанные:
        _лог("info", "attachments.no_recipes", files=len(файлы))
        return сводка
    контекст = разобрать_контекст(user_context, файлы)
    контекст["текст"] = str(user_context or "")

    # 1) подготовительные рецепты (справочники формы и т.п.) — один раз, до файлов
    задачи: list[tuple[str, dict, dict]] = []
    подготовить: list[str] = []
    for имя, r in привязанные.items():
        вл = r.get("вложения") or {}
        if вл.get("после_загрузки"):
            continue
        маски = вл.get("маски") or вл.get("маска") or []
        for a in файлы:
            if not _подходит(str(a.get("name") or ""), маски):
                continue
            параметры = _параметры(вл, a, контекст)
            задачи.append((имя, r, {"файл": a, "параметры": параметры}))
            for p in (вл.get("подготовить") or []):
                if str(p) not in подготовить:
                    подготовить.append(str(p))
    if not задачи:
        _лог("info", "attachments.no_match", files=len(файлы))
        return сводка
    for pid in подготовить:
        spec = рецепты.get(pid)
        if not spec:
            сводка["ошибки"].append(f"подготовка: нет рецепта {pid}")
            continue
        try:
            await _в_потоке(pid)
            об = str(spec.get("entity") or "")
            if об and об not in сводка["подготовлено"]:
                сводка["подготовлено"].append(об)
        except Exception as ex:  # noqa: BLE001
            _лог("warn", "attachments.prepare_failed", recipe=pid, error=str(ex)[:200])
            сводка["ошибки"].append(f"{pid}: {str(ex)[:160]}")

    обновлено: set[str] = set()
    запущенные: set[str] = set()
    отложенные: list[tuple[str, dict, dict]] = []

    async def _выполнить(задача: tuple[str, dict, dict]) -> bool:
        имя, r, ctx = задача
        параметры = ctx["параметры"]
        required = [str(p) for p in (r.get("требуемые_параметры") or [])]
        нет = [p for p in required if str(параметры.get(p) or "").strip() == ""]
        if нет:
            _лог("info", "attachments.recipe_skipped", recipe=имя, file=ctx["файл"].get("name"),
                 reason="нет параметров: " + ", ".join(нет))
            сводка["пропущено"].append({"рецепт": имя, "файл": ctx["файл"].get("name"),
                                        "почему": "нет параметров: " + ", ".join(нет)})
            return False
        try:
            entity, записано, отброшено, невалидно = await _в_потоке(имя, параметры)
        except Exception as ex:  # noqa: BLE001
            _лог("warn", "attachments.recipe_failed", recipe=имя, file=ctx["файл"].get("name"),
                 error=str(ex)[:200])
            сводка["ошибки"].append(f"{имя} ({ctx['файл'].get('name')}): {str(ex)[:160]}")
            return False
        запущенные.add(имя)
        обновлено.add(str(entity))
        сводка["загружено"].append({"рецепт": имя, "файл": ctx["файл"].get("name"),
                                    "сущность": entity, "записей": записано,
                                    "отброшено": отброшено, "невалидно": невалидно})
        _лог("info", "attachments.recipe_done", recipe=имя, entity=entity,
             file=ctx["файл"].get("name"), records=записано)
        return True

    # 2) первый проход: рецепты, у которых все параметры уже есть
    for задача in задачи:
        имя, r, ctx = задача
        required = [str(p) for p in (r.get("требуемые_параметры") or [])]
        if all(str(ctx["параметры"].get(p) or "").strip() for p in required):
            await _выполнить(задача)
        else:
            отложенные.append(задача)

    # 3) период из загруженных дат, если в поручении/имени его не было, — второй шанс отложенным
    if отложенные:
        if not контекст.get("начало") or not контекст.get("конец"):
            из_данных = _период_из_данных(обновлено)
            for к, v in из_данных.items():
                контекст.setdefault(к, v)
            if "на_дату" not in контекст and контекст.get("начало"):
                контекст["на_дату"] = контекст["начало"]
        for задача in отложенные:
            имя, r, ctx = задача
            ctx["параметры"] = _параметры(r.get("вложения") or {}, ctx["файл"], контекст)
            await _выполнить(задача)

    # 4) производные computed-рецепты от загруженных сущностей (денежные слои и т.п.)
    for _ in range(10):
        шаг = False
        for имя, r in рецепты.items():
            src = r.get("source") or {}
            if src.get("kind") != "computed" or имя in запущенные:
                continue
            if str(имя) in getattr(ape, "_ДЕМО_РЕЦЕПТЫ", set()):
                continue
            if str(src.get("from_entity") or "") not in обновлено:
                continue
            required = [str(p) for p in (r.get("требуемые_параметры") or [])]
            параметры = {}
            if required:
                вл = r.get("вложения") if isinstance(r.get("вложения"), dict) else {}
                параметры = {p: _параметр((вл.get("параметры") or {}).get(p), None, контекст)
                             for p in required}
                if any(not str(параметры.get(p) or "").strip() for p in required):
                    continue
            try:
                entity, записано, _, _ = await _в_потоке(имя, параметры or None)
            except Exception as ex:  # noqa: BLE001
                _лог("warn", "attachments.computed_failed", recipe=имя, error=str(ex)[:200])
                сводка["ошибки"].append(f"{имя}: {str(ex)[:160]}")
                запущенные.add(имя)
                continue
            запущенные.add(имя)
            обновлено.add(str(entity))
            сводка["загружено"].append({"рецепт": имя, "файл": "", "сущность": entity,
                                        "записей": записано, "отброшено": 0, "невалидно": 0,
                                        "производный": True})
            _лог("info", "attachments.computed_done", recipe=имя, entity=entity, records=записано)
            шаг = True
        if not шаг:
            break

    # 5) итоговые рецепты после загрузки (готовая раскладка ОДДС и т.п.) — только если данные обновлены
    if обновлено:
        if not контекст.get("начало") or not контекст.get("конец"):
            for к, v in _период_из_данных(обновлено).items():
                контекст.setdefault(к, v)
        if "на_дату" not in контекст and контекст.get("начало"):
            контекст["на_дату"] = контекст["начало"]
        for имя, r in привязанные.items():
            вл = r.get("вложения") or {}
            if not вл.get("после_загрузки"):
                continue
            entity = str(r.get("entity") or "")
            if нужные_сущности is not None and entity and entity not in нужные_сущности:
                continue
            параметры = _параметры(вл, None, контекст)
            required = [str(p) for p in (r.get("требуемые_параметры") or [])]
            нет = [p for p in required if str(параметры.get(p) or "").strip() == ""]
            if нет:
                _лог("info", "attachments.after_skipped", recipe=имя,
                     reason="нет параметров: " + ", ".join(нет))
                сводка["пропущено"].append({"рецепт": имя, "файл": "",
                                            "почему": "нет параметров: " + ", ".join(нет)})
                continue
            try:
                entity_out, записано, _, _ = await _в_потоке(имя, параметры)
            except Exception as ex:  # noqa: BLE001
                _лог("warn", "attachments.after_failed", recipe=имя, error=str(ex)[:200])
                сводка["ошибки"].append(f"{имя}: {str(ex)[:160]}")
                continue
            обновлено.add(str(entity_out))
            сводка["загружено"].append({"рецепт": имя, "файл": "", "сущность": entity_out,
                                        "записей": записано, "отброшено": 0, "невалидно": 0,
                                        "итоговый": True})
            _лог("info", "attachments.after_done", recipe=имя, entity=entity_out, records=записано)

    сводка["обновлено"] = sorted(обновлено)
    return сводка

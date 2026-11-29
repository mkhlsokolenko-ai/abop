# -*- coding: utf-8 -*-
"""Таксономия отказов прогона (FR-7, ADR-088).

Прежде отказ задания был строкой «TypeName: текст» — и разбирался чтением логов:
повторяемый сбой (бокс занят) не отличался от неповторяемого (ключ отозван), а
requeue решали только счётчиком попыток. Здесь — стабильный словарь кодов с флагом
retriable: авто-requeue идёт только повторяемым, неповторяемые сразу человеку,
«unknown» — тоже код и тоже на разбор (отказ без кода невозможен — критерий FR-7).

Словарь — данные: код добавляется здесь, метрика и шина подхватят его сами.
"""
from __future__ import annotations

# код → (retriable, что значит, кто действует)
СЛОВАРЬ: dict[str, dict] = {
    "provider_auth":       {"retriable": False, "что": "ключ или токен провайдера отвергнут",
                            "кто": "человек: заменить ключ в настройках"},
    "provider_overloaded": {"retriable": True,  "что": "провайдер перегружен (429/5xx)",
                            "кто": "повтор попытки; при повторе — смотреть квоты"},
    "provider_timeout":    {"retriable": True,  "что": "внешний провайдер не ответил вовремя",
                            "кто": "повтор попытки"},
    "capacity_timeout":    {"retriable": True,  "что": "свой бокс занят или не отвечает",
                            "кто": "повтор попытки; при повторе — здоровье GPU-бокса"},
    "network":             {"retriable": True,  "что": "сеть до провайдера недоступна",
                            "кто": "повтор попытки; при повторе — связность"},
    "timeout":             {"retriable": True,  "что": "попытка задания не уложилась в срок",
                            "кто": "повтор с готовых частей (кэш задания)"},
    "oom":                 {"retriable": True,  "что": "память воркера исчерпана",
                            "кто": "повтор после освобождения; далее — лимиты FR-8"},
    "schema.invalid":      {"retriable": True,  "что": "ответ модели не разобран схемой",
                            "кто": "повтор попытки; при повторе — шаблон навыка"},
    "budget.exceeded":     {"retriable": False, "что": "бюджет прогона исчерпан",
                            "кто": "человек: поднять бюджет или урезать задачу"},
    "cancelled":           {"retriable": False, "что": "отменено человеком",
                            "кто": "не действие, а факт"},
    "internal":            {"retriable": True,  "что": "исключение нашего кода",
                            "кто": "повтор (попытки ограничены); при повторе — разработке"},
    "unknown":             {"retriable": False, "что": "не классифицировано",
                            "кто": "на разбор: пополнить классификатор"},
}


def retriable(код: str) -> bool:
    """Повторяем ли отказ: авто-requeue живёт только этим флагом (FR-7)."""
    return bool((СЛОВАРЬ.get(str(код or "")) or {}).get("retriable"))


def описать(код: str) -> dict:
    return dict(СЛОВАРЬ.get(str(код or "")) or СЛОВАРЬ["unknown"])


def классифицировать(ошибка: BaseException | str, *, base_url: str = "") -> str:
    """Стабильный код по факту ошибки. Детерминированный матчер — никакой магии:
    статус-коды и слова ошибки против словаря; не совпало — unknown (на разбор).

    base_url различает СВОЙ бокс и внешнего провайдера: таймаут своего — capacity,
    таймаут чужого — provider_timeout. Это разные действия (здоровье бокса против
    квот провайдера), прятать их в один код — терять половину смысла.
    """
    т = f"{type(ошибка).__name__}: {ошибка}" if isinstance(ошибка, BaseException) else str(ошибка or "")
    s = т.lower()
    b = str(base_url or "").lower()
    свой = "local" in b or "82." in b
    внешний = bool(b) and not свой
    if "401" in s or "403" in s or "unauthorized" in s or "forbidden" in s or \
       "api key" in s or "ключ" in s and "отозван" in s:
        return "provider_auth"
    if "429" in s or "503" in s or "overload" in s or "rate limit" in s or "quota" in s:
        return "provider_overloaded"
    if "timeout" in s or "timed out" in s or "таймаут" in s or "не уложил" in s:
        # явный контекст различает СВОЙ бокс и внешнего провайдера; без контекста это
        # попытка задания (её таймаут ловит worker_loop без всякой базы)
        if свой:
            return "capacity_timeout"
        return "provider_timeout" if внешний else "timeout"
    if "connection" in s or "refused" in s or "network" in s or "сеть" in s or \
       "name or service" in s or "temporary failure" in s:
        return "network"
    if "memory" in s or "oom" in s or "память" in s and "исчерп" in s:
        return "oom"
    if "бюджет" in s or "budget" in s:
        return "budget.exceeded"
    if "schema" in s or "json" in s and "parse" in s or "не разобран" in s:
        return "schema.invalid"
    if "отмен" in s or "cancel" in s:
        return "cancelled"
    if "все модели каскада" in s or "llm недоступен" in s:
        # каскад исчерпан: если дошли сюда — ни один матчер выше не узнал причину,
        # честнее unknown, чем угадывать внутренний сбой провайдера
        return "unknown"
    if isinstance(ошибка, Exception):
        return "internal"
    # строка вида «ValueError: …» — это рендер исключения (worker_loop всегда передаёт
    # именно такую строку): наш код сломался, а не провайдер. Прочий нераспознанный
    # текст — unknown, на разбор.
    import re as _re
    if _re.match(r"^[A-Za-z_.]+(Error|Exception|Timeout)\b", str(ошибка or "").strip()):
        return "internal"
    return "unknown"

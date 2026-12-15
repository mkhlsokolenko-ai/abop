# -*- coding: utf-8 -*-
"""Санитайзер текста на входе в Postgres. Стоит отдельно от db.py: тот тянет psycopg_pool
(в локальных тестах его нет), а чистить текст нужно и модулям, которые читают db лениво.

PG не хранит \\x00 ни в text, ни в jsonb: psycopg на таком параметре поднимает
UntranslatableCharacter и роняет запрос целиком — 500 на ровном месте. Пользовательский текст
приносит NUL с собой: 15.12 у Димы ЛЮБОЙ запуск агента падал именно так — бинарное вложение
чата (файл в UTF-16, прочитанный как текст) уехало в payload прогона. Информации в NUL ноль,
вырезаем молча.
"""
from __future__ import annotations


def без_nul(значение):
    """Рекурсивно вырезать \\x00 из строк (и строк внутри dict/list/tuple) перед записью в PG."""
    if isinstance(значение, str):
        return значение.replace("\x00", "")
    if isinstance(значение, dict):
        return {k: без_nul(v) for k, v in значение.items()}
    if isinstance(значение, (list, tuple)):
        return type(значение)(без_nul(v) for v in значение)
    return значение

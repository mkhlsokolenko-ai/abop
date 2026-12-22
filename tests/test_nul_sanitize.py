# -*- coding: utf-8 -*-
"""NUL в пользовательском тексте больше не роняет запись в PG.

15.12 у Димы ЛЮБОЙ запуск агента падал 500 (psycopg UntranslatableCharacter): PG не хранит
\x00 ни в text, ни в jsonb. Бинарное вложение чата — файл в UTF-16, прочитанный fallback'ом
utf-8/replace — уехало в payload прогона («=== ФАЙЛ: … (фрагмент) ===\n» с мусором). Санитайзер
стоит на записи (db.без_nul: очередь прогонов, чат-стор, заявки HITL), сайдкар чистит вложения
на входе И на чтении (старые записи) и честно декодирует UTF-16 вместо мусора.
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "desktop"))
for k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN"):
    os.environ.pop(k, None)
os.environ.setdefault("ABOP_DEV_AUTH", "1")


def test_без_nul_режет_рекурсивно_и_не_трогает_прочее():
    from server.textsafe import без_nul
    assert без_nul("а\x00б") == "аб"
    assert без_nul({"k": "а\x00б", "l": ["x\x00y", 1, None]}) == {"k": "аб", "l": ["xy", 1, None]}
    assert без_nul(7) == 7 and без_nul(None) is None
    assert без_nul(("a\x00",)) == ("a",)          # tuple остаётся tuple
    assert без_nul("abc") == "abc"                # чистый текст не меняется


def test_очередь_кладёт_в_json_без_nul():
    # _MEM-режим (без PG) — проверяем саму сборку параметров записи: json без \x00 переживёт jsonb
    from server.textsafe import без_nul
    import json
    payload = {"user_context": "=== ФАЙЛ: а.xls (фрагмент) ===\n��\x11\x00", "budget": None}
    assert "\x00" not in json.dumps(без_nul(payload), ensure_ascii=False)


def test_extract_text_читает_utf16_выгрузку():
    pytest.importorskip("sidecar.modules.chat.module", reason="сайдкар десктопа недоступен")
    from sidecar.modules.chat import module as chat
    raw = "Сверка\r\nакты\r\n".encode("utf-16")          # с BOM \xff\xfe — как выгрузка 1С/Excel
    text = chat._extract_text("выгрузка.txt", raw)
    assert "Сверка" in text and "акты" in text, "UTF-16-файл читается мусором"
    assert "\x00" not in text


def test_extract_text_читает_старый_xls():
    pytest.importorskip("sidecar.modules.chat.module", reason="сайдкар десктопа недоступен")
    from sidecar.modules.chat import module as chat
    raw = (ROOT / "tests" / "fixtures" / "attach_1c.xls").read_bytes()
    assert chat._extract_text("ОДДС.xls", raw) == "[Лист: ОДДС]\nстатья | сумма\nЗапчасти | 10\nАренда | 1200.5"


def test_extract_text_отвергает_бинарник_без_текстового_слоя():
    pytest.importorskip("sidecar.modules.chat.module", reason="сайдкар десктопа недоступен")
    from sidecar.modules.chat import module as chat
    # заголовок OLE2 (.doc): мусор вместо текста — раньше уезжал в контекст и ронял запись прогона
    with pytest.raises(ValueError):
        chat._extract_text("акт.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1\x00\x00\x00\x00")


def test_extract_text_отвергает_utf8_с_nul():
    # NUL внутри utf-8-потока — признак бинарника: честный отказ лучше мусора в контексте
    pytest.importorskip("sidecar.modules.chat.module", reason="сайдкар десктопа недоступен")
    from sidecar.modules.chat import module as chat
    with pytest.raises(ValueError):
        chat._extract_text("заметка.txt", "был\x00NUL".encode("utf-8"))


def test_вложения_старые_чистятся_на_чтении():
    # записи, сохранённые ДО санитайзера, уже несут NUL: чтение в контекст должно чистить
    pytest.importorskip("sidecar.modules.chat.module", reason="сайдкар десктопа недоступен")
    from sidecar.modules.chat import module as chat
    assert "\x00" not in chat._чистый("а\x00б\x00в")


def test_чат_стор_чистит_title_на_входе():
    from server import chat_store
    t = asyncio.run(chat_store.create("sub-test", title="а\x00б"))
    assert t["title"] == "аб", "title с NUL ушёл в стор как есть"


def test_сенд_вложения_оборачиваются_без_nul():
    # обёртка «=== ФАЙЛ: … (фрагмент) ===» — то, что реально падало в прод-логе
    pytest.importorskip("sidecar.modules.chat.module", reason="сайдкар десктопа недоступен")
    from sidecar.modules.chat import module as chat
    мусор = "=== ФАЙЛ: а.xls (фрагмент) ===\n\xff\xfe\x11\x00"
    assert "\x00" not in chat._чистый(мусор)

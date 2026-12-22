# -*- coding: utf-8 -*-
"""Вложения чата как внешние данные: оригинал сохраняется, рецепт сам объявляет файл/параметры.

Проверяем универсальный слой `attachments_ingest`: период из поручения/имени, привязка файлов к
рецептам по `вложения`, подготовка справочников, производные и итоговая раскладка ОДДС — без
ручного data_run. Механизм не привязан к счёту 51: отдельный прогон на счёте 60 показывает, что
файл грузится в общие сущности, а денежные слои его не видят.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
for k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"

from cli import ape  # noqa: E402
from server import attachments_ingest as ai  # noqa: E402
from server import chat_attachments_store as store  # noqa: E402
from server import dataplane_records as dr  # noqa: E402

ПАКЕТ = КОРЕНЬ / "verticals" / "oddc"
ФИКСТУРЫ = КОРЕНЬ / "tests" / "fixtures" / "oddc"


def _ф(имя: str) -> str:
    return str(ФИКСТУРЫ / имя)


def _рецепты():
    for файл in sorted((ПАКЕТ / "recipes").glob("*.json")):
        r = json.loads(файл.read_text(encoding="utf-8"))
        src = dict(r.get("source") or {})
        if str(src.get("path", "")).startswith("/app/"):
            src["path"] = str(КОРЕНЬ) + src["path"][len("/app"):]
        yield ape._normalize_recipe(dict(r, source=src))


@contextlib.contextmanager
def _окружение():
    dr._сброс_для_тестов()
    dr.init()
    ape.set_record_store(dr)
    ape.set_recipe_store(list(_рецепты()))
    try:
        yield
    finally:
        ape.set_record_store(None)
        ape.set_recipe_store(None)
        dr._сброс_для_тестов()


def _вложение(ид: int, имя: str) -> dict:
    return {"id": ид, "name": имя, "ext": Path(имя).suffix, "path": _ф(имя), "size": 1}


def test_период_из_поручения_и_имени():
    assert ai.разобрать_период("Подготовь ОДДС за 2025 год по счёту 51") == {
        "начало": "2025-01-01", "конец": "2025-12-31"}
    assert ai.разобрать_период("за январь 2025") == {"начало": "2025-01-01", "конец": "2025-01-31"}
    assert ai.разобрать_период("за 2 квартал 2025") == {"начало": "2025-04-01", "конец": "2025-06-30"}
    assert ai.разобрать_период("с 01.02.2025 по 15.02.2025") == {
        "начало": "2025-02-01", "конец": "2025-02-15"}
    assert ai.разобрать_период("ОСВ на 01.01.2025") == {"на_дату": "2025-01-01"}
    assert ai.разобрать_контекст("отчёт", [_вложение(1, "Карточка счета 51 за 2024.xlsx")])[
        "начало"] == "2024-01-01"


def test_привязка_файла_и_параметров():
    assert ai._подходит("Карточка счета 51.xlsx", ["*карточк*"])
    assert not ai._подходит("Статьи ДДС.xlsx", ["*карточк*"])
    вл = {"параметры": {
        "path": {"поле": "path"},
        "счёт": {"или": [
            {"регекс": "сч[её]т\\w*\\s*(\\d+(?:\\.\\d+)*)", "источник": "контекст"},
            {"регекс": "сч[её]т\\w*[ _-]*(\\d+(?:\\.\\d+)*)", "источник": "имя"}]}}}
    файл = _вложение(1, "Карточка счета 60.01.xlsx")
    assert ai._параметры(вл, файл, {"текст": "по счёту 51"}) == {
        "path": файл["path"], "счёт": "51"}
    assert ai._параметры(вл, файл, {"текст": "без счёта"})["счёт"] == "60.01"


def test_оддс_из_вложений_чата_без_ручного_data_run():
    with _окружение():
        вложения = [_вложение(1, "Карточка счета 51.xlsx"),
                    _вложение(2, "ОСВ по счету 51.xlsx"),
                    _вложение(3, "Статьи ДДС.xlsx")]
        сводка = asyncio.run(ai.загрузить_вложения(
            {"id": "oddc", "graph": {"nodes": []}},
            user_context="Подготовь ОДДС за 2025 год по счёту 51", вложения=вложения))
        assert сводка["ошибки"] == [], сводка
        имена = {з["рецепт"] for з in сводка["загружено"]}
        assert {"oddc_card", "oddc_osv_balance", "oddc_osv_turnover", "oddc_dds_articles",
                "oddc_cash_movement", "oddc_cash_balance", "oddc_form_report"} <= имена, имена
        assert {"oddc_line", "oddc_rule", "payment_purpose_rule", "oddc_kind_line"} <= set(
            сводка["подготовлено"])
        строки = ape.data_query("oddc_report_line", None, None, 1000)
        коды = {r["код"]: r["отчётный"] for r in строки if r.get("вид_строки") == "строка"}
        assert коды["4111"] == "500000" and коды["4121"] == "-100000"
        assert len(ape.data_query("dds_article", None, None, 100)) == 6


def test_любой_счёт_из_вложения_и_период_по_датам_данных():
    with _окружение():
        вложения = [_вложение(1, "Карточка счета 51.xlsx"),
                    _вложение(2, "ОСВ по счету 51.xlsx"),
                    _вложение(3, "Статьи ДДС.xlsx")]
        сводка = asyncio.run(ai.загрузить_вложения(
            {"id": "oddc", "graph": {"nodes": []}},
            user_context="Сформируй ОДДС по счёту 51", вложения=вложения))
        assert сводка["ошибки"] == [], сводка
        assert any(з["рецепт"] == "oddc_form_report" for з in сводка["загружено"])
        коды = {r["код"]: r["отчётный"] for r in ape.data_query("oddc_report_line", None, None, 1000)
                if r.get("вид_строки") == "строка"}
        assert коды["4111"] == "500000"

    with _окружение():
        вложения = [_вложение(1, "Карточка счета 60.xlsx"),
                    _вложение(2, "ОСВ по счету 60.xlsx"),
                    _вложение(3, "Статьи ДДС.xlsx")]
        сводка = asyncio.run(ai.загрузить_вложения(
            {"id": "oddc", "graph": {"nodes": []}},
            user_context="Сформируй отчёт по счёту 60", вложения=вложения))
        записи = ape.data_query("accounting_entry", None, None, 100)
        assert {r["счёт"] for r in записи} == {"60"} and len(записи) == 2
        assert ape.data_query("cash_movement", None, None, 100) == []
        assert {b["счёт"] for b in ape.data_query("account_balance", None, None, 100)} == {"60"}
        # отчёт ОДДС по неденежному счёту честно не строится: движений в денежных слоях нет
        assert any("движений за период нет" in e for e in сводка["ошибки"]), сводка


def test_оригинал_вложения_сохраняется_и_достаётся_путём(tmp_path, monkeypatch):
    monkeypatch.setenv("ABOP_UPLOADS_DIR", str(tmp_path / "uploads"))
    monkeypatch.delenv("PG_DSN", raising=False)
    monkeypatch.delenv("ABOP_PG_DSN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store._MEM.clear()

    import base64

    async def сценарий():
        b64 = base64.b64encode("текст файла".encode("utf-8")).decode("ascii")
        карточка, почему = await store.положить_файл("u-1", 7, "выгрузка.txt", b64)
        assert карточка is not None, почему
        файлы = await store.файлы("u-1", ids=[карточка["id"]])
        assert len(файлы) == 1
        путь = Path(файлы[0]["path"])
        assert путь.is_file() and путь.read_bytes() == "текст файла".encode("utf-8")
        assert файлы[0]["size"] == len("текст файла".encode("utf-8"))
        assert await store.файлы("u-2", ids=[карточка["id"]]) == []

    asyncio.run(сценарий())
    store._MEM.clear()

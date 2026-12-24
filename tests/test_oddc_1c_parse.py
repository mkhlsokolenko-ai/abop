# -*- coding: utf-8 -*-
"""Универсальный разбор выгрузок 1С (карточка счёта, ОСВ, справочник статей ДДС).

Поставка живёт в `verticals/oddc/` и не привязана к счёту 51: счёт, дата и путь — параметры
запуска (`требуемые_параметры`), один рецепт обслуживает любой счёт. Проверяем три слоя:
адаптер таблиц (.xls/.xlsx со смещённой шапкой и многострочными ячейками), примитивы
карты/правил (if/coalesce/template/sub/line/negate, ||/&&, `_param`/`@_param`) и сквозной
конвейер «рецепты-данные → канонические сущности → детерминированная раскладка 0710005».
Неденежный счёт (60) грузится в общие сущности учёта, но в денежные слои и ОДДС не попадает.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
for k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"

from cli import ape  # noqa: E402
from server import compute  # noqa: E402
from server import dataplane_records as dr  # noqa: E402

ПАКЕТ = КОРЕНЬ / "verticals" / "oddc"
ФИКСТУРЫ = КОРЕНЬ / "tests" / "fixtures" / "oddc"


def _ф(имя: str) -> str:
    return str(ФИКСТУРЫ / имя)


def _рецепты():
    """Рецепты вертикали ODDC с путями, переписанными на локальный репозиторий."""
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


def _загрузить(счета=("51",)):
    """Эталонные справочники + указанные счета (карточка, ОСВ-остаток, ОСВ-обороты) + денежные слои."""
    for nm in ("oddc_form_lines", "oddc_form_rules", "oddc_form_purposes", "oddc_kinds"):
        ape.data_run(nm, reset=True)
    ape.data_run("oddc_dds_articles", reset=True,
                 параметры={"path": _ф("Статьи ДДС.xlsx")})
    for счёт in счета:
        ape.data_run("oddc_card", reset=True,
                     параметры={"path": _ф(f"Карточка счета {счёт}.xlsx"), "счёт": счёт})
        осв = _ф(f"ОСВ по счету {счёт}.xlsx")
        ape.data_run("oddc_osv_balance", reset=True,
                     параметры={"path": осв, "счёт": счёт, "на_дату": "2025-01-01"})
        ape.data_run("oddc_osv_turnover", reset=True,
                     параметры={"path": осв, "счёт": счёт})
    ape.data_run("oddc_cash_movement", reset=True)
    ape.data_run("oddc_cash_balance", reset=True)


def test_xls_адаптер_и_смещение_шапки():
    путь = str(КОРЕНЬ / "tests" / "fixtures" / "attach_1c.xls")
    строки = ape._adapter_xlsx({"path": путь, "header_row": 0})
    assert строки == [{"статья": "Запчасти", "сумма": 10.0},
                      {"статья": "Аренда", "сумма": 1200.5}], "пустая строка пропускается"
    только = ape._adapter_xlsx({"path": путь, "header_row": 0, "rows_from": 3})
    assert [r["статья"] for r in только] == ["Аренда"]
    свои = ape._adapter_xlsx({"path": путь, "columns": ["а", "б"], "rows_from": 1})
    assert свои[0] == {"а": "Запчасти", "б": 10.0}


def test_cast_дата_дд_мм_гггг():
    assert ape._cast("01.01.2025", "date") == "2025-01-01"
    assert ape._cast("31.12.2025 23:59:59", "date") == "2025-12-31"


def test_примитивы_карты_и_правил():
    row = {"дата": "09.01.2025", "док": "Списание с расчетного счета 00БМ-000021 от 09.01.2025 8:13:07\nПеревод",
           "а": "4070281, АО БАНК\nАренда офиса", "дт": "51", "кт": "62.01",
           "с_дт": 120.0, "с_кт": "", "_row": 3,
           "_param": {"счёт": "51", "счета_денежные": ["50", "51", "52", "55", "57"]}}
    assert ape._map_field({"col": "а", "line": 1}, row) == "Аренда офиса"
    assert ape._map_field({"col": "док", "line": 0,
                           "regex": r"(\S+)\s+от\s+\d{2}\.\d{2}\.\d{4}"}, row) == "00БМ-000021"
    assert ape._map_field({"coalesce": [{"col": "с_кт", "cast": "money"}, {"const": 0}]}, row) == 0
    assert ape._map_field({"template": "51:{дата}:{_row}"}, row) == "51:09.01.2025:3"
    assert ape._map_field({"template": "{_param.счёт}:{дата}:{_row}"}, row) == "51:09.01.2025:3"
    assert ape._map_field({"sub": [{"col": "с_дт", "cast": "money"}, {"col": "с_кт", "cast": "money"}]}, row) == 120.0
    assert ape._map_field({"col": "с_дт", "cast": "money", "negate": True}, row) == -120.0
    assert ape._map_field({"if": {"col": "дт", "eq": "51"}, "then": {"const": "да"}, "else": {"const": "нет"}}, row) == "да"
    assert ape._map_field({"if": {"col": "дт", "eq": {"_param": "счёт"}},
                           "then": {"const": "да"}, "else": {"const": "нет"}}, row) == "да"
    assert ape._map_field({"if": {"col": "_param.счёт", "in": {"_param": "счета_денежные"}},
                           "then": {"const": "да"}, "else": {"const": "нет"}}, row) == "да"
    assert ape._rule_ok("дт == 51 || кт == 51", row)
    assert ape._rule_ok("дт == @_param.счёт || кт == @_param.счёт", row)
    assert ape._rule_ok("дт == 51 && кт == 51", row) is False
    assert ape._rule_ok("дт != 99 && кт == 62.01", row)
    assert ape._rule_ok("дт == @_param.счёт && кт == @_param.счёт", row) is False


def test_рецепты_1с_сквозной():
    with _окружение():
        _загрузить(("51",))
        card = ape.data_query("accounting_entry", None, None, 100)
        assert len(card) == 4, "итоговая строка отсечена правилом дебет/кредит == 51"
        assert round(sum(float(r["сумма_дт"]) for r in card), 2) == 700000.0
        assert round(sum(float(r["сумма_кт"]) for r in card), 2) == 350000.0
        списание = next(r for r in card if r["вид"] == "списание" and r["статья_ддс"] == "Аренда офиса")
        assert списание["дата"] == "2025-01-01"
        assert списание["документ"] == "00Д-000001"
        assert списание["сумма"] == -100000.0
        assert списание["контрагент"] == 'ООО "Арендодатель"'
        assert списание["назначение"] == "Оплата аренды офиса за январь"

        движения = ape.data_query("cash_movement", None, None, 100)
        assert len(движения) == 4
        внутр = next(d for d in движения if d["вид"] == "внутреннее")
        assert внутр["сумма"] == 200000.0 and внутр["признак"] == "внутреннее"
        assert round(sum(float(d["сумма"]) for d in движения), 2) == 550000.0

        остатки = ape.data_query("cash_balance", None, None, 100)
        assert len(остатки) == 1
        assert остатки[0]["на_дату"] == "2025-01-01"
        assert остатки[0]["сумма"] == 1000000.0
        assert остатки[0]["источник"] == "учёт" and остатки[0]["вид"] == ""

        обороты = ape.data_query("account_turnover", None, None, 100)
        assert len(обороты) == 4
        аренда = next(o for o in обороты if o["статья"] == "Аренда офиса")
        assert аренда["дт"] == 0 and аренда["кт"] == 100000.0 and аренда["оборот"] == -100000.0
        assert len(ape.data_query("dds_article", None, None, 100)) == 6
        assert len(ape.data_query("oddc_kind_line", None, None, 100)) == 24

        for поле in ("сумма_дт", "сумма_кт"):
            rc = compute.run({"op": "reconcile", "entity": "accounting_entry", "field": поле,
                              "key": "статья_ддс", "right_entity": "account_turnover"})
            assert rc["result"]["breaks"] == [], f"карточка и ОСВ разошлись по {поле}"
            assert rc["result"]["matched"] == 4 and rc["result"]["total_delta"] == 0

        ape.data_run("oddc_form_report", reset=True,
                     параметры={"период_с": "2025-01-01", "период_по": "2025-12-31"})
        строки = ape.data_query("oddc_report_line", None, None, 1000)
        коды = {r["код"]: r["отчётный"] for r in строки if r.get("вид_строки") == "строка"}
        assert коды["4111"] == "500000" and коды["4121"] == "-100000"


def test_любой_счёт_и_неденежные_в_оддс_не_попадают():
    """Счёт 60 грузится в общие сущности учёта, но денежные слои и ОДДС его не видят."""
    with _окружение():
        _загрузить(("51", "60"))
        card = ape.data_query("accounting_entry", None, None, 100)
        assert len(card) == 6
        по60 = [r for r in card if r["счёт"] == "60"]
        assert len(по60) == 2, "у счёта 60 своя карточка, счёт 51 не затёрт"
        assert {(r["дт"], r["кт"], r["вид"]) for r in по60} == {("41", "60", "кредит"),
                                                               ("60", "51", "дебет")}
        assert {r["контрагент"] for r in по60} == {'ООО "Поставщик"'}
        assert all(r["статья_ддс"] == "" for r in по60), "статья ДДС — только у денежных счетов"
        assert round(sum(float(r["сумма_дт"]) for r in по60), 2) == 70000.0
        assert round(sum(float(r["сумма_кт"]) for r in по60), 2) == 120000.0

        балансы = {b["счёт"]: b["сумма"] for b in ape.data_query("account_balance", None, None, 100)}
        assert балансы == {"51": 1000000.0, "60": -300000.0}, балансы

        движения = ape.data_query("cash_movement", None, None, 100)
        assert len(движения) == 4 and all(d["счёт"] == "51" for d in движения)
        assert round(sum(float(d["сумма"]) for d in движения), 2) == 550000.0
        остатки = ape.data_query("cash_balance", None, None, 100)
        assert len(остатки) == 1 and остатки[0]["счёт"] == "51"
        assert остатки[0]["сумма"] == 1000000.0

        for поле in ("сумма_дт", "сумма_кт"):
            rc = compute.run({"op": "reconcile", "entity": "accounting_entry", "field": поле,
                              "key": "аналитика", "right_entity": "account_turnover"})
            assert rc["result"]["breaks"] == [], f"карточки и ОСВ разошлись по {поле}"
            assert rc["result"]["matched"] == 5 and rc["result"]["total_delta"] == 0

        р = json.loads(ape._t_oddc_rollup({"период_с": "2025-01-01", "период_по": "2025-12-31"}))
        assert р["итоги"]["остаток_начало_4450"] == "1000000", "остаток 60 не должен попасть в 4450"
        assert р["итоги"]["сальдо_4400"] == "350000"
        assert р["контроль"]["движений_в_периоде"] == 4


def test_сброс_начисто_по_счёту_не_стирает_чужой_счёт():
    with _окружение():
        _загрузить(("51",))
        ape.data_run("oddc_card", reset=True,
                     параметры={"path": _ф("Карточка счета 60.xlsx"), "счёт": "60"})
        assert len(ape.data_query("accounting_entry", None, None, 100)) == 6
        ape.data_run("oddc_card", reset=True,
                     параметры={"path": _ф("Карточка счета 51.xlsx"), "счёт": "51"})
        card = ape.data_query("accounting_entry", None, None, 100)
        assert len(card) == 6 and sum(1 for r in card if r["счёт"] == "60") == 2
        ape.data_run("oddc_card", reset=True,
                     параметры={"path": _ф("Карточка счета 60.xlsx"), "счёт": "60"})
        card = ape.data_query("accounting_entry", None, None, 100)
        assert len(card) == 6 and sum(1 for r in card if r["счёт"] == "51") == 4


def test_обязательные_параметры_названы_в_ошибке():
    with _окружение():
        with pytest.raises(ValueError) as счёт:
            ape.data_run("oddc_card", reset=True,
                         параметры={"path": _ф("Карточка счета 51.xlsx")})
        assert "счёт" in str(счёт.value)
        with pytest.raises(ValueError) as путь:
            ape.data_run("oddc_card", reset=True, параметры={"счёт": "51"})
        assert "path" in str(путь.value)


def test_раскладка_по_1с_карточке():
    with _окружение():
        _загрузить(("51",))
        р = json.loads(ape._t_oddc_rollup({"период_с": "2025-01-01", "период_по": "2025-12-31"}))
        тек = {r["код"]: r["отчётный"] for r in р["текущие"] if r.get("вид_строки") == "строка"}
        assert тек["4111"] == "500000"
        assert тек["4121"] == "-100000"
        assert р["итоги"]["сальдо_4400"] == "350000"
        assert р["итоги"]["остаток_начало_4450"] == "1000000"
        assert "нет подтверждённого остатка на 2025-12-31" in р["итоги"]["остаток_конец_4500"]
        assert "не удалось определить" in р["увязка"]["по_балансу"]
        assert р["контроль"] == {"движений_в_периоде": 4, "разнесено": 3,
                                 "исключено_движений": 1, "к_дозаполнению": 0,
                                 "спорных": 0, "все_учтены": True}
        искл = {и["что"]: и for и in р["исключено"]}
        assert искл["внутреннее"]["сумма"] == "200000" and искл["внутреннее"]["документов"] == 1
        assert not р["спорное"]
        assert тек["4129"] == "-50000"
        assert "71.01" in next(x["основание"] for x in р["расшифровка"] if x["код"] == "4129")


def test_демо_данные_не_засоряют_прод_расчёт():
    with _окружение():
        _загрузить(("51",))
        дп = {"recipe": "oddc_cash", "source": "json:/app/demo/oddc/cash.json",
              "fetched_at": 9999999999}
        dr.append("cash_movement", [{
            "id": "демо-движение", "дата": "2025-01-15", "счёт": "51", "вид": "поступление",
            "признак": "", "статья_ддс": "Аренда офиса", "сумма": 999999.0,
            "документ": "ДЕМО-1", "контрагент": "Демо", "provenance": дп}])
        dr.append("cash_balance", [{
            "id": "ост-51", "на_дату": "2025-01-01", "счёт": "51", "сумма": 888888.0,
            "источник": "учёт", "вид": "", "provenance": дп}])
        dr.append("oddc_line", [{
            "id": "4111", "наименование": "ДЕМО-СТРОКА", "раздел": "текущие",
            "родитель": "4110", "роль": "", "статьи": [], "provenance": дп}])

        р = json.loads(ape._t_oddc_rollup({"период_с": "2025-01-01", "период_по": "2025-12-31"}))
        тек = {r["код"]: r for r in р["текущие"] if r.get("вид_строки") == "строка"}
        assert тек["4111"]["отчётный"] == "500000"
        assert тек["4111"]["наименование"] != "ДЕМО-СТРОКА", "демо не затёрло строку формы"
        assert тек["4121"]["отчётный"] == "-100000"
        assert р["итоги"]["остаток_начало_4450"] == "1000000"
        assert "нет подтверждённого остатка на 2025-12-31" in р["итоги"]["остаток_конец_4500"]
        assert р["контроль"]["движений_в_периоде"] == 4

        итог = json.loads(ape.AGENT_TOOLS["data_compute"][0](
            {"op": "group_by", "entity": "cash_movement", "key": "счёт", "field": "сумма"}))
        assert итог["result"] == [{"key": "51", "value": 550000.0}]

        ape.data_run("oddc_form_report", reset=True,
                     параметры={"период_с": "2025-01-01", "период_по": "2025-12-31"})
        dr.append("oddc_report_line", [{
            "id": "текущие:4111", "вид": "строка", "раздел": "текущие", "код": "4111",
            "наименование": "ДЕМО-СТРОКА", "отчётный": "999999", "provenance": дп}])
        строки = ape.записи_без_демо("oddc_report_line", None, 1000)
        assert next(r for r in строки if r["id"] == "текущие:4111")["отчётный"] == "500000"


def test_data_compute_инструмент_видит_данные():
    with _окружение():
        _загрузить(("51",))
        вызов, _описание = ape.AGENT_TOOLS["data_compute"]
        итог = json.loads(вызов({"op": "group_by", "entity": "accounting_entry",
                                 "key": "статья_ддс", "field": "сумма"}))
        assert "chart" not in итог, "график дублирует числа и в ответ инструменту не идёт"
        по = {i["key"]: i["value"] for i in итог["result"]}
        assert по["Аренда офиса"] == -100000.0
        assert по["Внутреннее перемещение денежных средств"] == 0.0

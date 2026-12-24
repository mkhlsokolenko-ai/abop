"""Период поручения, независимые обороты счёта и остатки ОСВ."""
import asyncio

import openpyxl
import pytest

from test_chat_attachments_ingest import _окружение, _вложение, ai, ape
from server import run_exec


def _файлы(tmp_path, организация="ООО Пример", конец=1350000.17):
    файлы = []
    for i, имя in enumerate(("Карточка счета 51.xlsx", "ОСВ по счету 51.xlsx"), 1):
        файл = _вложение(i, имя)
        book = openpyxl.load_workbook(файл["path"])
        sheet = book.active
        sheet["A1"] = "ООО Пример" if i == 1 else организация
        sheet["A2"] = ("Карточка счета" if i == 1 else "ОСВ по счету") + " 51 за 2025 г."
        if i == 1:
            for j, дата in enumerate(("01.01.2025", "01.02.2025", "01.07.2025", "31.12.2025"), 9):
                sheet.cell(j, 1, дата)
            for дата in ("31.12.2024", "01.01.2026"):
                sheet.append([дата] + [c.value for c in sheet[9][1:]])
        else:
            for row in (9, sheet.max_row):
                sheet.cell(row, 2, 1000000.17)
                sheet.cell(row, 6, конец)
        файл["path"] = str(tmp_path / имя)
        book.save(файл["path"])
        файлы.append(файл)
    return файлы


@pytest.mark.parametrize("запрос,по,число,остаток", [
    ("2025 год", "2025-12-31", 4, "1350000.17"),
    ("январь 2025", "2025-01-31", 1, "900000.17"),
])
def test_период_и_контроль(tmp_path, запрос, по, число, остаток):
    with _окружение():
        контекст = "ПРИЛОЖЕННЫЕ ДОКУМЕНТЫ:\nс 01.01.2025 по 31.01.2025\n\nОДДС за " + запрос
        сводка = asyncio.run(ai.загрузить_вложения({"id": "oddc"}, контекст, _файлы(tmp_path)))
        assert not сводка["ошибки"]
        пакет = сводка["пакет_оддс"]
        раскладка = ape._оддс_раскладка("2025-01-01", по, пакет)
        assert раскладка["контроль"]["движений_в_периоде"] == число
        result = {"verdict": {"ok": True}, "findings": [{"skill": "oddc-build", "structured": {}}]}
        run_exec._оддс_подменить(result, пакет)
        блоки = result["findings"][0]["structured"]
        assert блоки["отчётный_период"] == "2025-01-01 — " + по
        assert блоки["итоги"]["остаток_начало_4450"] == "1000000.17"
        assert блоки["итоги"]["остаток_конец_4500"] == остаток
        assert not result["verdict"]["ok"]
        assert not run_exec._оддс_из_данных("другой пакет")[0]


def test_другая_организация(tmp_path):
    with _окружение():
        сводка = asyncio.run(ai.загрузить_вложения({"id": "oddc"}, "ОДДС за 2025 год", _файлы(tmp_path, "ООО Другое")))
        блоки, _ = run_exec._оддс_из_данных(сводка["пакет_оддс"])
        for поле in ("остаток_начало_4450", "остаток_конец_4500"):
            assert "не удалось определить" in блоки["итоги"][поле]

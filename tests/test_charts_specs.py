# -*- coding: utf-8 -*-
"""Графики отчёта обязаны переживать «человеческие» значения: разницу сверок пишет не только
движок (модель/импорт дают строки «30 000 ₽»), и одна строка не должна ронять весь отчёт
500-й на GET /api/runs/{id}/report — обе кнопки отчёта ходят через один рендер (репетиция 01.12)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from server import charts  # noqa: E402


def test_auto_specs_строка_разницы_не_роняет_отчёт():
    specs = charts.auto_specs({"investigations": [
        {"id": "INV-1", "сверка": {"разница_₽": "30 000 ₽"}},
        {"id": "INV-2", "сверка": {"разница_₽": 12000.5}},
        {"id": "INV-3", "сверка": {"разница_₽": 8_000}},
    ]})
    bars = [s for s in specs if str(s.get("title", "")).startswith("Расхождения")]
    assert len(bars) == 1, "числовые разницы рисуются, строка читается нулём и не валит рендер"
    data = bars[0]["series"][0]["data"]
    assert 12000.5 in data and 8000.0 in data and 30000.0 not in data
    assert charts._число_руб("1 234,50") == 1234.5 and charts._число_руб(None) == 0.0
    assert charts._число_руб("—") == 0.0

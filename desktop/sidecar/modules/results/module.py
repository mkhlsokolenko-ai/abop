"""Модуль «Результаты» (v11.3, мокап results): витрина готовых расчётов.

Своих ручек нет — экран тонкий: читает журнал прогонов (/api/modules/runs/list)
и собирает карточки результатов с итогом и выходом на отчёт/прогон. Живые данные,
форма мокапа (filterBlock + block10).
"""
from __future__ import annotations

from fastapi import APIRouter

MANIFEST = {"id": "results", "title": "Результаты", "icon": "doc", "ui": "results", "order": 26}
router = APIRouter()

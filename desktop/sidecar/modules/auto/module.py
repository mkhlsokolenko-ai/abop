"""Модуль «Автоматизации» (v11.3, мокап auto): расписания и цепочки агентов.

Своих ручек нет — экран тонкий: читает живые реестры модуля agents
(/api/modules/agents/schedules, /pipelines) и показывает управление: пауза тут
не выдумана — ручки включения нет, есть удаление (с подтверждением) и запуск
цепочки (уходит в чат — там вся визуальная механика прогона).
"""
from __future__ import annotations

from fastapi import APIRouter

MANIFEST = {"id": "auto", "title": "Автоматизации", "icon": "repeat", "ui": "auto", "order": 28}
router = APIRouter()

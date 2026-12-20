# -*- coding: utf-8 -*-
"""Шаг 7 плана прав (docs/ACCESS_RIGHTS_IMPL_PLAN.md §9, п. 7; G9): срок виртуального ключа в веб-форме.
Исходник — webapp/src/template.html; сборка — webapp/index.html (пересобирать: python webapp/build.py build).
Срок обязателен и без дефолта: «Завести» без срока не зовёт POST, тело несёт term: {days}|{date};
карточка ключа показывает чип срока («до ДАТА»/«без срока»/«истёк»)."""
import io
import os

ROOT = os.path.join(os.path.dirname(__file__), "..", "webapp")


def _read(p):
    return io.open(os.path.join(ROOT, *p.split("/")), encoding="utf-8").read()


def test_модалка_ключа_лестница_срока_без_дефолта():
    t = _read("src/template.html")
    assert "llmKeyNewTermChips" in t and "[7, 30, 90, 180, 365]" in t, "нет лестницы срока в модалке выдачи ключа"
    assert "termDays: d, termDate: ''" in t and "termDate: String(e.target.value || '').slice(0, 10), termDays: 0" in t, \
        "ступень и своя дата должны исключать друг друга"
    i = t.index("createLlmKey() {")
    тело = t[i:t.index("copyLlmKeySecret() {", i)]
    j = тело.index("body.term = срок")
    assert "{ date:" in тело[:j] and "{ days:" in тело[:j], "POST /api/llm/keys не несёт term: {date}|{days}"
    assert "fetch('/api/llm/keys'" not in тело[:j] and "return;" in тело[:j], \
        "без срока «Завести» должно останавливаться до запроса, а не звать сервер"
    assert "never" not in тело, "«бессрочно» ключам недоступно (rights/terms.parse never=False)"


def test_карточка_ключа_показывает_срок_и_истёк():
    t = _read("src/template.html")
    assert "tillChip" in t and "k['истёк']" in t and "'без срока'" in t, "карточка ключа не показывает срок"
    assert "'истёк '" in t and "'срок истёк — заведите новый ключ'" in t, "истёкший ключ не отличим в реестре"


def test_сборка_несёт_срок_ключа():
    b = _read("index.html")
    assert "llmKeyNewTermChips" in b and "tillChip" in b, \
        "webapp/index.html не пересобран (python webapp/build.py build)"

import asyncio
import shutil
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from server import web_api  # noqa: F401 — инициализирует путь CLI для роутов
from server import findings
from server.routes import runs


@pytest.fixture
def journal(monkeypatch):
    agent = {"id": "a", "family": "audit", "role": "аудитор"}
    data = {
        k: {"id": k, "agent_id": "a", "audit_scope": {"граница_расчёта": k}, "findings": [
            {"id": k, "проверка": "Платёж " + k, "класс": "B", "registry_id": k,
             "evidence": {"objects": [{"id": "doc", "title": k, "password": "hidden"}]}}
        ]} for k in ("visible", "private")
    }
    monkeypatch.setattr(runs.agent_store, "list_for", AsyncMock(return_value=[agent]))
    monkeypatch.setattr(runs.agent_store, "get", AsyncMock(return_value=agent))
    monkeypatch.setattr(runs.run_store, "list_runs", AsyncMock(return_value=list(data.values())))
    monkeypatch.setattr(runs.run_store, "get", AsyncMock(side_effect=data.get))
    monkeypatch.setattr(runs.finding_store, "labels_for_runs", AsyncMock(return_value={}))
    monkeypatch.setattr(runs.systems_store, "get", AsyncMock(side_effect=lambda k: {
        "id": k, "scope": ["audit" if k == "visible" else "finance"]}))
    monkeypatch.setattr(runs.findings_registry, "состояния", lambda ids: {k: "найдено" for k in ids})
    return {"department": "audit"}


def test_journal_scope_and_evidence(journal):
    result = asyncio.run(runs.findings_journal(u=journal, agent_id="a", q="платёж visible"))
    assert result["runs"] == ["visible"]
    assert result["shown"] == result["total"] == 1
    card, = result["items"]
    assert card["group_status"] == "найдено"
    assert card["evidence"]["objects"] == [{"id": "doc", "title": "visible"}]
    for route in (runs.run_findings, runs.run_get):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(route("private", journal))
        assert exc.value.status_code == 403


def test_related_defects_have_own_evidence():
    doc = {"uuid": "u"}
    a, b = findings.cards_for_run({"findings": [
        {"id": "a", "проверка": "A", "документ": doc},
        {"id": "b", "проверка": "B", "документ": doc, "доказательство": "Факт Б", "подсказка": "Шаг Б"},
    ]}, {})
    sibling, = a["co_defects"]
    assert sibling["id"] == b["id"]
    assert "Факт Б" in sibling["explain"]["where"]
    assert sibling["правило"]["подсказка"] == "Шаг Б"
    assert "evidence" not in a


@pytest.mark.skipif(not shutil.which("node"), reason="node недоступен")
def test_export_and_effect_use_same_model():
    root = Path(__file__).resolve().parents[1]
    subprocess.run(["node", "--input-type=module", "-"], cwd=root, check=True, input=r'''
import assert from "node:assert/strict";
import { evidence09, evidenceText09, safeSource09 } from "./desktop/ui/core/evidence09.js";
const c = {id: "f1", run_id: "r1", check: "Сверка", amount: 72000, group_status: "исправлено", evidence: {
  objects: [{id: "receipt", title: "Выписка № 602"}],
  defects: [{title: "Дефект 1", facts: "Факт A"}, {title: "Дефект 2", facts: "Факт B"}],
  effect: {type: "Возврат", status: "Подтверждён", amount: 72000, received_amount: 20000,
    basis: "Поступление по выписке", object_id: "receipt"},
}};
let m = evidence09(c), text = evidenceText09(m);
assert.equal(m.effect.status, "Подтверждён");
assert.equal(m.effect.value.replace(/\s/g, ""), "20000₽");
for (const part of ["f1", "r1", "Дефект 1", "Факт B", "Выписка № 602"]) assert.ok(text.includes(part), part);
c.evidence.objects = [];
m = evidence09(c);
assert.equal(m.effect.status, "Ожидаемый эффект");
assert.equal(evidence09({...c, doc_line: "receipt", doc: {Дата: "03.12.2026"}}).effect.status, "Ожидаемый эффект");
assert.equal(evidence09({doc_line: "УПД № 1", doc: {Дата: "01.12.2026"}}).timeline[0].event, "УПД № 1");
for (const effect of [
  {type: "Исправленная ошибка", status: "Подтверждён", basis: "Повторная сверка"},
  {type: "Экономия времени", status: "Подтверждён", basis: "Замер", amount: 25, unit: "мин"},
]) {
  const model = evidence09({evidence: {effect}});
  assert.equal(model.effect.status, "Подтверждён");
  const txt = evidenceText09(model);
  for (const part of [effect.type, effect.basis, effect.amount ? "25 мин" : "Нет данных"]) assert.ok(txt.includes(part), part);
}
assert.equal(safeSource09("javascript:void(0)"), "");
assert.equal(evidence09({group_status: "исправлено"}).effect.status, "Эффект не установлен");
''', encoding="utf-8", timeout=20)

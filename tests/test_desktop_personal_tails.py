# -*- coding: utf-8 -*-
"""Сторожа хвостов мокапа без кода (14.12): личные списки в PG, личная квота,
«Как обработаны данные» прогона. Хвосты едут в трёх слоях — сервер (identity),
сайдкар (cabinet), UI (wire113) — сторожим связку целиком, а не файлы поодиночке.
"""
from __future__ import annotations

from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
UI = КОРЕНЬ / "desktop" / "ui"
WIRE = (UI / "core" / "wire113.js").read_text(encoding="utf-8")
CABINET = (КОРЕНЬ / "desktop" / "sidecar" / "modules" / "cabinet" / "module.py").read_text(encoding="utf-8")
IDENTITY = (КОРЕНЬ / "server" / "routes" / "identity.py").read_text(encoding="utf-8")
CLIENTS = (КОРЕНЬ / "server" / "clients.py").read_text(encoding="utf-8")
RUNNER = (КОРЕНЬ / "server" / "runner.py").read_text(encoding="utf-8")


def test_личные_списки_перенесены_на_сервер():
    """localStorage → PG: чтение на старте, запись fire-and-forget, миграция один раз."""
    assert "async function loadPrefs13()" in WIRE, "нет чтения серверных списков"
    assert "function prefApply13()" in WIRE, "нет применения серверных значений в память"
    assert "function prefSave13(" in WIRE, "нет записи на сервер при изменении"
    # все прежние точки записи migrate на prefSave13: прямой lsSave13 по ключам — забытая миграция
    assert 'lsSave13("abop113.' not in WIRE, "личный список пишется только в localStorage"
    # чтение ПЕРВЫМ делом initLive: ниже он читает filter/urls и кормит projectNames
    assert WIRE.index("await loadPrefs13();") < WIRE.index('ls13("abop113.urls"'), \
        "серверные списки должны лечь в localStorage ДО чтения filter/urls"
    # сайдкар: GET/PUT проксируют ручки ABOP, отказ — не ошибка
    assert '@router.get("/prefs")' in CABINET and '@router.put("/prefs")' in CABINET
    assert '"prefs": {}, "error"' in CABINET, "старый ABOP без ручки — пусто, не падение"
    # сервер: whitelist ключей, объём, roundtrip
    assert '"/api/me/prefs"' in IDENTITY.replace("@router.get(", "").replace("@router.put(", "")
    assert "me_prefs" in (КОРЕНЬ / "server" / "prefs_store.py").read_text(encoding="utf-8")


def test_квота_видна_в_кабинете():
    """Личные лимиты из llm_limits приезжают в рейл расходов; нет — честная строка."""
    assert "loadQuota13" in WIRE and '"/api/modules/cabinet/quota"' in WIRE
    assert 'liveQuota13["лимиты"]' in WIRE, "ряды лимитов не рисуются"
    assert "квоту назначает администратор" in WIRE, "честная строка без лимитов потерялась"
    assert '@router.get("/quota")' in CABINET
    assert '"/api/me/quota"' in IDENTITY
    assert '"назначено": False' in CABINET, "отказ ручки — не назначено, не ошибка"


def test_как_обработаны_данные_прогона():
    """Экран privacy прогона: счёт замен из run_metrics, модели, политика без лжи."""
    for маркер in ("liveRunPrivacy13", 'entry("privacy13:" + id', 'a === "privacy13"'):
        assert маркер in WIRE, "живой экран обработки данных потерял: " + маркер
    # сервер считает и отдаёт: клиенты — счёт/карта, раннер — копит в run_metrics
    assert "_обезличить_сообщения" in CLIENTS and "_восстановитель_потока" in CLIENTS
    assert 'base["run_metrics"]["замены"]' in RUNNER
    assert '"замены": _зам' in RUNNER, "шаг прогона не отдаёт счёт замен"
    # карточка прогона честна и в обе стороны: замены были / не были
    assert "Прямые идентификаторы наружу не передавались" in WIRE


def test_карта_соответствий_нигде_не_сохраняется():
    """Контракт redaction: карта — только внутри вызова. В ответы/сторы уходят ЧИСЛА
    (сколько, по_видам, внешние_модели), а не «плейсхолдер → оригинал»."""
    # наружу из chat()/chat_stream уходит счёт, не карта
    assert '"замены": _замены' in CLIENTS or '"замены": _зам' in CLIENTS
    возвраты = [б for б in CLIENTS.split("return {")][1:]
    assert all('"карта' not in б.split("}")[0] for б in возвраты), "карта утекла в ответ"
    # раннер копит в run_metrics только числа и списки моделей
    блок = RUNNER.split('base["run_metrics"]["замены"]')[1][:400]
    assert "сколько" in блок and "по_видам" in блок and "внешние_модели" in блок
    assert "карта" not in блок

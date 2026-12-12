# -*- coding: utf-8 -*-
"""§5.14 фаза 4: CANON — ключ НСИ, ревизии нормы, дифф редакций, дрейф семейного слоя.

Обещания, которые сторожатся:
1. **Норма — адресуется ключом.** Заголовок документа с ключом НСИ делает документ
   нормой канона при синке; без ключа канон документ не трогает.
2. **Ревизии честные.** Новая версия источника — новая ревизия; дифф соседних ревизий
   показывает, что именно изменилось в норме.
3. **Дрейф видим.** Семейная правка, под которой общий слой ушёл вперёд, помечается
   расхождением — какие коды до отдела больше не доедут.
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

import pytest  # noqa: E402

sys.path.insert(0, str(ROOT / "cli"))

from server import canon_store, rules_store  # noqa: E402
from server.routes import canon as canon_routes, knowledge as knowledge_routes  # noqa: E402
from server.routes import rules as routes  # noqa: E402

МГР = {"name": "методолог", "level": "manager", "department": "audit"}
ЮЗЕР = {"name": "юзер", "level": "analyst", "department": "audit"}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def чисто():
    canon_store._MEM.clear()
    canon_store._MEM_REV.clear()
    rules_store._MEM.clear()
    rules_store.ЭФФЕКТИВНЫЕ.обновить({})
    yield
    canon_store._MEM.clear()
    canon_store._MEM_REV.clear()
    rules_store._MEM.clear()
    rules_store.ЭФФЕКТИВНЫЕ.обновить({})


def test_ключ_из_заголовка():
    assert canon_store.ключ_из_заголовка("[1][01][001] Проверка ИНН") == "[1][01][001]"
    assert canon_store.ключ_из_заголовка("  [2][10][77] дубль ИНН") == "[2][10][77]"
    assert canon_store.ключ_из_заголовка("Проверка ИНН без ключа") == ""
    assert canon_store.ключ_из_заголовка("") == ""


def test_документ_без_ключа_не_норма():
    assert run(canon_store.upsert_из_синка("d1", "Обычный регламент", "v1", "текст")) is None
    assert run(canon_store.все()) == [], "канон не должен трогать документы без ключа НСИ"


def test_ревизии_и_дифф():
    run(canon_store.upsert_из_синка("d1", "[1][01][001] Проверка ИНН", "v1", "ИНН обязателен"))
    # та же версия — ревизия не плодится
    run(canon_store.upsert_из_синка("d1", "[1][01][001] Проверка ИНН", "v1", "ИНН обязателен"))
    assert len(run(canon_store.ревизии("[1][01][001]"))) == 1
    assert run(canon_store.дифф("[1][01][001]")) == "", "одна ревизия — диффа нет"
    # новая версия — новая ревизия и дифф
    run(canon_store.upsert_из_синка("d1", "[1][01][001] Проверка ИНН", "v2",
                                    "ИНН обязателен\nи не дублируется"))
    дифф = run(canon_store.дифф("[1][01][001]"))
    assert "+и не дублируется" in дифф and "ИНН обязателен" in дифф
    assert len(run(canon_store.ревизии("[1][01][001]"))) == 2
    н = run(canon_store.get("[1][01][001]"))
    assert н["version"] == "v2" and н["doc_id"] == "d1"


def test_ручки_канона():
    run(canon_store.upsert_из_синка("d1", "[1][01][001] Проверка ИНН", "v1", "текст v1"))
    run(canon_store.upsert_из_синка("d1", "[1][01][001] Проверка ИНН", "v2", "текст v1\nтекст v2"))
    lst = run(canon_routes.canon_list(МГР))
    assert lst["нормы"][0]["ключ"] == "[1][01][001]" and lst["нормы"][0]["ревизий"] == 2
    н = run(canon_routes.canon_get("[1][01][001]", МГР))
    assert "текст v2" in н["текст"] and "+текст v2" in н["дифф"]
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as ex:
        run(canon_routes.canon_get("[9][99][999]", МГР))
    assert ex.value.status_code == 404, "правило, ссылающееся мимо реестра, видно честной ошибкой"
    with pytest.raises(HTTPException) as ex:
        run(canon_routes.canon_list(ЮЗЕР))
    assert ex.value.status_code == 403, "канон — чтение методологом, не просто залогиненным"


def test_синк_кормит_канон(monkeypatch):
    """Синк Outline заливает нормы: документы с ключом НСИ в заголовке попадают в канон."""
    доки = [{"id": "d1", "title": "[1][01][001] Проверка ИНН", "updatedAt": "v1"},
            {"id": "d2", "title": "Добро пожаловать", "updatedAt": "v1"}]

    def _ret(x):
        async def _v():
            return x
        return _v()

    monkeypatch.setattr(knowledge_routes.outline_client, "документы", lambda: _ret(доки))
    monkeypatch.setattr(
        knowledge_routes.outline_client, "экспорт",
        lambda did: _ret("ИНН обязателен" if did == "d1" else "welcome"))
    monkeypatch.setattr(knowledge_routes.slava, "ingest", lambda *a, **k: _ret(None))
    итог = run(knowledge_routes._синк_outline("outline", МГР))
    assert итог["норм"] == 1, "только документ с ключом НСИ становится нормой"
    assert run(canon_store.get("[1][01][001]"))["текст"] == "ИНН обязателен"


# дрейф семейного слоя — по правилам (rules_store), данные уже в правках
def test_дрейф_семейного_слоя():
    АДМ = {"name": "админ", "level": "admin", "department": "*"}
    from server import families_store
    from server.routes import families as fam_routes
    families_store._MEM.clear()
    run(fam_routes.family_save({"id": "audit", "title": "Аудит"}, АДМ, None))
    набор = run(routes.rule_get("audit1c-nsi", "", АДМ))["набор"]
    сем = {k: v for k, v in набор.items()}
    run(routes.rule_save("audit1c-nsi", {"набор": сем, "family": "audit"}, МГР))
    r = run(routes.rule_get("audit1c-nsi", "audit", МГР))
    assert r["дрейф"]["устарела"] is False, "сразу после отделения дрейфа нет"
    # общий слой ушёл вперёд: новое правило поверх пакета
    общ = {k: v for k, v in набор.items()}
    общ["правила"] = list(общ["правила"]) + [dict(общ["правила"][0], код="N9")]
    run(routes.rule_save("audit1c-nsi", {"набор": общ, "family": ""}, АДМ))
    r = run(routes.rule_get("audit1c-nsi", "audit", МГР))
    assert r["дрейф"]["устарела"] is True, "общая правка новее семейной — дрейф"
    assert "N9" in r["дрейф"]["расхождение"], "новые коды общего слоя до отдела не доедут"
    lst = {н["id"]: н for н in run(routes.rules_list("audit", МГР))["наборы"]}
    assert lst["audit1c-nsi"]["дрейф"]["устарела"] is True


def test_норма_живёт_в_правиле():
    """Поле «норма» у правила — данные: проходит сохранение и вертается карточке."""
    АДМ = {"name": "админ", "level": "admin", "department": "*"}
    from server import families_store
    from server.routes import families as fam_routes
    families_store._MEM.clear()
    run(fam_routes.family_save({"id": "audit", "title": "Аудит"}, АДМ, None))
    набор = run(routes.rule_get("audit1c-nsi", "", АДМ))["набор"]
    набор["правила"][0]["норма"] = "[1][01][001]"
    run(routes.rule_save("audit1c-nsi", {"набор": набор, "family": ""}, АДМ))
    снова = run(routes.rule_get("audit1c-nsi", "", АДМ))["набор"]
    assert снова["правила"][0]["норма"] == "[1][01][001]"

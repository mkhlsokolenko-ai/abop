# -*- coding: utf-8 -*-
"""§5.14 фаза 3: семейный разрез правил — каскад «пакет ← общая правка ← правка семьи».

Три обещания, которые здесь сторожатся.

1. **Прогон семьи считает СВОЙ каскад.** Семейная правка видна только внутри `с_семьёй`
   (воркер прогона ставит её по agent.family): чужие отделы и общий контур её не видят.
2. **Разрез — это права.** Свой отдел правит manager'ом, чужой — только admin, и читать
   чужой разрез тоже нельзя: семейный черновик — дело отдела, пока не влит в общий слой.
3. **Новая семья сразу рабочая.** Автоподъём MCP-шлюза при создании (слово владельца):
   отделу не нужно знать про витрину шлюзов, чтобы агенты семьи ходили наружу через
   свой `/mcp/<gid>`. Дедуп по department — пересоздание семьи ничего не плодит.
"""
from __future__ import annotations

import asyncio
import copy
import json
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

# routes/families импортирует `cli.ape`, а ядро живёт с плоским `import checks` —
# web_api добавляет cli в path при импорте; прямому импорту роутера нужен тот же путь.
sys.path.insert(0, str(ROOT / "cli"))

from server import admin_store, families_store, rules_store  # noqa: E402
from server.routes import families as fam_routes, rules as routes  # noqa: E402
# ИМЕННО `cli.ape`: сервер держит ядро этим именем (см. test_rules_api) — второй экземпляр
# модуля получил бы пустой Data Plane и свой rule store.
from cli import ape  # noqa: E402

ДАННЫЕ = json.loads((ROOT / "tests" / "fixtures" / "audit1c_dump.json").read_text(encoding="utf-8"))

АДМ = {"name": "админ", "level": "admin", "department": "*"}
МГР = {"name": "методолог", "level": "manager", "department": "audit"}   # свой отдел
ЧУЖ = {"name": "чужой", "level": "manager", "department": "finance"}    # чужой разрез


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def чисто(monkeypatch):
    """Каждый тест: правок нет, семей нет, шлюзов нет, MCP выключен (включает шлюз-тест)."""
    rules_store._MEM.clear()
    rules_store.ЭФФЕКТИВНЫЕ.обновить({})
    ape.set_rule_store(rules_store.ЭФФЕКТИВНЫЕ)
    families_store._MEM.clear()
    admin_store._MEM.clear()
    monkeypatch.setattr(os, "environ", os.environ.copy())
    yield
    rules_store._MEM.clear()
    rules_store.ЭФФЕКТИВНЫЕ.обновить({})
    families_store._MEM.clear()
    admin_store._MEM.clear()


@pytest.fixture
def стенд():
    """Выгрузка 1С вместо живого Data Plane — лекало test_rules_api: прогон считает по фикстуре."""
    было, было_поток = ape.data_query, ape.поток_записей

    def _выборка(entity, *a, **k):
        предел = k.get("limit") or (a[0] if a else None) or 100000
        return ДАННЫЕ.get(entity, [])[:предел]

    ape.data_query = _выборка
    ape.поток_записей = lambda entity: (lambda: iter(ДАННЫЕ.get(entity, [])))
    yield
    ape.data_query = было
    ape.поток_записей = было_поток


def _создать_семью(fid="audit", title="Аудит", u=АДМ):
    return run(fam_routes.family_save({"id": fid, "title": title}, u, None))


def _набор(rid="audit1c-nsi"):
    return copy.deepcopy(run(routes.rule_get(rid, "", АДМ))["набор"])


def _правка(rid, набор, u=АДМ, family=""):
    return run(routes.rule_save(rid, {"набор": набор, "family": family}, u))


C9 = {"код": "C9", "предикат": "поле_обязательно", "параметры": {"поля": ["ИНН"]},
      "причина": "у контрагента не заполнен ИНН", "серьёзность": "средняя", "чинится": "человеком"}


def test_каскад_пакет_общий_семья():
    """Семейная правка живёт поверх общей и видна только в своём разрезе."""
    _создать_семью()
    общ = _набор()                                   # пакет: 3 правила
    общ["правила"].append(C9)
    _правка("audit1c-nsi", общ, family="")           # общий слой: +C9
    сем = copy.deepcopy(общ)
    сем["правила"] = [п for п in сем["правила"] if п["код"] not in ("C9", "N1")]
    _правка("audit1c-nsi", сем, u=МГР, family="audit")   # семейный слой: сняли C9

    в_семье = {н["id"]: н for н in run(routes.rules_list("audit", МГР))["наборы"]}
    в_общем = {н["id"]: н for н in run(routes.rules_list("", АДМ))["наборы"]}
    assert "C9" not in в_семье["audit1c-nsi"]["коды"], "в разрезе семьи обязан действовать семейный слой"
    assert в_семье["audit1c-nsi"]["семейная_правка"] is True
    assert в_семье["audit1c-nsi"]["правка"] is True, "действующий слой разреза — семейная правка"
    assert "C9" in в_общем["audit1c-nsi"]["коды"], "общий контур видит общий слой, не семейный"
    assert в_общем["audit1c-nsi"]["семейная_правка"] is False, (
        "семейные правки не должны протекать в общий список")
    assert run(routes.rules_list("audit", МГР))["семьи"], "селект разреза кормится списком семей"


def test_прогон_семьи_считает_свой_каскад(стенд):
    """Ядро берёт набор через ЭФФЕКТИВНЫЕ: срез по contextvar, который ставит воркер прогона."""
    _создать_семью()
    было = len(ape.прогнать_проверки("audit1c-nsi"))
    общ = _набор()
    общ["правила"].append(C9)
    _правка("audit1c-nsi", общ, family="")
    сем = copy.deepcopy(общ)
    сем["правила"] = [п for п in сем["правила"] if п["код"] != "C9"]
    _правка("audit1c-nsi", сем, u=МГР, family="audit")

    с_семьёй = ape.прогнать_проверки("audit1c-nsi")
    with rules_store.с_семьёй("audit"):
        семейный = ape.прогнать_проверки("audit1c-nsi")
        все = rules_store.ЭФФЕКТИВНЫЕ.все()
    assert any(н["код"] == "C9" for н in с_семьёй), "общий контур обязан видеть C9"
    assert not any(н["код"] == "C9" for н in семейный), "прогон семьи не видит снятое семейным слоем"
    assert "C9" not in [п["код"] for п in все["audit1c-nsi"]["правила"]], (
        "ЭФФЕКТИВНЫЕ.все() внутри с_семьёй обязан сворачивать каскад: семейный слой поверх общего")
    assert len(семейный) >= было, "семейный прогон не теряет поставочные правила"


def test_права_разреза():
    """Свой отдел — manager, чужой — admin: и на запись, и на чтение."""
    _создать_семью()
    from fastapi import HTTPException
    набор = _набор()
    набор["правила"].append(C9)
    with pytest.raises(HTTPException) as ex:
        run(routes.rules_list("audit", ЧУЖ))
    assert ex.value.status_code == 403, "чужой семейный разрез нельзя даже читать"
    with pytest.raises(HTTPException) as ex:
        run(routes.rule_save("audit1c-nsi", {"набор": набор, "family": "audit"}, ЧУЖ))
    assert ex.value.status_code == 403
    with pytest.raises(HTTPException) as ex:
        run(routes.rule_get("audit1c-nsi", "audit", ЧУЖ))
    assert ex.value.status_code == 403
    assert run(routes.rule_save("audit1c-nsi", {"набор": набор, "family": "audit"}, МГР))["семейная_правка"] is True
    # '*' — не семья, а «общий контур»: разрез честно становится общим для любого уровня
    assert run(routes.rules_list("*", ЧУЖ))["семья"] == ""


def test_revert_семейной_возвращает_к_общему():
    """Семейная правка снимается к ОБЩЕМУ слою, не к пакету — слой под ней остаётся."""
    _создать_семью()
    общ = _набор()
    общ["правила"].append(C9)
    _правка("audit1c-nsi", общ, family="")
    сем = copy.deepcopy(общ)
    сем["правила"] = [п for п in сем["правила"] if п["код"] != "C9"]
    _правка("audit1c-nsi", сем, u=МГР, family="audit")

    r = run(routes.rule_revert("audit1c-nsi", {"family": "audit"}, u=МГР))
    assert r["снято"] is True
    assert "C9" in r["коды"] and r["семейная_правка"] is False, "после снятия действует общий слой"
    assert r["правка"] is True, "общая правка осталась — revert семьи не трогает её"
    # семью покинули, общий слой снимается к пакету — как раньше
    r2 = run(routes.rule_revert("audit1c-nsi", {"family": "", "причина": "тест-реверт"}, u=АДМ))
    assert r2["снято"] is True and "C9" not in r2["коды"]


def test_delete_семейной_поверх_слоя_отклоняется():
    """Семейную правку поверх слоя снимают revert'ом: delete обещал бы «удалить набор»,
    а под ним жив общий — кнопка не должна обещать невозможного."""
    _создать_семью()
    набор = _набор()
    _правка("audit1c-nsi", набор, family="audit")     # под семейной правкой — ПАКЕТ
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as ex:
        run(routes.rule_delete("audit1c-nsi", "audit", МГР))
    assert ex.value.status_code == 422 and "revert" in ex.value.detail
    # набор, заведённый в семейном разрезе БЕЗ слоя под ним, удаляется честно
    новый = {"id": "сем-проба", "название": "проба", "предмет": "doc1c",
             "правила": [dict(C9, код="S1")]}
    _правка("сем-проба", новый, u=МГР, family="audit")
    assert run(routes.rule_delete("сем-проба", "audit", МГР))["удалён"] is True


def test_воркер_прогона_ставит_семью_агента():
    """execute_agent_run — единая точка входа прогона: срез правил обязан ставиться там,
    по agent.family, а не «иногда в web_api, иногда в триггерах»."""
    слой = (ROOT / "server" / "run_exec.py").read_text(encoding="utf-8")
    блок = слой[слой.index("async def execute_agent_run"):][:1200]
    assert "с_семьёй" in блок, "прогон обязан исполняться в семейном разрезе правил"
    assert "agent.get" in блок and "family" in блок, "разрез берётся по agent.family"


def test_новая_семья_сразу_получает_шлюз(monkeypatch):
    """Слово владельца: семья рождается с рабочим `/mcp/<gid>` — без визита в витрину шлюзов."""
    monkeypatch.setenv("ABOP_MCP", "1")
    карта = _создать_семью("audit", "Аудит")
    шлюз = карта.get("шлюз")
    assert шлюз, "при создании семьи шлюз обязан подняться (MCP включён)"
    gw = шлюз["gateway"]
    assert gw["department"] == "audit" and gw["auto"] == "family"
    assert gw["name"].startswith("Шлюз"), gw["name"]
    assert шлюз["mounted"] is False, "монтирование требует живое приложение — тут его нет"
    # повторное сохранение СУЩЕСТВУЮЩЕЙ семьи шлюз не поднимает и не дублирует
    снова = _создать_семью("audit", "Аудит")
    assert "шлюз" not in снова
    # дедуп по department: ручное пересоздание после удаления семьи не плодит вторую запись
    всё = list((run(admin_store.all())).get("mcpGateways") or [])
    assert len([ш for ш in всё if ш.get("department") == "audit"]) == 1
    from server.routes import mcp_gateways as gw_routes
    assert run(gw_routes.создать_для_семьи(None, "audit", "Аудит", "админ")) is None


def test_mcp_выключен_шлюза_нет():
    """MCP погашен — семья создаётся, поле «шлюз» честно отсутствует, ничего не падает."""
    os.environ.pop("ABOP_MCP", None)
    карта = _создать_семью("risk", "Риски")
    assert "шлюз" not in карта and карта["id"] == "risk"


def test_семейная_правка_требует_реальной_семьи():
    """Семейный разрез валидируется по реестру: fam:* или опечатка не должны плодить записи,
    которые потом никто не увидит (урок фазы 2: fam:* у админа)."""
    from fastapi import HTTPException
    набор = _набор()
    with pytest.raises(HTTPException) as ex:
        run(routes.rule_save("audit1c-nsi", {"набор": набор, "family": "no-such"}, МГР))
    assert ex.value.status_code == 422
    r = run(routes.rule_save("audit1c-nsi", {"набор": набор, "family": "*"}, МГР))
    assert r["семья"] == "", " '*' — это общий контур, а не семья: сохраняем в общий слой"


def test_двухуровневый_показ_списка():
    """Разрез видит ОБА слоя: базу каскада (что подложится под отдел) и свой семейный;
    общий контур — счётчик, где семьи отпочковались (слово владельца «показывать два уровня»)."""
    _создать_семью()
    общ = _набор()
    общ["правила"].append(C9)
    _правка("audit1c-nsi", общ, family="")
    сем = copy.deepcopy(общ)
    сем["правила"] = [п for п in сем["правила"] if п["код"] != "C9"]
    _правка("audit1c-nsi", сем, u=МГР, family="audit")

    fam = {н["id"]: н for н in run(routes.rules_list("audit", МГР))["наборы"]}
    н = fam["audit1c-nsi"]
    assert "C9" in [п["код"] for п in н["база"]["правила"]], (
        "база — общий слой целиком: отдел видит и снятое семьёй (что вернётся при revert)")
    assert н["база"]["правка"] is True and н["база"]["версия"] == 1
    assert "C9" not in н["коды"], "действующий слой разреза — семейная правка"
    гл = run(routes.rules_list("", АДМ))
    общий_н = {н["id"]: н for н in гл["наборы"]}["audit1c-nsi"]
    assert "база" not in общий_н, "общему контуру база не нужна — он и есть база"
    assert set(гл["семейные_слои"]["audit1c-nsi"]) == {"audit"}
    assert общий_н["семейные_слои"] == ["audit"], "счётчик отпочковавшихся семей у набора"
    assert run(routes.rule_get("audit1c-nsi", "", АДМ))["семейные_слои"] == ["audit"]


def test_миграция_идемпотентна_повторным_стартом():
    """Прод 11.12 (второй деплой фазы 3): tenantry-миграция по второму кругу возвращала
    tenant_pkey, который fam-блок дропнул при первом, — рестарт падал «multiple primary
    keys». Миграция обязана сходиться к ОДНОМУ ключу и не добавлять старое имя никогда:
    каждый рестарт контейнера исполняет SCHEMA заново."""
    sql = rules_store.SCHEMA
    assert "ADD CONSTRAINT check_rules_tenant_pkey" not in sql, (
        "tenantry-миграция вернулась в SCHEMA check_rules — повторный старт добавит её "
        "поверх fam_pkey и уронит прод")
    # fam-блок сам поднимает tenant/family_id и сносит ОБА старых ключа (встроенный и tenant)
    assert "ADD COLUMN IF NOT EXISTS tenant" in sql
    assert "ADD COLUMN IF NOT EXISTS family_id" in sql
    assert "DROP CONSTRAINT IF EXISTS check_rules_tenant_pkey" in sql
    assert "DROP CONSTRAINT IF EXISTS check_rules_pkey" in sql
    assert sql.count("PRIMARY KEY (tenant, family_id, id)") == 1


def test_конверт_правил_подписан_версией_и_автором(стенд):
    """Прогон фиксирует конверт правил (идея №1 доказуемости): какой набор, чья правка,
    какой версии. Без этого «правил применено 12» не отвечает, ЧЬИ это 12, и вчерашний
    вердикт неотличим от посчитанного другой версией (П5: объяснение по действовавшим
    версиям, а не по памяти методолога)."""
    набор = _набор("audit1c-nsi")
    набор["правила"] = [C9]
    _правка("audit1c-nsi", набор, u=МГР)
    rules_store.ЭФФЕКТИВНЫЕ.обновить(run(rules_store.all()))
    конверт = ape.конверт_правил()
    нси = next(н for н in конверт if н["id"] == "audit1c-nsi")
    assert нси["источник"] == "правка методолога" and нси["версия"] == 1
    assert нси["кем"] == "методолог" and нси["правил"] == 1
    пакетные = [н for н in конверт if н["источник"] == "пакет вертикали"]
    assert пакетные, "поставочные наборы тоже входят в конверт"
    assert all(н["версия"] == "" for н in пакетные), \
        "пакет версией не обладает — пустота, а не выдуманное число"
    # контроль сверки несёт ТОТ ЖЕ конверт: отчёт и вердикт не могут разойтись с тем, чем считали
    сверка = ape.audit1c_сверка(на_дату="2026-11-30")
    assert сверка["контроль"]["наборы"] == конверт
    assert сверка["контроль"]["правил_применено"] == sum(н["правил"] for н in конверт)

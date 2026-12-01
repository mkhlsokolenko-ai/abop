# -*- coding: utf-8 -*-
"""Точечная правка принадлежности агента: чинит «забытую» семью БЕЗ смены версии.

Репетиция демо 01.12: агент v99 без семьи был невидим расчётчику (ABAC прятал прогоны и
находки), а пересохранить его нельзя — save() делает INSERT по PK, новая версия меняла бы id,
на который уже ссылаются существующие прогоны."""
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ.setdefault("ABOP_RUN_WORKERS", "0")
os.environ["ABOP_DEV_AUTH"] = "1"


def test_set_family_лечит_существующего_агента_без_новой_версии():
    from server import agent_store
    a = asyncio.run(agent_store.save(name="Аудитор 1С · демо", audit_id="demo-fix", version=99,
                                     graph={"nodes": [], "edges": []}, autonomy_max="A1",
                                     family="", role=""))
    b = asyncio.run(agent_store.set_family(a["id"], "finance", role="auditor-1c"))
    assert b and b["family"] == "finance" and b["role"] == "auditor-1c"
    c = asyncio.run(agent_store.get(a["id"]))
    assert c["family"] == "finance" and c["id"] == a["id"] and c["version"] == 99, "версия и id не меняются"


def test_set_family_роль_не_трогается_без_явного_аргумента():
    from server import agent_store
    a = asyncio.run(agent_store.save(name="Сверщик", audit_id="demo-fix2", version=1,
                                     graph={"nodes": [], "edges": []}, autonomy_max="A1",
                                     family="", role="svershik"))
    b = asyncio.run(agent_store.set_family(a["id"], "finance"))
    assert b["family"] == "finance" and b["role"] == "svershik"

# -*- coding: utf-8 -*-
"""P2-6: skill:// + git-маркетплейс вертикалей.

Вертикаль ставится одной командой из git-источника, публикация — только через
ревью: внешний пакет кладётся в каталог со статусом pending, установка в
систему отказывает до явного одобрения. Транспорт честный: локальный git-репо
(file://) — тот же git clone, что и в бою, без моков транспорта.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN", "DATABASE_URL", "ABOP_PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server import admin_store, skill_market, web_api  # noqa: E402
from server.routes import verticals as _vert  # noqa: E402


МАНИФЕСТ = {
    "id": "test-market", "название": "Тестовый пакет рынка", "версия": "0.1.0",
    "область": "finance", "описание": "пакет для теста skill://", "автор": "вендор",
    "требует": {"сущности": [], "адаптеры": [], "навыки": []},
    "содержит": {"контракт": "contract.json", "агент": "agent_body.json",
                 "правила": ["test-market-base"], "рецепты": ["test-market_docs"]},
    "метрика": {"как": "тест", "почему": "тест"},
}


def _git(арг: list[str], cwd: pathlib.Path) -> None:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    r = subprocess.run(["git", *арг], cwd=str(cwd), capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr


@pytest.fixture()
def рынок(tmp_path, monkeypatch):
    # склад — во временную папку, чтобы тест не трогал ~/.ape машины
    склад = tmp_path / "ape-verticals"
    # каталог вертикалей и склад — во временных папках: тест не пишет в репо и в ~/.ape
    каталог = tmp_path / "verticals"
    каталог.mkdir()
    monkeypatch.setattr(_vert, "КАТАЛОГ", каталог)
    monkeypatch.setattr(skill_market, "СКЛАД", склад)

    # git-репо источника с пакетом
    репо = tmp_path / "src-repo"
    (репо / "verticals" / "test-market").mkdir(parents=True)
    пакет = репо / "verticals" / "test-market"
    (пакет / "vertical.json").write_text(
        json.dumps(МАНИФЕСТ, ensure_ascii=False), encoding="utf-8")
    (пакет / "contract.json").write_text("{}", encoding="utf-8")
    (пакет / "agent_body.json").write_text("{}", encoding="utf-8")
    (пакет / "rules").mkdir()
    (пакет / "rules" / "test-market-base.json").write_text(
        json.dumps({"id": "test-market-base", "предмет": "doc1c", "правила": []},
                   ensure_ascii=False), encoding="utf-8")
    (пакет / "recipes").mkdir()
    (пакет / "recipes" / "test-market_docs.json").write_text(
        json.dumps({"recipe": "test-market_docs"}, ensure_ascii=False), encoding="utf-8")
    _git(["init", "-q", "-b", "main"], репо)
    _git(["add", "."], репо)
    _git(["commit", "-q", "-m", "пакет"], репо)

    admin_store._MEM.clear()
    admin_store._MEM[skill_market.КЛЮЧ_ИСТОЧНИКОВ] = {"value": {"acme": репо.as_uri()},
                                                      "editor": "test"}
    yield {"склад": склад, "каталог": каталог, "репо": репо}
    admin_store._MEM.clear()


def test_адрес_разбирается_и_мусор_отвергается():
    ч = skill_market.разобрать("skill://acme/audit1c@1.2.0")
    assert ч == {"вендор": "acme", "имя": "audit1c", "версия": "1.2.0"}
    ч2 = skill_market.разобрать("skill://acme/audit1c")
    assert ч2["версия"] == ""
    for мусор in ("", "audit1c", "skill:/acme/x", "skill://ACME/x", "skill://a/x y", "http://x"):
        with pytest.raises(ValueError):
            skill_market.разобрать(мусор)


def test_установка_кладёт_на_ревью_и_install_отказывает(рынок):
    итог = __import__("asyncio").run(
        skill_market.установить("skill://acme/test-market", кем="ops"))
    assert итог["статус"] == "pending" and итог["id"] == "test-market"
    assert итог["commit"], "источник фиксируется коммитом"
    # пакет в каталоге рантайма И в складе (том): деплой не снимает
    assert (_vert.КАТАЛОГ / "test-market" / "vertical.json").is_file()
    assert (рынок["склад"] / "test-market" / ".review.json").is_file()
    # ревью-данные
    р = skill_market.ревью("test-market")
    assert р["статус"] == "pending" and р["источник"] == "skill://acme/test-market"
    # вендорский пакет сборки — ревью не требуется
    assert skill_market.ревью("audit1c") is None


def test_install_отказывает_до_одобрения_и_работает_после(рынок):
    client = TestClient(web_api.app)
    __import__("asyncio").run(skill_market.установить("skill://acme/test-market"))
    r = client.post("/api/verticals/test-market/install")
    assert r.status_code == 422 and "ревью" in r.text, r.text
    # одобрение — manager-ручка; отметка переживает (в складе тоже)
    r2 = client.post("/api/verticals/test-market/approve")
    assert r2.status_code == 200 and r2.json()["ревью"]["статус"] == "approved", r2.text
    assert json.loads((рынок["склад"] / "test-market" / ".review.json").read_text(
        encoding="utf-8"))["статус"] == "approved"
    # после одобрения гейт снят (пакет дойдёт до сверки требований системы)
    r3 = client.post("/api/verticals/test-market/install")
    assert r3.status_code != 422 or "ревью" not in r3.text, r3.text


def test_подсев_из_склада_возвращает_пакет_после_деплоя(рынок):
    __import__("asyncio").run(skill_market.установить("skill://acme/test-market"))
    # «пересоздали контейнер»: каталог чист, склад (том) жив
    import shutil
    shutil.rmtree(_vert.КАТАЛОГ / "test-market")
    assert not (_vert.КАТАЛОГ / "test-market").exists()
    __import__("asyncio").run(skill_market.init())
    assert (_vert.КАТАЛОГ / "test-market" / "vertical.json").is_file()
    # статус ревью не потерялся
    assert skill_market.ревью("test-market")["статус"] == "pending"


def test_источник_и_подмена_вендорского(рынок):
    # незарегистрированный вендор
    with pytest.raises(ValueError):
        __import__("asyncio").run(skill_market.установить("skill://ghost/x"))
    # подмена вендорского пакета из сборки отвергается
    (_vert.КАТАЛОГ / "audit1c").mkdir()
    (_vert.КАТАЛОГ / "audit1c" / "vertical.json").write_text(
        json.dumps({"id": "audit1c"}, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="сборке"):
        __import__("asyncio").run(skill_market.установить("skill://acme/audit1c"))


def test_ручки_источников(рынок):
    client = TestClient(web_api.app)
    r = client.get("/api/market/sources")
    assert r.status_code == 200 and r.json()["источники"]["acme"].startswith("file://"), r.text
    r2 = client.post("/api/market/sources", json={"вендор": "bad vendor", "url": "https://x.git"})
    assert r2.status_code == 422
    r3 = client.post("/api/market/sources", json={"вендор": "newco", "url": "https://x.git"})
    assert r3.status_code == 200 and "newco" in r3.json()["источники"], r3.text
    r4 = client.delete("/api/market/sources/newco")
    assert r4.status_code == 200 and "newco" not in r4.json()["источники"]
    r5 = client.delete("/api/market/sources/nope")
    assert r5.status_code == 404

"""Сторожа веб-версии десктопа (routes/desktop_compat.py).

Веб-версия держит контракт UI сайдкара (маппинг `/api/modules/*` → живые `/api/*`).
Разъехаться тут — единственный реальный риск фичи, поэтому тесты сверяют жёстко:

1. каждая строка таблицы ведёт на РЕАЛЬНЫЙ маршрут приложения (пути с параметрами
   сравниваются по структуре сегментов — `{tid}` и `{thread_id}` это один шаблон);
2. манифесты рейла — копии MANIFEST сайдкара, разделы не расползаются с приложением;
3. ручки мимо таблицы — честный 501, а не пустышка/тихий 404;
4. гейт входа: без токена `authed:false` (экран входа), с dev-токеном — личность;
5. форвард работает сквозь приложение (треды чата создаются и читаются через
   контракт UI, авторизация — тем же Bearer).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

os.environ["ABOP_DEV_AUTH"] = "1"   # без Keycloak API закрыт (fail-closed); тесты — dev-admin явно

from server.routes import desktop_compat  # noqa: E402
from server.web_api import app  # noqa: E402

КОРЕНЬ = Path(__file__).resolve().parents[1]


def _нормализовать(путь: str) -> str:
    """`/a/{tid}` и `/a/{thread_id}` — один маршрут: параметр = плейсхолдер."""
    сегменты = [("{}" if s.startswith("{") and s.endswith("}") else s)
                for s in путь.split("/") if s != ""]
    return "/".join(сегменты)


def _маршруты_приложения() -> set[tuple[str, str]]:
    """(метод, нормализованный путь) всех живых маршрутов — как их видит роутер.

    Свежий FastAPI (≥ 0.162 — так ставят CI и сборка образа) держит включённый роутер ОДНОЙ
    записью `_IncludedRouter` — исходный роутер и контекст включения, без развёрнутых ручек в
    `app.routes`; наивный обход решает, что ручек нет (CI 19.12: все 15 строк «без маршрута»).
    Разворачиваем рекурсивно, как `test_routes_inventory.py::_текущие`."""
    итог: set[tuple[str, str]] = set()

    def обойти(маршруты, префикс: str = "") -> None:
        for марш in маршруты:
            исходный = getattr(марш, "original_router", None)      # _IncludedRouter прячет ручки тут
            вложенные = (getattr(исходный, "routes", None)
                         or getattr(getattr(марш, "router", None), "routes", None))
            if вложенные:
                контекст = getattr(марш, "include_context", None)
                обойти(вложенные, префикс + str(getattr(контекст, "prefix", "") or ""))
                continue
            путь = префикс + str(getattr(марш, "path", "") or "")
            if not путь:
                continue
            for м in (getattr(марш, "methods", None) or set()):
                if м not in ("HEAD", "OPTIONS"):
                    итог.add((м, _нормализовать(путь)))

    обойти(app.routes)
    return итог


def test_таблица_ведёт_на_живые_маршруты():
    """Каждая строка `_КАРТА` — существующий маршрут: маппинг не разъехался молча."""
    маршруты = _маршруты_приложения()
    для_проверки = [(м, _нормализовать(п)) for м, _, п in desktop_compat._КАРТА]
    потерялись = [f"{м} {п}" for м, п in для_проверки if (м, п) not in маршруты]
    assert not потерялись, f"строки таблицы без живого маршрута: {потерялись}"


def test_манифесты_копии_сайдкара():
    """Рейл веб-версии — те же MANIFEST, что в приложении (без расползания разделов)."""
    манифесты = {м["id"]: м for м in desktop_compat.МАНИФЕСТЫ}
    исходники = {}
    для_модуля = КОРЕНЬ / "desktop" / "sidecar" / "modules"
    for файл in для_модуля.glob("*/module.py"):
        текст = файл.read_text(encoding="utf-8")
        м = re.search(r"MANIFEST = (\{.*?\})\s*(?:MANIFEST|\n\S|$)", текст, re.S)
        if not м:
            continue
        словарь = eval(м.group(1).replace("\\\n", " "))  # noqa: S307 — литерал из исходника репо
        исходники[str(словарь["id"])] = словарь
    расхождения = []
    for ид, наш in манифесты.items():
        исходник = исходники.get(ид)
        if исходник is None:
            расхождения.append(f"{ид}: нет такого модуля в сайдкаре")
            continue
        for поле, значение in наш.items():
            if исходник.get(поле) != значение:
                расхождения.append(f"{ид}.{поле}: {наш[поле]!r} ≠ сайдкар {исходник.get(поле)!r}")
    assert not расхождения, f"манифесты разошлись с сайдкаром: {расхождения}"


@pytest.fixture()
def клиент() -> TestClient:
    return TestClient(app)


def test_без_токена_гейт_входа_спокойный(клиент):
    """Гейт входа отвечает всегда (в dev-режиме аноним = админ, на проде — authed:false)."""
    with TestClient(app) as c:
        ответ = c.get("/api/auth/me")
    assert ответ.status_code == 200
    тело = ответ.json()
    assert isinstance(тело.get("authed"), bool)
    assert "level" in тело and "can_approve" in тело


def test_гейт_видит_личность_dev(клиент):
    """Dev-вход: те же поля, что читает гейт UI (level/can_approve/department/roles)."""
    with TestClient(app) as c:
        ответ = c.get("/api/auth/me")
    assert ответ.status_code == 200
    тело = ответ.json()
    assert тело["authed"] is True
    assert тело["level"] in ("analyst", "manager", "support", "admin")
    assert isinstance(тело.get("roles"), list)


def test_ручка_мимо_таблицы_отказ_честный(клиент):
    """Незнаппленная ручка — 501 с внятными словами, а не пустышка 404."""
    with TestClient(app) as c:
        ответ = c.get("/api/modules/watch/list")
    assert ответ.status_code == 501
    assert "web" in ответ.text.lower() or "приложении" in ответ.text


def test_форвард_треды_чата_контрактом_ui(клиент):
    """Сквозной форвард: тред создаётся и читается через /api/modules/chat/*."""
    with TestClient(app) as c:
        ответ = c.post("/api/modules/chat/threads",
                       json={"title": "сторож веб-версии", "profile": "standard", "skills": []})
        assert ответ.status_code == 200, ответ.text
        список = c.get("/api/modules/chat/threads")
        assert список.status_code == 200, список.text
        треды = (список.json() or {}).get("threads") or []
        assert any(str(т.get("title") or "") == "сторож веб-версии" for т in треды)


def test_форвард_передаёт_authorization(клиент):
    """Заголовок Authorization доезжает до живого роута: невалидный Bearer отклонён им же.

    dev-режим пускает анонима, поэтому «проброс заголовка» виден только негативно:
    мусорный токен доходит до внутреннего роута и тот отвечает «невалидный токен».
    Прозарь маппинг — ответ был бы 501 (таблица), а не 401 (живой роут).
    """
    with TestClient(app) as c:
        ответ = c.get("/api/modules/chat/threads",
                      headers={"Authorization": "Bearer garbage-not-jwt"})
    assert ответ.status_code == 401, ответ.text


def test_форвард_один_прогон_параметром_пути(клиент):
    """Параметр из пути UI доезжает до живого роута (несуществующий → 404 платформы)."""
    with TestClient(app) as c:
        ответ = c.get("/api/modules/runs/item/abc-web-compat")
    # «нет такого прогона» — ответ ЖИВОГО роута, не маппинга: 404/200, но не 501/500
    assert ответ.status_code in (200, 404), ответ.text


def test_форвард_клиенты_контрактом_сайдкара(monkeypatch):
    """Тонкий клиент: реестр клиентов — не 501 и с `ok:true`, как у сайдкара.

    Без `ok` оболочка (`loadClients13`) считает, что реестр не пришёл, и молча оставляет
    демо-клиентов мокапа — жалоба 19.12 «в тонком клиенте только тестовые клиенты».
    """
    from cli import ape
    from server import audit_store

    поймано = {}

    def _клиенты(только_активные=True):
        поймано["только_активные"] = только_активные
        return [{"id": "k-web", "название": "Клиент", "организация": "Клиент",
                 "состояние": "активен"}]

    async def _события(**_):
        return []

    monkeypatch.setattr(ape, "клиенты", _клиенты)
    monkeypatch.setattr(audit_store, "list_events", _события)
    with TestClient(app) as c:
        ответ = c.get("/api/modules/clients/registry", params={"все": "1"})
        чужой = c.post("/api/modules/clients/state/no-such-client",
                       json={"состояние": "выключен"})
    assert ответ.status_code == 200, ответ.text
    тело = ответ.json()
    assert тело.get("ok") is True and isinstance(тело.get("clients"), list)
    assert тело["clients"] and тело["clients"][0].get("id") == "k-web"
    assert поймано["только_активные"] is False           # «все=1» доехало параметром запроса
    assert чужой.status_code == 404                       # маппинг есть, ответ платформы живой


def test_навыки_и_система_копии_сайдкара():
    """Тексты промпта чата — копии сайдкара: ответы веба и приложения собираются из одного."""
    текст = (КОРЕНЬ / "desktop" / "sidecar" / "modules" / "chat" / "module.py").read_text(encoding="utf-8")
    исходные_навыки = eval(re.search(r"SKILLS = (\{.*?\})", текст, re.S).group(1))  # noqa: S307 — литерал исходника
    исходная_база = eval(re.search(r'BASE_SYSTEM = ("(?:[^"\\]|\\.)*")', текст).group(1))  # noqa: S307
    assert desktop_compat.НАВЫКИ == исходные_навыки, "НАВЫКИ разошлись с сайдкаром"
    assert desktop_compat.БАЗОВАЯ_СИСТЕМА == исходная_база, "БАЗОВАЯ_СИСТЕМА разошлась с сайдкаром"


def test_веб_стрим_чата_сквозной(клиент, monkeypatch):
    """send-stream в вебе — оркестрация сайдкара, собранная платформой из живых ручек.

    Фейк LLM: дельты + командная строка /work в ответе. Проверяем всё, что держит контракт UI:
    события SSE, сохранение вопроса и ответа в стор, вырезание команды, подпись work_hint,
    и сборку промпта как в сайдкаре (контекст первым, вопрос и в истории, и финальной строкой).
    """
    from server.routes import chat as чат

    пойманные = []

    async def фейк_llm(**kw):
        пойманные.append(kw)
        yield {"delta": "Сначала ответ.\n"}
        yield {"delta": '/work "сделай всё"\n'}
        yield {"done": True, "model": "фейк-модель", "input_tokens": 1, "output_tokens": 2}

    monkeypatch.setattr(чат.clients, "chat_stream", фейк_llm)
    with TestClient(app) as c:
        тред = c.post("/api/modules/chat/threads",
                      json={"title": "сторож стрима", "profile": "standard", "skills": []})
        assert тред.status_code == 200, тред.text
        tid = тред.json()["id"]
        ответ = c.post(f"/api/modules/chat/threads/{tid}/send-stream",
                       json={"prompt": "проверь стрим", "context": "контекст сторожа"})
        assert ответ.status_code == 200, ответ.text
        assert 'data: {"delta": "Сначала ответ.\\n"}' in ответ.text
        assert '"message_id"' in ответ.text and '"done": true' in ответ.text

        сообщения = c.get(f"/api/modules/chat/threads/{tid}/messages").json()["messages"]
        assert [м["role"] for м in сообщения] == ["user", "assistant"]
        assert сообщения[0]["content"] == "проверь стрим"
        assert "Сначала ответ." in сообщения[-1]["content"]
        assert "/work" not in сообщения[-1]["content"], "командная строка обязана быть вырезана"
        мета = сообщения[-1].get("meta") or {}
        assert мета.get("model") == "фейк-модель"
        assert (мета.get("work_hint") or {}).get("kind") == "work"

        # промпт собран как в сайдкаре: контекст первым, история, вопрос финальной строкой
        # (вопрос добавлен в стор ДО сбора истории — в истории и финалом, как в приложении)
        содержимое = пойманные[0]["messages"][-1]["content"]
        assert содержимое.startswith("Контекст поручения:\nконтекст сторожа")
        assert содержимое.endswith("Ты: проверь стрим")
        assert содержимое.count("Ты: проверь стрим") == 2
        assert пойманные[0]["messages"][1]["content"].startswith("Ты — рабочий ИИ-ассистент")


def test_веб_стрим_чужой_тред_не_отдаётся(клиент, monkeypatch):
    """Нет треда — честный 404 до старта стрима, не оборванное соединение."""
    with TestClient(app) as c:
        ответ = c.post("/api/modules/chat/threads/999999/send-stream", json={"prompt": "?"})
    assert ответ.status_code == 404, ответ.text


# ── вход веб-версии в Keycloak приложения (ABOP_DESKTOP_KC) ────────────────────────────────────
# Диагноз 15.12: «история чатов не подтягивается» — веб-логин ходил в ЛОКАЛЬНЫЙ realm, а история
# приложенческого аккаунта привязана к sub из Keycloak сайдкара (у нас — партнёрский, вход через
# GitHub). Ручки ниже дают вебу вход тем же identity; тесты мокают обмен с KC (сеть в CI не ходит).


def test_вход_приложения_без_env_отказ_честный(клиент, monkeypatch):
    """Установка не задала ABOP_DESKTOP_KC — 501 «не настроен», как любая ручка мимо карты."""
    monkeypatch.delenv("ABOP_DESKTOP_KC", raising=False)
    with TestClient(app) as c:
        ответ = c.post("/api/modules/auth/login", json={"username": "u", "password": "p"})
        refresh = c.post("/api/modules/auth/refresh", json={"refresh_token": "rt"})
    assert ответ.status_code == 501 and "ABOP_DESKTOP_KC" in ответ.text
    assert refresh.status_code == 501


def test_вход_приложения_паролем_и_грант(клиент, monkeypatch):
    """Пароль уходит grant'ом в KC приложения с его client_id; ответ — в форме /api/auth/login."""
    import jwt as pyjwt
    monkeypatch.setenv("ABOP_DESKTOP_KC", "https://kc.example/realms/ai")
    claims = {"sub": "2488b86b", "preferred_username": "mikhail",
              "realm_access": {"roles": ["manager"]}, "department": "management"}
    тело = {"access_token": pyjwt.encode(claims, "x", algorithm="HS256"),
            "refresh_token": "rt-1", "expires_in": 300, "refresh_expires_in": 1800}
    посты = []

    class Ответ:
        status_code = 200

        def json(self):
            return тело

    class Клиент:
        def __init__(self, **_):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def post(self, url, data=None):
            посты.append((url, data))
            return Ответ()

    monkeypatch.setattr(desktop_compat.httpx, "AsyncClient", Клиент)
    with TestClient(app) as c:
        ответ = c.post("/api/modules/auth/login", json={"username": "mikhail", "password": "пароль"})
        refresh = c.post("/api/modules/auth/refresh", json={"refresh_token": "rt-1"})
    assert ответ.status_code == 200
    j = ответ.json()
    assert j["access_token"] == тело["access_token"] and j["refresh_token"] == "rt-1"
    assert j["user"]["sub"] == "2488b86b" and j["user"]["name"] == "mikhail"
    url, грант = посты[0]
    assert url == "https://kc.example/realms/ai/protocol/openid-connect/token"
    assert грант["grant_type"] == "password" and грант["username"] == "mikhail"
    assert грант["password"] == "пароль" and грант["client_id"] == "portal"
    assert refresh.status_code == 200
    assert посты[1][1]["grant_type"] == "refresh_token" and посты[1][1]["refresh_token"] == "rt-1"


def test_вход_приложения_неверный_пароль_внятный_отказ(клиент, monkeypatch):
    """KC отказал — 401 словами для человека, а не сырым телом Keycloak."""

    class Ответ:
        status_code = 400

        def json(self):
            return {"error": "invalid_grant"}

    class Клиент:
        def __init__(self, **_):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def post(self, *_, **__):
            return Ответ()

    monkeypatch.setenv("ABOP_DESKTOP_KC", "https://kc.example/realms/ai")
    monkeypatch.setattr(desktop_compat.httpx, "AsyncClient", Клиент)
    with TestClient(app) as c:
        ответ = c.post("/api/modules/auth/login", json={"username": "u", "password": "плохой"})
        refresh = c.post("/api/modules/auth/refresh", json={"refresh_token": "мусор"})
    assert ответ.status_code == 401 and "неверный логин или пароль" in ответ.text
    assert refresh.status_code == 401 and "сессия истекла" in refresh.text


def test_с_организацией_вход_приложения_закрыт(клиент, monkeypatch):
    """Организация заведена (ABOP_ORG_LOGIN) — вход и продление аккаунтом приложения закрыты (501):
    слово 19.12 «перевести всех на кейлок АБОП». В Keycloak приложения при этом не ходим вовсе."""
    monkeypatch.setenv("ABOP_ORG_LOGIN", "abop")
    monkeypatch.setenv("ABOP_DESKTOP_KC", "https://kc.example/realms/ai")
    звали = []
    настоящий = desktop_compat.httpx.AsyncClient

    class Клиент(настоящий):
        """Считаем только клиентов, которых строит сам модуль входа: httpx общий у всей платформы,
        и фоновый поток, досыпавший во время теста, на медленном CI тоже считался ходкой в Keycloak."""

        def __init__(self, *арг, **кв):
            if sys._getframe(1).f_globals.get("__name__") == desktop_compat.__name__:
                звали.append(1)
            super().__init__(*арг, **кв)

    monkeypatch.setattr(desktop_compat.httpx, "AsyncClient", Клиент)
    with TestClient(app) as c:
        вход = c.post("/api/modules/auth/login", json={"username": "mikhail", "password": "пароль"})
        refresh = c.post("/api/modules/auth/refresh", json={"refresh_token": "rt-1"})
    assert вход.status_code == 501 and "организации" in вход.text
    assert refresh.status_code == 501
    assert not звали, "при закрытом входе в Keycloak приложения всё равно сходили"

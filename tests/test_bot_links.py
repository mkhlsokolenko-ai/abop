# -*- coding: utf-8 -*-
"""Привязка личного бота ABOP: приглашение → одноразовый пароль → узкий токен `abopbt_`.

Проверяется то, на чём привязка легко становится дырой:

* **Ссылка не полномочие.** Приглашение закрепляется за первым Telegram ID; чужой Telegram
  получает отказ, а пароль уходит только на почту, которую знает Keycloak.
* **Пароль одноразовый и живёт недолго.** 15 минут, 3 попытки, потом приглашение гаснет; в
  памяти и ответах нет ни пароля, ни сырого токена приглашения.
* **Токен уже, чем человек.** Области — белый список «метод+путь → область»; не описано — 403.
* **Отзыв мгновенный.** Смена роли/отдела или `/unbind` гасит токен до рестарта.
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import sys
import time
from datetime import date, timedelta

import pytest

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))
for k in ("KEYCLOAK_JWKS_URI", "ABOP_EXTRA_JWKS", "PG_DSN"):
    os.environ.pop(k, None)
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_BOT_LINK_SECRET"] = "link-secret-for-test"

from server import bot_links as bl, tenancy  # noqa: E402

ЦЕЛЬ = {"sub": "sub-1", "username": "ivan", "display": "Иван Петров",
        "email": "ivan.petrov@firma.ru", "level": "manager", "department": "audit"}


class Почта:
    def __init__(self) -> None:
        self.письма: list[tuple[str, str, str]] = []
        self.ок = True

    async def отправить(self, кому: str, тема: str, тело: str) -> tuple[bool, str]:
        self.письма.append((кому, тема, тело))
        return (True, "") if self.ок else (False, "SMTP 127.0.0.1:25: ConnectionRefusedError")


@pytest.fixture(autouse=True)
def чисто():
    bl._МЕМ_ПРИГЛАШЕНИЯ.clear()
    bl._МЕМ_ПРИВЯЗКИ.clear()
    bl._МЕМ_ТОКЕНЫ.clear()
    bl._ПОСЛЕДНЕЕ_ОБРАЩЕНИЕ.clear()
    tenancy.установить(tenancy.ПО_УМОЛЧАНИЮ)
    yield
    tenancy.установить(tenancy.ПО_УМОЛЧАНИЮ)


def _пригласить(почта: Почта, цель: dict = ЦЕЛЬ) -> dict:
    return asyncio.run(bl.создать_приглашение(цель, кем="admin", отправитель=почта.отправить))


def _привязать(почта: Почта, тг: str = "777", цель: dict = ЦЕЛЬ) -> dict:
    пр = _пригласить(почта, цель)
    нач = asyncio.run(bl.начать_привязку(пр["токен"], тг, "ivan_tg", отправитель=почта.отправить))
    assert нач["ok"], нач
    пароль = _пароль_из_письма(почта.письма[-1][2])
    return asyncio.run(bl.подтвердить_привязку(пр["токен"], тг, пароль))


def _пароль_из_письма(тело: str) -> str:
    import re
    м = re.search(r"[A-Z2-9]{5}-[A-Z2-9]{5}", тело)
    assert м, тело
    return м.group(0)


def _привязка_со_сроком(term, тг: str = "777", sub: str = "sub-1") -> dict:
    почта = Почта()
    пр = _пригласить(почта, {**ЦЕЛЬ, "sub": sub})
    нач = asyncio.run(bl.начать_привязку(пр["токен"], тг, "ivan_tg", отправитель=почта.отправить))
    assert нач["ok"], нач
    пароль = _пароль_из_письма(почта.письма[-1][2])
    return asyncio.run(bl.подтвердить_привязку(пр["токен"], тг, пароль, term=term))


# ── срок привязки: называет человек, фиксированный, продление — отдельным словом ────────────────

def test_срок_привязки_называет_человек_а_без_срока_90_дней():
    явный = _привязка_со_сроком({"days": 30}, тг="777", sub="sub-1")
    молча = _привязка_со_сроком(None, тг="778", sub="sub-2")
    датой = _привязка_со_сроком({"date": (date.today() + timedelta(days=10)).isoformat()},
                               тг="779", sub="sub-3")
    for итог, дней in ((явный, 30), (молча, 90), (датой, 10)):
        assert итог["ok"], итог
        assert итог["term"]["days_left"] == дней
        assert abs(итог["term"]["expires_at"] - (time.time() + дней * 86400)) < 5
        assert итог["term"]["till"] == (date.today() + timedelta(days=дней)).isoformat()


def test_неприемлемый_срок_не_сжигает_попытку_пароля():
    почта = Почта()
    пр = _пригласить(почта)
    asyncio.run(bl.начать_привязку(пр["токен"], "777", "ivan_tg", отправитель=почта.отправить))
    пароль = _пароль_из_письма(почта.письма[-1][2])
    for плохо in ({"never": True}, {"days": 400}, {"date": "2020-01-01"}, "навсегда"):
        with pytest.raises(ValueError):
            asyncio.run(bl.подтвердить_привязку(пр["токен"], "777", пароль, term=плохо))
    з = bl._МЕМ_ПРИГЛАШЕНИЯ[bl.ид_приглашения(пр["токен"])]
    assert з["pw_attempts"] == 0 and not з["used_at"]          # попытка и приглашение целы
    итог = asyncio.run(bl.подтвердить_привязку(пр["токен"], "777", пароль, term={"days": 180}))
    assert итог["ok"] and итог["term"]["days_left"] == 180


def test_обращение_не_продлевает_срок_а_продление_только_пока_жива():
    итог = _привязка_со_сроком({"days": 30})
    ид, тен = итог["binding_id"], tenancy.ПО_УМОЛЧАНИЮ
    до = bl._МЕМ_ПРИВЯЗКИ[ид]["expires_at"]
    asyncio.run(bl.отметить_обращение(ид))
    assert bl._МЕМ_ПРИВЯЗКИ[ид]["expires_at"] == до           # срок фиксированный
    прод = asyncio.run(bl.продлить_срок(ид, тен, {"days": 90}))
    assert прод["ok"] and прод["days"] == 90 and прод["term"]["days_left"] == 90
    assert bl._МЕМ_ПРИВЯЗКИ[ид]["expires_at"] > до
    assert bl.личность_по_токену(итог["token"])["bot_id"] == ид
    assert asyncio.run(bl.настройки(ид, тен))["term"]["days_left"] == 90
    bl._МЕМ_ПРИВЯЗКИ[ид]["expires_at"] = time.time() - 1     # срок вышел
    assert bl.личность_по_токену(итог["token"]) is None
    мёртв = asyncio.run(bl.продлить_срок(ид, тен, {"days": 90}))
    assert мёртв["ok"] is False and мёртв["code"] == "expired"  # себя не оживит
    assert asyncio.run(bl.продлить_срок("нет-такой", тен, {"days": 90})) is None


# ── путь привязки ───────────────────────────────────────────────────────────────────────────────

def test_полный_путь_приглашение_пароль_токен():
    почта = Почта()
    пр = _пригласить(почта)
    assert пр["mail_ok"] and "t.me/" in пр["ссылка"] and пр["токен"] in пр["ссылка"]
    assert len(почта.письма) == 1 and "доступ создан" in почта.письма[0][1]
    assert почта.письма[0][0] == ЦЕЛЬ["email"]
    assert пр["токен"] in почта.письма[0][2]

    нач = asyncio.run(bl.начать_привязку(пр["токен"], "777", "ivan_tg", отправитель=почта.отправить))
    assert нач["ok"] and нач["email_mask"] == "i***@firma.ru"
    assert "password" not in нач and "пароль" not in " ".join(нач.keys())
    пароль = _пароль_из_письма(почта.письма[-1][2])
    assert "15 минут" in почта.письма[-1][2]

    итог = asyncio.run(bl.подтвердить_привязку(пр["токен"], "777", пароль))
    assert итог["ok"] and итог["token"].startswith("abopbt_")
    assert итог["user"]["sub"] == "sub-1" and итог["user"]["username"] == "ivan"
    assert set(итог["scopes"]) >= {"me", "inbox", "findings_decide", "hitl_approve", "runs"}
    assert "admin_users" not in итог["scopes"]          # manager — не админ
    онб = итог["onboarding"]
    assert онб["done"] is False and онб["steps"]["password"] is False
    assert онб["steps"]["totp"] is False and онб["steps"]["notify"] is False


def test_пароль_принимается_в_любом_регистре_и_с_дефисами():
    почта = Почта()
    пр = _пригласить(почта)
    asyncio.run(bl.начать_привязку(пр["токен"], "777", "", отправитель=почта.отправить))
    пароль = _пароль_из_письма(почта.письма[-1][2])
    как_ввели = " " + пароль.replace("-", "").lower() + " "
    итог = asyncio.run(bl.подтвердить_привязку(пр["токен"], "777", как_ввели))
    assert итог["ok"]


def test_чужая_почта_и_чужой_telegram():
    почта = Почта()
    пр = _пригласить(почта)
    нач = asyncio.run(bl.начать_привязку(пр["токен"], "111", "", отправитель=почта.отправить))
    assert нач["ok"]
    чужой = asyncio.run(bl.начать_привязку(пр["токен"], "222", "", отправитель=почта.отправить))
    assert not чужой["ok"] and чужой["code"] == "locked_other"
    пароль = _пароль_из_письма(почта.письма[-1][2])
    чужой2 = asyncio.run(bl.подтвердить_привязку(пр["токен"], "222", пароль))
    assert not чужой2["ok"] and чужой2["code"] == "locked_other"
    # чужой Telegram не получил и письма: писем ровно два (№1 и пароль владельцу)
    assert len(почта.письма) == 2


def test_три_неверных_пароля_гасят_приглашение():
    почта = Почта()
    пр = _пригласить(почта)
    asyncio.run(bl.начать_привязку(пр["токен"], "777", "", отправитель=почта.отправить))
    for ожидание in (2, 1):
        о = asyncio.run(bl.подтвердить_привязку(пр["токен"], "777", "WRONG1-WRONG"))
        assert not о["ok"] and о["code"] == "wrong" and о["attempts_left"] == ожидание
    о3 = asyncio.run(bl.подтвердить_привязку(пр["токен"], "777", "WRONG1-WRONG"))
    assert not о3["ok"] and о3["code"] == "locked"
    пароль = _пароль_из_письма(почта.письма[-1][2])
    после = asyncio.run(bl.подтвердить_привязку(пр["токен"], "777", пароль))
    assert not после["ok"] and после["code"] == "revoked"


def test_пауза_переотправки_и_повторный_пароль_с_той_же_ссылки():
    почта = Почта()
    пр = _пригласить(почта)
    asyncio.run(bl.начать_привязку(пр["токен"], "777", "", отправитель=почта.отправить))
    часто = asyncio.run(bl.начать_привязку(пр["токен"], "777", "", отправитель=почта.отправить))
    assert not часто["ok"] and часто["code"] == "too_often" and часто["retry_after"] >= 1
    # истекает пауза — тот же tg_id получает новый пароль, старый больше не действует
    старый = _пароль_из_письма(почта.письма[-1][2])
    з = bl._МЕМ_ПРИГЛАШЕНИЯ[пр["id"]]
    з["pw_sent_at"] = time.time() - bl.ПАУЗА_ПИСЬМА - 1
    снова = asyncio.run(bl.начать_привязку(пр["токен"], "777", "", отправитель=почта.отправить))
    assert снова["ok"]
    новый = _пароль_из_письма(почта.письма[-1][2])
    if старый != новый:                      # совпасть может только случайно (1 к 32^10)
        нет = asyncio.run(bl.подтвердить_привязку(пр["токен"], "777", старый))
        assert not нет["ok"] and нет["code"] == "wrong"
    итог = asyncio.run(bl.подтвердить_привязку(пр["токен"], "777", новый))
    assert итог["ok"]


def test_сроки_приглашения_и_пароля():
    почта = Почта()
    пр = _пригласить(почта)
    з = bl._МЕМ_ПРИГЛАШЕНИЯ[пр["id"]]
    з["expires_at"] = time.time() - 1
    истёк = asyncio.run(bl.начать_привязку(пр["токен"], "777", "", отправитель=почта.отправить))
    assert not истёк["ok"] and истёк["code"] == "expired"

    пр2 = _пригласить(почта)
    asyncio.run(bl.начать_привязку(пр2["токен"], "777", "", отправитель=почта.отправить))
    пароль = _пароль_из_письма(почта.письма[-1][2])
    bl._МЕМ_ПРИГЛАШЕНИЯ[пр2["id"]]["pw_expires_at"] = time.time() - 1
    просрочен = asyncio.run(bl.подтвердить_привязку(пр2["токен"], "777", пароль))
    assert not просрочен["ok"] and просрочен["code"] == "password_expired"


def test_сбой_почты_не_держит_паузу():
    почта = Почта()
    пр = _пригласить(почта)
    почта.ок = False
    плохо = asyncio.run(bl.начать_привязку(пр["токен"], "777", "", отправитель=почта.отправить))
    assert not плохо["ok"] and плохо["code"] == "mail_failed"
    assert "пароль" not in плохо
    почта.ок = True
    хорошо = asyncio.run(bl.начать_привязку(пр["токен"], "777", "", отправитель=почта.отправить))
    assert хорошо["ok"]


def test_повторное_приглашение_гасит_старое_а_привязка_одна():
    почта = Почта()
    пр1 = _пригласить(почта)
    пр2 = _пригласить(почта)
    assert bl._МЕМ_ПРИГЛАШЕНИЯ[пр1["id"]]["revoked"] is True
    старое = asyncio.run(bl.начать_привязку(пр1["токен"], "777", "", отправитель=почта.отправить))
    assert not старое["ok"] and старое["code"] == "revoked"
    итог = _привязать(почта, "777")
    # вторая привязка того же sub (например, во втором Telegram) гасит первую
    итог2 = _привязать(почта, "888")
    л1 = bl.личность_по_токену(итог["token"])
    л2 = bl.личность_по_токену(итог2["token"])
    assert л1 is None and л2 is not None
    assert len([з for з in bl._МЕМ_ПРИВЯЗКИ.values() if not з.get("revoked")]) == 1


# ── что хранится и что не утекает ───────────────────────────────────────────────────────────────

def test_хранятся_только_хэши():
    почта = Почта()
    пр = _пригласить(почта)
    asyncio.run(bl.начать_привязку(пр["токен"], "777", "", отправитель=почта.отправить))
    пароль = _пароль_из_письма(почта.письма[-1][2])
    итог = asyncio.run(bl.подтвердить_привязку(пр["токен"], "777", пароль))
    сырое = repr(bl._МЕМ_ПРИГЛАШЕНИЯ) + repr(bl._МЕМ_ПРИВЯЗКИ)
    assert пр["токен"] not in сырое
    assert итог["token"] not in сырое
    assert пароль not in сырое and пароль.replace("-", "") not in сырое
    з = bl._МЕМ_ПРИВЯЗКИ[итог["binding_id"]]
    assert з["token_hash"] == bl._хэш(итог["token"])
    assert bl.личность_по_токену("abopbt_" + "x" * 40) is None


# ── токен и области ─────────────────────────────────────────────────────────────────────────────

def test_личность_бота_и_области_по_уровню():
    почта = Почта()
    итог = _привязать(почта)
    л = bl.личность_по_токену(итог["token"])
    assert л["level"] == "manager" and л["roles"] == ["manager"]
    assert л["department"] == "audit" and л["bot"] is True and л["bot_id"] == итог["binding_id"]
    assert л["name"] == "ivan" and л["display"] == "Иван Петров"
    assert "me" in л["bot_scopes"] and "admin_invites" not in л["bot_scopes"]


def test_области_fail_closed():
    assert bl.область_запроса("GET", "/api/inbox") == "inbox"
    assert bl.область_запроса("GET", "/api/registry/findings/f-1") == "inbox"
    assert bl.область_запроса("POST", "/api/registry/findings/f-1/decide") == "findings_decide"
    assert bl.область_запроса("POST", "/api/registry/findings/decide-batch") == "findings_decide"
    assert bl.область_запроса("POST", "/api/hitl/h-1/approve") == "hitl_approve"
    assert bl.область_запроса("GET", "/api/runs/r-1/report") == "reports"
    assert bl.область_запроса("POST", "/api/rights/requests/r-1/decide") == "rights_decide"
    assert bl.область_запроса("PATCH", "/api/admin/users/u-1") == "admin_users"
    assert bl.область_запроса("GET", "/api/bot/invites") == "admin_invites"
    # не описано — None: deps ответит 403 даже на «безобидное» чтение
    assert bl.область_запроса("GET", "/api/agents") is None
    assert bl.область_запроса("POST", "/api/runs") is None
    assert bl.область_запроса("DELETE", "/api/admin/users/u-1") is None
    assert bl.область_запроса("GET", "/api/admin/users") != "me"


def test_deps_пускает_бота_только_в_его_области():
    from fastapi import HTTPException
    from starlette.requests import Request
    from server import deps

    почта = Почта()
    аналитик = dict(ЦЕЛЬ, sub="sub-2", username="anna", level="analyst")
    итог_a = _привязать(почта, "501", аналитик)
    итог_m = _привязать(почта, "502")

    def запрос(токен: str, метод: str, путь: str) -> Request:
        return Request({"type": "http", "method": метод, "path": путь,
                        "headers": [(b"authorization", f"Bearer {токен}".encode())]})

    # аналитик читает ленту — можно; решать находку — 403 (области нет)
    л = deps.личность(запрос(итог_a["token"], "GET", "/api/inbox"))
    assert л["sub"] == "sub-2" and л["bot"] is True
    with pytest.raises(HTTPException) as e:
        deps.личность(запрос(итог_a["token"], "POST", "/api/registry/findings/f-1/decide"))
    assert e.value.status_code == 403
    # менеджер решает находку — можно
    deps.личность(запрос(итог_m["token"], "POST", "/api/registry/findings/f-1/decide"))
    # вне таблицы областей — 403 даже на чтение
    with pytest.raises(HTTPException) as e2:
        deps.личность(запрос(итог_m["token"], "GET", "/api/agents"))
    assert e2.value.status_code == 403
    # токен не подходит — 401
    with pytest.raises(HTTPException) as e3:
        deps.личность(запрос("abopbt_" + "nope" * 8, "GET", "/api/inbox"))
    assert e3.value.status_code == 401


def test_арендатор_бота_не_переключается_заголовком():
    from starlette.requests import Request
    from server import deps

    почта = Почта()
    итог = _привязать(почта)
    r = Request({"type": "http", "method": "GET", "path": "/api/inbox",
                 "headers": [(b"authorization", f"Bearer {итог['token']}".encode()),
                             (b"x-abop-tenant", b"chuzhoy")]})
    л = deps.личность(r)
    assert л["tenant"] == tenancy.ПО_УМОЛЧАНИЮ and л["tenant_active"] == tenancy.ПО_УМОЛЧАНИЮ


# ── отзыв ───────────────────────────────────────────────────────────────────────────────────────

def test_смена_роли_гасит_привязки_и_приглашения():
    почта = Почта()
    итог = _привязать(почта)
    пр = _пригласить(почта, dict(ЦЕЛЬ, sub="sub-1"))
    было = asyncio.run(bl.погасить_привязки("sub-1", tenancy.ПО_УМОЛЧАНИЮ))
    assert было == 1
    assert bl.личность_по_токену(итог["token"]) is None
    assert bl._МЕМ_ПРИГЛАШЕНИЯ[пр["id"]]["revoked"] is True
    assert bl._МЕМ_ПРИВЯЗКИ.get(итог["binding_id"]) is None


def test_отвязка_и_отзыв_приглашения():
    почта = Почта()
    итог = _привязать(почта)
    assert asyncio.run(bl.отвязать(итог["binding_id"], tenancy.ПО_УМОЛЧАНИЮ)) is True
    assert bl.личность_по_токену(итог["token"]) is None
    assert asyncio.run(bl.отвязать(итог["binding_id"], tenancy.ПО_УМОЛЧАНИЮ)) is False

    итог2 = _привязать(почта, "888")
    п = next(з for з in bl._МЕМ_ПРИГЛАШЕНИЯ.values() if з.get("binding_id") == итог2["binding_id"])
    assert asyncio.run(bl.отозвать(п["id"], tenancy.ПО_УМОЛЧАНИЮ)) is True
    assert bl.личность_по_токену(итог2["token"]) is None
    assert asyncio.run(bl.отозвать("нет-такого", tenancy.ПО_УМОЛЧАНИЮ)) is False


def test_настройки_и_онбординг_патч():
    почта = Почта()
    итог = _привязать(почта)
    ид = итог["binding_id"]
    н = asyncio.run(bl.обновить_настройки(
        ид, tenancy.ПО_УМОЛЧАНИЮ,
        {"prefs": {"mode": "decisions", "digest": True},
         "onboarding": {"steps": {"password": True}}}))
    assert н["prefs"]["mode"] == "decisions" and н["prefs"]["digest"] is True
    assert н["prefs"]["runs"] is True                       # прочие поля не затёрты
    assert н["onboarding"]["steps"]["password"] is True and н["onboarding"]["steps"]["totp"] is False
    н2 = asyncio.run(bl.обновить_настройки(ид, tenancy.ПО_УМОЛЧАНИЮ,
                                           {"onboarding": {"done": True}}))
    assert н2["onboarding"]["done"] is True and н2["onboarding"]["steps"]["password"] is True
    with pytest.raises(ValueError):
        asyncio.run(bl.обновить_настройки(ид, tenancy.ПО_УМОЛЧАНИЮ, {"prefs": {"mode": "всё"}}))
    with pytest.raises(ValueError):
        asyncio.run(bl.обновить_настройки(ид, tenancy.ПО_УМОЛЧАНИЮ, {"prefs": {"quiet_from": "25:99"}}))
    # отметка обращения не падает без Postgres и двигает last_used_at
    asyncio.run(bl.отметить_обращение(ид, tenancy.ПО_УМОЛЧАНИЮ))
    assert bl._МЕМ_ПРИВЯЗКИ[ид]["last_used_at"] is not None


def test_список_статусы_приглашений():
    почта = Почта()
    пр1 = _пригласить(почта)
    пр2 = _пригласить(почта)                 # пр1 погашено
    итог = _привязать(почта)                  # привязано новое пр3? нет: _привязать создаёт своё
    сп = asyncio.run(bl.список(tenancy.ПО_УМОЛЧАНИЮ))
    статусы = {п["id"]: п["статус"] for п in сп["приглашения"]}
    assert статусы[пр1["id"]] == "отозвано"
    assert "привязано" in статусы.values()
    assert any(п["binding_id"] == итог["binding_id"] for п in сп["приглашения"])
    assert len(сп["привязки"]) == 1
    assert сп["привязки"][0]["tg_id"] == "777"


def test_письма_экранируют_данные():
    тема, тело = bl.письмо_приглашения(
        {"display": "<script>", "username": "u", "email": "e@x", "level": "analyst",
         "department": "<отдел>"}, "https://t.me/bot?start=abc", 72)
    assert "<script>" not in тело and "&lt;script&gt;" in тело
    assert "&lt;отдел&gt;" in тело
    т2, п2 = bl.письмо_пароля("Иван", "ABCDE-23456", 15)
    assert "ABCDE-23456" in п2 and "15 минут" in п2


# ── настоящий PostgreSQL: грабля прод-старта 19.12 ──────────────────────────────────────────────
PG_DSN = os.getenv("ABOP_TEST_PG_DSN", "")
pg = pytest.mark.skipif(not PG_DSN, reason="ABOP_TEST_PG_DSN не задан — нужен настоящий PostgreSQL")


@pg
def test_init_и_круг_привязки_на_настоящем_pg():
    """`init()` обязан проходить на пустой настоящей базе: индексы по `(tenant, …)` создаются
    ПОСЛЕ миграции ключа, добавляющей `tenant` (19.12 прод падал на старте `column "tenant" does
    not exist`, а память и тесты без DSN SCHEMA не выполняют вовсе). Дальше — весь круг SQL-веток."""
    import psycopg
    from server import config, db
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    old = config.settings.pg_dsn
    with psycopg.connect(PG_DSN) as c:
        c.execute("DROP TABLE IF EXISTS bot_bindings, bot_invites CASCADE")
        c.commit()
    object.__setattr__(config.settings, "pg_dsn", PG_DSN)
    почта = Почта()

    async def круг():
        """Весь круг в одном цикле событий, пул закрыт в нём же: иначе он остаётся в `db._pool` с воркерами
        уже закрытого цикла, и следующий PG-тест падает на `close_pool()` («Event loop is closed»)."""
        try:
            await bl.init()
            with psycopg.connect(PG_DSN) as c:
                cols = {r[0] for r in c.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name IN ('bot_invites','bot_bindings')")}
                idx = {r[0] for r in c.execute(
                    "SELECT indexname FROM pg_indexes WHERE tablename LIKE 'bot_%'")}
                pk = {r[0] for r in c.execute(
                    "SELECT conname FROM pg_constraint WHERE conname LIKE 'bot_%_tenant_pkey'")}
            assert "tenant" in cols and {"idx_botinv_sub", "idx_botbind_sub", "idx_botbind_tg"} <= idx
            assert pk == {"bot_invites_tenant_pkey", "bot_bindings_tenant_pkey"}

            пр = await bl.создать_приглашение(ЦЕЛЬ, кем="admin", отправитель=почта.отправить)
            нач = await bl.начать_привязку(пр["токен"], "777", "ivan_tg", отправитель=почта.отправить)
            assert нач["ok"], нач
            пароль = _пароль_из_письма(почта.письма[-1][2])
            итог = await bl.подтвердить_привязку(пр["токен"], "777", пароль)
            assert итог["ok"] and итог["scopes"] == bl.список_областей("manager"), итог

            личность = bl.личность_по_токену(итог["token"])    # синхронная ветка _из_pg
            assert личность and личность["bot_id"] == итог["binding_id"]
            assert личность["tenant"] == tenancy.ПО_УМОЛЧАНИЮ

            н = await bl.обновить_настройки(
                итог["binding_id"], tenancy.ПО_УМОЛЧАНИЮ, {"prefs": {"mode": "decisions"}})
            assert н["prefs"]["mode"] == "decisions"
            await bl.отметить_обращение(итог["binding_id"], tenancy.ПО_УМОЛЧАНИЮ)
            сп = await bl.список(tenancy.ПО_УМОЛЧАНИЮ)
            assert [п["статус"] for п in сп["приглашения"]] == ["привязано"]
            assert [п["tg_id"] for п in сп["привязки"]] == ["777"]
            assert сп["привязки"][0]["последнее"] is not None

            assert await bl.отвязать(итог["binding_id"], tenancy.ПО_УМОЛЧАНИЮ) is True
            assert bl.личность_по_токену(итог["token"]) is None
        finally:
            await db.close_pool()

    try:
        asyncio.run(круг())
    finally:
        def _чистка() -> None:
            with psycopg.connect(PG_DSN) as c:
                c.execute("DROP TABLE IF EXISTS bot_bindings, bot_invites CASCADE")
                c.commit()
        try:
            _чистка()
        finally:
            object.__setattr__(config.settings, "pg_dsn", old)
            bl._МЕМ_ТОКЕНЫ.clear()

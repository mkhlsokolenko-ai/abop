# -*- coding: utf-8 -*-
"""Организационный вход десктопа: логин/пароль через платформу, сессия живёт на токенах.

С релиза org-входа основной канал .exe — тот же, что в веб-платформе: платформа обменивает
логин/пароль на токены realm abop, Keycloak наружу не торчит. Проверяем поведением с
поддельной платформой: подменяются три вызова abop_client (login/refresh/logout), сам
Keycloak не участвует. Пароль обязан НЕ попадать в конфиг: файл с токенами и так ключ ко
всему, размножать его паролем нельзя.
"""
from __future__ import annotations

import json
import pathlib
import sys
import time

import pytest

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))


def _токен(claims: dict) -> str:
    import base64
    тело = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return "x." + тело + ".y"


CLAIMS = {"preferred_username": "mkhlsokolenko", "name": "Михаил Соколов",
          "email": "mkhlsokolenko@gmail.com", "department": "audit",
          "realm_access": {"roles": ["admin"]}}


@pytest.fixture
def org(tmp_path, monkeypatch):
    """Сайдкар с своим конфигом и поддельной платформой (все три org-вызова)."""
    from desktop.sidecar import abop_client, auth, config

    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "cfg.json")
    monkeypatch.setattr(config, "ensure_dirs", lambda: None)
    monkeypatch.setattr(config, "KC", "https://keycloak.example/realms/r/protocol/openid-connect")

    журнал: list[tuple] = []
    отказ: dict = {}

    def _login(username, password):
        журнал.append(("login", username, password))
        if отказ.get("login"):
            raise отказ["login"]
        return {"access_token": _токен(CLAIMS), "refresh_token": "rt-1",
                "expires_in": 300, "refresh_expires_in": 86400, "user": CLAIMS}

    def _refresh(rt):
        журнал.append(("refresh", rt))
        if отказ.get("refresh"):
            raise отказ["refresh"]
        return {"access_token": _токен(CLAIMS), "refresh_token": "rt-2",
                "expires_in": 300, "user": CLAIMS}

    def _logout(rt):
        журнал.append(("logout", rt))
        if отказ.get("logout"):
            raise отказ["logout"]
        return {"ok": True, "отозван": True, "почему": ""}

    monkeypatch.setattr(abop_client, "org_login", _login)
    monkeypatch.setattr(abop_client, "org_refresh", _refresh)
    monkeypatch.setattr(abop_client, "org_logout", _logout)
    return {"auth": auth, "abop": abop_client, "журнал": журнал, "отказ": отказ}


def test_вход_токены_без_пароля(org):
    res = org["auth"].org_login("mkhlsokolenko@gmail.com", "секретный-пароль")
    assert res["ok"] and res["user"] == "mkhlsokolenko" and res["запомнили"] is True
    cfg = org["auth"].load_cfg()
    assert cfg["org"] is True and cfg["refresh_token"] == "rt-1"
    assert cfg["access_token"] == _токен(CLAIMS)
    # пароль не должен остаться нигде: ни в конфиге, ни в ответе
    assert "секретный-пароль" not in json.dumps(cfg) and "секретный-пароль" not in json.dumps(res)


def test_не_запомнить_без_refresh(org):
    org["auth"].org_login("u@x.ru", "p", запомнить=False)
    cfg = org["auth"].load_cfg()
    assert "refresh_token" not in cfg and cfg["запомнили"] is False
    # сессия умерла с access-токеном: обновлять нечем
    cfg["expires_at"] = time.time() - 1
    org["auth"].save_cfg(cfg)
    assert org["auth"].refresh() is False
    assert org["журнал"] == [("login", "u@x.ru", "p")]


def test_неверный_пароль_словами(org):
    class Отказ(Exception):
        status = 401
        detail = "неверный логин или пароль"

    org["отказ"]["login"] = Отказ()
    res = org["auth"].org_login("u@x.ru", "wrong")
    assert res["ok"] is False and res["error"] == "неверный логин или пароль"
    assert not org["auth"].load_cfg().get("access_token")


def test_org_не_заведён(org):
    class Отказ(Exception):
        status = 501
        detail = "организационный вход не заведён"

    org["отказ"]["login"] = Отказ()
    res = org["auth"].org_login("u@x.ru", "p")
    assert "не заведён" in res["error"]


def test_обновление_org_сессии(org):
    org["auth"].org_login("u@x.ru", "p")
    cfg = org["auth"].load_cfg()
    cfg["expires_at"] = time.time() - 1
    org["auth"].save_cfg(cfg)
    assert org["auth"].refresh() is True
    assert org["журнал"][-1] == ("refresh", "rt-1")
    cfg = org["auth"].load_cfg()
    assert cfg["refresh_token"] == "rt-2" and cfg["org"] is True


def test_обновление_мертвая_сессия(org):
    org["auth"].org_login("u@x.ru", "p")
    cfg = org["auth"].load_cfg()
    cfg["expires_at"] = time.time() - 1
    org["auth"].save_cfg(cfg)

    class Умерла(Exception):
        status = 401
        detail = "сессия истекла — войдите заново"

    org["отказ"]["refresh"] = Умерла()
    assert org["auth"].refresh() is False
    cfg = org["auth"].load_cfg()
    assert cfg["нужен_вход"] is True and "refresh_token" not in cfg


def test_обновление_офлайн_не_убивает(org):
    org["auth"].org_login("u@x.ru", "p")
    cfg = org["auth"].load_cfg()
    cfg["expires_at"] = time.time() - 1
    org["auth"].save_cfg(cfg)

    class НетСети(Exception):
        status = 0
        detail = "timeout"

    org["отказ"]["refresh"] = НетСети()
    assert org["auth"].refresh() is False
    cfg = org["auth"].load_cfg()
    assert cfg["refresh_token"] == "rt-1" and cfg["пауза_до"] > time.time()


def test_выход_отзывает_на_сервере(org):
    org["auth"].org_login("u@x.ru", "p")
    итог = org["auth"].logout()
    assert итог["отозван"] is True
    assert ("logout", "rt-1") in org["журнал"]
    cfg = org["auth"].load_cfg()
    assert "access_token" not in cfg and "org" not in cfg


def test_выход_офлайн_говорит_честно(org):
    org["auth"].org_login("u@x.ru", "p")

    class НетСети(Exception):
        pass

    org["отказ"]["logout"] = НетСети()
    итог = org["auth"].logout()
    assert итог["отозван"] is False and "связи" in итог["почему"]
    assert "access_token" not in org["auth"].load_cfg()


def test_pkce_ветка_не_сломана(org, monkeypatch):
    """Старый вход (PKCE) остался запасным: refresh идёт в Keycloak, не в платформу."""
    from desktop.sidecar import auth

    org["auth"].save_cfg({"access_token": "старый", "refresh_token": "рт-к",
                          "expires_at": 0})                     # без org-флага

    def _обмен(url, data):
        assert "/token" in url                                  # Keycloak, не платформа
        return {"access_token": _токен(CLAIMS), "refresh_token": "новый", "expires_in": 300}

    monkeypatch.setattr(auth, "_post_form", _обмен)
    assert auth.refresh() is True
    cfg = auth.load_cfg()
    assert cfg["refresh_token"] == "новый" and not cfg.get("org")
    assert all(з[0] != "refresh" for з in org["журнал"])


def test_продление_истёкшей_сессии_не_вешает_сайдкар(tmp_path, monkeypatch):
    """Регрессия 19.12 («после перезагрузки десктоп не загружается»).

    Настоящий `abop_client.org_refresh` шёл через `_заголовки()` → `auth.token()`. У истёкшего
    токена `token()` зовёт `refresh()`, а тот уже держит нерекурсивный замок обновления, — поток
    вставал навсегда, за ним вставал весь пул потоков сайдкара. Тесты с поддельным org_refresh
    этого не видели. Здесь проверяем живую цепочку: `auth.token()` → `refresh()` →
    `abop_client.org_refresh` → `_req` → `config.открыть`.
    """
    import threading

    from desktop.sidecar import abop_client, auth, config

    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "cfg.json")
    monkeypatch.setattr(config, "ensure_dirs", lambda: None)
    monkeypatch.setattr(config, "ABOP", "http://abop.test")
    auth.save_cfg({"org": True, "access_token": "истёкший", "refresh_token": "rt-1",
                   "expires_at": time.time() - 60, "запомнили": True})

    поймано = {}

    class _Ответ:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"access_token": _токен(CLAIMS), "refresh_token": "rt-2",
                               "expires_in": 300, "user": CLAIMS}).encode("utf-8")

    def _открыть(req, timeout):
        поймано["url"] = req.full_url
        поймано["auth"] = req.get_header("Authorization")
        return _Ответ()

    monkeypatch.setattr(config, "открыть", _открыть)
    итог = {}
    поток = threading.Thread(target=lambda: итог.setdefault("токен", auth.token()), daemon=True)
    поток.start()
    поток.join(3)
    assert not поток.is_alive(), "refresh() завис на замке обновления — сайдкар не отвечает"
    assert итог.get("токен") == _токен(CLAIMS)
    assert поймано["url"].endswith("/api/auth/refresh")
    # старый Bearer в продление не уезжает: ручка входа не требует авторизации
    assert поймано["auth"] is None
    assert auth.load_cfg()["refresh_token"] == "rt-2"

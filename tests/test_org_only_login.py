"""Один Keycloak на три поверхности (слово владельца 19.12: «перевести всех на кейлок АБОП»).

Организация заведена (ABOP_ORG_LOGIN) — платформа не пускает токены доп. доверенных realm
(курсовой Keycloak приложения), даже пока их JWKS ещё числятся в ABOP_EXTRA_JWKS: иначе десктоп
со старой запомненной сессией аккаунта приложения молча остаётся «вошедшим» чужой учёткой без
своей истории чатов (история привязана к sub учётки организации).

Токены подписываем настоящим RSA-ключом: верификация — RS256 по JWKS, HS256 она отбросит.
"""
from __future__ import annotations

import os

import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

os.environ["ABOP_DEV_AUTH"] = "1"

from server import deps  # noqa: E402

КУРС = "https://kc.example/realms/ai-product-engineer"
СВОЙ = "https://abop.example/realms/abop"
_КЛЮЧ = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_ЛИЧНЫЙ = _КЛЮЧ.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption())
_ОТКРЫТЫЙ = _КЛЮЧ.public_key()


class _КлиентJWKS:
    def get_signing_key_from_jwt(self, _токен):
        class Ключ:
            key = _ОТКРЫТЫЙ
        return Ключ()


class _Запрос:
    def __init__(self, токен: str) -> None:
        self.headers = {"Authorization": "Bearer " + токен}


def _токен(iss: str) -> str:
    return pyjwt.encode({"iss": iss, "sub": "2488b86b", "preferred_username": "mikhail",
                         "email": "mikhail@example.test", "name": "Mikhail Sokolov",
                         "realm_access": {"roles": ["manager"]}, "department": "management"},
                        _ЛИЧНЫЙ, algorithm="RS256")


@pytest.fixture()
def два_issuer(monkeypatch):
    monkeypatch.setenv("KEYCLOAK_JWKS_URI", СВОЙ + "/protocol/openid-connect/certs")
    monkeypatch.setenv("KEYCLOAK_ISSUER", СВОЙ)
    monkeypatch.setenv("KEYCLOAK_AUDIENCE", "")
    monkeypatch.setenv("ABOP_EXTRA_JWKS", КУРС + "|" + КУРС + "/protocol/openid-connect/certs")
    monkeypatch.delenv("ABOP_ORG_LOGIN", raising=False)
    monkeypatch.setattr(deps, "_client", lambda _url=None: _КлиентJWKS())
    deps._JWT_CACHE.clear()
    yield
    deps._JWT_CACHE.clear()


def test_без_организации_курсовой_токен_пускается(два_issuer):
    """Организации нет — как раньше: токен доп. realm верифицируется его JWKS и пускается."""
    ident = deps.личность(_Запрос(_токен(КУРС)))
    assert ident["sub"] == "2488b86b" and ident["name"] == "mikhail"


def test_с_организацией_курсовой_токен_не_пускается(два_issuer, monkeypatch):
    monkeypatch.setenv("ABOP_ORG_LOGIN", "abop")
    with pytest.raises(HTTPException) as отказ:
        deps.личность(_Запрос(_токен(КУРС)))
    assert отказ.value.status_code == 401
    assert "организации" in отказ.value.detail


def test_с_организацией_свой_токен_пускается(два_issuer, monkeypatch):
    monkeypatch.setenv("ABOP_ORG_LOGIN", "abop")
    ident = deps.личность(_Запрос(_токен(СВОЙ)))
    assert ident["sub"] == "2488b86b"


def test_личность_несёт_почту_и_имя(два_issuer):
    """Приветствие и «Личный кабинет» читают email/display из личности (claims realm abop)."""
    ident = deps.личность(_Запрос(_токен(СВОЙ)))
    assert ident["email"] == "mikhail@example.test"
    assert ident["display"] == "Mikhail Sokolov"
    assert ident["name"] == "mikhail", "name остаётся логином — на нём лежат именные сторы"
    пустая = deps._identity({"sub": "u", "preferred_username": "pm.manager"})
    assert пустая["email"] == "" and пустая["display"] == ""

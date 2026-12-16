# -*- coding: utf-8 -*-
"""Почта платформы (server/mail.py + ops/mailrelay): ручка теста доставки.

SMTP не поднимается — подменяется класс smtplib.SMTP с тем же контрактом:
проверяются конверт (From/To/Subject), платформенный каркас HTML и то, что
недоступный релей — {ok: false} словами, а не 500.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
for _k in ("KEYCLOAK_JWKS_URI", "KEYCLOAK_JWKS_INTERNAL", "ABOP_EXTRA_JWKS", "PG_DSN",
           "DATABASE_URL", "ABOP_PG_DSN", "KEYCLOAK_ADMIN_BASE"):
    os.environ.pop(_k, None)
os.environ.setdefault("ABOP_RUN_WORKERS", "0")
os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["KEYCLOAK_ISSUER"] = "http://kc.local/realms/abop"

from server import mail  # noqa: E402


class ФейкSMTP:
    """Контракт smtplib.SMTP, нужный mail.отправить: контекст + send_message."""

    посланные: list = []                       # атрибут класса — survives re-instantiation

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def send_message(self, m):
        ФейкSMTP.посланные.append(m)


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from server import web_api
    with TestClient(web_api.app) as c:
        yield c


@pytest.fixture()
def smtp(monkeypatch):
    ФейкSMTP.посланные = []
    monkeypatch.setattr(mail.smtplib, "SMTP", ФейкSMTP)


def test_письмо_конверт_и_каркас(smtp):
    ok, диагн = __import__("asyncio").run(
        mail.отправить("user@gmail.com", "Тема", "<p>тело</p>"))
    assert ok and диагн == ""
    m = ФейкSMTP.посланные[-1]
    assert m["From"] == f"ABOP <{mail.FROM}>"
    assert m["To"] == "user@gmail.com" and m["Subject"] == "Тема"
    html = m.get_payload()[1].get_content()      # альтернативная HTML-часть
    assert "ABOP" in html and "платформа инженерных агентов" in html
    assert mail._ЦВЕТ_АКЦЕНТА and "#17142b" in html     # фирменный хедер
    assert "<p>тело</p>" in html


def test_ревей_молчит_бизнес_не_падает(monkeypatch):
    """Релея нет — {ok: false} словами; исключение наружу не рвётся."""

    class Сломан:
        def __init__(self, *a, **kw):
            raise OSError("refused")

    monkeypatch.setattr(mail.smtplib, "SMTP", Сломан)
    ok, диагн = __import__("asyncio").run(
        mail.отправить("x@y.ru", "T", "<p>b</p>"))
    assert ok is False and "SMTP" in диагн


def test_админ_почта_проверки_422_и_доставка(client, smtp):
    assert client.post("/api/admin/mail/test", json={}).status_code == 422
    assert client.post("/api/admin/mail/test",
                       json={"to": "не-адрес"}).status_code == 422
    r = client.post("/api/admin/mail/test", json={"to": "owner@gmail.com"})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["diag"] == ""
    m = ФейкSMTP.посланные[-1]
    from email.header import decode_header, make_header
    тема = str(make_header(decode_header(m["Subject"])))      # RFC2047 в заголовках
    assert m["To"] == "owner@gmail.com" and "проверка доставки" in тема


def test_админ_почта_отказ_словами(client, monkeypatch):
    async def сломан(кому, тема, тело):
        return False, "SMTP 127.0.0.1:25: ConnectionRefusedError"
    monkeypatch.setattr(mail, "отправить", сломан)     # ручка берёт mail из sys.modules
    r = client.post("/api/admin/mail/test", json={"to": "a@b.ru"})
    assert r.status_code == 200 and r.json()["ok"] is False
    assert "SMTP" in r.json()["diag"]


def test_админ_отправка_письма_сервисом(client, smtp):
    """POST /api/admin/mail/send: бот шлёт коды сюда —DKIM и оформление на платформе.
    422 на пустое/длинное, 200 ок; тело НЕ пишется в аудит (только кому/тема)."""
    assert client.post("/api/admin/mail/send", json={}).status_code == 422
    assert client.post("/api/admin/mail/send",
                       json={"to": "x@y.ru", "subject": "т", "body_html": "<p>к</p>" * 5000}
                       ).status_code == 422
    r = client.post("/api/admin/mail/send", json={"to": "user@firma.ru", "subject": "Код",
                                                  "body_html": "<p>123456</p>"})
    assert r.status_code == 200 and r.json()["ok"] is True
    m = ФейкSMTP.посланные[-1]
    from email.header import decode_header, make_header
    тема = str(make_header(decode_header(m["Subject"])))
    assert m["To"] == "user@firma.ru" and "Код" in тема
    html = m.get_payload()[1].get_content()
    assert "<p>123456</p>" in html and "ABOP" in html

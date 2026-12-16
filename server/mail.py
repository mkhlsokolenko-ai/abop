# -*- coding: utf-8 -*-
"""Отправка писем платформы через релей на server-1 (ops/mailrelay).

Релей — postfix + DKIM на `127.0.0.1:25` (host-network, без аутентификации: доступ
только из mynetworks). Отсюда платформа (и будущий бот онбординга) шлёт письма
в «платформенном оформлении»: единый каркас с хедером ABOP, тело — caller.

Письмо УХОДИТ, даже если релея нет — это инфраструктурная деградация, а не ошибка
бизнес-логики: `отправить` возвращает результат, caller решает, молчать или тостить.

Env:
  ABOP_SMTP_HOST   127.0.0.1
  ABOP_SMTP_PORT   25
  ABOP_MAIL_FROM   no-reply@engineer-ai.pro
"""
from __future__ import annotations

import asyncio
import os
import smtplib
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

HOST = os.getenv("ABOP_SMTP_HOST", "127.0.0.1")
PORT = int(os.getenv("ABOP_SMTP_PORT", "25"))
FROM = os.getenv("ABOP_MAIL_FROM", "no-reply@engineer-ai.pro")

# фирменный акцент платформы (#6366f1 в webapp) + тёмная шапка десктопа
_ЦВЕТ_АКЦЕНТА = "#6366f1"
_ЦВЕТ_ХЕДЕРА = "#17142b"

_КАРКАС = """<!doctype html><html><body style="margin:0;padding:0;background:#f1f2f6">
<div style="max-width:560px;margin:24px auto;font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif">
  <div style="background:{header};border-radius:12px 12px 0 0;padding:20px 24px">
    <span style="color:#fff;font-size:15px;font-weight:700;letter-spacing:.06em">ABOP</span>
    <span style="color:#a5a3c4;font-size:12px;margin-left:10px">платформа инженерных агентов</span>
  </div>
  <div style="background:#fff;border-radius:0 0 12px 12px;padding:28px 24px;color:#2c3040;font-size:14px;line-height:1.6">
    {body}
  </div>
  <div style="color:#8a8fa3;font-size:11px;padding:12px 4px;text-align:center">
    Это автоматическое письмо платформы ABOP. Отвечать на него не нужно.
  </div>
</div></body></html>"""


def письмо(кому: str, тема: str, тело_html: str) -> EmailMessage:
    """Собрать письмо в платформенном оформлении (тема + каркас вокруг тела)."""
    m = EmailMessage()
    m["From"] = f"ABOP <{FROM}>"
    m["To"] = кому
    m["Subject"] = тема
    m["Date"] = formatdate(localtime=False)
    m["Message-ID"] = make_msgid(domain=FROM.rsplit("@", 1)[-1])
    m.set_content("Включите HTML-режим, чтобы прочитать письмо ABOP.")
    m.add_alternative(_КАРКАС.format(header=_ЦВЕТ_ХЕДЕРА, body=тело_html), subtype="html")
    return m


async def отправить(кому: str, тема: str, тело_html: str) -> tuple[bool, str]:
    """Положить письмо в релей. `[ok, диагн]`; ошибки сети — словами, без стека."""
    m = письмо(кому, тема, тело_html)
    try:
        def _слать() -> None:
            with smtplib.SMTP(HOST, PORT, timeout=15) as s:
                s.send_message(m)
        await asyncio.to_thread(_слать)
        return True, ""
    except Exception as exc:                                   # релей недоступен — не 500
        return False, f"SMTP {HOST}:{PORT}: {exc.__class__.__name__}"

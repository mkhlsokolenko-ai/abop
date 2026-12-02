# -*- coding: utf-8 -*-
"""Тул веб-запроса (каталог ADR-101). Контракт единый: вход JSON в stdin, выход JSON в stdout.

Периметр держит НЕ этот код, а раннер (ADR-102, срез 4): запись тулa несёт сеть:true и
список доменов, per-call squid пускает только их, прямой egress DOCKER-USER режет. Здесь
только честный HTTP: схема http/https, редиректы разрешены (squid всё равно держит домены),
тело в ответе обрезано, полное — файлом в out/.

    вход: {"метод"?: "GET", "url": "https://www.cbr-xml-daily.ru/daily_json.js",
           "заголовки"?: {...}, "параметры"?: {...}, "тело"?: "..."}
    → {"статус": 200, "тип": "application/json", "байт": 1234, "тело": "...до 64КБ...",
       "ответ": "out/ответ.json"}
"""
import json
import mimetypes
import os
import sys

import httpx

d = json.load(sys.stdin)
метод = str(d.get("метод") or "GET").upper()
url = str(d.get("url") or "").strip()
if метод not in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"):
    print(json.dumps({"ошибка": f"метод {метод} не поддерживается"}, ensure_ascii=False))
    sys.exit(0)
if not (url.startswith("http://") or url.startswith("https://")):
    print(json.dumps({"ошибка": "url: только http/https"}, ensure_ascii=False))
    sys.exit(0)

заголовки = {str(k): str(v) for k, v in (d.get("заголовки") or {}).items()}
if "User-Agent" not in заголовки:
    заголовки["User-Agent"] = "ABOP-toolbox-web/1"

try:
    with httpx.Client(timeout=30, follow_redirects=True, max_redirects=5) as cli:
        r = cli.request(метод, url, headers=заголовки,
                        params={str(k): str(v) for k, v in (d.get("параметры") or {}).items()} or None,
                        content=(str(d.get("тело")) if d.get("тело") is not None else None))
except httpx.TooManyRedirects:
    print(json.dumps({"ошибка": "слишком много перенаправлений"}, ensure_ascii=False))
    sys.exit(0)
except Exception as ex:  # noqa: BLE001 — сеть наружу и падает по-разному, причина важнее типа
    print(json.dumps({"ошибка": f"{type(ex).__name__}: {str(ex)[:250]}"}, ensure_ascii=False))
    sys.exit(0)

тип = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
расширение = mimetypes.guess_extension(тип) or ".txt"
if расширение == ".jpe":
    расширение = ".jpg"
try:
    os.makedirs("out", exist_ok=True)
    путь = f"out/ответ{расширение}"
    with open(путь, "wb") as f:
        f.write(r.content)
except Exception as ex:  # noqa: BLE001 — ответ без файла лучше, чем никакой
    путь = f"файл не сохранён: {str(ex)[:120]}"

print(json.dumps({"статус": r.status_code, "тип": тип or None, "байт": len(r.content),
                  "тело": r.text[:65536], "финальный_url": str(r.url), "ответ": путь}, ensure_ascii=False))

"""Ночной автопуш RunMetrics в LUDA (SDD §4-bis; окно = сутки — решение владельца 12.12).

Кто кому: ABOP (host-net) → консоль LUDA (server-1, `127.0.0.1:8810/api/run-metrics/ingest`).
Транспорт — JWT: клиент `abop-seam` в realm `luda` Keycloak (client_credentials), сервис-аккаунт
одобрен в approvals.json LUDA (роль auditor) — зеркально шву LUDA→ABOP (клиент `luda-seam`
realm `abop`). Включается env: LUDA_INGEST_URL + LUDA_TOKEN_URL + LUDA_SEAM_CLIENT_ID +
LUDA_SEAM_SECRET; нет любого — петля молчит (стенд без шва не шумит и не падает).

Окно закрывается в 03:00 МСК: сутки закончились, журнал прогонов дня полон, консоль видит
факт к утру. Повтор прохода тем же окном добавит запись в историю приёмов LUDA — приём
идемпотентен по смыслу (агрегаты), дубль в истории читается как повтор доставки.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as _dt
import json
import os

_КРОН_ЧАС = 3   # МСК
_МСК = _dt.timezone(_dt.timedelta(hours=3))

_кэш_токена: dict = {}


def _cfg() -> dict:
    return {"url": os.getenv("LUDA_INGEST_URL", ""),
            "token_url": os.getenv("LUDA_TOKEN_URL", ""),
            "cid": os.getenv("LUDA_SEAM_CLIENT_ID", ""),
            "secret": os.getenv("LUDA_SEAM_SECRET", "")}


def включён() -> bool:
    c = _cfg()
    return bool(c["url"] and c["token_url"] and c["cid"] and c["secret"])


def _токен() -> tuple[str, str | None]:
    """JWT из client_credentials realm luda; кэш до exp-60с — ночной проход не ходит за токеном дважды."""
    import time

    import httpx

    c = _cfg()
    if _кэш_токена.get("token") and _кэш_токена.get("exp", 0) > time.time() + 60:
        return _кэш_токена["token"], None
    try:
        r = httpx.post(c["token_url"], data={"grant_type": "client_credentials",
                                             "client_id": c["cid"], "client_secret": c["secret"]},
                       timeout=10.0)
    except Exception as e:  # noqa: BLE001 — недоступность Keycloak не роняет цикл
        return None, f"Keycloak недоступен: {e}"
    if r.status_code != 200:
        return None, f"Keycloak HTTP {r.status_code} — проверь секрет шва"
    токен = r.json().get("access_token")
    if not токен:
        return None, "Keycloak не дал access_token"
    try:
        p = токен.split(".")[1]
        p += "=" * (-len(p) % 4)
        exp = json.loads(base64.urlsafe_b64decode(p)).get("exp")
    except Exception:  # noqa: BLE001 — кривой exp: живём 60с и перезапросим
        exp = None
    _кэш_токена.update(token=токен, exp=float(exp) if exp else time.time() + 60)
    return токен, None


def _окно_вчера(now: _dt.datetime | None = None) -> dict[str, str]:
    """Сутки, которые закрываем: вчера целиком (from = to)."""
    день = (now or _dt.datetime.now(_МСК)).astimezone(_МСК).date() - _dt.timedelta(days=1)
    s = день.isoformat()
    return {"from": s, "to": s}


def _секунд_до_часа(час: int) -> float:
    сейчас = _dt.datetime.now(_МСК)
    цель = сейчас.replace(hour=час, minute=0, second=0, microsecond=0)
    if цель <= сейчас:
        цель += _dt.timedelta(days=1)
    return max(1.0, (цель - сейчас).total_seconds())


async def _отправить(бандл: dict) -> dict:
    import httpx

    токен, нет = _токен()
    if нет:
        return {"accepted": False, "error": нет}
    try:
        async with httpx.AsyncClient() as cl:
            r = await cl.post(_cfg()["url"], json=бандл,
                              headers={"Authorization": f"Bearer {токен}"}, timeout=15.0)
    except Exception as e:  # noqa: BLE001
        return {"accepted": False, "error": f"LUDA недоступна: {e}"}
    try:
        тело = r.json()
    except ValueError:
        тело = {"errors": [f"не-JSON (HTTP {r.status_code})"]}
    return {"accepted": r.status_code in (200, 201) and тело.get("accepted") is not False,
            "status": r.status_code, "ingest": тело}


async def push_once(now: _dt.datetime | None = None) -> dict:
    """Один проход: каждый контракт с baseline → бандл вчерашнего окна → POST в LUDA.

    Контракт без baseline пропускается молча (публиковать нечего), ошибка одного контракта
    не роняет проход. Возврат — для журнала и тестов.
    """
    from . import contract_store
    from .observability import log_event
    from .run_metrics_emit import emit

    if not включён():
        return {"pushed": 0, "skipped": "env шва не задан"}
    окно = _окно_вчера(now)
    out: dict = {"window": окно, "ok": [], "errors": [], "no_baseline": 0}
    for cs in await contract_store.list_all(limit=100):
        aid = str(cs.get("audit_id") or "")
        if not aid:
            continue
        try:
            бандл = await emit(aid, окно)
        except Exception as e:  # noqa: BLE001
            out["errors"].append({"audit_id": aid, "stage": "emit", "error": str(e)[:200]})
            continue
        if бандл is None:
            out["no_baseline"] += 1
            continue
        res = await _отправить(бандл)
        # сирота = LUDA не знает аудит (§4-bis.4): старые демо-контракты. Не ошибка прохода —
        # каждую ночь их девать в warning значит глушить сигнал настоящих сбоев (решение 12.12).
        ошибки = ((res.get("ingest") or {}).get("errors") or [])
        if res.get("accepted"):
            out["ok"].append({"audit_id": aid, **res})
        elif ошибки and all("в LUDA не найден" in str(e) for e in ошибки):
            out.setdefault("orphans", []).append({"audit_id": aid})
        else:
            out["errors"].append({"audit_id": aid, **res})
    out["pushed"] = len(out["ok"])
    log_event("info" if not out["errors"] else "warning", "run_metrics.push",
              window=окно, pushed=out["pushed"], no_baseline=out["no_baseline"],
              orphans=len(out.get("orphans", [])), errors=len(out["errors"]))
    return out


async def push_loop() -> None:
    """Фоновый цикл (запускается в lifespan web_api): до 03:00 МСК → проход → сутки сна."""
    from .observability import log_event

    if not включён():
        log_event("info", "run_metrics.push_loop", enabled=False,
                  reason="env шва не задан — автопуш выключен")
        return
    while True:
        try:
            await asyncio.sleep(_секунд_до_часа(_КРОН_ЧАС))
            await push_once()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — петля не роняет процесс
            log_event("warning", "run_metrics.push_loop_error", error=str(e)[:200])
        await asyncio.sleep(24 * 3600)

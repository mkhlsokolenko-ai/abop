# -*- coding: utf-8 -*-
"""Шлюзы и OAuth-клиенты MCP (§5.12–5.13, мокап scr-mcpgw «Шлюзы»).

* Шлюз — endpoint `/mcp/{id}` поверх утверждённых серверов реестра (сборка и монтаж —
  `mcp_server.собрать_шлюз/смонтировать_шлюз`). Стор — admin_config `mcpGateways`:
  это конфигурация инсталляции, не данные арендатора. Права: видеть шлюзы — все (свой
  отдел; manager+ видит все — это экран настройки), создавать — manager+ для СВОЕГО
  отдела (общий/чужой — admin), настройки витрины — admin.
* OAuth-клиенты (§5.13) — Keycloak-клиенты realm abop через kc_admin: headless-клиент
  берёт client_credentials-токен и зовёт шлюз тем же Bearer-путём, что человек. Клиент —
  сервис-аккаунт (шаг 4 прав, G8): отдел-владелец, уровень лестницы не выше создателя и
  никогда admin, срок ≤ 365 дней; прежде клиент получал роли создателя целиком — вместе
  с admin и областью «*». Секрет и токен показываются один раз: повторного показа нет.

Секрет в ответе создания — единственный показ; токен можно перевыпускать (это вход,
не пароль). Имена параметров пути — латиницей (канон routes/channels.py).
"""
from __future__ import annotations

import re
import secrets
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import admin_store, audit_store, kc_admin, mcp_server
from ..deps import _LEVELS, require_level, user, уровень_не_ниже

router = APIRouter()

_ИМЯ = re.compile(r"^[\w\- а-яёА-ЯЁ.]{2,120}$")
ТИРЫ = ("S", "M", "L")


def _кто(u: dict) -> str:
    return str(u.get("name") or u.get("sub") or "dev")


async def поднять_все(app) -> int:
    """Поднять сохранённые шлюзы на старте (web_api._startup). Живёт в роутах, не в
    mcp_server: стор читается здесь — mcp_server хранит только монтаж/сборку, и его
    AST-сторож «в сторы сам не ходит» остаётся честным. 0 — MCP выключен."""
    if not mcp_server.включён():
        return 0
    поднято = 0
    for шлюз in await _шлюзы():
        if await mcp_server.смонтировать_шлюз(app, шлюз):
            поднято += 1
    return поднято


async def _шлюзы() -> list[dict]:
    return list((await admin_store.all()).get("mcpGateways") or [])


async def _настройки() -> dict:
    конф = (await admin_store.all()).get("mcpGwSettings") or {}
    return {"default_tier": str(конф.get("default_tier") or "M").upper(),
            "catalog": конф.get("catalog") is not False}


@router.get("/api/mcp/gateways")
async def gateways(u: dict = Depends(user)) -> dict:
    """Шлюзы с видимостью по отделу + настройки витрины. analyst видит свой отдел
    (куда ходят его агенты), manager+ — все: это экран настройки."""
    все = await _шлюзы()
    отдел = str(u.get("department") or "")
    if not уровень_не_ниже(u, "manager"):
        # «*» — общий шлюз организации; шлюз без отдела (`""`) — только admin (fail-closed, 17.12)
        видимые = {"*", отдел} if отдел else {"*"}
        все = [ш for ш in все if str(ш.get("department") or "") in видимые]
    return {"gateways": все, "settings": await _настройки(),
            "mcp_enabled": mcp_server.включён(), "department": отдел}


@router.post("/api/mcp/gateways")
async def gateway_create(body: dict, u: dict = Depends(user), request: Request = None) -> dict:
    """Создать шлюз: endpoint монтируется сразу, без рестарта. manager — для своего
    отдела, admin — для любого. Тир S — шлюз чтения (вызовы запрещены в mcp_tool)."""
    require_level(u, "manager")
    имя = str((body or {}).get("name") or "").strip()
    if not _ИМЯ.match(имя):
        raise HTTPException(422, "имя шлюза: 2–120 символов")
    свой = str(u.get("department") or "")
    отдел = str((body or {}).get("department") or "").strip() or свой
    if not отдел:
        raise HTTPException(422, "укажите department: у менеджера без отдела шлюз не заводится")
    if отдел != свой and not уровень_не_ниже(u, "admin"):
        raise HTTPException(403, "шлюз для чужого отдела заводит только admin")
    тир = str((body or {}).get("tier") or "").upper()
    if тир not in ТИРЫ:
        тир = (await _настройки())["default_tier"]
    все = await _шлюзы()
    if any(str(ш.get("name") or "").strip().lower() == имя.lower() for ш in все):
        raise HTTPException(409, "шлюз с таким именем уже есть")
    gid = "gw-" + secrets.token_hex(4)
    шлюз = {"id": gid, "name": имя, "department": отдел, "tier": тир,
            "created": datetime.now().isoformat(timespec="seconds"),
            "createdBy": _кто(u)}
    все.append(шлюз)
    await admin_store.save("mcpGateways", все, editor=_кто(u))
    mounted = await mcp_server.смонтировать_шлюз(request.app, шлюз) if request else False
    await audit_store.record(_кто(u), "mcp.gateway.create", gid,
                             {"name": имя, "department": отдел, "tier": тир, "mounted": mounted},
                             severity="warn")
    return {"gateway": шлюз, "mounted": mounted}


async def создать_для_семьи(app, fid: str, title: str, кто: str) -> dict | None:
    """Автоподъём шлюза при создании семьи (§5.14 фаза 3, слово владельца): у отдела сразу
    есть свой `/mcp/<gid>` — не «заведите потом», а работающий вход. Дедуп по department:
    у семьи один шлюз; пересоздание семьи ничего не плодит. MCP выключен — честный None."""
    if not mcp_server.включён():
        return None
    все = await _шлюзы()
    if any(str(ш.get("department") or "") == fid for ш in все):
        return None
    имя = ("Шлюз " + str(title or fid)).strip()[:120]
    if not _ИМЯ.match(имя):
        имя = "Шлюз семьи " + fid
    gid = "gw-" + secrets.token_hex(4)
    тир = (await _настройки())["default_tier"]
    шлюз = {"id": gid, "name": имя, "department": fid, "tier": тир,
            "created": datetime.now().isoformat(timespec="seconds"),
            "createdBy": кто, "auto": "family"}
    все.append(шлюз)
    await admin_store.save("mcpGateways", все, editor=кто)
    mounted = await mcp_server.смонтировать_шлюз(app, шлюз) if app else False
    await audit_store.record(кто, "mcp.gateway.auto", gid,
                             {"family": fid, "name": имя, "mounted": mounted}, severity="warn")
    return {"gateway": шлюз, "mounted": mounted}


@router.delete("/api/mcp/gateways/{gid}")
async def gateway_delete(gid: str, u: dict = Depends(user), request: Request = None) -> dict:
    """Снять шлюз: endpoint гаснет немедленно, карточка уходит из стора. Свой отдел —
    manager, чужой — admin. Соединения живого шлюза закрываются с ним."""
    require_level(u, "manager")
    все = await _шлюзы()
    шлюз = next((ш for ш in все if str(ш.get("id")) == gid), None)
    if not шлюз:
        raise HTTPException(404, "нет такого шлюза")
    отдел_ш = str(шлюз.get("department") or "")
    if отдел_ш == "":
        if not уровень_не_ниже(u, "admin"):
            raise HTTPException(403, "шлюз без отдела снимает только admin")
    elif (отдел_ш != "*" and отдел_ш != str(u.get("department") or "")
            and not уровень_не_ниже(u, "admin")):
        raise HTTPException(403, "чужой шлюз снимает только admin")
    await admin_store.save("mcpGateways", [ш for ш in все if str(ш.get("id")) != gid],
                           editor=_кто(u))
    if request:
        await mcp_server.размонтировать_шлюз(request.app, gid)
    await audit_store.record(_кто(u), "mcp.gateway.delete", gid,
                             {"name": шлюз.get("name")}, severity="warn")
    return {"ok": True}


@router.put("/api/mcp/gateways/{gid}/tools")
async def gateway_tools(gid: str, body: dict, u: dict = Depends(user), request: Request = None) -> dict:
    """Привязки тулов к шлюзу (решение владельца 11.12) с явными режимами (Д3, фокус-план).

    `tools_mode` не задан — прежняя семантика: непустой список = нарезка (vitрина точна до
    тула), пустой = сброс к наследованию всего отдела.
    `tools_mode: "selected"` — «только выбранные»: НОЛЬ выбранных = ноль доступных, не
    возврат к отделу — снятие галочки не расширяет доступ.
    `tools_mode: "all"` — «все, включая новые»: привязки стираются, новый тул реестра
    становится виден шлюзу без правки.
    Привязать можно только тул утверждённого сервера, открытого отделу шлюза: чужой и
    неутверждённый для шлюза не существует. Смена — живой перемонт endpoint без рестарта."""
    require_level(u, "manager")
    все = await _шлюзы()
    шлюз = next((ш for ш in все if str(ш.get("id")) == gid), None)
    if not шлюз:
        raise HTTPException(404, "нет такого шлюза")
    отдел = str(шлюз.get("department") or "")
    if отдел == "":
        if not уровень_не_ниже(u, "admin"):
            raise HTTPException(403, "инструменты шлюза без отдела настраивает только admin")
    elif отдел != "*" and отдел != str(u.get("department") or "") and not уровень_не_ниже(u, "admin"):
        raise HTTPException(403, "инструменты чужого шлюза настраивает admin")
    режим = str((body or {}).get("tools_mode") or "").strip()
    if режим not in ("", "all", "selected"):
        raise HTTPException(422, 'tools_mode: "all" (все, включая новые) или "selected" (только выбранные)')
    сырые = (body or {}).get("tools")
    if сырые is not None and not isinstance(сырые, list):
        raise HTTPException(422, "tools: список {server, tool}")
    пары: list[dict] = []
    if сырые:
        from .. import mcp_registry
        реестр = {str(с.get("id") or ""): с for с in await mcp_registry.all()
                  if str(с.get("status") or "") == "approved"}
        for п in сырые:
            if not isinstance(п, dict):
                raise HTTPException(422, "каждая привязка: {server, tool}")
            с = str(п.get("server") or "").strip()
            т = str(п.get("tool") or "").strip()
            if not с or not т:
                raise HTTPException(422, "привязка без сервера или тула")
            карточка = реестр.get(с)
            # тот же гейт, что на вызове: неутверждённый/чужой неотличим от несуществующего
            if not карточка or not mcp_registry._ключ_видимости(карточка, отдел):
                raise HTTPException(422, "сервер " + с + " недоступен для отдела " + (отдел or "все") + " (не утверждён или закрыт scope)")
            тулы = {str(t.get("name") or "") for t in (карточка.get("tools") or [])}
            if т not in тулы:
                raise HTTPException(422, f"тула «{т}» нет на сервере «{с}» (список — после discover)")
            пары.append({"server": с, "tool": т})
    шлюз = dict(шлюз)
    if режим == "all":
        шлюз.pop("tools", None)
        шлюз.pop("tools_mode", None)
    elif режим == "selected":
        # осознанный ноль: пустой список в этом режиме — доступ закрыт, а не «весь отдел»
        шлюз["tools_mode"] = "selected"
        шлюз["tools"] = пары
    elif пары:
        # режим не назван, но нарезка задана — это и есть «только выбранные» (совместимость)
        шлюз["tools"] = пары
        шлюз["tools_mode"] = "selected"
    else:
        шлюз.pop("tools", None)
        шлюз.pop("tools_mode", None)   # сброс к наследованию всего отдела
    await admin_store.save("mcpGateways", [ш if str(ш.get("id")) != gid else шлюз for ш in все],
                           editor=_кто(u))
    if request and mcp_server.включён():
        await mcp_server.размонтировать_шлюз(request.app, gid)
        await mcp_server.смонтировать_шлюз(request.app, шлюз)
    выбранный_режим = str(шлюз.get("tools_mode") or "all")
    await audit_store.record(_кто(u), "mcp.bind" if выбранный_режим == "selected" else "mcp.unbind",
                             gid, {"tools": пары, "tools_mode": выбранный_режим,
                                   "department": отдел}, severity="warn")
    return {"gateway": шлюз, "tools_mode": выбранный_режим,
            "наследует_отдел": выбранный_режим != "selected",
            "note": ("" if выбранный_режим == "selected" else
                     "режим «все, включая новые»: привязок нет, витрина следует отделу")}




@router.get("/api/mcp/gateways/{gid}/journal")
async def gateway_journal(gid: str, u: dict = Depends(user)) -> dict:
    """Журнал вызовов шлюза (кольцевой буфер процесса): кто, какой тул, разрешено/отказ.
    Витрина для экрана настройки; полный след — observability (mcp.gateway.*)."""
    все = await _шлюзы()
    шлюз = next((ш for ш in все if str(ш.get("id")) == gid), None)
    if not шлюз:
        raise HTTPException(404, "нет такого шлюза")
    отдел = str(шлюз.get("department") or "")
    if отдел == "":
        if not уровень_не_ниже(u, "manager"):
            raise HTTPException(403, "журнал шлюза без отдела — manager+")
    elif (отдел != "*" and отдел != str(u.get("department") or "")
            and not уровень_не_ниже(u, "manager")):
        raise HTTPException(403, "журнал чужого шлюза — manager+")
    return {"gateway": gid, "journal": mcp_server.журнал_шлюза(gid)}


@router.put("/api/mcp/gw-settings")
async def gw_settings(body: dict, u: dict = Depends(user)) -> dict:
    """Настройки витрины шлюзов: тир по умолчанию для новых шлюзов и «Каталог MCP»
    (выключенный каталог прячет опцию каталога в мастере заявки сервера). admin."""
    require_level(u, "admin")
    тир = str((body or {}).get("default_tier") or "").upper()
    if тир and тир not in ТИРЫ:
        raise HTTPException(422, "тир: S, M или L")
    тек = await _настройки()
    if тир:
        тек["default_tier"] = тир
    if "catalog" in (body or {}):
        тек["catalog"] = bool((body or {}).get("catalog"))
    await admin_store.save("mcpGwSettings", тек, editor=_кто(u))
    await audit_store.record(_кто(u), "mcp.gw_settings", "mcpGwSettings", тек)
    return тек


# ── OAuth-клиенты (§5.13): Keycloak realm abop, kc_admin — единственный выход в сеть ───────

def _не_настроен() -> HTTPException:
    return HTTPException(501, "KC_ADMIN_PASS не задан — OAuth-клиенты недоступны")


async def _клиенты_kc() -> list[dict]:
    """Клиенты realm abop c префиксом mcp- (наши headless-клиенты): посторонние
    служебные клиенты Keycloak в витрине не нужны."""
    if not kc_admin.configured():
        raise _не_настроен()
    r = await kc_admin.call("GET", f"/admin/realms/{kc_admin.realm()}/clients",
                            params={"max": 200})
    if r.status != 200:
        raise HTTPException(502, "Keycloak: не удалось получить клиентов")
    return [c for c in (r.body or []) if str(c.get("clientId") or "").startswith("mcp-")]


@router.get("/api/mcp/clients")
async def clients(u: dict = Depends(user)) -> dict:
    """OAuth-клиенты шлюза: clientId, состояние, отдел, уровень и срок аккаунта. manager+
    (витрина аутентификации). Отдел и срок — атрибуты сервис-аккаунта в realm (G8)."""
    require_level(u, "manager")
    from ..rights import subjects
    try:
        записи = {s.get("client_id"): s for s in await subjects.services()}
    except Exception:  # noqa: BLE001 — витрина открывается и без отдела/срока
        записи = {}
    ряды = []
    for c in await _клиенты_kc():
        rec = записи.get(str(c.get("clientId") or "")) or {}
        ряды.append({"client_id": c.get("clientId"), "enabled": bool(c.get("enabled", True)),
                     "description": str(c.get("description") or "")[:200],
                     "department": rec.get("dept_id") or "", "level": rec.get("level") or "",
                     "till": rec.get("until") or ""})
    return {"clients": ряды, "realm": kc_admin.realm()}


КЛИЕНТ_ПРЕФИКС = "mcp-"
СРОК_КЛИЕНТА_МАКС = 365     # дней: дольше сервис-аккаунт не живёт (слово владельца 18.12, шаг 4 прав G8)
_МАППЕР_ОТДЕЛА = {"name": "department", "protocol": "openid-connect",
                  "protocolMapper": "oidc-usermodel-attribute-mapper",
                  # тот же маппер, что у клиента abop-web: атрибут пользователя department → claim токена
                  "config": {"user.attribute": "department", "claim.name": "department",
                             "jsonType.label": "String", "multivalued": "true",
                             "id.token.claim": "true", "access.token.claim": "true",
                             "userinfo.token.claim": "true"}}


def _срок_клиента(body: dict) -> str:
    """Срок аккаунта → ISO-дата. Обязателен (лестница 30·90·180·365), не длиннее года.
    Принимает {days} | {date} | число дней | 'YYYY-MM-DD'."""
    т = (body or {}).get("till") if (body or {}).get("till") is not None else (body or {}).get("days")
    if isinstance(т, bool) or т in (None, "", {}):
        raise HTTPException(422, "укажите срок: {days: 30|90|180|365} или {date: 'YYYY-MM-DD'}")
    if isinstance(т, dict):
        т = т.get("days") if т.get("days") else т.get("date")
    if isinstance(т, (int, float)):
        дней = int(т)
        if дней < 1 or дней > СРОК_КЛИЕНТА_МАКС:
            raise HTTPException(422, f"срок аккаунта: 1–{СРОК_КЛИЕНТА_МАКС} дней")
        return (date.today() + timedelta(days=дней)).isoformat()
    try:
        до = date.fromisoformat(str(т).strip()[:10])
    except ValueError:
        raise HTTPException(422, "срок не понят: {days: N} или {date: 'YYYY-MM-DD'}")
    if not (1 <= (до - date.today()).days <= СРОК_КЛИЕНТА_МАКС):
        raise HTTPException(422, f"срок аккаунта: от 1 до {СРОК_КЛИЕНТА_МАКС} дней")
    return до.isoformat()


@router.post("/api/mcp/clients")
async def client_create(body: dict, u: dict = Depends(user)) -> dict:
    """Завести headless-клиента шлюза — сервис-аккаунт (шаг 4 прав, G8): отдел-владелец, уровень
    лестницы не выше создателя и никогда admin, срок ≤ 365 дней. Прежде клиент получал РОЛИ
    СОЗДАТЕЛЯ целиком (вместе с admin и областью «*») — так больше не делается. Секрет
    показывается ЗДЕСЬ единственный раз — дальше только токены."""
    from ..rights import subjects
    require_level(u, "admin")
    имя = str((body or {}).get("name") or "").strip()
    if not re.match(r"^[\w\-\.]{2,64}$", имя):
        raise HTTPException(422, "имя клиента: латиница/цифры/тире/точка, 2–64 символа")
    cid = КЛИЕНТ_ПРЕФИКС + имя.lower()
    if any(c.get("clientId") == cid for c in await _клиенты_kc()):
        raise HTTPException(409, "клиент с таким именем уже есть")
    # Отдел-владелец обязателен: по умолчанию — отдел создателя; у admin область «*», он называет
    # отдел явно. Отдел — только из реестра, никогда из «*».
    отдел = str((body or {}).get("department") or "").strip() or str(u.get("department") or "")
    if отдел in ("", "*"):
        raise HTTPException(422, "укажите department: у клиента обязан быть отдел-владелец (id отдела из реестра)")
    if await subjects.department(отдел) is None:
        raise HTTPException(422, f"отдела «{отдел}» нет в реестре")
    уровень = str((body or {}).get("level") or "analyst").strip().lower()
    if уровень not in _LEVELS[:-1]:
        raise HTTPException(422, "level: analyst | manager | support — клиент не бывает admin")
    if _LEVELS.index(уровень) > _LEVELS.index(str(u.get("level") or "analyst")):
        raise HTTPException(422, f"уровень клиента не выше создателя (у вас {u.get('level')})")
    срок = _срок_клиента(body)
    секрет = "sk-" + secrets.token_urlsafe(24)
    payload = {"clientId": cid, "enabled": True, "protocol": "openid-connect",
               "publicClient": False, "standardFlowEnabled": False,
               "serviceAccountsEnabled": True, "secret": секрет,
               "description": f"ABOP MCP headless · отдел {отдел} · уровень {уровень} · до {срок}"}
    r = await kc_admin.call("POST", f"/admin/realms/{kc_admin.realm()}/clients", json=payload)
    if r.status not in (200, 201):
        raise HTTPException(502, f"Keycloak: клиент не создан (HTTP {r.status})")
    try:
        await настроить_клиента(cid, отдел=отдел, уровень=уровень, срок=срок,
                                кто=_кто(u), кто_sub=str(u.get("sub") or ""))
    except Exception:  # noqa: BLE001 — недонастроенный клиент = аккаунт без отдела и срока: убираем целиком
        kid = await _id_клиента(cid)
        if kid:
            await kc_admin.call("DELETE", f"/admin/realms/{kc_admin.realm()}/clients/{kid}")
        raise HTTPException(502, "Keycloak: клиент не настроен (отдел, срок, роль) — удалён, повторите")
    await audit_store.record(_кто(u), "mcp.client.create", cid,
                             {"department": отдел, "level": уровень, "till": срок,
                              "created_by_sub": str(u.get("sub") or "")}, severity="warn")
    return {"client_id": cid, "secret": секрет, "department": отдел, "level": уровень, "till": срок,
            "note": "секрет показан единственный раз; перевыпуск — пересоздать клиента"}


async def _id_клиента(cid: str) -> str | None:
    r = await kc_admin.call("GET", f"/admin/realms/{kc_admin.realm()}/clients", params={"clientId": cid})
    if r.status != 200 or not (r.body or []):
        return None
    return str((r.body[0] or {}).get("id") or "") or None


async def настроить_клиента(cid: str, *, отдел: str, уровень: str, срок: str, кто: str, кто_sub: str) -> None:
    """Сервис-аккаунт клиента под G8: маппер отдела в токен (как у abop-web), атрибуты пользователя —
    отдел-владелец, кто завёл, срок — и одна ступень лестницы ролью. Бросает RuntimeError, если
    Keycloak не сделал хоть один шаг: вызывающий убирает клиента целиком."""
    realm = kc_admin.realm()
    kid = await _id_клиента(cid)
    if not kid:
        raise RuntimeError("клиент не читается после создания")
    r = await kc_admin.call("POST", f"/admin/realms/{realm}/clients/{kid}/protocol-mappers/models",
                            json=_МАППЕР_ОТДЕЛА)
    if r.status not in (200, 201):
        raise RuntimeError(f"маппер отдела не создан (HTTP {r.status})")
    rr = await kc_admin.call("GET", f"/admin/realms/{realm}/clients/{kid}/service-account-user")
    uid = str((rr.body or {}).get("id") or "") if rr.status == 200 else ""
    if not uid:
        raise RuntimeError("сервис-аккаунт не читается")
    gu = await kc_admin.call("GET", f"/admin/realms/{realm}/users/{uid}")
    if gu.status != 200 or not isinstance(gu.body, dict):
        raise RuntimeError(f"пользователь сервис-аккаунта не читается (HTTP {gu.status})")
    атрибуты = dict(gu.body.get("attributes") or {})
    атрибуты.update({"department": [отдел], "created_by": [кто], "created_by_sub": [кто_sub], "until": [срок]})
    pu = await kc_admin.call("PUT", f"/admin/realms/{realm}/users/{uid}", json={**gu.body, "attributes": атрибуты})
    if pu.status not in (200, 204):
        raise RuntimeError(f"атрибуты сервис-аккаунта не записаны (HTTP {pu.status})")
    rc = await kc_admin.call("GET", f"/admin/realms/{realm}/roles")
    if rc.status != 200 or уровень not in {x.get("name") for x in (rc.body or []) if isinstance(x, dict)}:
        raise RuntimeError(f"роли «{уровень}» нет в realm")
    pr = await kc_admin.call("POST", f"/admin/realms/{realm}/users/{uid}/role-mappings/realm",
                             json=[{"name": уровень}])
    if pr.status not in (200, 204):
        raise RuntimeError(f"роль «{уровень}» не назначена (HTTP {pr.status})")
    from ..rights import subjects
    subjects.invalidate()


@router.post("/api/mcp/clients/{cid}/revoke")
async def client_revoke(cid: str, body: dict | None = None, u: dict = Depends(user)) -> dict:
    """Отозвать клиента (G8): сервис-аккаунт отключается в realm, и шлюз перестаёт пускить его
    токены с ближайшего опроса (кэш realm сброшен сразу). Причина обязательна; назад не включаем —
    заводится новый клиент. Строки прав клиента остаются в журнале."""
    require_level(u, "admin")
    if not kc_admin.configured():
        raise _не_настроен()
    причина = str((body or {}).get("reason") or "").strip()
    if not причина:
        raise HTTPException(422, "укажите причину отзыва")
    from ..rights import subjects
    rec = next((s for s in await subjects.services() if s.get("client_id") == cid), None)
    if rec is None:
        raise HTTPException(404, "нет такого клиента")
    realm = kc_admin.realm()
    gu = await kc_admin.call("GET", f"/admin/realms/{realm}/users/{rec['id']}")
    if gu.status != 200 or not isinstance(gu.body, dict):
        raise HTTPException(502, "Keycloak: сервис-аккаунт не читается")
    атрибуты = dict(gu.body.get("attributes") or {})
    атрибуты.update({"revoked_by": [_кто(u)], "revoked_by_sub": [str(u.get("sub") or "")],
                     "revoked_at": [datetime.now(timezone.utc).isoformat(timespec="seconds")]})
    pu = await kc_admin.call("PUT", f"/admin/realms/{realm}/users/{rec['id']}",
                             json={**gu.body, "enabled": False, "attributes": атрибуты})
    if pu.status not in (200, 204):
        raise HTTPException(502, f"Keycloak: аккаунт не отключён (HTTP {pu.status})")
    subjects.invalidate()
    await audit_store.record(_кто(u), "mcp.client.revoke", cid,
                             {"reason": причина, "department": rec.get("dept_id")}, severity="warn")
    return {"ok": True, "client_id": cid, "enabled": False}


@router.post("/api/mcp/clients/{cid}/token")
async def client_token(cid: str, u: dict = Depends(user)) -> dict:
    """Выдать токен платформы: client_credentials по секрету клиента. Это вход, не
    пароль — перевыпускается сколько угодно. Уровень в токене — уровень клиента (не выше
    создателя), область — его отдел. Отключённому и просроченному аккаунту токен не выдаём."""
    require_level(u, "admin")
    if not kc_admin.configured():
        raise _не_настроен()
    from ..rights import subjects
    rec = next((s for s in await subjects.services() if s.get("client_id") == cid), None)
    if rec is not None and (not rec.get("enabled", True)
                            or (str(rec.get("until") or "") and str(rec["until"]) < date.today().isoformat())):
        raise HTTPException(410, "срок сервисного аккаунта истёк" if rec.get("enabled", True)
                            else "сервисный аккаунт отключён — заведите клиента заново")
    # Секрет достаём из Keycloak на месте и НЕ отдаём наружу: показываем только токен.
    r = await kc_admin.call("GET", f"/admin/realms/{kc_admin.realm()}/clients",
                            params={"clientId": cid})
    if r.status != 200 or not (r.body or []):
        raise HTTPException(404, "нет такого клиента")
    rs = await kc_admin.call(
        "GET", f"/admin/realms/{kc_admin.realm()}/clients/{r.body[0]['id']}/client-secret")
    if rs.status != 200:
        raise HTTPException(502, "Keycloak: секрет недоступен")
    import httpx
    data = {"grant_type": "client_credentials", "client_id": cid,
            "client_secret": (rs.body or {}).get("value") or ""}
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            rr = await c.post(
                kc_admin.base() + f"/realms/{kc_admin.realm()}/protocol/openid-connect/token",
                data=data)
    except httpx.HTTPError as ex:  # noqa: BLE001
        raise HTTPException(502, f"Keycloak: токен не выдан ({type(ex).__name__})") from ex
    if rr.status_code != 200:
        raise HTTPException(502, f"Keycloak: токен не выдан (HTTP {rr.status_code})")
    j = rr.json()
    await audit_store.record(_кто(u), "mcp.client.token", cid,
                             {"expires_in": j.get("expires_in")}, severity="warn")
    return {"access_token": j.get("access_token"), "token_type": j.get("token_type"),
            "expires_in": j.get("expires_in"), "note": "токен показан здесь; перевыпуск — той же кнопкой"}

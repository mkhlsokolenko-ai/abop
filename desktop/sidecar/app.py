"""Сайдкар APE Desktop: локальный FastAPI-движок.

Электрон-оболочка спавнит этот процесс и рендерит ui/ поверх него. Ядро тонкое:
auth + реестр модулей. Вся функциональность (чат, позже OCR/ML, ABOP) — в модулях.

Запуск:  python -m sidecar.app   (порт из APE_SIDECAR_PORT, иначе 8799)
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from . import auth, config, db, registry

app = FastAPI(title=config.APP_NAME, version=config.APP_VERSION)

# Оболочка ходит с того же origin (127.0.0.1/ui) либо с file:// (origin "null" — офлайн-фолбэк).
# Сайдкар прикладывает JWT пользователя к каждому запросу в ABOP, поэтому «*» недопустим
# (UX-аудит 25.09 D-C4): только loopback и file://.
app.add_middleware(
    CORSMiddleware, allow_origins=["null"], allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
    allow_methods=["*"], allow_headers=["*"],
)

# ── UI-прокси (правильный путь А): сайдкар отдаёт UI десктопа с 127.0.0.1/ui, тянет свежий с ABOP
#    при старте (server-side, без Chromium PNA). UI и API — один origin → PNA не мешает; правки UI
#    прилетают git-деплоем БЕЗ пересборки .exe. Фолбэк — UI, вшитый в сайдкар (офлайн/сбой сети). ──
_UI_CACHE = config.DATA_DIR / "ui-cache"


def _bundled_ui() -> Path | None:
    """UI, вшитый в сайдкар PyInstaller'ом (ui_fallback) — для первого офлайн-запуска."""
    base = Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    for cand in (base / "ui_fallback", base / "ui"):
        if cand.is_dir() and (cand / "index.html").exists():
            return cand
    return None


def _sync_ui() -> None:
    """Тянем свежий UI с ABOP (/desktop-ui-bundle) в кэш. Если недоступно и кэш пуст — вшитый фолбэк."""
    try:
        req = urllib.request.Request(config.ABOP.rstrip("/") + "/desktop-ui-bundle")
        with config.открыть(req, 15) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        files = data.get("files") or {}
        binary = data.get("binary") or {}
        if files:
            tmp = _UI_CACHE.with_suffix(".new")
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)
            for rel, txt in files.items():
                fp = tmp / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(txt, encoding="utf-8")
            # шрифты/иконки: base64 → байты (D-C6). Старый ABOP без «binary» → берём из вшитого UI,
            # чтобы кэш никогда не оставался без шрифтов (иначе UI рендерился в Segoe UI).
            for rel, b64 in binary.items():
                fp = tmp / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_bytes(base64.b64decode(b64))
            if not binary:
                fb = _bundled_ui()
                if fb and (fb / "fonts").is_dir():
                    shutil.copytree(fb / "fonts", tmp / "fonts", dirs_exist_ok=True)
            if _UI_CACHE.exists():
                # НЕ rmtree живого каталога раздачи: StaticFiles в этот момент может отдавать
                # index.html (reload окна, старт Electron) — микро-окно 404 стоило нам падения
                # в старый локальный UI из asar. Два мгновенных rename, старое — в мусор после.
                старый = _UI_CACHE.with_suffix(".old")
                shutil.rmtree(старый, ignore_errors=True)
                try:
                    _UI_CACHE.rename(старый)
                    tmp.rename(_UI_CACHE)
                    shutil.rmtree(старый, ignore_errors=True)
                except OSError as e:  # noqa: BLE001
                    # rename поверх открытых файлов не прошёл (редкий запрос в момент смены) —
                    # дороже досыпать новый UI пофайльно, чем оставить окно без index.html
                    print(f"[sidecar] UI-кэш не сменился ({e}); остаётся прежний")
                    shutil.rmtree(tmp, ignore_errors=True)
                    return True
            else:
                tmp.rename(_UI_CACHE)
            # Версию кэша кладём рядом с файлами: после перезапуска надо знать, что лежит,
            # не пересобирая бандл заново.
            try:
                (_UI_CACHE / ".version").write_text(str(data.get("version") or ""), encoding="utf-8")
            except OSError:
                pass
            print(f"[sidecar] UI обновлён с ABOP: {data.get('version')} ({len(files)} файлов, {len(binary)} бинарных)")
            return True
    except Exception as e:  # noqa: BLE001 — офлайн/сбой → фолбэк
        print(f"[sidecar] UI с ABOP не получен ({e}); фолбэк на вшитый/кэш")
    if not (_UI_CACHE / "index.html").exists():
        fb = _bundled_ui()
        if fb:
            _UI_CACHE.mkdir(parents=True, exist_ok=True)
            shutil.copytree(fb, _UI_CACHE, dirs_exist_ok=True)
            print("[sidecar] UI из вшитого фолбэка")


_MODULES = []


@app.on_event("startup")
def _startup() -> None:
    config.ensure_dirs()
    _UI_CACHE.mkdir(parents=True, exist_ok=True)
    _sync_ui()
    db.init()
    global _MODULES
    _MODULES = registry.discover()
    for m in _MODULES:
        app.include_router(m.router, prefix=f"/api/modules/{m.MANIFEST['id']}")
    print(f"[sidecar] модули: {[m.MANIFEST['id'] for m in _MODULES]}")
    # Модуль вправе иметь фоновую работу (присмотр за папкой). Поднимаем её здесь, по одному
    # правилу для всех: сбой одного фона не должен мешать запуску приложения целиком.
    for m in _MODULES:
        пуск = getattr(m, "запустить", None)
        if not callable(пуск):
            continue
        try:
            пуск()
        except Exception as e:  # noqa: BLE001
            print(f"[sidecar] фон модуля '{m.MANIFEST['id']}' не запущен: {e}")


# ── ядро: здоровье, аутентификация, список модулей ──
_ABOP_PING: dict = {"at": 0.0, "ok": False, "error": ""}


def _abop_state() -> dict:
    """Доступен ли сам ABOP (сервер), а не только локальный сайдкар. Кэш 8 с — UI пингует часто."""
    import time as _t
    from . import abop_client as _abop
    if _t.time() - float(_ABOP_PING.get("at") or 0) < 8:
        return {"ok": _ABOP_PING["ok"], "error": _ABOP_PING["error"]}
    try:
        _abop.health()
        _ABOP_PING.update({"at": _t.time(), "ok": True, "error": ""})
    except Exception as ex:  # noqa: BLE001 — офлайн не ошибка приложения, это состояние
        _ABOP_PING.update({"at": _t.time(), "ok": False, "error": str(ex)[:200]})
    return {"ok": _ABOP_PING["ok"], "error": _ABOP_PING["error"]}


@app.get("/api/health")
def health() -> dict:
    st = _abop_state()
    сессия = auth.состояние()
    return {"ok": True, "app": config.APP_NAME, "version": config.APP_VERSION,
            "authed": bool(auth.token()), "abop": st["ok"], "abop_error": st["error"],
            "abop_url": config.ABOP,
            "нужен_вход": сессия["нужен_вход"], "почему": сессия["почему"],
            "запомнили": сессия["запомнили"]}


@app.get("/api/modules")
def modules() -> list[dict]:
    """Разделы приложения: модули сборки плюс панели АКТИВНОЙ вертикали.

    Панель вертикали приезжает бандлом как обычный модуль (`modules/<id>/panel.js`), но в списке
    разделов появляется только пока её вертикаль активна: иначе чужой экран висел бы в рейле у
    всех. Сбой запроса профиля не ломает список — приложение остаётся таким, какое есть.
    """
    свои = [m.MANIFEST for m in _MODULES]
    try:
        from . import abop_client as abop
        профиль = (abop.vertical_active() or {}).get("активная") or {}
    except Exception:  # noqa: BLE001 — офлайн: без панелей вертикали, но со всеми своими
        return свои
    известные = {m["id"] for m in свои}
    for п in (профиль.get("панели") or []):
        ид = str(п.get("id") or "")
        if not ид or ид in известные:
            continue
        свои.append({"id": ид, "title": п.get("title") or ид, "icon": п.get("icon") or "vertical",
                     "ui": ид, "order": int(п.get("order") or 50), "вертикаль": профиль.get("id")})
    return свои


def _код_отказа(ex: Exception) -> int:
    """Код отказа платформы, а не «502» на всё подряд.

    `AbopError` держит статус в `.status`, а здесь читали `.code` — его у неё нет, и наружу всегда
    уходило 502. Для панели это значило, что «нет прав» и «сервер недоступен» выглядят одинаково:
    человек шёл чинить сеть там, где не хватало доступа. Поймано 29.10.2026 на живом вызове.

    `.code` оставляем вторым: так называет статус `urllib.error.HTTPError`, и он тоже сюда долетает.
    """
    for имя in ("status", "code", "status_code"):
        код = int(getattr(ex, имя, 0) or 0)
        if 400 <= код < 600:
            return код
    return 502


@app.get("/api/panel-data/{path:path}")
def panel_data(path: str) -> dict:
    """Чтение данных платформы для панели вертикали (только GET, только белый список путей)."""
    from . import abop_client as abop
    try:
        return {"ok": True, "data": abop.panel_read(path)}
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(_код_отказа(ex), str(ex)[:400]) from ex


@app.post("/api/panel-action/{path:path}")
def panel_action(path: str, тело: dict | None = None) -> dict:
    """Действие панели вертикали на платформе (только POST, только свой белый список).

    Появилось для пульта «Сверки» (28.10.2026): расчётчику нужно считать свою организацию и
    закрывать её период, а панель до этого умела только читать. Чтение и действие разведены по
    разным спискам намеренно — см. `abop_client.ПАНЕЛЯМ_ДЕЙСТВИЯ`.
    """
    from . import abop_client as abop
    try:
        return {"ok": True, "data": abop.panel_action(path, тело or {})}
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(_код_отказа(ex), str(ex)[:400]) from ex


@app.get("/api/auth/me")
def me() -> dict:
    if not auth.token():
        # Почему не вошли — такой же ответ, как «не вошли». Прежде интерфейс показывал одну и ту
        # же кнопку входа и при офлайне, и при кончившейся сессии, а панели в это время получали
        # 401 от сервера: со стороны это выглядело как «токен не приходит».
        сессия = auth.состояние()
        return {"authed": False, "roles": [],
                "нужен_вход": сессия["нужен_вход"], "почему": сессия["почему"],
                "запомнили": False}
    cl = auth.claims()
    roles = (cl.get("realm_access") or {}).get("roles") or []
    # оставляем только осмысленные для RBAC (без служебных keycloak-ролей)
    roles = [r for r in roles if not r.startswith("default-roles") and r not in
             ("offline_access", "uma_authorization")]
    # уровень доступа считаем так же, как сервер (analyst < manager < support < admin): интерфейс
    # показывал кнопку подтверждения всем, а отказ по правам прилетал уже после клика
    level = next((lv for lv in ("admin", "support", "manager", "analyst") if lv in roles), "analyst")
    return {"authed": True, "level": level, "can_approve": level != "analyst",
            "user": cl.get("preferred_username"),
            "email": cl.get("email") or "", "name": cl.get("name") or "",
            "department": cl.get("department") or cl.get("family") or "", "roles": roles,
            **_арендатор()}


def _арендатор() -> dict:
    """Чьи данные на экране — СО СЛОВ СЕРВЕРА.

    Считать арендатора из токена здесь нельзя: правило вычисления живёт на сервере
    (`tenancy.из_заявки`: tenant → org → organization), и местная копия разошлась бы с ним молча.
    Ровно так уже случилось с уровнем доступа — интерфейс показывал кнопку, которой не было прав.

    Нет связи — так и говорим: «неизвестно». Показать «свой» наугад значит обещать, что на экране
    данные вашей организации, не зная этого.
    """
    from . import abop_client as abop
    try:
        u = ((abop.me() or {}).get("user") or {})
    except abop.AbopError:
        return {"tenant": "", "tenant_own": "", "tenant_known": False,
                "tenant_can_switch": False, "tenant_asked": abop.просим_арендатора()}
    действует = str(u.get("tenant_active") or u.get("tenant") or "")
    свой = str(u.get("tenant_own") or u.get("tenant") or "")
    return {"tenant": действует, "tenant_own": свой, "tenant_known": bool(действует),
            # Переключать вправе только поддержка вендора — и решает это сервер. Здесь только
            # подсказка интерфейсу, показывать ли переключатель: отказ всё равно придёт с сервера.
            "tenant_can_switch": str(u.get("level") or "") in ("admin", "support"),
            "tenant_asked": abop.просим_арендатора()}


@app.post("/api/auth/tenant")
def set_tenant(body: dict | None = None) -> dict:
    """Посмотреть установку клиента (вендор) или вернуться к своей.

    Возвращаем то, что ДЕЙСТВУЕТ по мнению сервера, а не то, что попросили: переход сервер вправе
    не пустить, и в этом случае интерфейс обязан показать «свой», иначе он соврёт.
    """
    from . import abop_client as abop
    abop.смотреть_у((body or {}).get("tenant"))
    # Область локальных таблиц (вложения, задания догона) считается на каждом обращении и уже
    # включает запрошенного арендатора — сбрасывать нечего: вложения клиента не смешаются со своими.
    return _арендатор()


@app.post("/api/auth/org-login")
def do_org_login(body: dict | None = None) -> dict:
    """Организационный вход: логин/пароль через платформу (realm abop), без браузера.

    Основной канал с релиза org-входа: PKCE-браузер остался запасной веткой. Пароль не
    возвращается и не сохраняется — после обмена в конфиге живут только токены.
    """
    b = body or {}
    res = auth.org_login(str(b.get("username") or ""), str(b.get("password") or ""),
                         запомнить=bool(b.get("запомнить", True)))
    if res.get("ok"):
        try:
            from .modules.chat import store as _чат
            перенесено = _чат.перенести_старые_области()
            if перенесено:
                res["перенесено_вложений"] = перенесено
        except Exception:  # noqa: BLE001 — перенос не повод не пустить человека в приложение
            pass
    return res


@app.post("/api/auth/login")
def do_login(body: dict | None = None) -> dict:
    """Блокирующий loopback-PKCE вход; браузер открываем на стороне сайдкара.

    `запомнить` (по умолчанию да) просит offline-сессию: без неё вход живёт сутки, и утром
    приложение встречает человека просьбой войти заново.
    """
    запомнить = bool((body or {}).get("запомнить", True))
    holder: dict = {}

    def _открыть(url: str) -> None:
        # Браузер открываем по адресу ЭТОЙ попытки. Прежде адрес читался из атрибута
        # `auth.login.last_url`, который переживал попытку: на второй вход опрос находил прошлый
        # адрес с прошлым портом мгновенно, браузер уходил туда, и страница /callback падала —
        # того порта уже не существовало.
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001 — браузер мог не открыться; адрес вернём ответом
            pass

    def _run():
        holder["res"] = auth.login(on_url=_открыть, запомнить=запомнить)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join()
    res = holder.get("res", {"ok": False, "error": "internal"})
    if res.get("ok"):
        # Старые вложения помечены просто «srv» — без указания установки. Переносим их на
        # текущую при первом же входе: иначе человек потеряет файлы в своих же чатах, а
        # раздавать их всем установкам нельзя (см. store.перенести_старые_области).
        try:
            from .modules.chat import store as _чат
            перенесено = _чат.перенести_старые_области()
            if перенесено:
                res["перенесено_вложений"] = перенесено
        except Exception:  # noqa: BLE001 — перенос не повод не пустить человека в приложение
            pass
    return res


@app.post("/api/auth/logout")
def do_logout() -> dict:
    """Выход. Отвечает, удалось ли закрыть сессию НА СЕРВЕРЕ: с долгоживущей сессией это не
    формальность — не отозванный токен остаётся действующим ключом к рабочим системам."""
    итог = auth.logout() or {}
    return {"ok": True, "отозван": bool(итог.get("отозван")), "почему": итог.get("почему", "")}


def _версия_кэша() -> str:
    """Какая версия интерфейса лежит в кэше сейчас."""
    try:
        return (_UI_CACHE / ".version").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _версия_сервера() -> tuple[str, str]:
    """Какая версия интерфейса на сервере. Возвращает (версия, почему пусто)."""
    try:
        req = urllib.request.Request(config.ABOP.rstrip("/") + "/desktop-ui-bundle")
        with config.открыть(req, 10) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return str(data.get("version") or ""), ""
    except Exception as ex:  # noqa: BLE001 — офлайн это состояние, а не ошибка приложения
        return "", "сервер недоступен (%s)" % type(ex).__name__


@app.get("/api/ui/version")
def ui_version() -> dict:
    """Версия интерфейса в кэше и на сервере.

    Нужна, чтобы окно могло узнать об обновлении интерфейса, НЕ перезапуская приложение: оно
    живёт в трее неделями, а синхронизация бандла раньше случалась только при старте — поэтому
    правки «Путём А» доезжали лишь после перезапуска, и выглядело это как «ничего не изменилось».
    """
    кэш = _версия_кэша()
    сервер, почему = _версия_сервера()
    return {"кэш": кэш, "сервер": сервер, "почему": почему,
            "изменилось": bool(сервер and кэш and сервер != кэш)}


@app.post("/api/ui/sync")
def ui_sync() -> dict:
    """Перетянуть интерфейс с сервера прямо сейчас. Отвечает, что было и что стало."""
    было = _версия_кэша()
    ок = bool(_sync_ui())
    стало = _версия_кэша()
    return {"ok": ок, "было": было, "стало": стало, "изменилось": bool(стало and стало != было),
            "почему": "" if ок else "сервер недоступен — остался прежний интерфейс"}


@app.get("/api/llm-status")
def llm_status() -> dict:
    """Состояние модели для баннера оболочки: свой бокс, откаты каскада, кредит GPU.
    Сервер недоступен / не вошли — данные с причиной, не 500 (грабля каталога тулов 1.0.56)."""
    from . import abop_client as abop
    try:
        return abop._req("GET", "/api/llm/status", timeout=10)
    except abop.AbopError as e:
        return {"ок": False, "ошибка": e.detail}


@app.get("/api/me/workspace")
def me_workspace():
    """ADR-99: рабочее место отдела по JWT — разделы/термины/экран без установки.
    Сервер недоступен — пустой профиль = полный рейл (не врать о возможностях)."""
    from . import abop_client as abop
    try:
        return abop._req("GET", "/api/me/workspace", timeout=15)
    except abop.AbopError as e:
        return {"отдел": "", "профиль": None, "полный_рейл": True, "почему": e.detail}


@app.post("/api/me/workspace")
def me_workspace_choose(body: dict | None = None) -> dict:
    """Личный выбор места (ADR-099): право решает сервер — сайдкар только передаёт выбор."""
    from . import abop_client as abop
    try:
        return abop._req("POST", "/api/me/workspace", body={"отдел": str((body or {}).get("отдел") or "")},
                         timeout=15)
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(_код_отказа(ex), str(ex)[:400]) from ex


@app.get("/api/vertical")
def vertical() -> dict:
    """Профиль активной вертикали для оболочки.

    Офлайн — не ошибка приложения, а состояние: отдаём пустой профиль, и оболочка остаётся
    полной. Прятать разделы из-за того, что сервер недоступен, значит врать о возможностях.
    """
    from . import abop_client as abop
    try:
        return abop.vertical_active()
    except Exception as ex:  # noqa: BLE001
        return {"активная": None, "доступные": [], "почему": "нет связи с ABOP (%s)"
                % type(ex).__name__}


@app.post("/api/vertical/activate")
def vertical_switch(body: dict | None = None) -> dict:
    """Сменить представление. Право решает сервер: десктоп только передаёт выбор."""
    from . import abop_client as abop
    try:
        return abop.vertical_activate(str((body or {}).get("id") or ""))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(_код_отказа(ex), str(ex)[:400]) from ex


# ── Экран отдела на Верстаке (P1-9): ТА ЖЕ страница webapp/verstak, отданная сайдкаром ──────
# Десктоп открывает её у себя (origin 127.0.0.1 — один с /api), поэтому сайдкар отдаёт статику
# Верстака и проксирует ровно те ручки, которые страница зовёт. Токен прикладывает сайдкар:
# на этом origin у страницы нет JWT в localStorage, вход уже сделан в оболочке.
_ВЕРСТАК_ТИПЫ = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".js": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
                 ".woff2": "font/woff2"}


@app.get("/verstak/{asset:path}")
def verstak_static(asset: str) -> Response:
    """Статика Верстака с ABOP. Путь только вперёд: «..» отсекается — прокси файловый, не веб.
    Имя параметра — ASCII: Starlette не разбирает кириллицу в шаблоне пути (маршрут молча
    превращается в литерал и отвечает 404 на всё)."""
    import urllib.error
    import urllib.parse
    чистый = "/" + str(asset or "").lstrip("/")
    if ".." in чистый.split("/"):
        raise HTTPException(404, "нет такого файла")
    url = config.ABOP.rstrip("/") + urllib.parse.quote("/verstak" + чистый, safe="/._-")
    try:
        with config.открыть(urllib.request.Request(url), 30) as r:
            тело = r.read()
    except urllib.error.HTTPError as e:
        raise HTTPException(e.code, "Верстак не отдал файл: %s" % чистый) from None
    except Exception as e:  # noqa: BLE001 — офлайн это состояние, не ошибка приложения
        raise HTTPException(502, "ABOP недоступен (%s)" % type(e).__name__) from e
    тип = _ВЕРСТАК_ТИПЫ.get(Path(чистый).suffix.lower(), "application/octet-stream")
    return Response(тело, media_type=тип)


@app.get("/api/departments/{fid}/screen")
def dept_screen_api(fid: str) -> dict:
    """Данные экрана отдела для страницы Верстака: ИКА, поручения, письма, связи, раскладка
    + читающие ленты коннекторов (ADR-104), если отдел их настроил."""
    from . import abop_client as abop
    try:
        return abop._req("GET", "/api/departments/" + str(fid) + "/screen", timeout=30)
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(_код_отказа(ex), str(ex)[:400]) from ex


@app.post("/api/departments/{fid}/tasks")
def dept_task_api(fid: str, тело: dict | None = None) -> dict:
    """«Отдать отделу» со страницы Верстака: супервайзер разложит и поставит подзадачи."""
    from . import abop_client as abop
    try:
        return abop.dept_task_create(fid, str((тело or {}).get("текст") or ""), (тело or {}).get("предмет"))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(_код_отказа(ex), str(ex)[:400]) from ex


@app.get("/api/hitl/{iid}")
def hitl_item_api(iid: str) -> dict:
    """Черновик письма ДО отправки: страница показывает, что уйдёт, до нажатия «Отправить»."""
    from . import abop_client as abop
    try:
        return abop.hitl_item(iid)
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(_код_отказа(ex), str(ex)[:400]) from ex


@app.post("/api/hitl/{iid}/approve")
def hitl_approve_api(iid: str, тело: dict | None = None) -> dict:
    """Отправка письма наружу — решение человека; страница зовёт после просмотра черновика."""
    from . import abop_client as abop
    try:
        return abop.hitl_approve(iid, str((тело or {}).get("decision") or "approve"),
                                  str((тело or {}).get("reason") or ""))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(_код_отказа(ex), str(ex)[:400]) from ex


# UI десктопа с 127.0.0.1/ui (один origin с /api/* → без PNA). Каталог наполняется в startup (_sync_ui).
_UI_CACHE.mkdir(parents=True, exist_ok=True)
app.mount("/ui", StaticFiles(directory=str(_UI_CACHE), html=True, check_dir=False), name="ui")


def main() -> None:
    import uvicorn
    port = int(os.environ.get("APE_SIDECAR_PORT", "8799"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()

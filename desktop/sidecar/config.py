"""Конфиг сайдкара desktop-оболочки. Один источник правды для эндпоинтов и путей.

Оболочка — тонкий клиент; движок = этот локальный FastAPI. Стек окна (Electron) можно
поменять, не трогая сайдкар: контракт — HTTP на 127.0.0.1.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

# ── курсовой шлюз (те же эндпоинты, что у CLI `ape`) ──
KC = "https://auth.engineer-ai.pro/realms/ai-product-engineer/protocol/openid-connect"
MCP = "https://mcp.engineer-ai.pro/mcp"
PORTAL = "https://engineer-ai.pro"
CLIENT = "portal"

# ── ABOP Web API (рантайм агентов) — сайдкар становится тонким прокси к нему под JWT пользователя ──
# Один источник истины по агентам/прогонам/HITL/данным (см. docs/ADR_DESKTOP_ABOP_SMYCHKA.md).
ABOP_ПО_УМОЛЧАНИЮ = "http://5.129.192.63:8091"


def адрес_abop() -> str:
    """Адрес установки ABOP. Три источника, от сильного к слабому.

    1. переменная среды `ABOP_BASE_URL` — ею пользуются разработка и CI, и она не должна уступать
       сохранённому значению;
    2. настройка из «Кабинета» (`config.json`, поле `abop_base_url`);
    3. умолчание.

    Почему функция, а не константа. Прежде адрес читался ОДИН раз при импорте, и сменить его можно
    было только переменной среды с перезапуском приложения — то есть доступом к машине человека.
    12.11.2026 владелец остался без ABOP из-за маршрута, и единственным выходом был `setx` и
    перезапуск. Теперь значение читается на каждый запрос: правка в «Кабинете» действует сразу.

    `config.ABOP` остаётся рабочим именем (девять мест кода) — его отдаёт `__getattr__` ниже.
    """
    из_среды = str(os.environ.get("ABOP_BASE_URL") or "").strip()
    if из_среды:
        return из_среды.rstrip("/")
    try:
        сохранено = json.loads(CONFIG_FILE.read_text(encoding="utf-8")).get("abop_base_url")
    except Exception:  # noqa: BLE001 — нет файла или битый json: работаем умолчанием
        сохранено = None
    return str(сохранено or ABOP_ПО_УМОЛЧАНИЮ).strip().rstrip("/") or ABOP_ПО_УМОЛЧАНИЮ


def источник_адреса() -> str:
    """Откуда взят адрес: «переменная среды» | «настройка» | «умолчание».

    Экран обязан это показывать: переменная среды сильнее настройки, и поле, значение которого
    молча перекрыто, выглядит как сломанное.
    """
    if str(os.environ.get("ABOP_BASE_URL") or "").strip():
        return "переменная среды"
    try:
        if json.loads(CONFIG_FILE.read_text(encoding="utf-8")).get("abop_base_url"):
            return "настройка"
    except Exception:  # noqa: BLE001
        pass
    return "умолчание"


_ssl_ctx = None


def ssl_context():
    """TLS-контекст с корнями certifi (или дефолт, если certifi нет).

    urllib не знает про системный Keychain macOS, а у собранного PyInstaller'ом сайдкара
    путей OpenSSL с корнями нет вовсе — 01.12.2026 на macOS 1.0.51 вход падал
    «unable to get local issuer certificate»: Keycloak с 28.10.2026 отдаёт цепочку через
    молодой intermediate YE1 ← ISRG Root X2, которого в остаточных путях не нашлось.
    certifi везёт корни внутри сборки и не зависит от машины человека.
    """
    global _ssl_ctx
    if _ssl_ctx is None:
        import ssl
        try:
            import certifi
            _ssl_ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:  # noqa: BLE001 — certifi нет: системные пути, как раньше
            _ssl_ctx = False
    return _ssl_ctx or None


_opener = None


def opener():
    """Открывашка сайдкара: корни certifi и прокси ТОЛЬКО из переменных окружения.

    urllib на Windows/macOS молча подхватывает СИСТЕМНЫЙ прокси (реестр «Internet Settings» /
    System Configuration): после VPN остаются мёртвые адреса, и звонки к живому ABOP
    «отказываются» (REFUSED 30.11 на маке — Кабинет говорил «не отвечает» при рабочей сети).
    Сайдкар ходит к известным серверам напрямую; прокси законен только как явное решение
    человека — переменными окружения http_proxy/https_proxy/no_proxy.
    """
    global _opener
    if _opener is None:
        import urllib.request
        handlers = [urllib.request.ProxyHandler(urllib.request.getproxies_environment())]
        ctx = ssl_context()
        if ctx is not None:
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        _opener = urllib.request.build_opener(*handlers)
    return _opener


def открыть(req, timeout: int):
    """Единая точка сетевого вызова сайдкара: SSL-корни и прокси-политика в одном месте."""
    return opener().open(req, timeout=timeout)


def __getattr__(name: str):
    """`config.ABOP` — вычисляемое имя, а не снимок на момент импорта (PEP 562)."""
    if name == "ABOP":
        return адрес_abop()
    raise AttributeError(name)

APP_NAME = "ABOP Desktop"
# Версия берётся из Electron (app.getVersion() → env APE_APP_VERSION) — всегда совпадает с .exe,
# без ручного бампа. Фолбэк для dev/запуска сайдкара отдельно. Раньше был захардкожен «1.0.1»,
# из-за чего шапка показывала 1.0.1 при любой сборке.
APP_VERSION = os.environ.get("APE_APP_VERSION") or "1.0.59"

# ── локальные данные приложения — ОТДЕЛЬНЫЙ каталог от курсовой версии (~/.ape-desktop),
#    чтобы БД/токены/состояние не пересекались (две версии ставятся и работают независимо). ──
DATA_DIR = Path(os.environ.get("ABOP_DESKTOP_HOME") or (Path.home() / ".abop-desktop"))
CONFIG_FILE = DATA_DIR / "config.json"
DB_FILE = DATA_DIR / "app.db"


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

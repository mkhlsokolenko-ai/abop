# -*- coding: utf-8 -*-
"""P1-3: однокомандная топология держит обещания `deploy/README.md`.

Пакет поставки — это тоже код: том с каноническим store, healthcheck и минимальный
набор env ломаются молча (стенд «поднялся», данных нет). Здесь эти обещания
проверяются статически, без Docker.

Если файл перенесли или сервис переименовали — тест обязан упасть, а не тихо
пропустить: иначе README и `docker compose up` разойдутся к первому заказчику.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
COMPOSE = DEPLOY / "docker-compose.yml"
EXAMPLE = DEPLOY / ".env.example"
OPS = ROOT / "ops"


def _yaml():
    return pytest.importorskip("yaml")


def _compose() -> dict:
    return _yaml().safe_load(COMPOSE.read_text(encoding="utf-8"))


def _example() -> str:
    return EXAMPLE.read_text(encoding="utf-8")


def test_ядро_поднимается_без_профилей():
    с = _compose()
    services = с["services"]
    assert {"postgres", "webapi"} <= set(services)
    assert not (services["postgres"].get("profiles") or []), "ядро не должно требовать профиля"
    assert not (services["webapi"].get("profiles") or []), "ядро не должно требовать профиля"


def test_канонический_том_не_теряется():
    """Без тома abop_ape рецепты/коннекторы/память живут в эфемерной ФС и пропадают."""
    с = _compose()
    volumes = [str(v) for v in (с["services"]["webapi"].get("volumes") or [])]
    assert any(v.startswith("abop_ape:") for v in volumes), "webapi без тома abop_ape"
    assert (с.get("volumes") or {}).get("abop_ape", {}).get("name") == "abop_ape", \
        "имя тома фиксируется явно: пересоздание стека не должно его менять"


def test_webapi_ждёт_здоровую_базу_и_имеет_healthcheck():
    w = _compose()["services"]["webapi"]
    assert (w.get("depends_on") or {}).get("postgres", {}).get("condition") == "service_healthy"
    probe = " ".join(str(x) for x in (w.get("healthcheck") or {}).get("test") or [])
    assert "/api/health" in probe, "healthcheck обязан спрашивать /api/health"


def test_dockerfile_ы_существуют():
    с = _compose()
    w = с["services"]["webapi"]["build"]
    assert (DEPLOY / w["context"] / w["dockerfile"]).resolve().is_file()
    conn = с["services"]["connector"]["build"]
    assert (DEPLOY / conn["context"] / "Dockerfile").resolve().is_file()


def test_переменные_без_умолчания_описаны_в_примере():
    """${VAR:?...} и ${VAR} без умолчания — это обязательное значение: оно должно быть
    в .env.example, иначе чистая установка падает на непонятной ошибке Compose."""
    text = COMPOSE.read_text(encoding="utf-8")
    documented = {m.group(1) for m in re.finditer(r"^([A-Z0-9_]+)=", _example(), re.M)}
    required = set()
    for m in re.finditer(r"\$\{([A-Z0-9_]+)(:[?\-][^}]*)?\}", text):
        name, mod = m.group(1), m.group(2) or ""
        if not mod.startswith(":-"):
            required.add(name)
    assert required - documented == set(), f"нет в .env.example: {sorted(required - documented)}"


def test_минимальный_набор_два_значения():
    """Приёмка P1-3: обязательных значений — два, остальное с умолчаниями.
    Третья непустая строка — локальный вход (ABOP_DEV_AUTH), он честно отключаемый."""
    values = [l.split("=", 1)[0] for l in _example().splitlines()
              if re.match(r"^[A-Z0-9_]+=", l)]
    assert values == ["PG_PASSWORD", "ROUTEAI_API_KEY", "ABOP_DEV_AUTH"], values
    assert not re.search(r"^ROUTEAI_API_KEY=\S", _example(), re.M), "ключ не должен лежать в примере"


def test_переменные_примера_читаются_кодом():
    """Мёртвая переменная в документе — обещание настройки, которой нет."""
    documented = {m.group(1) for m in re.finditer(r"^#?\s*([A-Z][A-Z0-9_]+)=", _example(), re.M)}
    # Служебные имена Compose/Grafana/Keycloak: их читает не код ABOP.
    compose_only = {"PG_PASSWORD", "ABOP_PORT", "PG_PORT", "PROM_PORT", "LOKI_PORT",
                    "TEMPO_PORT", "OTEL_HTTP_PORT",
                    "GF_PORT", "KAFKA_PORT", "GF_ADMIN", "GF_ADMIN_PASSWORD",
                    "KEYCLOAK_PUBLIC_URL", "KC_ADMIN", "KC_ADMIN_PASSWORD"}
    code = "\n".join(p.read_text(encoding="utf-8", errors="ignore")
                     for p in (ROOT / "server").rglob("*.py"))
    missing = {n for n in documented - compose_only if n not in code and n != "POSTGRES_DSN"}
    assert not missing, f"переменные не читает код: {sorted(missing)}"


def test_datasource_loki_назван_loki():
    """Ссылка в рейле «наблюдаемость» ищет datasource по имени Loki (template.html)."""
    ds = _yaml().safe_load((DEPLOY / "grafana" / "provisioning" / "datasources" / "loki.yml")
                           .read_text(encoding="utf-8"))
    assert any(d.get("name") == "Loki" for d in ds["datasources"])


def test_datasource_tempo_назван_tempo():
    """Ссылка «OpenTelemetry» в рейле ищет datasource по имени Tempo (P1-7)."""
    ds = _yaml().safe_load((DEPLOY / "grafana" / "provisioning" / "datasources" / "tempo.yml")
                           .read_text(encoding="utf-8"))
    assert any(d.get("name") == "Tempo" for d in ds["datasources"])


def test_worker_скрипт_держит_обещания():
    """P2-4: worker-реплика — cgroup-скоуп с лимитами, тот же образ и том, не занимает 8091.

    Обещания §7в/§7а ломаются молча: порт без override роняет второй контейнер на
    EADDRINUSE (--network host), отсутствие тома теряет память прогонов, роль не
    worker — реплика ничего не исполняет. Проверяем статически, без Docker.
    """
    text = (OPS / "deploy-worker.sh").read_text(encoding="utf-8")
    assert '-e ABOP_ROLE=worker' in text, "роль обязана перекрывать .env (там может быть api)"
    assert '--env-file "$ENVF"' in text and '-e ABOP_RUN_WORKERS' in text
    assert '-v "$VOL":/root/.ape' in text and 'VOL=abop_ape' in text, "общий canonical store"
    assert 'abop-webapi' in text and 'docker build' in text, "тот же образ, что API"
    assert '--memory "$ABOP_WORKER_MEM"' in text and '--cpus "$ABOP_WORKER_CPUS"' in text, \
        "лимиты cgroup данными env хоста (как у deploy-webapi.sh)"
    assert '--host 127.0.0.1 --port "$PORT"' in text and 'ABOP_WORKER_PORT:-8092' in text, \
        "8091 занят API: HTTP воркера — свой порт и только локально"
    assert 'run_queue.started' in text, "здоровье воркера видно в журнале, не только в HTTP"
    assert '--restart unless-stopped' in text

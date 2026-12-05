#!/usr/bin/env bash
# Канонический деплой ABOP Web API (server-1). ЖЁСТКО фиксирует зависимости, чтобы перенакат
# НЕ терял данные:
#   1) том abop_ape:/root/.ape — canonical store (doc1c/ref1c/…), рецепты, коннекторы, память.
#      БЕЗ этого тома данные Data Plane живут в эфемерной ФС контейнера и пропадают при redeploy.
#   2) --env-file .env — все интеграции/токены.
#   3) --restart unless-stopped — переживает рестарт демона.
# Рецепты/коннекторы/агенты/прогоны дублируются в Postgres (dp_recipes/dp_connectors/…),
# но ЭМИТИРОВАННЫЕ канонические записи (jsonl) — только в томе. Том обязателен.
set -euo pipefail
cd /opt/abop

IMG=abop-webapi
VOL=abop_ape                 # <-- НЕ МЕНЯТЬ имя: в нём вся история Data Plane
ENVF=/opt/abop/.env

echo "[deploy] build image $IMG"
docker build -q -f Dockerfile.webapi -t "$IMG" . >/dev/null

# том создаётся автоматически при первом run; проверим, что он есть/не пуст (диагностика)
if docker volume inspect "$VOL" >/dev/null 2>&1; then
  echo "[deploy] volume $VOL exists (canonical store сохранится)"
else
  echo "[deploy] volume $VOL will be created (первый запуск — Data Plane наполнить рецептами)"
fi

echo "[deploy] restart container"
# FR-8 (ADR-090): лимиты контейнера API — значения данными из env ХОСТА (в .env их нет:
# это эксплуатация бокса, не конфигурация приложения); не заданы → без лимитов
LIMITS=()
[ -n "${ABOP_WEBAPI_MEM:-}" ]  && LIMITS+=(--memory "$ABOP_WEBAPI_MEM")
[ -n "${ABOP_WEBAPI_CPUS:-}" ] && LIMITS+=(--cpus "$ABOP_WEBAPI_CPUS")
docker rm -f "$IMG" >/dev/null 2>&1 || true
docker run -d --name "$IMG" --network host --restart unless-stopped \
  --env-file "$ENVF" -v "$VOL":/root/.ape "${LIMITS[@]}" "$IMG" >/dev/null

# контейнер поднимает схемы и сид шаблонов дольше 5 с: ждём до 60 с, иначе каждый деплой
# заканчивался ложным «health-check не прошёл» при живом сервисе
for i in $(seq 1 30); do
  curl -sf http://127.0.0.1:8091/api/health >/dev/null && break
  sleep 2
done
if curl -sf http://127.0.0.1:8091/api/health >/dev/null; then
  echo "[deploy] health-ok"
else
  echo "[deploy] ВНИМАНИЕ: health-check не прошёл" >&2
  exit 1
fi

# P0-2: песочница включена по умолчанию — без раннера расчёты получат честный отказ
# SandboxUnavailable. Не валим деплой (API жив и без неё), но говорим, что сделать.
if ! curl -sf http://127.0.0.1:8790/health >/dev/null; then
  echo "[deploy] ВНИМАНИЕ: раннер песочницы 127.0.0.1:8790 не отвечает —" >&2
  echo "[deploy]            запустите: bash ops/deploy-sandbox-runner.sh  (или ABOP_SANDBOX=0 в .env)" >&2
fi

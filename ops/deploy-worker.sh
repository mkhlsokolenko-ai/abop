#!/usr/bin/env bash
# P2-4: worker-реплика прогонов (server-1), cgroup-скоуп с лимитами.
#
# Тот же образ, что API-реплика, но роль worker: задания очереди исполняет ЗДЕСЬ,
# API-реплика остаётся отзывчивой (§7в). Контейнер = cgroup-скоуп: залп прогонов
# не душит соседей бокса (Redmine/Keycloak/MinIO) и не съедает память до второго
# потребителя. Лимиты — данными из env ХОСТА (эксплуатация бокса, не конфигурация
# приложения): ABOP_WORKER_MEM (например 1g), ABOP_WORKER_CPUS (например 1.5);
# не заданы → без лимитов, как у deploy-webapi.sh.
#
# Порядок смены топологии (§7в): поднять ЭТОТ контейнер ДО перевода API в роль api —
# исполнение не прерывается ни на секунду. Откат: docker rm -f abop-worker и убрать
# ABOP_ROLE=api из .env (API снова берёт задания сам).
#
# Очередь общая: FOR UPDATE SKIP LOCKED — воркеры любой реплики берут свои задания
# (§7а). Том abop_ape общий на хосте: память прогонов и архив доски переживают
# пересоздание контейнера.
set -euo pipefail
cd /opt/abop

IMG=abop-webapi          # тот же образ, что API-реплика (собирает deploy-webapi.sh)
NAME=abop-worker
VOL=abop_ape             # <-- НЕ МЕНЯТЬ: canonical store, память прогонов
ENVF=/opt/abop/.env
PORT="${ABOP_WORKER_PORT:-8092}"   # 8091 занят API: HTTP воркера — только локально
WORKERS="${ABOP_RUN_WORKERS:-4}"

# образ обычно уже собран deploy-webapi.sh; одиночный запуск воркера тоже должен работать
docker image inspect "$IMG" >/dev/null 2>&1 || docker build -q -f Dockerfile.webapi -t "$IMG" . >/dev/null

if docker volume inspect "$VOL" >/dev/null 2>&1; then
  echo "[worker] volume $VOL exists (canonical store общий с API)"
else
  echo "[worker] volume $VOL will be created" >&2
  echo "[worker] ВНИМАНИЕ: поднимите сперва API (deploy-webapi.sh) — иначе пустой store" >&2
fi

LIMITS=()
[ -n "${ABOP_WORKER_MEM:-}" ]  && LIMITS+=(--memory "$ABOP_WORKER_MEM")
[ -n "${ABOP_WORKER_CPUS:-}" ] && LIMITS+=(--cpus "$ABOP_WORKER_CPUS")

docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" --network host --restart unless-stopped \
  --env-file "$ENVF" -e ABOP_ROLE=worker -e ABOP_RUN_WORKERS="$WORKERS" \
  -v "$VOL":/root/.ape "${LIMITS[@]}" \
  "$IMG" uvicorn server.web_api:app --host 127.0.0.1 --port "$PORT" >/dev/null

# worker поднимает схемы и сид шаблонов как и API (до 60 с); HTTP не нужен наружу —
# проверяем локальный health и ЖУРНАЛ: run_queue.started обязан нести role=worker
for i in $(seq 1 30); do
  curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 && break
  sleep 2
done
if curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
  echo "[worker] health-ok (127.0.0.1:$PORT, наружу не торчит)"
else
  echo "[worker] ВНИМАНИЕ: health-check не прошёл (порт $PORT)" >&2
  exit 1
fi
if docker logs "$NAME" 2>&1 | grep -q '"run_queue.started"'; then
  docker logs "$NAME" 2>&1 | grep '"run_queue.started"' | tail -1
else
  echo "[worker] ВНИМАНИЕ: run_queue.started нет в журнале — воркеры не поднялись" >&2
  exit 1
fi

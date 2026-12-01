#!/usr/bin/env bash
# Песочница sandbox_python (FR-6/ADR-090): раннер + образ исполнения. Запускать на
# server-1 из /opt/abop. Поднимает:
#   abop-sandbox:latest — образ ИСПОЛНЕНИЯ (Dockerfile.sandbox: pandas/numpy/openpyxl)
#   abop-sbx-runner     — HTTP-раннер: API ходит на ABOP_SANDBOX_RUNNER с X-Runner-Key
# Секрет берётся из /opt/abop/.env (ABOP_RUNNER_KEY); отсутствующий ключ генерируется
# и дописывается туда же — .env остаётся единственным источником.
# Раннер в host-сети, слушает 127.0.0.1:8790. /tmp пробрасывается 1:1: пути bind-томов
# контейнеров резолит ДЕМОН хоста — путь, созданный раннером, должен существовать на хосте.
set -euo pipefail
cd /opt/abop

KEY="$(grep -E '^ABOP_RUNNER_KEY=' .env | cut -d= -f2- || true)"
if [ -z "${KEY// /}" ]; then
  KEY="$(head -c 32 /dev/urandom | base64 | tr -d '/+=' | head -c 32)"
  printf '\nABOP_RUNNER_KEY=%s\n' "$KEY" >> .env
  echo "[sandbox] ABOP_RUNNER_KEY сгенерирован и дописан в .env"
fi

echo "[sandbox] build abop-sandbox:latest (pandas/numpy/openpyxl — первый раз качает ~100 МБ)"
docker build -q -f ops/sandbox-runner/Dockerfile.sandbox -t abop-sandbox:latest ops/sandbox-runner >/dev/null

echo "[sandbox] build abop-sbx-runner"
docker build -q -f ops/sandbox-runner/Dockerfile -t abop-sbx-runner ops/sandbox-runner >/dev/null

echo "[sandbox] egress-периметр (срез 4): squid-образ, сеть abop-egress, DOCKER-USER"
bash ops/deploy-egress.sh

echo "[sandbox] restart container"
docker rm -f abop-sbx-runner >/dev/null 2>&1 || true
# /sys/fs/cgroup:ro — учёт цпу-сек (нить читает cpu.stat живого контейнера);
# секреты — read-only, значения не покидают раннер (пишет владелец в
# /opt/abop-runner-secrets, deploy-egress.sh держит каталог root:700)
docker run -d --name abop-sbx-runner --network host --restart unless-stopped \
  -e ABOP_RUNNER_KEY="$KEY" -e ABOP_SANDBOX_IMAGE=abop-sandbox:latest \
  -v /var/run/docker.sock:/var/run/docker.sock -v /tmp:/tmp \
  -v /sys/fs/cgroup:/sys/fs/cgroup:ro \
  -v /opt/abop-runner-secrets:/secrets:ro abop-sbx-runner >/dev/null

for i in $(seq 1 15); do
  curl -sf http://127.0.0.1:8790/health >/dev/null && break
  sleep 2
done
if curl -sf http://127.0.0.1:8790/health >/dev/null; then
  echo "[sandbox] health-ok"
else
  echo "[sandbox] ВНИМАНИЕ: health-check не прошёл" >&2
  docker logs --tail 20 abop-sbx-runner >&2 || true
  exit 1
fi

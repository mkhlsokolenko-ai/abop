#!/usr/bin/env bash
# Пересоздание коннектора на server-2, когда systems.env принадлежит root (slava без sudo).
# Env живого контейнера выгружается во временный файл 600 и удаляется trap'ом; секреты
# не попадают в репозиторий и не остаются на диске. Запуск:
#   ssh -F <cfg> pilot 'cat > /tmp/recreate-connector.sh && bash /tmp/recreate-connector.sh' < ops/recreate-connector.sh
set -euo pipefail
cd /tmp

TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
docker exec abop-connector env > "$TMP"
N="$(wc -l < "$TMP")"
if [ "$N" -lt 10 ]; then
  echo "[connector] env подозрительно мал ($N строк) — пересоздание отменено, старый контейнер жив"
  exit 1
fi
chmod 600 "$TMP"

docker rm -f abop-connector >/dev/null
docker run -d --name abop-connector --restart unless-stopped --network host \
  --env-file "$TMP" -v abop_connector:/data abop-connector >/dev/null

for i in $(seq 1 10); do
  curl -sf http://127.0.0.1:9105/healthz >/dev/null && break
  sleep 2
done
if ! curl -sf http://127.0.0.1:9105/healthz >/dev/null; then
  echo "[connector] ВНИМАНИЕ: healthz не прошёл" >&2
  docker logs --tail 30 abop-connector >&2 || true
  exit 1
fi
echo "[connector] healthz-ok"
docker logs --tail 6 abop-connector || true

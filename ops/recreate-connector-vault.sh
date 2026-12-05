#!/usr/bin/env bash
# Пересоздание коннектора на server-2 с секретами из OpenBao (P0-4, 06.12).
# Env живого контейнера выгружается во временный файл 600; ключи внешних систем
# вычёркиваются из env (их источник — KV `secret/abop/connectors` на server-1,
# доступ через обратный SSH-туннель на 127.0.0.1:8200) и удаляются trap'ом.
#
# Запуск на server-2 (slava), токен — с policy `connector`, только read:
#   VAULT_TOKEN_CONNECTOR=<токен> bash ops/recreate-connector-vault.sh
set -euo pipefail
cd /tmp

TMP="$(mktemp)"
CLEAN="${TMP}.clean"
trap 'rm -f "$TMP" "$CLEAN"' EXIT

docker exec abop-connector env > "$TMP"
N="$(wc -l < "$TMP")"
if [ "$N" -lt 10 ]; then
  echo "[connector] env подозрительно мал ($N строк) — пересоздание отменено, старый контейнер жив"
  exit 1
fi
chmod 600 "$TMP"

# Секреты уходят в менеджер: в env контейнера их быть не должно (явный env сильнее Vault
# по контракту коннектора — иначе переключение было бы декорацией).
grep -vE '^(REDMINE_API_KEY|OPENPROJECT_TOKEN|DOLIBARR_API_KEY|BOOKSTACK_TOKEN|MINIO_KEY|MINIO_SECRET|NOCODB_TOKEN|GITEA_TOKEN|ABOP_KAFKA_SASL_PASSWORD|ABOP_SECRETS_BACKEND|VAULT_ADDR|VAULT_TOKEN|ABOP_CONNECTOR_VAULT_PATH)=' \
  "$TMP" > "$CLEAN"
cat >> "$CLEAN" <<EOF
ABOP_SECRETS_BACKEND=vault
VAULT_ADDR=http://127.0.0.1:8200
VAULT_TOKEN=${VAULT_TOKEN_CONNECTOR:?нужен VAULT_TOKEN_CONNECTOR — токен с policy connector}
ABOP_CONNECTOR_VAULT_PATH=abop/connectors
EOF
chmod 600 "$CLEAN"

docker rm -f abop-connector >/dev/null
docker run -d --name abop-connector --restart unless-stopped --network host \
  --env-file "$CLEAN" -v abop_connector:/data abop-connector >/dev/null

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
docker logs --tail 8 abop-connector || true

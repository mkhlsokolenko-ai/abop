#!/usr/bin/env bash
# Политика `connector` (только read пути коннектора) + сервис-токен для server-2 (P0-4, 06.12).
# Запуск на server-1 (root). Токен лежит в /root/openbao-connector-token (600), повторный
# запуск переиспользует живой токен и политику обновляет.
set -euo pipefail

ADDR=http://127.0.0.1:8200
NAME=openbao
INIT=/root/openbao-init.json
TOKFILE=/root/openbao-connector-token

ROOT="$(python3 -c "import json;print(json.load(open('$INIT'))['root_token'])")"

cat > /opt/abop/openbao/connector-policy.hcl <<'HCL'
path "secret/data/abop/connectors" {
  capabilities = ["read"]
}
path "secret/metadata/abop/connectors" {
  capabilities = ["read"]
}
HCL
docker exec -i -e VAULT_ADDR="$ADDR" -e VAULT_TOKEN="$ROOT" "$NAME" \
  bao policy write connector - < /opt/abop/openbao/connector-policy.hcl >/dev/null

if [ ! -s "$TOKFILE" ] || ! docker exec -e VAULT_ADDR="$ADDR" -e VAULT_TOKEN="$(cat "$TOKFILE")" \
     "$NAME" bao token lookup >/dev/null 2>&1; then
  docker exec -e VAULT_ADDR="$ADDR" -e VAULT_TOKEN="$ROOT" "$NAME" \
    bao token create -policy=connector -ttl=8760h -renewable=true -format=json \
    | python3 -c 'import sys,json;print(json.load(sys.stdin)["auth"]["client_token"])' > "$TOKFILE"
  chmod 600 "$TOKFILE"
fi
echo "[openbao] policy connector готова; токен — $TOKFILE (600)"

#!/usr/bin/env bash
# OpenBao (форк Vault, KV v2) на server-1 для P0-4. Слушает ТОЛЬКО 127.0.0.1:8200.
# Данные — том openbao_data; unseal-ключи и root token — /root/openbao-init.json (600),
# в чат и логи не печатаются. Приложение ходит своим токеном (policy abop), он
# дописывается в /opt/abop/.env. Повторный запуск идемпотентен: существующие данные
# и токен не пересоздаются, запечатанный сервер распечатывается.
set -euo pipefail
cd /opt/abop

IMG="openbao/openbao:latest"
NAME="openbao"
INIT="/root/openbao-init.json"
ENVF="/opt/abop/.env"
ADDR="http://127.0.0.1:8200"

mkdir -p /opt/abop/openbao
cat > /opt/abop/openbao/openbao.hcl <<'HCL'
ui = true
api_addr      = "http://127.0.0.1:8200"
cluster_addr  = "http://127.0.0.1:8201"
listener "tcp" {
  address         = "127.0.0.1:8200"
  cluster_address = "127.0.0.1:8201"
  tls_disable     = 1
}
# OpenBao 2.7 не содержит бэкенда file: штатное хранилище — integrated raft.
storage "raft" {
  path    = "/openbao/raft"
  node_id = "abop-1"
}
default_lease_ttl = "8760h"
max_lease_ttl     = "87600h"
HCL

cat > /opt/abop/openbao/policy.hcl <<'HCL'
path "secret/data/abop/*" {
  capabilities = ["create", "read", "update", "delete"]
}
path "secret/metadata/abop/*" {
  capabilities = ["read", "list", "delete"]
}
HCL

echo "[openbao] pull $IMG"
docker pull -q "$IMG" >/dev/null
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" --network host --restart unless-stopped \
  -v openbao_data:/openbao/raft \
  -v /opt/abop/openbao/openbao.hcl:/openbao/server.hcl:ro \
  "$IMG" server -config=/openbao/server.hcl >/dev/null

bao() { docker exec -e VAULT_ADDR="$ADDR" "$NAME" bao "$@"; }

echo "[openbao] ждём API"
for i in $(seq 1 30); do
  curl -s -o /dev/null "$ADDR/v1/sys/health" && break
  sleep 1
done
if ! curl -s -o /dev/null "$ADDR/v1/sys/health"; then
  echo "[openbao] ВНИМАНИЕ: API не поднялся" >&2
  docker logs --tail 30 "$NAME" >&2 || true
  exit 1
fi

if [ ! -f "$INIT" ]; then
  docker exec -e VAULT_ADDR="$ADDR" "$NAME" bao operator init \
    -key-shares=5 -key-threshold=3 -format=json > "$INIT"
  chmod 600 "$INIT"
  echo "[openbao] инициализирован: unseal-ключи и root token — $INIT (600)"
fi

read -r -d '' PY_PARSE <<'PY' || true
import json, sys
d = json.load(open(sys.argv[1]))
if sys.argv[2] == "root":
    print(d["root_token"])
else:
    print("\n".join(d["unseal_keys_b64"][:3]))
PY

STATUS="$(bao status -format=json 2>/dev/null || true)"
SEALED="$(printf '%s' "$STATUS" | python3 -c 'import sys,json;print(json.load(sys.stdin).get("sealed"))' 2>/dev/null || true)"
if [ "$SEALED" != "False" ]; then
  echo "[openbao] распечатываем (3 из 5 ключей)"
  python3 -c "$PY_PARSE" "$INIT" unseal | while IFS= read -r k; do
    [ -n "$k" ] && bao operator unseal "$k" >/dev/null
  done
fi
STATUS="$(bao status -format=json 2>/dev/null || true)"
SEALED="$(printf '%s' "$STATUS" | python3 -c 'import sys,json;print(json.load(sys.stdin).get("sealed"))' 2>/dev/null || true)"
if [ "$SEALED" != "False" ]; then
  echo "[openbao] ВНИМАНИЕ: остался запечатанным" >&2
  exit 1
fi

ROOT="$(python3 -c "$PY_PARSE" "$INIT" root)"
# OpenBao 2.7: псевдоним kv-v2 убран — включаем KV v2 явно через -version=2.
bao secrets enable -path=secret -version=2 kv >/dev/null 2>&1 || true
docker exec -i -e VAULT_ADDR="$ADDR" -e VAULT_TOKEN="$ROOT" "$NAME" \
  bao policy write abop - < /opt/abop/openbao/policy.hcl >/dev/null

# Токен приложения: существующий не трогаем, иначе создаём (политика abop, год).
TOKEN="$(grep -E '^VAULT_TOKEN=' "$ENVF" | head -1 | cut -d= -f2- || true)"
if [ -z "${TOKEN// /}" ] || ! docker exec -e VAULT_ADDR="$ADDR" -e VAULT_TOKEN="$TOKEN" "$NAME" bao token lookup >/dev/null 2>&1; then
  TOKEN="$(docker exec -e VAULT_ADDR="$ADDR" -e VAULT_TOKEN="$ROOT" "$NAME" \
    bao token create -policy=abop -ttl=8760h -renewable=true -format=json \
    | python3 -c 'import sys,json;print(json.load(sys.stdin)["auth"]["client_token"])')"
fi

cp -p "$ENVF" "${ENVF}.bak-openbao"
chmod 600 "${ENVF}.bak-openbao"
grep -vE '^(ABOP_SECRETS_BACKEND|VAULT_ADDR|VAULT_TOKEN)=' "$ENVF" > "${ENVF}.tmp" || true
{
  echo 'ABOP_SECRETS_BACKEND=vault'
  echo "VAULT_ADDR=$ADDR"
  echo "VAULT_TOKEN=$TOKEN"
} >> "${ENVF}.tmp"
mv "${ENVF}.tmp" "$ENVF"
chmod 600 "$ENVF"
echo "[openbao] готово: $ADDR, том openbao_data, политика abop; .env обновлён (резерв ${ENVF}.bak-openbao)"

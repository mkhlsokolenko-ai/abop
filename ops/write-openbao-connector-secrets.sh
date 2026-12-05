#!/usr/bin/env bash
# Запись секретов коннектора в KV `secret/abop/connectors` (P0-4, 06.12).
# На вход — JSON-файл с плоским словарём «имя env → значение» (600, удаляется после записи).
# Запуск на server-1 (root): bash ops/write-openbao-connector-secrets.sh [/tmp/файл.json]
# Значения не печатаются: в выводе только число ключей и код ответа.
set -euo pipefail

FILE="${1:-/tmp/connector-secrets.json}"
[ -s "$FILE" ] || { echo "[openbao] нет файла секретов: $FILE" >&2; exit 1; }
chmod 600 "$FILE"
VAULT_ADDR="$(grep -E '^VAULT_ADDR=' /opt/abop/.env | head -1 | cut -d= -f2- || true)"
VAULT_TOKEN="$(grep -E '^VAULT_TOKEN=' /opt/abop/.env | head -1 | cut -d= -f2- || true)"
: "${VAULT_ADDR:?VAULT_ADDR не найден в /opt/abop/.env}"
: "${VAULT_TOKEN:?VAULT_TOKEN не найден в /opt/abop/.env}"

VAULT_ADDR="$VAULT_ADDR" VAULT_TOKEN="$VAULT_TOKEN" python3 - "$FILE" <<'PY'
import json, os, sys, urllib.request

data = json.load(open(sys.argv[1], encoding="utf-8"))
if not isinstance(data, dict) or not data:
    raise SystemExit("[openbao] пустой или не словарь — запись отменена")
req = urllib.request.Request(
    f"{os.environ['VAULT_ADDR'].rstrip('/')}/v1/secret/data/abop/connectors",
    data=json.dumps({"data": data}).encode(),
    headers={"X-Vault-Token": os.environ["VAULT_TOKEN"], "Content-Type": "application/json"},
    method="POST")
with urllib.request.urlopen(req, timeout=10) as r:
    print(f"[openbao] секретов записано: {len(data)} (код {r.status})")
PY

rm -f "$FILE"

#!/usr/bin/env bash
# Полная выкатка секретов коннектора в OpenBao (P0-4, 06.12). Запуск С МАШИНЫ ВЛАДЕЛЬЦА.
# Цепочка: обратный SSH-туннель server-1 → server-2, политика+токен `connector`,
# запись секретов из env коннектора в KV, пересоздание коннектора с ABOP_SECRETS_BACKEND=vault.
# Значения секретов не печатаются и на диске не остаются (временные файлы 600, trap).
#
#   SSHCONF=/c/Temp/abopssh/config bash ops/deploy-openbao-connector.sh
set -euo pipefail
CFG=${SSHCONF:-/c/Temp/abopssh/config}
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
S1=(ssh -F "$CFG" server-1)
S2=(ssh -F "$CFG" pilot)

# 1. Скрипты на серверы.
"${S1[@]}" 'mkdir -p /opt/abop/ops'
"${S1[@]}" 'cat > /opt/abop/ops/deploy-openbao-tunnel.sh && chmod 700 /opt/abop/ops/deploy-openbao-tunnel.sh' \
  < "$ROOT/ops/deploy-openbao-tunnel.sh"
"${S1[@]}" 'cat > /opt/abop/ops/openbao-connector-token.sh && chmod 700 /opt/abop/ops/openbao-connector-token.sh' \
  < "$ROOT/ops/openbao-connector-token.sh"
"${S1[@]}" 'cat > /opt/abop/ops/write-openbao-connector-secrets.sh && chmod 700 /opt/abop/ops/write-openbao-connector-secrets.sh' \
  < "$ROOT/ops/write-openbao-connector-secrets.sh"
"${S2[@]}" 'cat > /tmp/recreate-connector-vault.sh && chmod 700 /tmp/recreate-connector-vault.sh' \
  < "$ROOT/ops/recreate-connector-vault.sh"

# 2. Туннель: ключ и юнит на server-1, публичная часть — в authorized_keys slava на server-2.
"${S1[@]}" 'bash /opt/abop/ops/deploy-openbao-tunnel.sh' || true
PUB="$("${S1[@]}" 'cat /root/.ssh/abop-tunnel.pub')"
"${S2[@]}" "mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys && { grep -qxF '$PUB' ~/.ssh/authorized_keys || echo '$PUB' >> ~/.ssh/authorized_keys; }"
"${S1[@]}" 'systemctl restart openbao-tunnel.service && sleep 3 && systemctl is-active openbao-tunnel.service'
if [ "$("${S2[@]}" 'curl -s -o /dev/null -w "%{http_code}" --max-time 5 http://127.0.0.1:8200/v1/sys/health')" != "200" ]; then
  echo "[connector] туннель не поднялся — проверьте systemctl status openbao-tunnel на server-1" >&2
  exit 1
fi
echo "[connector] туннель ok: server-2 127.0.0.1:8200 → OpenBao"

# 3. Политика `connector` и сервис-токен.
"${S1[@]}" 'bash /opt/abop/ops/openbao-connector-token.sh'
TOK="$("${S1[@]}" 'cat /root/openbao-connector-token')"

# 4. Секреты из env живого коннектора → KV secret/abop/connectors.
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
chmod 600 "$TMP"
"${S2[@]}" 'docker exec abop-connector env' | PYTHONIOENCODING=utf-8 python3 -c '
import json, sys
имена = {"REDMINE_API_KEY", "OPENPROJECT_TOKEN", "DOLIBARR_API_KEY", "BOOKSTACK_TOKEN",
         "MINIO_KEY", "MINIO_SECRET", "NOCODB_TOKEN", "GITEA_TOKEN", "ABOP_KAFKA_SASL_PASSWORD"}
out = {}
for строка in sys.stdin:
    имя, sep, значение = строка.rstrip("\n").partition("=")
    if sep and имя in имена and значение:
        out[имя] = значение
json.dump(out, sys.stdout)
print(len(out), file=sys.stderr)
' > "$TMP"
[ -s "$TMP" ] || { echo "[connector] в env нет известных секретов — стоп" >&2; exit 1; }
"${S1[@]}" 'cat > /tmp/connector-secrets.json && chmod 600 /tmp/connector-secrets.json' < "$TMP"
rm -f "$TMP"; trap - EXIT
"${S1[@]}" 'bash /opt/abop/ops/write-openbao-connector-secrets.sh'

# 5. Пересоздание коннектора: секреты вычеркнуты из env, добавлены VAULT_*.
"${S2[@]}" "VAULT_TOKEN_CONNECTOR='$TOK' bash /tmp/recreate-connector-vault.sh"
"${S2[@]}" 'rm -f /tmp/recreate-connector-vault.sh'
echo "[connector] готово"

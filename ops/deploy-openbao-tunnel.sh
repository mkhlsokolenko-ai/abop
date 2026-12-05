#!/usr/bin/env bash
# Обратный SSH-туннель server-1 → server-2 для секретов коннектора (P0-4, 06.12).
# На server-2 открывается 127.0.0.1:8200, ведущий в OpenBao на server-1 — коннектор
# работает с --network host и ходит на localhost. Наружу OpenBao по-прежнему не смотрит.
#
# Публичный ключ /root/.ssh/abop-tunnel надо ОДИН раз положить в
# ~/.ssh/authorized_keys пользователя slava на server-2 — скрипт печатает его в конце.
# Запуск на server-1: bash ops/deploy-openbao-tunnel.sh
set -euo pipefail

KEY=/root/.ssh/abop-tunnel
TARGET=${TUNNEL_TARGET:-slava@201.51.5.24}
UNIT=/etc/systemd/system/openbao-tunnel.service

install -d -m 700 /root/.ssh
if [ ! -f "$KEY" ]; then
  ssh-keygen -t ed25519 -N "" -C abop-openbao-tunnel -f "$KEY" >/dev/null
fi
chmod 600 "$KEY"

cat > "$UNIT" <<UNIT
[Unit]
Description=ABOP: reverse SSH tunnel OpenBao -> server-2 (127.0.0.1:8200)
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=/usr/bin/ssh -NT -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o StrictHostKeyChecking=accept-new -i $KEY -R 127.0.0.1:8200:127.0.0.1:8200 $TARGET
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable openbao-tunnel.service >/dev/null
systemctl restart openbao-tunnel.service
sleep 3
systemctl --no-pager --lines=5 status openbao-tunnel.service || true

if ssh -i "$KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new "$TARGET" \
     'curl -s -o /dev/null -w "%{http_code}" --max-time 5 http://127.0.0.1:8200/v1/sys/health' \
     | grep -q '^200$'; then
  echo "[tunnel] ok: на server-2 127.0.0.1:8200 отвечает 200"
else
  echo "[tunnel] ВНИМАНИЕ: туннель не прошёл. Добавьте ключ на server-2 (slava):" >&2
  cat "$KEY.pub" >&2
  echo "[tunnel] затем: systemctl restart openbao-tunnel" >&2
  exit 1
fi

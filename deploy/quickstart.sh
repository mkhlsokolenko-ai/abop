#!/usr/bin/env bash
# ABOP: разворот в 2 клика (ранбук P2-5-док, 08.12).
#
#   Клик 1: bash deploy/quickstart.sh
#   Клик 2: открыть http://127.0.0.1:8091
#
# Что делает: генерирует .env со случайным паролем Postgres (ROUTEAI_API_KEY
# остаётся пустым — стенд поднимется, а прогоны честно откажут «модель не
# настроена», не притворяясь), поднимает ядро (Postgres + Web API), ждёт health.
# Уже есть .env — не трогает: осознанная конфигурация сильнее генератора.
# Прогоны без ключа модели не работают: впишите ROUTEAI_API_KEY (или свой
# LOCAL_LLM_BASE_URL) в .env и `docker compose up -d` — подхватится без пересборки.
set -euo pipefail
cd "$(dirname "$0")"

PORT="${ABOP_PORT:-8091}"
HEALTH="http://127.0.0.1:${PORT}/api/health"

if [ ! -f .env ]; then
  PG_PASS="$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20)"
  cat > .env <<EOF
# Сгенерировано quickstart.sh $(date +%F). Полный набор переменных — .env.example и docs/DEPLOY.md §6.
PG_PASSWORD=${PG_PASS}
ROUTEAI_API_KEY=
ABOP_DEV_AUTH=1
EOF
  echo "[quickstart] .env создан (пароль PG сгенерирован; ключ моделей впишете сами)"
else
  echo "[quickstart] .env уже есть — использую как есть"
fi

echo "[quickstart] поднимаю ядро (Postgres + Web API)"
docker compose up -d --build

echo -n "[quickstart] жду health"
for _ in $(seq 1 60); do
  if curl -sf "$HEALTH" >/dev/null 2>&1; then echo " ok"; break; fi
  echo -n "."; sleep 2
  if [ "$_" = "60" ]; then echo; echo "[quickstart] health не дождались: $HEALTH — смотри docker compose logs webapi"; exit 1; fi
done

cat <<EOF

[quickstart] готово — 2-й клик: откройте http://127.0.0.1:${PORT}/
  вход: ABOP_DEV_AUTH=1 (аноним = admin, только 127.0.0.1)
  прогоны: впишите ROUTEAI_API_KEY в deploy/.env, затем docker compose up -d
  прод-вход и наблюдаемость: профили auth / obs / bus — deploy/README.md
EOF

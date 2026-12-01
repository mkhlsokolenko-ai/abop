#!/usr/bin/env bash
# Срез 4 (ADR-102): egress-периметр сетевых тулов на server-1. Три части:
#   1) образ abop-squid:latest — раннер поднимает его per-call с ACL из доменов
#      записи тулa (ops/sandbox-runner/Dockerfile.egress)
#   2) сеть abop-egress — тулы с сетью получают только её; squid двужильный
#      (default bridge для выхода + abop-egress для тулов)
#   3) правила DOCKER-USER — из подсети abop-egress наружу можно ТОЛЬКО к squid:3128
#      внутри сети. Без этого whitelist враньё: у docker-bridge по умолчанию NAT
#      на весь мир, тул ушёл бы мимо прокси.
# Идемпотентен: повторный запуск ничего не ломает. ПРАВИЛА НЕ ПЕРЕЖИВАЮТ ребут
# хоста (docker восстанавливает свои цепочки, наши — нет): после ребута server-1
# прогнать снова (деплой раннера вызывает этот скрипт сам).
set -euo pipefail
cd /opt/abop

echo "[egress] build abop-squid:latest (alpine+squid)"
docker build -q -f ops/sandbox-runner/Dockerfile.egress -t abop-squid:latest ops/sandbox-runner >/dev/null

docker network inspect abop-egress >/dev/null 2>&1 || docker network create abop-egress >/dev/null
SUBNET="$(docker network inspect abop-egress -f '{{(index .IPAM.Config 0).Subnet}}')"
echo "[egress] сеть abop-egress: $SUBNET"

add_rule() {  # add_rule "<спека iptables>" — без дублей при повторах
  iptables -C DOCKER-USER $1 2>/dev/null || iptables -I DOCKER-USER 1 $1
}
# СНАЧАЛА общий DROP, ПОТОМ точечный ACCEPT над ним (вставка в позицию 1):
# из egress-подсети — только к squid:3128 внутри этой же подсети.
add_rule "-s $SUBNET -j DROP"
add_rule "-s $SUBNET -d $SUBNET -p tcp --dport 3128 -j ACCEPT"

# секреты тулов: файл-хранилище у раннера (KEY=VALUE, root:600), раннер читает
# read-only; владелец кладёт/меняет руками — каталог НЕ попадает в деплой
mkdir -p /opt/abop-runner-secrets
chmod 700 /opt/abop-runner-secrets
echo "[egress] правила DOCKER-USER поставлены; секреты: /opt/abop-runner-secrets"

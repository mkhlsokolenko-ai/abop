#!/bin/bash
# Показатели хоста и контейнеров для Grafana. Один файл на обоих серверах:
#   abop-host-metrics.sh all   — server-1: пишет textfile-файл node-exporter целиком (свой хост,
#                               контейнеры, воркспейсы + показатели server-2, взятые по SSH);
#   abop-host-metrics.sh host  — server-2 (pilot): печатает только строки-выборки; вызывается по
#                               SSH ключу с принудительной командой. Порт node-exporter на pilot
#                               был бы открыт всему интернету (проверено 18.12.2026), поэтому pull.
# Строки HELP/TYPE печатает только режим all: второй такой блок для того же семейства
# текстовый парсер Prometheus отвергает целиком.
set -u
NODE=${ABOP_NODE:-$(hostname)}
OUT=/var/lib/node-exporter/textfile_collector
PILOT=${PILOT:-slava@201.51.5.24}
PILOT_KEY=/root/.ssh/abop_metrics_pilot

out() {  # out 'metric{labels}' значение — пустое или не числовое пропускается: одна кривая строка
         # заставила бы коллектор отбросить весь файл
  case "$2" in ''|*[!0-9.]*) return ;; esac
  printf '%s %s\n' "$1" "$2"
}

emit_host() {
  local n="node=\"$NODE\""
  read -r l1 l5 l15 _ < /proc/loadavg
  out "abop_host_load1{$n}" "$l1"; out "abop_host_load5{$n}" "$l5"; out "abop_host_load15{$n}" "$l15"
  read -r up _ < /proc/uptime
  out "abop_host_uptime_seconds{$n}" "${up%.*}"
  read -r _ user nice system idle iowait irq softirq steal _ < /proc/stat
  local tck; tck=$(getconf CLK_TCK)
  local m
  for m in user nice system idle iowait irq softirq steal; do
    printf 'abop_host_cpu_seconds_total{%s,mode="%s"} ' "$n" "$m"
    awk -v t="$tck" -v v="${!m}" 'BEGIN { printf "%.2f\n", v / t }'
  done
  awk -v n="$n" '
    /^MemTotal:/      { printf "abop_host_memory_total_bytes{%s} %d\n", n, $2 * 1024 }
    /^MemAvailable:/  { printf "abop_host_memory_available_bytes{%s} %d\n", n, $2 * 1024 }
    /^Cached:/        { printf "abop_host_memory_cached_bytes{%s} %d\n", n, $2 * 1024 }
    /^Dirty:/         { printf "abop_host_memory_dirty_bytes{%s} %d\n", n, $2 * 1024 }
    /^SwapTotal:/     { printf "abop_host_memory_swap_total_bytes{%s} %d\n", n, $2 * 1024 }
    /^SwapFree:/      { printf "abop_host_memory_swap_free_bytes{%s} %d\n", n, $2 * 1024 }' /proc/meminfo
  local size avail
  read -r _ size used avail _ < <(df -B1 / | tail -1)
  out "abop_host_filesystem_size_bytes{$n,mountpoint=\"/\"}" "$size"
  out "abop_host_filesystem_avail_bytes{$n,mountpoint=\"/\"}" "$avail"
  awk -v n="$n" 'NR > 2 && $1 !~ /^lo:/ { sub(/:$/, "", $1); rx += $2; tx += $10 }
    END { printf "abop_host_network_receive_bytes_total{%s} %.0f\nabop_host_network_transmit_bytes_total{%s} %.0f\n", n, rx, n, tx }' /proc/net/dev
}

emit_containers() {
  docker ps -aq | xargs -r docker inspect \
    --format '{{.Name}}|{{.State.Status}}|{{.RestartCount}}|{{.State.StartedAt}}|{{.LogPath}}' 2>/dev/null |
  while IFS='|' read -r name state restarts started log; do
    name=${name#/}
    local_up=0; [ "$state" = running ] && local_up=1
    out "abop_container_up{node=\"$NODE\",name=\"$name\",state=\"$state\"}" "$local_up"
    out "abop_container_restarts{node=\"$NODE\",name=\"$name\"}" "${restarts:-0}"
    if [ -n "$started" ] && [ "${started:0:4}" != "0001" ]; then
      out "abop_container_uptime_seconds{node=\"$NODE\",name=\"$name\"}" "$(( $(date +%s) - $(date -d "$started" +%s 2>/dev/null || echo 0) ))"
    fi
    lb=0
    if [ -n "$log" ] && [ "$log" != "<nil>" ] && [ -e "$log" ]; then
      lb=$(stat -c %s "$log" 2>/dev/null || echo 0)
      for seg in "$log".[0-9]*; do
        [ -e "$seg" ] && lb=$((lb + $(stat -c %s "$seg" 2>/dev/null || echo 0)))
      done
    fi
    out "abop_container_log_bytes{node=\"$NODE\",name=\"$name\"}" "$lb"
  done
}

emit_workspaces() {  # только server-1: persistent-каталоги владельцев и домашние тома воркспейсов
  local d v name owner src
  for d in /opt/fabric-gateway/homes/*/; do
    [ -d "$d" ] || continue
    v=$(du -sb "$d" 2>/dev/null | cut -f1)
    out "abop_ws_persist_bytes{node=\"$NODE\",owner=\"$(basename "$d")\"}" "$v"
  done
  docker ps -aq --filter label=coder.owner | xargs -r docker inspect \
    --format '{{.Name}}|{{index .Config.Labels "coder.owner"}}|{{range .Mounts}}{{if eq .Destination "/home/ws/work"}}{{.Source}}{{end}}{{end}}' 2>/dev/null |
  while IFS='|' read -r name owner src; do
    [ -n "$src" ] && [ -d "$src" ] || continue
    v=$(du -sb "$src" 2>/dev/null | cut -f1)
    out "abop_ws_home_bytes{node=\"$NODE\",owner=\"$owner\",workspace=\"${name#/coder-}\"}" "$v"
  done
}

emit_help() {
  local f t h
  while IFS='|' read -r f t h; do
    printf '# HELP %s %s\n# TYPE %s %s\n' "$f" "$h" "$f" "$t"
  done <<'EOF'
abop_container_up|gauge|Контейнер запущен (1) или остановлен (0); state — статус Docker
abop_container_restarts|gauge|Перезапуски контейнера демоном с момента создания
abop_container_uptime_seconds|gauge|Время с последнего запуска контейнера, секунды
abop_container_log_bytes|gauge|Лог контейнера со всеми повёрнутыми сегментами, байты
abop_ws_persist_bytes|gauge|Persistent-каталог владельца воркспейса (история чатов и сессий), байты
abop_ws_home_bytes|gauge|Домашний том воркспейса (/home/ws/work), байты
abop_host_load1|gauge|Нагрузка CPU за 1 минуту
abop_host_load5|gauge|Нагрузка CPU за 5 минут
abop_host_load15|gauge|Нагрузка CPU за 15 минут
abop_host_uptime_seconds|gauge|Время с загрузки хоста, секунды
abop_host_cpu_seconds_total|counter|Процессорное время хоста по режимам ядра, секунды
abop_host_memory_total_bytes|gauge|Оперативная память, всего
abop_host_memory_available_bytes|gauge|Оперативная память, доступно (без кэша и буферов)
abop_host_memory_cached_bytes|gauge|Память в страничном кэше
abop_host_memory_dirty_bytes|gauge|Грязные страницы, ждущие записи на диск
abop_host_memory_swap_total_bytes|gauge|Swap, всего
abop_host_memory_swap_free_bytes|gauge|Swap, свободно
abop_host_filesystem_size_bytes|gauge|Размер корневой файловой системы
abop_host_filesystem_avail_bytes|gauge|Свободно на корневой файловой системе
abop_host_network_receive_bytes_total|counter|Принято сетью хоста (без lo), байты
abop_host_network_transmit_bytes_total|counter|Отправлено сетью хоста (без lo), байты
EOF
}

case "${1:-host}" in
  host)
    emit_host
    emit_containers
    ;;
  all)
    mkdir -p "$OUT"; chmod 755 "$OUT"
    tmp=$(mktemp "$OUT/.infra.XXXXXX")
    {
      emit_help
      emit_host
      emit_containers
      emit_workspaces
      ssh -i "$PILOT_KEY" -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new \
        "$PILOT" 'ABOP_NODE=server-2 "$HOME/abop-host-metrics.sh" host' 2>/dev/null || true
    } > "$tmp"
    chmod 644 "$tmp"
    mv -f "$tmp" "$OUT/abop_infra.prom"
    ;;
  *)
    echo "usage: $0 all|host" >&2; exit 2 ;;
esac

#!/bin/bash
# abop-log-guard — TTL для сегментов логов контейнеров Docker (json-file) и потолок для легаси-контейнеров.
# Docker лимитирует объём (max-size/max-file в daemon.json), но не время хранения: повёрнутые
# сегменты (*-json.log.N) старше TTL_DAYS удаляются здесь. Активный сегмент Docker держит открытым,
# поэтому его не удаляем: у контейнеров, созданных до daemon.json (без max-size), при превышении
# LEGACY_CAP_MB оставляем хвост LEGACY_KEEP_MB (тот же inode — O_APPEND у dockerd продолжает писать).
TTL_DAYS=${TTL_DAYS:-14}
LEGACY_CAP_MB=${LEGACY_CAP_MB:-100}
LEGACY_KEEP_MB=${LEGACY_KEEP_MB:-20}

cut=$(date -d "-${TTL_DAYS} days" +%s)
del=0
# Контейнеры red-team не трогаем (правило владельца): их логи только учитываем в отчёте.
for p in $(docker ps -aq | xargs -r docker inspect --format '{{.Name}} {{.LogPath}}'); do
  name=${p%% *}; p=${p#* }
  [ -n "$p" ] && [ "$p" != "<nil>" ] || continue
  if [ "${name#\/redteam}" != "$name" ] || [ "${name#/rt-}" != "$name" ]; then
    s=$(stat -c %s "$p" 2>/dev/null || echo 0)
    [ "$s" -gt $((LEGACY_CAP_MB * 1048576)) ] && echo "red-team log over cap (not touched): $name $((s / 1048576))MB"
    continue
  fi
  for seg in "$p".[0-9]*; do
    [ -e "$seg" ] || continue
    if [ "$(stat -c %Y "$seg")" -lt "$cut" ]; then rm -f "$seg"; del=$((del + 1)); fi
  done
  if [ -f "$p" ]; then
    size=$(( $(stat -c %s "$p") / 1048576 ))
    if [ "$size" -gt "$LEGACY_CAP_MB" ]; then
      tail -c $((LEGACY_KEEP_MB * 1048576)) "$p" > "$p.tail" && cat "$p.tail" > "$p"; rm -f "$p.tail"
      echo "trimmed $p to ${LEGACY_KEEP_MB}MB (was ${size}MB)"
    fi
  fi
done
echo "abop-log-guard: removed $del rotated segments older than ${TTL_DAYS}d"

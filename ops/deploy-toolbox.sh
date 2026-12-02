#!/usr/bin/env bash
# Сборка каталога тулов (ADR-101): 7 образов abop-toolbox-*. Запускать на server-1
# из /opt/abop. Тег :1 — записи реестра `тул` ссылаются на него; смена тега = правка сида.
set -euo pipefail
cd "$(dirname "$0")/.."

for name in science ocr arch docs tables web pdf; do   # идентификаторы ASCII: серверный bash в locale=C кириллицу не принимает
  echo "[toolbox] собираю abop-toolbox-${name}:1"
  docker build -q -t "abop-toolbox-${name}:1" -f "ops/toolbox/${name}/Dockerfile" "ops/toolbox/${name}"
done
docker images --format '{{.Repository}}:{{.Tag}} {{.Size}}' | grep abop-toolbox | sort
echo "[toolbox] готово. Сид записей: docker exec abop-webapi python scripts/seed_tools.py"

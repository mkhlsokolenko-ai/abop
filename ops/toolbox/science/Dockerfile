# Расчётный тул каталога (ADR-101): толстый слой науки поверх базовой песочницы.
# Сборка на server-1: bash ops/deploy-toolbox.sh
FROM abop-sandbox:latest
RUN pip install --no-cache-dir scipy statsmodels duckdb rapidfuzz ortools extract-msg python-dateutil
COPY tool.py /tool.py
WORKDIR /work

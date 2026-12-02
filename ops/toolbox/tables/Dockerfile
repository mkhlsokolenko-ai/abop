# Тул сводки таблиц (каталог ADR-101): декларативная группировка/меры без кода от модели.
# Сборка на server-1: bash ops/deploy-toolbox.sh
FROM abop-sandbox:latest
RUN pip install --no-cache-dir duckdb pandas openpyxl
COPY tool.py /tool.py
WORKDIR /work

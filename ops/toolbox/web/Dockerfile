# Тул веб-запроса (каталог ADR-101): HTTP к доменам из записи тулa, egress режет раннер.
# Сборка на server-1: bash ops/deploy-toolbox.sh
FROM abop-sandbox:latest
RUN pip install --no-cache-dir httpx
COPY tool.py /tool.py
WORKDIR /work

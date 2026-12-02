# Тул разбора таблиц PDF (каталог ADR-101): текстовый слой, без распознавания (это к OCR-тулу).
# Сборка на server-1: bash ops/deploy-toolbox.sh
FROM abop-sandbox:latest
RUN pip install --no-cache-dir pdfplumber
COPY tool.py /tool.py
WORKDIR /work

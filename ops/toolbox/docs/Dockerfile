# Тул конвертации документов каталога (ADR-101): pandoc + python-docx/pptx.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends pandoc \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir python-docx python-pptx
COPY tool.py /tool.py
WORKDIR /work

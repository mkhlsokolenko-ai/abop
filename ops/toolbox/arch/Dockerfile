# Тул распаковки архивов каталога (ADR-101): bsdtar (zip/tar/7z/rar-чтение) + 7z.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      libarchive-tools p7zip-full zip unzip \
    && rm -rf /var/lib/apt/lists/*
COPY tool.py /tool.py
WORKDIR /work

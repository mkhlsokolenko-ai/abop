# OCR тул каталога (ADR-101): tesseract с русским + английским, PDF через poppler.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng poppler-utils \
    && rm -rf /var/lib/apt/lists/*
COPY tool.py /tool.py
WORKDIR /work

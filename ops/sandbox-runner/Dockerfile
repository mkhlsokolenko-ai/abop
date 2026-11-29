# Runner песочниц (FR-6/ADR-090): API-контейнер НЕ получает docker-socket —
# вместо этого отдельный сервис с docker CLI, к которому API ходит по HTTP с общим секретом.
FROM docker:cli
RUN apk add --no-cache python3 py3-pip && pip3 install --no-cache-dir fastapi uvicorn httpx
COPY runner.py /runner.py
ENV ABOP_SANDBOX_IMAGE=abop-sandbox:latest
EXPOSE 8790
CMD ["python3", "/runner.py"]

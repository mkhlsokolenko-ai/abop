FROM python:3.12-slim
# Личный Telegram-бот ABOP v4: привязка по приглашению, рабочий стол, находки/HITL,
# прогоны и отчёты файлом, права, уведомления, админка. Платформа — ABOP_URL.
# Секреты (ABOP_BOT_TOKEN, ABOP_BOT_SECRET, ABOP_BOT_DB_KEY) — env-файл (OpenBao)
# на хосте, в образ их нет. IPv4 предпочтительнее: у IPv6 на пилоте нет маршрута.
RUN printf 'precedence ::ffff:0:0/96 100\n' >> /etc/gai.conf
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py .
VOLUME /data
CMD ["python", "-u", "bot.py"]

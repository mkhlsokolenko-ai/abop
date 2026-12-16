FROM python:3.12-slim
# Бот онбординга ABOP: заявка в ТГ → код на почту → апрув админом → доступы в KC.
# Хост-network: платформа 127.0.0.1:8091, релей 127.0.0.1:25. Секреты — OpenBao
# (bot/telegram-token, bot/onboarding-pass) — читаются при старте, в образ их нет.
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py .
VOLUME /data
CMD ["python", "-u", "bot.py"]

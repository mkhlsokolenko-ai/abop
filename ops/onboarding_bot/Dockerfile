FROM python:3.12-slim
# Бот онбординга ABOP: заявка в ТГ → код на почту → апрув админом → доступы в KC.
# Хост-network: платформа 127.0.0.1:8091. Секреты — env-файл (OpenBao) на хосте,
# в образ их нет. IPv4 предпочтительнее: у IPv6 на пилоте нет маршрута.
RUN printf 'precedence ::ffff:0:0/96 100\n' >> /etc/gai.conf
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py .
VOLUME /data
CMD ["python", "-u", "bot.py"]

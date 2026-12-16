# Почтовый релей ABOP (Amsterdam, 185.11.135.98)

Отправка писем платформы и бота наружу с подписью DKIM. Приём почты НЕ настроен
(relay-only): `mydestination` пуст, входящие извне отклоняются.

Релей живёт на ams-сервере Timeweb (`root@185.11.135.98`): в регионе прод
(Новосибирск) PTR недоступен платформой — в Амстердаме доступен, поэтому почтовый
выход платформы вынесен туда. Прод остаётся где был: платформа шлёт на
`185.11.135.98:25` (env `ABOP_SMTP_HOST`), вход на ams открыт в ufw только для
`5.129.192.63`. Релей на проде (контейнер `abop-mailrelay` 127.0.0.1:25) оставлен
запасным, платформа его больше не использует.

## Поднять (ams)

```bash
ssh root@185.11.135.98
cd /root/mailrelay && docker build -t abop-mailrelay .
docker run -d --name abop-mailrelay --network host --restart unless-stopped \
  -v abop_mailrelay_keys:/etc/opendkim/keys \
  -e MAIL_DOMAIN=engineer-ai.pro -e MAIL_TRUSTED=5.129.192.63 abop-mailrelay
ufw allow from 5.129.192.63 to any port 25 proto tcp   # прод — единственный, кому можно
```

## Записи DNS у регистратора engineer-ai.pro (обязательны, иначе спам/отказ)

1. **SPF** (TXT `@`): `v=spf1 ip4:185.11.135.98 ~all`
2. **DKIM** (TXT `abop._domainkey`): строка из `docker logs abop-mailrelay` при
   первом старте — `v=DKIM1; k=rsa; p=<длинный ключ>` (или
   `docker exec abop-mailrelay cat /etc/opendkim/keys/engineer-ai.pro/abop.txt`).
3. **DMARC** (TXT `_dmarc`): `v=DMARC1; p=none; rua=mailto:postmaster@engineer-ai.pro`
4. **PTR** (обратная зона 185.11.135.98 → `mail.engineer-ai.pro`): панель Timeweb
   (регион Амстердам — там PTR доступен), HELO релея = `mail.engineer-ai.pro`.

## Переключение платформы на релей

`/opt/abop/.env` прода: `ABOP_SMTP_HOST=185.11.135.98`, затем пересоздать контейнер
(`bash ops/deploy-webapi.sh` — `docker restart` env-file не перечитывает).
Проверка: `POST /api/admin/mail/test {to}` и `docker exec abop-mailrelay mailq` на ams.

## Локальная проверка без DNS-записей

Релей принимает и подписывает письмо сразу; Gmail держит/бракует его до записей
(550/450) — ожидаемо до проставления SPF/DKIM/DMARC/PTR.

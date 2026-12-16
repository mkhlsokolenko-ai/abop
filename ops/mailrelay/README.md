# Почтовый релей ABOP (server-1)

Отправка писем платформы и бота наружу с подписью DKIM. Приём почты НЕ настроен
(relay-only): `mydestination` пуст, входящие извне отклоняются.

## Поднять (server-1)

```bash
cd /opt/abop/ops/mailrelay
docker build -t abop-mailrelay .
docker run -d --name abop-mailrelay --network host --restart unless-stopped \
  -v abop_mailrelay_keys:/etc/opendkim/keys -e MAIL_DOMAIN=engineer-ai.pro abop-mailrelay
```

Host-network: платформа слает на `127.0.0.1:25` (env `ABOP_SMTP_HOST`).

## Записи DNS у регистратора engineer-ai.pro (обязательны, иначе спам/отказ)

1. **SPF** (TXT `@`): `v=spf1 ip4:5.129.192.63 ~all`
2. **DKIM** (TXT `abop._domainkey`): строка из вывода `docker logs abop-mailrelay`
   при первом старте — `v=DKIM1; k=rsa; p=<длинный ключ>` (или
   `docker exec abop-mailrelay cat /etc/opendkim/keys/engineer-ai.pro/abop.txt`).
3. **DMARC** (TXT `_dmarc`): `v=DMARC1; p=none; rua=mailto:postmaster@engineer-ai.pro`
4. **PTR** (обратная зона 5.129.192.63 → `mail.engineer-ai.pro`): у хостера,
   почтовый крупный Gmail-подобный вход без PTR в спам почти всегда.

Проверка доставки: `docker exec -i abop-mailrelay sendmail -t <<<'From: no-reply@…
To: …'` и смотреть `docker logs abop-mailrelay` / очередь `docker exec abop-mailrelay
postqueue -p`.

## Локальная проверка без DNS-записей

Письмо дойдёт (SPF ~all не жёсткий), но Gmail скорее всего положит в спам —
это ожидаемо до проставления записей.

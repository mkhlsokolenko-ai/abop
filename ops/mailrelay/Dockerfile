FROM alpine:3.20
# Почтовый релей ABOP: отправка писем платформы наружу (SMTP-клиенты -> мир),
# приёма НЕТ (relay-only). DKIM-подпись ставит opendkim своим ключом.
# Записи DNS домена — ops/mailrelay/README.md (владелец проставляет у регистратора).
RUN apk add --no-cache postfix opendkim opendkim-utils
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
VOLUME /etc/opendkim/keys
EXPOSE 25
ENTRYPOINT ["/entrypoint.sh"]

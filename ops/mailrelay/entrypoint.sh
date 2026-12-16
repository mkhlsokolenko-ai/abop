#!/bin/sh
# Релей ABOP: postfix (отправка только из mynetworks) + opendkim (selector abop).
# Домен/hostname можно перекрыть env: MAIL_DOMAIN (умолчание engineer-ai.pro).
# MAIL_TRUSTED — внешний IP, которому разрешена отправка через релей (платформа);
# на проде платформа ходила локально (127.0.0.1), на выделенном релее — с прода.
set -eu
DOMAIN="${MAIL_DOMAIN:-engineer-ai.pro}"
TRUSTED="${MAIL_TRUSTED:-}"
SELECTOR="abop"
KEYDIR="/etc/opendkim/keys/$DOMAIN"

# ключ DKIM: генерится один раз, живёт в volume (секрет, наружу не отдаётся)
if [ ! -f "$KEYDIR/$SELECTOR.private" ]; then
  mkdir -p "$KEYDIR"
  opendkim-genkey -b 2048 -D "$KEYDIR" -d "$DOMAIN" -s "$SELECTOR"
  chmod 600 "$KEYDIR/$SELECTOR.private"
  echo "[mailrelay] сгенерирован DKIM-ключ: $SELECTOR._domainkey.$DOMAIN"
  cat "$KEYDIR/$SELECTOR.txt" || true
fi

cat > /etc/opendkim/opendkim.conf <<EOF
Syslog          no
Mode            sv
Canonicalization relaxed/relaxed
Domain          $DOMAIN
KeyFile         $KEYDIR/$SELECTOR.private
Selector        $SELECTOR
Socket          inet:12301@127.0.0.1
UserID          opendkim
InternalHosts   refile:/etc/opendkim/TrustedHosts
ExternalIgnoreList refile:/etc/opendkim/TrustedHosts
EOF
# TrustedHosts: чьи письма opendkim ПОДПИШЕТ (прод-хост, если релей удалённый)
{ echo 127.0.0.1; [ -n "$TRUSTED" ] && echo "$TRUSTED"; } > /etc/opendkim/TrustedHosts

cat > /etc/postfix/main.cf <<EOF
myhostname = mail.$DOMAIN
myorigin = $DOMAIN
mydestination =
mynetworks = 127.0.0.0/8 [::1]/128 $TRUSTED
relay_domains =
inet_interfaces = all
# IPv6 обязателен: Google фильтрует IPv4-подсети облачных хостеров на сетевом
# уровне (connect timeout), AAAA-канал чист — письма уходят по v6
inet_protocols = all
message_size_limit = 20480000
smtpd_banner = \$myhostname ESMTP ABOP
smtpd_recipient_restrictions = permit_mynetworks, reject_unauth_destination
smtpd_client_restrictions = permit_mynetworks, reject
smtp_tls_security_level = may
smtp_tls_loglevel = 1
non_smtpd_milters = inet:127.0.0.1:12301
smtpd_milters = inet:127.0.0.1:12301
milter_default_action = accept
maillog_file = /dev/stdout
EOF

# очередь на диск переживает рестарт контейнера
postconf -e "queue_directory = /var/spool/postfix" || true

echo "[mailrelay] starting: domain=$DOMAIN selector=$SELECTOR"
opendkim -x /etc/opendkim/opendkim.conf || { echo "[mailrelay] opendkim failed"; exit 1; }
exec postfix start-fg

#!/bin/sh
set -eu
case "$SV_READER_PASSWORD" in (*[!a-zA-Z0-9]*|'') exit 1;; esac
[ "${#SV_READER_PASSWORD}" -ge 32 ]
MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -u root <<SQL
CREATE USER IF NOT EXISTS 'sv_query'@'%' IDENTIFIED BY '$SV_READER_PASSWORD';
GRANT SELECT ON travel_rag.weather_data TO 'sv_query'@'%';
GRANT SELECT ON travel_rag.flight_tickets TO 'sv_query'@'%';
GRANT SELECT ON travel_rag.train_tickets TO 'sv_query'@'%';
GRANT SELECT ON travel_rag.concert_tickets TO 'sv_query'@'%';
SQL

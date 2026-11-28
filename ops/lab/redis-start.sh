#!/bin/sh
set -eu

umask 077

case "$REDIS_PASSWORD" in
    ''|*[!a-fA-F0-9]*)
        echo "Expected hexadecimal Redis password"
        exit 1
        ;;
esac

conf=/data/lab-redis.conf

if [ ! -f "$conf" ]; then

    if [ "$LAB_ROLE" = sentinel ]; then

        cat > "$conf" <<CONF
port 26379
bind 0.0.0.0
protected-mode yes
requirepass $REDIS_PASSWORD
dir /data
sentinel resolve-hostnames yes
sentinel announce-hostnames yes
sentinel announce-ip $LAB_HOST
sentinel monitor labmaster redis 6379 2
sentinel auth-pass labmaster $REDIS_PASSWORD
sentinel down-after-milliseconds labmaster 5000
sentinel failover-timeout labmaster 60000
sentinel parallel-syncs labmaster 1
CONF

    else

        cat > "$conf" <<CONF
port 6379
bind 0.0.0.0
protected-mode yes
requirepass $REDIS_PASSWORD
masterauth $REDIS_PASSWORD
dir /data
appendonly yes
appendfsync everysec
replica-announce-ip $LAB_HOST
replica-announce-port 6379
CONF

        if [ "$LAB_ROLE" = replica ]; then
            echo "replicaof redis 6379" >> "$conf"
        fi
    fi
fi

chown -R redis:redis /data
chmod 600 "$conf"

if [ "$LAB_ROLE" = sentinel ]; then
    exec /usr/local/bin/docker-entrypoint.sh \
        redis-server "$conf" --sentinel
fi

exec /usr/local/bin/docker-entrypoint.sh redis-server "$conf"

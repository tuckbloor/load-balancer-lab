#!/bin/bash
set -Eeuo pipefail

dc() {
    sudo docker compose "$@"
}

rcli() {
    local host="$1"
    shift

    dc exec -T sentinel-01 sh -c '
        export REDISCLI_AUTH="$REDIS_PASSWORD"
        exec redis-cli --raw "$@"
    ' sh -h "$host" "$@"
}

old=$(rcli sentinel-01 -p 26379 \
    SENTINEL get-master-addr-by-name labmaster | head -n1)

case "$old" in
    redis|redis-02|redis-03) ;;
    *) exit 1 ;;
esac

key="lab:failover:$(date +%s)"

result=$(printf 'SET %s verified EX 600\nWAIT 2 10000\n' "$key" |
    rcli redis-router)

test "$result" = $'OK\n2'

trap 'dc start "$old" >/dev/null 2>&1 || true' EXIT

echo "Stopping Redis primary: $old"

dc stop "$old"

new=""

for i in $(seq 1 90); do

    new=$(rcli sentinel-01 -p 26379 \
        SENTINEL get-master-addr-by-name labmaster 2>/dev/null |
        head -n1 || true)

    if [ -n "$new" ] && [ "$new" != "$old" ]; then
        if [ "$(rcli redis-router GET "$key" 2>/dev/null || true)" = verified ]; then
            break
        fi
    fi

    sleep 2
done

test -n "$new"
test "$new" != "$old"

test "$(rcli redis-router GET "$key")" = verified

test "$(rcli redis-router SET "$key" promoted EX 600)" = OK

echo "Promoted Redis primary: $new"

dc start "$old"

for i in $(seq 1 90); do

    if rcli "$old" INFO replication 2>/dev/null |
        tr -d '\r' |
        grep -q '^role:slave$' &&
        [ "$(rcli "$old" GET "$key" 2>/dev/null || true)" = promoted ]
    then
        break
    fi

    sleep 2
done

rcli "$old" INFO replication |
    tr -d '\r' |
    grep -q '^role:slave$'

rcli "$old" INFO replication |
    tr -d '\r' |
    grep -q '^master_link_status:up$'

test "$(rcli "$old" GET "$key")" = promoted

rcli redis-router DEL "$key" >/dev/null

trap - EXIT

echo "REDIS AUTOMATIC FAILOVER PASSED"
echo "Redis data survived primary failure."
echo "Old primary rejoined as a replica."

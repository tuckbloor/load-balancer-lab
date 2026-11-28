#!/bin/bash
set -Eeuo pipefail

cd /mnt/e/load-balancer-lab

dc() {
    sudo docker compose "$@"
}

if [ -f compose.release.yaml ]; then
    echo "Existing release configuration detected."
    exit 1
fi

if [ -f compose.override.yaml ]; then
    python3 -c '
import json
assert json.load(open("compose.override.yaml")).get("x-lab-managed") is True
'
fi

if ! dc config --services | grep -qx sentinel-01; then

    dc exec -T redis sh -c '
        REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli SAVE
    ' | grep -qx OK

    backup="/var/backups/load-balancer-lab-redis/$(date +%Y%m%d-%H%M%S)"

    sudo install -d -m 700 "$backup"

    sudo docker cp lab-redis:/data/dump.rdb "$backup/dump.rdb"

    sudo chmod 600 "$backup/dump.rdb"

    echo "Redis backup created."
fi

sudo docker build \
    -f ops/lab/Redis.Dockerfile \
    -t load-balancer-lab-redis-ha:1.0.0 .

sudo docker build \
    -f ops/lab/RedisRouter.Dockerfile \
    -t load-balancer-lab-redis-router:1.0.0 .

python3 <<'PY'
import json
from pathlib import Path

p = Path("compose.override.yaml")

o = json.loads(p.read_text()) if p.exists() else {
    "x-lab-managed": True,
    "services": {},
    "volumes": {}
}

s = o["services"]
v = o["volumes"]

password = "${REDIS_PASSWORD:?Redis password required}"

def node(name, role):
    return {
        "image": "load-balancer-lab-redis-ha:1.0.0",
        "container_name": "lab-" + name,
        "hostname": name,
        "restart": "unless-stopped",
        "command": [],
        "environment": {
            "REDIS_PASSWORD": password,
            "LAB_ROLE": role,
            "LAB_HOST": name
        },
        "networks": ["data"],
        "security_opt": ["no-new-privileges:true"],
        "volumes": [name + "-data:/data"]
    }

s["redis"] = node("redis", "primary")
s["redis"]["volumes"] = ["redis-data:/data"]

for name in ["redis-02", "redis-03"]:
    s[name] = node(name, "replica")
    v[name + "-data"] = {}

for name in ["sentinel-01", "sentinel-02", "sentinel-03"]:
    s[name] = node(name, "sentinel")
    v[name + "-data"] = {}

s["redis-router"] = {
    "image": "load-balancer-lab-redis-router:1.0.0",
    "container_name": "lab-redis-router",
    "restart": "unless-stopped",
    "environment": {"REDIS_PASSWORD": password},
    "networks": ["data"],
    "security_opt": ["no-new-privileges:true"]
}

p.write_text(json.dumps(o, indent=2) + "\n")
PY

dc config --quiet

dc up -d --no-deps redis

for i in $(seq 1 30); do
    if dc exec -T redis sh -c '
        REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli ping
    ' | grep -qx PONG; then
        break
    fi
    sleep 2
done

dc exec -T redis sh -c '
    REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli ping
' | grep -qx PONG

dc up -d --no-deps \
    redis-02 redis-03 \
    sentinel-01 sentinel-02 sentinel-03 \
    redis-router

rcli() {
    local host="$1"
    shift

    dc exec -T sentinel-01 sh -c '
        export REDISCLI_AUTH="$REDIS_PASSWORD"
        exec redis-cli --raw "$@"
    ' sh -h "$host" "$@"
}

ready=0

for i in $(seq 1 90); do

    if rcli sentinel-01 -p 26379 \
        SENTINEL CKQUORUM labmaster 2>/dev/null |
        grep -q '^OK' &&
        rcli redis-router ping 2>/dev/null |
        grep -qx PONG &&
        rcli redis-router INFO replication |
        tr -d '\r' |
        grep -q '^connected_slaves:2$'
    then
        ready=1
        break
    fi

    sleep 2
done

test "$ready" = 1

echo "Redis replicas and Sentinel quorum verified."

python3 <<'PY'
import json
from pathlib import Path

p = Path("compose.override.yaml")
o = json.loads(p.read_text())

for i in range(1, 5):
    service = o["services"].setdefault(f"php-{i:02}", {})
    service.setdefault("environment", {})["REDIS_HOST"] = "redis-router"

p.write_text(json.dumps(o, indent=2) + "\n")
PY

dc config --quiet

for n in 01 02 03 04; do

    echo "Updating application pair $n"

    dc stop "nginx-$n"
    sleep 7

    dc up -d --no-deps "php-$n"

    dc up -d --no-deps "nginx-$n"
    dc start "nginx-$n"

    passed=0

    for i in $(seq 1 30); do
        if dc exec -T "nginx-$n" wget -q -T 5 \
            -O /dev/null http://127.0.0.1/up
        then
            passed=1
            break
        fi
        sleep 2
    done

    test "$passed" = 1

done

dc exec -T php-01 php artisan config:clear

dc exec -T php-01 php <<'PHP'
<?php

require 'vendor/autoload.php';

$app = require 'bootstrap/app.php';

$app->make(Illuminate\Contracts\Console\Kernel::class)->bootstrap();

if (config('database.redis.default.host') !== 'redis-router') {
    throw new RuntimeException('Incorrect Redis host');
}

$key = 'lab-test-' . bin2hex(random_bytes(8));

Illuminate\Support\Facades\Cache::put($key, 'verified', 60);

if (Illuminate\Support\Facades\Cache::get($key) !== 'verified') {
    throw new RuntimeException('Redis cache verification failed');
}

Illuminate\Support\Facades\Cache::forget($key);

echo "Laravel Redis integration PASSED\n";
PHP

echo "Redis high availability installation PASSED"

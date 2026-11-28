#!/bin/bash
set -Eeuo pipefail

cd /mnt/e/load-balancer-lab

version="${1:?Specify a release version}"

[[ "$version" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,60}$ ]]

test "${LAB_APPROVE_RELEASE:-}" = YES || {
    echo "Release activation requires LAB_APPROVE_RELEASE=YES"
    exit 1
}

sudo docker image inspect \
    "load-balancer-lab-release-php:$version" \
    "load-balancer-lab-release-nginx:$version" >/dev/null

base=(-f compose.yaml)

if [ -f compose.override.yaml ]; then
    base+=(-f compose.override.yaml)
fi

release=compose.release.yaml

previous=$(mktemp)
had_previous=0
changed=()

if [ -f "$release" ]; then
    cp "$release" "$previous"
    had_previous=1
fi

current() {
    if [ "$had_previous" = 1 ]; then
        sudo docker compose "${base[@]}" -f "$previous" "$@"
    else
        sudo docker compose "${base[@]}" "$@"
    fi
}

runtime=/var/lib/load-balancer-lab-release/runtime.env

sudo install -d -m 700 /var/lib/load-balancer-lab-release

if sudo test -f "$runtime"; then
    sudo cp -p "$runtime" "$runtime.previous"
fi

sudo install -m 600 /dev/null "$runtime"

current exec -T php-01 php <<'PHP' |
<?php

require 'vendor/autoload.php';

$app = require 'bootstrap/app.php';

$app->make(Illuminate\Contracts\Console\Kernel::class)->bootstrap();

$keys = [
    'APP_NAME', 'APP_KEY', 'APP_URL',
    'APP_LOCALE', 'APP_FALLBACK_LOCALE',
    'DB_CONNECTION', 'DB_HOST', 'DB_PORT',
    'DB_DATABASE', 'DB_USERNAME', 'DB_PASSWORD',
    'SESSION_DRIVER', 'SESSION_CONNECTION',
    'SESSION_LIFETIME', 'SESSION_ENCRYPT',
    'SESSION_DOMAIN', 'CACHE_STORE',
    'REDIS_CLIENT', 'REDIS_HOST', 'REDIS_PASSWORD',
    'REDIS_PORT', 'REDIS_DB', 'REDIS_CACHE_DB',
    'SANCTUM_STATEFUL_DOMAINS',
    'LAB_MONITOR_EMAIL', 'QUEUE_CONNECTION',
    'LOG_CHANNEL', 'LOG_LEVEL',
    'MAIL_MAILER', 'MAIL_HOST', 'MAIL_PORT',
    'MAIL_USERNAME', 'MAIL_PASSWORD',
    'MAIL_FROM_ADDRESS', 'MAIL_FROM_NAME',
    'FILESYSTEM_DISK'
];

foreach ($keys as $key) {
    $value = env($key);

    if ($value === null) continue;

    if (is_bool($value)) {
        $value = $value ? 'true' : 'false';
    }

    $value = (string) $value;

    if (
        str_contains($value, "\n") ||
        str_contains($value, "\r") ||
        str_contains($value, "'")
    ) {
        exit(1);
    }

    echo $key, "='", $value, "'\n";
}
PHP
sudo tee "$runtime" >/dev/null

python3 - "$version" "$runtime" <<'PY'
import sys
from pathlib import Path

version, runtime = sys.argv[1:]

lines = ["services:"]

for i in range(1, 5):
    n = f"{i:02}"

    lines += [
        f"  php-{n}:",
        f"    image: load-balancer-lab-release-php:{version}",
        "    volumes: !override",
        "      - /var/lib/load-balancer-lab-monitor:/var/run/lab-monitor:ro",
        f"    env_file: {runtime}",
        "    environment:",
        "      APP_ENV: production",
        '      APP_DEBUG: "false"',
        f"  nginx-{n}:",
        f"    image: load-balancer-lab-release-nginx:{version}",
        "    build: !reset null",
        "    volumes: !reset []",
        "    environment:",
        f"      PHP_UPSTREAM: php-{n}"
    ]

Path("compose.release.yaml").write_text("\n".join(lines) + "\n")
PY

deploy() {
    sudo docker compose "${base[@]}" -f "$release" "$@"
}

ready() {
    local n="$1"

    for i in $(seq 1 40); do

        if sudo docker exec "lab-nginx-$n" \
            wget -q -T 5 -O /dev/null http://127.0.0.1/up
        then
            return 0
        fi

        sleep 2

    done

    return 1
}

rollback() {

    local rc=$?

    trap - EXIT

    if [ "$rc" != 0 ]; then

        echo "DEPLOYMENT FAILED - STARTING ROLLBACK"

        if sudo test -f "$runtime.previous"; then
            sudo cp -p "$runtime.previous" "$runtime"
        fi

        if [ "$had_previous" = 1 ]; then
            cp "$previous" "$release"
        else
            rm -f "$release"
        fi

        failed=0

        for n in "${changed[@]}"; do

            if [ "$had_previous" = 1 ]; then
                deploy stop "nginx-$n" || true

                deploy up -d --no-deps \
                    "php-$n" "nginx-$n" || failed=1
            else
                sudo docker compose "${base[@]}" \
                    stop "nginx-$n" || true

                sudo docker compose "${base[@]}" \
                    up -d --no-deps \
                    "php-$n" "nginx-$n" || failed=1
            fi

            ready "$n" || failed=1

        done

        if [ "$failed" = 0 ]; then
            echo "ROLLBACK HEALTH CHECKS PASSED"
        else
            echo "ROLLBACK INCOMPLETE - INSPECTION REQUIRED"
        fi
    fi

    rm -f "$previous"

    exit "$rc"
}

trap rollback EXIT

deploy config --quiet

for n in 01 02 03 04; do

    changed+=("$n")

    echo "Deploying application pair $n"

    deploy stop "nginx-$n"

    sleep 7

    deploy up -d --no-deps "php-$n"
    deploy up -d --no-deps "nginx-$n"
    deploy start "nginx-$n"

    ready "$n"

    curl -fsS --max-time 15 \
        http://127.0.0.1:8090/up >/dev/null

    echo "Application pair $n PASSED"

done

trap - EXIT

if [ "$had_previous" = 1 ]; then
    cp "$previous" compose.release.previous.yaml
fi

rm -f "$previous"

echo "ROLLING DEPLOYMENT PASSED"
echo "Release version: $version"

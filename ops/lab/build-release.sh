#!/bin/bash
set -Eeuo pipefail

version="${1:-$(date -u +%Y%m%d-%H%M%S)}"

[[ "$version" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,60}$ ]]

app="load-balancer-lab-release-php:$version"
nginx="load-balancer-lab-release-nginx:$version"

sudo docker build \
    -f ops/lab/Production.Dockerfile \
    -t "$app" .

sudo docker build \
    -f ops/lab/ProductionNginx.Dockerfile \
    --build-arg "APP_IMAGE=$app" \
    -t "$nginx" .

sudo docker run --rm --network none "$app" php -r '
require "vendor/autoload.php";

if (!is_file("public/build/manifest.json")) exit(1);
if (is_file(".env")) exit(1);

echo "Production image assets and secret isolation PASSED\n";
'

network="lab-release-smoke-$version"

phpc="lab-release-smoke-php-$version"
nginxc="lab-release-smoke-nginx-$version"

cleanup() {
    sudo docker rm -fv "$nginxc" "$phpc" >/dev/null 2>&1 || true
    sudo docker network rm "$network" >/dev/null 2>&1 || true
}

trap cleanup EXIT

sudo docker network create --internal "$network" >/dev/null

sudo docker run -d \
    --name "$phpc" \
    --network "$network" \
    --network-alias smoke-php \
    -e APP_ENV=testing \
    -e APP_DEBUG=false \
    -e "APP_KEY=base64:$(openssl rand -base64 32)" \
    -e DB_CONNECTION=sqlite \
    -e DB_DATABASE=:memory: \
    -e CACHE_STORE=array \
    -e SESSION_DRIVER=array \
    "$app" >/dev/null

sudo docker run -d \
    --name "$nginxc" \
    --network "$network" \
    -e PHP_UPSTREAM=smoke-php \
    "$nginx" >/dev/null

passed=0

for i in $(seq 1 40); do

    if sudo docker exec "$nginxc" \
        wget -q -T 5 -O /dev/null http://127.0.0.1/up
    then
        passed=1
        break
    fi

    sleep 2

done

test "$passed" = 1

printf '%s\n' "$version" > ops/lab/release-version.txt

echo "Production PHP image: $app"
echo "Production Nginx image: $nginx"
echo "Isolated production image smoke test PASSED"

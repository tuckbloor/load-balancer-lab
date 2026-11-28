#!/bin/bash
set -Eeuo pipefail

echo "Checking HTTP entry points"

for port in 8080 8081 8090; do

    curl -fsS --max-time 15 \
        "http://127.0.0.1:$port/up" >/dev/null

    echo "Port $port PASSED"
done

echo "Checking unauthenticated API protection"

code=$(curl -sS -o /dev/null \
    -w '%{http_code}' \
    -H 'Accept: application/json' \
    http://127.0.0.1:8090/api/user)

test "$code" = 401

echo "Unauthenticated API rejection PASSED"

echo "Checking environment file protection"

code=$(curl -sS -o /dev/null \
    -w '%{http_code}' \
    http://127.0.0.1:8090/.env)

case "$code" in
    403|404) ;;
    *) echo "Unexpected environment file response: $code"; exit 1 ;;
esac

echo "Environment file protection PASSED"

echo "Checking database user count"

sudo docker compose exec -T mysql-01 sh -c '
    export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"

    mysql -u root -e "
        SELECT COUNT(*) AS primary_users
        FROM load_balancer_lab.users;
    "
'

echo "Checking tracked secret filenames"

tracked=$(git ls-files |
    grep -E '(^|/)\.env($|\.)' |
    grep -vE '(^|/)\.env\.example$' || true)

if [ -n "$tracked" ]; then
    echo "Potential tracked secret files:"
    printf '%s\n' "$tracked"
    exit 1
fi

echo "Tracked environment filename check PASSED"

echo "Running 100 HTTP requests, concurrency 8"

start=$(date +%s)

seq 1 100 |
    xargs -P 8 -I{} \
    curl -fsS --max-time 30 \
    -o /dev/null \
    http://127.0.0.1:8090/up

end=$(date +%s)

echo "100 HTTP requests completed successfully."
echo "Elapsed seconds: $((end-start))"

sudo docker compose ps

echo "Infrastructure smoke tests PASSED"

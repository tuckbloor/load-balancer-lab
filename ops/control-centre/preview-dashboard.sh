set -Eeuo pipefail
cd /mnt/e/load-balancer-lab
python3 ops/control-centre/dashboard-route.py
for n in 01 02 03 04; do
 for service in php nginx; do
  test "$(docker inspect --format '{{.State.Running}}' "lab-$service-$n")" = true || { echo "Start stopped application servers before preview."; exit 1; }
 done
done
systemctl is-active --quiet lab-control.service
php_image=lab-preview-php:2.3
nginx_image=lab-preview-nginx:2.3
docker build -f ops/lab/Production.Dockerfile -t "$php_image" .
docker build -f ops/lab/ProductionNginx.Dockerfile --build-arg APP_IMAGE="$php_image" -t "$nginx_image" .
# Check the actual compiled assets before changing any running containers.
docker run --rm --entrypoint sh "$nginx_image" -c 'grep -rlF "Infrastructure Control Centre · V2.2" /var/www/html/public/build/assets >/dev/null'
docker run --rm --entrypoint php "$php_image" -l /var/www/html/routes/web.php
cd /opt/load-balancer-deploy
exec 9>deploy.lock
flock -n 9
umask 077
preview=$(mktemp /opt/load-balancer-deploy/compose.preview.XXXXXX.json)
original=$(mktemp /opt/load-balancer-deploy/compose.ui-original.XXXXXX.json)
python3 - "$preview" "$original" <<'PY2'
import json,sys,subprocess,copy
with open('compose.json') as f: c=json.load(f)
original=copy.deepcopy(c)
for n in ('01','02','03','04'):
 for service in ('php','nginx'):
  original['services'][service+'-'+n]['image']=subprocess.check_output(['docker','inspect','--format','{{.Config.Image}}','lab-'+service+'-'+n],text=True).strip()
  c['services'][service+'-'+n]['image']='lab-preview-'+service+':2.3'
with open(sys.argv[1],'w') as f: json.dump(c,f)
with open(sys.argv[2],'w') as f: json.dump(original,f)
PY2
dc() { local config="$1"; shift; docker compose --env-file /dev/null --project-directory /opt/load-balancer-deploy -p load-balancer-lab -f "$config" "$@"; }
dc "$preview" config --quiet
changed=()
recover() {
 rc=$?; trap - EXIT
 if [ "$rc" -ne 0 ]; then
  echo 'Preview failed; restoring changed application pairs.'
  for n in "${changed[@]}"; do dc "$original" up -d --no-deps --no-build --pull never "php-$n" "nginx-$n" || echo "Recovery failed for $n"; done
 fi
 rm -f "$preview" "$original"
 exit "$rc"
}
trap recover EXIT
for n in 01 02 03 04; do
 changed+=("$n")
 dc "$preview" up -d --no-deps --no-build --pull never --force-recreate "php-$n" "nginx-$n"
 ready=0
 for attempt in $(seq 1 30); do
  if docker exec "lab-nginx-$n" wget -q -T 5 -O /dev/null http://127.0.0.1/up; then ready=1; break; fi
  sleep 2
 done
 test "$ready" = 1
 docker exec "lab-php-$n" php artisan route:list --name=infrastructure.operations | grep -q infrastructure.operations
 curl -fsS --max-time 10 -o /dev/null http://127.0.0.1:8090/up
 docker exec "lab-nginx-$n" sh -c 'grep -rlF "Infrastructure Control Centre · V2.2" /var/www/html/public/build/assets >/dev/null'
 echo "Preview pair $n ready: V2.2 assets verified"
done
# Existing management broker is preserved.

systemctl is-active lab-control.service
echo 'Dashboard preview ready. Original protected Compose configuration unchanged.'


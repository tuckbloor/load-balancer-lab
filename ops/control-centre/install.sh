#!/bin/bash
set -Eeuo pipefail
cd "$(dirname "$0")"
test -d /var/lib/load-balancer-lab-dashboard
test -f /opt/load-balancer-deploy/verify-db-roles.sh
install -m 700 control.py /opt/load-balancer-deploy/control.py
install -m 644 lab-control.service /etc/systemd/system/lab-control.service
systemctl daemon-reload
systemctl enable --now lab-control.service
systemctl restart lab-control.service
for n in 01 02 03 04; do
  docker exec -u www-data "lab-php-$n" php -r '$s = @stream_socket_client("unix:///run/lab-dashboard/control.sock", $e, $m, 2); if (!$s) exit(1); fwrite($s, "{\"action\":\"status\"}\n"); $r=json_decode(fgets($s),true); exit(empty($r["available"])?1:0);'
  echo "Host broker reachable from PHP $n"
done

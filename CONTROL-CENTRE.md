# Infrastructure Control Centre

Overlay for the accepted Load Balancer Lab installation. Copy the contents into the repository root. Existing monitoring data and host database configuration are preserved.

## Installation (PowerShell, from E:\load-balancer-lab)

1. Extract this ZIP directly into the repository, replacing the existing Infrastructure/Index.vue and routes/lab-infrastructure.php.
2. Install the restricted host service (WSL root):

```powershell
wsl -d Ubuntu -u root --cd /mnt/e/load-balancer-lab -- bash ops/control-centre/install.sh
```

The installer does not recreate containers or change the protected Compose configuration. It verifies the socket from all four existing PHP containers as www-data. If any verification fails, stop and inspect rather than deploying.

3. Run local checks (existing PHP/Node dependencies required):

```powershell
php -l routes/lab-infrastructure.php
npx vue-tsc --noEmit
npm run build
php artisan test
```

4. Commit the explicit overlay paths and push (use `-f` only on the listed shell script if ignored). Wait for existing CI and immutable release workflows to pass. If the release workflow does not automatically run, dispatch the existing lab-release.yml workflow. Deploy the successful commit through the existing lab-deploy.yml workflow, using its existing version input. Do not deploy untested images.

```powershell
git add resources/js/pages/Infrastructure/Index.vue resources/js/layouts/InfrastructureLayout.vue routes/lab-infrastructure.php ops/control-centre/control.py ops/control-centre/lab-control.service CONTROL-CENTRE.md
git add -f ops/control-centre/install.sh
git diff --cached --stat
git commit -m "Add infrastructure control centre and restricted host operations"
git push origin main
```

Open http://localhost:8090/infrastructure after the release is deployed. Sign in with the existing authorised account. Every management action requires the current account password and CSRF protection.

## Acceptance sequence

Check all 24 containers and all four application pairs. Run Verify database roles, Run backup now and Restore test before any disruptive operation. Confirm activity entries and backup history. Restart one application pair, then test stopping and starting one pair. Rolling restart sequentially restarts the existing images; it is not an image upgrade. Read-only MySQL restart is disruptive because the existing router fails closed if any database is missing: use only in a maintenance window. Do not attempt it while the application is in use.

## Security and limits

The root broker accepts fixed commands only, validates target IDs, serialises actions using the existing deployment lock, and records a bounded history. No Docker socket is mounted into PHP. Its Unix socket lives in the existing dashboard bind mount and is group-readable/writable by the PHP worker group. It is not exposed as a network service. Any process with access to that socket (including compromised PHP or another host process in that group) can invoke the limited broker commands directly; this is a trusted single-host lab, not a production privilege boundary. Existing host scripts, root service files and socket directory must remain root-controlled. Keep port 8090 restricted to the trusted lab and use HTTPS before exposing it beyond localhost. The control route rechecks the authorised email and password; retain the existing account and do not allow public registration on an externally exposed instance.

No arbitrary command execution, database primary stop/promotion, database restore over live data, Redis failover control, image deployment or rollback via browser is provided in this overlay. Use the already-tested host procedures / GitHub workflows for those operations. No traffic history, replication lag or disk utilisation figures are invented. Activity history is limited to 100 broker operations and survives service restart; it is not an immutable security audit log. Scheduled backups and manual host operations outside this broker may not use the same lock. Avoid concurrent manual maintenance. The backup inventory lists SQL archives, not verified restore points.

If the broker is unavailable, dashboard monitoring remains available. Disable host control without changing the containers: `systemctl disable --now lab-control.service` (WSL root). Do not interrupt an active operation; inspect and finish maintenance first.

The overlay has been syntax-checked locally for PHP, Python and Bash. Vue compilation and actual container/service acceptance require your existing project environment.

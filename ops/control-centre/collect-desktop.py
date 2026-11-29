import datetime
import json
import os
import subprocess
import time
import urllib.request

from pathlib import Path

DESTINATION = Path(
    "E:/load-balancer-lab/storage/app/private/lab-dashboard/status.json"
)

PREFIX = "lab-"

def command(*args, timeout=15):

    return subprocess.check_output(
        args,
        text=True,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
    ).strip()


def mysql(node, sql):

    result = subprocess.run(
        [
            "docker", "--context", "desktop-linux", "exec", "-i",
            "lab-mysql-" + node,
            "sh", "-c",
            'export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"; '
            'exec mysql -u root -N -B',
        ],
        input=sql,
        text=True,
        capture_output=True,
        timeout=10,
        check=True,
    )

    return result.stdout.strip()


def get_containers():

    rows = command(
        "docker", "--context", "desktop-linux", "ps", "-a",
        "--format", "{{json .}}"
    )

    containers = []

    for line in rows.splitlines():

        item = json.loads(line)

        name = item["Names"]

        if not name.startswith(PREFIX):
            continue

        if name == "lab-mysql-candidate":
            continue

        containers.append({
            "name": name,
            "image": item["Image"],
            "state": item["State"],
            "status": item["Status"],
            "cpu": None,
            "memory": None,
        })

    return sorted(
        containers,
        key=lambda c: c["name"],
    )


def get_mysql():

    servers = []

    for node in ("01", "02", "03", "04"):

        item = {
            "name": "mysql-" + node,
            "online": False,
            "role": "Unknown",
            "replication": "Unknown",
        }

        try:

            result = mysql(node, """
                SELECT CONCAT_WS('|',
                    @@server_id,
                    @@read_only,
                    @@super_read_only,
                    @@GLOBAL.gtid_executed
                );
            """)

            fields = result.replace(
                "\\n", ""
            ).split("|", 3)

            server_id, read_only, super_read_only, gtid = fields

            item.update({
                "online": True,
                "server_id": int(server_id),
                "role": (
                    "Primary"
                    if read_only == "0"
                    and super_read_only == "0"
                    else "Replica"
                ),
                "read_only": read_only == "1",
                "gtid": gtid,
            })

            if item["role"] == "Replica":

                status = mysql(node, """
                    SELECT CONCAT(
                        (SELECT COUNT(*)
                         FROM performance_schema.replication_connection_status
                         WHERE SERVICE_STATE='ON'
                         AND LAST_ERROR_NUMBER=0),
                        ':',
                        (SELECT COUNT(*)
                         FROM performance_schema.replication_applier_status
                         WHERE SERVICE_STATE='ON'),
                        ':',
                        (SELECT COUNT(*)
                         FROM performance_schema.replication_applier_status_by_worker
                         WHERE LAST_ERROR_NUMBER <> 0)
                    );
                """)

                item["replication"] = (
                    "Healthy"
                    if status == "1:1:0"
                    else "Unhealthy"
                )

            else:

                item["replication"] = "Source"

        except Exception:

            item["online"] = False

        servers.append(item)

    return servers


def get_redis():

    servers = []

    for name in (
        "lab-redis",
        "lab-redis-02",
        "lab-redis-03",
    ):

        item = {
            "name": name,
            "online": False,
            "role": "Unknown",
        }

        try:

            result = command(
                "docker", "--context", "desktop-linux", "exec", name,
                "sh", "-c",
                'export REDISCLI_AUTH="$REDIS_PASSWORD"; '
                'redis-cli --raw ROLE',
            )

            role = result.splitlines()[0]

            if role in ("master", "slave"):

                item.update({
                    "online": True,
                    "role": (
                        "Primary"
                        if role == "master"
                        else "Replica"
                    ),
                })

        except Exception:

            pass

        servers.append(item)

    return servers


containers = get_containers()

running = [
    c["name"] for c in containers
    if c["state"] == "running"
]

try:

    if running:

        stats = command(
            "docker", "--context", "desktop-linux", "stats", "--no-stream",
            "--format", "{{json .}}",
            *running,
            timeout=25,
        )

        lookup = {}

        for line in stats.splitlines():

            item = json.loads(line)
            lookup[item["Name"]] = item

        for container in containers:

            item = lookup.get(container["name"])

            if item:

                container["cpu"] = item["CPUPerc"]
                container["memory"] = item["MemUsage"]

except Exception:

    pass

response_ms = None
http_status = None

try:

    start = time.monotonic()

    with urllib.request.urlopen(
        "http://127.0.0.1:8190/up",
        timeout=5,
    ) as response:

        http_status = response.status

    response_ms = round(
        (time.monotonic() - start) * 1000,
        2,
    )

except Exception:

    pass

mysql_servers = get_mysql()
redis_servers = get_redis()

backup_root = Path(
    "/var/backups/load-balancer-lab"
)

backups = []

if backup_root.exists():

    for path in backup_root.iterdir():

        if path.is_dir() and path.name[:1].isdigit():

            backups.append(path.name)

backups.sort(reverse=True)

result = {
    "updated_at": datetime.datetime.now(
        datetime.timezone.utc
    ).isoformat(),
    "expected_containers": 22,
    "running_containers": len(running),
    "containers": containers,
    "mysql": mysql_servers,
    "redis": redis_servers,
    "mysql_primary_count": sum(
        s["role"] == "Primary"
        for s in mysql_servers
        if s["online"]
    ),
    "http_status": http_status,
    "response_ms": response_ms,
    "latest_backup": (
        backups[0] if backups else None
    ),
}

DESTINATION.parent.mkdir(parents=True, exist_ok=True)
temporary = DESTINATION.with_suffix(".tmp")

temporary.write_text(
    json.dumps(result, indent=2)
)

os.chmod(temporary, 0o644)
os.replace(temporary, DESTINATION)

print("Dashboard snapshot created")
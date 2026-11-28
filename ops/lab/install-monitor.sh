#!/bin/bash
set -Eeuo pipefail

page=resources/js/pages

if [ ! -d "$page" ]; then
    page=resources/js/Pages
fi

test -d "$page"

mkdir -p "$page/Infrastructure"

cat > "$page/Infrastructure/Index.vue" <<'VUE'
<script setup lang="ts">
import { Head, router } from '@inertiajs/vue3';
import { onMounted, onUnmounted } from 'vue';

defineProps<{
    status: string;
    generated: string;
}>();

let timer: ReturnType<typeof setInterval>;

onMounted(() => {
    timer = setInterval(() => {
        router.reload({
            only: ['status', 'generated']
        });
    }, 15000);
});

onUnmounted(() => clearInterval(timer));
</script>

<template>
    <Head title="Infrastructure Monitoring" />

    <main class="min-h-screen bg-slate-950 p-6 text-white">
        <div class="mx-auto max-w-7xl space-y-6">

            <header class="flex items-center justify-between">
                <div>
                    <p class="text-sm text-slate-400">
                        LOAD BALANCER LAB
                    </p>

                    <h1 class="text-3xl font-bold">
                        Infrastructure Monitoring
                    </h1>

                    <p class="mt-2 text-slate-400">
                        Refreshes every 15 seconds
                    </p>
                </div>

                <a href="/dashboard"
                   class="rounded bg-slate-800 px-4 py-2">
                    Dashboard
                </a>
            </header>

            <section class="rounded-xl border border-slate-700 bg-slate-900 p-6">

                <h2 class="mb-3 text-xl font-semibold">
                    Live Infrastructure Status
                </h2>

                <p class="mb-4 text-sm text-slate-400">
                    Snapshot: {{ generated }}
                </p>

                <pre class="overflow-auto whitespace-pre-wrap text-sm leading-6 text-emerald-300">{{ status }}</pre>

            </section>

        </div>
    </main>
</template>
VUE

cat > config/lab.php <<'PHP'
<?php

return [
    'monitor_email' => env('LAB_MONITOR_EMAIL'),
];
PHP

cat > routes/lab-infrastructure.php <<'PHP'
<?php

use Illuminate\Support\Facades\Route;
use Inertia\Inertia;

Route::get('/infrastructure', function () {

    $allowed = config('lab.monitor_email');

    abort_unless(
        is_string($allowed)
        && $allowed !== ''
        && hash_equals(
            strtolower($allowed),
            strtolower((string) request()->user()->email)
        ),
        403
    );

    $path = '/var/run/lab-monitor/status.txt';

    return Inertia::render('Infrastructure/Index', [
        'status' => is_readable($path)
            ? file_get_contents($path)
            : 'Monitoring snapshot unavailable.',

        'generated' => is_readable($path)
            ? date('d/m/Y H:i:s', filemtime($path))
            : 'Unavailable',
    ]);

})->middleware('auth')->name('lab.infrastructure');
PHP

python3 <<'PY'
import json
from pathlib import Path

p = Path("routes/web.php")
s = p.read_text()

line = "require __DIR__.'/lab-infrastructure.php';"

if line not in s:
    p.write_text(s.rstrip() + "\n\n" + line + "\n")

p = Path("compose.override.yaml")

o = json.loads(p.read_text()) if p.exists() else {
    "x-lab-managed": True,
    "services": {},
    "volumes": {}
}

assert o.get("x-lab-managed") is True

mount = "/var/lib/load-balancer-lab-monitor:/var/run/lab-monitor:ro"

for i in range(1, 5):
    service = o["services"].setdefault(f"php-{i:02}", {})
    volumes = service.setdefault("volumes", [])

    if mount not in volumes:
        volumes.append(mount)

p.write_text(json.dumps(o, indent=2) + "\n")

p = Path(".gitignore")

s = p.read_text()

for line in [
    "/compose.override.yaml",
    "/compose.release.yaml",
    "/compose.release.previous.yaml",
    "/ops/lab/release-version.txt",
    "/ops/lab/*.log",
    "/.env.before-*"
]:
    if line not in s.splitlines():
        s += "\n" + line

p.write_text(s.rstrip() + "\n")
PY

if ! grep -q '^LAB_MONITOR_EMAIL=' .env; then
    printf '\nLAB_MONITOR_EMAIL=\n' >> .env
fi

sudo docker compose config --quiet

sudo docker compose exec -T php-01 \
    php -l routes/lab-infrastructure.php

sudo docker compose exec -T php-01 \
    php artisan route:list --path=infrastructure

for n in 01 02 03 04; do

    sudo docker compose stop "nginx-$n"

    sleep 7

    sudo docker compose up -d --no-deps "php-$n"

    sudo docker compose start "nginx-$n"

    passed=0

    for i in $(seq 1 30); do
        if sudo docker compose exec -T "nginx-$n" \
            wget -q -T 5 -O /dev/null http://127.0.0.1/up
        then
            passed=1
            break
        fi
        sleep 2
    done

    test "$passed" = 1
done

sudo docker compose exec -T php-01 php artisan config:clear

echo "Monitoring dashboard source and route installed."

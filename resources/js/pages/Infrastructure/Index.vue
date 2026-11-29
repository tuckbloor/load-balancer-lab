<script setup lang="ts">
import { Head } from '@inertiajs/vue3';
import { computed, onMounted, onUnmounted, ref } from 'vue';
import InfrastructureLayout from '@/layouts/InfrastructureLayout.vue';

defineOptions({ layout: InfrastructureLayout });
interface Container {
    name: string;
    image: string;
    state: string;
    status: string;
    cpu: string | null;
    memory: string | null;
}
interface Database {
    name: string;
    online: boolean;
    role: string;
    replication?: string;
    server_id?: number | null;
    read_only?: boolean | null;
    super_read_only?: boolean | null;
    gtid_caught_up?: boolean | null;
    receiver?: number | null;
    applier?: number | null;
    worker_errors?: number | null;
}
interface PresenceUser {
    id: string;
    name: string;
    server: string;
    last_seen: string;
}
interface Presence {
    available: boolean;
    total: number | null;
    window_seconds: number;
    by_server: Record<string, number>;
    users: PresenceUser[];
}
interface Snapshot {
    updated_at: string;
    expected_containers: number;
    running_containers: number;
    containers: Container[];
    mysql: Database[];
    redis: Database[];
    mysql_primary_count: number;
    http_status: number | null;
    response_ms: number | null;
    latest_backup: string | null;
    presence?: Presence;
}
interface Operation {
    id: string;
    action: string;
    target: string;
    state: string;
    detail: string;
    created_at: string;
}
interface Operations {
    available: boolean;
    active: string | null;
    history: Operation[];
    backups: string[];
    stopped_replicas?: string[];
}
const snapshot = ref<Snapshot | null>(null);
const operations = ref<Operations | null>(null);
const error = ref('');
const controlError = ref('');
const actionError = ref('');
const operationNotice = ref('');
const checkingRoles = ref(false);
const roleReport = ref<{
    at: string;
    rows: Database[];
    passed: boolean;
    message: string;
} | null>(null);
const loading = ref(false);
const submitting = ref(false);
const section = ref('Overview');
const showInventory = ref(false);
const search = ref('');
const password = ref('');
const selected = ref<{
    action: string;
    target: string;
    label: string;
    warning: string;
} | null>(null);
const nav = [
    'Overview',
    'Servers',
    'Databases',
    'Cache',
    'Deployments',
    'Backups',
    'Activity',
];
const numbers = ['01', '02', '03', '04'];
let timer: ReturnType<typeof setInterval> | undefined;
const toast = ref<{
    title: string;
    message: string;
    kind: 'success' | 'warning' | 'error' | 'info';
} | null>(null);
let toastTimer: ReturnType<typeof setTimeout> | undefined;
const pending = new Set<string>();
function notify(
    title: string,
    message: string,
    kind: 'success' | 'warning' | 'error' | 'info' = 'info',
) {
    if (toastTimer) clearTimeout(toastTimer);
    toast.value = { title, message, kind };
    toastTimer = setTimeout(() => {
        toast.value = null;
    }, 5000);
}
function trackOperations(data: Operations) {
    for (const op of data.history) {
        if (!pending.has(op.id) || ['queued', 'running'].includes(op.state))
            continue;
        pending.delete(op.id);
        notify(
            actionLabel(op.action),
            op.detail,
            op.state === 'passed'
                ? 'success'
                : op.detail.startsWith('Blocked:')
                  ? 'warning'
                  : 'error',
        );
    }
}
const containers = computed(() => snapshot.value?.containers ?? []);
const get = (name: string) => containers.value.find((c) => c.name === name);
const online = (name: string) => get(name)?.state === 'running';
const appOnline = (n: string) =>
    online('lab-php-' + n) && online('lab-nginx-' + n);
const apps = computed(() => numbers.filter(appOnline).length);
const mainDb = computed(
    () =>
        snapshot.value?.mysql.find((s) => s.role === 'Primary')?.name ??
        'Unknown',
);
const mainCache = computed(
    () =>
        snapshot.value?.redis.find((s) => s.role === 'Primary')?.name ??
        'Unknown',
);
const healthy = computed(
    () =>
        !!snapshot.value &&
        !error.value &&
        snapshot.value.running_containers ===
            snapshot.value.expected_containers &&
        snapshot.value.http_status === 200 &&
        snapshot.value.mysql_primary_count === 1 &&
        snapshot.value.mysql.length === 4 &&
        snapshot.value.mysql.every(
            (s) =>
                s.online && ['Source', 'Healthy'].includes(s.replication ?? ''),
        ) &&
        snapshot.value.redis.length === 3 &&
        snapshot.value.redis.every((s) => s.online) &&
        snapshot.value.redis.filter((s) => s.role === 'Primary').length === 1,
);
const busy = computed(
    () =>
        !operations.value?.available ||
        !!operations.value.active ||
        submitting.value ||
        !!error.value,
);
const presence = computed(() => snapshot.value?.presence);
const userCount = (n: string) =>
    presence.value?.available
        ? (presence.value.by_server['lab-php-' + n] ?? 0)
        : 'Unavailable';
const startAllowed = (n: string) =>
    !!operations.value?.stopped_replicas?.includes(n) &&
    !online('lab-mysql-' + n);
const operationBlock = () =>
    error.value
        ? 'Monitoring is unavailable or stale. Restore live monitoring before changing services.'
        : !operations.value?.available
          ? controlError.value || 'Host control broker is unavailable.'
          : operations.value.active
            ? 'Another operation is running. Check Activity for its progress.'
            : 'An operation is being submitted.';
const filtered = computed(() =>
    containers.value.filter((c) =>
        c.name.toLowerCase().includes(search.value.toLowerCase()),
    ),
);
const date = (s: string) =>
    new Date(s).toLocaleString('en-GB', {
        timeZone: 'Europe/London',
        hour12: false,
    });
function backupDate(s: string | null | undefined) {
    return s
        ? s.replace(
              /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})$/,
              '$3/$2/$1 $4:$5:$6',
          )
        : 'Not available';
}
async function request<T>(path: string): Promise<T> {
    const r = await fetch(path, {
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { Accept: 'application/json' },
        signal: AbortSignal.timeout(12000),
    });
    if (!r.ok) {
        let detail = '';
        try {
            const data = (await r.json()) as { message?: string };
            detail = data.message ?? '';
        } catch {
            /* gateway may return HTML */
        }
        throw new Error(`HTTP ${r.status}${detail ? ' — ' + detail : ''}`);
    }
    return (await r.json()) as T;
}
function requireFresh(data: Snapshot) {
    const age = Date.now() - new Date(data.updated_at).getTime();
    if (!Number.isFinite(age) || age > 120000 || age < -30000)
        throw new Error('Monitoring data is stale or the clock is incorrect.');
}
async function verifyDatabaseRoles() {
    section.value = 'Databases';
    if (checkingRoles.value) return;
    checkingRoles.value = true;
    roleReport.value = null;
    try {
        const data = await request<Snapshot>('/infrastructure/status');
        requireFresh(data);
        snapshot.value = data;
        error.value = '';
        const rows = data.mysql;
        const primary = rows.filter(
            (r) =>
                r.online &&
                r.role === 'Primary' &&
                r.read_only === false &&
                r.super_read_only === false,
        );
        const replicas = rows.filter(
            (r) =>
                r.online &&
                r.role === 'Replica' &&
                r.read_only === true &&
                r.super_read_only === true &&
                r.replication === 'Healthy' &&
                r.receiver === 1 &&
                r.applier === 1 &&
                r.worker_errors === 0 &&
                r.gtid_caught_up === true,
        );
        const passed =
            rows.length === 4 &&
            primary.length === 1 &&
            replicas.length === 3 &&
            new Set(rows.map((r) => r.server_id)).size === 4;
        const message = passed
            ? 'PASS — one writable primary, three protected replicas, active replication and captured primary GTID applied on all replicas.'
            : 'CHECK REQUIRED — at least one database role, replication thread, worker error or GTID catch-up check did not pass.';
        roleReport.value = { at: data.updated_at, rows, passed, message };
        notify(
            'Database role verification',
            message,
            passed ? 'success' : 'warning',
        );
    } catch (e) {
        const message =
            e instanceof Error
                ? e.message
                : 'Unable to obtain verification data.';
        roleReport.value = { at: '', rows: [], passed: false, message };
        notify('Verification unavailable', message, 'error');
    } finally {
        checkingRoles.value = false;
    }
}
async function refresh() {
    if (loading.value) return;
    loading.value = true;
    const [monitor, control] = await Promise.allSettled([
        request<Snapshot>('/infrastructure/status'),
        request<Operations>('/infrastructure/operations'),
    ]);
    try {
        if (monitor.status === 'fulfilled') {
            try {
                requireFresh(monitor.value);
                snapshot.value = monitor.value;
                error.value = '';
            } catch (e) {
                error.value =
                    e instanceof Error ? e.message : 'Monitoring unavailable';
            }
        } else
            error.value =
                monitor.reason instanceof Error
                    ? monitor.reason.message
                    : 'Monitoring unavailable';
        if (control.status === 'fulfilled' && control.value.available) {
            operations.value = control.value;
            trackOperations(control.value);
            controlError.value = '';
        } else {
            operations.value = null;
            controlError.value =
                'Host controls unavailable. ' +
                (control.status === 'rejected' &&
                control.reason instanceof Error
                    ? control.reason.message
                    : 'Control broker did not report readiness.');
        }
    } finally {
        loading.value = false;
    }
}
function choose(
    action: string,
    target: string,
    label: string,
    warning = 'This operation changes the live lab. Confirm your account password to continue.',
) {
    if (busy.value) {
        operationNotice.value = operationBlock();
        notify('Operation unavailable', operationNotice.value, 'warning');
        return;
    }
    operationNotice.value = '';
    if (
        action === 'lb-stop' &&
        !numbers
            .slice(0, 2)
            .some((n) => n !== target && online('lab-haproxy-' + n))
    ) {
        notify(
            'Safety restriction',
            'At least one load balancer must remain online. Start the other load balancer first.',
            'warning',
        );
        return;
    }
    if (
        ['app-stop', 'app-restart'].includes(action) &&
        numbers.filter((n) => n !== target && appOnline(n)).length < 2
    ) {
        notify(
            'Safety restriction',
            'At least two other application servers must be healthy. Start another application server first.',
            'warning',
        );
        return;
    }
    selected.value = { action, target, label, warning };
    password.value = '';
    actionError.value = '';
}
function close() {
    selected.value = null;
    password.value = '';
    actionError.value = '';
}
async function execute() {
    if (!selected.value || !password.value || busy.value) return;
    submitting.value = true;
    actionError.value = '';
    try {
        const token = document.cookie
            .split('; ')
            .find((v) => v.startsWith('XSRF-TOKEN='))
            ?.slice(11);
        if (!token)
            throw new Error('Session token unavailable. Refresh the page.');
        const r = await fetch('/infrastructure/operations', {
            method: 'POST',
            credentials: 'same-origin',
            headers: {
                Accept: 'application/json',
                'Content-Type': 'application/json',
                'X-XSRF-TOKEN': decodeURIComponent(token),
            },
            body: JSON.stringify({
                action: selected.value.action,
                target: selected.value.target,
                password: password.value,
                confirmation: 'CONFIRM',
            }),
        });
        password.value = '';
        const data = (await r.json()) as { message?: string; id?: string };
        if (!r.ok) throw new Error(data.message ?? `HTTP ${r.status}`);
        if (data.id) pending.add(data.id);
        notify(
            'Operation submitted',
            selected.value?.label + ' — waiting for host confirmation.',
            'info',
        );
        close();
        await refresh();
    } catch (e) {
        actionError.value = e instanceof Error ? e.message : 'Operation failed';
        notify('Operation not confirmed', actionError.value, 'error');
    } finally {
        submitting.value = false;
    }
}
const dbNumber = (s: Database) => s.name.slice(-2);
const actionLabel = (s: string) =>
    s.replaceAll('-', ' ').replace(/^./, (c) => c.toUpperCase());
onMounted(() => {
    void refresh();
    timer = setInterval(() => void refresh(), 5000);
});
onUnmounted(() => {
    if (timer) clearInterval(timer);
    if (toastTimer) clearTimeout(toastTimer);
});
</script>
<template>
    <Head title="Infrastructure Control Centre" />
    <main class="control-centre">
        <header class="top">
            <div class="brand">
                <span class="logo">▱</span>
                <div>
                    <strong>Load Balancer Lab</strong
                    ><small>Infrastructure Control Centre · V2.5</small>
                </div>
            </div>
            <nav aria-label="Infrastructure navigation">
                <button
                    v-for="item in nav"
                    :key="item"
                    :class="{ active: section === item }"
                    @click="section = item"
                >
                    {{ item }}
                </button>
            </nav>
            <div class="top-right">
                <span class="pill" :class="healthy ? 'good' : 'warn'">{{
                    healthy ? '● All systems healthy' : '● Check required'
                }}</span
                ><button @click="refresh" :disabled="loading">
                    {{ loading ? 'Refreshing…' : 'Refresh' }}
                </button>
            </div>
        </header>
        <div class="content">
            <div class="heading">
                <div>
                    <p class="eyebrow">
                        OPERATIONS / {{ section.toUpperCase() }}
                    </p>
                    <h1>
                        {{
                            section === 'Overview'
                                ? 'Infrastructure overview'
                                : section
                        }}
                    </h1>
                    <p>Laravel 13 · PHP 8.5 · MySQL 8.4 · Redis · HAProxy</p>
                </div>
                <div class="timestamp">
                    {{
                        snapshot
                            ? date(snapshot.updated_at)
                            : 'Waiting for live data'
                    }}<br />Live monitoring · 15s collector
                </div>
            </div>
            <div v-if="error" class="alert">
                {{ error }} — displayed data may be outdated.
            </div>
            <div v-if="controlError" class="alert">{{ controlError }}</div>
            <div v-if="operationNotice" class="alert" role="alert">
                {{ operationNotice }}
                <button @click="operationNotice = ''">Dismiss</button>
            </div>
            <div v-if="snapshot" class="dashboard">
                <div class="metrics" v-if="section === 'Overview'">
                    <article>
                        <small>System status</small
                        ><strong :class="healthy ? 'good' : 'warn'">{{
                            healthy ? 'Healthy' : 'Check required'
                        }}</strong>
                        <p>
                            {{
                                healthy
                                    ? 'All monitored checks passed'
                                    : 'Inspect service status'
                            }}
                        </p>
                    </article>
                    <article>
                        <small>Containers running</small
                        ><strong
                            >{{ snapshot.running_containers }} /
                            {{ snapshot.expected_containers }}</strong
                        >
                        <div class="meter">
                            <span
                                :style="{
                                    width: `${(100 * snapshot.running_containers) / Math.max(1, snapshot.expected_containers)}%`,
                                }"
                            ></span>
                        </div>
                    </article>
                    <article>
                        <small>Application servers</small
                        ><strong>{{ apps }} / 4</strong>
                        <p>Web and PHP pairs online</p>
                    </article>
                    <article>
                        <small>Main database</small
                        ><strong>{{ mainDb }}</strong>
                        <p>Read &amp; write</p>
                    </article>
                    <article>
                        <small>Active cache server</small
                        ><strong>{{ mainCache }}</strong>
                        <p>Shared sessions &amp; cache</p>
                    </article>
                    <article>
                        <small>Gateway response</small
                        ><strong
                            >{{ snapshot.response_ms ?? '—' }}
                            <small>ms</small></strong
                        >
                        <p>Latest health request</p>
                    </article>
                </div>
                <section
                    v-if="['Overview', 'Servers'].includes(section)"
                    class="panel presence-panel"
                >
                    <h2>
                        Online visitors
                        <small>{{
                            presence?.available
                                ? `${presence.total} active`
                                : 'Unavailable'
                        }}</small>
                    </h2>
                    <div class="body">
                        <p class="hint">
                            Logged-in users and guest sessions connected within
                            the last 30 seconds. Server shows the most recent
                            request handler.
                        </p>
                        <p v-if="!presence?.available" class="alert">
                            Shared Redis presence data is unavailable.
                        </p>
                        <template v-else
                            ><div
                                v-if="presence?.available"
                                class="visitor-summary"
                            >
                                <article>
                                    <small>Total online</small>
                                    <strong>{{ presence.total }}</strong>
                                </article>
                                <article>
                                    <small>Logged in</small>
                                    <strong>{{
                                        presence.users.filter(
                                            (u) => !u.id.startsWith('guest:'),
                                        ).length
                                    }}</strong>
                                </article>
                                <article>
                                    <small>Guests</small>
                                    <strong>{{
                                        presence.users.filter((u) =>
                                            u.id.startsWith('guest:'),
                                        ).length
                                    }}</strong>
                                </article>
                            </div>
                            <div class="presence-grid">
                                <article v-for="n in numbers" :key="n">
                                    <small>Application {{ n }}</small
                                    ><strong>{{ userCount(n) }}</strong
                                    ><span>Visitors last served</span>
                                </article>
                            </div>
                            <p
                                v-if="presence.by_server['Unknown']"
                                class="hint"
                            >
                                {{ presence.by_server['Unknown'] }} users have
                                an unmapped server.
                            </p>
                            <div
                                v-if="presence.users.length"
                                class="table-wrap"
                            >
                                <table>
                                    <thead>
                                        <tr>
                                            <th>Visitor</th>
                                            <th>Type</th>
                                            <th>Last application server</th>
                                            <th>
                                                Last application activity (UK)
                                            </th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        <tr
                                            v-for="u in presence.users"
                                            :key="u.id"
                                        >
                                            <td>
                                                {{ u.name || 'User ' + u.id }}
                                            </td>
                                            <td>
                                                <span
                                                    class="pill"
                                                    :class="
                                                        u.id.startsWith(
                                                            'guest:',
                                                        )
                                                            ? 'warn'
                                                            : 'good'
                                                    "
                                                    >{{
                                                        u.id.startsWith(
                                                            'guest:',
                                                        )
                                                            ? 'Guest'
                                                            : 'Logged in'
                                                    }}</span
                                                >
                                            </td>
                                            <td>{{ u.server }}</td>
                                            <td>{{ date(u.last_seen) }}</td>
                                        </tr>
                                    </tbody>
                                </table>
                            </div>
                            <p v-else class="hint">
                                No visitors active in this window.
                            </p></template
                        >
                    </div>
                </section>
                <div
                    class="actions"
                    v-if="
                        ['Overview', 'Deployments', 'Backups'].includes(section)
                    "
                >
                    <section class="panel" v-if="section === 'Overview'">
                        <h2>Infrastructure control</h2>
                        <div class="body">
                            <p>Manage services and verify database health.</p>
                            <div class="buttons">
                                <button @click="section = 'Servers'">
                                    Manage servers</button
                                ><button @click="section = 'Databases'">
                                    Manage databases</button
                                ><button
                                    @click="verifyDatabaseRoles"
                                    :disabled="checkingRoles"
                                >
                                    Verify databases
                                </button>
                            </div>
                        </div>
                    </section>
                    <section
                        class="panel"
                        v-if="['Overview', 'Deployments'].includes(section)"
                    >
                        <h2>Rolling maintenance</h2>
                        <div class="body">
                            <p>
                                Restart application pairs sequentially with
                                readiness checks.
                            </p>
                            <div class="buttons">
                                <button
                                    class="primary"
                                    @click="
                                        choose(
                                            'rolling-restart',
                                            '',
                                            'Rolling application restart',
                                        )
                                    "
                                >
                                    Rolling restart</button
                                ><a
                                    href="https://github.com/tuckbloor/load-balancer-lab/actions"
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    >GitHub releases ↗</a
                                >
                            </div>
                            <p v-if="section === 'Deployments'" class="hint">
                                Release deployment and rollback remain in the
                                existing GitHub workflow / host procedure. No
                                database migrations are run by rolling restart.
                            </p>
                        </div>
                    </section>
                    <section
                        class="panel"
                        v-if="['Overview', 'Backups'].includes(section)"
                    >
                        <h2>Backup &amp; recovery</h2>
                        <div class="body">
                            <p>
                                Latest backup:
                                <b>{{ backupDate(snapshot.latest_backup) }}</b>
                            </p>
                            <div class="buttons">
                                <button
                                    class="positive"
                                    @click="
                                        choose('backup', '', 'Run backup now')
                                    "
                                >
                                    Run backup now</button
                                ><button
                                    @click="
                                        choose(
                                            'restore-test',
                                            '',
                                            'Test latest backup restoration',
                                            'Restores into a temporary isolated MySQL container and volume, not the live databases.',
                                        )
                                    "
                                >
                                    Restore test
                                </button>
                            </div>
                            <p v-if="section === 'Backups'" class="hint">
                                Windows SQL backups are stored outside the
                                application bind mount. Automatic backup
                                scheduling is not configured.
                            </p>
                        </div>
                    </section>
                </div>
                <div
                    class="clusters"
                    :class="{ 'single-section': section !== 'Overview' }"
                    v-if="
                        ['Overview', 'Servers', 'Databases', 'Cache'].includes(
                            section,
                        )
                    "
                >
                    <section
                        class="panel"
                        v-if="['Overview', 'Servers'].includes(section)"
                    >
                        <h2>
                            <span class="symbol">⇄</span> Traffic load balancers
                        </h2>
                        <div class="body">
                            <div
                                v-for="n in numbers.slice(0, 2)"
                                :key="n"
                                class="server"
                            >
                                <div>
                                    <b>Load balancer {{ n }}</b
                                    ><small
                                        >HAProxy · lab-haproxy-{{ n }}</small
                                    >
                                </div>
                                <span
                                    class="pill"
                                    :class="
                                        online('lab-haproxy-' + n)
                                            ? 'good'
                                            : 'warn'
                                    "
                                    >{{
                                        online('lab-haproxy-' + n)
                                            ? 'Online'
                                            : 'Offline'
                                    }}</span
                                >
                                <div
                                    v-if="section === 'Servers'"
                                    class="buttons"
                                >
                                    <button
                                        :disabled="online('lab-haproxy-' + n)"
                                        @click="
                                            choose(
                                                'lb-start',
                                                n,
                                                'Start load balancer ' + n,
                                            )
                                        "
                                    >
                                        Start</button
                                    ><button
                                        class="danger"
                                        :disabled="!online('lab-haproxy-' + n)"
                                        @click="
                                            choose(
                                                'lb-stop',
                                                n,
                                                'Stop load balancer ' + n,
                                            )
                                        "
                                    >
                                        Stop
                                    </button>
                                </div>
                            </div>
                            <p class="hint">
                                Two traffic distributors behind one entry
                                gateway. At least one must stay online.
                            </p>
                        </div>
                    </section>
                    <section
                        class="panel"
                        v-if="['Overview', 'Servers'].includes(section)"
                    >
                        <h2>
                            <span class="symbol">▤</span> Application servers
                        </h2>
                        <div class="body">
                            <div v-for="n in numbers" :key="n" class="server">
                                <div>
                                    <b>Application {{ n }}</b
                                    ><small
                                        >Nginx + PHP · CPU
                                        {{
                                            get('lab-php-' + n)?.cpu ?? '—'
                                        }}</small
                                    >
                                </div>
                                <span
                                    class="pill"
                                    :class="appOnline(n) ? 'good' : 'warn'"
                                    >{{
                                        appOnline(n) ? 'Online' : 'Offline'
                                    }}</span
                                >
                                <div
                                    v-if="section === 'Servers'"
                                    class="buttons"
                                >
                                    <button
                                        :disabled="appOnline(n)"
                                        @click="
                                            choose(
                                                'app-start',
                                                n,
                                                'Start application ' + n,
                                            )
                                        "
                                    >
                                        Start</button
                                    ><button
                                        :disabled="!appOnline(n)"
                                        @click="
                                            choose(
                                                'app-restart',
                                                n,
                                                'Restart application ' + n,
                                            )
                                        "
                                    >
                                        Restart</button
                                    ><button
                                        class="danger"
                                        :disabled="!appOnline(n)"
                                        @click="
                                            choose(
                                                'app-stop',
                                                n,
                                                'Stop application ' + n,
                                            )
                                        "
                                    >
                                        Stop
                                    </button>
                                </div>
                            </div>
                            <p class="hint">
                                Protected mode: at least two other healthy
                                application servers are required before stopping
                                or restarting a server.
                            </p>
                        </div>
                    </section>
                    <section
                        class="panel"
                        v-if="['Overview', 'Databases'].includes(section)"
                    >
                        <h2><span class="symbol">▱</span> MySQL databases</h2>
                        <div class="body">
                            <div
                                v-for="s in snapshot.mysql"
                                :key="s.name"
                                class="server"
                            >
                                <div>
                                    <b
                                        >{{ s.name }}
                                        <span
                                            v-if="s.role === 'Primary'"
                                            class="star"
                                            >★</span
                                        ></b
                                    ><small
                                        >{{
                                            s.role === 'Primary'
                                                ? 'Main database · Read & write'
                                                : s.role === 'Replica'
                                                  ? 'Read-only database'
                                                  : s.role
                                        }}
                                        ·
                                        {{ s.replication ?? 'Unknown' }}</small
                                    >
                                </div>
                                <span
                                    class="pill"
                                    :class="s.online ? 'good' : 'warn'"
                                    >{{ s.online ? 'Online' : 'Offline' }}</span
                                >
                                <div
                                    v-if="section === 'Databases'"
                                    class="buttons"
                                >
                                    <template
                                        v-if="s.role === 'Replica' && s.online"
                                        ><button
                                            @click="
                                                choose(
                                                    'db-restart',
                                                    dbNumber(s),
                                                    'Restart ' + s.name,
                                                    'Restart a confirmed read-only replica. Requests routed to this database may fail during maintenance.',
                                                )
                                            "
                                        >
                                            Restart</button
                                        ><button
                                            class="danger"
                                            @click="
                                                choose(
                                                    'db-stop',
                                                    dbNumber(s),
                                                    'Stop ' + s.name,
                                                    'Stop one confirmed read-only replica. The primary remains online; requests routed directly to this replica may fail.',
                                                )
                                            "
                                        >
                                            Stop
                                        </button></template
                                    ><button
                                        v-else-if="startAllowed(dbNumber(s))"
                                        class="positive"
                                        @click="
                                            choose(
                                                'db-start',
                                                dbNumber(s),
                                                'Start ' + s.name,
                                                'Restart a previously verified read-only replica and wait for replication catch-up.',
                                            )
                                        "
                                    >
                                        Start</button
                                    ><small v-else-if="s.role === 'Primary'"
                                        >Primary protected</small
                                    ><small v-else-if="!s.online"
                                        >Start requires a verified replica
                                        shutdown record</small
                                    >
                                </div>
                            </div>
                            <p class="hint">
                                Single writer · synchronised read-only copies.
                                Automatic database promotion is not enabled.
                            </p>
                            <button
                                v-if="section === 'Databases'"
                                @click="verifyDatabaseRoles"
                                :disabled="checkingRoles"
                            >
                                Verify database roles
                            </button>
                        </div>
                    </section>
                    <section
                        class="panel"
                        v-if="['Overview', 'Cache'].includes(section)"
                    >
                        <h2>
                            <span class="symbol">ϟ</span> Cache &amp; sessions
                        </h2>
                        <div class="body">
                            <div
                                v-for="s in snapshot.redis"
                                :key="s.name"
                                class="server"
                            >
                                <div>
                                    <b
                                        >{{ s.name }}
                                        <span
                                            v-if="s.role === 'Primary'"
                                            class="star"
                                            >★</span
                                        ></b
                                    ><small>{{
                                        s.role === 'Primary'
                                            ? 'Active cache server'
                                            : s.role === 'Replica'
                                              ? 'Standby cache server'
                                              : s.role
                                    }}</small>
                                </div>
                                <span
                                    class="pill"
                                    :class="s.online ? 'good' : 'warn'"
                                    >{{ s.online ? 'Online' : 'Offline' }}</span
                                >
                            </div>
                            <p class="hint">
                                Three Sentinel failover managers · shared state
                                across applications.
                            </p>
                            <div
                                v-if="section === 'Cache'"
                                v-for="n in numbers.slice(0, 3)"
                                :key="n"
                                class="server"
                            >
                                <b>Failover manager {{ n }}</b
                                ><span
                                    class="pill"
                                    :class="
                                        online('lab-sentinel-' + n)
                                            ? 'good'
                                            : 'warn'
                                    "
                                    >{{
                                        online('lab-sentinel-' + n)
                                            ? 'Online'
                                            : 'Offline'
                                    }}</span
                                >
                            </div>
                        </div>
                    </section>
                </div>
                <section v-if="section === 'Databases'" class="panel">
                    <h2>
                        Database verification report
                        <small>{{
                            roleReport?.at
                                ? date(roleReport.at)
                                : 'Latest collector sample'
                        }}</small>
                    </h2>
                    <div class="body">
                        <button
                            class="primary"
                            :disabled="checkingRoles"
                            @click="verifyDatabaseRoles"
                        >
                            {{
                                checkingRoles
                                    ? 'Checking databases…'
                                    : 'Verify database roles'
                            }}
                        </button>
                        <p class="hint">
                            Read-only check of the latest live collector sample;
                            no password or control broker required. GTID
                            confirms that the primary transactions captured at
                            sampling time have been applied, not permanent zero
                            lag.
                        </p>
                        <div
                            v-if="roleReport"
                            :class="
                                roleReport.passed
                                    ? 'verification-pass'
                                    : 'alert'
                            "
                            role="status"
                        >
                            {{ roleReport.message }}
                        </div>
                        <div v-if="roleReport?.rows.length" class="table-wrap">
                            <table>
                                <thead>
                                    <tr>
                                        <th>Database</th>
                                        <th>Role</th>
                                        <th>Read only</th>
                                        <th>Super read only</th>
                                        <th>Receiver</th>
                                        <th>Applier</th>
                                        <th>Worker errors</th>
                                        <th>Primary GTID applied</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    <tr
                                        v-for="r in roleReport.rows"
                                        :key="r.name"
                                    >
                                        <td>{{ r.name }}</td>
                                        <td>{{ r.role }}</td>
                                        <td>
                                            {{
                                                r.read_only == null
                                                    ? 'Unknown'
                                                    : r.read_only
                                                      ? 'ON'
                                                      : 'OFF'
                                            }}
                                        </td>
                                        <td>
                                            {{
                                                r.super_read_only == null
                                                    ? 'Unknown'
                                                    : r.super_read_only
                                                      ? 'ON'
                                                      : 'OFF'
                                            }}
                                        </td>
                                        <td>
                                            {{
                                                r.role === 'Primary'
                                                    ? 'N/A'
                                                    : r.receiver === 1
                                                      ? 'ON'
                                                      : r.receiver === 0
                                                        ? 'OFF'
                                                        : 'Unknown'
                                            }}
                                        </td>
                                        <td>
                                            {{
                                                r.role === 'Primary'
                                                    ? 'N/A'
                                                    : r.applier === 1
                                                      ? 'ON'
                                                      : r.applier === 0
                                                        ? 'OFF'
                                                        : 'Unknown'
                                            }}
                                        </td>
                                        <td>
                                            {{
                                                r.role === 'Primary'
                                                    ? 'N/A'
                                                    : (r.worker_errors ??
                                                      'Unknown')
                                            }}
                                        </td>
                                        <td>
                                            {{
                                                r.role === 'Primary'
                                                    ? 'Source'
                                                    : r.gtid_caught_up === true
                                                      ? 'Yes'
                                                      : r.gtid_caught_up ===
                                                          false
                                                        ? 'Not yet'
                                                        : 'Unknown'
                                            }}
                                        </td>
                                    </tr>
                                </tbody>
                            </table>
                        </div>
                    </div>
                </section>
                <div class="lower" v-if="section === 'Overview'">
                    <section class="panel">
                        <h2>System architecture</h2>
                        <div class="body diagram">
                            <div class="node">Browser</div>
                            <span>→</span>
                            <div class="node">
                                Gateway<small>Single entry point</small>
                            </div>
                            <span>→</span>
                            <div class="node">2 × HAProxy</div>
                            <span>→</span>
                            <div class="node">4 × App pairs</div>
                            <span>→</span>
                            <div class="dest">
                                <div class="node">
                                    MySQL<small>1 writer · 3 readers</small>
                                </div>
                                <div class="node">
                                    Redis<small>1 active · 2 standby</small>
                                </div>
                            </div>
                        </div>
                        <p class="hint architecture-note">
                            All containers share one physical host. The gateway
                            and database/cache routers remain single points of
                            failure.
                        </p>
                    </section>
                    <section class="panel">
                        <h2>Resource usage</h2>
                        <div class="body">
                            <p class="hint">
                                Live PHP container CPU and memory. Host-wide
                                utilisation and traffic history are not
                                collected.
                            </p>
                            <div v-for="n in numbers" :key="n" class="server">
                                <b>APP {{ n }}</b
                                ><span>{{
                                    get('lab-php-' + n)?.cpu ?? '—'
                                }}</span
                                ><small>{{
                                    get('lab-php-' + n)?.memory ?? '—'
                                }}</small>
                            </div>
                        </div>
                    </section>
                    <section class="panel">
                        <h2>Recent activity</h2>
                        <div class="body">
                            <p v-if="!operations?.history.length" class="hint">
                                No management operations recorded.
                            </p>
                            <div
                                v-for="op in operations?.history.slice(0, 4)"
                                :key="op.id"
                                class="log"
                            >
                                <span
                                    class="pill"
                                    :class="
                                        op.state === 'passed' ? 'good' : 'warn'
                                    "
                                    >{{ op.state }}</span
                                >
                                <div>
                                    <b
                                        >{{ actionLabel(op.action) }}
                                        {{ op.target }}</b
                                    ><small>{{ op.detail }}</small>
                                </div>
                            </div>
                            <button @click="section = 'Activity'">
                                View all activity
                            </button>
                        </div>
                    </section>
                </div>
                <section
                    v-if="['Overview', 'Servers'].includes(section)"
                    class="panel"
                >
                    <h2>
                        Container inventory
                        <small>{{ containers.length }} containers</small
                        ><button
                            v-if="section === 'Overview'"
                            @click="showInventory = !showInventory"
                        >
                            {{
                                showInventory
                                    ? 'Hide inventory'
                                    : 'Show inventory'
                            }}
                        </button>
                    </h2>
                    <div
                        v-if="section === 'Servers' || showInventory"
                        class="body"
                    >
                        <input
                            v-model="search"
                            placeholder="Search containers"
                            aria-label="Search containers"
                        />
                        <div class="table-wrap">
                            <table>
                                <thead>
                                    <tr>
                                        <th>Container</th>
                                        <th>State</th>
                                        <th>Health / uptime</th>
                                        <th>CPU</th>
                                        <th>Memory</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    <tr v-for="c in filtered" :key="c.name">
                                        <td>{{ c.name }}</td>
                                        <td
                                            :class="
                                                c.state === 'running'
                                                    ? 'good'
                                                    : 'warn'
                                            "
                                        >
                                            {{ c.state }}
                                        </td>
                                        <td>{{ c.status }}</td>
                                        <td>{{ c.cpu ?? '—' }}</td>
                                        <td>{{ c.memory ?? '—' }}</td>
                                    </tr>
                                </tbody>
                            </table>
                        </div>
                    </div>
                </section>
                <section v-if="section === 'Backups'" class="panel">
                    <h2>Backup history</h2>
                    <div class="body">
                        <p v-if="!operations?.backups.length" class="hint">
                            No backup inventory available.
                        </p>
                        <div
                            v-for="b in operations?.backups"
                            :key="b"
                            class="server"
                        >
                            <b>{{ backupDate(b) }}</b
                            ><span class="pill good">SQL archive present</span>
                        </div>
                        <p class="hint">
                            SQL archive presence is not proof of successful
                            restoration. Use Restore test to verify the latest
                            backup. Application configuration and secrets are
                            not included.
                        </p>
                    </div>
                </section>
                <section v-if="section === 'Activity'" class="panel">
                    <h2>Management activity</h2>
                    <div class="body">
                        <p v-if="!operations?.history.length">
                            No operations recorded.
                        </p>
                        <div
                            v-for="op in operations?.history"
                            :key="op.id"
                            class="log"
                        >
                            <span
                                class="pill"
                                :class="op.state === 'passed' ? 'good' : 'warn'"
                                >{{ op.state }}</span
                            >
                            <div>
                                <b
                                    >{{ actionLabel(op.action) }}
                                    {{ op.target }}</b
                                ><small
                                    >{{ date(op.created_at) }} ·
                                    {{ op.detail }}</small
                                >
                            </div>
                        </div>
                    </div>
                </section>
            </div>
            <p v-else>Waiting for infrastructure data…</p>
            <footer>
                Load Balancer Lab · Single-host training environment
                <span>{{
                    operations?.active
                        ? 'Management operation running'
                        : 'Management idle'
                }}</span>
            </footer>
        </div>
        <div v-if="selected" class="modal-backdrop" @click.self="close">
            <form class="modal" @submit.prevent="execute">
                <h2>{{ selected.label }}</h2>
                <p>{{ selected.warning }}</p>
                <label for="control-password"
                    >Confirm your account password</label
                ><input
                    id="control-password"
                    v-model="password"
                    type="password"
                    autocomplete="current-password"
                    required
                />
                <p v-if="actionError" class="alert">{{ actionError }}</p>
                <div class="buttons">
                    <button type="button" :disabled="submitting" @click="close">
                        Cancel</button
                    ><button
                        class="primary"
                        type="submit"
                        :disabled="busy || !password"
                    >
                        {{ submitting ? 'Submitting…' : 'Confirm operation' }}
                    </button>
                </div>
            </form>
        </div>
        <Transition name="toast-fade"
            ><aside
                v-if="toast"
                class="notification"
                :class="toast.kind"
                role="status"
                aria-live="polite"
            >
                <div>
                    <strong>{{ toast.title }}</strong>
                    <p>{{ toast.message }}</p>
                </div>
                <button aria-label="Dismiss notification" @click="toast = null">
                    ×
                </button>
            </aside></Transition
        >
    </main>
</template>
<style scoped>
.control-centre {
    min-height: 100vh;
    background: #f1f5f9;
    color: #17283e;
    font:
        14px/1.5 system-ui,
        sans-serif;
    color-scheme: light;
}
.top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 18px;
    padding: 15px 22px;
    background: #ffffff;
    border-bottom: 1px solid #dce4ee;
    flex-wrap: wrap;
}
.brand,
.top-right,
nav,
.buttons {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
}
.brand strong {
    font-size: 21px;
    letter-spacing: -0.5px;
}
.brand small,
.server small,
.log small,
.node small {
    display: block;
    color: #52657d;
    font-size: 12px;
}
.logo {
    font-size: 36px;
    color: #2563eb;
    line-height: 1;
}
.top-right {
    margin-left: auto;
}
button,
a {
    font: inherit;
}
button,
.buttons a {
    padding: 8px 11px;
    border: 1px solid #cbd5e1;
    background: #ffffff;
    color: #17283e;
    border-radius: 6px;
    cursor: pointer;
    text-decoration: none;
}
button:hover:not(:disabled),
.buttons a:hover {
    background: #e9f1fc;
}
button:disabled {
    opacity: 0.45;
    cursor: not-allowed;
}
nav button.active,
.primary {
    background: #2459b8;
    border-color: #2459b8;
}
.positive {
    background: #18764a;
    border-color: #18764a;
}
.danger {
    background: #fff1f2;
    border-color: #e7b7bf;
}
.content {
    max-width: 1920px;
    margin: auto;
    padding: 20px;
}
.heading {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    margin-bottom: 18px;
}
.heading h1 {
    font-size: 25px;
    font-weight: 700;
    margin: 2px 0;
}
.heading p,
.timestamp,
.hint,
footer {
    color: #52657d;
    font-size: 12px;
}
.eyebrow {
    letter-spacing: 1.5px;
    font-weight: 700;
}
.timestamp {
    text-align: right;
}
.dashboard {
    display: grid;
    gap: 15px;
}
.metrics,
.clusters,
.actions,
.lower {
    display: grid;
    gap: 14px;
}
.metrics {
    grid-template-columns: repeat(6, minmax(0, 1fr));
}
.clusters {
    grid-template-columns: repeat(4, minmax(0, 1fr));
}
.clusters.single-section {
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
}
.actions,
.lower {
    grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
}
.metrics article,
.panel {
    border: 1px solid #d5e0ed;
    border-radius: 9px;
    background: #ffffff;
    min-width: 0;
    overflow: hidden;
}
.metrics article {
    padding: 15px;
    background: linear-gradient(135deg, #ffffff, #f6faff);
}
.metrics small,
.metrics p {
    color: #52657d;
    font-size: 12px;
}
.metrics strong {
    display: block;
    font-size: 21px;
    line-height: 1.3;
    margin: 8px 0;
    overflow-wrap: anywhere;
}
.metrics p {
    margin: 0;
}
.good {
    color: #18764a;
}
.warn {
    color: #a15b08;
}
.pill {
    display: inline-flex;
    align-items: center;
    white-space: nowrap;
    border: 1px solid currentColor;
    border-radius: 20px;
    font-size: 11px;
    font-weight: 650;
    padding: 2px 8px;
}
.meter {
    height: 7px;
    background: #dce5ef;
    border-radius: 6px;
    overflow: hidden;
    margin-top: 14px;
}
.meter span {
    display: block;
    background: #259761;
    height: 100%;
}
.panel h2 {
    display: flex;
    align-items: center;
    gap: 8px;
    background: #edf3fa;
    border-bottom: 1px solid #d5e0ed;
    font-size: 15px;
    font-weight: 650;
    padding: 11px 14px;
    margin: 0;
}
.panel h2 small {
    margin-left: auto;
    color: #52657d;
    font-weight: 400;
}
.symbol {
    font-size: 20px;
    color: #2563a5;
}
.body {
    padding: 12px;
}
.body p {
    margin: 0 0 10px;
}
.server {
    display: flex;
    align-items: center;
    gap: 8px;
    justify-content: space-between;
    padding: 10px 0;
    border-bottom: 1px solid #e1e8f0;
    flex-wrap: wrap;
}
.server:last-child {
    border-bottom: 0;
}
.server b {
    font-size: 13px;
}
.server .buttons {
    width: 100%;
}
.star {
    color: #b7791f;
}
.hint {
    margin-top: 10px !important;
}
.diagram {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 7px;
    flex-wrap: wrap;
}
.node {
    border: 1px solid #b8cde5;
    background: #eff5fc;
    border-radius: 5px;
    padding: 9px;
    text-align: center;
    font-size: 12px;
}
.dest {
    display: grid;
    gap: 5px;
}
.architecture-note {
    padding: 0 12px 12px;
}
.log {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    padding: 10px 0;
    border-bottom: 1px solid #e1e8f0;
}
.log b {
    font-size: 13px;
}
.log:last-of-type {
    margin-bottom: 10px;
}
input {
    padding: 9px 12px;
    background: #ffffff;
    border: 1px solid #cbd5e1;
    color: #17283e;
    border-radius: 6px;
    max-width: 100%;
}
.table-wrap {
    overflow: auto;
    margin-top: 10px;
}
table {
    width: 100%;
    border-collapse: collapse;
    text-align: left;
    white-space: nowrap;
}
th,
td {
    padding: 9px 10px;
    border-bottom: 1px solid #e1e8f0;
}
th {
    font-size: 12px;
    color: #52657d;
    background: #edf3fa;
}
footer {
    display: flex;
    justify-content: space-between;
    margin-top: 18px;
}
.alert {
    padding: 10px 12px;
    background: #fff7e6;
    color: #82470b;
    border: 1px solid #e5c38c;
    border-radius: 6px;
    margin-bottom: 12px;
}
.modal-backdrop {
    position: fixed;
    inset: 0;
    z-index: 1000;
    display: grid;
    place-items: center;
    background: #000a;
    padding: 16px;
}
.modal {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 10px;
    padding: 24px;
    max-width: 460px;
    width: 100%;
    display: grid;
    gap: 14px;
}
.modal h2 {
    font-size: 20px;
    font-weight: 700;
}
.modal .buttons {
    justify-content: flex-end;
}
@media (max-width: 1250px) {
    .metrics {
        grid-template-columns: repeat(3, minmax(0, 1fr));
    }
    .clusters {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
}
@media (max-width: 650px) {
    .content {
        padding: 12px;
    }
    .metrics {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .clusters,
    .clusters.single-section,
    .actions,
    .lower {
        grid-template-columns: 1fr;
    }
    .heading {
        align-items: flex-start;
        flex-direction: column;
    }
    .timestamp {
        text-align: left;
    }
    .top-right {
        margin-left: 0;
    }
    footer {
        flex-direction: column;
    }
}

nav button.active,
.primary,
.positive {
    color: #fff;
}
nav button.active:hover,
.primary:hover:not(:disabled) {
    background: #19469a;
}
.positive:hover:not(:disabled) {
    background: #11613a;
}
.danger {
    color: #a51d37;
}
.danger:hover:not(:disabled) {
    background: #ffe0e5;
}
.metrics article,
.panel {
    box-shadow: 0 2px 5px #152a4610;
}
.top {
    box-shadow: 0 2px 8px #152a460a;
}
.pill.good {
    background: #edf9f1;
}
.pill.warn {
    background: #fff8e8;
}
.notification {
    position: fixed;
    right: 24px;
    top: 24px;
    z-index: 1200;
    width: min(440px, calc(100vw - 48px));
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    padding: 18px 20px;
    background: #fff;
    color: #17283e;
    border: 1px solid #ccd8e5;
    border-left: 5px solid #2563eb;
    border-radius: 9px;
    box-shadow: 0 12px 40px #17283e26;
}
.notification.success {
    border-left-color: #18764a;
}
.notification.warning {
    border-left-color: #c27a13;
}
.notification.error {
    border-left-color: #b42338;
}
.notification strong {
    font-size: 16px;
}
.notification p {
    margin: 5px 0 0;
    color: #42566f;
    overflow-wrap: anywhere;
}
.notification button {
    padding: 2px 9px;
    font-size: 20px;
    line-height: 1.3;
}
.toast-fade-enter-active,
.toast-fade-leave-active {
    transition:
        opacity 0.3s ease,
        transform 0.3s ease;
}
.toast-fade-enter-from,
.toast-fade-leave-to {
    opacity: 0;
    transform: translateY(-8px);
}

.control-centre {
    background: #eef2f7;
    color: #162b45;
    min-height: 100dvh;
}
.top {
    display: grid;
    grid-template-columns: 1fr auto;
    gap: 0 24px;
    padding: 19px 30px 0;
    background: #16365a;
    color: #fff;
    border: 0;
    box-shadow: 0 3px 12px #193b6026;
}
.brand {
    grid-column: 1;
    grid-row: 1;
}
.brand small {
    color: #c6d7ed;
}
.logo {
    color: #96c6ff;
}
.top-right {
    grid-column: 2;
    grid-row: 1;
    margin: 0;
}
.top-right .pill.good {
    color: #d0fce4;
    background: #205441;
    border-color: #44886b;
}
.top-right .pill.warn {
    color: #ffe5b0;
    background: #67481c;
    border-color: #ad803a;
}
.top-right button {
    background: #244970;
    color: #fff;
    border-color: #57779c;
}
.top nav {
    grid-column: 1/-1;
    grid-row: 2;
    gap: 4px;
    margin-top: 17px;
    overflow: auto;
    flex-wrap: nowrap;
}
.top nav button {
    border: 0;
    border-radius: 6px 6px 0 0;
    background: transparent;
    color: #dce8f7;
    padding: 12px 20px;
    white-space: nowrap;
}
.top nav button.active {
    background: #eef2f7;
    color: #173c69;
    font-weight: 700;
}
.top nav button:hover:not(.active) {
    background: #284e76;
    color: white;
}
.content {
    padding: 28px 32px;
    max-width: 1640px;
}
.heading h1 {
    font-size: 30px;
    letter-spacing: -0.8px;
}
.heading {
    margin-bottom: 24px;
}
.metrics {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 16px;
}
.metrics article {
    background: #fff;
    border-top: 3px solid #7299c7;
    padding: 19px 20px;
}
.metrics strong {
    font-size: 26px;
}
.metrics small {
    font-weight: 600;
}
.dashboard {
    gap: 22px;
}
.clusters {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 20px;
}
.actions,
.lower {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 20px;
}
.actions .panel {
    border-top: 3px solid #3275b7;
}
.panel {
    border-radius: 10px;
    box-shadow: 0 3px 10px #172b4509;
}
.panel h2 {
    padding: 15px 20px;
    background: #fff;
    border-bottom: 1px solid #dce4ef;
    font-size: 17px;
    color: #203c5d;
}
.body {
    padding: 16px 20px;
}
.server {
    padding: 13px 0;
}
.server b {
    font-size: 14px;
}
.server small {
    font-size: 13px;
}
.hint {
    font-size: 13px;
}
.panel h2 button {
    font-size: 12px;
    padding: 5px 9px;
}
.notification {
    top: 18px;
    right: 20px;
}
.buttons button {
    font-weight: 550;
}
.buttons .primary {
    background: #235da7;
}
.buttons .positive {
    background: #18764a;
}
.node {
    background: #f5f8fc;
}
.architecture-note {
    padding: 0 20px 16px;
}
.top nav button:focus-visible,
button:focus-visible,
a:focus-visible {
    outline: 2px solid #5a9de3;
    outline-offset: 2px;
}
@media (max-width: 1050px) {
    .actions,
    .lower {
        grid-template-columns: 1fr 1fr;
    }
    .content {
        padding: 20px;
    }
}
@media (max-width: 700px) {
    .top {
        grid-template-columns: 1fr;
        padding: 14px 16px 0;
    }
    .top-right {
        grid-column: 1;
        grid-row: 2;
        margin-top: 12px;
    }
    .top nav {
        grid-row: 3;
    }
    .top nav button {
        padding: 10px 12px;
    }
    .content {
        padding: 16px;
    }
    .metrics {
        grid-template-columns: 1fr 1fr;
    }
    .clusters,
    .clusters.single-section,
    .actions,
    .lower {
        grid-template-columns: 1fr;
    }
    .heading h1 {
        font-size: 25px;
    }
}

.presence-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
    margin: 12px 0;
}
.presence-grid article {
    border: 1px solid #d5e0ed;
    background: #f5f8fc;
    padding: 14px;
    border-radius: 8px;
}
.presence-grid small,
.presence-grid span {
    display: block;
    color: #52657d;
    font-size: 12px;
}
.presence-grid strong {
    display: block;
    font-size: 25px;
    color: #173c69;
}
.verification-pass {
    padding: 12px;
    border: 1px solid #a1d0b8;
    background: #edf9f1;
    color: #18764a;
    border-radius: 6px;
    margin: 12px 0;
}
.presence-panel table td:first-child {
    font-weight: 550;
}
@media (max-width: 700px) {
    .presence-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
}
.visitor-summary {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 14px;
    margin: 16px 0;
}
.visitor-summary article {
    padding: 16px;
    background: #f5f8fc;
    border: 1px solid #d5e0ed;
    border-radius: 8px;
}
.visitor-summary small {
    display: block;
    color: #52657d;
    font-size: 13px;
}
.visitor-summary strong {
    display: block;
    color: #173c69;
    font-size: 28px;
    margin-top: 5px;
}
</style>

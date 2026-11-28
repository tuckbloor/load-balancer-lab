<script setup lang="ts">
import { Head } from '@inertiajs/vue3';
import { computed, onMounted, onUnmounted, ref } from 'vue';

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
    gtid?: string;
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
}

const snapshot = ref<Snapshot | null>(null);
const error = ref('');
const loading = ref(false);
const search = ref('');
const filter = ref('all');

let timer: ReturnType<typeof setInterval> | undefined;

const filteredContainers = computed(() =>
    (snapshot.value?.containers ?? []).filter((container) => {
        const matchesSearch = container.name
            .toLowerCase()
            .includes(search.value.toLowerCase());

        const matchesFilter =
            filter.value === 'all' || container.state === filter.value;

        return matchesSearch && matchesFilter;
    }),
);

const healthy = computed(
    () =>
        snapshot.value !== null &&
        snapshot.value.running_containers ===
            snapshot.value.expected_containers &&
        snapshot.value.mysql_primary_count === 1 &&
        snapshot.value.http_status === 200 &&
        snapshot.value.mysql.every(
            (server) =>
                server.online &&
                ['Source', 'Healthy'].includes(server.replication ?? ''),
        ) &&
        snapshot.value.redis.every((server) => server.online) &&
        snapshot.value.redis.filter((server) => server.role === 'Primary')
            .length === 1,
);

const formatDate = (value: string) =>
    new Intl.DateTimeFormat('en-GB', {
        dateStyle: 'short',
        timeStyle: 'medium',
        hour12: false,
        timeZone: 'Europe/London',
    }).format(new Date(value));

async function refresh() {
    if (loading.value) return;

    loading.value = true;

    try {
        const response = await fetch('/infrastructure/status', {
            credentials: 'same-origin',
            cache: 'no-store',
            headers: {
                Accept: 'application/json',
            },
        });

        if (!response.ok) {
            throw new Error(`Monitoring returned HTTP ${response.status}`);
        }

        const data: Snapshot = await response.json();

        if (Date.now() - new Date(data.updated_at).getTime() > 120000) {
            throw new Error('Monitoring data is stale.');
        }

        snapshot.value = data;
        error.value = '';
    } catch (exception) {
        error.value =
            exception instanceof Error
                ? exception.message
                : 'Monitoring unavailable.';
    } finally {
        loading.value = false;
    }
}

onMounted(() => {
    void refresh();
    timer = setInterval(() => void refresh(), 15000);
});

onUnmounted(() => {
    if (timer) clearInterval(timer);
});
</script>

<template>
    <Head title="Infrastructure Monitoring" />

    <main class="monitor">
        <header class="heading">
            <div>
                <p class="eyebrow">LOAD BALANCER LAB</p>
                <h1>Infrastructure Monitoring</h1>
                <p>Laravel 13 · PHP 8.5 · MySQL 8.4 · Redis · HAProxy</p>
            </div>

            <button :disabled="loading" @click="refresh">
                {{ loading ? 'Refreshing...' : 'Refresh now' }}
            </button>
        </header>

        <div v-if="error" class="alert">
            {{ error }}
        </div>

        <div v-if="snapshot" class="dashboard">
            <div class="summary">
                <div>
                    <span>Infrastructure</span>
                    <strong :class="healthy && !error ? 'green' : 'amber'">
                        {{
                            healthy && !error ? 'Operational' : 'Check required'
                        }}
                    </strong>
                </div>
                <div>
                    <span>Running containers</span>
                    <strong>
                        {{ snapshot.running_containers }} /
                        {{ snapshot.expected_containers }}
                    </strong>
                </div>
                <div>
                    <span>Gateway response</span>
                    <strong>
                        {{ snapshot.response_ms ?? 'Unavailable' }}
                        <small v-if="snapshot.response_ms !== null">ms</small>
                    </strong>
                </div>
                <div>
                    <span>MySQL primary</span>
                    <strong>
                        {{
                            snapshot.mysql.find(
                                (server) => server.role === 'Primary',
                            )?.name ?? 'Unknown'
                        }}
                    </strong>
                </div>
            </div>

            <div class="clusters">
                <section class="panel">
                    <h2>MySQL cluster</h2>

                    <div
                        v-for="server in snapshot.mysql"
                        :key="server.name"
                        class="server"
                    >
                        <div>
                            <b>{{ server.name }}</b>
                            <small>{{ server.replication }}</small>
                        </div>
                        <span :class="server.online ? 'green' : 'amber'">
                            {{ server.role }}
                        </span>
                    </div>
                </section>

                <section class="panel">
                    <h2>Redis cluster</h2>

                    <div
                        v-for="server in snapshot.redis"
                        :key="server.name"
                        class="server"
                    >
                        <b>{{ server.name }}</b>
                        <span :class="server.online ? 'green' : 'amber'">
                            {{ server.role }}
                        </span>
                    </div>
                </section>
            </div>

            <section class="panel">
                <div class="table-heading">
                    <h2>Docker containers</h2>

                    <div class="filters">
                        <input
                            v-model="search"
                            placeholder="Search containers"
                        />

                        <select v-model="filter">
                            <option value="all">All states</option>
                            <option value="running">Running</option>
                            <option value="exited">Stopped</option>
                        </select>
                    </div>
                </div>

                <div class="table-wrap">
                    <table>
                        <thead>
                            <tr>
                                <th>Container</th>
                                <th>State</th>
                                <th>Status</th>
                                <th>CPU</th>
                                <th>Memory</th>
                            </tr>
                        </thead>

                        <tbody>
                            <tr
                                v-for="container in filteredContainers"
                                :key="container.name"
                            >
                                <td>{{ container.name }}</td>
                                <td
                                    :class="
                                        container.state === 'running'
                                            ? 'green'
                                            : 'amber'
                                    "
                                >
                                    {{ container.state }}
                                </td>
                                <td>{{ container.status }}</td>
                                <td>{{ container.cpu ?? '—' }}</td>
                                <td>{{ container.memory ?? '—' }}</td>
                            </tr>
                        </tbody>
                    </table>
                </div>
            </section>

            <footer>
                <span>
                    Latest backup:
                    {{ snapshot.latest_backup ?? 'Unknown' }}
                </span>
                <span>
                    Updated: {{ formatDate(snapshot.updated_at) }}
                    · Automatic refresh every 15 seconds
                </span>
            </footer>
        </div>

        <p v-else-if="!error">Loading infrastructure...</p>
    </main>
</template>

<style scoped>
.monitor {
    min-height: 100vh;
    padding: 28px;
    background: #f1f5f9;
    color: #172033;
    font-family: system-ui, sans-serif;
}

.heading,
.table-heading,
.server,
footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
}

.heading {
    margin-bottom: 24px;
}

.heading h1 {
    margin: 4px 0;
    font-size: 28px;
    font-weight: 700;
}

.heading p,
footer,
small {
    color: #64748b;
    font-size: 13px;
}

.eyebrow {
    font-weight: 700;
    letter-spacing: 1px;
}

button {
    border: 0;
    border-radius: 6px;
    padding: 9px 16px;
    background: #1e293b;
    color: white;
    cursor: pointer;
}

button:disabled {
    opacity: 0.6;
}

.dashboard {
    display: grid;
    gap: 18px;
}

.summary,
.clusters {
    display: grid;
    gap: 16px;
}

.summary {
    grid-template-columns: repeat(4, minmax(0, 1fr));
}

.clusters {
    grid-template-columns: repeat(2, minmax(0, 1fr));
}

.summary > div,
.panel {
    padding: 18px;
    border: 1px solid #dce3eb;
    border-radius: 8px;
    background: white;
}

.summary span {
    display: block;
    color: #64748b;
    font-size: 13px;
}

.summary strong {
    display: block;
    margin-top: 8px;
    font-size: 24px;
}

.green {
    color: #15803d;
    font-weight: 600;
}

.amber {
    color: #b45309;
    font-weight: 600;
}

.panel h2 {
    margin-bottom: 14px;
    font-size: 17px;
    font-weight: 650;
}

.server {
    padding: 10px 0;
    border-bottom: 1px solid #e2e8f0;
}

.server:last-child {
    border-bottom: 0;
}

.server small {
    display: block;
}

.filters {
    display: flex;
    gap: 8px;
}

input,
select {
    border: 1px solid #cbd5e1;
    border-radius: 5px;
    padding: 7px 10px;
    background: white;
    font-size: 13px;
}

.table-wrap {
    overflow-x: auto;
}

table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
    text-align: left;
}

th {
    padding: 10px;
    background: #e2e8f0;
    color: #334155;
    font-weight: 650;
}

td {
    padding: 9px 10px;
    border-bottom: 1px solid #e2e8f0;
    white-space: nowrap;
}

.alert {
    margin-bottom: 16px;
    padding: 12px;
    border: 1px solid #fca5a5;
    border-radius: 6px;
    background: #fef2f2;
    color: #991b1b;
}

@media (max-width: 900px) {
    .summary {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }

    .clusters {
        grid-template-columns: 1fr;
    }

    .table-heading,
    footer {
        align-items: flex-start;
        flex-direction: column;
    }
}
</style>

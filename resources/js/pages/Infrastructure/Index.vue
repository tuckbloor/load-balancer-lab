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
            only: ['status', 'generated'],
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
                    <p class="text-sm text-slate-400">LOAD BALANCER LAB</p>

                    <h1 class="text-3xl font-bold">
                        Infrastructure Monitoring
                    </h1>

                    <p class="mt-2 text-slate-400">
                        Refreshes every 15 seconds
                    </p>
                </div>

                <a href="/dashboard" class="rounded bg-slate-800 px-4 py-2">
                    Dashboard
                </a>
            </header>

            <section
                class="rounded-xl border border-slate-700 bg-slate-900 p-6"
            >
                <h2 class="mb-3 text-xl font-semibold">
                    Live Infrastructure Status
                </h2>

                <p class="mb-4 text-sm text-slate-400">
                    Snapshot: {{ generated }}
                </p>

                <pre
                    class="overflow-auto text-sm leading-6 whitespace-pre-wrap text-emerald-300"
                    >{{ status }}</pre>
            </section>
        </div>
    </main>
</template>

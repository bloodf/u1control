<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import { OuiEmpty, OuiIcon, OuiKeyValue, OuiPanel, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { chart, refresh } from '@orca-plugins/ui-foundation/src/icons';
import { s, run, tracker } from '../app/store';
import { has7 } from '../app/wave7';
import { t, fmt } from '../core/i18n';
import { message } from '../core/tracker';

// Settings > Printer, under Firmware: the bloodf firmware's health telemetry (GET /server/u1_health), read when shown
// and on Refresh. Only where the printer lists u1_health: the stock firmware and paxx12's see nothing of it.
type Obj = Record<string, any>;
const shown = computed(() => has7('u1_health'));
const h = ref<Obj | null>(null);
const failed = ref('');
async function load() {
  const r = await run({ key: 'w7:health', label: t('w7.health.title'), cmd: 'health', quiet: true });
  if (r.ok) { h.value = r.result; failed.value = ''; } else failed.value = r.reason === 'error' ? message(r.error) : t('w7.readFailed');
}
watch(() => [shown.value, s.epoch], () => { h.value = null; if (shown.value) void load(); }, { immediate: true });

const deg = (v: unknown) => (typeof v === 'number' ? `${v.toFixed(1)} °C` : null);
const bytes = (v: unknown) => (typeof v === 'number' ? fmt.bytes(v) : null);
const yes = (v: unknown) => t(v ? 'w7.yes' : 'w7.no');
const emmc = computed(() => {
  const e: Obj = h.value?.emmc ?? {};
  return e.available === false ? [] : [{ label: t('w7.health.preEol'), value: e.pre_eol_label ?? null },
    { label: t('w7.health.lifeA'), value: e.life_time_a_pct ?? null }, { label: t('w7.health.lifeB'), value: e.life_time_b_pct ?? null }];
});
const memory = computed(() => {
  const m: Obj = h.value?.memory ?? {};
  const groups = Object.entries((m.cgroups ?? {}) as Record<string, Obj>);
  const kills = groups.reduce((n, [, g]) => n + (Number(g.oom_kills) || 0), 0);
  const ram = typeof m.ram_total_bytes === 'number' && typeof m.ram_available_bytes === 'number' ? `${bytes(m.ram_total_bytes - m.ram_available_bytes)} / ${bytes(m.ram_total_bytes)}` : null;
  return [{ label: t('w7.health.ram'), value: ram }, { label: t('w7.health.swap'), value: m.swap_total_bytes ? `${bytes(m.swap_used_bytes)} / ${bytes(m.swap_total_bytes)}` : null },
    { label: t('w7.health.oom'), value: String(kills) },
    ...groups.filter(([, g]) => Number(g.oom_kills) > 0).map(([name, g]) => ({ label: `ext/${name}`, value: t('w7.health.kills', { n: g.oom_kills }) }))];
});
const thermal = computed(() => {
  const x: Obj = h.value?.thermal ?? {};
  return [{ label: t('w7.health.cpu'), value: deg(x.cpu_c) }, { label: t('tf.mainboard'), value: deg(x.mainboard_c) }, { label: t('w7.health.cavity'), value: deg(x.cavity_c) },
    ...Object.entries((x.tmc2240 ?? {}) as Obj).map(([k, v]) => ({ label: `TMC2240 ${k}`, value: deg(v) }))];
});
const layer = computed(() => {
  const x: Obj = h.value?.modular_layer ?? {};
  return [{ label: t('w7.health.active'), value: x.active ?? null }, { label: t('w7.health.previous'), value: x.previous ?? null },
    { label: t('w7.health.pending'), value: yes(x.pending_confirmation) }, { label: t('w7.health.rolledBack'), value: yes(x.rolled_back) }];
});
const tools = computed(() => Object.entries(((h.value?.toolchanger ?? {}).tools ?? {}) as Record<string, Obj>).map(([name, x], k) => ({
  label: name === 'extruder' ? 'T1' : name.replace(/^extruder(\d)$/, (_, d) => `T${Number(d) + 1}`) || `T${k + 1}`,
  value: t('w7.health.tool', { n: x.switches ?? 0, avg: typeof x.avg_duration_s === 'number' ? x.avg_duration_s.toFixed(1) : '?', errors: (x.park_errors ?? 0) + (x.fan_errors ?? 0) }) })));
const alerts = computed(() => (h.value?.alerts ?? []) as { code: string; severity: string; message: string }[]);
</script>

<template>
  <OuiPanel v-if="shown" id="w7-health" class="oui-formsection" :icon="chart" flush tabindex="-1" aria-labelledby="w7-health-h" data-test="w7-health">
    <template #title><span id="w7-health-h">{{ t('w7.health.title') }}</span></template>
    <template #actions><Button text size="small" severity="secondary" :aria-label="t('common.refresh')" :loading="tracker.isBusy('w7:health')" @click="load"><template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button></template>
    <OuiEmpty v-if="!h && failed" compact state="error" :title="failed" />
    <OuiEmpty v-else-if="!h" compact state="loading" :title="t('w7.reading')" role="status" />
    <div v-else class="oui-stack u1-pad u1-w7-cols">
      <ul v-if="alerts.length" class="u1-w7-issues" data-test="w7-health-alerts">
        <li v-for="a in alerts" :key="a.code"><OuiStatus :state="a.severity === 'critical' ? 'error' : 'warn'" variant="plain">{{ a.message }}</OuiStatus></li>
      </ul>
      <section v-if="emmc.length"><h3 class="oui-label">{{ t('w7.health.emmc') }}</h3><OuiKeyValue :items="emmc" /></section>
      <section><h3 class="oui-label">{{ t('w7.health.memory') }}</h3><OuiKeyValue :items="memory" /></section>
      <section><h3 class="oui-label">{{ t('w7.health.temps') }}</h3><OuiKeyValue :items="thermal" /></section>
      <section><h3 class="oui-label">{{ t('w7.health.layer') }}</h3><OuiKeyValue :items="layer" /></section>
      <section v-if="tools.length"><h3 class="oui-label">{{ t('w7.health.toolchanger') }}</h3><OuiKeyValue :items="tools" /></section>
    </div>
  </OuiPanel>
</template>

<style>
.u1-w7-cols > section { display: grid; gap: var(--oui-s1); }
</style>

<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputNumber from '@orca-plugins/ui-foundation/src/ui/InputNumber.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import { OuiEmpty, OuiIcon, OuiKeyValue, OuiPanel, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { refresh, ruler } from '@orca-plugins/ui-foundation/src/icons';
import { s, run, tracker, controlsOff, guidedWhy, loadSpools } from '../app/store';
import { has7, paArgs } from '../app/wave7';
import { ask } from '../core/dialog';
import { t } from '../core/i18n';
import { message } from '../core/tracker';

// Settings > Printer, under Firmware: the bloodf firmware's calibration summary (GET /server/calibration/summary):
// Smart Flow per head (reset, mark valid, save the K to the linked spool), Input Shaper with its graphs, Phase
// Stepping, and the Adaptive PA sweep where that tweak is on. Only where the printer lists calibration_api.
type Obj = Record<string, any>;
const shown = computed(() => has7('calibration_api'));
const c = ref<Obj | null>(null);
const failed = ref('');
async function load() {
  const r = await run({ key: 'w7:cal', label: t('w7.cal.title'), cmd: 'calibration_summary', quiet: true });
  if (r.ok) { c.value = r.result; failed.value = ''; } else failed.value = r.reason === 'error' ? message(r.error) : t('w7.readFailed');
}
watch(() => [shown.value, s.epoch], () => { c.value = null; graph.value = null; if (shown.value) void load(); }, { immediate: true });

const lanes = computed(() => [0, 1, 2, 3].map(i => {
  const lane: Obj = c.value?.smart_flow?.lanes?.[`e${i}`] ?? {}, k: Obj = c.value?.smart_flow?.current_k ?? {};
  const kv = k[i === 0 ? 'extruder' : `extruder${i}`] ?? k[`e${i}`] ?? k[String(i)];
  return { i, valid: !!lane.valid, k: typeof kv === 'number' ? kv.toFixed(4) : kv == null ? '' : String(kv) };
}));
const macros = computed(() => (c.value?.macros ?? {}) as { smart_flow?: boolean; apa?: boolean; phase?: boolean });
const smartFlow = (action: 'reset' | 'mark_valid', head: number) => run({ key: `w7:sf:${head}`, label: t(`w7.cal.${action}`), cmd: 'smart_flow', args: { action, head },
  okText: t('w7.cal.done') }).then(r => { if (r.ok) void load(); });
async function saveK(i: number) {
  const args = paArgs(i);
  if (!args) return;
  const r = await run({ key: `pa:${i}`, label: t('heads.savePaLabel', { n: i + 1 }), cmd: 'save_pa', args, okText: t('ok.savePa', { n: i + 1 }) });
  if (r.ok) void loadSpools(true);
}

const shaper = computed<Obj>(() => c.value?.input_shaper ?? {});
const shaperFacts = computed(() => (['x', 'y'] as const).map(a => ({ label: t('w7.cal.axis', { axis: a.toUpperCase() }),
  value: shaper.value[`shaper_type_${a}`] ? `${shaper.value[`shaper_type_${a}`]} · ${Number(shaper.value[`shaper_freq_${a}`] ?? 0).toFixed(1)} Hz` : null })));
const pngs = computed(() => ((shaper.value.artifacts ?? []) as Obj[]).filter(a => a.kind === 'png').slice(0, 8));
const graph = ref<{ name: string; src: string } | null>(null);
async function show(name: string) {
  const r = await run({ key: 'w7:graph', label: t('w7.cal.graph'), cmd: 'calibration_artifact', args: { name }, timeoutMs: 30000 });
  if (r.ok && /^[A-Za-z0-9+/=]+$/.test(r.result?.png ?? '')) graph.value = { name, src: `data:image/png;base64,${r.result.png}` };
}

const phase = computed<Obj>(() => c.value?.phase_stepping ?? {});
const phaseFacts = computed(() => [{ label: t('w7.cal.state'), value: phase.value.state ?? null }, { label: t('w7.cal.valid'), value: t(phase.value.calibration_valid ? 'w7.yes' : 'w7.no') },
  { label: t('w7.cal.unlocked'), value: t(phase.value.unlocked_enabled ? 'w7.yes' : 'w7.no') }]);
const phaseReport = () => run({ key: 'w7:phase', label: t('w7.cal.phaseReport'), cmd: 'calibration_macro', args: { kind: 'phase_result' }, okText: t('w7.cal.done') });

const apaOn = computed(() => !!c.value?.wave7_flows?.adaptive_pa && !!macros.value.apa);
const apaHead = ref(0), apaTemp = ref<number | null>(220);
const heads = computed(() => [0, 1, 2, 3].map(i => ({ value: i, label: `T${i + 1}` })));
async function apa() {
  if (apaTemp.value == null || apaTemp.value < 150 || apaTemp.value > 320) return;
  if (!await ask({ title: t('w7.cal.apa'), text: t('w7.cal.apaText', { n: apaHead.value + 1, temp: apaTemp.value }), yes: t('w7.cal.run'), no: t('common.goBack') })) return;
  await run({ key: 'w7:apa', label: t('w7.cal.apa'), cmd: 'calibration_macro', args: { kind: 'apa', head: apaHead.value, temp: apaTemp.value }, okText: t('w7.cal.done'), timeoutMs: 600000 });
}
</script>

<template>
  <OuiPanel v-if="shown" id="w7-cal" class="oui-formsection" :icon="ruler" flush tabindex="-1" aria-labelledby="w7-cal-h" data-test="w7-cal">
    <template #title><span id="w7-cal-h">{{ t('w7.cal.title') }}</span></template>
    <template #actions><Button text size="small" severity="secondary" :aria-label="t('common.refresh')" :loading="tracker.isBusy('w7:cal')" @click="load"><template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button></template>
    <OuiEmpty v-if="!c && failed" compact state="error" :title="failed" />
    <OuiEmpty v-else-if="!c" compact state="loading" :title="t('w7.reading')" role="status" />
    <div v-else class="oui-stack u1-pad u1-w7-cols">
      <section>
        <h3 class="oui-label">{{ t('w7.cal.smartFlow') }}</h3>
        <div v-for="l in lanes" :key="l.i" class="oui-row u1-w7-lane" :data-lane="l.i">
          <strong>T{{ l.i + 1 }}</strong>
          <OuiStatus :state="l.valid ? 'ok' : 'idle'">{{ t(l.valid ? 'w7.cal.calibrated' : 'w7.cal.notCalibrated') }}</OuiStatus>
          <span v-if="l.k" class="oui-meta oui-num">K {{ l.k }}</span>
          <span class="u1-w7-grow" />
          <template v-if="macros.smart_flow">
            <Button text size="small" severity="secondary" :label="t('w7.cal.reset')" :disabled="!!controlsOff" :loading="tracker.isBusy(`w7:sf:${l.i}`)" @click="smartFlow('reset', l.i)" />
            <Button text size="small" severity="secondary" :label="t('w7.cal.mark_valid')" :disabled="!!controlsOff" @click="smartFlow('mark_valid', l.i)" />
          </template>
          <Button v-if="paArgs(l.i)" text size="small" :label="t('w7.cal.saveK')" :aria-label="t('heads.savePaLabel', { n: l.i + 1 })" :disabled="!!controlsOff" :loading="tracker.isBusy(`pa:${l.i}`)" :data-save-k="l.i" @click="saveK(l.i)" />
        </div>
      </section>
      <section>
        <h3 class="oui-label">{{ t('w7.cal.shaper') }}</h3>
        <OuiKeyValue :items="shaperFacts" />
        <div v-if="pngs.length" class="oui-row u1-w7-wrap">
          <Button v-for="a in pngs" :key="a.name" text size="small" severity="secondary" :label="a.name" :data-graph="a.name" @click="show(a.name)" />
        </div>
        <p v-else class="oui-meta">{{ t(shaper.graphs_enabled ? 'w7.cal.noGraphs' : 'w7.cal.graphsOff') }}</p>
        <figure v-if="graph" class="u1-w7-graph" data-test="w7-graph"><img :src="graph.src" :alt="graph.name" /><figcaption class="oui-meta">{{ graph.name }}</figcaption></figure>
      </section>
      <section>
        <h3 class="oui-label">{{ t('w7.cal.phase') }}</h3>
        <OuiKeyValue :items="phaseFacts" />
        <p v-if="phase.error" class="oui-meta">{{ phase.error }}</p>
        <Button v-if="macros.phase" size="small" severity="secondary" :label="t('w7.cal.phaseReport')" :disabled="!!controlsOff" :loading="tracker.isBusy('w7:phase')" @click="phaseReport" />
      </section>
      <section v-if="apaOn" data-test="w7-apa">
        <h3 class="oui-label">{{ t('w7.cal.apa') }}</h3>
        <div class="oui-row">
          <Select v-model="apaHead" :options="heads" option-label="label" option-value="value" size="small" :aria-label="t('w7.cal.apaHead')" />
          <InputNumber :model-value="apaTemp" :min="150" :max="320" suffix=" °C" :use-grouping="false" size="small" :input-style="{ width: '72px' }" :aria-label="t('w7.cal.apaTemp')" @update:model-value="v => (apaTemp = v)" />
          <Button size="small" severity="secondary" :label="t('w7.cal.run')" :disabled="!!guidedWhy" :loading="tracker.isBusy('w7:apa')" @click="apa" />
        </div>
      </section>
    </div>
  </OuiPanel>
</template>

<style>
.u1-w7-lane { align-items: center; gap: var(--oui-s2); flex-wrap: wrap; }
.u1-w7-grow { flex: 1 1 auto; }
.u1-w7-wrap { flex-wrap: wrap; }
.u1-w7-graph { margin: 0; display: grid; gap: var(--oui-s1); }
.u1-w7-graph img { max-width: 100%; height: auto; border-radius: 6px; background: #fff; }
</style>

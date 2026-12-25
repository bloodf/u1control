<script setup lang="ts">
// Settings > Printing > Experimental: the prime tower features (docs/settings.md#experimental). Everything is off until
// switched on here; SwapLess and the in-part prime are then only offered in print setup, off for each print.
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputNumber from '@orca-plugins/ui-foundation/src/ui/InputNumber.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiBanner, OuiDisclosure, OuiFormRow, OuiFormSection } from '@orca-plugins/ui-foundation/src/components';
import { warning } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { ask } from '../core/dialog';
import { t } from '../core/i18n';
import { message } from '../core/tracker';
import { config, form, valueOf } from '../app/settings';
import { controlsOff, printerName, remoteWhy, run, s, tracker } from '../app/store';
import type { StripTest } from '../app/types';

const on = (k: string) => valueOf(k) === true;
const setDraft = (k: string, v: unknown) => { form.draft = { ...form.draft, [k]: v }; };
// The plugin's own limits (settings.EXTRA_RANGES): the field brings a number outside back to them.
const NUMBERS = {
  experimental_swapless: [{ key: 'swapless_clear_radius_mm', label: 'tw.radius', hint: 'tw.radiusHelp', min: 25, max: 120, step: 1 },
    { key: 'swapless_max_dz_mm', label: 'tw.dz', min: 0.1, max: 2, step: 0.1 }, { key: 'swapless_z_hop_mm', label: 'tw.hop', min: 0.5, max: 3, step: 0.1 }],
  experimental_inpart_prime: [{ key: 'inpart_prime_max_mm', label: 'tw.max', min: 0, max: 3, step: 0.5 }],
} as const;
const batches = [2, 3, 4].map(value => ({ value, label: String(value) }));

// ---------------------------------------------------------------- tower diagnostics: saved on, not just switched
const diagnostics = computed(() => config.value?.settings.towerless_diagnostics === true);
const times = computed(() => s.status?.swap_times);
const reset = () => run({ key: 'swaptimes', label: t('tw.reset'), cmd: 'swap_times_reset', okText: t('tw.resetOk') });

// ---------------------------------------------------------------- strip test
const files = ref<{ value: string; label: string; revision?: string }[]>([]);
const file = ref<string | null>(null);
const mode = ref<'quick' | 'round2' | 'ooze'>('quick');
const modes = computed(() => (['quick', 'round2', 'ooze'] as const).map(value => ({ value, label: t(`tw.mode.${value}`) })));
const test = ref<StripTest | null>(null);
// The template is read from the U1's own web server: not through Snapmaker Cloud.
const stripOff = computed(() => !!controlsOff.value || !!remoteWhy.value);
// Another printer: its files are others, so nothing picked or made for the last one stays.
watch(() => s.epoch, () => { files.value = []; file.value = null; test.value = null; });
async function loadFiles() {
  const epoch = s.epoch;
  try {
    const r = await bridge.command('files', { path: 'gcodes' }, s.info?.generation);
    if (epoch !== s.epoch) return;
    files.value = (r.files as { name: string; revision?: string }[]).filter(f => /\.gcode$/i.test(f.name)).map(f => ({ value: f.name, label: f.name, revision: f.revision }));
    if (!files.value.some(f => f.value === file.value)) file.value = null;
  } catch (e) { if (epoch === s.epoch) tracker.notify('error', message(e)); }
}
async function make() {
  const epoch = s.epoch, picked = files.value.find(f => f.value === file.value);   // the very file that was in the list
  if (!picked || !await ask({ title: t('tw.stripWarn'), text: t('tw.stripWarnText', { printer: printerName.value }), yes: t('tw.stripYes'), no: t('common.goBack'), danger: true })) return;
  if (epoch !== s.epoch) return;
  test.value = null;
  const r = await run({ key: 'striptest', label: t('tw.stripAct'), cmd: 'strip_test', args: { path: `gcodes/${picked.value}`, mode: mode.value, confirmed: true, revision: picked.revision }, timeoutMs: 600000 });
  if (r.ok && epoch === s.epoch) test.value = r.result as StripTest;
}
const treat = (k: string) => t(`tw.treat.${k}` as any);
const row = (x: StripTest['strips'][number]) => (x.measured ? t('tw.stripRow', { tool: `T${x.tool + 1}`, treat: treat(x.treat), idle: x.idle ?? 0 })
  : t('tw.stripSkip', { tool: `T${x.tool + 1}` }));
</script>

<template>
  <OuiFormSection v-if="config" id="experimental" :icon="warning" :title="t('tw.title')" :aria-label="t('tw.title')" :description="t('tw.help')" data-test="experimental">
    <OuiFormRow :label="t('tw.hint')" :hint="t('tw.hintHelp')" for="tw-hint">
      <ToggleSwitch input-id="tw-hint" :model-value="on('tower_savings_hint')" data-test="tw-hint" @update:model-value="setDraft('tower_savings_hint', $event)" />
    </OuiFormRow>
    <OuiFormRow :label="t('tw.swapless')" :hint="t('tw.swaplessHelp')" for="tw-swapless">
      <ToggleSwitch input-id="tw-swapless" :model-value="on('experimental_swapless')" data-test="tw-swapless" @update:model-value="setDraft('experimental_swapless', $event)" />
    </OuiFormRow>
    <template v-if="on('experimental_swapless')">
      <OuiFormRow :label="t('tw.batch')">
        <Select :model-value="valueOf('swapless_batch')" :options="batches" option-label="label" option-value="value" :aria-label="t('tw.batch')" data-test="tw-batch"
                @update:model-value="setDraft('swapless_batch', $event)" />
      </OuiFormRow>
      <OuiFormRow v-for="f in NUMBERS.experimental_swapless" :key="f.key" :label="t(f.label)" :hint="'hint' in f ? t(f.hint) : undefined" :for="f.key">
        <InputNumber :input-id="f.key" :min="f.min" :max="f.max" :step="f.step" :max-fraction-digits="2" :allow-empty="false" show-buttons
                     :model-value="valueOf(f.key) as number" :data-test="f.key" @update:model-value="setDraft(f.key, $event)" />
      </OuiFormRow>
    </template>
    <OuiFormRow :label="t('tw.inpart')" :hint="t('tw.inpartHelp')" for="tw-inpart">
      <ToggleSwitch input-id="tw-inpart" :model-value="on('experimental_inpart_prime')" data-test="tw-inpart" @update:model-value="setDraft('experimental_inpart_prime', $event)" />
    </OuiFormRow>
    <template v-if="on('experimental_inpart_prime')">
      <OuiFormRow v-for="f in NUMBERS.experimental_inpart_prime" :key="f.key" :label="t(f.label)" :for="f.key">
        <InputNumber :input-id="f.key" :min="f.min" :max="f.max" :step="f.step" :max-fraction-digits="2" :allow-empty="false" show-buttons
                     :model-value="valueOf(f.key) as number" :data-test="f.key" @update:model-value="setDraft(f.key, $event)" />
      </OuiFormRow>
    </template>
    <div v-if="on('experimental_swapless') || on('experimental_inpart_prime')" class="u1-pad">
      <OuiBanner show role="note" tone="warn" :title="t('tw.warn')" data-test="tw-warn">{{ t('tw.warnText') }}</OuiBanner>
    </div>
    <OuiFormRow :label="t('tw.diag')" :hint="t('tw.diagHelp')" for="tw-diag">
      <ToggleSwitch input-id="tw-diag" :model-value="on('towerless_diagnostics')" data-test="tw-diag" @update:model-value="setDraft('towerless_diagnostics', $event)" />
    </OuiFormRow>
    <template v-if="diagnostics">
      <OuiFormRow :label="t('tw.stats')" :hint="times ? t('tw.statsNeed', { n: times.needed }) : undefined">
        <div class="oui-stack oui-num" data-test="tw-stats">
          <p v-if="!times?.count && !times?.tower_count" class="oui-muted">{{ t('tw.statsNone') }}</p>
          <template v-else>
            <p v-if="times.count">{{ t('tw.statsLine', { n: times.count, median: times.median, mean: times.mean }) }}</p>
            <p v-if="times.tower_count">{{ t('tw.statsTower', { n: times.tower_count, median: times.tower_median, mean: times.tower_mean }) }}</p>
            <Button size="small" severity="secondary" :label="t('tw.reset')" :loading="tracker.isBusy('swaptimes')" data-test="tw-reset" @click="reset" />
          </template>
        </div>
      </OuiFormRow>
      <OuiFormRow :label="t('tw.strip')" :hint="t('tw.stripHelp')">
        <div class="oui-stack">
          <Select v-model="file" :options="files" option-label="label" option-value="value" :aria-label="t('tw.stripFile')" :placeholder="t('tw.stripPick')"
                  :disabled="stripOff" data-test="strip-file" @show="loadFiles" />
          <Select v-model="mode" :options="modes" option-label="label" option-value="value" :aria-label="t('tw.stripMode')" data-test="strip-mode" />
          <Button size="small" severity="secondary" :label="t('tw.stripMake')" :disabled="stripOff || !file" :loading="tracker.isBusy('striptest')" data-test="strip-make" @click="make" />
          <p v-if="remoteWhy" class="u1-note" data-test="strip-remote">{{ remoteWhy }}</p>
        </div>
      </OuiFormRow>
      <figure v-if="test" class="tw-map u1-pad" data-test="strip-map">
        <p class="oui-strong" role="status" data-test="strip-stored">{{ t('tw.stripOk', { name: test.filename }) }}</p>
        <svg :viewBox="`0 0 ${test.bed} ${test.bed}`" role="img" :aria-label="t('tw.map')">
          <rect class="tw-bed" :width="test.bed" :height="test.bed" rx="4" />
          <g v-for="x in test.strips" :key="x.n" :data-tool="x.tool" :opacity="x.measured ? 1 : .35">
            <title>{{ x.n }}. {{ row(x) }}</title>
            <rect class="tw-strip" :x="x.x" :y="test.bed - x.y - test.height" :width="test.length" :height="test.height" />
            <text :x="x.x - 1" :y="test.bed - x.y" text-anchor="end">{{ x.n }}</text>
          </g>
        </svg>
        <figcaption class="oui-meta">{{ t('tw.map') }}. {{ t('tw.mapHow') }}</figcaption>
        <OuiDisclosure :title="t('tw.strips')" data-test="strip-list"><ol class="tw-strips oui-num"><li v-for="x in test.strips" :key="x.n">{{ row(x) }}</li></ol></OuiDisclosure>
      </figure>
    </template>
  </OuiFormSection>
</template>

<style>
.tw-map { display: grid; gap: var(--oui-s2); margin: 0; }
.tw-map > svg { width: min(100%, 34rem); height: auto; }
.tw-map > svg text { font-size: 4px; fill: var(--oui-muted); }
.tw-bed { fill: var(--oui-inset); stroke: var(--oui-border); }
.tw-strip { fill: var(--oui-text); }
.tw-map [data-tool="1"] .tw-strip { fill: var(--oui-primary-mark); }
.tw-map [data-tool="2"] .tw-strip { fill: var(--oui-warning); }
.tw-map [data-tool="3"] .tw-strip { fill: var(--oui-danger); }
.tw-strips { max-height: 16rem; overflow: auto; margin: 0; padding-inline-start: 2.5em; }
</style>

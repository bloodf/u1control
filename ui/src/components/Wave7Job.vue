<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import Checkbox from '@orca-plugins/ui-foundation/src/ui/Checkbox.vue';
import InputNumber from '@orca-plugins/ui-foundation/src/ui/InputNumber.vue';
import { OuiIcon, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { calendar, layers, play, warning } from '@orca-plugins/ui-foundation/src/icons';
import { s, run, tracker, controlsOff, guidedWhy, printing } from '../app/store';
import { has7, w7 } from '../app/wave7';
import { ask } from '../core/dialog';
import { t, fmt } from '../core/i18n';

// The job block's bloodf Wave 7 parts, each only where the printer lists it: the start it keeps itself (print_schedule),
// a pause at a layer of the running print, and the printer's own check before a quick reprint (print_preflight).
const st = computed(() => s.status);
const sched = computed(() => (has7('print_schedule') ? w7.value?.schedule ?? null : null));
// A start that did not happen (missed while off, the printer busy, a failed start): said until another is armed.
const missed = computed(() => (sched.value && !sched.value.scheduled && ['missed_schedule_window', 'printer_busy', 'failed'].includes(sched.value.state) ? sched.value.error || sched.value.state : ''));
const preheat = computed(() => {
  const x = sched.value;
  if (!x?.preheat_bed_temp) return '';
  return t('w7.sched.preheat', { temp: Math.round(x.preheat_bed_temp), min: Math.round((x.preheat_lead_s ?? 0) / 60) });
});
async function cancelSchedule() {
  if (!await ask({ title: t('w7.sched.cancel'), text: t('w7.sched.cancelText', { file: sched.value?.filename ?? '' }), yes: t('w7.sched.cancel'), no: t('common.goBack'), danger: true })) return;
  await run({ key: 'w7:sched', label: t('w7.sched.cancel'), cmd: 'schedule_cancel', okText: t('w7.sched.cancelled') });
}

// Pause at a layer of the running print (u1_pause_at_layer, the firmware's SET_PAUSE_AT_LAYER).
const pal = computed(() => (has7('pause_at_layer') && printing.value ? w7.value?.pause_at_layer ?? null : null));
const layerDraft = ref<number | null>(null);
const layerOk = computed(() => layerDraft.value != null && Number.isInteger(layerDraft.value) && layerDraft.value > (pal.value?.current_layer ?? 0));
async function setPause(enable: boolean) {
  const r = await run({ key: 'w7:pal', label: t('w7.pal.label'), cmd: 'pause_at_layer', args: enable ? { enable, layer: layerDraft.value } : { enable },
    okText: enable ? t('w7.pal.set', { n: layerDraft.value ?? '' }) : t('w7.pal.off') });
  if (r.ok) layerDraft.value = null;
}

// The printer's own check of the last file against what is loaded, and its quick reprint (bed check first, if asked).
const ended = computed(() => !!st.value?.filename && ['complete', 'cancelled', 'error'].includes(st.value?.state ?? '')
  && !(st.value?.halted ?? (st.value?.state === 'shutdown')));
const canReprint = computed(() => ended.value && has7('quick_reprint'));
const pre = ref<{ ok: boolean; mismatches: { message: string }[]; warnings: { message: string }[]; clean_bed: boolean } | null>(null);
const bedFirst = ref(false);
watch(() => [ended.value && has7('print_preflight') ? st.value?.filename : '', s.epoch] as const, async ([name]) => {
  pre.value = null;
  if (!name) return;
  const r = await run({ key: 'w7:pre', label: t('w7.pre.title'), cmd: 'preflight', args: { filename: name }, quiet: true });
  if (r.ok && st.value?.filename === name) pre.value = r.result;
}, { immediate: true });
const issues = computed(() => [...(pre.value?.mismatches ?? []), ...(pre.value?.warnings ?? [])].map(m => m.message).filter(Boolean));
async function reprint(force = false) {
  if (guidedWhy.value) return;
  const args = { filename: st.value?.filename, force, run_bed_check: bedFirst.value && has7('ai_detection') };
  const r = await run({ key: 'w7:reprint', label: t('w7.re.label'), cmd: 'quick_reprint', args, timeoutMs: 60000 });
  if (!r.ok) return;
  if (r.result?.started) { tracker.notify('success', t('w7.re.started')); return; }
  if (r.result?.reason === 'mismatch' && !force
      && await ask({ title: t('w7.re.label'), text: t('w7.re.mismatch', { why: r.result.message ?? '' }), yes: t('w7.re.anyway'), no: t('common.goBack'), danger: true })) return reprint(true);
  if (r.result?.reason === 'busy') tracker.notify('error', r.result.message ?? t('reason.busy'));
}
</script>

<template>
  <div v-if="sched?.scheduled || missed || pal || canReprint" class="u1-w7-job" data-test="w7-job">
    <div v-if="sched?.scheduled" class="u1-w7-strip" role="status" data-test="w7-schedule">
      <OuiIcon :icon="calendar" :size="14" />
      <span class="u1-w7-main"><strong class="oui-truncate" :title="sched.filename">{{ sched.filename }}</strong>
        <span class="oui-meta">{{ t('w7.sched.at', { time: sched.start_at ? fmt.when(sched.start_at, s.now / 1000) : '?' }) }}<template v-if="preheat"> · {{ preheat }}</template>
          <template v-if="sched.state === 'preheating'"> · {{ t('w7.sched.preheating') }}</template></span></span>
      <Button size="small" severity="danger" outlined :label="t('common.cancel')" :aria-label="t('w7.sched.cancel')" :disabled="!!controlsOff" :loading="tracker.isBusy('w7:sched')" data-test="w7-sched-cancel" @click="cancelSchedule" />
    </div>
    <p v-else-if="missed" class="u1-w7-strip oui-meta" data-test="w7-sched-missed"><OuiIcon :icon="warning" :size="14" />{{ t('w7.sched.missed', { why: missed }) }}</p>
    <div v-if="pal" class="u1-w7-strip" data-test="w7-pal">
      <OuiIcon :icon="layers" :size="14" />
      <template v-if="pal.enabled">
        <OuiStatus state="pending" class="u1-w7-main">{{ t('w7.pal.at', { n: pal.target_layer ?? '?' }) }}</OuiStatus>
        <Button size="small" severity="secondary" :label="t('common.cancel')" :aria-label="t('w7.pal.cancel')" :disabled="!!controlsOff" :loading="tracker.isBusy('w7:pal')" data-test="w7-pal-off" @click="setPause(false)" />
      </template>
      <template v-else>
        <label for="w7-pal" class="u1-w7-main oui-meta">{{ t('w7.pal.label') }}</label>
        <InputNumber input-id="w7-pal" :model-value="layerDraft" :min="1" :use-grouping="false" size="small" :input-style="{ width: '72px' }" :placeholder="String((pal.current_layer ?? 0) + 1)"
                     :disabled="!!controlsOff" @update:model-value="v => (layerDraft = v)" />
        <Button size="small" severity="secondary" :label="t('common.apply')" :aria-label="t('w7.pal.label')" :disabled="!!controlsOff || !layerOk" :loading="tracker.isBusy('w7:pal')" data-test="w7-pal-set" @click="setPause(true)" />
      </template>
    </div>
    <div v-if="canReprint" class="u1-w7-reprint" data-test="w7-reprint">
      <ul v-if="issues.length" class="u1-w7-issues" data-test="w7-preflight" :aria-label="t('w7.pre.title')">
        <li v-for="m in issues" :key="m"><OuiStatus :state="pre?.ok ? 'warn' : 'error'" variant="plain">{{ m }}</OuiStatus></li>
      </ul>
      <div class="oui-row">
        <label v-if="has7('ai_detection') && pre?.clean_bed !== false" class="oui-row oui-meta"><Checkbox v-model="bedFirst" binary input-id="w7-bed" data-test="w7-bed-first" />{{ t('w7.re.bedFirst') }}</label>
        <Button size="small" severity="secondary" :label="t('w7.re.label')" :disabled="!!guidedWhy" :loading="tracker.isBusy('w7:reprint')" data-test="w7-quick-reprint" @click="reprint()">
          <template #icon><OuiIcon :icon="play" :size="14" /></template></Button>
      </div>
    </div>
  </div>
</template>

<style>
.u1-w7-job { display: grid; gap: var(--oui-s2); margin-top: var(--oui-s3); }
.u1-w7-strip { display: flex; align-items: center; gap: var(--oui-s2); padding: var(--oui-s2) var(--oui-s3); border: 1px solid var(--oui-border); border-radius: var(--oui-radius-sm, 6px); margin: 0; }
.u1-w7-main { flex: 1 1 auto; min-width: 0; display: grid; }
.u1-w7-reprint { display: grid; gap: var(--oui-s2); justify-items: end; }
.u1-w7-issues { list-style: none; margin: 0; padding: 0; display: grid; gap: 2px; justify-self: stretch; }
</style>

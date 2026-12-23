<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiEmpty, OuiFormRow, OuiIcon, OuiPanel, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { eye, refresh } from '@orca-plugins/ui-foundation/src/icons';
import { s, run, tracker, controlsOff, printing } from '../app/store';
import { has7 } from '../app/wave7';
import { useSnapBack } from '../core/snapback';
import { t } from '../core/i18n';
import { message } from '../core/tracker';

// Settings > Printer, under Firmware: the camera's defect checks through the bloodf firmware (/server/ai_detection/*),
// which work whatever runs on the touchscreen (HelixScreen too): on or off, how sensitive, and a check on demand.
// Only where the printer lists ai_detection.
interface Ai { lmd_running: boolean; available: boolean; screen_gui: string; main_enable: boolean | null; sensitivity: string;
  noodle: { enable: boolean | null }; clean_bed: { enable: boolean | null }; wraphead: { enable: boolean | null } }
const shown = computed(() => has7('ai_detection'));
const ai = ref<Ai | null>(null);
const failed = ref('');
async function load() {
  const r = await run({ key: 'w7:ai', label: t('w7.ai.title'), cmd: 'ai_status', quiet: true });
  if (r.ok) { ai.value = r.result; failed.value = ''; } else failed.value = r.reason === 'error' ? message(r.error) : t('w7.readFailed');
}
watch(() => [shown.value, s.epoch], () => { ai.value = null; if (shown.value) void load(); }, { immediate: true });

const toggles = computed(() => (ai.value ? [
  { key: 'main_enable', label: t('w7.ai.main'), on: !!ai.value.main_enable },
  { key: 'noodle_enable', label: t('w7.ai.noodle'), on: !!ai.value.noodle?.enable },
  { key: 'clean_bed_enable', label: t('w7.ai.bed'), on: !!ai.value.clean_bed?.enable },
  { key: 'wraphead_enable', label: t('w7.ai.wrap'), on: !!ai.value.wraphead?.enable }] : []));
const snap = useSnapBack();
async function set(cfg: Record<string, unknown>) {
  const r = await run({ key: 'w7:aicfg', label: t('w7.ai.title'), cmd: 'ai_config', args: { cfg }, okText: t('w7.ai.saved') });
  if (r.ok) ai.value = r.result; else snap.snap();
}
const levels = computed(() => ['low', 'high'].map(v => ({ value: v, label: t(`w7.ai.${v}` as any) })));
const trigger = (kind: 'noodle' | 'bed') => run({ key: `w7:ait:${kind}`, label: t(`w7.ai.check.${kind}` as any), cmd: 'ai_trigger', args: { kind }, okText: t('w7.ai.checking'), timeoutMs: 60000 });
</script>

<template>
  <OuiPanel v-if="shown" id="w7-ai" class="oui-formsection" :icon="eye" flush tabindex="-1" aria-labelledby="w7-ai-h" data-test="w7-ai">
    <template #title><span id="w7-ai-h">{{ t('w7.ai.title') }}</span></template>
    <template #meta><OuiStatus v-if="ai" :state="ai.lmd_running ? 'ok' : 'warn'" data-test="w7-ai-lmd">{{ t(ai.lmd_running ? 'w7.ai.running' : 'w7.ai.stopped') }}</OuiStatus></template>
    <template #actions><Button text size="small" severity="secondary" :aria-label="t('common.refresh')" :loading="tracker.isBusy('w7:ai')" @click="load"><template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button></template>
    <OuiEmpty v-if="!ai && failed" compact state="error" :title="failed" />
    <OuiEmpty v-else-if="!ai" compact state="loading" :title="t('w7.reading')" role="status" />
    <template v-else>
      <div class="oui-formsection-rows">
        <OuiFormRow v-for="x in toggles" :key="x.key" :label="x.label">
          <ToggleSwitch :key="snap.key.value" :model-value="x.on" :aria-label="x.label" :disabled="!!controlsOff || tracker.isBusy('w7:aicfg')" :data-ai-toggle="x.key" @update:model-value="v => set({ [x.key]: v })" />
        </OuiFormRow>
        <OuiFormRow :label="t('w7.ai.sensitivity')">
          <Select :key="snap.key.value" :model-value="ai.sensitivity || null" :options="levels" option-label="label" option-value="value" :aria-label="t('w7.ai.sensitivity')" :disabled="!!controlsOff"
                  @update:model-value="v => set({ sensitivity: v })" />
        </OuiFormRow>
      </div>
      <div class="oui-row u1-pad">
        <Button size="small" severity="secondary" :label="t('w7.ai.check.bed')" :disabled="!!controlsOff || printing" :loading="tracker.isBusy('w7:ait:bed')" data-test="w7-ai-bed" @click="trigger('bed')" />
        <Button size="small" severity="secondary" :label="t('w7.ai.check.noodle')" :disabled="!!controlsOff" :loading="tracker.isBusy('w7:ait:noodle')" data-test="w7-ai-noodle" @click="trigger('noodle')" />
      </div>
    </template>
  </OuiPanel>
</template>

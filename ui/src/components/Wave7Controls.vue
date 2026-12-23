<script setup lang="ts">
import { computed, reactive, ref } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import Dialog from '@orca-plugins/ui-foundation/src/ui/Dialog.vue';
import InputNumber from '@orca-plugins/ui-foundation/src/ui/InputNumber.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiControlRow, OuiIcon } from '@orca-plugins/ui-foundation/src/components';
import { flame, settings as gear, timer } from '@orca-plugins/ui-foundation/src/icons';
import { run, tracker, controlsOff, guidedWhy } from '../app/store';
import { has7, w7 } from '../app/wave7';
import { useSnapBack } from '../core/snapback';
import { t, fmt } from '../core/i18n';

// Controls' bloodf Wave 7 rows, each only where the printer lists it: night mode (quiet speeds, a dimmed screen, on a
// schedule) and a chamber heat soak before a print.
const night = computed(() => (has7('night_mode_schedule') ? w7.value?.night_mode ?? null : null));
const nightText = computed(() => {
  const n = night.value;
  if (!n) return '';
  const when = n.schedule_enabled ? t('w7.night.window', { from: n.start_time, to: n.end_time }) : t('w7.night.manual');
  return `${t(n.active ? 'mode.on' : 'mode.off')} · ${when}`;
});
const nightSwitch = useSnapBack();
async function toggleNight(on: boolean) {
  if (!(await run({ key: 'w7:night', label: t('w7.night.label'), cmd: 'night_mode_toggle', args: { enable: on } })).ok) nightSwitch.snap();
}
const editing = ref(false);
const form = reactive({ schedule_enabled: false, start_time: '22:00', end_time: '07:00', dim_backlight: true, backlight_pct: 15 as number | null });
const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;
const formOk = computed(() => HHMM.test(form.start_time) && HHMM.test(form.end_time) && form.backlight_pct != null && form.backlight_pct >= 0 && form.backlight_pct <= 100);
function openNight() {
  const n = night.value;
  if (n) Object.assign(form, { schedule_enabled: n.schedule_enabled, start_time: n.start_time || '22:00', end_time: n.end_time || '07:00', dim_backlight: n.dim_backlight, backlight_pct: n.backlight_pct ?? 15 });
  editing.value = true;
}
async function saveNight() {
  if (!formOk.value) return;
  const cfg = { ...form, ...(night.value?.backlight_available ? {} : { dim_backlight: undefined, backlight_pct: undefined }) };
  const r = await run({ key: 'w7:nightcfg', label: t('w7.night.settings'), cmd: 'night_mode_config', args: { cfg: JSON.parse(JSON.stringify(cfg)) }, okText: t('w7.night.saved') });
  if (r.ok) editing.value = false;
}

// Chamber heat soak (u1_chamber_soak): heats to a target, holds it, then says it is done; cancel at any time.
const soak = computed(() => (has7('chamber_soak') ? w7.value?.chamber_soak ?? null : null));
const soakTarget = ref<number | null>(45), soakHold = ref<number | null>(10);
const soakOk = computed(() => soakTarget.value != null && soakTarget.value >= 25 && soakTarget.value <= 65 && soakHold.value != null && soakHold.value >= 0 && soakHold.value <= 120);
const soakText = computed(() => {
  const x = soak.value;
  if (!x?.active) return x?.stage && x.stage !== 'idle' ? t(`w7.soak.stage.${x.stage}` as any) : '';
  const temps = `${Math.round(x.current_temp ?? 0)} / ${Math.round(x.target_temp ?? 0)} °C`;
  return x.stage === 'holding' ? `${temps} · ${t('w7.soak.left', { time: fmt.duration(x.hold_remaining_s ?? 0) })}` : `${temps} · ${t('w7.soak.stage.heating')}`;
});
const startSoak = () => soakOk.value && run({ key: 'w7:soak', label: t('w7.soak.label'), cmd: 'chamber_soak',
  args: { target: soakTarget.value, hold: (soakHold.value ?? 0) * 60 }, okText: t('w7.soak.started') });
const cancelSoak = () => run({ key: 'w7:soak', label: t('w7.soak.label'), cmd: 'chamber_soak_cancel', okText: t('w7.soak.cancelled') });
</script>

<template>
  <div v-if="night || soak" class="oui-controls-group" data-test="w7-controls">
    <p class="oui-label">{{ t('w7.controls') }}</p>
    <OuiControlRow v-if="night" :label="t('w7.night.label')" :icon="timer" tone="violet" for="w7-night" :value="nightText" data-test="w7-night">
      <ToggleSwitch :key="nightSwitch.key.value" input-id="w7-night" :model-value="night.active" :disabled="!!controlsOff || tracker.isBusy('w7:night')" @update:model-value="toggleNight" />
      <Button text size="small" severity="secondary" :aria-label="t('w7.night.settings')" :disabled="!!controlsOff" data-test="w7-night-edit" @click="openNight">
        <template #icon><OuiIcon :icon="gear" :size="14" /></template></Button>
    </OuiControlRow>
    <OuiControlRow v-if="soak" :label="t('w7.soak.label')" :icon="flame" tone="orange" :value="soakText" data-test="w7-soak">
      <Button v-if="soak.active" size="small" severity="secondary" :label="t('common.cancel')" :aria-label="t('w7.soak.cancel')" :loading="tracker.isBusy('w7:soak')" :disabled="!!controlsOff" data-test="w7-soak-cancel" @click="cancelSoak" />
      <template v-else>
        <InputNumber input-id="w7-soak-t" :model-value="soakTarget" :min="25" :max="65" suffix=" °C" :use-grouping="false" size="small" :input-style="{ width: '64px' }" :aria-label="t('w7.soak.target')"
                     :disabled="!!guidedWhy" @update:model-value="v => (soakTarget = v)" />
        <InputNumber input-id="w7-soak-h" :model-value="soakHold" :min="0" :max="120" :suffix="` ${t('w7.soak.min')}`" :use-grouping="false" size="small" :input-style="{ width: '64px' }" :aria-label="t('w7.soak.hold')"
                     :disabled="!!guidedWhy" @update:model-value="v => (soakHold = v)" />
        <Button size="small" severity="secondary" :label="t('w7.soak.start')" :disabled="!!guidedWhy || !soakOk" :loading="tracker.isBusy('w7:soak')" data-test="w7-soak-start" @click="startSoak" />
      </template>
    </OuiControlRow>
    <Dialog :visible="editing" modal :header="t('w7.night.settings')" :style="{ width: 'min(400px, calc(100vw - 32px))' }" :close-button-props="{ 'aria-label': t('common.close') }" @update:visible="v => (editing = v)">
      <form class="oui-stack" data-test="w7-night-form" @submit.prevent="saveNight">
        <label class="oui-row"><ToggleSwitch v-model="form.schedule_enabled" input-id="w7-n-sched" />{{ t('w7.night.schedule') }}</label>
        <div class="oui-row">
          <span class="oui-field"><label for="w7-n-from">{{ t('w7.night.from') }}</label><InputText id="w7-n-from" v-model="form.start_time" type="time" :invalid="!HHMM.test(form.start_time)" /></span>
          <span class="oui-field"><label for="w7-n-to">{{ t('w7.night.to') }}</label><InputText id="w7-n-to" v-model="form.end_time" type="time" :invalid="!HHMM.test(form.end_time)" /></span>
        </div>
        <template v-if="night?.backlight_available">
          <label class="oui-row"><ToggleSwitch v-model="form.dim_backlight" input-id="w7-n-dim" />{{ t('w7.night.dim') }}</label>
          <span class="oui-field"><label for="w7-n-pct">{{ t('w7.night.pct') }}</label>
            <InputNumber input-id="w7-n-pct" :model-value="form.backlight_pct" :min="0" :max="100" suffix=" %" :use-grouping="false" :disabled="!form.dim_backlight" @update:model-value="v => (form.backlight_pct = v)" /></span>
        </template>
        <p v-if="night?.error" class="oui-meta">{{ night.error }}</p>
      </form>
      <template #footer>
        <Button severity="secondary" :label="t('common.goBack')" @click="editing = false" />
        <Button :label="t('common.save')" :disabled="!formOk" :loading="tracker.isBusy('w7:nightcfg')" data-test="w7-night-save" @click="saveNight" />
      </template>
    </Dialog>
  </div>
</template>

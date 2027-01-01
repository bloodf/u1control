<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputNumber from '@orca-plugins/ui-foundation/src/ui/InputNumber.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiControlRow, OuiEmpty, OuiPanel } from '@orca-plugins/ui-foundation/src/components';
import { light, power, speed as speedIcon, thermometer, wind } from '@orca-plugins/ui-foundation/src/icons';
import HeaterControl from './HeaterControl.vue';
import Wave7Controls from './Wave7Controls.vue';
import { s, run, tracker, controlsOff, stale, printerName } from '../app/store';
import { ask, askOr, cancelDialog } from '../core/dialog';
import { standbyEligible, standbyResult } from '../core/standby';
import { useSnapBack } from '../core/snapback';
import { locale, t } from '../core/i18n';
import { acceptDot } from '../core/decimal-input';
import { coverMode, parseSpeed } from '../core/logic';

// The Dashboard's one Controls module, a group per task: Temperature (the bed heater; the four nozzle heaters are in
// their toolhead cards) and Machine (print speed, the top cover's mode, the chamber light; the fans are all in
// Temperatures & fans). Each row says what it reads now; a refused value says so in that place. The speed field has no
// min or max of its own: what was typed stays as typed and is refused, never turned into the limit.
const dot = computed(() => acceptDot(locale.value));
const st = computed(() => s.status);
const why = computed(() => (controlsOff.value ? 'heads-why' : undefined));
const asNumber = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const speedDraft = ref<number | null>(null);
const speedNow = computed(() => Math.round((st.value?.speed_factor ?? 1) * 100));
const speedValue = computed(() => parseSpeed(speedDraft.value));
async function setSpeed() {
  const v = speedValue.value;
  if (v == null || controlsOff.value) return;
  const r = await run({ key: 'speed', label: t('act.speed'), cmd: 'speed', args: { percent: v }, okText: t('ok.speed', { value: v }) });
  if (r.ok) speedDraft.value = null;
}
// The top cover: what it is doing now is the row's value and the choice shown. The printer reports "cooling" without
// saying strong or weak, so that one is known only when this page set it.
const cover = computed(() => coverMode(st.value?.purifier?.mode));
const applied = ref<string | null>(null);
const purNow = computed(() => (cover.value === 'cooling' ? (applied.value === 'strong' || applied.value === 'weak' ? applied.value : null) : cover.value || null));
const purPick = ref<string | null>(null);
const purChoice = computed(() => purPick.value ?? purNow.value);
const purText = computed(() => (cover.value ? t(`purifier.${purNow.value ?? cover.value}` as any) : undefined));
// Another printer (or a reconnect): drafts go; the cover mode this page set is kept only for the same printer (U1-060).
watch(() => s.epoch, () => { speedDraft.value = null; purPick.value = null; });
watch(() => s.info?.address, (a, was) => { if (a && was && a !== was) applied.value = null; });
const purOptions = computed(() => ['strong', 'weak', 'keep-warm', 'idle'].map(v => ({ value: v, label: t(`purifier.${v}` as any) })));
async function setPurifier() {
  const mode = purChoice.value;
  if (!mode || mode === purNow.value || controlsOff.value) return;
  const r = await run({ key: 'purifier', label: t('act.purifier'), cmd: 'purifier', args: { mode }, okText: t('ok.purifier') });
  if (r.ok) { applied.value = mode; purPick.value = null; }
}
const lightSwitch = useSnapBack();
async function setLight(on: boolean) {
  if (!(await run({ key: 'light', label: t('act.light'), cmd: 'light', args: { on } })).ok) lightSwitch.snap();
}
const standbyDialog = ref(false);
const standbyInvalid = ref(false);
const standbyWorking = ref(false);
const standbyHead = ref<number | null>(null);
const standbyOutcome = ref<'cooling' | 'ready' | 'unknownTemp' | 'unknownOutcome' | 'failed' | 'awaiting' | ''>('');
const standbyFailures = ref<string[]>([]);
const standbyCanRun = computed(() => standbyEligible(st.value, !!controlsOff.value || stale.value) && !standbyDialog.value &&
  !standbyWorking.value && standbyOutcome.value !== 'awaiting' && !tracker.isBusy('standby'));
const safetySnapshot = computed(() => JSON.stringify([s.epoch, s.info?.address, printerName.value, controlsOff.value, stale.value,
  st.value?.state, st.value?.busy, st.value?.halted, st.value?.power_loss, st.value?.standby?.token, st.value?.standby?.head, st.value?.standby?.allowed, st.value?.standby?.corner, st.value?.standby?.corner_home]));
// Shown or still queued behind the first question's leave transition (#304): either is cancelled, nothing else.
watch(safetySnapshot, () => { if (standbyDialog.value) { standbyInvalid.value = true; cancelDialog(['standby-confirm', 'standby-home']); } }, { flush: 'sync' });
watch([() => s.epoch, () => s.info?.address, controlsOff, stale], () => { standbyOutcome.value = ''; }, { flush: 'sync' });
// Only a fresh printer report after the reply can confirm cooling or ready. A later idle state cannot revive an old result.
watch(st, status => {
  if (!['awaiting', 'cooling', 'ready', 'unknownTemp'].includes(standbyOutcome.value)) {
    if (status?.busy) standbyOutcome.value = '';
    return;
  }
  const report = status?.standby;
  if (!standbyEligible(status, !!controlsOff.value || stale.value) || report?.outputs_off !== true || report.head !== null ||
      status?.light !== false || status.bed?.target !== 0 || status.extruders?.length !== 4 || status.extruders.some(h => h.target !== 0) ||
      (standbyOutcome.value === 'ready' && report.cool !== true)) {
    standbyOutcome.value = '';
    return;
  }
  standbyOutcome.value = report.cool === true ? 'ready' : report.cool === false ? 'cooling' : 'unknownTemp';
}, { flush: 'sync' });
const standbyText = computed(() => {
  if (standbyWorking.value) return t(standbyHead.value == null ? 'standby.preparing' : 'standby.parking');
  if (standbyOutcome.value === 'failed') return t('standby.failed', { steps: standbyFailures.value.join(', ') });
  if (standbyOutcome.value === 'awaiting') return t('req.checking');
  if (standbyOutcome.value) return t(`standby.${standbyOutcome.value}`);
  const reason = st.value?.standby?.reason;
  return reason ? t('standby.unavailable', { reason: t(`standby.reason.${reason}`) }) : '';
});
async function startStandby() {
  if (!standbyCanRun.value || !st.value?.standby) return;
  const captured = { ...st.value.standby };
  const snapshot = safetySnapshot.value;
  const epoch = s.epoch;
  const address = s.info?.address;
  standbyOutcome.value = '';
  standbyInvalid.value = false;
  standbyDialog.value = true;
  const text = `${t('standby.confirm', { printer: printerName.value })} ${t(captured.head === null ? 'standby.parked' : 'standby.motion', { head: captured.head === null ? '' : captured.head + 1 })} ${t('standby.effects')}`;
  // The corner move (#311) is its own explicit answer, offered only while Settings allow it; closing cancels both.
  const answer = captured.corner === true
    ? await askOr({ testId: 'standby-confirm', title: t('standby.label'), text: `${text} ${t('standby.corner')}`,
      yes: t('standby.submit'), extra: t('standby.submitCorner'), no: t('common.cancel') })
    : await ask({ testId: 'standby-confirm', title: t('standby.label'), text, yes: t('standby.submit'), no: t('common.cancel') });
  const corner = answer === 'extra';
  // X or Y unhomed (#304): the move homes them only after this second, explicit answer; Cancel sends nothing.
  const homing = corner && captured.corner_home === true;
  const home = homing && !standbyInvalid.value && safetySnapshot.value === snapshot &&
    await ask({ testId: 'standby-home', title: t('standby.homeTitle'), text: t('standby.home'), yes: t('standby.submitHome'), no: t('common.cancel') });
  const invalid = standbyInvalid.value || safetySnapshot.value !== snapshot;
  standbyDialog.value = false;
  if (!answer || invalid || !standbyCanRun.value || (homing && !home)) return;
  standbyHead.value = captured.head;
  standbyWorking.value = true;
  const r = await run({ key: 'standby', label: t('standby.label'), cmd: 'standby',
    args: { token: captured.token, head: captured.head, confirmed: true, ...(corner ? { corner: true } : {}), ...(home ? { home: true } : {}) }, keepUnknownOnLate: true, timeoutMs: 120_000 });
  standbyWorking.value = false;
  if (s.epoch !== epoch || s.info?.address !== address || controlsOff.value || stale.value) return;
  if (!r.ok) { standbyOutcome.value = 'unknownOutcome'; return; }
  const result = standbyResult(r.result);
  if (!result.success) {
    standbyFailures.value = result.failed.map(step => t(`standby.step.${step}`));
    standbyOutcome.value = 'failed';
    return;
  }
  if (corner && result.corner === 'skipped') tracker.notify('info', t('standby.cornerSkipped'));
  if (st.value?.busy || !['standby', 'ready', 'complete', 'cancelled'].includes(st.value?.state ?? '')) return;
  standbyOutcome.value = 'awaiting';
}
</script>

<template>
  <OuiPanel :icon="thermometer" tone="orange" aria-labelledby="bed-h" data-test="controls">
    <template #title><span id="bed-h">{{ t('controls.title') }}</span></template>
    <div v-if="st" class="oui-controls">
      <div class="oui-controls-group">
        <p class="oui-label">{{ t('controls.temperature') }}</p>
        <HeaterControl id="bed" />
      </div>
      <div class="oui-controls-group">
        <p class="oui-label">{{ t('controls.machine') }}</p>
        <OuiControlRow :label="t('speed.label')" :icon="speedIcon" tone="cobalt" for="speed">
          <template #value><span id="speed-why" role="status" class="u1-row-note" :class="{ 'u1-refused': speedDraft != null && speedValue == null }">{{ speedDraft != null && speedValue == null ? t('speed.invalid') : `${speedNow} %` }}</span></template>
          <InputNumber v-bind="dot" :locale="locale" :max-fraction-digits="1" :model-value="speedDraft" input-id="speed" :step="5" suffix=" %" placeholder="10–300" :use-grouping="false" size="small"
                       :input-style="{ width: '72px' }" :invalid="speedDraft != null && speedValue == null" :disabled="!!controlsOff"
                       :pt="{ pcInputText: { root: { 'aria-describedby': why ?? 'speed-why' } } }"
                       @input="e => (speedDraft = asNumber(e.value))" @update:model-value="v => (speedDraft = v)" @keydown.enter="setSpeed" />
          <Button severity="secondary" size="small" :label="t('temps.set')" :aria-label="t('speed.set')" :disabled="!!controlsOff || speedValue == null" :aria-describedby="why"
                  :loading="tracker.isBusy('speed')" data-focus-key="speed" @click="setSpeed" />
        </OuiControlRow>
        <!-- A cover that is not fitted has nothing to set: the row says so, without a control that cannot work. -->
        <OuiControlRow v-if="st.purifier?.fitted === false" :label="t('purifier.label')" :icon="wind" tone="sky" :value="t('purifier.notFitted')" data-test="cover-row" />
        <OuiControlRow v-else :label="t('purifier.label')" :icon="wind" tone="sky" :value="purText" data-test="cover-row">
          <Select :model-value="purChoice" :options="purOptions" option-label="label" option-value="value" :placeholder="t('purifier.choose')" size="small"
                  :aria-label="t('purifier.label')" :disabled="!!controlsOff" :pt="{ label: { 'aria-describedby': why } }" data-test="cover-mode" @update:model-value="v => (purPick = v)" />
          <Button severity="secondary" size="small" :label="t('common.apply')" :disabled="!!controlsOff || !purChoice || purChoice === purNow" :aria-describedby="why" :loading="tracker.isBusy('purifier')"
                  data-focus-key="purifier" @click="setPurifier" />
        </OuiControlRow>
        <OuiControlRow :label="t('standby.label')" :icon="power" tone="cobalt">
          <template #value><span data-test="standby-status" role="status" class="u1-row-note">{{ standbyText }}</span></template>
          <Button severity="secondary" size="small" :label="t('standby.label')" :disabled="!standbyCanRun" :loading="standbyWorking" data-test="standby" data-focus-key="standby" @click="startStandby" />
        </OuiControlRow>
        <OuiControlRow :label="t('light.label')" :icon="light" tone="lime" for="light" :value="st.light == null ? t('common.unknown') : t(st.light ? 'mode.on' : 'mode.off')">
          <ToggleSwitch :key="lightSwitch.key.value" input-id="light" :model-value="!!st.light" :disabled="!!controlsOff || tracker.isBusy('light')" :aria-describedby="why" @update:model-value="setLight" />
        </OuiControlRow>
      </div>
      <Wave7Controls />
    </div>
    <OuiEmpty v-else-if="s.phase === 'unreachable'" compact state="offline" :title="t('status.noStatus')" />
    <div v-else class="oui-stack u1-skel" aria-busy="true"><span class="oui-skeleton" /><span class="oui-skeleton" /><span class="oui-skeleton" /></div>
  </OuiPanel>
</template>
<style>
/* Dense rows on the dashboard. */
[data-test="controls"] .oui-control-row { min-height: 36px; }
/* A narrow widget (4 of 12 columns in a 900 px window) sets a row's field on the line under its name. */
@container oui-widget (max-width: 340px) { [data-test="controls"] .oui-control-row { grid-template-columns: minmax(0, 1fr) auto; }
  [data-test="controls"] .oui-control-row-control { grid-column: 1 / -1; justify-content: flex-start; min-width: 0; flex-wrap: wrap; } }
[data-test="controls"] .oui-controls { gap: var(--oui-s2) var(--oui-s6); }

/* A value the row refused (a speed outside 10 to 300 %) is said in the row, in the error colour. */
.u1-refused { color: var(--oui-danger); font-weight: 600; }
/* A reason in a row (speed refused) is a sentence: it wraps instead of being cut. */
.u1-row-note { display: block; white-space: normal; }
</style>

<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import Checkbox from '@orca-plugins/ui-foundation/src/ui/Checkbox.vue';
import Dialog from '@orca-plugins/ui-foundation/src/ui/Dialog.vue';
import InputNumber from '@orca-plugins/ui-foundation/src/ui/InputNumber.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import ProgressBar from '@orca-plugins/ui-foundation/src/ui/ProgressBar.vue';
import { OuiKeyValue, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { s, run, tracker, controlsOff, guidedWhy } from '../app/store';
import { has7 } from '../app/wave7';
import { t } from '../core/i18n';

// A toolhead's tag through the bloodf RFID API (rfid_api): Inspect reads what is on it without changing it; where the
// tag writer is on, Write puts an OpenSpool record on it, filled in from the linked Spoolman spool. Never on Snapmaker
// Cloud (has7 is empty there) and never on firmware without it.
const props = defineProps<{ index: number }>();
const i = props.index, n = i + 1;
interface Peek { writer_enabled: boolean; state: string; uid: string; chip: string; writable: boolean; free_bytes: number | null;
  progress: number | null; total: number | null; error_code: string; message: string; openspool: Record<string, unknown> | null }
const shown = computed(() => has7('rfid_api'));
const peek = ref<Peek | null>(null);
watch(() => s.epoch, () => { peek.value = null; stop(); });

async function inspect() {
  const r = await run({ key: `w7rfid:${i}`, label: t('w7.rfid.inspect', { n }), cmd: 'rfid_peek', args: { head: i }, timeoutMs: 45000 });
  if (r.ok) peek.value = r.result;
}
const facts = computed(() => {
  const p = peek.value;
  if (!p) return [];
  const o = p.openspool ?? {};
  const spool = [o.VENDOR, o.MAIN_TYPE, o.SUB_TYPE].filter(Boolean).join(' ');
  return [{ label: t('w7.rfid.chip'), value: p.chip || t('common.unknown') }, { label: 'UID', value: p.uid, mono: true },
    { label: t('w7.rfid.writable'), value: t(p.writable ? 'w7.yes' : 'w7.no') },
    { label: t('w7.rfid.free'), value: p.free_bytes == null ? null : `${p.free_bytes} B` },
    { label: t('w7.rfid.content'), value: spool || (p.openspool ? '—' : t('w7.rfid.noOpenSpool')) }];
});

// ---- write
const editing = ref(false);
const form = reactive({ type: 'PLA', brand: 'Generic', subtype: '', color_hex: '#ffffff', min_temp: null as number | null, max_temp: null as number | null,
  bed_min_temp: null as number | null, bed_max_temp: null as number | null, overwrite: false });
function openWrite() {
  const id = s.bindings[String(i)], sp = id != null ? s.spools.find(x => x.id === id) : undefined, h = s.status?.heads[i], tag = s.status?.rfid?.[i];
  Object.assign(form, { type: sp?.material || h?.type || 'PLA', brand: sp?.vendor || h?.vendor || 'Generic', subtype: h?.sub_type || '',
    color_hex: sp?.colour || h?.colour || '#ffffff', min_temp: tag?.hotend_min ?? null, max_temp: tag?.hotend_max ?? null,
    bed_min_temp: tag?.bed_temp ?? null, bed_max_temp: tag?.bed_temp ?? null, overwrite: !!peek.value?.openspool });
  editing.value = true;
}
const word = (v: string) => v.trim().length > 0 && v.trim().length <= 32;
const formOk = computed(() => word(form.type) && (!form.brand || word(form.brand)) && (!form.subtype || word(form.subtype)) && /^#?[0-9a-f]{6}$/i.test(form.color_hex));
const writing = computed(() => peek.value?.state === 'writing');
let timer: ReturnType<typeof setInterval> | null = null;
function stop() { if (timer) clearInterval(timer); timer = null; }
onBeforeUnmount(stop);
async function poll() {
  const r = await run({ key: `w7rfidst:${i}`, label: t('w7.rfid.write', { n }), cmd: 'rfid_status', quiet: true });
  if (!r.ok) return;
  peek.value = { ...peek.value!, ...r.result };
  if (r.result.state === 'writing') return;
  stop();
  if (r.result.state === 'done') {
    tracker.notify('success', t('w7.rfid.written', { n }));
    void run({ key: `rfid:${i}`, label: t('act.rfid', { n }), cmd: 'reread_rfid', args: { head: i } });   // the printer reads it in
  } else tracker.notify('error', r.result.message || r.result.error_code || t('w7.rfid.failed'));
}
async function write() {
  if (!formOk.value || !peek.value?.uid) return;
  const payload = { uid: peek.value.uid, type: form.type.trim(), color_hex: form.color_hex.replace('#', '').toUpperCase(), overwrite: form.overwrite,
    ...(form.brand.trim() ? { brand: form.brand.trim() } : {}), ...(form.subtype.trim() ? { subtype: form.subtype.trim() } : {}),
    ...Object.fromEntries((['min_temp', 'max_temp', 'bed_min_temp', 'bed_max_temp'] as const).filter(k => form[k] != null).map(k => [k, form[k]])) };
  const r = await run({ key: `w7rfidw:${i}`, label: t('w7.rfid.write', { n }), cmd: 'rfid_write', args: { head: i, payload }, timeoutMs: 45000 });
  if (!r.ok) return;
  editing.value = false;
  peek.value = { ...peek.value, ...r.result };
  if (r.result.state === 'writing') { stop(); timer = setInterval(poll, 1000); } else void poll();
}
const cancelWrite = () => run({ key: `w7rfidc:${i}`, label: t('w7.rfid.cancel'), cmd: 'rfid_cancel' });
const pct = computed(() => (peek.value?.total ? Math.round(100 * (peek.value.progress ?? 0) / peek.value.total) : 0));
</script>

<template>
  <template v-if="shown">
    <Button size="small" severity="secondary" text :label="t('w7.rfid.inspectShort')" :aria-label="t('w7.rfid.inspect', { n })" :disabled="!!controlsOff"
            :loading="tracker.isBusy(`w7rfid:${i}`)" :data-focus-key="`w7rfid:${i}`" :data-rfid-peek="i" @click="inspect" />
    <div v-if="peek" class="u1-w7-tag" :data-rfid-result="i">
      <p v-if="peek.error_code && peek.state !== 'writing'" class="oui-meta"><OuiStatus :state="peek.error_code === 'no_tag' ? 'idle' : 'warn'" variant="plain">{{ peek.error_code === 'no_tag' ? t('w7.rfid.noTag') : peek.message || peek.error_code }}</OuiStatus></p>
      <OuiKeyValue v-if="peek.uid" :items="facts" />
      <template v-if="writing">
        <ProgressBar :value="pct" :aria-label="t('w7.rfid.write', { n })" />
        <Button size="small" severity="secondary" :label="t('common.cancel')" :aria-label="t('w7.rfid.cancel')" :data-rfid-cancel="i" @click="cancelWrite" />
      </template>
      <Button v-else-if="peek.writer_enabled && peek.uid && peek.writable" size="small" severity="secondary" :label="t('w7.rfid.writeShort')" :aria-label="t('w7.rfid.write', { n })"
              :disabled="!!guidedWhy" :data-rfid-write="i" @click="openWrite" />
      <p v-else-if="peek.uid && !peek.writer_enabled" class="oui-meta">{{ t('w7.rfid.writerOff') }}</p>
    </div>
    <Dialog :visible="editing" modal :header="t('w7.rfid.write', { n })" :style="{ width: 'min(440px, calc(100vw - 32px))' }" :close-button-props="{ 'aria-label': t('common.close') }" @update:visible="v => (editing = v)">
      <form class="u1-w7-form" :data-rfid-form="i" @submit.prevent="write">
        <span class="oui-field"><label :for="`w7t-type${i}`">{{ t('edit.type') }}</label><InputText :id="`w7t-type${i}`" v-model="form.type" maxlength="32" :invalid="!word(form.type)" /></span>
        <span class="oui-field"><label :for="`w7t-brand${i}`">{{ t('edit.vendor') }}</label><InputText :id="`w7t-brand${i}`" v-model="form.brand" maxlength="32" /></span>
        <span class="oui-field"><label :for="`w7t-sub${i}`">{{ t('edit.subtype') }}</label><InputText :id="`w7t-sub${i}`" v-model="form.subtype" maxlength="32" /></span>
        <span class="oui-field"><label :for="`w7t-col${i}`">{{ t('edit.colour') }}</label><input :id="`w7t-col${i}`" v-model="form.color_hex" type="color" class="u1-w7-colour" /></span>
        <span v-for="k in (['min_temp', 'max_temp', 'bed_min_temp', 'bed_max_temp'] as const)" :key="k" class="oui-field">
          <label :for="`w7t-${k}${i}`">{{ t(`w7.rfid.${k}`) }}</label>
          <InputNumber :input-id="`w7t-${k}${i}`" :model-value="form[k]" :min="0" :max="k.startsWith('bed') ? 150 : 500" suffix=" °C" :use-grouping="false" @update:model-value="v => (form[k] = v)" /></span>
        <label class="oui-row u1-w7-wide"><Checkbox v-model="form.overwrite" binary :input-id="`w7t-ow${i}`" />{{ t('w7.rfid.overwrite') }}</label>
      </form>
      <template #footer>
        <Button severity="secondary" :label="t('common.goBack')" @click="editing = false" />
        <Button :label="t('w7.rfid.writeShort')" :severity="form.overwrite ? 'danger' : undefined" :disabled="!formOk" :loading="tracker.isBusy(`w7rfidw:${i}`)" :data-rfid-send="i" @click="write" />
      </template>
    </Dialog>
  </template>
</template>

<style>
.u1-w7-tag { flex-basis: 100%; display: grid; gap: var(--oui-s2); padding: var(--oui-s2); border: 1px solid var(--oui-border); border-radius: 6px; }
.u1-w7-form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--oui-s2) var(--oui-s3); }
.u1-w7-wide { grid-column: 1 / -1; }
.u1-w7-colour { width: 100%; height: 32px; padding: 0; border: 1px solid var(--oui-border); border-radius: 6px; background: none; }
</style>

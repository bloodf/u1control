<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import { OuiBanner, OuiEmpty, OuiFormRow, OuiIcon, OuiKeyValue, OuiPanel } from '@orca-plugins/ui-foundation/src/components';
import { external, refresh, wrench } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { s, run, tracker, targetKnown, printing, remoteWhy } from '../app/store';
import { ask, prompt } from '../core/dialog';
import { t } from '../core/i18n';
import { openUrl } from '../app/links';
import { message } from '../core/tracker';

const EXT_URL = 'https://github.com/bloodf/ForgeU1';   // recommended; paxx12's Extended Firmware and stock work too

interface Opt { value: string; label: string; confirm?: string; hidden?: boolean; print_safe?: boolean; inputs?: { name: string; label: string; placeholder?: string; regex?: string; optional?: boolean }[] }
interface Item { id: string; label: string; description?: string; current?: string; hidden?: boolean; print_safe?: boolean; options: Opt[] }
interface Group { id: string; label: string; items: Item[] }
/** extended.normalize_status: the firmware's own sections (an untitled one from an older release's flat answer). */
interface Section { id: string; title: string; items: { label: string; value: string }[] }
/** extended.normalize_actions: what the release lists itself (bloodf); none listed: the three restarts below. */
interface Action { id: string; label: string; description?: string; confirm?: string; download?: boolean; print_safe?: boolean; quick?: boolean }
interface ActionGroup { id: string; label: string; items: Action[] }

const state = ref<'idle' | 'loading' | 'ok' | 'error'>('idle');
const error = ref('');
const sections = ref<Section[]>([]);
const groups = ref<Group[]>([]);
const listed = ref<ActionGroup[] | null>(null);
const source = ref('');
const chosen = reactive<Record<string, string | null>>({});
const log = ref('');

// `again`: a re-read after Apply or an action (U1-063): the card stays as it is meanwhile, a failed re-read keeps
// what it shows, and a value picked but not applied on another row stays picked.
async function load(again = false) {
  if (s.info?.firmware.kind !== 'extended' || remoteWhy.value) return;   // Snapmaker Cloud: the U1's web server only
  const epoch = s.epoch;
  const was = new Map(groups.value.flatMap(g => g.items.map(x => [x.id, x.current ?? null] as const)));
  if (!again) state.value = 'loading';
  try {
    const r = await bridge.command('ext_settings', {}, s.info.generation);
    if (epoch !== s.epoch) return;
    sections.value = Array.isArray(r.status) ? r.status : [];
    groups.value = r.settings || [];
    listed.value = Array.isArray(r.actions) && r.actions.length ? r.actions : null;   // none listed: the three restarts
    source.value = typeof r.source_url === 'string' ? r.source_url : '';
    for (const g of groups.value) for (const x of g.items) if (!again || !was.has(x.id) || chosen[x.id] === was.get(x.id)) chosen[x.id] = x.current ?? null;
    state.value = 'ok';
  } catch (e) {
    if (epoch !== s.epoch || again) return;
    error.value = message(e);
    state.value = 'error';
  }
}
watch(() => [s.epoch, s.info?.firmware.kind, remoteWhy.value], () => { groups.value = []; sections.value = []; listed.value = null; log.value = ''; void load(); }, { immediate: true });

const visibleItems = (g: Group) => g.items.filter(x => !x.hidden);
// Settings that restart Klipper or reboot (print_safe false: the firmware's block_while_printing, else
// extended.PRINT_SAFE) would end a running print. A value of its own may say otherwise: the one picked counts.
const waits = (x: Item) => printing.value && !(x.options.find(o => o.value === chosen[x.id])?.print_safe ?? x.print_safe);
const options = (x: Item) => {
  const opts = x.options.filter(o => !o.hidden || o.value === x.current);
  const known = opts.some(o => o.value === x.current);
  return [...(known || !x.current ? [] : [{ value: '', label: t('ext.unknownValue', { value: x.current }), disabled: true }]),
    ...opts.map(o => ({ value: o.value, label: o.label }))];
};

async function inputs(opt: Opt): Promise<Record<string, string> | null> {
  const values: Record<string, string> = {};
  for (const inp of opt.inputs ?? []) {
    const label = inp.placeholder ? t('ext.inputExample', { label: inp.label, example: inp.placeholder }) : t('ext.input', { label: inp.label });
    const text = inp.optional ? `${label}\n${t('ext.inputOptional')}` : label;
    const r = await prompt({ title: opt.label, text, yes: t('common.apply'), no: t('common.goBack'), input: { label: inp.label, value: '', placeholder: inp.placeholder, optional: inp.optional } });
    const v = (r ?? '').trim();
    if (r === null || (!v && !inp.optional)) return null;   // the printer's own pattern (inp.regex) is checked by the printer, never run here (U1-093)
    values[inp.name] = v;   // an optional one left empty goes as "": the firmware keeps its own default
  }
  return values;
}
function result(r: any, okText: string) {
  log.value = r?.log || '';
  if (r?.ok) tracker.notify('success', okText);
  else tracker.notify('unknown', t('ext.resultUnknown', { error: r?.error || t('common.unknown') }));
}
async function apply(x: Item) {
  const v = chosen[x.id];
  const opt = x.options.find(o => o.value === v);
  if (!opt) { tracker.notify('error', t('ext.pickValue')); return; }
  const vals = await inputs(opt);
  if (vals === null) return;
  const text = (opt.confirm ? opt.confirm + '\n\n' : '') + t('confirm.extSet.text', { label: x.label, value: opt.label });
  if (!await ask({ title: t('ext.applyLabel', { label: x.label }), text, yes: t('common.apply'), no: t('common.goBack') })) return;
  const r = await run({ key: `ext:${x.id}`, label: t('act.extSet'), cmd: 'ext_set', timeoutMs: 120000,
    args: { setting_id: x.id, value: v, inputs: Object.keys(vals).length ? vals : null } });
  if (r.ok) result(r.result, t('ok.extSet'));
  else chosen[x.id] = x.current ?? null;   // not applied: the Select shows the value in force again
  void load(true);
}
const actions = [{ id: 'restart-klipper', label: 'ext.restartKlipper', ends: true }, { id: 'restart-moonraker', label: 'ext.restartMoonraker' },
  { id: 'reboot-system', label: 'ext.reboot', danger: true, ends: true }] as const;
async function action(id: string, name: string, danger = false, a?: Action) {
  const text = (a?.confirm ? a.confirm + '\n\n' : '') + t('confirm.extAction.text', { name });
  if (!await ask({ title: name, text, yes: name, no: t('common.goBack'), danger })) return;
  const r = await run({ key: `exta:${id}`, label: t('act.extAction'), cmd: 'ext_action', args: { action_id: id }, timeoutMs: 120000 });
  if (!r.ok) return;
  result(r.result, t('ok.extAction'));
  // An action that leaves a file (logs, a config backup): saved to the download folder, never over another file.
  if (a?.download && r.result?.ok) {
    const d = await run({ key: `extd:${id}`, label: t('act.extDownload'), cmd: 'ext_download', args: { action_id: id }, timeoutMs: 180000 });
    if (d.ok) tracker.notify('success', t('ok.saved', { path: d.result }));
  }
  void load(true);
}
const ends = (a: Action) => printing.value && a.print_safe === false;
const visibleSections = computed(() => sections.value.filter(x => x.items.length));
const home = computed(() => source.value || s.info?.firmware.source_url || '');
</script>
<template>
  <!-- Built like a settings section (OuiFormSection), with its heading id kept for the section's label. -->
  <OuiPanel id="firmware" class="oui-formsection" :icon="wrench" flush tabindex="-1" aria-labelledby="fw-h">
    <template #title><span id="fw-h">{{ t('ext.title') }}</span></template>
    <OuiEmpty v-if="!targetKnown || !s.info" compact :state="s.phase === 'connecting' ? 'loading' : 'offline'" :title="s.phase === 'connecting' ? t('ext.detecting') : t('ext.noTarget')" />
    <!-- Snapmaker Cloud: the Extended settings need the U1's own web server; said instead of a failing read. -->
    <OuiEmpty v-else-if="remoteWhy" compact tone="sky" :icon="wrench" :title="remoteWhy" data-test="fw-remote" />
    <OuiEmpty v-else-if="s.info.firmware.kind !== 'extended'" compact :icon="wrench" :title="t('ext.stock')">
      <template #actions><a class="u1-inline" :href="EXT_URL" @click.prevent="openUrl(EXT_URL)"><OuiIcon :icon="external" :size="14" />{{ t('ext.link') }}</a></template>
    </OuiEmpty>
    <OuiEmpty v-else-if="state === 'loading'" compact state="loading" :title="t('ext.detecting')" role="status" />
    <OuiEmpty v-else-if="state === 'error'" state="error" :title="t('ext.error', { error })" :text="t('ext.errorHelp')">
      <template #actions><Button size="small" severity="secondary" :label="t('common.retry')" @click="load()"><template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button></template>
    </OuiEmpty>
    <template v-else-if="state === 'ok'">
      <div v-show="visibleSections.length || printing || home" class="oui-stack u1-pad">
        <section v-for="x in visibleSections" :key="x.id" class="fw-sec" :aria-label="x.title || undefined" data-test="fw-section">
          <h3 v-if="x.title" class="oui-label">{{ x.title }}</h3>
          <OuiKeyValue :items="x.items" />
        </section>
        <a v-if="home" class="u1-inline" :href="home" data-test="fw-source" @click.prevent="openUrl(home)"><OuiIcon :icon="external" :size="14" />{{ t('ext.source') }}</a>
        <!-- Said once for this panel; the Apply buttons and actions it turns off point here. -->
        <OuiBanner :show="printing" id="ext-print-why" role="note" tone="info" :title="t('ext.printWhy')" data-test="ext-print-why"
                   dismissible :dismiss-key="`ext-print-why:${s.status?.filename ?? ''}`" :close-label="t('common.close')" />
      </div>
      <div class="oui-formsection-rows fw-rows">
        <template v-for="g in groups" :key="g.id">
          <h3 v-if="visibleItems(g).length" class="oui-label fw-g">{{ g.label }}</h3>
          <OuiFormRow v-for="x in visibleItems(g)" :id="`ext-l-${x.id}`" :key="x.id" class="fw-item" :label="x.label" :hint="x.description">
            <Select v-model="chosen[x.id]" :options="options(x)" option-label="label" option-value="value" option-disabled="disabled" :aria-label="x.label" class="fw-sel" />
            <Button severity="secondary" :label="t('common.apply')" :aria-label="t('ext.applyLabel', { label: x.label })" :loading="tracker.isBusy(`ext:${x.id}`)"
                    :disabled="waits(x)" :aria-describedby="waits(x) ? 'ext-print-why' : undefined" :data-focus-key="`ext:${x.id}`" @click="apply(x)" />
          </OuiFormRow>
        </template>
      </div>
      <!-- The release's own actions (bloodf), grouped as it groups them; each asks first. -->
      <div v-if="listed" class="oui-formsection-rows fw-rows" data-test="fw-actions">
        <template v-for="g in listed" :key="g.id">
          <h3 class="oui-label fw-g">{{ g.label }}</h3>
          <OuiFormRow v-for="a in g.items" :id="`ext-a-${a.id}`" :key="a.id" class="fw-item" :label="a.label" :hint="a.description">
            <Button :severity="a.id === 'reboot-system' ? 'danger' : 'secondary'" :outlined="a.id === 'reboot-system'" :label="a.download ? t('ext.runDownload') : t('ext.run')"
                    :aria-label="t('ext.runLabel', { label: a.label })" :loading="tracker.isBusy(`exta:${a.id}`) || tracker.isBusy(`extd:${a.id}`)"
                    :disabled="ends(a)" :aria-describedby="ends(a) ? 'ext-print-why' : undefined" :data-focus-key="`exta:${a.id}`"
                    @click="action(a.id, a.label, a.id === 'reboot-system', a)" />
          </OuiFormRow>
        </template>
      </div>
      <pre v-if="log" class="oui-error-detail oui-well fw-log" data-scroll-ok :aria-label="t('ext.log')" tabindex="0">{{ log }}</pre>
    </template>
    <!-- Restarts and the reboot: apart from the settings, the reboot in red, and each asks first. -->
    <template v-if="state === 'ok' && targetKnown && s.info?.firmware.kind === 'extended' && !listed" #footer>
      <Button v-for="a in actions" :key="a.id" :severity="'danger' in a ? 'danger' : 'secondary'" :outlined="'danger' in a" size="small" :label="t(a.label)" :loading="tracker.isBusy(`exta:${a.id}`)"
              :class="{ 'fw-danger': 'danger' in a }" :disabled="printing && 'ends' in a" :aria-describedby="printing && 'ends' in a ? 'ext-print-why' : undefined"
              :data-focus-key="`exta:${a.id}`" @click="action(a.id, t(a.label), 'danger' in a)" />
    </template>
  </OuiPanel>
</template>
<style>
.fw-g { padding: var(--oui-s3) var(--oui-s4) var(--oui-s1); }
.fw-rows { border-top: 1px solid var(--oui-border); }
.fw-rows:empty { display: none; }
.fw-log { max-height: 240px; overflow: auto; margin: 0 var(--oui-s4) var(--oui-s4); padding: var(--oui-s2); }
.fw-danger { margin-inline-start: auto; }
.fw-sec { display: grid; gap: var(--oui-s1); }
</style>

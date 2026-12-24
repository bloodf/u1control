<script setup lang="ts">
// The Printers tab (two or more printers in the header's select): every printer at once, its state, the file it
// prints, temperatures and a camera snapshot renewed every few seconds while the tab shows. Open makes a printer the
// one in use and shows its Dashboard. A print farm: a count per state over the grid, what needs a look first, smaller
// cards from five printers on, and Pause, Resume and Cancel (asked first) on each printing card, as on the Dashboard.
// Nothing here moves or heats.
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import { OuiBanner, OuiEmpty, OuiFleet, OuiIcon, OuiPageHeader, OuiPanel, type OuiFleetPrinter, type OuiState } from '@orca-plugins/ui-foundation/src/components';
import { pause as pauseIcon, play, x } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { Tracker } from '../core/tracker';
import { confirmCancel, s } from '../app/store';
import { fmt, t, tMaybe } from '../core/i18n';

interface Heater { temp?: number | null; target?: number | null }
interface Card { host: string; name: string; active: boolean; online: boolean; error: string; state: string; filename: string; job_id?: string;
  progress: number | null; left: number | null; nozzle: Heater | null; bed: Heater | null; image: string | null;
  /** OrcaSlicer doesn't let the plugin reach it yet: not asked, Allow asks (OrcaSlicer's dialog). */ permission?: boolean }

const EVERY_MS = 5000;
const DENSE_FROM = 5;
const ANSWER_MS = 20000;
const cards = ref<Card[] | null>(null);
const failed = ref('');
const lastOk = ref<number | null>(null);   // unix s of the last good poll, for the stale notice
const shown = computed(() => s.tab === 'fleet' && !s.hidden);

let timer: number | undefined;
let asking = false;
let tick = 0;
async function load(): Promise<void> {
  if (asking || !shown.value) return;   // one question at a time: a slow printer never piles them up
  asking = true;
  // Pictures every other poll (10 s): each is a whole JPEG per printer through the page bridge. Between, a card keeps
  // its last one.
  const camera = tick++ % 2 === 0;
  try {
    const next: Card[] = (await bridge.request({ type: 'fleet', camera }, ANSWER_MS))?.printers ?? [];
    const was = new Map((cards.value ?? []).map(c => [c.host, c.image]));
    cards.value = camera ? next : next.map(c => ({ ...c, image: c.online ? was.get(c.host) ?? null : null }));
    failed.value = '';
    lastOk.value = Date.now() / 1000;
  } catch (e) {
    failed.value = e instanceof bridge.NoAnswer ? t('fleet.noAnswer') : String((e as Error)?.message ?? e);
  } finally {
    asking = false;
  }
}
watch(shown, on => {
  window.clearInterval(timer);
  timer = on ? window.setInterval(load, EVERY_MS) : undefined;
  if (on) void load();
}, { immediate: true });
onBeforeUnmount(() => window.clearInterval(timer));

function chip(c: Card): { state: OuiState; label: string } {
  if (c.permission) return { state: 'warn', label: t('fleet.permission') };
  if (!c.online) return { state: 'offline', label: t('status.state.offline') };
  const label = tMaybe(`status.state.${c.state}`, c.state);
  if (c.state === 'printing') return { state: 'busy', label };
  if (c.state === 'paused') return { state: 'pending', label };
  if (c.state === 'error' || c.state === 'shutdown') return { state: 'error', label };
  if (c.state === 'complete' || c.state === 'cancelled') return { state: 'idle', label };   // as the Dashboard's chip
  return { state: 'ok', label };
}
const degrees = (h: Heater | null) => (h?.temp == null ? null
  : h.target ? `${Math.round(h.temp)} / ${Math.round(h.target)} °C` : `${Math.round(h.temp)} °C`);
const printers = computed<OuiFleetPrinter[]>(() => (cards.value ?? []).map(c => {
  const { state, label } = chip(c);
  return { id: c.host, name: c.name, address: c.host, state, stateLabel: label, active: c.active, image: c.image,
    file: c.filename || null, progress: c.progress == null ? null : c.progress * 100,
    left: c.left == null ? null : t('fleet.left', { time: fmt.duration(c.left) }),
    facts: c.online ? [{ label: t('fleet.nozzle'), value: degrees(c.nozzle) }, { label: t('temps.bed'), value: degrees(c.bed) }] : [] };
}));
const labels = computed(() => ({ open: t('fleet.open'), inUse: t('fleet.inUse'), noPicture: t('fleet.noPicture'),
  picture: t('fleet.picture'), label: t('nav.fleet'), summary: t('fleet.summary'),
  states: { ok: t('status.state.ready'), busy: t('status.state.printing'), pending: t('status.state.paused'), error: t('status.state.error'),
    offline: t('status.state.offline') } }));

// Pause, Resume and Cancel on any listed printer: the Dashboard's tracker rules (one at a time per printer and action,
// an unanswered one is said, never retried); the plugin refuses a host that isn't in the header's list.
const actions = new Tracker((action, args) => (action === 'allow' ? bridge.request({ type: 'fleet_allow', host: args.host })
  : bridge.request({ type: 'fleet_action', host: args.host, action, job: args.job })), (key, params) => t(key, params));
const LABEL = { pause: 'act.pause', resume: 'act.resume', cancel: 'act.cancel' } as const;
const OK = { pause: 'ok.pause', resume: 'ok.resume', cancel: 'ok.cancel' } as const;
const busy = (p: OuiFleetPrinter, a: keyof typeof LABEL) => actions.isBusy(a + ' ' + p.id);
const needsAllow = (p: OuiFleetPrinter) => !!cards.value?.find(c => c.host === p.id)?.permission;
async function allow(p: OuiFleetPrinter): Promise<void> {
  const done = await actions.run({ key: 'allow ' + p.id, label: `${p.name}: ${t('fleet.allow')}`, cmd: 'allow', args: { host: p.id } });
  if (done.ok) { tick = 0; void load(); }
}
async function act(p: OuiFleetPrinter, action: keyof typeof LABEL): Promise<void> {
  const job = action === 'cancel' ? await confirmCancel(p.name, () => !shown.value || failed.value ? null :
    cards.value?.find(c => c.host === p.id && c.name === p.name && c.online)) : undefined;
  if (action === 'cancel' && !job) return;
  const done = await actions.run({ key: action + ' ' + p.id, label: `${p.name}: ${t(LABEL[action])}`, cmd: action, args: { host: p.id, job },
    okText: `${p.name}: ${t(OK[action])}`, timeoutMs: 15000 });
  if (done.ok) void load();
}

function open(host: string): void {
  if (!cards.value?.find(c => c.host === host)?.active) bridge.post({ type: 'active_printer', value: host });
  s.tab = 'dash';
}
</script>
<template>
  <div class="u1-head">
    <OuiPageHeader :title="t('nav.fleet')" />
    <div id="u1-banner-fleet" />
  </div>
  <!-- A failed poll after cards were shown: they stay, marked as not updating (U1-058). -->
  <OuiBanner :show="!!failed && printers.length > 0" tone="warn" :title="t('fleet.stale', { age: fmt.ago(lastOk, s.now / 1000) })" data-test="fleet-stale">
    {{ failed }}
  </OuiBanner>
  <OuiFleet v-if="printers.length" :printers="printers" :labels="labels" summary sort :dense="printers.length >= DENSE_FROM" @open="open">
    <template #actions="{ printer: p }">
      <Button v-if="needsAllow(p)" size="small" severity="secondary" :label="t('fleet.allow')" :aria-label="t('fleet.allowFor', { name: p.name })"
              :disabled="actions.isBusy('allow ' + p.id)" data-test="fleet-allow" @click="allow(p)" />
      <Button v-if="p.state === 'busy'" size="small" severity="secondary" text :label="t('act.pause')" :aria-label="t('act.pause') + ' ' + p.name"
              :disabled="busy(p, 'pause')" data-test="fleet-pause" @click="act(p, 'pause')"><template #icon><OuiIcon :icon="pauseIcon" :size="14" /></template></Button>
      <Button v-if="p.state === 'pending'" size="small" severity="secondary" text :label="t('act.resume')" :aria-label="t('act.resume') + ' ' + p.name"
              :disabled="busy(p, 'resume')" data-test="fleet-resume" @click="act(p, 'resume')"><template #icon><OuiIcon :icon="play" :size="14" /></template></Button>
      <Button v-if="p.state === 'busy' || p.state === 'pending'" size="small" severity="danger" text :aria-label="t('act.cancel') + ' ' + p.name"
              :title="t('act.cancel')" :disabled="busy(p, 'cancel')" data-test="fleet-cancel" @click="act(p, 'cancel')"><template #icon><OuiIcon :icon="x" :size="14" /></template></Button>
    </template>
  </OuiFleet>
  <OuiPanel v-else flush>
    <OuiEmpty compact :state="failed ? 'error' : 'loading'" :title="failed || t('fleet.loading')" data-test="fleet-empty" />
  </OuiPanel>
</template>

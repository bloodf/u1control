<script setup lang="ts">
// U1 Control — print setup: opened by the plugin after OrcaSlicer's Print (or by "U1 print setup" in the slicing
// pipeline), before anything is sent. The print at the top, one card per project filament with the toolhead it
// prints from, the print options, then "Apply & continue". The plugin checks the answer again (warnings, offered
// options, the exhaust fan); every option the printer's firmware lacks is simply not offered, so not shown.
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import Checkbox from '@orca-plugins/ui-foundation/src/ui/Checkbox.vue';
import Dialog from '@orca-plugins/ui-foundation/src/ui/Dialog.vue';
import Popover from '@orca-plugins/ui-foundation/src/ui/Popover.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import SelectButton from '@orca-plugins/ui-foundation/src/ui/SelectButton.vue';
import Slider from '@orca-plugins/ui-foundation/src/ui/Slider.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiBanner, OuiIcon, OuiMenu, OuiPrinterSelect, OuiSpool, OuiStatus, OuiSwatch, OuiThumb, type OuiMenuItem } from '@orca-plugins/ui-foundation/src/components';
import { chevronDown, more, printer, refresh as refreshIcon, settings as settingsIcon, target, warning, wrench } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { boot } from '../core/boot';
import { t, tn, tMaybe } from '../core/i18n';
import { headColours, headFraction, present } from '../core/spool-level';
import { defaultStartAt, localStamp, scheduleDelay, type StartMode } from '../core/schedule';
import { colourFar, family, setupWarnings, warningKey, type MaterialKinds, type SetupFilament, type SetupHead } from '../core/logic';
import ConfirmDialog from '../components/ConfirmDialog.vue';
import ExperimentalCard, { type Trial } from './ExperimentalCard.vue';
import HeadPicture from './HeadPicture.vue';
import HeadsSettings from './HeadsSettings.vue';
import TopView from './TopView.vue';
import type { TopViewData } from './top-view';

type AceAdvice = { filament: number; unit: number; slot: number; head: number; unit_name?: string };
type Pref = boolean | string | number | number[];
interface Spool { name: string; colour?: string | null; colours?: string[]; remaining?: number | null; initial?: number | null }
interface Data { job: { name?: string; time?: string; weight?: number | string; layers?: number | string; tool_changes?: number; address?: string;
    thumbnail?: string; preview?: TopViewData | null; preview_pending?: boolean };
  filaments: SetupFilament[]; heads: SetupHead[]; map: Record<string, number>; prefs: Record<string, Pref>;
  labels: Record<string, string>; levels?: Record<string, string[]>; features?: string[]; purifier: string; auto_purifier: string;
  printer?: { name: string; busy: boolean; doing?: string[]; address: string } | null; spools?: Record<string, Spool | string>; remember?: boolean; tags?: boolean[];
  /** The slots came from OrcaSlicer's Print dialog: a refresh keeps them (Auto map still re-picks every one). */ keep_map?: boolean;
  /** multiACE routes the filaments: no toolhead choice here. */ multiace?: boolean; ace_advice?: AceAdvice[];
  /** Pressure advance stored on each head's bound spool for its nozzle; stored_pa: use it (the last choice). */ pa?: Record<string, number>; stored_pa?: boolean;
  /** Saved printers to send to (Settings > Connection), the one shown first; none: no picker. Name '' = the preset's. */
  printers?: { name: string; address: string }[]; printer_index?: number;
  busy_refused?: boolean | number | null;   // where a busy U1 gets nothing: everywhere, or the printer OrcaSlicer uploads to itself
  /** Only while Settings > Printing > Experimental has something on; its dry run follows in a message. */ experimental?: { kinds: MaterialKinds } }
const D = boot.data as Data;
const heads = ref<SetupHead[]>(D.heads);
const spools = ref<Record<string, Spool | string>>(D.spools ?? {});
const tags = ref<boolean[]>(D.tags ?? []);
const map = reactive<Record<string, number>>({ ...D.map });
const touched = new Set<string>(D.keep_map ? Object.keys(D.map) : []);
const prefs = reactive<Record<string, Pref>>({ ...D.prefs });
const purifier = ref(D.purifier);
const sent = ref(false);
const busy = ref(!!D.printer?.busy);
const doing = ref<string[]>(D.printer?.doing ?? []);
// What a busy printer does, in the page's own words for it (the Dashboard's): the machine's job, else the print's state.
const busyWhat = computed(() => tMaybe(`status.machine.${doing.value[0]}`, '') || tMaybe(`status.state.${doing.value[1]}`, ''));
// The top view may come after the window opens (the plugin draws it meanwhile): a placeholder holds its place.
const topView = ref<TopViewData | null>(D.job.preview || null);
const topPending = ref(!D.job.preview && !!D.job.preview_pending);
const remember = ref(D.remember !== false);
// Experimental prime tower features: off for every print, never remembered.
const kinds = ref<MaterialKinds | undefined>(D.experimental?.kinds);
const trial = ref<Trial | null>(null), trialPending = ref(!!D.experimental);
const swapless = ref(false), inpart = ref(false);
// A printer picked here brings its own multiACE mode, options and stored pressure advance with its toolheads.
const multiace = ref(!!D.multiace);
const aceAdvice = ref<AceAdvice[]>(D.ace_advice ?? []);
const offered = ref<Record<string, Pref>>(D.prefs);
const pa = ref<Record<string, number>>(D.pa ?? {});
const has = (k: string) => k in offered.value;
// ---------------------------------------------------------------- printer (saved printers only)
const printers = (D.printers ?? []).map((p, i) => ({ id: i, name: p.name || D.printer?.name || p.address, address: p.address }));
const printerIndex = ref(D.printer_index ?? 0);
const switching = ref(false);   // until the picked printer's toolheads arrive
const offline = ref(false);     // the picked printer didn't answer
// Sent from here, a busy printer gets nothing (the plugin refuses it): never "stored" there
const busyRefused = computed(() => D.busy_refused === true || (typeof D.busy_refused === 'number' && (printers.length ? printerIndex.value : 0) === D.busy_refused));
const shownPrinter = computed(() => printers[printerIndex.value] ?? (D.printer ? { name: D.printer.name, address: D.printer.address } : null));
function pickPrinter(i: number) {
  printerIndex.value = i;
  switching.value = true;
  aceAdvice.value = [];
  autoNext = true;   // its toolheads hold other filaments: map every card again
  bridge.post({ printer: i });
}

// The dry run was made for one printer and one choice of toolheads: with another, it is asked for again and both switches
// go off. An answer to an earlier question (its number) is dropped; the one the plugin sends on its own is number 0.
let trialId = 0;
if (D.experimental) watch(() => JSON.stringify([printerIndex.value, switching.value, multiace.value, map]), () => {
  swapless.value = inpart.value = false;
  trial.value = null; trialPending.value = true;
  trialId += 1;
  if (!switching.value) bridge.post({ trial: trialId, map: { ...map } });
});
// Nothing to say (one filament, also once the dry run said so, or no tower and neither rewrite on): no card at all.
const showTrial = computed(() => !!kinds.value && !multiace.value && D.filaments.length > 1
  && (trialPending.value || !!(trial.value?.savings || trial.value?.swapless || trial.value?.inpart)));

// ---------------------------------------------------------------- toolheads and spools
const spoolOf = (h: number): Spool | null => { const v = spools.value[String(h)]; return !v ? null : typeof v === 'string' ? { name: v } : v; };
/** The colour a head prints in: its Spoolman spool's colour first, the printer's own reading otherwise. */
const headColour = (h: number) => { const hd = heads.value[h]; return present(hd) ? spoolOf(h)?.colour || hd.colour || null : null; };
/** Every colour of a multi-colour spool in the head (its Spoolman spool's, else the printer's own), or null. */
const headMulti = (h: number) => (present(heads.value[h]) ? headColours(spoolOf(h), heads.value[h]) : null);
const headFill = (h: number) => headFraction(present(heads.value[h]), spoolOf(h));
/** What is in a head, in words: its filament, "unnamed" for filament nobody has named, '' when it is empty. */
const headName = (h: SetupHead | undefined) => (h?.loaded ? [h.type, h.sub_type].filter(Boolean).join(' ') : h?.unnamed ? t('setup.unnamed') : '');
const headOf = (f: SetupFilament) => heads.value[map[String(f.index)]];
const warnings = computed(() => (multiace.value ? [] : setupWarnings(D.filaments, heads.value, map)));
const warnFor = (f: SetupFilament) => warnings.value.find(w => w.f === f.index);
const colourHint = (f: SetupFilament) => { const h = headOf(f);
  return !!h && h.loaded && family(h.type) === family(f.type) && colourFar(f.colour, headColour(h.index)); };
const toolColours = computed(() => Object.fromEntries(D.filaments.map(f => [String(f.index), headColour(map[String(f.index)]) || f.colour || '#888'])));
// ---------------------------------------------------------------- warnings (same rule and ids as the plugin)
const ackFor = ref('');
const ackReset = ref(false);
const acked = computed({ get: () => !!warnings.value.length && ackFor.value === warningKey(warnings.value),
  set: v => { ackFor.value = v ? warningKey(warnings.value) : ''; ackReset.value = false; } });
watch(() => warningKey(warnings.value), now => { if (ackFor.value && ackFor.value !== now) { ackFor.value = ''; ackReset.value = true; } if (!now) ackReset.value = false; });
const nozzleName = (k: string) => tMaybe(`nozzle.${k}`, k);
const warnText = (w: (typeof warnings.value)[number]) => (w.kind === 'material'
  ? t('setup.warn.material', { f: w.f + 1, a: w.a, n: w.h + 1, b: w.b })
  : w.kind === 'nozzle' ? t('setup.warn.nozzle', { f: w.f + 1, a: nozzleName(w.a), n: w.h + 1, b: nozzleName(w.b) })
    : t(`setup.warn.${w.kind}`, { f: w.f + 1, n: w.h + 1 }));
// Pressure advance stored on the heads' spools (Spoolman), applied at print start only when ticked.
const storedPa = ref(!!D.stored_pa);
const paText = computed(() => switching.value || offline.value ? '' : Object.entries(pa.value).map(([h, v]) => `T${+h + 1} ${v}`).join(', '));
// ---------------------------------------------------------------- scheduled start: this print only, never remembered
const startWhen = ref<StartMode>('now');
const startAt = ref(defaultStartAt(Date.now()));
const startHours = ref<number | string>(1), startMinutes = ref<number | string>(0);
const clock = ref(Date.now());   // moved on by every refresh: a chosen time can pass while the window is open
const startOptions = computed(() => (['now', 'at', 'delay'] as const).map(v => ({ value: v, label: t(`setup.start.${v}`) })));
// A busy U1 starts nothing and multiACE's files stay as sliced: no wait is offered or sent.
const scheduling = computed(() => !busy.value && !multiace.value && startWhen.value !== 'now');
const startDelay = (now: number) => (scheduling.value ? scheduleDelay(startWhen.value, startAt.value, startHours.value, startMinutes.value, now) : 0);
// bloodf print_schedule: the printer keeps the start itself (no wait in the file), and may preheat the bed first.
const ownSchedule = computed(() => !!(D as { printer_schedule?: boolean }).printer_schedule && printerIndex.value === (D.printer_index ?? 0));
const preheatOn = ref(false), preheatBed = ref<number | string>(60), preheatLead = ref<number | string>(15);
const preheatBad = computed(() => ownSchedule.value && scheduling.value && preheatOn.value && !(Number.isInteger(+preheatBed.value) && +preheatBed.value >= 30 && +preheatBed.value <= 110
  && Number.isInteger(+preheatLead.value) && +preheatLead.value >= 1 && +preheatLead.value <= 120));
const startBad = computed(() => startDelay(clock.value) === null || preheatBad.value);
const canSend = computed(() => !sent.value && !switching.value && !offline.value && !startBad.value && (!warnings.value.length || acked.value));
// Busy is said once, by the banner; Apply points at it.
const why = computed(() => (sent.value ? '' : warnings.value.length && !acked.value ? t('setup.needAck') : startBad.value ? t('setup.start.invalid') : ''));
// GitHub #244: the top cover and stored PA go into the file, so a send to a busy U1 keeps them; with multiACE the file
// stays as sliced (the cover goes with the preflight, which a busy U1 refuses), so they are locked there too.
const lockFile = computed(() => sent.value || (busy.value && multiace.value));
const sendWhy = computed(() => why.value ? 'su-why' : busy.value && !sent.value ? 'su-busy' : undefined);

// ---------------------------------------------------------------- head picker (one popover, for the card that opened it)
const picker = ref<InstanceType<typeof Popover> | null>(null);
const picking = ref<SetupFilament | null>(null);
let opener: HTMLElement | null = null;
function openPicker(e: Event, f: SetupFilament) {
  picking.value = f;
  opener = e.currentTarget as HTMLElement;
  picker.value?.show(e, opener);
}
// Focus the active head once the picker content actually mounts (reka-ui PopoverContent resolves asynchronously on first open).
let focusedPicker: HTMLElement | null = null;
function focusPicker(el: unknown) {
  if (!(el instanceof HTMLElement)) { focusedPicker = null; return; }
  if (el === focusedPicker) return;
  focusedPicker = el;
  void nextTick(() => {
    if (!el.isConnected) return;
    (el.querySelector<HTMLElement>('[aria-checked="true"]') ?? el.querySelector<HTMLElement>('button'))?.focus({ preventScroll: true });
  });
}
function pick(h: number) {
  if (!picking.value) return;
  map[String(picking.value.index)] = h;
  touched.add(String(picking.value.index));
  picker.value?.hide();
  opener?.focus();
}

// ---------------------------------------------------------------- options
const flowPop = ref<InstanceType<typeof Popover> | null>(null);
const coverPop = ref<InstanceType<typeof Popover> | null>(null);
const prefsOpen = ref(false);
const DIALOG_PREFS = ['spaghetti_detect', 'bed_check', 'tangle_detect', 'auto_refill', 'refill_any_colour', 'unload_when_done', 'light_off_when_done'];
const LEVEL_OF: Record<string, string> = { spaghetti_detect: 'spaghetti_level', bed_check: 'bed_check_level', tangle_detect: 'tangle_level' };
const dialogPrefs = computed(() => DIALOG_PREFS.filter(has));
const prefLabel = (k: string) => k === 'tangle_detect' ? t('setup.airPrinting') : tMaybe(`pref.${k}`, D.labels[k] || k);
const levelOptions = (k: string) => (D.levels?.[k] ?? []).map(v => ({ value: v, label: tMaybe(`level.${v}`, v) }));
const flowHeads = computed({ get: () => (prefs.flow_calibrate_heads as number[] | undefined) ?? [],
  set: v => { prefs.flow_calibrate_heads = [...v].sort(); } });
function toggleFlowHead(i: number, on: boolean) { flowHeads.value = on ? [...new Set([...flowHeads.value, i])] : flowHeads.value.filter(x => x !== i); }

const purOptions = computed(() => ['auto', 'strong', 'weak', 'keep-warm', 'off'].map(v => ({ value: v, label: t(`purifier.${v}` as any) })));
const coverMode = computed(() => purifier.value === 'auto' ? D.auto_purifier : purifier.value);
const recirculating = computed(() => coverMode.value === 'keep-warm');
const FAN_AUTO = 60;   // u1.COVER_FAN_DEFAULT: Snapmaker's start G-code speed
// Auto / Off / a set speed per fan, kept as its own choice (a set speed of exactly 60 % stays "Set"): Auto sends
// Snapmaker's default speed, Off sends 0.
const startMode = (k: string) => prefs[k] === 0 ? 'off' : prefs[k] === FAN_AUTO ? 'auto' : 'set';
const exhaustMode = ref(startMode('exhaust_fan')), innerMode = ref(startMode('inner_fan'));
function followMode(k: string, mode: { value: string }) {
  watch(() => mode.value, v => { prefs[k] = v === 'off' ? 0 : v === 'auto' ? FAN_AUTO : (prefs[k] === 0 || prefs[k] === FAN_AUTO ? 50 : prefs[k]); });
}
followMode('exhaust_fan', exhaustMode);
followMode('inner_fan', innerMode);
const fanModes = computed(() => [{ value: 'auto', label: t('setup.fan.auto') }, { value: 'off', label: t('setup.fan.off') }, { value: 'set', label: t('setup.fan.set') }]);
const showExhaust = computed(() => has('exhaust_fan') && ['strong', 'weak', 'keep-warm'].includes(coverMode.value));
const showInner = computed(() => has('inner_fan') && recirculating.value);

// ---------------------------------------------------------------- job facts
const meta1 = computed(() => [D.job.time, D.job.weight !== '' && D.job.weight != null ? t('setup.grams', { g: D.job.weight }) : ''].filter(Boolean).join(' · '));
const meta2 = computed(() => [D.job.layers ? tn('setup.layers', Number(D.job.layers)) : '', D.job.tool_changes != null ? tn('setup.toolChanges', D.job.tool_changes) : '']
  .filter(Boolean).join(' · '));

// ---------------------------------------------------------------- refresh, auto mapping, send
const editing = ref(false);
let autoNext = false;
const refresh = () => { clock.value = Date.now(); bridge.post({ refresh: true }); };
function autoMap() { autoNext = true; refresh(); }
function send() {
  clock.value = Date.now();
  const delay = startDelay(clock.value);
  if (!canSend.value || delay === null) return;
  sent.value = true;
  const out: Record<string, Pref> = { ...prefs };
  if (recirculating.value) delete out.exhaust_fan;   // the plugin drops it too (u1.exhaust_blocked)
  // shown_busy: the options were shown off and locked; the plugin then sends none and starts nothing, even if the U1
  // is free by the time it checks
  bridge.submit({ map: { ...map }, prefs: out, purifier: purifier.value, acknowledged: warnings.value.map(w => w.id), remember: remember.value, shown_busy: busy.value,
    stored_pa: !!paText.value && storedPa.value, ...(delay ? { schedule: { mode: startWhen.value, delay_s: delay, ...(ownSchedule.value && preheatOn.value ? { preheat: { bed: +preheatBed.value, lead_min: +preheatLead.value } } : {}) } } : {}), ...(printers.length ? { printer: printerIndex.value } : {}),
    ...(D.experimental ? { experimental: { swapless: !multiace.value && swapless.value, inpart: !multiace.value && inpart.value } } : {}) });
}
const cancel = () => { if (!sent.value) bridge.submit({ cancelled: true }); };
const openSettings = () => bridge.post({ open_settings: true });
// One overflow by the printer name: the print preferences dialog and the plugin's own settings (on the tab).
const menu = ref<InstanceType<typeof OuiMenu> | null>(null);
const menuItems = (): OuiMenuItem[] => [
  ...(dialogPrefs.value.length ? [{ label: t('setup.prefsButton'), icon: settingsIcon, id: 'prefs', disabled: busy.value || sent.value, run: () => { prefsOpen.value = true; } }] : []),
  { label: t('setup.pluginSettings'), icon: wrench, id: 'plugin-settings', run: openSettings }];

// Escape cancels the print setup only when nothing open took it first: listened in the bubble phase, so a menu or
// overlay that handles its own Escape (preventDefault) closes alone (U1-015).
function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && !e.defaultPrevented && !document.querySelector('[data-oui-overlay], .oui-dialog, .oui-menu')) cancel();
}
let timer = 0;
onMounted(() => {
  bridge.attach();
  bridge.onMessage(m => {   // live toolheads: a spool changed on the touchscreen or in Heads settings shows up here
    if (m && 'preview' in m) { topView.value = m.preview && typeof m.preview === 'object' ? m.preview : null; topPending.value = false; }
    if (m && 'experimental' in m && (m.trial ?? 0) === trialId) { trial.value = m.experimental && typeof m.experimental === 'object' ? m.experimental : null; trialPending.value = false; }
    if (m && typeof m.printer_index === 'number') { printerIndex.value = m.printer_index; switching.value = false; autoNext = false; }
    if (m && m.printer_offline === printerIndex.value) offline.value = true;
    if (!m || !Array.isArray(m.heads) || (typeof m.printer === 'number' && m.printer !== printerIndex.value)) return;
    heads.value = m.heads;
    aceAdvice.value = Array.isArray(m.ace_advice) ? m.ace_advice as AceAdvice[] : [];
    switching.value = offline.value = false;
    if (typeof m.busy === 'boolean') busy.value = m.busy;
    if (Array.isArray(m.doing)) doing.value = m.doing;
    if (m.spools && typeof m.spools === 'object') spools.value = m.spools;
    if (Array.isArray(m.tags)) tags.value = m.tags;
    if (m.kinds && typeof m.kinds === 'object') kinds.value = m.kinds as MaterialKinds;
    if (typeof m.multiace === 'boolean') multiace.value = m.multiace;
    if (m.pa && typeof m.pa === 'object') pa.value = m.pa;
    if (m.prefs && typeof m.prefs === 'object') {   // keep the choices made for options both printers offer
      offered.value = m.prefs;
      for (const k of Object.keys(prefs)) if (!(k in m.prefs)) delete prefs[k];
      for (const [k, v] of Object.entries(m.prefs)) if (!(k in prefs)) prefs[k] = v as Pref;
    }
    for (const [f, h] of Object.entries(m.map || {})) if (autoNext || !touched.has(f)) map[f] = h as number;
    if (autoNext) { touched.clear(); autoNext = false; }
  });
  document.addEventListener('keydown', onKey);
  bridge.post({ ready: true });
  timer = window.setInterval(refresh, 3000);
});
onBeforeUnmount(() => { clearInterval(timer); document.removeEventListener('keydown', onKey); });
</script>

<template>
  <main class="oui-page su">
    <header class="su-head">
      <OuiThumb :src="D.job.thumbnail ? 'data:image/png;base64,' + D.job.thumbnail : null" :alt="t('setup.thumb')" :size="76" :icon="printer" />
      <div class="su-job">
        <h1 class="su-job-name">{{ D.job.name || t('setup.title') }}</h1>
        <p class="su-meta oui-num" data-test="job-meta">{{ meta1 }}</p>
        <p class="oui-meta oui-num" data-test="job-meta2">{{ meta2 }}</p>
      </div>
      <div class="su-printer" data-test="printer">
        <p class="su-printer-name"><span v-if="shownPrinter">{{ shownPrinter.name }}</span>
          <Button size="small" text severity="secondary" :aria-label="t('setup.menu')" :title="t('setup.menu')" aria-haspopup="menu" data-test="menu"
                  @click="menu?.open($event, menuItems())"><template #icon><OuiIcon :icon="more" :size="16" /></template></Button></p>
        <p v-if="shownPrinter" class="oui-meta oui-num su-printer-line">{{ shownPrinter.address }}
          <OuiStatus :state="offline ? 'offline' : busy || switching ? 'busy' : 'ok'" variant="plain" role="status">{{ offline ? t('status.state.offline') : switching ? t('target.connecting') : busy ? t('bar.busy') : t('setup.ready') }}</OuiStatus></p>
      </div>
    </header>

    <OuiBanner v-if="busy" id="su-busy" tone="warn" :title="busyWhat ? `${t('setup.busyTitle')}: ${busyWhat}` : t('setup.busyTitle')" data-test="busy">{{ busyRefused ? t('setup.busyRefused') : t('setup.busyText') }}</OuiBanner>

    <div v-if="multiace">
      <OuiBanner tone="info" :title="t('setup.aceTitle')" data-test="multiace">{{ t('setup.aceText') }}</OuiBanner>
      <ul v-if="!switching && !offline && aceAdvice.length" data-test="ace-advice">
        <li v-for="hint in aceAdvice" :key="hint.filament">
          {{ t('setup.aceHint', { f: hint.filament + 1, u: hint.unit_name || ("ACE " + (hint.unit + 1)), s: hint.slot + 1, h: hint.head + 1 }) }}
        </li>
      </ul>
    </div>
    <section v-else class="su-map" aria-labelledby="su-map-h">
      <h2 id="su-map-h" class="su-section">{{ t('setup.mappingTitle') }}</h2>
      <div class="su-body">
        <ul class="su-cards" role="list">
          <li v-for="f in D.filaments" :key="f.index">
            <button type="button" class="su-card" :data-f="f.index" :data-t="map[String(f.index)]" :disabled="sent" aria-haspopup="dialog"
                    :aria-label="t('setup.cardLabel', { f: f.index + 1, type: f.type, n: map[String(f.index)] + 1,
                                   loaded: headOf(f)?.loaded ? headOf(f)!.type : headName(headOf(f)) || t('setup.empty') }) + (warnFor(f) ? '. ' + warnText(warnFor(f)!) : '')
                                   + (colourHint(f) ? '. ' + t('setup.colourDiffers', { f: f.index + 1, n: map[String(f.index)] + 1 }) : '')"
                    @click="openPicker($event, f)">
              <!-- The project filament's colour is a 4 px strip, as on every slot card; the card itself is neutral. -->
              <span class="oui-slot-strip su-card-strip" :data-unknown="!f.colour || undefined" :style="f.colour ? { background: f.colour } : undefined" aria-hidden="true" />
              <span class="su-card-top">
                <strong class="su-card-title">{{ t('setup.cardTitle', { f: f.index + 1, type: f.type }) }}</strong>
                <span v-if="f.weight" class="su-card-g oui-num">{{ t('setup.grams', { g: f.weight }) }}</span></span>
              <HeadPicture :strand="headColour(map[String(f.index)])" />
              <span class="su-card-foot">
                <OuiSpool :color="headColour(map[String(f.index)])" :colors="headMulti(map[String(f.index)])" :fraction="headFill(map[String(f.index)])" :size="32" />
                <span class="su-card-id"><span class="oui-strong">{{ t('setup.head', { n: map[String(f.index)] + 1 }) }}
                  <OuiIcon :icon="chevronDown" :size="14" class="su-card-chev" />
                  <OuiIcon v-if="warnFor(f) || colourHint(f)" :icon="warning" :size="14" class="su-warn-ico" data-test="card-warn" /></span>
                  <span class="oui-meta"><em v-if="!present(headOf(f))" class="su-empty">{{ t('setup.empty') }}</em>
                    <template v-else>{{ headName(headOf(f)) }}</template></span>
                  <span v-if="spoolOf(map[String(f.index)])" class="oui-meta su-spool" data-test="spool">{{ spoolOf(map[String(f.index)])!.name }}</span></span>
              </span>
              <!-- The colour the project asked for next to the one in the head, each named, so it never rests on colour alone. -->
              <span v-if="colourHint(f)" class="su-mismatch" data-tone="warn" data-test="colour-hint">
                <span class="su-mismatch-title"><OuiIcon :icon="warning" :size="14" />{{ t('setup.colourMismatch') }}</span>
                <span class="su-mismatch-pair"><span class="su-mismatch-side" data-test="hint-project"><OuiSwatch :color="f.colour" :size="14" />{{ t('setup.colourProject') }}</span>
                  <span aria-hidden="true">→</span>
                  <span class="su-mismatch-side" data-test="hint-loaded"><OuiSwatch :color="headColour(map[String(f.index)])" :colors="headMulti(map[String(f.index)])" :size="14" />{{ t('setup.colourLoaded') }}</span></span>
              </span>
            </button>
          </li>
        </ul>
        <TopView v-if="topView" :view="topView" :colours="toolColours" :label="t('setup.preview')" data-test="preview" />
        <div v-else-if="topPending" class="tv tv-wait" role="status" :aria-label="t('setup.preview')" aria-busy="true" data-test="preview-wait" />
      </div>
      <div class="su-tools">
        <Button size="small" severity="secondary" :label="t('setup.refresh')" data-test="refresh" :disabled="sent" @click="refresh"><template #icon><OuiIcon :icon="refreshIcon" :size="14" /></template></Button>
        <Button size="small" severity="secondary" :label="t('setup.autoMap')" data-test="automap" :disabled="sent" @click="autoMap"><template #icon><OuiIcon :icon="target" :size="14" /></template></Button>
        <Button size="small" severity="secondary" :label="t('setup.headsSettings')" data-test="heads" :aria-expanded="editing" aria-controls="su-heads-edit"
                :disabled="sent" @click="editing = !editing"><template #icon><OuiIcon :icon="wrench" :size="14" /></template></Button>
      </div>
      <div id="su-heads-edit"><HeadsSettings v-if="editing && !switching" :key="printerIndex" :heads="heads" :tags="tags" :disabled="busy || sent" /></div>
    </section>

    <section v-if="warnings.length" class="oui-stack su-warn" aria-labelledby="su-w">
      <h2 id="su-w" class="oui-sr">{{ t('setup.warnings') }}</h2>
      <div role="alert" class="u1-live"><OuiBanner v-for="w in warnings" :key="w.id" role="none" tone="warn" :title="warnText(w)" /></div>
      <p v-if="ackReset" class="u1-note" data-tone="warn" role="status">{{ t('setup.ackReset') }}</p>
      <label class="su-check" for="su-ack"><Checkbox v-model="acked" input-id="su-ack" binary data-test="ack" />{{ t('setup.ack') }}</label>
    </section>

    <!-- A busy U1 takes none of these, and the file keeps none of them: never shown ticked then. prefs keeps the
         saved choice, so it shows again once the U1 is idle. -->
    <section class="su-opts" :aria-label="t('setup.options')">
      <label v-if="has('bed_level')" class="su-check" for="su-p-bed_level"><Checkbox :model-value="!busy && !!prefs.bed_level" input-id="su-p-bed_level" binary :disabled="busy || sent" @update:model-value="v => (prefs.bed_level = v)" />{{ prefLabel('bed_level') }}</label>
      <span v-if="has('flow_calibrate')" class="su-check">
        <label class="su-check" for="su-p-flow_calibrate"><Checkbox :model-value="!busy && !!prefs.flow_calibrate" input-id="su-p-flow_calibrate" binary :disabled="busy || sent" @update:model-value="v => (prefs.flow_calibrate = v)" />{{ t('setup.flow') }}</label>
        <Button v-if="has('flow_calibrate_heads')" size="small" text severity="secondary" :aria-label="t('setup.flowMore')" data-test="flow-more" class="su-value"
                :disabled="busy || sent || !prefs.flow_calibrate" aria-haspopup="dialog" @click="flowPop?.toggle($event)">{{ t('setup.flowHeads') }}<OuiIcon :icon="chevronDown" :size="14" /></Button>
      </span>
      <label v-if="has('time_lapse_camera')" class="su-check" for="su-p-time_lapse_camera"><Checkbox :model-value="!busy && !!prefs.time_lapse_camera" input-id="su-p-time_lapse_camera" binary :disabled="busy || sent" @update:model-value="v => (prefs.time_lapse_camera = v)" />{{ prefLabel('time_lapse_camera') }}</label>
      <label v-if="paText" class="su-check" for="su-pa"><Checkbox v-model="storedPa" input-id="su-pa" binary :disabled="lockFile" data-test="stored-pa" />{{ t('setup.storedPa', { list: paText }) }}</label>
      <span class="oui-spacer" />
      <span class="su-check">{{ t('setup.cover') }}
        <Button size="small" text severity="secondary" :aria-label="t('setup.coverMore', { mode: t(`purifier.${purifier}` as any) })" class="su-value"
                data-test="cover-more" :disabled="lockFile" aria-haspopup="dialog" @click="coverPop?.toggle($event)">{{ t(`purifier.${purifier}` as any) }}<OuiIcon :icon="chevronDown" :size="14" /></Button></span>
    </section>
    <!-- GitHub #244: these run on the U1 when a print starts; the top cover and stored PA go into the file, so they stay on -->
    <p v-if="busy && !sent && !multiace && !busyRefused" class="u1-note" data-test="busy-options">{{ t('setup.busyOptions') }}</p>

    <ExperimentalCard v-if="showTrial && kinds" v-model:swapless="swapless" v-model:inpart="inpart" :trial="trial" :pending="trialPending"
                      :kinds="kinds" :map="map" :disabled="sent" />

    <div v-if="!multiace" class="su-start" data-test="start">
      <div class="su-start-row">
        <span id="su-start-l" class="oui-strong">{{ t('setup.start') }}</span>
        <SelectButton v-model="startWhen" :options="startOptions" option-label="label" option-value="value" :allow-empty="false" size="small"
                      :disabled="busy || lockFile" aria-labelledby="su-start-l" data-test="start-when" />
        <input v-if="scheduling && startWhen === 'at'" v-model="startAt" type="datetime-local" class="su-input" :min="localStamp(clock)" :disabled="sent"
               :aria-label="t('setup.start.at')" :aria-invalid="startBad || undefined" data-test="start-at" />
        <template v-else-if="scheduling">
          <label class="su-check"><input v-model="startHours" type="number" min="0" max="72" step="1" class="su-input su-num" :disabled="sent"
                                        :aria-invalid="startBad || undefined" data-test="start-hours" />{{ t('setup.start.hours') }}</label>
          <label class="su-check"><input v-model="startMinutes" type="number" min="0" max="59" step="1" class="su-input su-num" :disabled="sent"
                                        :aria-invalid="startBad || undefined" data-test="start-minutes" />{{ t('setup.start.minutes') }}</label>
        </template>
      </div>
      <p v-if="scheduling" class="u1-note" data-test="start-hint">{{ t(ownSchedule ? 'w7.setup.ownHint' : 'setup.start.hint') }}</p>
      <div v-if="scheduling && ownSchedule" class="su-start-row" data-test="start-preheat">
        <label class="su-check"><input v-model="preheatOn" type="checkbox" :disabled="sent" />{{ t('w7.setup.preheat') }}</label>
        <template v-if="preheatOn">
          <label class="su-check"><input v-model="preheatBed" type="number" min="30" max="110" step="1" class="su-input su-num" :disabled="sent" :aria-invalid="preheatBad || undefined" data-test="preheat-bed" />°C</label>
          <label class="su-check"><input v-model="preheatLead" type="number" min="1" max="120" step="1" class="su-input su-num" :disabled="sent" :aria-invalid="preheatBad || undefined" data-test="preheat-lead" />{{ t('w7.setup.minBefore') }}</label>
        </template>
      </div>
    </div>

    <div class="su-send">
      <label class="su-check su-remember" for="su-remember"><Checkbox v-model="remember" input-id="su-remember" binary data-test="remember" aria-describedby="su-remember-hint" />
        <span>{{ t('setup.remember') }} <span id="su-remember-hint" class="oui-meta su-remember-hint">{{ t('setup.rememberHint') }}</span></span></label>
      <p v-if="why" id="su-why" class="u1-note" data-tone="warn">{{ why }}</p>
      <OuiStatus v-if="sent" state="busy" role="status">{{ t('setup.sending') }}</OuiStatus>
      <div class="su-actions">
        <OuiPrinterSelect :model-value="printerIndex" :printers="printers" :disabled="sent" data-test="printer-pick"
                          @update:model-value="pickPrinter(Number($event))" />
        <Button severity="secondary" :label="t('setup.dontSend')" data-test="cancel" :disabled="sent" @click="cancel" />
        <Button class="su-apply" :severity="warnings.length ? 'warn' : undefined" :disabled="!canSend" :aria-describedby="sendWhy" data-test="send"
                :label="warnings.length ? tn('setup.sendWarn', warnings.length) : t('setup.apply')" @click="send" />
      </div>
    </div>
    <OuiMenu ref="menu" />
  </main>

  <Popover ref="picker">
    <div v-if="picking" :key="picking.index" :ref="focusPicker" class="su-pick" role="radiogroup" :aria-label="t('setup.pickHead', { n: picking.index + 1 })">
      <p class="oui-strong">{{ t('setup.pickHead', { n: picking.index + 1 }) }}</p>
      <button v-for="h in heads" :key="h.index" type="button" role="radio" class="su-pick-head" :aria-checked="map[String(picking.index)] === h.index"
              :data-pick="h.index" @click="pick(h.index)">
        <span class="oui-slot-badge oui-num" :data-tool="h.index + 1">T{{ h.index + 1 }}</span>
        <!-- A colour chip, not the spool: picking a head is matching colours, and a head without a Spoolman spool would draw a colourless bare reel. -->
        <OuiSwatch :color="headColour(h.index)" :colors="headMulti(h.index)" :size="16" />
        <span class="su-pick-text"><span class="oui-strong"><em v-if="!present(h)" class="su-empty">{{ t('setup.empty') }}</em><template v-else>{{ headName(h) }}</template></span>
          <span v-if="spoolOf(h.index)" class="oui-meta">{{ spoolOf(h.index)!.name }}</span></span>
        <OuiIcon v-if="h.loaded && family(h.type) !== family(picking.type)" :icon="warning" :size="14" class="su-warn-ico" :title="t('setup.otherMaterial')" />
      </button>
    </div>
  </Popover>

  <Popover ref="flowPop">
    <fieldset class="su-pop">
      <legend class="oui-strong">{{ prefLabel('flow_calibrate_heads') }}</legend>
      <label v-for="h in heads" :key="h.index" class="su-check" :for="`su-fh-${h.index}`">
        <Checkbox :model-value="flowHeads.includes(h.index)" :input-id="`su-fh-${h.index}`" binary @update:model-value="v => toggleFlowHead(h.index, v)" />T{{ h.index + 1 }}</label>
      <p v-if="!flowHeads.length" class="oui-meta">{{ t('setup.flowNone') }}</p>
    </fieldset>
  </Popover>

  <Popover ref="coverPop">
    <div class="su-pop" data-test="cover-pop">
      <label class="oui-strong" for="su-cover">{{ t('setup.coverMode') }}</label>
      <Select v-model="purifier" input-id="su-cover" :options="purOptions" option-label="label" option-value="value" />
      <p class="oui-meta">{{ t('setup.autoPicks', { mode: t(`purifier.${D.auto_purifier}` as any) }) }}</p>
      <template v-if="showExhaust">
        <p id="su-fan-ex" class="oui-strong">{{ prefLabel('exhaust_fan') }}</p>
        <template v-if="recirculating"><p class="u1-note" data-tone="warn" data-test="exhaust-blocked">{{ t('fan.exhaustBlocked') }}</p></template>
        <template v-else>
          <SelectButton v-model="exhaustMode" :options="fanModes" option-label="label" option-value="value" :allow-empty="false" aria-labelledby="su-fan-ex" data-test="exhaust-mode" />
          <span v-if="exhaustMode === 'set'" class="su-slider"><Slider v-model="prefs.exhaust_fan as number" :min="1" :max="100" aria-labelledby="su-fan-ex" class="su-slider-bar" />
            <span class="oui-num">{{ prefs.exhaust_fan }} %</span></span>
        </template>
      </template>
      <template v-if="showInner">
        <p id="su-fan-in" class="oui-strong">{{ prefLabel('inner_fan') }}</p>
        <SelectButton v-model="innerMode" :options="fanModes" option-label="label" option-value="value" :allow-empty="false" aria-labelledby="su-fan-in" data-test="inner-mode" />
        <span v-if="innerMode === 'set'" class="su-slider"><Slider v-model="prefs.inner_fan as number" :min="1" :max="100" aria-labelledby="su-fan-in" class="su-slider-bar" />
          <span class="oui-num">{{ prefs.inner_fan }} %</span></span>
      </template>
      <p v-if="showExhaust || showInner" class="oui-meta">{{ t('setup.fanAutoHint', { n: FAN_AUTO }) }}</p>
    </div>
  </Popover>

  <Dialog v-model:visible="prefsOpen" modal :header="t('setup.prefsButton')" class="su-dialog" :draggable="false">
    <div class="su-prefs" data-test="prefs-dialog">
      <div v-for="k in dialogPrefs" :key="k" class="su-pref" :data-pref="k">
        <label class="su-pref-label" :for="`su-d-${k}`">{{ prefLabel(k) }}</label>
        <ToggleSwitch v-model="prefs[k] as boolean" :input-id="`su-d-${k}`" />
        <SelectButton v-if="LEVEL_OF[k] && has(LEVEL_OF[k])" v-model="prefs[LEVEL_OF[k]]" :options="levelOptions(LEVEL_OF[k])" option-label="label" option-value="value"
                      :allow-empty="false" :disabled="!prefs[k]" :aria-label="t('setup.sensitivity', { name: prefLabel(k) })" class="su-level" :data-level="LEVEL_OF[k]" />
      </div>
    </div>
    <template #footer><Button :label="t('common.close')" @click="prefsOpen = false" /></template>
  </Dialog>
  <ConfirmDialog />
</template>

<style>
.su { max-width: 980px; margin: 0 auto; gap: var(--oui-s4); }
.su-head { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: var(--oui-s4); align-items: center; }
.su-job { display: grid; gap: 2px; min-width: 0; }
.su-job-name { font-size: var(--oui-text-xl); line-height: 1.2; font-weight: 700; overflow-wrap: anywhere; }
.su-meta { font-size: var(--oui-text-md, 1rem); }
.su-printer { display: grid; justify-items: end; gap: 4px; text-align: end; }
.su-printer-name { display: inline-flex; align-items: center; gap: 4px; font-weight: 700; font-size: var(--oui-text-lg); }
.su-printer-line { display: inline-flex; align-items: center; gap: var(--oui-s2); }
.su-section { font-size: var(--oui-text-sm); font-weight: 700; letter-spacing: .12em; text-transform: uppercase; color: var(--oui-muted); text-align: center; margin-bottom: var(--oui-s3); }
.su-body { display: flex; gap: var(--oui-s4); align-items: flex-start; }
.su-cards { list-style: none; margin: 0; padding: 0; flex: 1; display: grid; gap: var(--oui-s3); grid-template-columns: repeat(auto-fill, minmax(168px, 1fr)); }
.su-cards > li { display: grid; }
.su-card { all: unset; box-sizing: border-box; display: grid; justify-items: center; align-content: start; gap: var(--oui-s2); width: 100%; height: 100%; padding: var(--oui-s2) var(--oui-s2) var(--oui-s3); cursor: pointer;
  border-radius: var(--oui-radius-lg); background: var(--oui-surface); box-shadow: inset 0 0 0 1px var(--oui-border), var(--oui-shadow-panel); }
.su-card:hover:not(:disabled) { box-shadow: inset 0 0 0 2px var(--oui-primary-mark), var(--oui-shadow-panel); }
.su-card-chev { color: var(--oui-muted); vertical-align: -2px; }
.su-card:hover:not(:disabled) .su-card-chev, .su-card:focus-visible .su-card-chev { color: var(--oui-primary-mark); }
.su-card:focus-visible { outline: 2px solid var(--oui-primary-mark); outline-offset: 2px; }
.su-card:disabled { cursor: default; opacity: .75; }
.su-card-strip { justify-self: stretch; margin: 0; }
.su-card-top { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 6px; width: 100%; box-sizing: border-box; padding: 0 var(--oui-s2); font-size: var(--oui-text-lg); }
.su-card-g { color: var(--oui-muted); }
.su-card-g { margin-inline-start: auto; font-size: var(--oui-text-sm); white-space: nowrap; }
.su-card-foot { display: flex; align-items: center; gap: var(--oui-s2); width: 100%; padding-inline: var(--oui-s2); box-sizing: border-box; }
.su-card-id { display: grid; min-width: 0; }
.su-card-id > * { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.su-warn-ico { color: var(--oui-warning); vertical-align: -2px; }
.su-empty { font-style: normal; text-decoration: underline dotted; }
.su-card-title { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.su-card-id > .oui-strong { display: inline-flex; align-items: center; gap: 4px; }
.su-value.oui-btn { gap: 4px; }
.su-mismatch { display: grid; justify-items: center; gap: 4px; width: 100%; box-sizing: border-box; padding: 6px var(--oui-s2); border-radius: var(--oui-radius); font-size: var(--oui-text-sm);
  background: var(--oui-tone-soft); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--oui-tone) 45%, transparent); }
.su-mismatch-title { display: inline-flex; align-items: center; gap: 4px; font-weight: 600; color: var(--oui-tone); }
.su-mismatch-pair { display: inline-flex; flex-wrap: wrap; justify-content: center; align-items: center; gap: 4px 6px; }
.su-mismatch-side { display: inline-flex; align-items: center; gap: 4px; }
.su-tools { display: flex; flex-wrap: wrap; justify-content: center; gap: var(--oui-s2); margin-top: var(--oui-s3); }
#su-heads-edit:not(:empty) { margin-top: var(--oui-s3); }
.su-opts { display: flex; flex-wrap: wrap; align-items: center; gap: var(--oui-s2) var(--oui-s4); padding-top: var(--oui-s3); border-top: 1px solid var(--oui-border); }
.su-check { display: inline-flex; align-items: center; gap: var(--oui-s2); }
.su-send { display: grid; justify-items: center; gap: var(--oui-s2); }
.su-start { display: grid; gap: var(--oui-s2); }
.su-start-row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--oui-s2) var(--oui-s3); }
.su-input { box-sizing: border-box; font: inherit; color: var(--oui-text); background: var(--oui-inset); border: 1px solid var(--oui-border); border-radius: var(--oui-radius); padding: 3px 8px; }
.su-input:focus-visible { outline: 2px solid var(--oui-primary-mark); outline-offset: 2px; }
.su-input[aria-invalid="true"] { border-color: var(--oui-danger); }
.su-num { width: 5rem; }
.su-remember { justify-self: start; font-weight: 600; }
.su-remember-hint { display: block; font-weight: 400; }
.su-actions { display: flex; flex-wrap: wrap; gap: var(--oui-s2); justify-content: center; }
.su-apply.oui-btn { min-width: 14rem; font-size: 1.125rem; padding: 0.625rem 0.875rem; }
.su-pick { display: grid; gap: 4px; min-width: 15rem; }
.su-pick-head { all: unset; box-sizing: border-box; display: flex; align-items: center; gap: var(--oui-s2); padding: 6px 8px; border-radius: var(--oui-radius); cursor: pointer; }
.su-pick-head:hover, .su-pick-head[aria-checked="true"] { background: var(--oui-primary-soft); }
.su-pick-head:focus-visible { outline: 2px solid var(--oui-primary-mark); }
.su-pick-text { display: grid; flex: 1; min-width: 0; }
.su-pop { display: grid; gap: var(--oui-s2); min-width: 15rem; border: 0; margin: 0; padding: 0; }
.su-slider { display: flex; align-items: center; gap: var(--oui-s3); }
.su-slider-bar { flex: 1; }
.su-prefs { display: grid; gap: var(--oui-s2); min-width: min(28rem, 80vw); }
.su-pref { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: var(--oui-s2); align-items: center; padding-block: var(--oui-s2); border-bottom: 1px solid var(--oui-border); }
.su-level { grid-column: 1 / -1; }
.tv-wait { background: linear-gradient(100deg, var(--oui-inset) 30%, var(--oui-border) 50%, var(--oui-inset) 70%) 0 0 / 300% 100%; animation: tv-wait 1.4s linear infinite; }
@keyframes tv-wait { from { background-position: 100% 0; } to { background-position: -50% 0; } }
@media (prefers-reduced-motion: reduce) { .tv-wait { animation: none; } }
@container oui-page (max-width: 640px) {
  .su-head { grid-template-columns: auto minmax(0, 1fr); }
  .su-printer { grid-column: 1 / -1; justify-items: start; text-align: start; }
  .su-body { flex-direction: column; align-items: stretch; }
  .su-body > .tv { align-self: center; }
  .su-cards { grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); }
}
/* 600 to 1000 px: two by two, never three and an orphan (after the narrow rule so it wins down to 600). */
@media (min-width: 600px) and (max-width: 1000px) { .su-cards { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>

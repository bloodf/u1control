<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import SelectButton from '@orca-plugins/ui-foundation/src/ui/SelectButton.vue';
import Checkbox from '@orca-plugins/ui-foundation/src/ui/Checkbox.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiBanner, OuiDisclosure, OuiEmpty, OuiFormRow, OuiFormSection, OuiIcon, OuiPrinterList, OuiRequirement, OuiRequirementList, OuiSettingsPages, OuiStatus, type OuiSettingsSection } from '@orca-plugins/ui-foundation/src/components';
import { chart, circleCheck, clipboard, drop, external, grid, info, languages, plug, power, printer, refresh, save as saveIcon, settings as settingsIcon, shieldCheck, target, wrench, zap } from '@orca-plugins/ui-foundation/src/icons';
import { themePref, setThemePref, type ThemePref } from '../core/theme';
import FirmwareCard from './FirmwareCard.vue';
import HealthCard from './HealthCard.vue';
import CalibrationCard from './CalibrationCard.vue';
import AiDetectCard from './AiDetectCard.vue';
import FoundPrinters from './FoundPrinters.vue';
import AiControl from './AiControl.vue';
import CloudSettings from './CloudSettings.vue';
import ExperimentalSettings from './ExperimentalSettings.vue';
import { message } from '../core/tracker';
import { s, run, tracker, controlsOff, busy, printerName, targetKnown, loadRequirements, checkRequirements } from '../app/store';
import { useSnapBack } from '../core/snapback';
import { config, form, dirty, saving, save, discard, valueOf } from '../app/settings';
import { ask } from '../core/dialog';
import { t, tMaybe, langPref, setLangPref, autoLocale, fmt, clockPref, setClockPref } from '../core/i18n';
import type { ClockPref } from '../core/i18n-core';
import { LOCALES } from '../core/i18n-core';
import type { Automation, Requirement } from '../app/types';
import type { LangPref } from '../core/i18n-core';
import { boot } from '../core/boot';
import * as bridge from '../core/bridge';
import { deviceTab } from '../core/host';
import { openUrl } from '../app/links';

// Settings > Connection: how often the page re-reads Spoolman (stored by the plugin as spoolman_refresh_s; 0 = off).
const REFRESH = computed(() => [0, 10, 15, 30, 60, 120, 300].map(n => ({ value: n, label: n ? t('sm.refreshOption', { n }) : t('sm.refreshOff') })));
function setRefresh(n: number) { bridge.post({ type: 'spoolman_refresh', value: n }); }

// Settings > Printers: each change is sent at once ({type: 'printers'}); keys come back masked and stay as stored.
interface Saved { name: string; host: string; api_key: string }
const saved = computed<Saved[]>(() => config.value?.settings.printers ?? []);
// extra: the Edit form's API key opens masked ("••••" keeps the stored key; emptied, it is removed)
const rows = computed(() => saved.value.map(p => ({ id: p.host, name: p.name, address: p.host, extra: { api_key: p.api_key } })));
const inUse = computed(() => config.value?.settings.printer_choices?.find((c: { active: boolean }) => c.active)?.address);
const defaultPrinter = computed(() => {
  const st = config.value?.settings ?? {};
  const name = st.printer_name || 'Snapmaker U1';
  return st.host ? t('conn.defaultHost', { name, address: st.host }) : t('conn.defaultPreset', { name });
});
const setPrinters = (value: Saved[]) => bridge.post({ type: 'printers', value });
// Settings > General > Setup guide: the start wizard again, in a window of OrcaSlicer's (a toast when it already is).
const opening = ref(false);
async function openGuide() {
  opening.value = true;
  try {
    if (!(await bridge.request({ type: 'open_wizard' }))?.opened) tracker.notify('info', t('guide.alreadyOpen'));
  } catch (err) {
    tracker.notify('error', message(err));
  } finally {
    opening.value = false;
  }
}
function addPrinter(e: { name: string; address: string; api_key?: unknown }) {
  setPrinters([...saved.value, { name: e.name, host: e.address, api_key: String(e.api_key ?? '').trim() }]);
}
// Edit: name, address and key of one printer, saved by the plugin (it keeps the key, moves the printer in use and its
// Spoolman links); what it refuses is said in a toast.
async function editPrinter(e: { id: string; name: string; address: string; api_key?: unknown }) {
  try {
    await bridge.request({ type: 'printer_edit', host: e.id, name: e.name, address: e.address, api_key: e.api_key == null ? null : String(e.api_key) });
  } catch (err) {
    tracker.notify('error', message(err));
  }
}
// The same address check as the plugin's (settings.valid_address): a host name or IP, an optional :port (1-65535) and
// http(s)://; with the scheme, a reverse proxy's path prefix too.
const ADDRESS = /^(https?:\/\/)?(\[[0-9a-f:.]+\]|[a-z0-9]([a-z0-9.-]*[a-z0-9])?)(?::(\d{1,5}))?(\/[a-z0-9._~%\/-]*)?$/i;
const validAddress = (a: string) => { const m = ADDRESS.exec(a.trim().replace(/^"|"$/g, '')); return !!m && (!m[4] || (+m[4] >= 1 && +m[4] <= 65535)) && (!!m[1] || !(m[5] ?? '').replace(/\//g, '')); };
const checkAddress = (e: { address: string }) => (validAddress(e.address) ? undefined : t('conn.addressBad'));
const externalActive = computed(() => config.value?.external_setup_active === true);
const externalSaved = computed(() => config.value?.settings.external_print_setup === true);
const externalSetup = computed(() => externalActive.value || externalSaved.value);
const autos = computed(() => (config.value?.automations ?? []).filter(a => !externalSetup.value || a.key !== 'auto_add_pipeline'));
const autoLabel = (a: Automation) => tMaybe(`auto.${a.key}`, a.label);
const choiceLabel = (v: unknown) => (typeof v === 'boolean' ? t(v ? 'mode.on' : 'mode.off') : tMaybe(`choice.${v}`, String(v)));
// The multiACE preflight's spool choices: shown and used in both modes, beside its switch (not Automagic steps).
const MULTIACE = [
  { key: 'multiace_select', label: 'auto.multiace_select', hint: 'autohelp.multiace_select', choices: ['auto', 'on_mismatch', 'manual'] },
  { key: 'multiace_tolerance', label: 'auto.multiace_tolerance', hint: 'autohelp.multiace_tolerance', choices: ['exact', 'near', 'material'] },
] as const;
const setDraft = (k: string, v: unknown) => { form.draft = { ...form.draft, [k]: v }; };
const showKey = ref(false);
const smInfo = computed(() => s.spoolsError || (s.spoolsLoaded
  ? (s.spoolsVia === 'moonraker' ? t('heads.source.printer', { n: s.spools.length }) : t('heads.source.direct', { n: s.spools.length })) : t('sm.notLoaded')));

// Unload when done is chosen per toolhead in the print setup pop-up, so it has no row here (it could never be changed).
const PREFS = ['bed_level', 'flow_calibrate', 'time_lapse_camera', 'auto_refill', 'refill_any_colour', 'tangle_detect', 'unload_when_done', 'light_off_when_done', 'spaghetti_detect', 'bed_check'];
const CAMERA = ['spaghetti_detect', 'bed_check'];   // shown only when the printer has DEFECT_DETECTION_CONFIG
const prefs = computed(() => Object.entries(s.status?.options ?? {}).filter(([k]) => k !== 'unload_when_done' && (!CAMERA.includes(k) || (s.status?.features ?? []).includes(k))));
const prefLabel = (k: string) => (PREFS.includes(k) ? t(`pref.${k}` as any) : k);
const prefSwitches = useSnapBack();
async function setPref(k: string, v: boolean) {
  const r = await run({ key: `pref:${k}`, label: t('act.prefs'), cmd: 'preferences', args: { prefs: { [k]: v } }, okText: t('ok.prefs') });
  if (!r.ok) prefSwitches.snap();
}

const CAL = [{ kind: 'bed_mesh', label: 'cal.bed_mesh', help: 'cal.meshHelp', icon: grid }, { kind: 'input_shaper', label: 'cal.input_shaper', help: 'cal.shaperHelp', icon: chart },
  { kind: 'flow', label: 'cal.flow', help: 'cal.flowHelp', icon: drop }] as const;
const calWhy = computed(() => controlsOff.value || (busy.value ? t('cal.busy') : ''));
// Why printer options and calibration are off is said once for the page (#heads-why).
const why = computed(() => (controlsOff.value || busy.value ? 'heads-why' : undefined));
async function calibrate(kind: string, name: string) {
  if (!await ask({ title: t('cal.title'), text: t('confirm.cal.text', { name, printer: printerName.value }), yes: t('confirm.cal.yes'), no: t('common.goBack') })) return;
  await run({ key: `cal:${kind}`, label: t('act.calibrate'), cmd: 'calibrate', args: { kind }, okText: t('ok.calibrate'), timeoutMs: 60000 });
}
// When the toolhead choice (U1 print setup) runs and when its pop-up opens: a print sent without asking is easy to
// mistake for a broken setup.
const pipe = computed(() => config.value?.pipeline ?? null);
// Current hosts send a boolean. Before 0.18 they sent auto/always/never.
const dialogRule = computed(() => { const v = config.value?.settings.print_dialog; return tMaybe(`ps.dialog.${v === true ? 'always' : v === false ? 'never' : v}`, ''); });
const modeOptions = computed(() => [{ value: 'automagic', label: t('mode.automagic'), icon: zap }, { value: 'expert', label: t('mode.expert'), icon: wrench }]);
const themeOptions = computed(() => (['auto', 'light', 'dark'] as const).map(value => ({ value, label: t(`theme.${value}`) })));
const clockOptions = computed(() => (['auto', '24', '12'] as const).map(value => ({ value, label: t(`clock.${value}`) })));
const langOptions = computed(() => [
  { value: 'auto', label: t('lang.auto', { current: t(`lang.${autoLocale.value}`) }) },
  ...LOCALES.map(value => ({ value, label: t(`lang.${value}`) }))]);
// Settings > Requirements: what some features need and the plugin can't install. The plugin's check
// (requirements.py, the "requirements" message) is the one source; each row is ui-foundation's OuiRequirement.
const EXT_URL = 'https://github.com/bloodf/ForgeU1';   // recommended; paxx12's Extended Firmware and stock work too
const AGENT_DOCS = 'https://github.com/bloodf/u1control/blob/main/docs/features.md#printer-agent';
const SPOOLMAN_URL = 'https://github.com/Donkie/Spoolman';
type ReqStatus = 'found' | 'missing' | 'checking' | 'unknown';
const FOUND = { ok: 'found', missing: 'missing', unknown: 'unknown' } as const;
// One chip vocabulary for every row; what was found (or why not) is the row's detail.
const CHIP = { found: 'req.found', missing: 'req.missing', checking: 'req.checking', unknown: 'req.unknown' } as const;
const reqs = computed(() => {
  const by = (id: Requirement['id']): Requirement => s.requirements.find(r => r.id === id) ?? { id, status: 'unknown', details: {} };
  const agents = by('printer_agents'), ext = by('extended_firmware'), sm = by('spoolman'), sp = by('spooler');
  const asked = (st: ReqStatus): ReqStatus => (s.reqChecking ? 'checking' : st);
  // Spoolman: the plugin says whether one is set; a failed spool load (the live answer) says it isn't reachable.
  const smState: ReqStatus = tracker.isBusy('spools') ? 'checking' : s.spoolsError && targetKnown.value ? 'missing' : FOUND[sm.status];
  const smWhere = sm.details.url ? t('req.sm.direct', { url: sm.details.url }) : sm.details.via === 'printer' ? t('req.sm.printer')
    : sm.status === 'missing' ? t('req.sm.missing') : sm.status === 'unknown' ? t('req.sm.unknown') : '';
  const lines = (...keys: string[]) => keys.map(k => t(k as any)).join('\n');
  const brand = s.info?.firmware.brand === 'ForgeU1' ? 'ForgeU1' : '';
  return [
    { key: 'ext', test: 'req-ext', name: t('req.ext.name'), why: t('req.ext.why'), status: asked(FOUND[ext.status]),
      detail: ext.status === 'unknown' ? t('req.ext.unknown') : ext.status === 'missing' ? t('req.ext.missing')
        : [brand, ext.details.version ? t('req.ext.version', { version: ext.details.version }) : ''].filter(Boolean).join(' · '),
      install: lines('req.ext.step1', 'req.ext.step2', 'req.ext.step3', 'req.ext.step4'), url: EXT_URL, urlLabel: t('ext.link') },
    { key: 'spoolman', test: 'req-spoolman', name: t('sm.title'), why: t('req.sm.why'), status: smState,
      detail: [smWhere, s.spoolsLoaded || s.spoolsError ? smInfo.value : ''].filter(Boolean).join(' · '),
      install: lines('req.sm.step1', 'req.sm.step2', 'req.sm.step3'), url: SPOOLMAN_URL, urlLabel: t('req.sm.link') },
    { key: 'spooler', test: 'req-spooler', name: t('spooler.title'), why: t('req.spooler.why'), status: asked(FOUND[sp.status]),
      detail: sp.status === 'ok' ? t('spooler.installed') : '', install: t('spooler.suggest'), url: sp.details.url, urlLabel: undefined },
    // Optional, last: everything works without OrcaSlicer's printer agents. Plugins can't read the preference, so
    // "not seen" is a neutral Optional chip (never missing or an error); the steps live in the documentation.
    { key: 'agents', test: 'req-agents', name: t('req.agents.name'), why: t('req.agents.why'), status: asked(agents.status === 'ok' ? 'found' : 'missing'),
      detail: agents.status === 'ok' ? '' : t('req.agents.note'), install: '', url: AGENT_DOCS, urlLabel: t('req.agents.link'), optional: true },
  ].map(r => ({ ...r, label: t(r.optional && r.status === 'missing' ? 'req.optional' : CHIP[r.status]) }));
});
// One Check again for the list: the plugin looks again and, with a printer that answers, the spools are read again
// (checkRequirements), which is what says whether Spoolman is reachable. Off only while the plugin looks.
const reqBusy = computed(() => s.reqChecking);
// About: where to read more, opened in the system browser by the plugin (openUrl).
const REPO = 'https://github.com/bloodf/u1control';
const ABOUT_LINKS = computed(() => [
  { href: `${REPO}/blob/main/CHANGELOG.md`, label: t('about.whatsNew') },
  { href: `${REPO}#readme`, label: t('about.docs') },
  { href: `${REPO}/issues`, label: t('about.report') },
  { href: `${REPO}/blob/main/docs/credits.md`, label: t('about.licences') }]);
onMounted(() => loadRequirements());
const sections = computed<OuiSettingsSection[]>(() => [
  { id: 'general', label: t('settings.general'), icon: settingsIcon },
  { id: 'printing', label: t('settings.printing'), icon: printer, ...(pipe.value && !pipe.value.on ? { state: 'warn' as const } : {}) },
  { id: 'connection', label: t('conn.title'), icon: plug },
  { id: 'printers', label: t('conn.printers'), icon: printer },
  { id: 'ai', label: t('ai.title'), icon: shieldCheck },
  { id: 'cloud', label: config.value?.settings.cloud_text?.title ?? 'Snapmaker Cloud', icon: external },
  { id: 'printer', label: t('settings.printer'), icon: target },
  { id: 'about', label: t('about.title'), icon: info },
]);
// The pages before they were grouped: links (openSettings) and #<id> addresses naming one open the page holding it,
// at that group.
const HOME: Record<string, string> = { mode: 'general', language: 'general', 'print-setup': 'printing', options: 'printing', experimental: 'printing', calibration: 'printer', firmware: 'printer', 'w7-health': 'printer', requirements: 'about' };
// The pages with fields that wait for Save; the others apply each change at once. With a change waiting, the bar
// shows on every page, so it is never left behind unseen.
const SAVES = ['general', 'connection'];
// A "Settings" link elsewhere (openSettings(page)) opens its page once Settings shows and the page is on it (some
// wait for the plugin's config).
const pages = ref<InstanceType<typeof OuiSettingsPages>>();
watch(() => [s.settingsPage, s.tab, !!config.value], () => {
  const id = s.settingsPage;
  if (!id || s.tab !== 'settings' || !document.getElementById(id)) return;
  s.settingsPage = '';
  pages.value?.select(id);
}, { immediate: true, flush: 'post' });
const showBar = computed(() => dirty.value || SAVES.includes(pages.value?.current ?? ''));
// Enter in a text field saves, as the form's own button did, once something changed.
function onEnter(e: KeyboardEvent) { if (e.target instanceof HTMLInputElement && e.target.type !== 'checkbox') { e.preventDefault(); if (dirty.value) void save(); } }
</script>


<template>
  <OuiSettingsPages ref="pages" :sections="sections" :home="HOME" :nav-label="t('settings.nav')" :back-label="t('settings.back')" :error-label="t('settings.hasError')">
    <div id="general" class="u1-page">
      <OuiFormSection id="mode" :icon="zap" :title="t('mode.title')" :aria-label="t('mode.title')"
                      :description="config ? (form.mode === 'expert' ? t('mode.help.expert') : t('mode.help.automagic')) : undefined">
        <OuiEmpty v-if="!config" compact state="loading" :title="t('mode.notLoaded')" />
        <template v-else>
          <div class="u1-pad">
            <SelectButton :model-value="form.mode" :options="modeOptions" option-label="label" option-value="value" :allow-empty="false" :aria-label="t('mode.title')"
                          data-test="mode" @update:model-value="form.mode = $event">
              <template #option="{ option }"><OuiIcon :icon="option.icon" :size="14" /><span :data-mode="option.value">{{ option.label }}</span></template>
            </SelectButton>
          </div>
          <template v-if="form.mode === 'automagic'">
            <OuiFormRow v-for="a in autos" :key="a.key" :label="autoLabel(a)"><span class="oui-muted">{{ choiceLabel(a.automagic) }}</span></OuiFormRow>
          </template>
          <template v-else>
            <OuiFormRow v-for="a in autos" :key="a.key" :label="autoLabel(a)" :for="`auto-${a.key}`" :hint="tMaybe(`autohelp.${a.key}`, a.help)">
              <Select v-if="a.choices" :label-id="`auto-${a.key}`" :model-value="valueOf(a.key)" :options="a.choices.map(c => ({ value: c, label: choiceLabel(c) }))"
                      option-label="label" option-value="value" :aria-label="autoLabel(a)" :data-auto="a.key" @update:model-value="setDraft(a.key, $event)" />
              <ToggleSwitch v-else :input-id="`auto-${a.key}`" :model-value="!!valueOf(a.key)" :data-auto="a.key" @update:model-value="setDraft(a.key, $event)" />
            </OuiFormRow>
          </template>
        </template>
      </OuiFormSection>

      <OuiFormSection id="language" :icon="languages" tone="neutral" :title="t('lang.title')" :aria-label="t('lang.title')">
        <OuiFormRow :label="t('lang.label')" :hint="t('lang.help')">
          <Select :model-value="langPref" :options="langOptions" option-label="label" option-value="value" :aria-label="t('lang.label')" data-test="lang"
                  @update:model-value="setLangPref($event as LangPref)" />
        </OuiFormRow>
        <OuiFormRow :label="t('theme.label')">
          <Select :model-value="themePref" :options="themeOptions" option-label="label" option-value="value" :aria-label="t('theme.label')" data-test="theme"
                  @update:model-value="setThemePref($event as ThemePref)" />
        </OuiFormRow>
        <OuiFormRow :label="t('clock.label')" :hint="t('clock.help')">
          <Select :model-value="clockPref" :options="clockOptions" option-label="label" option-value="value" :aria-label="t('clock.label')" data-test="clock"
                  @update:model-value="setClockPref($event as ClockPref)" />
        </OuiFormRow>
      </OuiFormSection>

      <OuiFormSection id="guide" :icon="wrench" tone="neutral" :title="t('guide.title')" :aria-label="t('guide.title')" :description="t('guide.help')">
        <template #actions>
          <Button size="small" severity="secondary" :label="t('guide.open')" :disabled="deviceTab" :title="deviceTab ? t('devicetab.tabOnly') : undefined"
                  :loading="opening" data-test="open-wizard" @click="openGuide" />
        </template>
      </OuiFormSection>
    </div>

    <div id="printing" class="u1-page">
      <OuiFormSection v-if="config?.settings.multiace_text" id="multiace-preflight" :icon="printer" :title="config.settings.multiace_text?.title" :description="config.settings.multiace_text?.help">
        <OuiFormRow :label="config.settings.multiace_text?.enable" :hint="config.settings.multiace_text?.note" for="multiace-preflight-toggle">
          <ToggleSwitch input-id="multiace-preflight-toggle" :model-value="!!valueOf('multiace_preflight')" data-test="multiace-preflight-enable"
                        @update:model-value="setDraft('multiace_preflight', $event)" />
        </OuiFormRow>
        <OuiFormRow v-for="m in MULTIACE" :key="m.key" :label="t(m.label)" :hint="t(m.hint)" :for="`auto-${m.key}`">
          <Select :label-id="`auto-${m.key}`" :model-value="valueOf(m.key)" :options="m.choices.map(c => ({ value: c, label: choiceLabel(c) }))"
                  option-label="label" option-value="value" :aria-label="t(m.label)" :data-test="m.key" @update:model-value="setDraft(m.key, $event)" />
        </OuiFormRow>
      </OuiFormSection>
      <OuiFormSection v-if="config" id="print-setup" :icon="printer" :title="t('ps.title')" :aria-label="t('ps.title')" data-test="print-setup">
        <OuiFormRow v-if="config.external_setup_active != null && !deviceTab" :label="t('ps.external')" :hint="t('ps.externalHelp')" for="external-setup">
          <ToggleSwitch input-id="external-setup" :model-value="valueOf('external_print_setup') === true" data-test="external-setup"
                        @update:model-value="setDraft('external_print_setup', $event)" />
        </OuiFormRow>
        <OuiBanner v-if="externalSetup" show role="note" :tone="externalSaved !== externalActive ? 'warn' : 'info'"
                   :title="t(externalSaved !== externalActive ? 'ps.restart' : 'ps.externalOn')" data-test="external-setup-status" />
        <div v-else class="oui-stack u1-pad">
          <OuiBanner :show="!!pipe && !pipe.on" role="note" tone="warn" :title="t('ps.off', { preset: pipe?.preset ?? '' })" data-test="ps-off"
                     dismissible :dismiss-key="`ps-off:${pipe?.preset ?? ''}`" :close-label="t('common.close')">
            {{ config.settings.auto_add_pipeline ? t('ps.offAuto') : t('ps.offManual') }}</OuiBanner>
          <p v-if="pipe?.on" class="u1-status-line" data-test="ps-on"><OuiStatus state="ok">{{ t('ps.chipOn') }}</OuiStatus><span>{{ t('ps.on', { preset: pipe.preset }) }}</span></p>
          <OuiDisclosure data-test="ps-when" :title="t('ps.when')">
            <div class="oui-stack"><p v-if="dialogRule" data-test="ps-rule">{{ dialogRule }}</p><p class="oui-meta">{{ t('ps.how') }}</p></div></OuiDisclosure>
          <OuiDisclosure :title="t('ps.withAgents')"><p class="oui-meta" data-test="ps-agent">{{ t('ps.agent') }}</p></OuiDisclosure>
        </div>
        <OuiFormRow v-if="config.can_show_page" :label="t('ps.showTab')" :hint="t('ps.showTabHelp')" for="show-tab-after-print">
          <ToggleSwitch input-id="show-tab-after-print" :model-value="valueOf('show_tab_after_print') === true" data-test="show-tab-after-print"
                        @update:model-value="setDraft('show_tab_after_print', $event)" />
        </OuiFormRow>
      </OuiFormSection>

      <OuiFormSection v-if="config" id="standby-settings" :icon="power" :title="t('standby.label')" :aria-label="t('standby.label')">
        <OuiFormRow :label="t('standby.cornerSetting')" :hint="t('standby.cornerSettingHelp')" for="standby-corner">
          <ToggleSwitch input-id="standby-corner" :model-value="valueOf('standby_corner') === true" data-test="standby-corner"
                        @update:model-value="setDraft('standby_corner', $event)" />
        </OuiFormRow>
      </OuiFormSection>

      <OuiFormSection id="options" :icon="clipboard" :title="t('prefs.title')" :aria-label="t('prefs.title')" :description="t('prefs.help')">
        <OuiFormRow v-for="[k, v] in prefs" :key="k" :label="prefLabel(k)" :for="`pref-${k}`">
          <ToggleSwitch :key="prefSwitches.key.value" :input-id="`pref-${k}`" :model-value="!!v" :disabled="!!controlsOff || busy || tracker.isBusy(`pref:${k}`)"
                        :aria-describedby="why" :data-pref="k" @update:model-value="setPref(k, $event)" />
        </OuiFormRow>
        <p v-if="!prefs.length" class="oui-muted u1-pad">{{ t('prefs.none') }}</p>
      </OuiFormSection>

      <ExperimentalSettings />
    </div>

    <OuiFormSection id="connection" :icon="plug" :title="t('conn.title')" :aria-label="t('conn.title')">
      <form class="oui-formsection-rows" @submit.prevent="save" @keydown.enter="onEnter">
        <!-- With saved printers the default one is a line (it is the first choice in the header's picker), its fields
             behind Change: two open places that both define "the printer" read as two competing settings. -->
        <OuiFormRow v-if="saved.length" :label="t('conn.default')" :hint="t('conn.defaultHelp')"><span data-test="conn-default">{{ defaultPrinter }}</span></OuiFormRow>
        <component :is="saved.length ? OuiDisclosure : 'div'" :class="{ 'u1-contents': !saved.length }" v-bind="saved.length ? { title: t('conn.defaultEdit'), 'data-test': 'conn-default-edit' } : {}">
          <OuiFormRow :label="t('conn.host')" for="c-host"><InputText id="c-host" v-model="form.host" class="oui-mono" :placeholder="t('conn.hostPh')" /></OuiFormRow>
          <OuiFormRow :label="t('conn.key')" for="c-key">
            <InputText id="c-key" v-model="form.apiKey" class="oui-mono" :type="showKey ? 'text' : 'password'" autocomplete="off" :placeholder="t('conn.keyPh')" />
            <label class="u1-inline" for="c-key-show"><Checkbox v-model="showKey" input-id="c-key-show" binary />{{ t('conn.showKey') }}</label>
          </OuiFormRow>
          <OuiFormRow :label="t('conn.name')" for="c-name"><InputText id="c-name" v-model="form.name" /></OuiFormRow>
        </component>
        <OuiFormRow :label="t('conn.sm')" for="c-sm"><InputText id="c-sm" v-model="form.spoolman" class="oui-mono" :placeholder="t('conn.smPh')" /></OuiFormRow>
      </form>
      <OuiFormRow :label="t('match.show')" for="match-show" :hint="t('match.showHelp')">
        <ToggleSwitch input-id="match-show" :model-value="valueOf('show_preset_match') !== false" data-test="match-show"
                      @update:model-value="setDraft('show_preset_match', $event)" /></OuiFormRow>
      <OuiFormRow :label="t('auto.spoolman_mirror_location')" :hint="t('autohelp.spoolman_mirror_location')" for="sm-mirror-location">
        <ToggleSwitch input-id="sm-mirror-location" :model-value="valueOf('spoolman_mirror_location') === true" data-test="sm-mirror-location"
                      @update:model-value="setDraft('spoolman_mirror_location', $event)" /></OuiFormRow>
      <OuiFormRow :label="t('sm.refresh')" :hint="t('sm.refreshHelp')">
        <Select :model-value="s.refreshS" :options="REFRESH" option-label="label" option-value="value" :aria-label="t('sm.refresh')" data-test="sm-refresh"
                @update:model-value="setRefresh($event as number)" />
      </OuiFormRow>
    </OuiFormSection>

    <OuiFormSection id="printers" :icon="printer" :title="t('conn.printers')" :aria-label="t('conn.printers')" :description="t('conn.printersHelp')">
      <p v-if="deviceTab" class="oui-meta" data-test="printers-tab-only">{{ t('devicetab.tabOnly') }}</p>
      <OuiPrinterList v-else :printers="rows" :active="inUse" :validate="checkAddress" @use="id => bridge.post({ type: 'active_printer', value: id })"
        @edit="editPrinter" @remove="id => setPrinters(saved.filter(p => p.host !== id))" @add="addPrinter">
        <template #after="{ printer, values }"><OuiFormRow :label="t('conn.key')" :for="printer ? 'pr-key-edit' : 'pr-key'">
          <InputText :id="printer ? 'pr-key-edit' : 'pr-key'" :model-value="String(values.api_key ?? '')" class="oui-mono" type="password" autocomplete="off"
            :placeholder="t('conn.keyPh')" data-test="printer-key" @update:model-value="v => (values.api_key = v ?? '')" /></OuiFormRow></template>
      </OuiPrinterList>
      <FoundPrinters v-if="!deviceTab" />
    </OuiFormSection>

    <AiControl />
    <CloudSettings :shown="pages?.current === 'cloud'" />

    <div id="printer" class="u1-page">
      <OuiFormSection id="calibration" :icon="target" tone="cobalt" :title="t('cal.title')" :aria-label="t('cal.title')" :description="busy && !controlsOff ? t('cal.busy') : t('cal.help')">
        <OuiFormRow v-for="c in CAL" :key="c.kind" :label="t(c.label)" :hint="t(c.help)">
          <Button severity="secondary" :label="t('cal.run')" :aria-label="t('cal.runLabel', { name: t(c.label) })" :disabled="!!calWhy" :aria-describedby="why"
                  :loading="tracker.isBusy(`cal:${c.kind}`)" :data-cal="c.kind" :data-focus-key="`cal:${c.kind}`" @click="calibrate(c.kind, t(c.label))">
            <template #icon><OuiIcon :icon="c.icon" :size="14" /></template></Button>
        </OuiFormRow>
      </OuiFormSection>
      <FirmwareCard />
      <HealthCard />
      <CalibrationCard />
      <AiDetectCard />
    </div>

    <div id="about" class="u1-page">
      <OuiFormSection :icon="info" tone="neutral" :title="t('about.title')" :aria-label="t('about.title')">
        <div class="oui-stack u1-pad">
          <p class="oui-meta">{{ t('about.text', { version: config?.version || boot.version }) }}</p>
          <ul class="u1-links" data-test="about-links">
            <li v-for="l in ABOUT_LINKS" :key="l.href"><a :href="l.href" class="u1-inline" @click.prevent="openUrl(l.href)"><OuiIcon :icon="external" :size="14" />{{ l.label }}</a></li>
          </ul>
        </div>
      </OuiFormSection>
      <OuiFormSection id="requirements" :icon="circleCheck" tone="neutral" :title="t('req.title')" :aria-label="t('req.title')" :description="t('req.help')">
        <OuiBanner v-for="c in s.copies" :key="c" show role="alert" tone="warn" :title="c" data-test="req-copies" />
        <OuiRequirementList :check-label="t('req.check')" :checking="reqBusy" role="status" class="u1-reqs" data-test="requirements" @check="checkRequirements">
          <OuiRequirement v-for="r in reqs" :key="r.key" :name="r.name" :why="r.why" :status="r.status" :status-label="r.label" :detail="r.detail || undefined"
                          :install-text="r.install" :install-url="r.url" :install-label="r.urlLabel" :optional="r.optional" :data-test="r.test" @open="openUrl" />
        </OuiRequirementList>
      </OuiFormSection>
    </div>

    <template v-if="showBar" #footer>
      <OuiStatus v-if="dirty" state="pending" role="status">{{ t('mode.unsaved') }}</OuiStatus>
      <span v-else id="set-clean" class="oui-muted">{{ t('settings.clean') }}</span>
      <span class="oui-spacer" />
      <Button severity="secondary" text :label="t('settings.discard')" :disabled="!dirty || saving" data-test="discard" @click="discard" />
      <Button :label="saving ? t('mode.saving') : t('common.save')" :loading="saving" :disabled="!config || !dirty" :aria-describedby="dirty ? undefined : 'set-clean'"
              data-test="save" @click="save"><template #icon><OuiIcon :icon="saveIcon" :size="14" /></template></Button>
    </template>
  </OuiSettingsPages>
</template>
<style>
/* A page holding several groups (General, Printing, Printer, About). */
.u1-page { display: grid; gap: var(--oui-s3); align-content: start; min-width: 0; }
.u1-status-line { display: flex; flex-wrap: wrap; align-items: center; gap: var(--oui-s2); }
.u1-links { display: flex; flex-wrap: wrap; gap: var(--oui-s2) var(--oui-s4); margin: 0; padding: 0; list-style: none; }
.u1-links a { color: var(--oui-primary-text); font-weight: 600; }
/* The install steps are one line each (per step, per OS). */
.u1-reqs .oui-req-install > span { flex-basis: 100%; white-space: pre-line; }
.u1-reqs .oui-req + .oui-req { border-top: 1px solid var(--oui-border); }
</style>

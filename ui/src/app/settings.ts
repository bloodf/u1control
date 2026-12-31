import { computed, reactive, ref, watch } from 'vue';
import * as bridge from '../core/bridge';
import { message } from '../core/tracker';
import { t, onClockPref, onLangPref } from '../core/i18n';
import { onThemePref } from '../core/theme';
import { hello, onConfig, onRfid, s, tracker } from './store';
import type { Config, Status } from './types';

// Settings form: a config message from the plugin never wipes values the user is still editing; "Saved" only
// once the plugin answered; on an error the typed values stay.
export const config = ref<Config | null>(null);
export const form = reactive({ mode: 'automagic', host: '', apiKey: '', name: 'Snapmaker U1', spoolman: '', draft: {} as Record<string, unknown> });
export const saving = ref(false);
let submitted: typeof form | null = null;
// The plugin posts its normalized config before the save reply. Keep edits made after the user clicked Save.
const laterDraft = (snapshot: typeof form) => Object.fromEntries(Object.entries(form.draft).filter(([k, v]) => v !== snapshot.draft[k]));
let rfidAuto = false;
let projectAuto = false;

// project_auto_sync: the toolheads go to the project's filaments by themselves (as "Apply to project filaments")
// when the tab first sees the toolheads and whenever what a toolhead holds changes; changes that come together (a
// tag read, then the spool written to the head) give one sync. A project's opening is the plugin's (it needs no tab).
// auto: 'project' (the RFID one's is true): the plugin runs it only while project_auto_sync is on there too.
export const PROJECT_SYNC_DELAY_MS = 1500;
let syncTimer: ReturnType<typeof setTimeout> | undefined;
/** What each toolhead holds, as the project would get it; '' before the first complete status (heads_read). */
export const headsKey = (st: Status | null | undefined) => st?.heads_read === true && Array.isArray(st.heads)
  ? JSON.stringify(st.heads.map(h => [h.loaded, h.vendor, h.type, h.sub_type, h.colour, h.colours ?? null, h.nozzle ?? ''])) : '';
function scheduleProjectSync(): void {
  clearTimeout(syncTimer);
  syncTimer = setTimeout(() => projectAuto && bridge.post({ type: 'sync_project', auto: 'project' }), PROJECT_SYNC_DELAY_MS);
}

const savedExpert = (k: string) => (config.value ? (k in config.value.stored ? config.value.stored[k] : config.value.settings[k]) : undefined);
export const valueOf = (key: string) => (key in form.draft ? form.draft[key] : savedExpert(key));
export const dirty = computed(() => {
  const c = config.value;
  if (!c) return false;
  const st = c.settings;
  return form.mode !== c.mode || Object.entries(form.draft).some(([k, v]) => v !== savedExpert(k)) || form.apiKey !== (st.api_key || '')
    || form.host.trim() !== (st.host || '') || form.name.trim() !== (st.printer_name || 'Snapmaker U1') || form.spoolman.trim() !== (st.spoolman_url || '');
});

function fill(m: Config, force = false): void {
  const keep = !force && !submitted && dirty.value;
  config.value = m;
  rfidAuto = !!m.settings.rfid_auto_sync;
  projectAuto = !!m.settings.project_auto_sync;
  if (!projectAuto) clearTimeout(syncTimer);   // turned off: a pending sync is dropped
  if (keep) return;
  const st = m.settings;
  const next = { mode: m.mode, host: st.host || '', apiKey: st.api_key || '', name: st.printer_name || 'Snapmaker U1', spoolman: st.spoolman_url || '' };
  if (submitted) {
    for (const key of Object.keys(next) as (keyof typeof next)[]) if (form[key] !== submitted[key]) next[key] = form[key];
  }
  Object.assign(form, next, { draft: submitted ? laterDraft(submitted) : {} });
}

/** Drop what was typed and show the saved values again. */
export function discard(): void {
  const c = config.value;
  if (c && !saving.value) fill(c, true);
}

export async function save(): Promise<void> {
  const c = config.value;
  if (!c || saving.value) return;
  const settings: Record<string, unknown> = {
    mode: form.mode, host: form.host.trim(), printer_name: form.name.trim() || 'Snapmaker U1', spoolman_url: form.spoolman.trim(),
    ...Object.fromEntries(Object.entries(form.draft).filter(([k, v]) => form.mode === 'expert' || v !== savedExpert(k))),
  };
  if (form.apiKey !== '••••') settings.api_key = form.apiKey.trim();
  submitted = { ...form, draft: { ...form.draft } };
  try {
    if (await send(settings)) form.draft = laterDraft(submitted);
  } finally {
    submitted = null;
  }
}

/** Save just `changes` (a switch that applies at once), leaving what is typed elsewhere in Settings as it is. A save
 *  still running is waited for first: the switch is never dropped (nor snaps back) for it. */
export async function saveOnly(changes: Record<string, unknown>): Promise<boolean> {
  while (running) await running;
  return send(changes);
}

let running: Promise<boolean> | null = null;   // the save in progress, for saveOnly to wait on

function send(settings: Record<string, unknown>): Promise<boolean> {
  const p = sendNow(settings).finally(() => { if (running === p) running = null; });
  running = p;
  return p;
}

async function sendNow(settings: Record<string, unknown>): Promise<boolean> {
  saving.value = true;
  try {
    const r = await bridge.request({ type: 'save_settings', settings });
    if (r?.connect_error) tracker.notify('unknown', t('settings.savedBut', { error: r.connect_error }));   // saved: never an error tone
    else tracker.notify('success', t('ok.settings'));
    void hello();
    return true;
  } catch (e) {
    tracker.notify('error', t('settings.notSaved', { error: message(e) }));
    return false;
  } finally {
    saving.value = false;
  }
}

export function installSettings(): () => void {
  onLangPref(value => bridge.post({ type: 'ui_language', value }));
  onThemePref(value => bridge.post({ type: 'ui_theme', value }));
  onClockPref(value => bridge.post({ type: 'ui_clock', value }));
  const a = onConfig(fill);
  const b = onRfid(m => {
    if (projectAuto) { scheduleProjectSync(); return; }   // the heads' change gives the same sync: once
    if (rfidAuto) { bridge.post({ type: 'sync_project', auto: true }); return; }
    const names = (m.heads as number[]).map(i => {
      const g = m.tags[i] ?? {};
      return `T${i + 1} ${[g.vendor || g.manufacturer, g.type, g.sub_type].filter(Boolean).join(' ')}`;
    });
    tracker.notify('info', t('ok.rfidRead', { names: names.join(', ') }));
  });
  let seen = '';
  const c = watch(() => headsKey(s.status), key => {
    if (!key || key === seen) return;
    seen = key;
    if (projectAuto) scheduleProjectSync();
  }, { immediate: true });
  return () => { a(); b(); c(); clearTimeout(syncTimer); };
}

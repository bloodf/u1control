import { computed, reactive, ref } from 'vue';
import * as bridge from '../core/bridge';
import { message } from '../core/tracker';
import { t, onClockPref, onLangPref } from '../core/i18n';
import { onThemePref } from '../core/theme';
import { hello, onConfig, onRfid, tracker } from './store';
import type { Config } from './types';

// Settings form: a config message from the plugin never wipes values the user is still editing; "Saved" only
// once the plugin answered; on an error the typed values stay.
export const config = ref<Config | null>(null);
export const form = reactive({ mode: 'automagic', host: '', apiKey: '', name: 'Snapmaker U1', spoolman: '', draft: {} as Record<string, unknown> });
export const saving = ref(false);
let submitted: typeof form | null = null;
// The plugin posts its normalized config before the save reply. Keep edits made after the user clicked Save.
const laterDraft = (snapshot: typeof form) => Object.fromEntries(Object.entries(form.draft).filter(([k, v]) => v !== snapshot.draft[k]));
let rfidAuto = false;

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
    if (rfidAuto) { bridge.post({ type: 'sync_project', auto: true }); return; }
    const names = (m.heads as number[]).map(i => {
      const g = m.tags[i] ?? {};
      return `T${i + 1} ${[g.vendor || g.manufacturer, g.type, g.sub_type].filter(Boolean).join(' ')}`;
    });
    tracker.notify('info', t('ok.rfidRead', { names: names.join(', ') }));
  });
  return () => { a(); b(); };
}

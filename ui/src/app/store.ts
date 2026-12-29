import { computed, reactive, watch } from 'vue';
import * as bridge from '../core/bridge';
import { Tracker, message, type RunOptions } from '../core/tracker';
import { t } from '../core/i18n';
import { ask, askOr, cancelDialog } from '../core/dialog';
import { withLink } from '../core/logic';
import { playable } from '../core/player';
import { autoRefresh, cleanEvery, userBusy, REFRESH_DEFAULT_S } from '../core/autorefresh';
import type { Config, Heater, Info, PresetMatch, Requirement, Spool, Status, StockView, UsageView } from './types';

export type Phase = 'connecting' | 'connected' | 'noTarget' | 'unreachable';
/** A U1 the network search found. state: saved (in Settings > Printers), moved (a saved U1 answering at another
 *  address), new. needs_allow: OrcaSlicer has not let U1 Control reach that address yet (its dialog on Add); needs_key:
 *  its Moonraker asks for a login (401/403), so Add sends the API key typed in. */
export interface Found { ip: string; name: string; state: 'saved' | 'moved' | 'new'; needs_allow: boolean; needs_key?: boolean }
export const offerId = (f: Found) => JSON.stringify([f.ip, f.name, f.state, f.needs_allow, !!f.needs_key]);
/** A saved U1 with an API key found at another address: held until the owner accepts it in the banner (its key is
 *  never sent there before). Its words come from the plugin, translated (the page's size budget). */
export interface HeldMove { name: string; old: string; ip: string; text: string; yes: string; no: string }
export const LIMITS = { hotend: 320, bed: 110 };
export const STALE_STATUS_S = 10;
/** Heater readings kept for the small charts: one every 5 s, ten minutes of them. Shown only, never acted on. */
export const HISTORY_EVERY_MS = 5000;
export const HISTORY_MAX = 120;

/** Open Settings at one page (conn-h, print-h, ...): a "Settings" link elsewhere on the page. */
export function openSettings(page: string): void { s.settingsPage = page; s.tab = 'settings'; }

export type OfflineKind = '' | 'cloud' | 'account' | 'elsewhere';
const offlineKind = (k: unknown): OfflineKind => (k === 'cloud' || k === 'account' || k === 'elsewhere' ? k : '');

export const s = reactive({
  phase: 'connecting' as Phase,
  epoch: 0,
  info: null as Info | null,
  error: '',
  offline: '',
  /** Why the printer is out of reach: 'cloud' (a Snapmaker Cloud U1 off or unreachable: a calm state, no alarm),
   *  'account' (the Snapmaker sign-in needs the user), '' (the LAN printer's error, said as before). */
  offlineKind: '' as OfflineKind,
  /** When a cloud U1 was last heard (ms since the epoch), 0 when not known. */
  seenAt: 0,
  status: null as Status | null,
  statusAt: 0,
  history: {} as Record<string, (number | null)[]>,
  historyAt: 0,
  now: Date.now(),
  limits: { ...LIMITS },
  spools: [] as Spool[],
  bindings: {} as Record<string, number>,
  spoolsVia: '',
  spoolsError: '',
  spoolsLoaded: false,
  /** The list shown is the saved one (the plugin's last Spoolman read), until Spoolman answers. */
  spoolsStale: false,
  /** Links being changed (the page shows the new ones before the plugin confirms): status and re-reads leave them alone. */
  binding: 0,
  /** Seconds between Spoolman re-reads (settings spoolman_refresh_s; 0 = off), and whether the last ones failed. */
  refreshS: REFRESH_DEFAULT_S,
  spoolsRetrying: false,
  config: null as Config | null,
  tab: 'dash',
  settingsPage: '',                 // the settings page a link asked for, opened once Settings shows
  hidden: document.hidden,
  camOn: false,
  frame: '',
  /** The page's own player shows the camera's video (core/player.ts); else the pictures come as `frame`. */
  video: false,
  camError: '',
  scrOn: false,
  /** The widgets on the Dashboard's open layout: the camera and the screen stream only while theirs is there. */
  widgets: [] as string[],
  /** Whether the camera's and the screen's cards are in view: a card scrolled away is not streamed to. */
  camSeen: true,
  scrSeen: true,
  screen: '',
  screenError: '',
  stock: null as StockView | null,
  stockError: '',
  stockLoading: false,
  usage: null as UsageView | null,
  usageError: '',
  requirements: [] as Requirement[],
  reqChecking: false,
  /** One line per other installed U1 Control copy, in the plugin's words (OrcaSlicer runs only one of them). */
  copies: [] as string[],
  syncing: false,                   // "Apply to project filaments" sent, no answer yet
  /** Each loaded toolhead's preset for Apply to project filaments, by head index (preset_matches). */
  matches: {} as Record<string, PresetMatch>,
  matchBusy: false,
  /** U1s the network search found (discover): offered, never used until the user picks one. */
  found: [] as Found[],
  searching: false,
  searched: false,
  adding: '',   // the found U1 being added (its address)
  /** Saved U1s with an API key found at another address, waiting for the banner's Accept or Ignore (the plugin's "held"). */
  held: [] as HeldMove[],
  /** Settings > AI assistants: the calls AI assistants made through OrcaSlicer's MCP this session, newest first. */
  aiActivity: [] as { at: number; op: string; printer: string; ok: boolean }[],
});

export const tracker = new Tracker(
  (cmd, args) => bridge.command(cmd, args, s.info?.generation),
  (key, params) => t(key, params),
);
export const run = (o: RunOptions) => tracker.run(o);
bridge.setErrorSink(e => tracker.notify('error', message(e)));

/** The printer's name: from its hello answer, else the saved printer picked in the header (one that never answered still
 *  has its own name, not "U1"). */
export const printerName = computed(() => s.info?.printer
  || s.config?.settings.printer_choices?.find((c: { active: boolean }) => c.active)?.name || 'U1');
/** The firmware in words ("Official firmware 2.0.0"), for the Dashboard's page header. */
export const fwText = computed(() => {
  if (s.phase === 'connecting') return t('fw.connecting');
  if (!s.info) return t('fw.none');
  const v = s.info.firmware.version ?? '';
  return s.info.firmware.kind === 'extended' ? t('fw.extended', { version: v })
    : s.info.firmware.kind === 'stock' ? t('fw.stock', { version: v }) : t('fw.unknown');
});
/** Start in the account settings when Cloud is selected, even before the first connection. */
export const cloudSetup = computed(() => s.phase === 'noTarget' && s.config?.settings.snapmaker_cloud === true);
export const targetKnown = computed(() => s.phase === 'connected' || s.phase === 'unreachable');
export const statusAge = computed(() => (s.statusAt ? (s.now - s.statusAt) / 1000 : Infinity));
/** Last known values of a printer the page no longer hears from: drawn grey, never as live. */
export const stale = computed(() => !!s.status && (s.phase === 'unreachable' || !!s.offline || statusAge.value > STALE_STATUS_S));
/** A Snapmaker Cloud U1 that is off or out of reach: a state (app bar, Dashboard), never a banner or a toast. */
export const cloudOffline = computed(() => (s.phase === 'unreachable' || !!s.offline) && (s.offlineKind === 'cloud' || s.offlineKind === 'elsewhere'));
/** As calm, but the U1 isn't off: another OrcaSlicer window holds the account's Snapmaker Cloud connection. */
export const cloudElsewhere = computed(() => cloudOffline.value && s.offlineKind === 'elsewhere');
/** The Snapmaker sign-in or the account's printer connection needs the user: one banner with the way to fix it. */
export const cloudAccount = computed(() => (s.phase === 'unreachable' || !!s.offline) && s.offlineKind === 'account');
export const printing = computed(() => s.status?.state === 'printing' || s.status?.state === 'paused');
/** Snapmaker Cloud through Snapmaker Orca never takes a command: known from the saved setting as well, so nothing is
 *  offered before (or without) a first status. cloud_text.read_only is '' when signed in to the user's own account (the
 *  cloud's U1 takes commands). '' when the target can take commands. */
export const readOnly = computed(() => {
  if (s.status?.read_only) return s.status.read_only;
  const st = s.config?.settings;
  if (st?.snapmaker_cloud !== true || st.cloud_text?.read_only === '') return '';
  return st.cloud_text?.read_only || t('reason.waiting');
});
/** Snapmaker Cloud signed in: what needs the U1's own web server (camera, screen, file bytes, Extended settings). */
export const lanOnly = computed(() => s.status?.lan_only || s.info?.lan_only || '');
/** Why the U1's own web server can't be used here ('' on the LAN): read-only cloud, or the account's cloud. */
export const remoteWhy = computed(() => readOnly.value || lanOnly.value);
/** Why printer commands are off, or '' when they can be used. Emergency stop has its own rule (estopReason). */
export const controlsOff = computed(() => {
  if (s.phase === 'noTarget') return t('reason.noTarget');
  if (readOnly.value) return readOnly.value;   // Snapmaker Cloud through Snapmaker Orca: never a command
  if (cloudAccount.value) return t('cloud.account.title');
  if (cloudOffline.value) return t(cloudElsewhere.value ? 'cloud.elsewhere.title' : 'reason.cloudOffline');
  if (s.phase === 'unreachable' || s.offline) return t('reason.offline');
  if (s.phase === 'connecting' || !s.status) return t('reason.waiting');
  return '';
});
/** E-stop stays usable for a known printer even when its status is offline or late (urgent path, no queue). */
export const estopReason = computed(() => (readOnly.value ? readOnly.value : targetKnown.value ? '' : s.phase === 'noTarget' ? t('reason.noTarget') : t('reason.waiting')));
export const busy = computed(() => !!s.status?.busy);
type ActivePrint = Pick<Status, 'state' | 'filename' | 'job_id' | 'total_duration' | 'print_duration'>;

/** A later job can reuse the same path. Once the original has ended, the question stays obsolete. */
export async function confirmCancel(printer: string, read: () => ActivePrint | null | undefined) {
  const first = read(), epoch = s.epoch;
  if (!first || !['printing', 'paused'].includes(first.state)) return;
  const filename = first.filename ?? '', jobId = first.job_id;
  let total = first.total_duration, elapsed = first.print_duration, changed = false;
  const check = (now: ActivePrint | null | undefined) => {
    if (!now || now.job_id !== jobId || !['printing', 'paused'].includes(now.state) || (now.filename ?? '') !== filename ||
        (total != null && (now.total_duration == null || now.total_duration < total)) ||
        (elapsed != null && (now.print_duration == null || now.print_duration < elapsed))) {
      changed = true;
    } else {
      total = now.total_duration;
      elapsed = now.print_duration;
    }
  };
  const stop = watch(read, check, { flush: 'sync' });
  try {
    if (!await ask({ title: t('confirm.cancel.title'), text: t('confirm.cancel.text', { printer }) + (filename ? '\n' + filename : ''),
      yes: t('confirm.cancel.yes'), no: t('confirm.cancel.no'), danger: true })) return;
    check(read());
    if (changed || !jobId || !filename || epoch !== s.epoch) {
      tracker.notify('info', t('confirm.cancel.changed'));
      return;
    }
    return { filename, job_id: jobId };
  } finally { stop(); }
}

/** Same question and urgent path from the app bar on every tab: one press away, never queued behind another command. */
export async function estop(): Promise<void> {
  if (!await ask({ title: t('confirm.estop.title'), text: t('confirm.estop.text', { printer: printerName.value }),
    yes: t('confirm.estop.yes'), no: t('common.goBack'), danger: true })) return;
  await run({ key: 'estop', label: t('act.estop'), cmd: 'emergency_stop', okText: t('ok.estop'), timeoutMs: 10000, allowRepeat: true });
}
/** A requirement's status as last told by the plugin; 'unknown' until it answered. */
export const reqStatus = (id: Requirement['id']) => s.requirements.find(r => r.id === id)?.status ?? 'unknown';
/** Ask the plugin which requirements are there (no printer I/O); recheck = "Check again" (asks OrcaSlicer anew). */
export function loadRequirements(recheck = false): void { bridge.post({ type: 'requirements', recheck }); }
/** "Check again": the plugin looks again (OrcaSlicer's agent, Spooler), plus what only the printer can tell (its
 *  Spoolman link) when one is known. Rows show "Checking…" until the plugin answers; without an answer within
 *  REQ_TIMEOUT_MS they stop and say so. */
export const REQ_TIMEOUT_MS = 10000;
let reqTimer: ReturnType<typeof setTimeout> | undefined;
export async function checkRequirements(): Promise<void> {
  if (s.reqChecking) return;
  s.reqChecking = true;
  clearTimeout(reqTimer);
  reqTimer = setTimeout(() => {
    if (!s.reqChecking) return;
    s.reqChecking = false;
    tracker.notify('error', t('req.noAnswer', { seconds: REQ_TIMEOUT_MS / 1000 }));
  }, REQ_TIMEOUT_MS);
  loadRequirements(true);
  if (targetKnown.value) await loadSpools(true);
}
/** The toolhead map the U1 holds when it is not its own, as "T1→T3, T3→T1" (the next file printed follows it), else ''. */
export const leftMap = computed(() => {
  const m = s.status?.extruder_map;
  if (!Array.isArray(m)) return '';
  return m.slice(0, 4).map((v, i) => (v === i ? '' : `T${i + 1}→T${typeof v === 'number' ? v + 1 : '?'}`)).filter(Boolean).join(', ');
});
/** Files > Print and Print again: asked first; a left-over toolhead map is shown in the question and, once accepted,
 *  sent back so the plugin starts it only on that very map (U1-039). The start sends no print options: the U1 uses
 *  the auto bed leveling it holds now (it turns it off after every print), so the question says what the U1 reports
 *  and offers Settings > Printing > Printer print options instead of starting. */
export async function printFile(label: string, name: string, path: string, revision?: string): Promise<void> {
  const epoch = s.epoch, map = leftMap.value;
  const confirmed = map ? s.status?.extruder_map?.slice(0, 4) : undefined;
  const level = s.status?.options?.bed_level;
  const text = [t('confirm.print.text', { name, printer: printerName.value }),
    t(level === true ? 'confirm.print.levelOn' : level === false ? 'confirm.print.levelOff' : 'confirm.print.levelUnknown'),
    t('confirm.print.how'), ...(map ? [t('confirm.print.map', { map })] : [])].join(' ');
  const answer = await askOr({ title: label, text, yes: t('confirm.print.yes'), no: t('common.goBack'), extra: t('prefs.title'), testId: 'print-confirm' });
  if (answer === 'extra') { if (epoch === s.epoch) openSettings('options'); return; }   // nothing starts
  if (answer !== true) return;
  if (epoch !== s.epoch) return;
  if (map !== leftMap.value || (confirmed && (confirmed.length < 4 || (s.status?.extruder_map?.length ?? 0) < 4))) {
    tracker.notify('info', t('confirm.print.changed'));
    return;
  }
  if (typeof level !== 'boolean' || level !== s.status?.options?.bed_level) {
    tracker.notify('info', t('confirm.print.levelChanged'));
    return;
  }
  await run({ key: 'print', label, cmd: 'print_file', args: { path, revision, bed_level: level, ...(confirmed ? { extruder_map: confirmed } : {}) },
    okText: t('ok.print'), timeoutMs: 60000 });
}
/** Why the guided toolhead commands (Edit, Load, Unload) are off, or ''. */
export const guidedWhy = computed(() => controlsOff.value || (busy.value ? t('reason.busy') : ''));

function reset(): void {
  s.epoch++;
  // The new printer gets its own read and link controls. Tracker finishes by request identity, so an old
  // answer cannot clear the next request with the same key. Commands already sent are never retried here.
  for (const key of tracker.pending.keys()) if (key === 'spools' || key.startsWith('bind:')) tracker.pending.delete(key);
  clearMatches();
  Object.assign(s, { info: null, error: '', offline: '', offlineKind: '', seenAt: 0, status: null, statusAt: 0, history: {}, historyAt: 0, spools: [], bindings: {}, spoolsVia: '',
    spoolsError: '', spoolsLoaded: false, spoolsStale: false, binding: 0, frame: '', video: false, camError: '', screen: '', screenError: '', usageError: '' });
  if (s.stock) s.stock = { ...s.stock, bindings: {}, same_spoolman: null, usage: 'unknown' };
  cancelDialog();
}

/** Seconds before "Apply to project filaments" says it is still waiting on OrcaSlicer. */
export const SYNC_SLOW_MS = 15_000;
/** Seconds after which a sync with no answer at all stops waiting: its outcome is unknown, never an error. */
export const SYNC_TIMEOUT_MS = 120_000;
/** "Apply to project filaments": the plugin answers with what it applied or why not, never silently. While
 *  OrcaSlicer waits on one of its own dialogs (unsaved preset changes) the answer can be late: say so. */
export async function syncProject(): Promise<void> {
  if (s.syncing) return;
  s.syncing = true;
  let slow = 0;
  const timer = setTimeout(() => { slow = tracker.notify('unknown', t('heads.syncSlow')); }, SYNC_SLOW_MS);
  try {
    const r = await bridge.request({ type: 'sync_project' }, SYNC_TIMEOUT_MS);
    // the plugin's tone: a sync with something left to set by hand is a warning, never an error
    const tone = ({ success: 'success', warn: 'unknown', info: 'info', error: 'error' } as const)[r?.tone as 'warn'] ?? 'error';
    tracker.notify(tone, String(r?.text ?? ''));
  } catch (e) {
    if (e instanceof bridge.NoAnswer) tracker.notify('unknown', t('msg.unknown', { action: t('heads.sync'), seconds: SYNC_TIMEOUT_MS / 1000 }));
    else tracker.notify('error', t('msg.failed', { action: t('heads.sync'), error: message(e) }));
  } finally {
    clearTimeout(timer);
    if (slow) tracker.dismiss(slow);
    s.syncing = false;
  }
}

// ------------------------------------------------------------------ toolhead presets (filmatch)
// Read again whenever what a toolhead holds changes (filament, RFID tag, linked spool); Change remembers another preset.
let matchSeq = 0;
function clearMatches(): void {
  matchSeq++;
  s.matches = {};
  s.matchBusy = false;
}
const takeMatches = (r: any) => { s.matches = Object.fromEntries(((r?.matches ?? []) as PresetMatch[]).map(m => [String(m.head), m])); };
export async function loadMatches(): Promise<void> {
  if (s.matchBusy) return;   // an explicit choice for these heads takes priority
  const mine = ++matchSeq;
  try {
    const r = await bridge.request({ type: 'preset_matches' });
    if (mine === matchSeq) takeMatches(r);
  } catch { /* new material has no preset line until a lookup succeeds */ }
}
export async function pickPreset(head: number, name: string | null): Promise<void> {
  if (s.matchBusy) return;
  const mine = ++matchSeq;
  s.matchBusy = true;
  try {
    const r = await bridge.request({ type: 'preset_pick', head, name });
    if (mine === matchSeq) takeMatches(r);
  } catch (e) {
    if (mine === matchSeq) tracker.notify('error', t('msg.failed', { action: t('match.change'), error: message(e) }));
  } finally { if (mine === matchSeq) s.matchBusy = false; }
}
const holds = () => JSON.stringify([(s.status?.heads ?? []).map(h => [h.loaded, h.type, h.vendor, h.sub_type, h.colour]),
  (s.status?.rfid ?? []).map(g => g && [g.uid, g.sku, g.vendor, g.manufacturer, g.type, g.sub_type]), s.bindings]);

let helloInFlight = false;
export async function hello(): Promise<void> {
  reset();
  s.phase = 'connecting';
  const epoch = s.epoch;
  helloInFlight = true;
  try {
    const r: Info = await bridge.request({ type: 'hello' });
    if (epoch !== s.epoch) return;
    s.info = r;
    s.limits = { ...LIMITS, ...(r.limits ?? {}) };
    s.phase = 'connected';
    void loadSpools(true);
  } catch (e) {
    if (epoch !== s.epoch) return;
    s.phase = e instanceof bridge.ReplyError && e.noTarget ? 'noTarget' : 'unreachable';
    s.error = message(e);
    if (e instanceof bridge.ReplyError) { s.offlineKind = offlineKind(e.kind); s.seenAt = e.seen ? e.seen * 1000 : 0; }
  } finally {
    helloInFlight = false;
    if (epoch === s.epoch) { void loadStock(false); void loadUsage(); loadRequirements(); }
  }
}

/** Search the network for U1s (at most once a minute unless `force`: the user asked). Saved U1s that answer at
 *  another address follow by themselves (said once each); the page says hello again for one in use. */
export async function findPrinters(force = false): Promise<void> {
  if (s.searching) return;
  s.searching = true;
  try {
    const r = await bridge.request({ type: 'discover', force }, 30000);
    s.found = Array.isArray(r?.printers) ? r.printers : [];
    for (const m of Array.isArray(r?.moved) ? r.moved : []) tracker.notify('info', t('found.moved', { name: m.name, ip: m.ip }));
  } catch (e) {
    if (force) tracker.notify('error', t('msg.failed', { action: t('found.find'), error: message(e) }));
  } finally {
    s.searching = false;
    s.searched = true;
  }
}

/** The user picked a found U1: OrcaSlicer asks about its address first when needed, then it is saved and used (the
 *  plugin says hello again). */
export async function addFound(f: Found, apiKey = ''): Promise<void> {
  const id = offerId(f);
  if (s.adding || !s.found.some(x => offerId(x) === id)) return;
  s.adding = f.ip;
  try {
    await bridge.request({ type: 'discover_add', ip: f.ip, offer: { ...f }, use: true, api_key: f.needs_key ? apiKey.trim() : '' }, 30000);
    s.found = s.found.map(x => (offerId(x) === id ? { ...x, state: 'saved', needs_allow: false, needs_key: false } : x));
  } catch (e) {
    tracker.notify('error', t('msg.failed', { action: t('found.use'), error: message(e) }));
  } finally {
    s.adding = '';
  }
}

/** Link (or, with null, unlink) a spool: the page shows it at once, `go` asks the plugin; on a refusal the old links come
 *  back and Spoolman is read again. */
let bindSeq = 0;
export async function relink(head: number, spool: number | null, go: () => Promise<{ ok: boolean; result?: any }>): Promise<boolean> {
  const before = s.bindings, epoch = s.epoch;
  bindSeq++; s.binding++;
  s.bindings = withLink(before, head, spool);
  try {
    const r = await go();
    if (epoch !== s.epoch) return false;
    if (r.ok) { s.bindings = r.result.bindings; void loadMatches(); }   // the preset matches follow the link
    else { s.bindings = before; void loadSpools(true); }
    return r.ok;
  } finally { if (epoch === s.epoch) s.binding--; }
}

/** Spools and toolhead links from Spoolman; false when the read failed. */
export async function loadSpools(quiet: boolean): Promise<boolean> {
  if (!targetKnown.value) return true;
  const epoch = s.epoch;
  const links = bindSeq;
  const r = await run({ key: 'spools', label: t('act.spools'), cmd: 'spools', quiet: true });
  if (epoch !== s.epoch) return true;
  if (r.ok) {
    s.spools = r.result.spools ?? [];
    if (links === bindSeq && !s.binding) s.bindings = r.result.bindings ?? {};   // not what it read before our own change
    s.spoolsStale = false;
    s.spoolsVia = r.result.via ?? '';
    s.spoolsError = '';
    s.spoolsLoaded = true;
  } else if (r.reason !== 'busy') {
    s.spoolsError = r.error ?? t('common.unknown');
    if (!quiet) tracker.notify('error', t('msg.failed', { action: t('act.spools'), error: s.spoolsError }));
  }
  loadRequirements();   // the load is what tells whether Spoolman is there (directly or through the printer)
  return r.ok || r.reason === 'busy';
}

let stockSeq = 0;
export async function loadStock(refresh: boolean): Promise<void> {
  const mine = ++stockSeq, epoch = s.epoch;
  s.stockLoading = true;
  try {
    const r: StockView = await bridge.command('stock', { refresh }, s.info?.generation);
    if (mine === stockSeq && epoch === s.epoch) { s.stock = r; s.stockError = ''; }
  } catch (e) {
    if (mine === stockSeq && epoch === s.epoch) s.stockError = message(e);
  } finally {
    if (mine === stockSeq) s.stockLoading = false;
  }
}

export async function loadUsage(): Promise<void> {
  const epoch = s.epoch;
  try {
    const r: UsageView = await bridge.command('usage', {}, s.info?.generation);
    if (epoch === s.epoch) { s.usage = r; s.usageError = ''; }
  } catch (e) {
    if (epoch === s.epoch) s.usageError = message(e);
  }
}

/** Spools in the stock list (Spooler's, or U1 Control's own Spoolman read: code 'own'), for the Stock tab's count;
 *  null while there is no list to count. */
export const stockCount = computed(() => {
  const st = s.stock;
  return !s.stockError && (st?.spooler.state === 'active' || st?.stock?.code === 'own') && Array.isArray(st.stock?.rows) && !['unavailable', 'missing', 'error', 'mismatch'].includes(st.stock.state) ? st.stock.rows.length : null;
});
export const stockVisible = computed(() => {
  const st = s.stock;
  if (s.stockError) return true;
  return !!st && st.spooler.state !== 'absent';
});

function remember(d: Status): void {
  const now = Date.now();
  if (now - s.historyAt < HISTORY_EVERY_MS) return;
  const add = (key: string, h: Heater | undefined) => [key, [...(s.history[key] ?? []), h?.temp ?? null].slice(-HISTORY_MAX)] as const;
  s.history = Object.fromEntries([...(d.extruders ?? []).map((e, i) => add(String(i), e)), add('bed', d.bed)]);
  s.historyAt = now;
}

function onMessage(m: any): void {
  switch (m.type) {
    case 'status':
      s.status = m.data; s.statusAt = Date.now(); s.offline = ''; s.offlineKind = '';
      if (m.data) remember(m.data);
      if (m.data?.bindings && !s.binding) s.bindings = m.data.bindings;
      // The plugin checks the firmware again when its first answer was unclear (or after the printer was away).
      if (s.info && m.data?.firmware?.kind && (m.data.firmware.kind !== s.info.firmware.kind
        || (m.data.firmware.version ?? '') !== (s.info.firmware.version ?? ''))) { s.info = { ...s.info, firmware: m.data.firmware }; loadRequirements(); }
      if (s.phase === 'unreachable' && !helloInFlight) void hello();   // it answers again: fetch its generation
      break;
    case 'spools_cached':   // the plugin's last Spoolman read, sent with hello: shown until the read below answers
      if (!s.spoolsLoaded && !s.spools.length && Array.isArray(m.spools) && m.spools.length) {
        s.spools = m.spools; s.bindings = m.bindings ?? {}; s.spoolsStale = m.stale !== false;
      }
      break;
    case 'offline':
      s.offline = String(m.error ?? ''); s.offlineKind = offlineKind(m.kind);
      s.seenAt = typeof m.seen === 'number' ? m.seen * 1000 : s.statusAt;
      break;
    case 'frame': s.frame = m.image; s.video = false; s.camError = ''; break;
    case 'camera_error': if (s.camOn) { s.camError = String(m.error ?? ''); s.frame = ''; s.video = false; } break;
    case 'screen': s.screen = m.image; s.screenError = ''; break;
    case 'screen_error': if (s.scrOn) { s.screen = ''; s.screenError = String(m.error ?? ''); } break;
    case 'requirements': if (Array.isArray(m.items)) { s.requirements = m.items; s.copies = Array.isArray(m.copies) ? m.copies.filter((c: unknown) => typeof c === 'string') : []; s.reqChecking = false; clearTimeout(reqTimer); } break;
    case 'notice': tracker.notify('info', String(m.text ?? '')); break;
    case 'ai_activity': if (Array.isArray(m.items)) s.aiActivity = m.items; break;
    case 'held': s.held = m.items; break;
    case 'config': s.config = m; configHandlers.forEach(h => h(m)); break;
    case 'rfid': rfidHandlers.forEach(h => h(m)); break;
    case 'project_opened': projectHandlers.forEach(h => h()); break;
    case 'selection_changed': void hello(); break;
    case 'show_tab': if (m.tab === 'settings') openSettings('print-setup'); break;   // the print setup's "Plugin settings"
    case 'reply': if (m.error) tracker.notify('error', String(m.error)); break;
  }
}
const configHandlers = new Set<(m: Config) => void>();
const rfidHandlers = new Set<(m: any) => void>();
export const onConfig = (h: (m: Config) => void) => { configHandlers.add(h); return () => configHandlers.delete(h); };
export const onRfid = (h: (m: any) => void) => { rfidHandlers.add(h); return () => rfidHandlers.delete(h); };
const projectHandlers = new Set<() => void>();
/** OrcaSlicer opened a project (the plugin's ProjectOpened lifecycle event). */
export const onProjectOpened = (h: () => void) => { projectHandlers.add(h); return () => projectHandlers.delete(h); };

/** The tabs that show Spooler's stock or what depends on it: the Dashboard (spool links follow Spooler's) and Stock. */
const stockShown = () => !s.hidden && (s.tab === 'dash' || s.tab === 'stock');
export function lease(): void {
  const vis = !s.hidden && s.tab === 'dash';
  bridge.post({ type: 'lease', camera: s.camOn && vis && s.camSeen && s.widgets.includes('camera'), mse: playable(), screen: s.scrOn && vis && s.scrSeen && s.widgets.includes('screen'), stock: stockShown() && stockVisible.value });
}

export function start(): () => void {
  bridge.attach();
  const off = bridge.onMessage(onMessage);
  const onVis = () => { s.hidden = document.hidden; lease(); };
  document.addEventListener('visibilitychange', onVis);
  const timers = [
    window.setInterval(lease, 2000),
    window.setInterval(() => { s.now = Date.now(); }, 1000),
    window.setInterval(() => { if (stockShown()) void loadStock(false); }, 5000),
    window.setInterval(() => { if (s.tab === 'dash' && !s.hidden) void loadUsage(); }, 10000),
  ];
  // Spoolman can change from elsewhere (Spooler, Spoolman's own page): re-read the links while the page shows.
  const auto = autoRefresh({ load: () => loadSpools(true), every: () => s.refreshS, held: userBusy, onFailing: f => { s.spoolsRetrying = f; } });
  const offCfg = onConfig(m => { const v = cleanEvery(m.settings?.spoolman_refresh_s); if (v !== s.refreshS) { s.refreshS = v; auto.restart(); } });
  // Spooler says right away when it linked or unlinked a spool (its presence's "links"): re-read without waiting.
  const offLinks = watch(() => s.stock?.spooler?.links, (now, was) => { if (was !== undefined && now !== was) void loadSpools(true); });
  const offHolds = watch(holds, () => {
    clearMatches();
    if (s.status && !s.binding) void loadMatches();
  });
  void hello();
  return () => { off(); offCfg(); offLinks(); offHolds(); auto.stop(); document.removeEventListener('visibilitychange', onVis); timers.forEach(clearInterval); };
}

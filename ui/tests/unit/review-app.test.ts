// The page's state and its plugin messages (app/store.ts), the Settings form (app/settings.ts) and the row picture
// queues (app/thumbs.ts), against a fake OrcaSlicer host and fake timers (no browser).
import { test, mock, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire, registerHooks } from 'node:module';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

// Same stand-ins as Vite: extensionless imports, bridge.ts's parameter property, CSS and JSON imports.
// Node's type stripping cannot rewrite a parameter property (Node 26 dropped its 'transform' mode), so the TypeScript 6
// compiler the typecheck already uses transpiles bridge.ts.
const ts = createRequire(import.meta.url)('@typescript/typescript6');
registerHooks({
  resolve(spec, ctx, next) {
    try { return next(spec, ctx); } catch (e) {
      for (const suf of ['.ts', '/index.ts']) { try { return next(spec + suf, ctx); } catch { /* next suffix */ } }
      throw e;
    }
  },
  load(url, ctx, next) {
    const path = url.split('?')[0];
    if (path.endsWith('.css')) return { format: 'module', source: '', shortCircuit: true };
    if (path.endsWith('.json')) return { format: 'module', source: `export default ${readFileSync(fileURLToPath(path), 'utf8')}`, shortCircuit: true };
    if (path.endsWith('/src/core/bridge.ts')) {
      const file = fileURLToPath(path);
      const { outputText } = ts.transpileModule(readFileSync(file, 'utf8'), { fileName: file, compilerOptions: { target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext, inlineSourceMap: true, inlineSources: true } });
      return { format: 'module', source: outputText, shortCircuit: true };
    }
    return next(url, ctx);
  },
});

// ------------------------------------------------------------------ fakes
type Fake = Record<string, any>;
const fakeEl = (): Fake => ({ style: { setProperty() {} }, dataset: {}, classList: { toggle() {} }, setAttribute() {}, appendChild() {}, remove() {} });
const docListeners = new Map<string, Set<() => void>>();
const doc: Fake = {
  hidden: false, activeElement: null, documentElement: fakeEl(), body: fakeEl(), head: fakeEl(),
  getElementById: (id: string) => (id === 'u1-boot' ? { textContent: '__U1_BOOT__' } : null), createElement: fakeEl, querySelector: () => null,
  addEventListener: (t: string, f: () => void) => { if (!docListeners.has(t)) docListeners.set(t, new Set()); docListeners.get(t)!.add(f); },
  removeEventListener: (t: string, f: () => void) => docListeners.get(t)?.delete(f),
};
const g = globalThis as Fake;
Object.assign(g, { addEventListener() {}, removeEventListener() {}, document: doc, window: globalThis, CSS: { escape: (s: string) => s }, location: { search: '' } });
Object.defineProperty(g, 'localStorage', { value: { getItem: () => null, setItem() {}, removeItem() {} }, configurable: true });

/** The plugin: answers each request from `answers` (by cmd or type); 'hang' never answers. */
type Answer = { result?: unknown; error?: string; no_target?: boolean } | 'hang' | ((m: Fake) => Answer);
const answers: Record<string, Answer> = {};
const posted: Fake[] = [];
let deliver: (m: unknown) => void = () => {};
g.orca = {
  onMessage: (h: (m: unknown) => void) => { deliver = h; },
  postMessage: (m: Fake) => {
    posted.push(m);
    if (typeof m.id !== 'number') return;
    let a = answers[m.cmd ?? m.type] ?? { result: null };
    if (typeof a === 'function') a = a(m);
    if (a === 'hang') return;
    const reply = { type: 'reply', id: m.id, ...a };
    queueMicrotask(() => deliver(reply));
  },
};

mock.timers.enable({ apis: ['setTimeout', 'setInterval', 'Date'], now: 1_000_000 });

const store = await import('../../src/app/store.ts');
const settings = await import('../../src/app/settings.ts');
const thumbs = await import('../../src/app/thumbs.ts');
const { t, setLangPref, setClockPref, langPref } = await import('../../src/core/i18n.ts');
const { setThemePref } = await import('../../src/core/theme.ts');
const { dialog, close, restoreFocus } = await import('../../src/core/dialog.ts');
const { clearToasts, toastList } = await import('@orca-plugins/ui-foundation/src/components/toast.ts');
const { s } = store;
(await import('../../src/core/bridge.ts')).attach();   // start() attaches too; the tests before it need replies

const flush = async () => { for (let i = 0; i < 4; i++) await new Promise(r => setImmediate(r)); };
const sent = (key: string) => posted.filter(m => (m.cmd ?? m.type) === key);
const toasts = () => toastList.list;
const info = (o: Fake = {}) => ({ address: '10.0.0.2', printer: 'Shop U1', generation: 3, firmware: { kind: 'stock', version: '1.0' }, ...o });
const spoolsAnswer = (o: Fake = {}) => ({ result: { spools: [{ id: 5 }], bindings: { 0: 5 }, via: 'spoolman', ...o } });

function resetAnswers(): void {
  for (const k of Object.keys(answers)) delete answers[k];
  Object.assign(answers, { hello: { result: info() }, spools: spoolsAnswer(), stock: 'hang', usage: 'hang' });
}
afterEach(() => { clearToasts(); posted.length = 0; resetAnswers(); });
resetAnswers();
const startLang = langPref.value;   // no saved choice, empty local cache
setLangPref('en');

// ------------------------------------------------------------------ store: before the first hello
test('store: before any answer the page waits; the printer is called U1', () => {
  assert.equal(s.phase, 'connecting');
  assert.equal(store.fwText.value, t('fw.connecting'));
  assert.equal(store.controlsOff.value, t('reason.waiting'));
  assert.equal(store.estopReason.value, t('reason.waiting'));
  assert.equal(store.printerName.value, 'U1');
  assert.equal(store.targetKnown.value, false);
  assert.equal(store.statusAge.value, Infinity);
  assert.equal(store.stale.value, false);
});

test('boot: a placeholder left unfilled keeps the defaults; language and theme start as auto', async () => {
  const { boot } = await import('../../src/core/boot.ts');
  assert.deepEqual(boot, { mode: 'app', version: 'dev', lang: null });
  const i18n = await import('../../src/core/i18n.ts');
  const theme = await import('../../src/core/theme.ts');
  assert.equal(startLang, 'auto');
  assert.equal(i18n.clockPref.value, 'auto');
  assert.equal(theme.themePref.value, 'auto');
});

test('store: loadSpools with no known printer reads nothing and counts as fine', async () => {
  assert.equal(await store.loadSpools(false), true);
  assert.equal(sent('spools').length, 0);
});

test('store: openSettings opens the Settings tab at one page', () => {
  store.openSettings('conn-h');
  assert.equal(s.tab, 'settings');
  assert.equal(s.settingsPage, 'conn-h');
  s.tab = 'dash';
});

// ------------------------------------------------------------------ hello
test('hello: a printer answers; limits merge over the defaults; spools, stock, usage and requirements are read', async () => {
  answers.hello = { result: info({ limits: { hotend: 300 } }) };
  await store.hello();
  await flush();
  assert.equal(s.phase, 'connected');
  assert.deepEqual(s.limits, { hotend: 300, bed: 110 });
  assert.equal(s.spoolsLoaded, true);
  assert.deepEqual(s.spools, [{ id: 5 }]);
  assert.deepEqual(s.bindings, { 0: 5 });
  assert.equal(s.spoolsVia, 'spoolman');
  assert.equal(sent('stock').length, 1);
  assert.equal(sent('usage').length, 1);
  assert.ok(sent('requirements').length >= 1);
  assert.equal(store.printerName.value, 'Shop U1');
  assert.equal(store.fwText.value, t('fw.stock', { version: '1.0' }));
  assert.equal(sent('spools')[0].gen, 3);
});

test('hello: no printer selected is noTarget; any other error is unreachable', async () => {
  answers.hello = { error: 'no U1 selected', no_target: true };
  await store.hello();
  assert.equal(s.phase, 'noTarget');
  assert.equal(s.error, 'no U1 selected');
  assert.equal(store.controlsOff.value, t('reason.noTarget'));
  assert.equal(store.estopReason.value, t('reason.noTarget'));
  answers.hello = { error: 'timed out' };
  await store.hello();
  assert.equal(s.phase, 'unreachable');
  assert.equal(store.controlsOff.value, t('reason.offline'));
  assert.equal(store.estopReason.value, '');
});

test('hello: an older answer that arrives after a newer hello is dropped', async () => {
  let first: Fake | null = null;
  answers.hello = (m: Fake) => { if (!first) { first = m; return 'hang'; } return { result: info({ printer: 'New' }) }; };
  const older = store.hello();
  await store.hello();
  deliver({ type: 'reply', id: first!.id, result: info({ printer: 'Old' }) });
  await older;
  assert.equal(s.info?.printer, 'New');
  let firstErr: Fake | null = null;
  answers.hello = (m: Fake) => { if (!firstErr) { firstErr = m; return 'hang'; } return { result: info() }; };
  const olderErr = store.hello();
  await store.hello();
  deliver({ type: 'reply', id: firstErr!.id, error: 'late failure' });
  await olderErr;
  assert.equal(s.phase, 'connected');
  assert.equal(s.error, '');
});

test('fwText: extended, stock without version, unknown kind, and no info after an error', async () => {
  answers.hello = { result: info({ firmware: { kind: 'extended', version: '2.0' } }) };
  await store.hello();
  assert.equal(store.fwText.value, t('fw.extended', { version: '2.0' }));
  s.info = info({ firmware: { kind: 'stock' } }) as never;
  assert.equal(store.fwText.value, t('fw.stock', { version: '' }));
  s.info = info({ firmware: { kind: 'odd' } }) as never;
  assert.equal(store.fwText.value, t('fw.unknown'));
  answers.hello = { error: 'x' };
  await store.hello();
  assert.equal(store.fwText.value, t('fw.none'));
});

test('printerName: without an answer, the active saved printer\'s name', () => {
  s.info = null;
  s.config = { settings: { printer_choices: [{ active: false, name: 'A' }, { active: true, name: 'Garage' }] } } as never;
  assert.equal(store.printerName.value, 'Garage');
  s.config = null;
});

// ------------------------------------------------------------------ spools and links
test('loadSpools: a failed read keeps the list, says why only when not quiet', async () => {
  await store.hello(); await flush();
  answers.spools = { error: 'Spoolman down' };
  assert.equal(await store.loadSpools(true), false);
  assert.equal(s.spoolsError, 'Spoolman down');
  assert.equal(toasts().length, 0);
  assert.equal(await store.loadSpools(false), false);
  assert.equal(toasts().length, 1);
  assert.equal(toasts()[0].tone, 'error');
});

test('loadSpools: a read already running is "busy" and counts as fine; missing fields default', async () => {
  await store.hello(); await flush();
  answers.spools = 'hang';
  const running = store.loadSpools(true);
  assert.equal(await store.loadSpools(true), true);
  void running;
  answers.spools = { result: {} };
  store.tracker.pending.clear();
  assert.equal(await store.loadSpools(true), true);
  assert.deepEqual(s.spools, []);
  assert.deepEqual(s.bindings, {});
  assert.equal(s.spoolsVia, '');
});

test('loadSpools: an error without text says unknown', async () => {
  await store.hello(); await flush();
  answers.spools = (m: Fake) => { queueMicrotask(() => deliver({ type: 'reply', id: m.id, error: '' })); return 'hang'; };
  await store.loadSpools(true);
  assert.equal(s.spoolsError, '');
});

test('loadSpools: a read that answers after the printer changed is ignored', async () => {
  await store.hello(); await flush();
  let pending: Fake | null = null;
  answers.spools = (m: Fake) => { pending = m; return 'hang'; };
  const read = store.loadSpools(true);
  await flush();
  answers.hello = 'hang';
  void store.hello();
  deliver({ type: 'reply', id: pending!.id, result: { spools: [{ id: 77 }], bindings: {} } });
  assert.equal(await read, true);
  assert.deepEqual(s.spools, []);
});

test('loadSpools: each connection reads once even while a previous read is pending', async () => {
  answers.spools = 'hang';
  await store.hello();
  answers.hello = { result: info({ generation: 4 }) };
  await store.hello();
  assert.deepEqual(sent('spools').map(x => x.gen), [3, 4]);
  const [a, b] = sent('spools');
  deliver({ type: 'reply', id: a.id, error: 'stale printer' });
  await flush();
  assert.equal(await store.loadSpools(false), true);
  assert.equal(sent('spools').length, 2, 'the stale reply did not release the current lock');
  assert.equal(s.spoolsError, '');
  deliver({ type: 'reply', id: b.id, ...spoolsAnswer() });
  await flush();
  assert.deepEqual(s.bindings, { 0: 5 });
});

for (const ok of [true, false]) test(`relink: a stale ${ok ? 'success' : 'refusal'} cannot finish another printer's assignment`, async () => {
  await store.hello(); await flush();
  let previous!: (v: { ok: boolean; result?: unknown }) => void;
  const a = store.relink(1, 13, () => new Promise(r => { previous = r; }));
  answers.hello = { result: info({ generation: 4 }) };
  answers.spools = spoolsAnswer({ bindings: { 0: 7 } });
  await store.hello(); await flush();
  let current!: (v: { ok: boolean; result?: unknown }) => void;
  const b = store.relink(1, 9, () => new Promise(r => { current = r; }));
  previous({ ok, result: { bindings: { 0: 5, 1: 13 } } });
  await a;
  assert.deepEqual(s.bindings, { 0: 7, 1: 9 });
  assert.equal(s.binding, 1);
  assert.equal(sent('spools').length, 2, 'no refresh from a stale refusal');
  assert.equal(sent('preset_matches').length, 0, 'no lookup from a stale success');
  current({ ok: true, result: { bindings: { 1: 9 } } });
  await b;
  assert.equal(s.binding, 0);
  await store.loadSpools(true);
  assert.deepEqual(s.bindings, { 0: 7 }, 'subsequent reads continue updating links');
});

test('relink: the new link shows at once; the plugin\'s answer wins and the presets are read again', async () => {
  await store.hello(); await flush();
  posted.length = 0;
  let release!: (v: { ok: boolean; result?: unknown }) => void;
  const done = store.relink(1, 9, () => new Promise(r => { release = r; }));
  assert.deepEqual(s.bindings, { 0: 5, 1: 9 });
  assert.equal(s.binding, 1);
  release({ ok: true, result: { bindings: { 1: 9 } } });
  await done;
  assert.deepEqual(s.bindings, { 1: 9 });
  assert.equal(s.binding, 0);
  assert.equal(sent('preset_matches').length, 1);
});

test('relink: a refusal brings the old links back and reads Spoolman again', async () => {
  await store.hello(); await flush();
  posted.length = 0;
  await store.relink(0, null, async () => ({ ok: false }));
  await flush();
  assert.deepEqual(s.bindings, { 0: 5 });
  assert.equal(sent('spools').length, 1);
});

test('relink: a Spoolman read started before our own change does not overwrite the new link', async () => {
  await store.hello(); await flush();
  let pending: Fake | null = null;
  answers.spools = (m: Fake) => { pending = m; return 'hang'; };
  const read = store.loadSpools(true);
  await flush();
  await store.relink(2, 8, async () => ({ ok: true, result: { bindings: { 0: 5, 2: 8 } } }));
  deliver({ type: 'reply', id: pending!.id, result: { spools: [], bindings: { 0: 5 } } });
  await read;
  assert.deepEqual(s.bindings, { 0: 5, 2: 8 });
});

// ------------------------------------------------------------------ stock and usage
test('loadStock: the newest read wins; an error is kept until the next answer', async () => {
  await store.hello(); await flush();
  const replies: Fake[] = [];
  answers.stock = (m: Fake) => { replies.push(m); return 'hang'; };
  const a = store.loadStock(false);
  const b = store.loadStock(true);
  assert.equal(s.stockLoading, true);
  deliver({ type: 'reply', id: replies[1].id, error: 'Spooler away' });
  await b;
  assert.equal(s.stockError, 'Spooler away');
  assert.equal(s.stockLoading, false);
  deliver({ type: 'reply', id: replies[0].id, result: { old: true } });
  await a;
  assert.equal(s.stockError, 'Spooler away');
  assert.deepEqual(replies[1].args, { refresh: true });
});

test('loadUsage: an answer and an error', async () => {
  answers.usage = { result: { pending: [] } };
  await store.loadUsage();
  assert.deepEqual(s.usage, { pending: [] });
  answers.usage = { error: 'gone' };
  await store.loadUsage();
  assert.equal(s.usageError, 'gone');
});

test('loadUsage and loadStock: answers for a printer no longer selected are ignored', async () => {
  answers.usage = 'hang';
  const replies: Fake[] = [];
  answers.stock = (m: Fake) => { replies.push(m); return 'hang'; };
  const u = store.loadUsage();
  const st = store.loadStock(false);
  const usageMsg = posted.filter(m => m.cmd === 'usage').at(-1)!;
  answers.hello = 'hang';
  void store.hello();
  s.usageError = 'kept'; s.stockError = 'kept';
  deliver({ type: 'reply', id: usageMsg.id, error: 'late' });
  deliver({ type: 'reply', id: replies[0].id, error: 'late' });
  await u; await st;
  assert.equal(s.usageError, 'kept');
  assert.equal(s.stockError, 'kept');
  const okUsage = store.loadUsage();
  const msg2 = posted.filter(m => m.cmd === 'usage').at(-1)!;
  s.epoch++;
  deliver({ type: 'reply', id: msg2.id, result: { x: 1 } });
  await okUsage;
  assert.notDeepEqual(s.usage, { x: 1 });
  s.usageError = ''; s.stockError = '';
});

const stockView = (o: Fake = {}) => ({ spooler: { state: 'active', text: '' }, stock: { state: 'ok', text: '', rows: [{ id: 1 }, { id: 2 }], key: '' },
  same_spoolman: true, usage: 'on', bindings: {}, ...o });

test('stockCount: Spooler\'s rows, or the page\'s own list; null when unusable', () => {
  s.stockError = '';
  s.stock = stockView() as never;
  assert.equal(store.stockCount.value, 2);
  s.stock = stockView({ spooler: { state: 'absent', text: '' }, stock: { state: 'ok', code: 'own', text: '', rows: [{ id: 1 }], key: '' } }) as never;
  assert.equal(store.stockCount.value, 1);
  s.stock = stockView({ spooler: { state: 'absent', text: '' } }) as never;
  assert.equal(store.stockCount.value, null);
  for (const state of ['unavailable', 'missing', 'error', 'mismatch']) {
    s.stock = stockView({ stock: { state, text: '', rows: [], key: '' } }) as never;
    assert.equal(store.stockCount.value, null, state);
  }
  s.stock = stockView({ stock: { state: 'ok', text: '', rows: null, key: '' } }) as never;
  assert.equal(store.stockCount.value, null);
  s.stock = stockView() as never;
  s.stockError = 'x';
  assert.equal(store.stockCount.value, null);
  s.stockError = '';
  s.stock = null;
  assert.equal(store.stockCount.value, null);
});

test('stockVisible: shown with an error or when Spooler is there; hidden when absent or unknown', () => {
  s.stock = null; s.stockError = '';
  assert.equal(store.stockVisible.value, false);
  s.stockError = 'x';
  assert.equal(store.stockVisible.value, true);
  s.stockError = '';
  s.stock = stockView({ spooler: { state: 'absent', text: '' } }) as never;
  assert.equal(store.stockVisible.value, false);
  s.stock = stockView() as never;
  assert.equal(store.stockVisible.value, true);
});

test('hello resets a printer\'s stock links and usage state but keeps the list', async () => {
  s.stock = stockView({ bindings: { 0: 1 } }) as never;
  answers.hello = 'hang';
  void store.hello();
  assert.deepEqual(s.stock?.bindings, {});
  assert.equal(s.stock?.same_spoolman, null);
  assert.equal(s.stock?.usage, 'unknown');
  assert.equal(s.stock?.stock.rows.length, 2);
  s.stock = null;
});

// ------------------------------------------------------------------ sync, presets, requirements
test('syncProject: the plugin\'s tone; a warning shows as a warning; an unknown tone is an error', async () => {
  for (const [tone, want] of [['success', 'success'], ['warn', 'warn'], ['info', 'info'], ['error', 'error'], ['odd', 'error']]) {
    clearToasts();
    answers.sync_project = { result: { tone, text: 'Applied: 2 presets' } };
    await store.syncProject();
    assert.equal(toasts()[0].tone, want, tone);
  }
  answers.sync_project = { result: null };
  clearToasts();
  await store.syncProject();
  assert.equal(toasts()[0].tone, 'error');
  assert.equal(toasts()[0].title, '');
});

test('syncProject: one at a time; a slow answer says so and the notice goes once answered', async () => {
  let m: Fake | null = null;
  answers.sync_project = (x: Fake) => { m = x; return 'hang'; };
  const run = store.syncProject();
  await store.syncProject();
  assert.equal(sent('sync_project').length, 1);
  mock.timers.tick(store.SYNC_SLOW_MS);
  assert.equal(toasts().length, 1);
  assert.equal(toasts()[0].tone, 'warn');
  deliver({ type: 'reply', id: m!.id, result: { tone: 'success', text: 'Done' } });
  await run;
  assert.deepEqual(toasts().map(x => x.tone), ['success']);
  assert.equal(s.syncing, false);
});

test('syncProject: an answer that never comes ends the wait; a late answer changes nothing', async () => {
  let m: Fake | null = null;
  answers.sync_project = (x: Fake) => { m = x; return 'hang'; };
  const run = store.syncProject();
  await flush();
  mock.timers.tick(store.SYNC_TIMEOUT_MS);
  await run;
  assert.equal(s.syncing, false);
  // other tests' unanswered commands time out on the same clock: only this action's toasts count
  const mine = () => toasts().filter(x => x.title.startsWith(t('heads.sync')));
  assert.deepEqual(mine().map(x => x.tone), ['warn']);   // may have been applied: unknown, never an error
  assert.match(mine()[0].body ?? '', new RegExp(`${store.SYNC_TIMEOUT_MS / 1000} s`));
  const before = toasts().length;
  deliver({ type: 'reply', id: m!.id, result: { tone: 'success', text: 'Done' } });
  await flush();
  assert.equal(toasts().length, before);
  assert.equal(s.syncing, false);
});

test('syncProject: a failure is an error naming the action', async () => {
  answers.sync_project = { error: 'OrcaSlicer busy' };
  await store.syncProject();
  assert.equal(toasts()[0].tone, 'error');
  assert.match(toasts()[0].body ?? '', /OrcaSlicer busy/);
});

test('presets: matches are kept by head; a failed read leaves them alone', async () => {
  answers.preset_matches = { result: { matches: [{ head: 1, name: 'PLA @U1' }] } };
  await store.loadMatches();
  assert.deepEqual(Object.keys(s.matches), ['1']);
  answers.preset_matches = { error: 'no' };
  await store.loadMatches();
  assert.deepEqual(Object.keys(s.matches), ['1']);
  answers.preset_matches = { result: null };
  await store.loadMatches();
  assert.deepEqual(s.matches, {});
});

test('presets: a manual choice takes precedence over an earlier lookup', async () => {
  answers.preset_matches = 'hang';
  const stale = store.loadMatches();
  answers.preset_pick = { result: { matches: [{ head: 0, name: 'PLA Silk' }] } };
  await store.pickPreset(0, 'PLA Silk');
  deliver({ type: 'reply', id: sent('preset_matches')[0].id, result: { matches: [{ head: 0, name: 'PLA' }] } });
  await stale;
  assert.equal(s.matches['0'].name, 'PLA Silk');
});

test('presets: changing printers discards an old manual answer without releasing the next pick', async () => {
  answers.preset_pick = 'hang';
  const old = store.pickPreset(0, 'PLA');
  await store.hello(); await flush();
  assert.equal(s.matchBusy, false);
  assert.deepEqual(s.matches, {});
  const fresh = store.pickPreset(0, 'ABS');
  deliver({ type: 'reply', id: sent('preset_pick')[0].id, result: { matches: [{ head: 0, name: 'PLA' }] } });
  await old;
  assert.equal(s.matchBusy, true);
  assert.deepEqual(s.matches, {});
  deliver({ type: 'reply', id: sent('preset_pick')[1].id, result: { matches: [{ head: 0, name: 'ABS' }] } });
  await fresh;
  assert.equal(s.matchBusy, false);
  assert.equal(s.matches['0'].name, 'ABS');
});

test('pickPreset: one at a time; a refusal is an error toast', async () => {
  let m: Fake | null = null;
  answers.preset_pick = (x: Fake) => { m = x; return 'hang'; };
  const a = store.pickPreset(0, 'X');
  await store.pickPreset(0, 'Y');
  assert.equal(sent('preset_pick').length, 1);
  deliver({ type: 'reply', id: m!.id, result: { matches: [{ head: 0, name: 'X' }] } });
  await a;
  assert.equal(s.matches['0'].name, 'X');
  answers.preset_pick = { error: 'unknown preset' };
  await store.pickPreset(0, null);
  assert.equal(toasts()[0].tone, 'error');
  assert.equal(s.matchBusy, false);
});

test('reqStatus is unknown until the plugin says', () => {
  s.requirements = [];
  assert.equal(store.reqStatus('spoolman'), 'unknown');
  s.requirements = [{ id: 'spoolman', status: 'ok', details: {} }];
  assert.equal(store.reqStatus('spoolman'), 'ok');
});

test('checkRequirements: once at a time; no answer within 10 s stops and says so', async () => {
  answers.hello = { error: 'x' };
  await store.hello();
  posted.length = 0;
  await store.checkRequirements();
  await store.checkRequirements();
  assert.equal(sent('requirements').filter(m => m.recheck).length, 1);
  assert.equal(s.reqChecking, true);
  mock.timers.tick(store.REQ_TIMEOUT_MS);
  assert.equal(s.reqChecking, false);
  assert.equal(toasts()[0].tone, 'error');
});

test('checkRequirements: with a known printer Spoolman is read too; a timer after the answer does nothing', async () => {
  await store.hello(); await flush();
  posted.length = 0;
  await store.checkRequirements();
  assert.equal(sent('spools').length, 1);
  s.reqChecking = false;
  mock.timers.tick(store.REQ_TIMEOUT_MS);
  assert.equal(toasts().length, 0);
});

test('guidedWhy: busy printer, or why controls are off', async () => {
  await store.hello(); await flush();
  s.status = { state: 'idle', busy: true } as never;
  s.statusAt = Date.now();
  assert.equal(store.guidedWhy.value, t('reason.busy'));
  s.status = { state: 'printing' } as never;
  assert.equal(store.guidedWhy.value, '');
  assert.equal(store.printing.value, true);
  s.status = null;
  assert.equal(store.guidedWhy.value, t('reason.waiting'));
});

test('estop: nothing is sent when the question is answered "go back"; sent at once when confirmed', async () => {
  await store.hello(); await flush();
  posted.length = 0;
  const no = store.estop();
  await flush();
  assert.equal(dialog.danger, true);
  close(false);
  await no;
  await restoreFocus();
  assert.equal(sent('emergency_stop').length, 0);
  answers.emergency_stop = { result: true };
  const yes = store.estop();
  mock.timers.tick(600);
  await flush();
  close(true);
  await yes;
  await restoreFocus();
  assert.equal(sent('emergency_stop').length, 1);
  assert.equal(toasts()[0].tone, 'success');
});

// ------------------------------------------------------------------ start(): plugin messages, timers, lease
test('start: plugin messages update the page; stop removes every listener and timer', async () => {
  s.tab = 'dash'; s.hidden = false;
  const visBefore = docListeners.get('visibilitychange')?.size ?? 0;
  const stop = store.start();
  await flush();
  assert.equal(s.phase, 'connected');
  const status = (o: Fake = {}) => ({ type: 'status', data: { state: 'idle', extruders: [{ temp: 200, target: 200 }], bed: { temp: 60, target: 60 }, heads: [], ...o } });

  deliver(status({ bindings: { 3: 4 } }));
  assert.deepEqual(s.history, { 0: [200], bed: [60] });
  assert.deepEqual(s.bindings, { 3: 4 });
  deliver(status());
  assert.deepEqual(s.history['0'], [200], 'one reading per 5 s');
  mock.timers.tick(store.HISTORY_EVERY_MS);
  deliver(status({ extruders: [{ temp: 201 }], bed: undefined }));
  assert.deepEqual(s.history, { 0: [200, 201], bed: [60, null] });

  posted.length = 0;
  deliver(status({ firmware: { kind: 'extended', version: '2.1' } }));
  assert.equal(s.info?.firmware.kind, 'extended');
  assert.equal(sent('requirements').length, 1);
  deliver(status({ firmware: { kind: 'extended', version: '2.1' } }));
  assert.equal(sent('requirements').length, 1);
  deliver({ type: 'status', data: null });
  assert.equal(s.status, null);

  deliver({ type: 'offline', error: 'printer away' });
  assert.equal(s.offline, 'printer away');
  deliver({ type: 'offline' });
  assert.equal(s.offline, '');

  s.camOn = false;
  deliver({ type: 'frame', image: 'data:1' });
  deliver({ type: 'camera_error', error: 'x' });
  assert.equal(s.frame, 'data:1');
  s.camOn = true;
  deliver({ type: 'camera_error' });
  assert.deepEqual([s.frame, s.camError], ['', '']);
  deliver({ type: 'camera_error', error: 'no camera' });
  assert.equal(s.camError, 'no camera');
  deliver({ type: 'frame', image: 'data:2' });
  assert.deepEqual([s.frame, s.camError], ['data:2', '']);
  s.video = true;   // the page's own player shows the video
  deliver({ type: 'video', data: 'AA==', key: true });
  assert.equal(s.video, true, 'the card handles the video itself');
  deliver({ type: 'frame', image: 'data:3' });
  assert.deepEqual([s.video, s.frame], [false, 'data:3'], 'single pictures take over');
  s.video = true;
  deliver({ type: 'camera_error', error: 'gone' });
  assert.deepEqual([s.video, s.camError], [false, 'gone']);

  s.scrOn = false;
  deliver({ type: 'screen', image: 'scr' });
  deliver({ type: 'screen_error', error: 'x' });
  assert.equal(s.screen, 'scr');
  s.scrOn = true;
  deliver({ type: 'screen_error', error: 'no screen' });
  assert.deepEqual([s.screen, s.screenError], ['', 'no screen']);
  deliver({ type: 'screen_error' });
  assert.equal(s.screenError, '');

  s.reqChecking = true;
  deliver({ type: 'requirements', items: 'bad' });
  assert.equal(s.reqChecking, true);
  deliver({ type: 'requirements', items: [{ id: 'spooler', status: 'missing', details: {} }] });
  assert.equal(s.reqChecking, false);

  deliver({ type: 'notice', text: 'Hello' });
  deliver({ type: 'notice' });
  assert.deepEqual(toasts().map(x => x.tone), ['info', 'info']);
  clearToasts();
  deliver({ type: 'reply', error: 'stray' });
  deliver({ type: 'reply' });
  assert.equal(toasts().length, 1);

  deliver({ type: 'show_tab', tab: 'files' });
  assert.equal(s.tab, 'dash');
  deliver({ type: 'show_tab', tab: 'settings' });
  assert.deepEqual([s.tab, s.settingsPage], ['settings', 'print-setup']);
  s.tab = 'dash';

  deliver({ type: 'unknown_kind' });

  stop();
  assert.equal(docListeners.get('visibilitychange')?.size ?? 0, visBefore);
  posted.length = 0;
  mock.timers.tick(60_000);
  assert.equal(sent('lease').length, 0);
});

test('start: cached spools show until Spoolman answers, only when nothing is shown yet', async () => {
  answers.spools = 'hang';
  answers.hello = 'hang';
  const stop = store.start();
  deliver({ type: 'spools_cached', spools: [{ id: 1 }], bindings: { 0: 1 } });
  assert.deepEqual(s.spools, [{ id: 1 }]);
  assert.equal(s.spoolsStale, true);
  deliver({ type: 'spools_cached', spools: [{ id: 2 }] });
  assert.deepEqual(s.spools, [{ id: 1 }]);
  s.spools = [];
  deliver({ type: 'spools_cached', spools: [{ id: 3 }], stale: false });
  assert.deepEqual([s.spools, s.bindings, s.spoolsStale], [[{ id: 3 }], {}, false]);
  s.spools = [];
  deliver({ type: 'spools_cached', spools: [] });
  deliver({ type: 'spools_cached', spools: 'x' });
  assert.deepEqual(s.spools, []);
  stop();
});

test('start: a status from an unreachable printer says hello again, once', async () => {
  answers.hello = { error: 'away' };
  const stop = store.start();
  await flush();
  assert.equal(s.phase, 'unreachable');
  answers.hello = 'hang';
  posted.length = 0;
  deliver({ type: 'status', data: { state: 'idle', extruders: [], bed: { temp: 20, target: 0 }, heads: [] } });
  assert.equal(sent('hello').length, 1);
  s.phase = 'unreachable';
  deliver({ type: 'status', data: { state: 'idle', extruders: [], bed: { temp: 20, target: 0 }, heads: [] } });
  assert.equal(sent('hello').length, 1, 'a hello already in flight');
  stop();
});

test('start: selection_changed says hello; config and rfid reach their handlers until removed', async () => {
  const stop = store.start();
  await flush();
  posted.length = 0;
  deliver({ type: 'selection_changed' });
  assert.equal(sent('hello').length, 1);
  const configs: unknown[] = [], tags: unknown[] = [];
  const offC = store.onConfig(m => configs.push(m));
  const offR = store.onRfid(m => tags.push(m));
  deliver({ type: 'config', settings: {} });
  deliver({ type: 'rfid', heads: [] });
  offC(); offR();
  deliver({ type: 'config', settings: {} });
  deliver({ type: 'rfid', heads: [] });
  assert.equal(configs.length, 1);
  assert.equal(tags.length, 1);
  assert.equal((s.config as Fake).type, 'config');
  stop();
});

test('start: the Spoolman re-read interval follows the config; restarted only when it changes', async () => {
  const stop = store.start();
  await flush();
  deliver({ type: 'config', settings: { spoolman_refresh_s: 60 } });
  assert.equal(s.refreshS, 60);
  deliver({ type: 'config', settings: { spoolman_refresh_s: 60 } });
  deliver({ type: 'config', settings: { spoolman_refresh_s: 'bad' } });
  assert.equal(s.refreshS, 30);
  posted.length = 0;
  mock.timers.tick(30_000);
  await flush();
  assert.ok(sent('spools').length >= 1);
  answers.spools = { error: 'down' };
  mock.timers.tick(30_000);
  await flush();
  assert.equal(s.spoolsRetrying, true);
  stop();
});

test('start: Spooler\'s link count changing re-reads Spoolman; a changed toolhead re-reads the presets', async () => {
  const stop = store.start();
  await flush();
  s.stock = stockView({ spooler: { state: 'active', text: '', links: 1 } }) as never;
  await flush();
  posted.length = 0;
  s.stock = stockView({ spooler: { state: 'active', text: '', links: 2 } }) as never;
  await flush();
  assert.equal(sent('spools').length, 1);
  posted.length = 0;
  deliver({ type: 'status', data: { state: 'idle', extruders: [], bed: { temp: 20, target: 0 }, heads: [{ loaded: true, type: 'PLA' }], rfid: [null, { uid: 'u' }] } });
  await flush();
  assert.equal(sent('preset_matches').length, 1);
  stop();
  s.stock = null;
});

test('start: the lease asks for the camera and screen only on the Dashboard, in view, with their widget', async () => {
  const stop = store.start();
  await flush();
  Object.assign(s, { tab: 'dash', hidden: false, camOn: true, scrOn: true, camSeen: true, scrSeen: false, widgets: ['camera', 'screen'], stock: stockView() });
  posted.length = 0;
  mock.timers.tick(2000);
  assert.deepEqual(sent('lease').at(-1), { type: 'lease', camera: true, mse: false, screen: false, stock: true });
  doc.hidden = true;
  docListeners.get('visibilitychange')!.forEach(f => f());
  assert.equal(s.hidden, true);
  assert.deepEqual(sent('lease').at(-1), { type: 'lease', camera: false, mse: false, screen: false, stock: false });
  doc.hidden = false;
  docListeners.get('visibilitychange')!.forEach(f => f());
  s.tab = 'stock';
  store.lease();
  assert.deepEqual(sent('lease').at(-1), { type: 'lease', camera: false, mse: false, screen: false, stock: true });
  posted.length = 0;
  mock.timers.tick(5000);
  assert.ok(sent('stock').length >= 1, 'stock read every 5 s while shown');
  s.tab = 'files';
  posted.length = 0;
  mock.timers.tick(10_000);
  assert.equal(sent('stock').length, 0);
  assert.equal(sent('usage').length, 0);
  s.tab = 'dash';
  mock.timers.tick(10_000);
  assert.ok(sent('usage').length >= 1);
  const before = s.now;
  mock.timers.tick(1000);
  assert.ok(s.now > before);
  stop();
  s.stock = null; s.camOn = false; s.scrOn = false; s.widgets = [];
});

test('the tracker sends with the printer\'s generation; a reported bridge error is a toast', async () => {
  answers.hello = { result: info({ generation: 9 }) };
  await store.hello(); await flush();
  answers.pause = { result: 'ok' };
  posted.length = 0;
  assert.deepEqual(await store.run({ key: 'pause', label: 'Pause', cmd: 'pause' }), { ok: true, result: 'ok' });
  assert.equal(sent('pause')[0].gen, 9);
  const bridge = await import('../../src/core/bridge.ts');
  bridge.reportError(new Error('handler failed'));
  assert.equal(toasts().at(-1)!.title, 'handler failed');
});

test('stale: a status older than 10 s, or offline, is stale', () => {
  s.phase = 'connected'; s.offline = '';
  s.status = { state: 'idle' } as never;
  s.statusAt = Date.now(); s.now = Date.now();
  assert.equal(store.stale.value, false);
  s.now = s.statusAt + 10_001;
  assert.equal(store.stale.value, true);
  s.now = s.statusAt;
  s.offline = 'x';
  assert.equal(store.stale.value, true);
  s.offline = ''; s.status = null;
});

// ------------------------------------------------------------------ settings
const config = (o: Fake = {}, settingsO: Fake = {}) => ({ type: 'config', mode: 'automagic', stored: {}, automations: [], spooler: {}, version: '1',
  settings: { host: '10.0.0.2', api_key: '••••', printer_name: 'Shop U1', spoolman_url: '', speed: 100, ...settingsO }, ...o });
let stopSettings: () => void = () => {};

test('settings: a config fills the form; nothing is dirty', async () => {
  const stopStore = store.start();
  await flush();
  const offSettings = settings.installSettings();
  stopSettings = () => { offSettings(); stopStore(); };
  deliver(config());
  assert.deepEqual({ ...settings.form, draft: undefined },
    { mode: 'automagic', host: '10.0.0.2', apiKey: '••••', name: 'Shop U1', spoolman: '', draft: undefined });
  assert.equal(settings.dirty.value, false);
  assert.equal(settings.valueOf('speed'), 100);
  assert.equal(settings.valueOf('nothing'), undefined);
});

test('settings: missing fields fill the defaults', () => {
  deliver(config({}, { host: undefined, api_key: undefined, printer_name: undefined, spoolman_url: undefined }));
  assert.deepEqual([settings.form.host, settings.form.apiKey, settings.form.name, settings.form.spoolman], ['', '', 'Snapmaker U1', '']);
  assert.equal(settings.dirty.value, false);
});

test('settings: a stored value wins over the effective one; typing makes the form dirty', () => {
  deliver(config({ stored: { speed: 120 } }));
  assert.equal(settings.valueOf('speed'), 120);
  settings.form.draft = { speed: 120 };
  assert.equal(settings.dirty.value, false);
  settings.form.draft = { speed: 90 };
  assert.equal(settings.dirty.value, true);
  assert.equal(settings.valueOf('speed'), 90);
});

test('settings: a config while the user is editing keeps the typed values; discard brings the saved ones back', () => {
  deliver(config());
  for (const [field, value] of [['host', ' 10.0.0.9 '], ['name', 'Other'], ['spoolman', 'http://sm'], ['apiKey', 'k'], ['mode', 'expert']] as const) {
    (settings.form as Fake)[field] = value;
    assert.equal(settings.dirty.value, true, field);
    deliver(config({ version: '2' }));
    assert.equal((settings.form as Fake)[field], value, field);
    settings.discard();
    assert.equal(settings.dirty.value, false, field);
  }
});

test('settings: save sends trimmed values, keeps the masked key out, and says Saved', async () => {
  deliver(config());
  Object.assign(settings.form, { host: ' 10.0.0.3 ', name: '  ', spoolman: ' http://sm ', draft: { speed: 100, flow: 95 } });
  answers.save_settings = { result: {} };
  answers.hello = 'hang';
  await settings.save();
  const m = sent('save_settings')[0];
  assert.deepEqual(m.settings, { mode: 'automagic', host: '10.0.0.3', printer_name: 'Snapmaker U1', spoolman_url: 'http://sm', flow: 95 });
  assert.equal(toasts()[0].tone, 'success');
  assert.deepEqual(settings.form.draft, {});
  assert.equal(settings.saving.value, false);
  assert.equal(sent('hello').length, 1);
});

test('settings: in expert mode every typed value is sent; a new key is trimmed', async () => {
  deliver(config());
  Object.assign(settings.form, { mode: 'expert', apiKey: ' secret ', draft: { speed: 100 } });
  answers.save_settings = { result: { connect_error: 'refused' } };
  answers.hello = 'hang';
  await settings.save();
  const m = sent('save_settings')[0];
  assert.equal(m.settings.speed, 100);
  assert.equal(m.settings.api_key, 'secret');
  assert.notEqual(toasts()[0].tone, 'error');   // saved, the printer just didn't answer: never an error tone (NEON M26)
});

test('settings: a failed save keeps what was typed', async () => {
  deliver(config());
  settings.form.draft = { speed: 50 };
  answers.save_settings = { error: 'disk full' };
  await settings.save();
  assert.deepEqual(settings.form.draft, { speed: 50 });
  assert.equal(toasts()[0].tone, 'error');
  assert.equal(settings.saving.value, false);
  settings.discard();
});

test('settings: save twice at once sends once; discard while saving does nothing; a config while saving refills', async () => {
  deliver(config());
  settings.form.host = 'x';
  let m: Fake | null = null;
  answers.save_settings = (x: Fake) => { m = x; return 'hang'; };
  answers.hello = 'hang';
  const a = settings.save();
  await settings.save();
  assert.equal(sent('save_settings').length, 1);
  settings.discard();
  assert.equal(settings.form.host, 'x');
  deliver(config({}, { host: 'saved' }));
  assert.equal(settings.form.host, 'saved');
  deliver({ type: 'reply', id: m!.id, result: {} });
  await a;
});

test('settings: a full save keeps only later edits and masks the submitted key', async () => {
  settings.discard();
  deliver(config());
  Object.assign(settings.form, { host: 'first', name: ' First ', apiKey: 'first key', draft: { flow: 90, speed: 80 } });
  answers.hello = answers.save_settings = 'hang';
  const a = settings.save();
  Object.assign(settings.form, { host: 'second', mode: 'expert', spoolman: 'http://second', draft: { flow: 90, speed: 75, extra: true } });
  deliver(config({}, { host: 'first', printer_name: 'First', flow: 90, speed: 80 }));
  deliver({ type: 'reply', id: sent('save_settings')[0].id, result: { saved: true } });
  await a;
  assert.deepEqual({ ...settings.form }, { host: 'second', mode: 'expert', name: 'First', apiKey: '••••',
    spoolman: 'http://second', draft: { speed: 75, extra: true } });
  assert.equal(settings.dirty.value, true);
  const b = settings.save();
  const next = sent('save_settings')[1];
  assert.deepEqual(next.settings, { host: 'second', mode: 'expert', printer_name: 'First', spoolman_url: 'http://second', speed: 75, extra: true });
  settings.form.apiKey = 'next key';
  deliver({ type: 'reply', id: next.id, error: 'could not save' });
  await b;
  assert.equal(settings.form.apiKey, 'next key');
  assert.deepEqual(settings.form.draft, { speed: 75, extra: true });
  assert.equal(settings.dirty.value, true);
  settings.discard();
});

test('settings: a switch saved while another save runs waits for it, never dropped', async () => {
  deliver(config());
  const replies: Fake[] = [];
  answers.save_settings = (x: Fake) => { replies.push(x); return 'hang'; };
  answers.hello = 'hang';
  const a = settings.save();
  const b = settings.saveOnly({ snapmaker_cloud: true });
  await flush();
  assert.equal(sent('save_settings').length, 1, 'the switch waits for the save in progress');
  deliver({ type: 'reply', id: replies[0].id, result: {} });
  await a;
  await flush();
  assert.equal(sent('save_settings').length, 2);
  assert.deepEqual(sent('save_settings')[1].settings, { snapmaker_cloud: true });
  deliver({ type: 'reply', id: replies[1].id, result: {} });
  assert.equal(await b, true);
});

test('settings: a switch saved alone keeps the drafts typed elsewhere when the config arrives first (U1-013)', async () => {
  deliver(config());
  settings.form.host = 'typed';
  let m: Fake | null = null;
  answers.save_settings = (x: Fake) => { m = x; return 'hang'; };
  answers.hello = 'hang';
  const b = settings.saveOnly({ snapmaker_cloud: true });
  await flush();
  deliver(config());   // the plugin posts its config before the reply
  assert.equal(settings.form.host, 'typed');
  assert.equal(settings.dirty.value, true);
  deliver({ type: 'reply', id: m!.id, result: {} });
  assert.equal(await b, true);
  assert.equal(settings.form.host, 'typed');
  settings.discard();
});

test('settings: language, theme and clock choices are saved through the plugin', () => {
  posted.length = 0;
  setLangPref('de'); setThemePref('dark'); setClockPref('24');
  assert.deepEqual(posted.map(p => [p.type, p.value]), [['ui_language', 'de'], ['ui_theme', 'dark'], ['ui_clock', '24']]);
  setLangPref('en');
});

test('settings: an RFID read is named per head, or applied at once with auto sync', () => {
  deliver(config());
  deliver({ type: 'rfid', heads: [0, 2], tags: { 0: { vendor: 'Snapmaker', type: 'PLA', sub_type: 'Matte' }, 2: { manufacturer: 'Elegoo', type: 'PETG' } } });
  assert.equal(toasts()[0].tone, 'info');
  assert.match(toasts()[0].body ?? toasts()[0].title, /T1 Snapmaker PLA Matte, T3 Elegoo PETG/);
  clearToasts();
  deliver({ type: 'rfid', heads: [1], tags: {} });
  assert.match(toasts()[0].body ?? toasts()[0].title, /T2/);
  posted.length = 0;
  deliver(config({}, { rfid_auto_sync: true }));
  deliver({ type: 'rfid', heads: [0], tags: {} });
  assert.deepEqual(sent('sync_project')[0], { type: 'sync_project', auto: true });
  stopSettings();
});

test('settings: save and discard without a config do nothing', async () => {
  settings.config.value = null;
  await settings.save();
  settings.discard();
  assert.equal(settings.dirty.value, false);
  assert.equal(sent('save_settings').length, 0);
});

// ------------------------------------------------------------------ thumbs
const fakeRow = () => ({}) as Element;

test('thumbs: without IntersectionObserver every row asks at once, two at a time, in order', async () => {
  const asked: Fake[] = [];
  answers.thumbnail = (m: Fake) => { asked.push(m); return 'hang'; };
  const gen = thumbs.newFolder();
  const got: string[] = [];
  for (let i = 0; i < 4; i++) thumbs.watchThumb(fakeRow(), gen, { path: `f${i}` }, src => got.push(src));
  assert.deepEqual(asked.map(m => m.args.path), ['f0', 'f1']);
  deliver({ type: 'reply', id: asked[0].id, result: 'img0' });
  await flush();
  assert.deepEqual(got, ['img0']);
  assert.deepEqual(asked.map(m => m.args.path), ['f0', 'f1', 'f2']);
  deliver({ type: 'reply', id: asked[1].id, error: 'no thumb' });
  await flush();
  assert.equal(asked.length, 4);
  deliver({ type: 'reply', id: asked[2].id, result: '' });
  deliver({ type: 'reply', id: asked[3].id, result: 'img3' });
  await flush();
  assert.deepEqual(got, ['img0', 'img3']);
});

test('thumbs: a new list drops what was waiting and late answers for the old one', async () => {
  const asked: Fake[] = [];
  answers.thumbnail = (m: Fake) => { asked.push(m); return 'hang'; };
  const old = thumbs.newFolder();
  const got: string[] = [];
  for (let i = 0; i < 3; i++) thumbs.watchThumb(fakeRow(), old, { path: `o${i}` }, src => got.push(src));
  const gen = thumbs.newFolder();
  thumbs.watchThumb(fakeRow(), old, { path: 'stale' }, src => got.push(src));
  thumbs.watchThumb(fakeRow(), gen, { path: 'n0' }, src => got.push(src));
  deliver({ type: 'reply', id: asked[0].id, result: 'old0' });
  await flush();
  deliver({ type: 'reply', id: asked[1].id, result: 'old1' });
  await flush();
  assert.deepEqual(asked.map(m => m.args.path), ['o0', 'o1', 'n0']);
  deliver({ type: 'reply', id: asked[2].id, result: 'new0' });
  await flush();
  assert.deepEqual(got, ['new0']);
});

test('thumbs: the cover queue is its own; a row that is gone leaves the queue', async () => {
  const asked: Fake[] = [];
  answers.timelapse_cover = (m: Fake) => { asked.push(m); return 'hang'; };
  const gen = thumbs.covers.reset();
  const offs = [0, 1, 2].map(i => thumbs.covers.watch(fakeRow(), gen, { v: i }, () => {}));
  offs[2]();
  deliver({ type: 'reply', id: asked[0].id, result: 'c0' });
  await flush();
  assert.deepEqual(asked.map(m => m.args.v), [0, 1]);
});

test('thumbs: with IntersectionObserver a row asks only once on screen; a row gone first asks nothing', async () => {
  const observed = new Set<Element>();
  let callback: (e: { isIntersecting: boolean; target: Element }[]) => void = () => {};
  g.IntersectionObserver = class {
    constructor(cb: typeof callback) { callback = cb; }
    observe(el: Element) { observed.add(el); }
    unobserve(el: Element) { observed.delete(el); }
  };
  const asked: Fake[] = [];
  answers.thumbnail = (m: Fake) => { asked.push(m); return 'hang'; };
  const gen = thumbs.newFolder();
  const a = fakeRow(), b = fakeRow(), c = fakeRow();
  thumbs.watchThumb(a, gen, { path: 'a' }, () => {});
  const offB = thumbs.watchThumb(b, gen, { path: 'b' }, () => {});
  thumbs.watchThumb(c, gen, { path: 'c' }, () => {});
  assert.equal(asked.length, 0);
  offB();
  assert.equal(observed.has(b), false);
  callback([{ isIntersecting: false, target: a }, { isIntersecting: true, target: c }, { isIntersecting: true, target: b }]);
  assert.deepEqual(asked.map(m => m.args.path), ['c']);
  assert.equal(observed.has(c), false);
  assert.equal(observed.has(a), true);
  delete g.IntersectionObserver;
});

test('Snapmaker Cloud: a read-only status turns every command off with its reason, emergency stop too', () => {
  const before = { phase: s.phase, status: s.status, offline: s.offline };
  const why = "Not available through Snapmaker Orca's connection";
  Object.assign(s, { phase: 'connected', offline: '', status: { state: 'printing', extruders: [], bed: { temp: 20, target: 0 }, heads: [], read_only: why } });
  assert.equal(store.controlsOff.value, why);
  assert.equal(store.estopReason.value, why);
  s.status = { ...s.status!, read_only: '' };
  assert.equal(store.controlsOff.value, '');
  assert.equal(store.estopReason.value, '');
  Object.assign(s, before);
});

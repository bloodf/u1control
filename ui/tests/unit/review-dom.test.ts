// Modules that touch window/document, run against small fakes (no browser): the host bridge, the in-page dialog,
// the decimal sign fix for InputNumber, the page language (i18n.ts), the primitive labels and the theme follower.
import { test, mock, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire, registerHooks } from 'node:module';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

// The page's sources import without extensions (Vite resolves them) and bridge.ts has a parameter property: resolve
// '.ts' / '/index.ts', transform that one file, and stand in for the CSS and JSON imports Vite would bundle.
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
function fakeEl(o: Fake = {}): Fake {
  return { style: { setProperty() {}, cssText: '' }, dataset: {}, classList: { toggle() {}, add() {}, remove() {}, contains: () => false },
    setAttribute() {}, appendChild() {}, remove() {}, isConnected: true, matches: () => false, querySelector: () => null,
    closest: () => null, getAttribute: () => null, focus() {}, ...o };
}
let bootText = JSON.stringify({ pref: 'de', clock: '12', theme: 'dark' });
const byFocusKey = new Map<string, Fake>();
const doc: Fake = {
  hidden: false, activeElement: null, documentElement: fakeEl(), body: fakeEl(), head: fakeEl(),
  getElementById: (id: string) => (id === 'u1-boot' ? { textContent: bootText } : null),
  createElement: () => fakeEl(),
  querySelector: (sel: string) => byFocusKey.get(/data-focus-key="(.*)"/.exec(sel)?.[1] ?? '') ?? null,
  addEventListener() {}, removeEventListener() {},
};
const store = new Map<string, string>();
let storageThrows = false;
const fakeStorage = {
  getItem: (k: string) => { if (storageThrows) throw new Error('denied'); return store.get(k) ?? null; },
  setItem: (k: string, v: string) => { if (storageThrows) throw new Error('denied'); store.set(k, v); },
  removeItem: (k: string) => { if (storageThrows) throw new Error('denied'); store.delete(k); },
};
let bg = 'rgb(30, 30, 30)';
let systemDark = false;
const mqListeners = new Set<() => void>();
let observers = 0;
const g = globalThis as Fake;
Object.assign(g, {
  document: doc, window: globalThis, CSS: { escape: (s: string) => s },
  getComputedStyle: () => ({ backgroundColor: bg }),
  matchMedia: () => ({ get matches() { return systemDark; }, addEventListener: (_: string, f: () => void) => mqListeners.add(f),
    removeEventListener: (_: string, f: () => void) => mqListeners.delete(f) }),
  MutationObserver: class { observe() { observers++; } disconnect() { observers--; } },
  location: { search: '' },
});
Object.defineProperty(g, 'localStorage', { value: fakeStorage, configurable: true });

const bridge = await import('../../src/core/bridge.ts');
const dialogMod = await import('../../src/core/dialog.ts');
const { acceptDot, decimalSign } = await import('../../src/core/decimal-input.ts');
const i18n = await import('../../src/core/i18n.ts');
const { boot } = await import('../../src/core/boot.ts');
const { primeLocale } = await import('../../src/core/prime-locale.ts');
const theme = await import('../../src/core/theme.ts');

const flush = async () => { for (let i = 0; i < 10; i++) await Promise.resolve(); };
afterEach(() => mock.timers.reset());

// ------------------------------------------------------------------ boot
test('boot: the page JSON block fills the boot payload over the defaults', () => {
  assert.equal(boot.mode, 'app');
  assert.equal(boot.version, 'dev');
  assert.equal(boot.pref, 'de');
});

// ------------------------------------------------------------------ bridge
test('bridge: without window.orca, post throws and a request rejects', async () => {
  assert.throws(() => bridge.post({ type: 'x' }), /OrcaSlicer bridge missing/);
  await assert.rejects(bridge.request({ type: 'x' }), /OrcaSlicer bridge missing/);
  assert.doesNotThrow(() => bridge.reportError(new Error('nobody listens yet')));
});

const posted: Fake[] = [];
let deliver: (m: unknown) => void = () => {};
let onMessageCalls = 0;
const submitted: unknown[] = [];

test('bridge: attach registers with the host once', () => {
  g.orca = { postMessage: (m: Fake) => posted.push(m), onMessage: (h: (m: unknown) => void) => { onMessageCalls++; deliver = h; } };
  bridge.attach();
  bridge.attach();
  assert.equal(onMessageCalls, 1);
});

test('bridge: a request posts its id and resolves with the matching reply', async () => {
  const p = bridge.request({ type: 'hello' });
  const id = posted.at(-1)!.id;
  assert.equal(posted.at(-1)!.type, 'hello');
  deliver({ type: 'reply', id, result: { ok: 1 } });
  assert.deepEqual(await p, { ok: 1 });
});

test('bridge: an error reply rejects with a ReplyError that says whether there was no printer', async () => {
  const a = bridge.request({ type: 'a' });
  deliver({ type: 'reply', id: posted.at(-1)!.id, error: 'no printer', no_target: true });
  await assert.rejects(a, (e: any) => e instanceof bridge.ReplyError && e.message === 'no printer' && e.noTarget === true);
  const b = bridge.request({ type: 'b' });
  deliver({ type: 'reply', id: posted.at(-1)!.id, error: 404, no_target: 'yes' });
  await assert.rejects(b, (e: any) => e.message === '404' && e.noTarget === false);
});

test('bridge: command sends cmd, empty args by default and the generation', () => {
  void bridge.command('pause');
  assert.deepEqual({ ...posted.at(-1), id: 0 }, { type: 'cmd', cmd: 'pause', args: {}, gen: undefined, id: 0 });
  void bridge.command('heat', { t: 1 }, 7);
  assert.equal(posted.at(-1)!.gen, 7);
});

test('bridge: other messages go to listeners; non-objects and unknown reply ids do not resolve anything', () => {
  const seen: unknown[] = [];
  const off = bridge.onMessage(m => seen.push(m));
  deliver(null);
  deliver('text');
  deliver({ type: 'status' });
  deliver({ type: 'reply', id: 99999, result: 1 });
  deliver({ type: 'reply', id: 'x' });
  assert.deepEqual(seen, [{ type: 'status' }, { type: 'reply', id: 99999, result: 1 }, { type: 'reply', id: 'x' }]);
  off();
  deliver({ type: 'status' });
  assert.equal(seen.length, 3);
});

test('bridge: a listener that throws is reported and the others still run', () => {
  const errors: unknown[] = [];
  const seen: unknown[] = [];
  bridge.setErrorSink(e => errors.push(e));
  const a = bridge.onMessage(() => { throw new Error('bad handler'); });
  const b = bridge.onMessage(m => seen.push(m));
  deliver({ type: 'x' });
  assert.equal((errors[0] as Error).message, 'bad handler');
  assert.equal(seen.length, 1);
  a(); b();
});

test('bridge: submit uses the host\'s submit when it has one', () => {
  assert.doesNotThrow(() => bridge.submit({ a: 1 }));
  g.orca.submit = (r: unknown) => submitted.push(r);
  bridge.submit({ a: 2 });
  assert.deepEqual(submitted, [{ a: 2 }]);
});

// ------------------------------------------------------------------ decimal-input
class FakeInput { typed: string[] = []; dispatchEvent(e: { key: string }) { this.typed.push(e.key); return true; } }
g.HTMLInputElement = FakeInput;
g.KeyboardEvent = class { key: string; constructor(_t: string, o: { key: string }) { this.key = o.key; } };
function keyEvent(key: string, target: unknown) {
  const ev = { key, target, stopped: false, prevented: false, stopPropagation() { ev.stopped = true; }, preventDefault() { ev.prevented = true; } };
  return ev;
}
function pasteEvent(text: string | null, target: unknown) {
  const ev = { clipboardData: text == null ? null : { getData: () => text }, target, stopped: false, prevented: false,
    stopPropagation() { ev.stopped = true; }, preventDefault() { ev.prevented = true; } };
  return ev;
}

test('decimalSign: comma in de, es and pt-BR; point in en and zh-CN', () => {
  for (const l of ['de', 'es', 'pt-BR']) assert.equal(decimalSign(l), ',', l);
  for (const l of ['en', 'zh-CN']) assert.equal(decimalSign(l), '.', l);
});

test('acceptDot: in German a typed point is retyped as a comma', () => {
  const input = new FakeInput();
  const ev = keyEvent('.', input);
  acceptDot('de').onKeypressCapture(ev as never);
  assert.deepEqual(input.typed, [',']);
  assert.equal(ev.stopped && ev.prevented, true);
});

test('acceptDot: other keys, English and non-input targets are left alone', () => {
  const input = new FakeInput();
  const cases: [string, string, unknown][] = [['de', '5', input], ['en', '.', input], ['de', '.', {}]];
  for (const [locale, key, target] of cases) {
    const ev = keyEvent(key, target);
    acceptDot(locale).onKeypressCapture(ev as never);
    assert.equal(ev.prevented, false, `${locale} ${key}`);
  }
  assert.deepEqual(input.typed, []);
});

test('acceptDot: a pasted "2.5" becomes "2,5" in German, minus sign and leading point too', () => {
  for (const [text, want] of [['2.5', '2,5'], [' -.75 ', '-,75']]) {
    const input = new FakeInput();
    const ev = pasteEvent(text, input);
    acceptDot('de').onPasteCapture(ev as never);
    assert.equal(input.typed.join(''), want);
    assert.equal(ev.prevented, true);
  }
});

test('acceptDot: a paste that is not a plain decimal, has no clipboard, or is in English is left alone', () => {
  const input = new FakeInput();
  const cases: [string, string | null, unknown][] = [['de', '1.000,5', input], ['de', '25', input], ['de', null, input], ['en', '2.5', input], ['de', '2.5', {}]];
  for (const [locale, text, target] of cases) {
    const ev = pasteEvent(text, target);
    acceptDot(locale).onPasteCapture(ev as never);
    assert.equal(ev.prevented, false, `${locale} ${text}`);
  }
  assert.deepEqual(input.typed, []);
});

// ------------------------------------------------------------------ dialog
const { dialog, ask, prompt, choose, close, cancelDialog, restoreFocus } = dialogMod;

test('dialog: ask resolves with the answer; the opener gets the focus back after the leave transition', async () => {
  let focused = 0;
  doc.activeElement = fakeEl({ matches: () => true, focus: () => { focused++; } });
  const p = ask({ title: 'Stop?', text: 'Really', yes: 'Stop', danger: true });
  await flush();
  assert.equal(dialog.visible, true);
  assert.equal(dialog.danger, true);
  assert.equal(dialog.yes, 'Stop');
  close(true);
  assert.equal(await p, true);
  await restoreFocus();
  assert.equal(focused, 1);
});

test('dialog: a new request clears the previous one\'s yes, no and input', async () => {
  const p = prompt({ title: 'Name', text: '', input: { label: 'N', value: 'abc' }, no: 'Back' });
  await flush();
  assert.equal(dialog.inputValue, 'abc');
  assert.equal(dialog.no, 'Back');
  close('typed');
  assert.equal(await p, 'typed');
  await restoreFocus();
  const q = choose({ title: 'Pick', text: '', choices: [{ value: 'a', label: 'A' }] });
  await flush();
  assert.equal(dialog.no, undefined);
  assert.equal(dialog.input, undefined);
  assert.equal(dialog.inputValue, '');
  cancelDialog();
  assert.equal(await q, null);
  await restoreFocus();
});

test('dialog: opening while another is open answers the first with its cancel value', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  const first = prompt({ title: 'A', text: '', input: { label: '', value: '' } });
  await flush();
  const second = ask({ title: 'B', text: '' });
  assert.equal(await first, null);
  mock.timers.tick(600);
  await flush();
  assert.equal(dialog.title, 'B');
  close(true);
  assert.equal(await second, true);
  await restoreFocus();
});

test('dialog: a second dialog waits for the first one\'s leave transition (600 ms at most)', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  const a = ask({ title: 'A', text: '' });
  await flush();
  close(false);
  await a;
  const b = ask({ title: 'B', text: '' });
  await flush();
  assert.equal(dialog.visible, false);
  mock.timers.tick(599); await flush();
  assert.equal(dialog.visible, false);
  mock.timers.tick(1); await flush();
  assert.equal(dialog.title, 'B');
  cancelDialog();
  assert.equal(await b, false);
  await restoreFocus();
});

test('dialog: two requests while the last one leaves: the earlier is answered with its cancel value, the later shows', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  const a = ask({ title: 'A', text: '' });
  await flush();
  close(true);
  await a;
  let b: unknown = 'pending', c: unknown = 'pending';
  ask({ title: 'B', text: '' }).then(v => { b = v; });
  prompt({ title: 'C', text: '', input: { label: 'x', value: '' } }).then(v => { c = v; });
  mock.timers.tick(600); await flush();
  assert.equal(b, false);
  assert.equal(dialog.title, 'C');
  close('typed'); await flush();
  assert.equal(c, 'typed');
  await restoreFocus();
});

test('dialog: a dialog queued behind a leave transition can be cancelled, by all or by its own id only (#304)', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  const first = ask({ title: 'A', text: '', testId: 'standby-confirm' });
  await flush();
  close('extra');
  await first;
  // queued, not shown yet: a printer change (store reset) cancels it
  const home = ask({ title: 'Home?', text: '', testId: 'standby-home' });
  await flush();
  assert.equal(dialog.visible, false);
  cancelDialog();
  assert.equal(await home, false);
  mock.timers.tick(600); await flush();
  assert.equal(dialog.visible, false, 'the cancelled question never opens');
  // a safety watcher's own ids cancel its queued question...
  const again = ask({ title: 'Home?', text: '', testId: 'standby-home' });
  await flush();
  cancelDialog(['standby-confirm', 'standby-home']);
  assert.equal(await again, false);
  // ...but never an unrelated one such as the emergency stop (no id), queued or shown
  let estop: unknown = 'pending';
  ask({ title: 'Emergency stop?', text: '', danger: true }).then(v => { estop = v; });
  await flush();
  cancelDialog(['standby-confirm', 'standby-home']);
  mock.timers.tick(600); await flush();
  assert.equal(dialog.visible, true);
  assert.equal(dialog.title, 'Emergency stop?');
  cancelDialog(['standby-confirm', 'standby-home']);
  assert.equal(dialog.visible, true);
  close(true); await flush();
  assert.equal(estop, true);
  await restoreFocus();
});

test('dialog: cancelDialog with nothing open does nothing', () => {
  assert.doesNotThrow(() => cancelDialog());
  assert.equal(dialog.visible, false);
});

test('dialog: restoreFocus does nothing while a following dialog is open', async () => {
  let focused = 0;
  doc.activeElement = fakeEl({ matches: () => true, focus: () => { focused++; } });
  const a = ask({ title: 'A', text: '' });
  await flush();
  close(true);
  await a;
  const b = ask({ title: 'B', text: '' });
  await restoreFocus();     // marks the first hidden: B opens before the focus would move
  await flush();
  assert.equal(dialog.visible, true);
  assert.equal(focused, 0);
  close(false);
  await b;
  await restoreFocus();
  assert.equal(focused, 1);
});

test('dialog: a re-rendered opener is found by its data-focus-key, focusing the control inside it', async () => {
  let focused = '';
  const inner = fakeEl({ focus: () => { focused = 'inner'; } });
  const wrapper = fakeEl({ getAttribute: () => 'row-7' });
  doc.activeElement = fakeEl({ isConnected: true, closest: () => wrapper });
  const p = ask({ title: 'A', text: '' });
  await flush();
  doc.activeElement.isConnected = false;
  byFocusKey.set('row-7', fakeEl({ matches: () => false, querySelector: () => inner }));
  close(true);
  await p;
  await restoreFocus();
  assert.equal(focused, 'inner');
  byFocusKey.clear();
});

test('dialog: a gone opener without a focus key focuses nothing and does not throw', async () => {
  doc.activeElement = null;
  const p = ask({ title: 'A', text: '' });
  await flush();
  close(true);
  await p;
  await assert.doesNotReject(restoreFocus());
});

// ------------------------------------------------------------------ i18n
test('i18n: the plugin\'s saved language and clock come from boot', () => {
  assert.equal(i18n.langPref.value, 'de');
  assert.equal(i18n.locale.value, 'de');
  assert.equal(i18n.clockPref.value, '12');
  assert.equal(i18n.t('dur.m', { m: 5 }), '5 min');
});

test('i18n: tMaybe uses the text for a known key, the raw value otherwise', () => {
  assert.equal(i18n.tMaybe('ok.settings', 'raw'), i18n.t('ok.settings'));
  assert.equal(i18n.tMaybe('no.such.key', 'raw'), 'raw');
});

test('i18n: tn picks the plural form and passes n', () => {
  i18n.setLangPref('en');
  assert.equal(i18n.tn('stock.spools', 1), '1 spool');
  assert.match(i18n.tn('stock.spools', 3), /^3 /);
});

test('i18n: setLangPref persists through the plugin and the local cache; auto clears the cache', () => {
  const saved: unknown[] = [];
  i18n.onLangPref(v => saved.push(v));
  i18n.setLangPref('pl');
  assert.equal(store.get('u1control.lang'), 'pl');
  assert.equal(i18n.locale.value, 'pl');
  i18n.setLangPref('auto');
  assert.equal(store.has('u1control.lang'), false);
  assert.deepEqual(saved, ['pl', 'auto']);
});

test('i18n: auto follows the host language, then the browser', () => {
  i18n.setLangPref('auto');
  i18n.setHostLanguage('cs_CZ');
  assert.equal(i18n.locale.value, 'cs');
  assert.equal(i18n.autoLocale.value, 'cs');
  i18n.setHostLanguage(null);
  assert.equal(i18n.locale.value, 'en');
});

test('i18n: a refused local cache never breaks setting the language', () => {
  storageThrows = true;
  try { assert.doesNotThrow(() => i18n.setLangPref('es')); } finally { storageThrows = false; }
  assert.equal(i18n.locale.value, 'es');
});

test('i18n: setClockPref ignores unknown values and persists known ones', () => {
  const saved: unknown[] = [];
  i18n.onClockPref(v => saved.push(v));
  i18n.setClockPref('13' as never);
  assert.equal(i18n.clockPref.value, '12');
  i18n.setClockPref('24');
  assert.equal(i18n.clockPref.value, '24');
  assert.deepEqual(saved, ['24']);
});

test('i18n: fmt follows the page language', () => {
  i18n.setLangPref('de');
  assert.equal(i18n.fmt.number(1.5, 1), '1,5');
  assert.equal(i18n.fmt.grams(1500), '1.500 g');
  assert.equal(i18n.fmt.bytes(2_500_000), '2,5 MB');
  assert.equal(i18n.fmt.duration(3660), '1 h 1 min');
  assert.equal(typeof i18n.fmt.dateTime(0), 'string');
});

test('i18n: ago is seconds under a minute, minutes under an hour, else the time; never negative', () => {
  i18n.setLangPref('de');
  assert.equal(i18n.fmt.ago(null), '');
  assert.equal(i18n.fmt.ago(1000, 1030), 'vor 30 s');
  assert.equal(i18n.fmt.ago(1000, 990), 'vor 0 s');
  assert.equal(i18n.fmt.ago(1000, 1000 + 125), 'vor 2 min');
  assert.equal(i18n.fmt.ago(1000, 1000 + 7200), `um ${i18n.fmt.time(1000)}`);
  assert.equal(typeof i18n.fmt.ago(Date.now() / 1000), 'string');
});

// ------------------------------------------------------------------ prime-locale
test('primeLocale: foundation UI labels for es, de, zh-CN, pl, cs, ru and pt-BR; none for English', () => {
  assert.equal(primeLocale('es')?.accept, 'Confirmar');
  assert.equal(primeLocale('cs')?.aria?.close, 'Zavřít');
  assert.equal(primeLocale('ru')?.aria?.close, 'Закрыть');
  assert.equal(primeLocale('pt-BR')?.reject, 'Voltar');
  assert.equal(primeLocale('en'), undefined);
});

// ------------------------------------------------------------------ theme
test('theme: the saved preference comes from boot; unknown values are refused', () => {
  assert.equal(theme.themePref.value, 'dark');
  const saved: unknown[] = [];
  theme.onThemePref(v => saved.push(v));
  theme.setThemePref('sepia' as never);
  assert.equal(theme.themePref.value, 'dark');
  theme.setThemePref('auto');
  assert.deepEqual(saved, ['auto']);
});

test('detectTheme: the host background decides; dark under 128 luminance', () => {
  bg = 'rgb(30, 30, 30)'; assert.equal(theme.detectTheme(), 'dark');
  bg = 'rgb(240, 240, 240)'; assert.equal(theme.detectTheme(), 'light');
  bg = 'rgba(240, 240, 240, 1)'; assert.equal(theme.detectTheme(), 'light');
});

test('detectTheme: no host colour (transparent or unreadable) follows the system', () => {
  for (const c of ['rgba(0, 0, 0, 0)', 'transparent', '']) {
    bg = c;
    systemDark = true; assert.equal(theme.detectTheme(), 'dark', c);
    systemDark = false; assert.equal(theme.detectTheme(), 'light', c);
  }
});

test('followHostTheme: applies once per change, reacts to the preference and stops cleanly', () => {
  mock.timers.enable({ apis: ['setInterval'] });
  theme.setThemePref('auto');
  bg = 'rgb(240, 240, 240)';
  const seen: string[] = [];
  const stop = theme.followHostTheme(t => seen.push(t));
  assert.deepEqual(seen, ['light']);
  mock.timers.tick(3000);
  assert.deepEqual(seen, ['light']);
  bg = 'rgb(10, 10, 10)';
  mock.timers.tick(3000);
  assert.deepEqual(seen, ['light', 'dark']);
  theme.setThemePref('light');
  assert.deepEqual(seen, ['light', 'dark', 'light']);
  mqListeners.forEach(f => f());
  assert.equal(seen.length, 3);
  assert.equal(observers, 1);
  stop();
  assert.equal(mqListeners.size, 0);
  assert.equal(observers, 0);
  bg = 'rgb(240, 240, 240)';
  theme.setThemePref('auto');
});

test('followHostTheme: ?theme= in the page address wins over the preference', () => {
  g.location.search = '?theme=dark';
  theme.setThemePref('light');
  const seen: string[] = [];
  const stop = theme.followHostTheme(t => seen.push(t));
  theme.setThemePref('auto');
  stop();
  assert.deepEqual(seen, ['dark']);
  g.location.search = '';
});

test('followHostTheme: works without a change callback', () => {
  theme.setThemePref('dark');
  const stop = theme.followHostTheme();
  assert.doesNotThrow(() => theme.setThemePref('light'));
  stop();
});

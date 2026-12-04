// Edge cases of the page's pure rules (no DOM): spool levels, locale formats, input parsing, the figure, the
// Spoolman re-read timer's user-busy check and the command tracker's less travelled paths.
import { test, mock, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { headColours, headFraction, levelTone, loadable, present, spoolFraction, unloadable } from '../../src/core/spool-level.ts';
import { formats, interpolate, isClock, isLocale, normalizeLocale, pluralKey, resolveLocale } from '../../src/core/i18n-core.ts';
import { boundHeads, colourFar, coverMode, exceptionParts, family, fileKind, folderTree, heaterPhase, moveTargets, overEnglish, parseSpeed,
  parseTarget, reprintParts, rootOf, setupWarnings, warningKey, withLink } from '../../src/core/logic.ts';
import { colourName, figureSpools, parseHex } from '../../src/core/figure.ts';
import { autoRefresh, nextDelayS, userBusy } from '../../src/core/autorefresh.ts';
import { Tracker, message, split, DEFAULT_TIMEOUT_MS } from '../../src/core/tracker.ts';
import { clearToasts, toastList } from '@orca-plugins/ui-foundation/src/components/toast.ts';

afterEach(() => { clearToasts(); mock.timers.reset(); });

// ------------------------------------------------------------------ spool-level
test('spool fraction clamps over-full and negative weights to 0..1', () => {
  assert.equal(spoolFraction(1200, 1000), 1);
  assert.equal(spoolFraction(-50, 1000), 0);
});

test('spool fraction is null for a zero or negative initial weight', () => {
  assert.equal(spoolFraction(10, 0), null);
  assert.equal(spoolFraction(10, -1), null);
});

test('head fraction is null when the head is not loaded even with a linked spool', () => {
  assert.equal(headFraction(false, { remaining: 500, initial: 1000 }), null);
  assert.equal(headFraction(true, null), null);
  assert.equal(headFraction(true, { remaining: 250, initial: 1000 }), 0.25);
});

test('level tone: critical wins over low; exactly 5 % is not critical; unknown fraction follows low', () => {
  assert.equal(levelTone(0.01, true), 'critical');
  assert.equal(levelTone(0.05), 'normal');
  assert.equal(levelTone(null, true), 'low');
  assert.equal(levelTone(null), 'normal');
});

test('present: null or undefined heads are not present', () => {
  assert.equal(present(null), false);
  assert.equal(present(undefined), false);
  assert.equal(present({}), false);
});

test('unloadable: a loaded head is unloadable unless the feeder says the filament is at the inlet', () => {
  assert.equal(unloadable({ loaded: true }), true);
  assert.equal(unloadable({ loaded: true }, null), true);
  assert.equal(unloadable({ loaded: true }, 'load_finish'), true);
  for (const st of ['preload_finish', 'wait_insert', 'unload_finish']) assert.equal(unloadable({ loaded: true }, st), false);
  assert.equal(unloadable({ unnamed: true }, 'printing'), true);
  assert.equal(unloadable(null, 'load_finish'), false);
});

test('loadable: with a feeder state, filament detected and not yet loaded', () => {
  assert.equal(loadable({ loaded: false }, { state: 'wait_insert', detected: true }), true);
  assert.equal(loadable({ loaded: false }, { state: 'wait_insert', detected: false }), false);
  assert.equal(loadable({ loaded: false }, { state: 'wait_insert' }), false);
  assert.equal(loadable({ loaded: true }, { state: 'load_finish', detected: true }), false);
});

test('loadable: without a feeder state, only an empty head', () => {
  assert.equal(loadable({ loaded: false }, null), true);
  assert.equal(loadable({ loaded: false }, { state: '' }), true);
  assert.equal(loadable({ loaded: true }, undefined), false);
  assert.equal(loadable({ unnamed: true }, {}), false);
  assert.equal(loadable(null, null), true);
});

test('head colours: a linked spool with only a multi list wins over the printer', () => {
  assert.deepEqual(headColours({ colours: ['#111111', '#222222'] }, { colours: ['#333333', '#444444'] }), ['#111111', '#222222']);
});

test('head colours: a linked spool with one colour and no list is one colour (null), not the printer\'s list', () => {
  assert.equal(headColours({ colour: '#ff0000' }, { colours: ['#333333', '#444444'] }), null);
});

test('head colours: a spool with no colour at all falls back to the printer\'s list', () => {
  assert.deepEqual(headColours({ colour: null, colours: [] }, { colours: ['#333333', '#444444'] }), ['#333333', '#444444']);
  assert.equal(headColours(null, null), null);
  assert.equal(headColours(undefined, { colours: ['#333333'] }), null);
});

// ------------------------------------------------------------------ i18n-core
test('isLocale and isClock accept only their values', () => {
  assert.equal(isLocale('pt-BR'), true);
  assert.equal(isLocale('pt'), false);
  assert.equal(isLocale(null), false);
  for (const v of ['auto', '24', '12']) assert.equal(isClock(v), true);
  for (const v of [24, '', 'AUTO', null]) assert.equal(isClock(v), false);
});

test('normalizeLocale: blanks and non-strings are null; whitespace and case are ignored', () => {
  assert.equal(normalizeLocale(''), null);
  assert.equal(normalizeLocale('   '), null);
  assert.equal(normalizeLocale(42), null);
  assert.equal(normalizeLocale(' DE_at '), 'de');
  assert.equal(normalizeLocale('zh_Hant_TW'), 'zh-CN');
  assert.equal(normalizeLocale('fr'), null);
});

test('resolveLocale: an empty browser list and unknown host fall back to English', () => {
  assert.equal(resolveLocale('auto', 'xx', []), 'en');
  assert.equal(resolveLocale('auto', null, ['fr-FR', 'cs-CZ']), 'cs');
});

test('interpolate: no params leaves placeholders; an unknown placeholder stays as written', () => {
  assert.equal(interpolate('{a} {b}'), '{a} {b}');
  assert.equal(interpolate('{a} {b}', { a: 0 }), '0 {b}');
  assert.equal(interpolate('{a}', { a: null }), 'null');
});

test('pluralKey: Portuguese 0 is "other", not "one"', () => {
  assert.equal(pluralKey('pt-BR', 'files', 0), 'files_other');
  assert.equal(pluralKey('pt-BR', 'files', 1), 'files_one');
});

test('pluralKey: a dictionary without the language form falls back to one/other', () => {
  assert.equal(pluralKey('pl', 'files', 3, { files_one: '', files_other: '' }), 'files_other');
  assert.equal(pluralKey('pl', 'files', 3, { files_few: '' }), 'files_few');
  assert.equal(pluralKey('pl', 'files', 1, {}), 'files_one');
});

const en = formats('en', { hm: '{h} h {m} min', m: '{m} min' });

test('grams: null and undefined read "? g"; rounds to whole grams', () => {
  assert.equal(en.grams(null), '? g');
  assert.equal(en.grams(undefined), '? g');
  assert.equal(en.grams(1234.6), '1,235 g');
});

test('bytes: null is empty; kB under a megabyte, MB, GB above', () => {
  assert.equal(en.bytes(null), '');
  assert.equal(en.bytes(undefined), '');
  assert.equal(en.bytes(1500), '2 kB');
  assert.equal(en.bytes(2_500_000), '2.5 MB');
  assert.equal(en.bytes(3_210_000_000), '3.2 GB');
});

test('bytes: a size that rounds to 1,000 of a unit is shown in the next unit', () => {
  assert.equal(en.bytes(1e6), '1 MB');
  assert.equal(en.bytes(999_950), '1 MB');
  assert.equal(en.bytes(999_499), '999 kB');
  assert.equal(en.bytes(1e9), '1 GB');
  assert.equal(en.bytes(999_960_000), '1 GB');
});

test('duration: a negative time left reads as zero minutes, never "-1 h -1 min"', () => {
  assert.equal(en.duration(-30), en.duration(0));
});

test('target: a small positive value that rounds to 0 is refused, never turned into off', () => {
  assert.deepEqual(parseTarget('0.4', 320), { kind: 'invalid' });
  assert.deepEqual(parseTarget(0.2, 320), { kind: 'invalid' });
  assert.deepEqual(parseTarget('0', 320), { kind: 'off' });
  assert.deepEqual(parseTarget('0,0', 320), { kind: 'off' });
});

test('duration: unknown, NaN and infinite read a dash', () => {
  assert.equal(en.duration(null), '—');
  assert.equal(en.duration(undefined), '—');
  assert.equal(en.duration(NaN), '—');
  assert.equal(en.duration(Infinity), '—');
});

test('duration: under an hour has minutes only; an hour or more has hours and minutes', () => {
  assert.equal(en.duration(0), '0 min');
  assert.equal(en.duration(3599), '59 min');
  assert.equal(en.duration(3600), '1 h 0 min');
  assert.equal(en.duration(3 * 3600 + 25 * 60 + 59), '3 h 25 min');
});

test('number: fixed digits; default is whole', () => {
  assert.equal(en.number(3.14159, 2), '3.14');
  assert.equal(en.number(2.5), '3');
  assert.equal(formats('de', { hm: '', m: '' }).number(1.5, 1), '1,5');
});

test('clock preference: 12 forces AM/PM, 24 forbids it, auto keeps the language default', () => {
  const at = Date.UTC(2026, 0, 2, 15, 4) / 1000;
  const tz = process.env.TZ;
  process.env.TZ = 'UTC';
  try {
    assert.match(formats('en', { hm: '', m: '' }, '12').time(at), /PM/);
    assert.doesNotMatch(formats('en', { hm: '', m: '' }, '24').time(at), /PM/);
    assert.match(formats('de', { hm: '', m: '' }, '12').dateTime(at), /PM|nachm/i);
    assert.equal(typeof formats('en', { hm: '', m: '' }).dateTime(at), 'string');
  } finally { if (tz === undefined) delete process.env.TZ; else process.env.TZ = tz; }
});

// ------------------------------------------------------------------ logic
test('parseTarget: numbers pass through; a decimal comma is read as a point', () => {
  assert.deepEqual(parseTarget(215, 320), { kind: 'heat', value: 215 });
  assert.deepEqual(parseTarget('215,6', 320), { kind: 'heat', value: 216 });
  assert.deepEqual(parseTarget(' 60 ', 110), { kind: 'heat', value: 60 });
});

test('parseTarget: the limit itself is allowed, just above is refused', () => {
  assert.deepEqual(parseTarget(320, 320), { kind: 'heat', value: 320 });
  assert.deepEqual(parseTarget(320.01, 320), { kind: 'invalid' });
});

test('parseTarget: NaN, Infinity, text and negatives are invalid', () => {
  for (const v of [NaN, Infinity, 'abc', '-1', -0.5, '1.000,5']) assert.deepEqual(parseTarget(v, 320), { kind: 'invalid' }, String(v));
});

test('parseTarget: null and undefined are empty', () => {
  assert.deepEqual(parseTarget(null, 320), { kind: 'empty' });
  assert.deepEqual(parseTarget(undefined, 320), { kind: 'empty' });
});

test('heaterPhase: within 2 degrees either way is at target; non-finite reading is unknown', () => {
  assert.equal(heaterPhase(198, 200), 'target');
  assert.equal(heaterPhase(202, 200), 'target');
  assert.equal(heaterPhase(197.9, 200), 'heating');
  assert.equal(heaterPhase(202.1, 200), 'cooling');
  assert.equal(heaterPhase(NaN, 200), null);
  assert.equal(heaterPhase(25, NaN), null);
  assert.equal(heaterPhase(null, -5), 'off');
});

test('parseSpeed: 10..300 rounded; empty, out of range and text are null', () => {
  assert.equal(parseSpeed('10'), 10);
  assert.equal(parseSpeed(300), 300);
  assert.equal(parseSpeed(150.4), 150);
  for (const v of [null, undefined, '', '9.9', 301, 'fast', NaN]) assert.equal(parseSpeed(v), null, String(v));
});

test('exceptionParts: a bare string or number is the message; blank fields are skipped', () => {
  assert.deepEqual(exceptionParts('nozzle_clog detected'), { name: 'Nozzle clog detected', code: '' });
  assert.deepEqual(exceptionParts(42), { name: '42', code: '' });
  assert.deepEqual(exceptionParts({ msg: '  ', message: 'heater fault', id: 7 }), { name: 'Heater fault', code: '7' });
  assert.deepEqual(exceptionParts(null), { name: '', code: '' });
  assert.deepEqual(exceptionParts({ desc: '__', code: ' E1 ' }), { name: '', code: 'E1' });
});

test('reprintParts: non-objects and missing fields give no file and no layer', () => {
  assert.deepEqual(reprintParts(null), { file: '', layer: null });
  assert.deepEqual(reprintParts('x'), { file: '', layer: null });
  assert.deepEqual(reprintParts({ file: '  ', path: 'C:\\prints\\a.gcode', current_layer: NaN, print_layer: 12 }), { file: 'a.gcode', layer: 12 });
  assert.deepEqual(reprintParts({ file: 'dir/' }), { file: '', layer: null });
});

test('coverMode: string idle and keep-warm, unknown numbers are empty', () => {
  assert.equal(coverMode('idle'), 'idle');
  assert.equal(coverMode(3), 'keep-warm');
  assert.equal(coverMode('keep-warm'), 'keep-warm');
  assert.equal(coverMode(4), '');
  assert.equal(coverMode('1'), '');
  assert.equal(coverMode(undefined), '');
});

test('family: the first run of letters, upper-cased; none is empty', () => {
  assert.equal(family('pla+'), 'PLA');
  assert.equal(family('  petg-cf'), 'PETG');
  assert.equal(family(null), '');
  assert.equal(family('123'), '');
});

test('setupWarnings: a filament mapped to no head is skipped; same family is no warning', () => {
  const heads = [{ index: 0, loaded: true, type: 'PLA Matte' }];
  assert.deepEqual(setupWarnings([{ index: 1, type: 'PLA' }], heads, { 1: 0 }), []);
  assert.deepEqual(setupWarnings([{ index: 2, type: 'PLA' }], heads, {}), []);
  assert.deepEqual(setupWarnings([{ index: 2, type: 'PLA' }], heads, { 2: 5 }), []);
});

test('setupWarnings: an empty head with a nozzle mismatch warns twice, empty first', () => {
  const w = setupWarnings([{ index: 0, type: 'PLA', nozzle: 'standard' }], [{ index: 3, loaded: false, type: '', nozzle: 'high_flow' }], { 0: 0 });
  assert.equal(warningKey(w), 'empty:0:3,nozzle:0:3');
});

test('colourFar: 8-digit colours compare their RGB; garbage is never far; the limit is strict', () => {
  assert.equal(colourFar('#ff0000ff', 'ff000000'), false);
  assert.equal(colourFar('#zzzzzz', '#000000'), false);
  assert.equal(colourFar(null, undefined), false);
  assert.equal(colourFar('#000000', '#ffffff', 10_000), false);
  assert.equal(colourFar('#000000', '#ffffff', 0), true);
});

test('moveTargets: a sibling with the same prefix is still a target', () => {
  assert.deepEqual(moveTargets(['gcodes', 'gcodes/a', 'gcodes/ab', 'gcodes/a/x'], 'gcodes', 'a'), ['gcodes/ab']);
});

test('rootOf: a root path is its own root', () => {
  assert.equal(rootOf('gcodes'), 'gcodes');
  assert.equal(rootOf(''), '');
});

test('folderTree: numeric order inside a root; no read-only roots by default', () => {
  const tree = folderTree(['g/10', 'g/9', 'g/2'], r => r.toUpperCase());
  assert.deepEqual(tree.map(f => f.id), ['g', 'g/2', 'g/9', 'g/10']);
  assert.equal(tree.some(f => f.readonly), false);
  assert.deepEqual(folderTree([], r => r), []);
});

test('fileKind: no extension or a too long one is none', () => {
  assert.equal(fileKind('README'), undefined);
  assert.equal(fileKind('a.toolong'), undefined);
  assert.equal(fileKind('part.gco'), 'G-code');
  assert.equal(fileKind('x.G'), 'G-code');
  assert.equal(fileKind('cover.jpeg'), 'JPEG');
});

test('boundHeads: live bindings win; empty live falls back to stock; heads are 1-based', () => {
  assert.deepEqual(boundHeads({ 0: 5 }, { 3: 9 }), { 5: 'T1' });
  assert.deepEqual(boundHeads({}, { 3: 9 }), { 9: 'T4' });
  assert.deepEqual(boundHeads({}, {}), {});
});

test('overEnglish: no own labels keeps English including aria', () => {
  const english = { accept: 'OK', aria: { close: 'Close' } };
  assert.deepEqual(overEnglish(english, undefined), english);
  assert.deepEqual(overEnglish({ accept: 'OK' } as { accept: string; aria?: object }, { accept: 'Ja' }), { accept: 'Ja', aria: {} });
});

test('withLink: unlinking a head that had no spool changes nothing else; spool 0 counts as unlink', () => {
  assert.deepEqual(withLink({ 1: 7 }, 0, null), { 1: 7 });
  assert.deepEqual(withLink({ 0: 3, 1: 7 }, 0, 0), { 1: 7 });
});

// ------------------------------------------------------------------ figure
test('parseHex: short form, uppercase, alpha and junk', () => {
  assert.deepEqual(parseHex('#ABC'), [0xaa, 0xbb, 0xcc]);
  assert.deepEqual(parseHex(' 00ff0080 '), [0, 255, 0]);
  assert.equal(parseHex('#abcd'), null);
  assert.equal(parseHex(null), null);
  assert.equal(parseHex(undefined), null);
  assert.equal(parseHex(''), null);
});

test('colourName: every hue band and lightness rule', () => {
  const cases: [string, string | null][] = [
    ['#000000', 'black'], ['#ffffff', 'white'], ['#808080', 'grey'], ['#262626', 'black'], ['#ff0000', 'red'],
    ['#ff9999', 'pink'], ['#ff8000', 'orange'], ['#663300', 'brown'], ['#ffff00', 'yellow'], ['#4d4d00', 'brown'],
    ['#00ff00', 'green'], ['#00ffff', 'cyan'], ['#0000ff', 'blue'], ['#8000ff', 'purple'], ['#ff00aa', 'pink'],
    ['#fffff0', 'white'], ['#fff8f8', 'white'], ['nope', null],
  ];
  for (const [hex, name] of cases) assert.equal(colourName(hex), name, hex);
});

const head = (o: Record<string, unknown> = {}) => ({ loaded: true, type: 'PLA', vendor: '', sub_type: '', colour: '#ff0000', ...o });
const spool = (o: Record<string, unknown> = {}) => ({ id: 1, name: 'S', vendor: 'V', material: 'PETG', ...o });

test('figure: a linked spool with only a colour list uses its first colour; one valid entry is not multi', () => {
  const [a] = figureSpools([head()] as never, { 0: 1 }, [spool({ colours: ['nope', '#00ff00'] })] as never);
  assert.equal(a.source, 'spoolman');
  assert.equal(a.colour, '#00ff00');
  assert.equal(a.colours, null);
  assert.equal(a.name, 'green');
});

test('figure: a linked spool without material takes the head type, then nothing', () => {
  const [a] = figureSpools([head({ type: 'ABS' })] as never, { 0: 1 }, [spool({ material: '', colour: '#0000ff' })] as never);
  assert.equal(a.material, 'ABS');
  const [b] = figureSpools([head({ type: '' })] as never, { 0: 1 }, [spool({ material: '', colour: '#0000ff' })] as never);
  assert.equal(b.material, '');
});

test('figure: the printer reading with no type and an invalid colour has neither', () => {
  const [a] = figureSpools([head({ type: '', colour: 'xyz' })] as never, {}, []);
  assert.deepEqual({ colour: a.colour, material: a.material, name: a.name, source: a.source }, { colour: null, material: '', name: null, source: 'printer' });
});

test('figure: a link to a missing spool id falls back to the printer', () => {
  const [a] = figureSpools([head()] as never, { 0: 99 }, [spool({ colour: '#0000ff' })] as never);
  assert.equal(a.source, 'printer');
  assert.equal(a.colour, '#ff0000');
});

// ------------------------------------------------------------------ autorefresh
type El = { tagName: string; closest: (s: string) => unknown };
const doc = (active: El | null, overlay: unknown = null) => ({ activeElement: active, querySelector: () => overlay }) as unknown as Document;

test('userBusy: a focused field inside a form is busy', () => {
  assert.equal(userBusy(doc({ tagName: 'TEXTAREA', closest: () => ({}) })), true);
});

test('userBusy: a focused field outside a form is not busy without an overlay', () => {
  assert.equal(userBusy(doc({ tagName: 'INPUT', closest: () => null })), false);
});

test('userBusy: a focused button in a form is not busy', () => {
  assert.equal(userBusy(doc({ tagName: 'BUTTON', closest: () => ({}) })), false);
});

test('userBusy: an open dialog or overlay is busy even with nothing focused', () => {
  assert.equal(userBusy(doc(null, {})), true);
  assert.equal(userBusy(doc(null)), false);
});

test('userBusy defaults to the global document', () => {
  const g = globalThis as { document?: unknown };
  g.document = doc(null, {});
  try { assert.equal(userBusy(), true); } finally { delete g.document; }
});

test('nextDelayS: failures past 16 do not overflow; a 0 interval stays 0', () => {
  assert.equal(nextDelayS(10, 1000), 300);
  assert.equal(nextDelayS(0, 5), 0);
  assert.equal(nextDelayS(10, -3), 10);
});

test('autoRefresh without held or onFailing: a throwing load counts as a failure and backs off', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  const fns = new Set<() => void>();
  const d = { hidden: false, addEventListener: (_: string, f: () => void) => fns.add(f), removeEventListener: (_: string, f: () => void) => fns.delete(f) };
  let reads = 0;
  const r = autoRefresh({ load: async () => { reads++; throw new Error('down'); }, every: () => 10, doc: d });
  const flush = async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); };
  mock.timers.tick(10_000); await flush();
  assert.equal(reads, 1); assert.equal(r.failures, 1);
  mock.timers.tick(10_000); await flush();
  assert.equal(reads, 2); assert.equal(r.failures, 2);
  mock.timers.tick(19_999); await flush();
  assert.equal(reads, 2);
  r.stop();
  assert.equal(fns.size, 0);
});

test('autoRefresh: restart after stop arms nothing', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  const d = { hidden: false, addEventListener() {}, removeEventListener() {} };
  let reads = 0;
  const r = autoRefresh({ load: async () => { reads++; return true; }, every: () => 10, doc: d });
  r.stop();
  r.restart();
  mock.timers.tick(60_000); await Promise.resolve();
  assert.equal(reads, 0);
});

// ------------------------------------------------------------------ tracker
test('message: an Error is its message, anything else its string', () => {
  assert.equal(message(new Error('boom')), 'boom');
  assert.equal(message('plain'), 'plain');
  assert.equal(message(undefined), 'undefined');
  assert.equal(message({ toString: () => 'obj' }), 'obj');
});

test('split: no colon is a title only; the first colon splits', () => {
  assert.deepEqual(split('Paused'), ['Paused', '']);
  assert.deepEqual(split('A: b: c'), ['A:', 'b: c']);
  assert.deepEqual(split('A:b'), ['A:b', '']);
});

function fakeClock() {
  const timers: { ms: number; fn: () => void }[] = [];
  return { timers, clock: { now: () => 1000, setTimeout: (fn: () => void, ms: number) => { timers.push({ ms, fn }); return 0; } } };
}

test('tracker: args default to {} and the timeout to 20 s', async () => {
  const { timers, clock } = fakeClock();
  const seen: unknown[] = [];
  const tr = new Tracker(async (_c, args) => { seen.push(args); return 1; }, () => '', clock);
  assert.deepEqual(await tr.run({ key: 'k', label: 'L', cmd: 'c' }), { ok: true, result: 1 });
  assert.deepEqual(seen, [{}]);
  assert.equal(timers[0].ms, DEFAULT_TIMEOUT_MS);
});

test('tracker: a quiet error is returned without a toast and frees the key', async () => {
  const { clock } = fakeClock();
  const tr = new Tracker(() => Promise.reject('refused'), () => 'x', clock);
  assert.deepEqual(await tr.run({ key: 'k', label: 'L', cmd: 'c', quiet: true }), { ok: false, reason: 'error', error: 'refused' });
  assert.equal(toastList.list.length, 0);
  assert.equal(tr.isBusy('k'), false);
});

test('tracker: a late error after the timeout replaces the unknown toast with an error', async () => {
  const { timers, clock } = fakeClock();
  let reject!: (e: unknown) => void;
  const tr = new Tracker(() => new Promise((_, rj) => { reject = rj; }), (k, p) => `${k}: ${p.error ?? ''}`, clock);
  const run = tr.run({ key: 'k', label: 'L', cmd: 'c', timeoutMs: 1500 });
  timers[0].fn();
  assert.deepEqual(await run, { ok: false, reason: 'timeout' });
  assert.equal(toastList.list.length, 1);
  assert.equal(toastList.list[0].tone, 'warn');
  reject(new Error('jammed'));
  await new Promise(r => setImmediate(r));
  assert.equal(toastList.list.length, 1);
  assert.equal(toastList.list[0].tone, 'error');
  assert.equal(toastList.list[0].title, 'msg.lateError:');
  assert.equal(toastList.list[0].body, 'jammed');
});

test('tracker: a timeout frees the key so the action can be sent again', async () => {
  const { timers, clock } = fakeClock();
  const tr = new Tracker(() => new Promise(() => {}), () => 'x', clock);
  const run = tr.run({ key: 'k', label: 'L', cmd: 'c' });
  timers[0].fn();
  await run;
  assert.equal(tr.isBusy('k'), false);
});

test('tracker: an E-stop repeat keeps the newer press pending when the older one answers', async () => {
  const { clock } = fakeClock();
  const answers: ((v: unknown) => void)[] = [];
  const tr = new Tracker(() => new Promise(r => answers.push(r)), () => '', clock);
  const first = tr.run({ key: 'estop', label: 'E', cmd: 'e', allowRepeat: true });
  const second = tr.run({ key: 'estop', label: 'E', cmd: 'e', allowRepeat: true });
  answers[0](true);
  await first;
  assert.equal(tr.isBusy('estop'), true);
  answers[1](true);
  await second;
  assert.equal(tr.isBusy('estop'), false);
});

test('tracker: notify info and dismiss', () => {
  const tr = new Tracker(async () => 1, () => '', fakeClock().clock);
  const id = tr.notify('info', 'Hello: world');
  assert.equal(toastList.list[0].tone, 'info');
  assert.equal(toastList.list[0].body, 'world');
  tr.dismiss(id);
  assert.equal(toastList.list.length, 0);
});

test('tracker: the default clock uses real time and timers', async () => {
  mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 5000 });
  const tr = new Tracker(() => new Promise(() => {}), () => 'unknown', undefined);
  const run = tr.run({ key: 'k', label: 'L', cmd: 'c', timeoutMs: 100 });
  assert.equal(tr.pending.get('k')?.startedAt, 5000);
  mock.timers.tick(100);
  assert.deepEqual(await run, { ok: false, reason: 'timeout' });
});

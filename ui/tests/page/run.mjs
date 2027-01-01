// Behaviour tests of the built U1 Control page (src/u1control/ui/app.html), in owned headless Chrome under a
// host-like CSP, with a scripted OrcaSlicer bridge. Ported from the former fake-DOM harness (tests/ui_harness.js)
// and extended for the review findings (U01-U12, B-01..B-12, X02/X04).
//   node tests/page/run.mjs [name-filter]          PAGE=<built page> EXT_GROUPS=<json> are set by test_ui_page.py
//   LIST=1 node tests/page/run.mjs [name-filter]   prints the names of the scenarios that would run, starts no browser
import { readFile } from 'node:fs/promises';
import { execFileSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';
import { writeFile, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, workers as workerCount, MOCK_HOST, HELPERS, preparePage } from './cdp.mjs';
import { SETUP_FULL } from './setup-data.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, '../../..');

async function builtPage() {
  if (process.env.PAGE) return readFile(process.env.PAGE, 'utf8');
  return execFileSync('python3', ['-c', 'import sys; sys.path.insert(0, "scripts"); import build; sys.stdout.write(build.page_html("app.html"))'],
    { cwd: repo, encoding: 'utf8', maxBuffer: 64 << 20 });
}
// The Extended Firmware settings the scenarios marked needsGroups use. test_ui_page.py passes them; run directly
// (npm run test:page) they come from the same fake, or those scenarios had no settings to find.
const GROUPS = JSON.parse(process.env.EXT_GROUPS ?? execFileSync('python3', ['-c', 'import sys, json; sys.path[:0] = ["src/u1control", "tests"]; '
  + 'import fakes, extended; print(json.dumps(extended.normalize_settings(fakes.ext_settings())))'], { cwd: repo, encoding: 'utf8' }));

const PRELUDE = `
const head = (type, extra) => ({loaded: !!type, type: type || '', vendor: 'Generic', sub_type: 'Basic', colour: '#112233', official: false, ...extra});
const VIEW = extra => ({state: 'standby', message: '', filename: '', progress: 0, extruders: [0, 1, 2, 3].map(i => ({temp: 20, target: 0, active: i === 0})),
  bed: {temp: 20, target: 0}, heads: [0, 1, 2, 3].map(i => head('PLA', {index: i})), rfid: [null, null, null, null], options: {},
  purifier: {fitted: true}, feed: [], busy: false, machine_state: 'IDLE', bindings: {}, light: false, ...extra});
async function connect(kind, gen) {
  await until(() => last('hello'), 'hello sent');
  await reply(last('hello'), {firmware: {kind: kind || 'stock', version: '1'}, address: 'u1:80', printer: 'Bench U1', generation: gen || 1, limits: {hotend: 320, bed: 110}});
}
const EXPERT = dash => post({type: 'config', mode: 'expert', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'expert', ...(dash === undefined ? {} : {dashboard: dash})}});
async function tab(name) { await click(q('[data-tab="' + name + '"]')); }
async function pick(root, label) {
  assert(root, 'select to open'); await reveal(root); root.click(); await until(() => q('.oui-select-overlay') && !q('.oui-select-overlay[class*="enter-active"]'), 'select overlay open');
  const opt = qa('.oui-select-overlay [role=option]').find(o => text(o) === label);
  assert(opt, 'option ' + label + ' in ' + qa('.oui-select-overlay [role=option]').map(text).join('|'));
  await mouse(opt); await until(() => !q('.oui-select-overlay'), 'overlay closed'); await settle();
}
// Command results are toasts (bottom-left, shared OuiToastHost); the print setup pop-up's warnings are banners.
// A toast that was closed stays in the page for its leave transition: it no longer counts.
const toastText = t => [q('strong', t), q('.oui-toast-body', t)].filter(Boolean).map(text).join(' ');
// One scroll owner per view: boxes that scroll inside another scrolling box or inside a page that scrolls itself (a
// position: fixed popover or dialog, and a box marked data-scroll-ok, are left out). Also in shots.mjs.
const nestedScrolls = () => {
  const scrolls = e => { const s = getComputedStyle(e); return /auto|scroll/.test(s.overflowY) && e.clientHeight > 0 && e.scrollHeight > e.clientHeight + 1; };
  const fixed = e => { for (let a = e; a; a = a.parentElement) if (getComputedStyle(a).position === 'fixed') return true; return false; };
  const all = [...document.querySelectorAll('body *')].filter(scrolls);
  const page = document.documentElement.scrollHeight > innerHeight + 1;
  const name = x => x.tagName.toLowerCase() + '.' + String(x.className).split(' ')[0];
  return all.filter(e => !e.closest('[data-scroll-ok]') && !fixed(e)).flatMap(e => {
    const up = all.filter(a => a !== e && a.contains(e));
    return up.length ? [name(e) + ' in ' + up.map(name).join(' > ')] : page ? [name(e) + ' in the scrolling page'] : [];
  });
};
const toasts = () => qa('.oui-toast:not(.oui-toast-leave-active)').map(toastText).join(' | ');
const alerts = () => [...qa('[role=alert] .oui-banner').map(text), toasts()].filter(Boolean).join(' | ');
const visibleBanners = () => qa('.oui-banner').filter(b => b.offsetParent !== null).map(text).join(' | ');
const ROWS = [{id: 7, filament_id: 70, name: 'Matte Black', vendor: 'Generic', material: 'PLA', colour: '#111111', colours: [], remaining: 500, low: false, use_first: false, location: 'Shelf A'},
  {id: 11, filament_id: 110, name: 'White', vendor: 'Acme', material: 'PETG', colour: '#FAFAFA', colours: [], remaining: 40, low: true, use_first: true, location: ''}];
const SP = state => ({state, text: state === 'active' ? 'Spooler is running' : 'Spooler was unloaded or disabled.', detail: '', version: '0.21.0', origin: 'http://box:7912'});
const STOCK = extra => ({spooler: SP('active'), stock: {state: 'ok', code: 'ok', text: '', rows: ROWS, key: 's1:3', ts: Date.now() / 1000, origin: 'http://box:7912'},
  same_spoolman: true, usage: 'u1control', bindings: {}, ...extra});
const stockRows = () => qa('[data-stock]');
const REQS = (agents, ext, sm, spooler = 'ok') => [{id: 'printer_agents', status: agents, details: {}},
  {id: 'extended_firmware', status: ext, details: ext === 'unknown' ? {} : {version: '1.0'}},
  {id: 'spoolman', status: sm, details: sm === 'ok' ? {url: 'http://box:7912', via: 'direct'} : {}},
  {id: 'spooler', status: spooler, details: {url: 'https://example.invalid/spooler'}}];
// The Files tab reads both folder trees, then the open folder: answer the trees not yet answered.
const treesAnswered = new Set();
async function trees(gcodes = ['gcodes', 'gcodes/sub'], camera = ['camera']) {
  const waiting = () => cmds('folders').filter(m => !treesAnswered.has(m.id));
  await until(() => waiting().length >= 2, 'both folder trees asked for');
  for (const m of waiting()) { treesAnswered.add(m.id); await reply(m, m.args.root === 'gcodes' ? gcodes : camera); }
}
const reqRow = name => byTest('req-' + name);
const reqStatus = name => text(q('.oui-status', reqRow(name)));
const reqSteps = name => { const el = q('.oui-req-install > span', reqRow(name)); return el ? el.textContent.split('\\n').map(x => x.trim()).filter(Boolean) : []; };
`;

const SETUP_DATA = {
  job: { name: 'part', address: 'u1:80' }, purifier: 'auto', auto_purifier: 'weak',
  filaments: [{ index: 0, type: 'PLA', colour: '#fff' }, { index: 1, type: 'PETG', colour: '#000' }],
  heads: [0, 1, 2, 3].map(i => ({ index: i, loaded: i !== 2, type: i !== 2 ? 'PLA' : '', vendor: 'G', sub_type: 'B', colour: '#123456' })),
  map: { 0: 0, 1: 1 }, prefs: { bed_level: true }, labels: { bed_level: 'Auto bed leveling' },
};

const scenarios = [];
const test = (name, body, opts = {}) => scenarios.push({ name, body, ...opts });

// ------------------------------------------------------------------ ported from test_ui_behaviour.py
test('selection change cancels an open confirmation', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await type(q('#temp-0'), '220');
  await click(q('[data-set="0"]'));
  assert(dialogOpen(), 'heat asks first');
  assert(dialogText().includes('T1') && dialogText().includes('220') && dialogText().includes('Bench U1'), 'names head, °C and printer: ' + dialogText());
  await post({type: 'selection_changed'});
  await until(() => !dialogOpen(), 'dialog closed on printer change');
  eq(cmds('temperature'), [], 'nothing heated');
  eq(qa('.hc').length, 0, 'old toolheads cleared');
`);

test('requests carry the printer generation; heat needs confirmation; blank Set never sends 0', `
  await connect('stock', 7);
  await post({type: 'status', data: VIEW()});
  assert(q('[data-set="bed"]').disabled, 'Set disabled while the field is blank (U02)');
  await type(q('#temp-bed'), '60');
  await click(q('[data-set="bed"]'));
  await no();
  eq(cmds('temperature'), [], 'cancel sends nothing');
  await click(q('[data-set="bed"]'));
  assert(text(q('[data-dlg="yes"]')).includes('60'), 'the confirm button names the value');
  await yes();
  eq(cmds('temperature').map(m => [m.args, m.gen]), [[{heater: 'bed', target: 60}, 7]], 'confirmed heat for generation 7');
  await reply(last('cmd', 'temperature'), true);
  await click(q('[data-off="0"]'));
  assert(!dialogOpen() && cmds('temperature').length === 2, 'Off while idle needs no confirmation');
  await type(q('#temp-1'), '999');
  assert(q('[data-set="1"]').disabled, '999 °C refused before sending (B-09)');
  assert(text(q('#temp-why-1')).includes('320'), 'says the real limit: ' + text(q('#temp-why-1')));
  await type(q('#temp-1'), '');
  assert(q('[data-set="1"]').disabled, 'emptied again: still no Set');
  eq(cmds('temperature').length, 2, 'no command from blank/invalid fields');
`);

test('dialog keeps focus inside and returns it', `
  await connect();
  q('[data-test="estop"]').focus();
  await press('Enter');
  await until(dialogOpen, 'E-stop asks');
  await until(() => dialogEl().contains(document.activeElement), 'focus moves into the dialog');
  for (let i = 0; i < 4; i++) { await press('Tab'); assert(dialogEl().contains(document.activeElement), 'Tab stays inside the dialog'); }
  await press('Tab', true);
  assert(dialogEl().contains(document.activeElement), 'Shift+Tab stays inside');
  eq(dialogEl().getAttribute('role'), 'dialog', 'role'); eq(dialogEl().getAttribute('aria-modal'), 'true', 'modal');
  await press('Escape');
  await until(() => !dialogOpen(), 'Escape cancels');
  await until(() => document.activeElement === q('[data-test="estop"]'), 'focus returns to the E-stop button');
  eq(cmds('emergency_stop'), [], 'cancel sends nothing');
`);

test('editing a tagged head asks before FORCE', `
  await connect();
  await post({type: 'status', data: VIEW({rfid: [null, {vendor: 'Polymaker', type: 'PLA', uid: 'AA'}, null, null]})});
  await click(q('[data-edit="1"]'));
  assert(q('#e1-v') && q('label[for="e1-v"]'), 'labelled fields');
  await click(btn('Save', q('.hc-form')));
  assert(dialogOpen() && dialogText().includes('RFID'), 'asks about the tag');
  await no();
  eq(cmds('set_filament'), [], 'cancel writes nothing');
  await click(btn('Save', q('.hc-form')));
  await yes();
  eq([cmds('set_filament')[0].args.force, cmds('set_filament')[0].args.reset_pa], [true, true], 'FORCE only after confirming');
  await click(q('[data-edit="2"]'));
  await click(btn('Save', qa('.hc-form').find(f => text(f).includes('T3'))));
  await until(dialogOpen, 'untagged head: asks about the pressure advance reset (#313)');
  assert(dialogText().includes('pressure advance') && !dialogText().includes('RFID'), 'the reset, no tag question: ' + dialogText());
  await no();
  eq(cmds('set_filament').length, 1, 'Go back writes nothing');
  await click(btn('Save', qa('.hc-form').find(f => text(f).includes('T3'))));
  await yes();
  await until(() => cmds('set_filament').length === 2, 'sent after yes');
  eq([cmds('set_filament')[1].args.force, cmds('set_filament')[1].args.reset_pa], [false, true], 'untagged head: no FORCE, the confirmed reset');
`);

test('Edit: a head type outside the 14 offered is shown and kept (U1-062)', `
  await connect();
  const v = VIEW(); v.heads[0] = {...v.heads[0], type: 'PPS'};
  await post({type: 'status', data: v});
  await click(q('[data-edit="0"]'));
  assert(text(q('.hc-form')).includes('PPS'), 'the head type shown: ' + text(q('.hc-form')));
  await click(btn('Save', q('.hc-form')));
  await yes();
  await until(() => cmds('set_filament').length, 'saved');
  eq(cmds('set_filament')[0].args.type, 'PPS', 'and kept');
`);

test('Edit: a multi-colour head keeps its colours unless a colour is picked; nothing to change writes nothing (#313)', `
  await connect();
  const v = VIEW(); v.heads[1] = {...v.heads[1], vendor: 'SUNLU', sub_type: 'Silk', colour: '#3065CA', colours: ['#3065CA', '#27A869', '#8546BA']};
  await post({type: 'status', data: v});
  const form = () => q('.hc-form');
  await click(q('[data-edit="1"]'));
  await click(btn('Save', form()));
  await until(dialogOpen, 'asks about the pressure advance reset');
  await no();
  eq(cmds('set_filament'), [], 'Go back writes nothing');
  await click(btn('Save', form()));
  await yes();
  await until(() => cmds('set_filament').length === 1, 'sent after yes');
  const a = cmds('set_filament')[0].args;
  eq([a.colour, a.one_colour, a.reset_pa, a.force], ['#3065CA', false, true, false], 'colour untouched: the plugin keeps every colour');
  await reply(cmds('set_filament')[0], {written: false, note: 'nothing to change'});
  await until(() => !form() && toasts().includes('Edit T2: nothing to change'), 'nothing written, said so: ' + toasts());
  assert(!toasts().includes('T2 updated'), 'no "updated" for a write that did not happen');
  await click(q('[data-edit="1"]'));
  await type(q('#e1-v'), 'Sunlu Co');
  await click(btn('Save', form()));
  await yes();
  await until(() => cmds('set_filament').length === 2, 'metadata save');
  eq([cmds('set_filament')[1].args.vendor, cmds('set_filament')[1].args.one_colour], ['Sunlu Co', false], 'only the vendor changed: colours kept');
  await reply(cmds('set_filament')[1], true);
  await until(() => toasts().includes('T2 updated'), 'written: updated');
  await click(q('[data-edit="1"]'));
  await type(q('[data-hex="1"]'), '#3065ca');
  await click(btn('Save', form()));
  await yes();
  await until(() => cmds('set_filament').length === 3, 'picked colour save');
  eq(cmds('set_filament')[2].args.one_colour, true, 'the same colour picked by hand: one colour, as chosen');
  await reply(cmds('set_filament')[2], true);
  await until(() => !form(), 'closed');
  await click(q('[data-edit="1"]'));
  eq(q('#e1-c').value, '#3065ca', 'the main colour in the form');
  const c = q('#e1-c'); c.value = '#445566'; c.dispatchEvent(new Event('input', {bubbles: true})); await settle();
  await click(btn('Cancel', form()));
  await click(q('[data-edit="1"]'));
  await click(btn('Save', form()));
  await yes();
  await until(() => cmds('set_filament').length === 4, 'save after a cancelled pick');
  eq([cmds('set_filament')[3].args.colour, cmds('set_filament')[3].args.one_colour], ['#3065CA', false], 'a cancelled edit forgets the pick');
`);

test('Print again: a toolhead map the U1 still holds is shown and confirmed with the print (U1-039)', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'complete', options: {bed_level: false}, filename: 'part.gcode', progress: 1, extruder_map: [2, 1, 0, 3].concat(Array(28).fill(0))})});
  await click(byTest('print-again'));
  await reply(last('cmd', 'file_revision'), 'checked');
  await until(dialogOpen, 'asks first');
  assert(dialogText().includes('T1→T3, T3→T1'), 'the map shown: ' + dialogText());
  await yes();
  eq(cmds('print_file').map(m => m.args), [{path: 'gcodes/part.gcode', revision: 'checked', bed_level: false, extruder_map: [2, 1, 0, 3]}], 'the map it showed goes with the print');
  await reply(last('cmd', 'print_file'), true);
  await post({type: 'status', data: VIEW({state: 'complete', options: {bed_level: false}, filename: 'part.gcode', progress: 1, extruder_map: [0, 1, 2, 3].concat(Array(28).fill(0))})});
  await click(byTest('print-again'));
  await reply(last('cmd', 'file_revision'), 'checked');
  await until(dialogOpen, 'asks again');
  assert(!dialogText().includes('→'), 'the U1 own map: nothing to say: ' + dialogText());
  await yes();
  eq(cmds('print_file')[1].args, {path: 'gcodes/part.gcode', revision: 'checked', bed_level: false}, 'no map sent');
`);

test('Print again: the U1 own Auto bed leveling is said; Printer print options starts nothing and opens it; set there, then started (Orca Cloud report 2026-12-28)', `
  await connect();
  const ended = options => VIEW({state: 'complete', filename: 'part.gcode', progress: 1, options});
  await post({type: 'status', data: ended({bed_level: false, flow_calibrate: false})});
  await click(byTest('print-again'));
  await reply(last('cmd', 'file_revision'), 'checked');
  await until(dialogOpen, 'asks first');
  const first = dialogText();
  assert(first.includes('part.gcode') && first.includes('Bench U1') && first.includes('The U1 reports Auto bed leveling: off.'), 'file, printer and the U1 own value: ' + first);
  assert(first.includes('not your print setup choices') && first.includes('choose Printer print options'), 'what the start uses and how to change it: ' + first);
  await answer('extra');
  eq(cmds('print_file'), [], 'Printer print options starts nothing');
  await until(() => q('#pref-bed_level') && q('#pref-bed_level').offsetParent, 'Settings > Printing shows Printer print options');
  assert(!q('#pref-bed_level').disabled, 'idle: the U1 own switch can be changed');
  await click(q('#pref-bed_level'));
  await until(() => cmds('preferences').length, 'the existing preferences command');
  eq(cmds('preferences').map(m => m.args), [{prefs: {bed_level: true}}], 'leveling only, turned on');
  await reply(last('cmd', 'preferences'), true);
  await post({type: 'status', data: ended({bed_level: true, flow_calibrate: false})});
  await tab('dash');
  await click(byTest('print-again'));
  await reply(last('cmd', 'file_revision'), 'checked');
  await until(dialogOpen, 'asks again');
  assert(dialogText().includes('The U1 reports Auto bed leveling: on.'), 'the value the U1 now reports: ' + dialogText());
  await yes();
  eq(cmds('print_file').map(m => m.args), [{path: 'gcodes/part.gcode', revision: 'checked', bed_level: true}], 'that file, started with nothing else sent');
  eq(cmds('preferences').length, 1, 'Start print sends no print options');
  await reply(last('cmd', 'print_file'), true);
  await post({type: 'status', data: ended({})});
  await click(byTest('print-again'));
  await reply(last('cmd', 'file_revision'), 'checked');
  await until(dialogOpen, 'asks');
  assert(dialogText().includes('does not report Auto bed leveling') && !/leveling: (on|off)/.test(dialogText()), 'unreported: unknown, not a default: ' + dialogText());
  await no();
  eq(cmds('print_file').length, 1, 'Go back starts nothing');
  await post({type: 'status', data: VIEW({busy: true, state: 'printing', options: {bed_level: false}})});
  await tab('settings');
  assert(q('#pref-bed_level').disabled, 'busy: the switch is locked');
`);

test('Print again: a changed or unavailable leveling setting requires a fresh confirmation', `
  await connect();
  const status = options => post({type: 'status', data: VIEW({state: 'complete', filename: 'part.gcode', progress: 1, options})});
  for (const [before, after] of [[true, false], [false, true], [true, undefined], [undefined, undefined]]) {
    await status({bed_level: before});
    await click(byTest('print-again'));
    await reply(last('cmd', 'file_revision'), 'checked');
    await until(dialogOpen);
    await status({bed_level: after});
    await yes();
    eq(cmds('print_file'), [], 'no stale start');
    eq(cmds('preferences'), [], 'no automatic corrections');
    assert(toasts().includes('Auto bed leveling'), 'explains the refusal');
  }
`);

test('printer screen: the remote says it needs a mouse or touch (U1-069)', `
  await connect('extended');
  await post({type: 'status', data: VIEW()});
  assert(text(byTest('screen-card')).includes('mouse or touch'), text(byTest('screen-card')));
`);

test('feeder: a spool unloaded from the head but still in the feeder says so', `
  await connect();
  await post({type: 'status', data: VIEW({feed: [{state: 'preload_finish', detected: true}, {state: 'load_finish', detected: true}, {state: 'wait_insert'}, {}]})});
  await until(() => q('[data-not-in-head="0"]'), 'T1 says it is not in the head');
  eq(qa('[data-not-in-head]').map(e => e.dataset.notInHead), ['0', '2'], 'T1 and T3, not T2');
  // H3: the feeder line only for what is not the usual state of the head, in plain words.
  eq(qa('.hc').map(c => q('[data-feed]', c) ? text(q('[data-feed]', c)) : null),
    ['Filament at the inlet, not loaded', null, 'Waiting for filament at the inlet', null], 'only the anomalies have a feeder line; a head loaded as usual has none');
  assert(!qa('.hc .oui-meta').some(e => /Feeder|load_finish|wait_insert/.test(text(e))), 'no "Feeder:" label and no firmware state names');
`);

test('toolhead card: weight said once, pressure advance spelled out, Edit and Read tag labelled, an empty head offers Load only', `
  await connect();
  await post({type: 'status', data: VIEW({heads: [head('PLA', {index: 0, nozzle: 'standard'}), head('PLA', {index: 1}), head('PLA', {index: 2}), head('', {index: 3})],
    extruders: [0, 1, 2, 3].map(i => ({temp: 20, target: 0, active: i === 0, pa: i === 0 ? 0.02 : null})), feed: [{state: 'load_finish', detected: true}]})});
  await until(() => last('cmd', 'spools'), 'spools asked');
  await reply(last('cmd', 'spools'), {spools: [{id: 7, vendor: 'Generic', name: 'Matte Black', material: 'PLA', colour: '#111111', remaining: 396, initial: 1000}], bindings: {'0': 7}, via: 'moonraker'});
  await until(() => text(q('[data-pick="0"]')).includes('Matte Black'), 'T1 shows its spool');
  const card = q('.hc');
  eq(text(q('[data-pick="0"]')), 'Generic Matte Black · PLA', 'H1: the chooser names the spool; the grams are on the bar above only');
  assert(text(q('.oui-slot-amount', card)).includes('396'), 'the weight is on the bar');
  assert(text(q('[data-pa="0"]')).startsWith('Pressure advance 0.02 · Standard nozzle') && q('[data-save-pa="0"]') && text(q('[data-save-pa="0"]')) === 'Save to spool', 'H3: spelled out, Save to spool kept: ' + text(q('[data-pa="0"]')));
  assert(!q('[data-feed]', card) && !text(card).includes('Feeder'), 'H3: a head loaded as usual has no feeder line');
  assert(!byTest('spool-source') && !text(q('.u1-heads .oui-panel-head') || q('.u1-heads')).includes('spools ('), 'H2: no Spoolman diagnostics in the header while the list is fine');
  eq([text(q('[data-edit="0"]')), text(q('[data-rfid="0"]'))], ['Edit', 'Read tag'], 'H4: labelled buttons');
  eq([q('[data-edit="0"]').getAttribute('aria-label'), q('[data-rfid="0"]').getAttribute('aria-label')], ['Edit T1 filament', 'Read the T1 RFID tag again'], 'their names still say which head');
  assert(qa('.hc .oui-slot-actions button').every(b => text(b)), 'H4: no icon-only button on the cards');
  const empty = qa('.hc')[3];
  assert(empty.hasAttribute('data-empty') && text(q('.oui-slot-name', empty)) === 'No filament', 'T4 is empty');
  assert(q('[data-load="3"]') && !q('[data-unload="3"]'), 'H5: an empty head offers Load, not Unload');
  assert(!q('[data-load="3"]').classList.contains('oui-btn-secondary') && q('[data-load="0"]').classList.contains('oui-btn-secondary'), 'H5: Load is the main action of the empty head only');
  eq(getComputedStyle(q('.oui-slot-main', empty)).justifyContent, 'center', 'H5: "No filament" in the middle');
  await click(q('[data-edit="0"]'));
  const sw = q('.hc-form [data-swatch="#111111"]');
  assert(sw && sw.getAttribute('aria-label') === 'Generic Matte Black' && q('.hc-form input[type=color]').getAttribute('aria-label') === 'Other colour', 'G2: a swatch per spool colour, named, then any other colour');
  await click(sw);
  eq([sw.getAttribute('aria-pressed'), q('[data-hex="0"]').value], ['true', '#111111'], 'a swatch picks its colour and shows its code');
  await type(q('[data-hex="0"]'), '#ABCDEF'); await settle();
  eq([q('#e0-c').value, sw.getAttribute('aria-pressed')], ['#abcdef', 'false'], 'a typed code is the colour');
  await type(q('[data-hex="0"]'), '#12'); await settle();
  eq(q('#e0-c').value, '#abcdef', 'half a code changes nothing');
  await click(btn('Save', q('.hc-form')));
  await yes();
  await until(() => cmds('set_filament').length, 'saved');
  eq(cmds('set_filament')[0].args.colour, '#abcdef', 'saved as #rrggbb, as before');
`);

test('Save to spool sends the clicked toolhead, its linked spool and the displayed pressure advance', `
  await connect('stock', 5);
  const view = VIEW({bindings: {'0': 7, '1': 11}});
  view.extruders[0].pa = 0.02;
  view.extruders[1].pa = 2;
  view.heads[1] = head('PLA', {index: 1, nozzle: 'high_flow'});
  await post({type: 'status', data: view});
  await until(() => last('cmd', 'spools'), 'spools asked');
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: view.bindings, via: 'direct'});
  assert(q('[data-save-pa="1"]').disabled, 'out-of-range reading cannot be saved');
  view.extruders[1].pa = 0.0375;
  await post({type: 'status', data: view});
  await click(q('[data-save-pa="1"]'));
  eq(cmds('save_pa').map(m => [m.args, m.gen]), [[{head: 1, expected_spool_id: 11, expected_pa: 0.0375, expected_nozzle: 'high_flow'}, 5]], 'T2 selection');
  await fail(last('cmd', 'save_pa'), 'T2 changed');
  eq(cmds('spools').length, 1, 'no success refresh on refusal');
  view.bindings = {'1': 7};
  view.extruders[1].pa = 0;
  view.heads[1].nozzle = '';
  await post({type: 'status', data: view});
  await click(q('[data-save-pa="1"]'));
  eq(last('cmd', 'save_pa').args, {head: 1, expected_spool_id: 7, expected_pa: 0, expected_nozzle: ''}, 'fresh click with zero PA');
  await reply(last('cmd', 'save_pa'), {spool: 7, key: '0.4_standard', value: 0, pa: {'0.4_standard': 0}});
  eq(cmds('spools').length, 2, 'one refresh on success');
`);

test('unload several: Cancel shows the close icon, not the unload icon', `
  await connect();
  await post({type: 'status', data: VIEW({feed: [{state: 'load_finish'}, {state: 'load_finish'}, {state: 'load_finish'}, {state: 'load_finish'}]})});
  await until(() => byTest('unload-many'), 'Unload several');
  const icon = () => q('[data-test="unload-many"] svg').innerHTML;
  const unloadIcon = icon();
  await click(byTest('unload-many'));
  eq(text(byTest('unload-many')), 'Cancel', 'the button now cancels');
  assert(icon() !== unloadIcon, 'H6: Cancel has its own (x) icon');
  await click(byTest('unload-many'));
  eq(icon(), unloadIcon, 'back to the unload icon');
`);

test('unload several: tick the loaded heads, one confirmation, the batch command', `
  await connect();
  // T3 has its filament only at the inlet: nothing to unload there
  await post({type: 'status', data: VIEW({feed: [{state: 'load_finish'}, {state: 'load_finish'}, {state: 'preload_finish', detected: true}, {state: 'load_finish'}]})});
  await until(() => byTest('unload-many'), 'Unload several on the Toolheads card');
  assert(!byTest('many-bar'), 'no head toggles until asked');
  await click(byTest('unload-many'));
  await until(() => byTest('many-bar'), 'the head toggles');
  eq(qa('[data-many]').map(b => b.getAttribute('aria-pressed')), ['true', 'true', 'false', 'true'], 'the loaded heads are ticked');
  assert(q('[data-many="2"]').disabled, 'a head with nothing in it cannot be ticked');
  await click(q('[data-many="1"]'));
  assert(text(byTest('many-go')).includes('(2)'), 'the button counts the ticked heads');
  await click(byTest('many-go'));
  assert(dialogOpen() && dialogText().includes('T1, T4'), 'asks once, naming the heads');
  await no();
  eq(cmds('unload_many'), [], 'cancel sends nothing');
  await click(byTest('many-go'));
  await yes();
  eq(cmds('unload_many').map(m => m.args.heads), [[0, 3]], 'one command for T1 and T4');
  await reply(last('cmd', 'unload_many'), {ok: true, heads: [0, 3], batch: true});
  await until(() => !byTest('many-bar'), 'the toggles close when done');
  await post({type: 'status', data: VIEW({busy: true, machine_state: 'AUTO_UNLOAD'})});
  await until(() => byTest('unload-many').disabled, 'off while the printer is busy');
`);

test('unload several: another printer closes the picker; a head that stops being unloadable is not sent; the question names the printer (U1-060)', `
  await connect();
  const FED = VIEW({feed: [{state: 'load_finish'}, {state: 'load_finish'}, {state: 'load_finish'}, {state: 'load_finish'}]});
  await post({type: 'status', data: FED});
  await until(() => byTest('unload-many'), 'Unload several');
  await click(byTest('unload-many'));
  await until(() => byTest('many-bar'), 'the picker');
  await post({type: 'selection_changed'});
  await connect();
  await post({type: 'status', data: FED});
  await until(() => byTest('unload-many'), 'Unload several on the other printer');
  assert(!byTest('many-bar'), 'the picker of the previous printer is closed');
  await click(byTest('unload-many'));
  await until(() => byTest('many-bar'), 'the picker again');
  // T2 is unloaded on the printer's screen meanwhile: its tick no longer counts
  await post({type: 'status', data: VIEW({feed: [{state: 'load_finish'}, {state: 'unload_finish'}, {state: 'load_finish'}, {state: 'load_finish'}]})});
  eq(q('[data-many="1"]').getAttribute('aria-pressed'), 'false', 'a head that cannot go is not ticked');
  assert(text(byTest('many-go')).includes('(3)'), 'three heads counted: ' + text(byTest('many-go')));
  await click(byTest('many-go'));
  assert(dialogOpen() && dialogText().includes('T1, T3, T4') && dialogText().includes('Bench U1'), 'names the heads and the printer: ' + dialogText());
  await yes();
  eq(cmds('unload_many').map(m => m.args.heads), [[0, 2, 3]], 'only the heads that can go');
`);

test('load several: only heads with filament waiting at the inlet, one confirmation, the batch command', `
  await connect();
  // T1 loaded, T2 and T4 wait at the inlet, T3 has nothing inserted
  await post({type: 'status', data: VIEW({feed: [{state: 'load_finish', detected: true}, {state: 'preload_finish', detected: true},
    {state: 'wait_insert', detected: false}, {state: 'unload_finish', detected: true}]})});
  await until(() => byTest('load-many'), 'Load several on the Toolheads card');
  assert(!byTest('unload-many'), 'one head to unload: no Unload several');
  await click(byTest('load-many'));
  await until(() => byTest('many-bar'), 'the head toggles');
  eq(qa('[data-many]').map(b => b.disabled), [true, false, true, false], 'only the heads with filament at the inlet');
  await click(byTest('many-go'));
  assert(dialogOpen() && dialogText().includes('T2, T4'), 'asks once, naming the heads');
  await yes();
  eq(cmds('load_many').map(m => m.args.heads), [[1, 3]], 'one command for T2 and T4');
  eq(cmds('unload_many'), [], 'nothing unloaded');
`);

test('park: only the head on the carriage offers Park, and it asks first', `
  await connect();
  await post({type: 'status', data: VIEW()});
  eq(qa('[data-park]').length, 0, 'no Park while every head is in its dock');
  await post({type: 'status', data: VIEW({extruders: [0, 1, 2, 3].map(i => ({temp: 20, target: 0, active: i === 1, picked: i === 1}))})});
  await until(() => q('[data-park="1"]'), 'Park on the picked-up head');
  eq(qa('[data-park]').length, 1, 'only that head');
  await click(q('[data-park="1"]'));
  assert(dialogOpen(), 'asks before moving the head');
  await no();
  eq(cmds('park'), [], 'cancel sends nothing');
  await click(q('[data-park="1"]'));
  await yes();
  eq(cmds('park')[0].args.head, 1, 'parks T2');
  await post({type: 'status', data: VIEW({busy: true, state: 'printing', extruders: [0, 1, 2, 3].map(i => ({temp: 20, target: 0, active: i === 1, picked: i === 1}))})});
  await until(() => !q('[data-park]'), 'no Park while printing');
`);

const STANDBY = `
  await connect('stock', 7);
  const report = (head, standby, extra) => post({type: 'status', data: VIEW({
    extruders: [0, 1, 2, 3].map(i => ({temp: 20, target: 0, picked: i === head, active: i === head})),
    standby: {allowed: true, head, token: 'offer-1', cool: true, outputs_off: head === null, reason: '', ...standby}, ...extra})});
  const action = () => byTest('standby');
  const progress = () => text(byTest('standby-status'));
`;

test('standby: missing, busy, recovery, read-only and stale readings block the action', STANDBY + `
  await post({type: 'status', data: VIEW()});
  assert(!action() || action().disabled, 'no standby telemetry');
  for (const [reason, extra] of [
    ['busy', {state: 'printing', busy: true}], ['busy', {state: 'paused', busy: true}],
    ['busy', {machine_state: 'CALIBRATING'}], ['busy', {feed: [{state: 'loading'}]}],
    ['recovery', {power_loss: true}], ['readonly', {read_only: 'monitor only'}], ['unknown', {}],
  ]) {
    await report(null, {allowed: false, reason, token: ''}, extra);
    assert(!action() || action().disabled, 'blocked for ' + JSON.stringify(extra));
  }
  await report(0);
  await click(action());
  await post({type: 'offline', error: 'timed out'});
  await until(() => !dialogOpen(), 'offline cancels confirmation');
  assert(!action() || action().disabled, 'no standby offline');
  await report(0);
  const real = Date.now;
  Date.now = () => real() + 20000;
  try {
    await until(() => byTest('stale'), 'out of date');
    assert(action().disabled, 'no standby with stale readings');
  } finally { Date.now = real; }
  eq(cmds('standby'), [], 'nothing sent');
`);

test('standby: cancelled and obsolete path confirmations send nothing', STANDBY + `
  await report(1);
  await click(action());
  assert(byTest('standby-confirm') && byTest('standby-confirm-cancel') && byTest('standby-confirm-submit'), 'confirmation');
  const prompt = dialogText();
  assert(['Bench U1', 'T2', 'path', 'clear', 'homing'].every(s => prompt.toLowerCase().includes(s.toLowerCase())), prompt);
  await no();
  for (const changed of [() => report(2), () => report(1, {token: 'offer-2'}),
    () => report(1, {allowed: false, reason: 'busy'}, {state: 'paused', busy: true}),
    () => post({type: 'selection_changed'})]) {
    await report(1);
    await click(action());
    await until(dialogOpen, 'question for T2');
    await changed();
    await until(() => !dialogOpen(), 'obsolete question dismissed');
  }
  eq(cmds('standby'), [], 'no command without a current confirmation');
  eq(cmds('park'), [], 'no separate Park command');
`);

test('standby: one confirmed command for this printer and head, then cooling and ready', STANDBY + `
  await report(1, {cool: false});
  await click(action());
  eq(cmds('standby'), [], 'no action before confirmation');
  await yes();
  const sent = cmds('standby');
  eq(sent.map(m => [m.gen, m.args.token, m.args.head, m.args.confirmed]), [[7, 'offer-1', 1, true]], 'bound to T2');
  assert(action().disabled && progress().includes('Parking'), 'parking once: ' + progress());
  await click(action());
  assert(!dialogOpen(), 'no second confirmation while waiting');
  await reply(sent[0], {ok: true, failed: []});
  await report(null, {cool: false, token: 'offer-2'});
  await until(() => progress().includes('Cooling'), 'cooling on hot readings');
  await report(null, {cool: true, token: 'offer-2'});
  await until(() => progress().includes('Ready'), 'ready on cool readings');
  await report(null, {token: 'offer-2'}, {bed: {temp: 25, target: 60}});
  assert(!progress().includes('Ready'), 'heating again clears Ready');
  eq(cmds('standby').length, 1, 'no repeat');
`);

test('standby: ready needs a new valid report and cannot reappear after the printer changes', STANDBY + `
  const request = async () => {
    await report(null);
    await click(action());
    await yes();
    await reply(last('cmd', 'standby'), {ok: true, failed: []});
    assert(progress().includes('Checking') && action().disabled, 'waiting on a fresh status: ' + progress());
  };
  await request();
  await report(null, {cool: null});
  assert(progress().includes('Temperature unknown'), progress());
  await report(null);
  assert(progress().includes('Ready'), progress());
  for (const change of [() => report(1), () => report(null, {}, {light: true}),
    () => report(null, {outputs_off: false}), () => report(null, {}, {busy: true, state: 'printing'})]) {
    await request();
    await change();
    await report(null);
    assert(!progress().includes('Ready'), 'old result must stay cleared');
  }
  eq(cmds('standby').length, 5, 'only explicit confirmations');
`);

test('standby: already docked skips the motion warning and reports incomplete steps', STANDBY + `
  await report(null);
  await click(action());
  assert(dialogText().includes('parked') && !/homing/i.test(dialogText()), dialogText());
  await yes();
  const request = last('cmd', 'standby');
  eq([request.args.confirmed, request.args.head, request.gen], [true, null, 7], 'docked heads');
  await reply(request, {ok: false, failed: ['heaters', 'motors']});
  await report(null, {token: 'offer-2'});
  assert(['heaters', 'motors'].every(step => progress().includes(step)) && !progress().includes('Ready'), progress());
  eq(cmds('standby').length, 1, 'no retry after a partial result');
  eq(cmds('park'), [], 'no separate motion');
`);

test('standby: the corner move is only offered when Settings allow it and is its own explicit answer (#311)', STANDBY + `
  await report(null);
  await click(action());
  assert(!byTest('standby-confirm-extra') && !dialogText().includes('X5 Y5'), 'not offered: ' + dialogText());
  await yes();
  eq(last('cmd', 'standby').args.corner, undefined, 'plain Standby asks for no move');
  await reply(last('cmd', 'standby'), {ok: true, failed: []});
  await report(null, {token: 'offer-2', corner: true});
  await click(action());
  assert(byTest('standby-confirm-extra') && ['X5 Y5', 'homed', 'path'].every(w => dialogText().includes(w)), 'offered with its warning: ' + dialogText());
  await yes();
  eq(last('cmd', 'standby').args.corner, undefined, 'Put in standby keeps the carriage where it is');
  await reply(last('cmd', 'standby'), {ok: true, failed: []});
  await report(null, {token: 'offer-3', corner: true});
  await click(action());
  await no();
  eq(cmds('standby').length, 2, 'cancel sends nothing');
  await report(null, {token: 'offer-4', corner: true});
  await click(action());
  await click(byTest('standby-confirm-extra'));
  const moved = last('cmd', 'standby');
  eq([moved.args.token, moved.args.head, moved.args.confirmed, moved.args.corner], ['offer-4', null, true, true], 'the move is asked for this offer');
  await reply(moved, {ok: true, failed: [], corner: 'skipped'});
  await until(() => toasts().includes('Standby is on. The corner move was skipped because X or Y was not homed when you confirmed'), 'a skipped move is said');
  await report(null, {token: 'offer-5', corner: true});
  await click(action());
  await click(byTest('standby-confirm-extra'));
  await reply(last('cmd', 'standby'), {ok: false, failed: ['corner']});
  await report(null, {token: 'offer-6', corner: true});
  assert(progress().includes('corner move'), 'a failed corner move names its step: ' + progress());
`);

test('standby: an unhomed corner move homes X and Y only after its own answer (#304)', STANDBY + `
  const homing = () => byTest('standby-home-submit');
  const offer = token => report(null, {token, corner: true, corner_home: true});
  const askHoming = async () => { await click(action()); await click(byTest('standby-confirm-extra')); await until(homing, 'homing asked on its own'); };
  await offer('offer-1');
  await click(action());
  assert(dialogText().includes('asks separately before homing'), 'the first question says homing is asked apart: ' + dialogText());
  await yes();
  eq(Object.keys(last('cmd', 'standby').args).sort(), ['confirmed', 'head', 'token'], 'Put in standby neither moves nor homes');
  await reply(last('cmd', 'standby'), {ok: true, failed: []});
  await offer('offer-2');
  await askHoming();
  eq(text(homing()), 'Home XY and park', 'its answer says what it does');
  assert(['G28 X Y', 'X5 Y5', 'path is clear', 'Cancel sends nothing'].every(w => dialogText().includes(w)), 'movement warning: ' + dialogText());
  eq(cmds('standby').length, 1, 'nothing sent before the second answer');
  await no();
  eq(cmds('standby').length, 1, 'cancel sends nothing');
  await offer('offer-3');
  await askHoming();
  await yes();
  const homed = last('cmd', 'standby');
  eq([homed.args.token, homed.args.head, homed.args.confirmed, homed.args.corner, homed.args.home], ['offer-3', null, true, true, true], 'homing is asked for this offer');
  await reply(homed, {ok: false, failed: ['home']});
  await offer('offer-4');
  assert(progress().includes('homing'), 'a failed homing names its step: ' + progress());
  for (const changed of [() => offer('offer-6'), () => report(null, {token: 'offer-5', corner: true, corner_home: false}),
    () => post({type: 'selection_changed'})]) {
    await offer('offer-5');
    await askHoming();
    await changed();
    await until(() => !dialogOpen(), 'an obsolete homing question is dismissed');
  }
  eq(cmds('standby').length, 2, 'no retry');
`);

test('standby: the emergency stop asked over the homing question survives Standby\'s safety check (#304)', STANDBY + `
  const offer = token => report(null, {token, corner: true, corner_home: true});
  await offer('offer-1');
  await click(action());
  await click(byTest('standby-confirm-extra'));
  await until(() => byTest('standby-home-submit'), 'homing asked on its own');
  // Both calls are synchronous: the emergency stop question is still queued behind the homing one's close when
  // Standby's safety check runs on the change.
  byTest('estop').click();   // replaces the homing question, which answers Cancel
  await offer('offer-2');
  await until(() => dialogOpen() && dialogText().includes('Emergency stop'), 'the emergency stop question opens');
  await offer('offer-3');
  await settle();
  assert(dialogOpen() && dialogText().includes('Emergency stop') && !byTest('standby-home-submit'), 'it stays: ' + dialogText());
  await yes();
  eq(cmds('emergency_stop').length, 1, 'the emergency stop is sent');
  eq(cmds('standby').length, 0, 'nothing sent for Standby');
  // A printer switch cancels a queued question too: nothing opens for the next printer.
  await offer('offer-4');
  await click(action());
  await click(byTest('standby-confirm-extra'));
  await until(() => byTest('standby-home-submit'), 'homing asked on its own');
  byTest('estop').click();
  await post({type: 'selection_changed'});
  await sleep(700);
  await until(() => !dialogOpen(), 'no question is left for the next printer');
  eq(cmds('emergency_stop').length, 1, 'no second emergency stop');
  eq(cmds('standby').length, 0, 'nothing sent for Standby');
`);

test('temperatures & fans: the chamber, only the drivers that report, and the four fans set where they are read', `
  await connect();
  const drivers = [['X', 45, 'ok'], ['Y', null, null], ['Z', 71, 'otpw'], ['T1', null, 'ok'], ['T2', null, 'ot'], ['T3', null, null], ['T4', null, null]]
    .map(([name, temp, state]) => ({name, temp, state}));
  await post({type: 'status', data: VIEW({chamber: 38.4, fan: 0.5, aux_fan: 0.25, drivers, features: ['cover_fan'], purifier: {fitted: true, mode: 3, recirculating: true, exhaust: 0, inner: 0.3}})});
  const card = byTest('temps-fans');
  assert(card && text(card).includes('Temperatures & fans'), 'the panel is on the Dashboard');
  assert(text(byTest('tf-chamber')).includes('38 °C'), 'the chamber is a reading of its own: ' + text(byTest('tf-chamber')));
  const drv = n => { const el = q('[data-driver="' + n + '"]', card); return el ? text(q('dd', el)) : null; };
  eq([drv('X'), drv('Y'), drv('Z'), drv('T1'), drv('T2'), drv('T3')], ['45 °C', null, '71 °C Hot (warning)', null, 'Overheated', null],
     'only the drivers that read a temperature or warn; "OK" alone is not a reading');
  assert(!text(byTest('tf-drivers')).includes('—'), 'no row of dashes: ' + text(byTest('tf-drivers')));
  const now = id => text(q('[data-fan="' + id + '"] .tf-fan-now', card));
  eq(['part', 'aux', 'exhaust', 'inner'].map(now), ['50 %', '25 %', '0 %', '30 %'], 'each of the four fans says what it runs at');
  const at = qa('[data-fan]', card).map(e => e.getBoundingClientRect());
  assert(at[1].left >= at[0].right - 1 && at[3].left >= at[2].right - 1 && at[2].top >= at[0].bottom - 1, 'two fans a row at the default width: ' + JSON.stringify(at.map(r => [Math.round(r.left), Math.round(r.top)])));
  assert(!q('#fan-exhaust', byTest('controls')) && !q('#fan-inner', byTest('controls')), 'no fan is set from Controls any more');
  assert(q('#fan-exhaust').disabled && text(q('#fan-exhaust-why')).includes('recirculates'), 'the exhaust is held while the cover recirculates, and says so: ' + text(q('#fan-exhaust-why')));
  eq(q('#fan-exhaust').getAttribute('aria-describedby'), 'fan-exhaust-why', 'its field points at the reason');
  await type(q('#fan-inner'), '40');
  await click(q('[data-focus-key="fan-inner"]'));
  eq(cmds('cover_fan').map(m => m.args), [{fan: 'inner', percent: 40}], 'a top-cover fan is set beside its reading');
  await reply(last('cmd', 'cover_fan'), true);
  const set = id => q('[data-focus-key="tf-' + id + '"]');
  assert(set('part').disabled, 'Set waits for a value');
  await type(q('#tf-part'), '40');
  await click(set('part'));
  eq(cmds('fan').map(m => m.args), [{fan: 'part', percent: 40}], 'part fan sent');
  await reply(last('cmd', 'fan'), true);
  await post({type: 'status', data: VIEW({drivers: drivers.map(d => ({...d, temp: null, state: null}))})});
  assert(text(byTest('tf-drivers')).includes('Motors off') && !qa('[data-driver]', card).length, 'motors off: one line, not seven dashes: ' + text(byTest('tf-drivers')));
  await post({type: 'status', data: VIEW({busy: true, state: 'printing', drivers, purifier: {fitted: true, exhaust: 0.6, inner: 0}})});
  await until(() => q('#tf-aux').disabled, 'fan fields off while printing');
  assert(set('aux').disabled && set('aux').getAttribute('aria-describedby') === 'heads-why', 'Set off, pointing at the reason');
  assert(!q('#fan-exhaust') && now('exhaust') === '60 %', 'a printer without the command for them shows the cover fans as readings');
  eq(cmds('fan').length, 1, 'nothing more sent');
  await post({type: 'status', data: VIEW({purifier: {fitted: false}})});
  assert(!q('[data-fan="exhaust"]', card) && !q('[data-fan="inner"]', card), 'no top cover: no cover fans');
`, { size: [1400, 900] });

test('busy machine disables guided commands; unload-when-done has no row; E-stop stays', `
  await connect();
  await post({type: 'status', data: VIEW({busy: true, machine_state: 'BED_LEVELING', options: {bed_level: true, unload_when_done: true}})});
  for (const sel of ['[data-load="0"]', '[data-unload="0"]', '[data-edit="0"]']) assert(q(sel).disabled, sel + ' disabled while calibrating');
  assert(text(byTest('heads-why')).includes('busy'), 'the reason is visible, not only a tooltip');
  eq(qa('#heads-why').length, 1, 'said once for the four toolheads, not under each card');
  assert(!qa('.hc').some(c => text(c).includes('busy')), 'no copy of the reason inside a card');
  for (const sel of ['[data-load="0"]', '[data-unload="3"]', '[data-edit="2"]']) eq(q(sel).getAttribute('aria-describedby'), 'heads-why', sel + ' points at the reason');
  assert(!q('[data-rfid="0"]').disabled && !q('[data-rfid="0"]').hasAttribute('aria-describedby'), 'busy alone leaves Read RFID on, with no reason attached');
  assert(!q('[data-test="estop"]').disabled, 'E-stop stays available');
  await tab('settings');
  assert(q('[data-cal="bed_mesh"]').disabled && document.body.textContent.includes('Calibration runs when it is idle'), 'calibration blocked, says why');
  assert(q('#pref-bed_level') && !q('#pref-unload_when_done'), 'unload_when_done has no row here (chosen in the print setup pop-up)');
  await tab('dash');
  if (!q('.hc-pick')) { await until(() => last('cmd', 'spools'), 'spools asked'); await reply(last('cmd', 'spools'), {spools: [{id: 7, name: 'Black', vendor: 'G', material: 'PLA', colour: '#111', remaining: 500, initial: 1000}], bindings: {}, via: 'direct'}); }
  await post({type: 'offline', error: 'timed out'});
  assert(text(byTest('heads-why')).includes('doesn'), 'offline: the shared reason says so: ' + text(byTest('heads-why')));
  for (const sel of ['[data-rfid="1"]', '.hc:nth-child(3) .hc-pick-btn']) {
    assert(q(sel) && (q(sel).disabled || q(sel).getAttribute('aria-disabled') === 'true'), sel + ' off while offline');
    eq(q(sel).getAttribute('aria-describedby'), 'heads-why', sel + ' points at the reason');
  }
`);

test('spool chooser: colour first; search is fuzzy over brand and name; an ID only matches exactly; nothing binds while searching', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'spools'), 'spools asked');
  const SP = [
    {id: 7, name: 'Matte Black', vendor: 'Prusament', material: 'PLA', colour: '#111111', remaining: 500, initial: 1000},
    {id: 12, name: 'Crème Brûlée', vendor: 'Polymaker', material: 'PLA', colour: '#eeddaa', remaining: 800, initial: 1000},
    {id: 120, name: 'Grey', vendor: 'Acme', material: 'PLA', colour: '#888888', remaining: 900, initial: 1000},
    {id: 5, name: 'Red', vendor: '3DJake', material: 'PLA', colour: '#cc0000', remaining: 700, initial: 1000}];
  await reply(last('cmd', 'spools'), {spools: SP, bindings: {}, via: 'direct'});
  await settle();
  eq(qa('[data-pick-panel], .oui-spick').length, 0, 'no picker is drawn until one is opened');
  await click(q('[data-pick="0"]'));
  const panel = () => q('[data-pick-panel="0"]');
  await until(() => panel() && q('.oui-spick-q', panel()), 'the picker opens with its search');
  assert(document.activeElement && panel().contains(document.activeElement), 'focus moves into the picker');
  assert(q('[data-spick="none"]', panel()), 'No spool is offered');
  const byColour = Object.fromEntries(SP.map(sp => [sp.colour, String(sp.id)]));
  const ids = () => qa('[data-colour]', panel()).map(e => byColour[e.dataset.colour]).join(',');
  const found = async v => { await type(q('.oui-spick-q', panel()), v); await settle(); return ids(); };
  eq(await found('prus'), '7', 'brand');
  eq(await found('creme'), '12', 'accents and case do not matter');
  eq(await found('12'), '12', 'a plain ID matches that spool only, not 120');
  eq(await found('#120'), '120', '#ID matches that spool');
  eq(await found('3'), '', 'a bare number is an ID only: "3" does not fuzzy-match the brand 3DJake');
  eq(await found('3d'), '5', 'with a letter it is a brand search');
  eq(cmds('bind_spool').length + cmds('unbind_spool').length, 0, 'nothing is bound or unbound while searching');
  await press('Escape'); await settle();
  assert(!panel(), 'Escape closes the picker');
`);

test('spool chooser: picking the linked spool again asks before it writes the head (#313)', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'spools'), 'spools asked');
  const SPOOL = {id: 7, name: 'Matte Black', vendor: 'Prusament', material: 'PLA', colour: '#111111', colours: [], remaining: 500, initial: 1000};
  await reply(last('cmd', 'spools'), {spools: [SPOOL], bindings: {'0': 7}, via: 'direct'});
  await settle();
  await click(q('[data-pick="0"]'));
  await until(() => q('[data-pick-panel="0"] [data-colour="#111111"]'), 'the picker opens');
  await click(q('[data-pick-panel="0"] [data-colour="#111111"]'));   // the spool an automatic link left unwritten
  await until(dialogOpen, 'link question for the linked spool');
  assert(dialogText().includes('pressure advance'), 'the reset is said first: ' + dialogText());
  await no();
  eq(cmds('bind_spool'), [], 'Go back writes nothing');
  await click(q('[data-pick="0"]'));
  await until(() => q('[data-pick-panel="0"] [data-colour="#111111"]'), 'the picker opens again');
  await click(q('[data-pick-panel="0"] [data-colour="#111111"]'));
  await yes();
  eq(cmds('bind_spool').map(m => m.args), [{head: 0, spool_id: 7, force: false, reset_pa: true}], 'one confirmed write of the same spool');
`);

test('spool chooser: the saved list shows before Spoolman answers; a pick shows at once and comes back when refused', `
  await until(() => last('hello'), 'hello sent');
  const SPOOL = {id: 7, name: 'Matte Black', vendor: 'Prusament', material: 'PLA', colour: '#111111', colours: [], remaining: 500, initial: 1000};
  await post({type: 'spools_cached', spools: [SPOOL], bindings: {}, stale: true});
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => q('.hc-pick'), 'the chooser is there from the saved list, before any Spoolman read answered');
  assert(text(q('.u1-heads')).includes('saved list'), 'and says it is the saved list: ' + text(q('.u1-heads')).slice(0, 200));
  await until(() => last('cmd', 'spools'), 'spools asked');
  await reply(last('cmd', 'spools'), {spools: [SPOOL], bindings: {}, via: 'direct'});
  await settle();
  assert(!text(q('.u1-heads')).includes('saved list'), 'Spoolman answered: no longer the saved list');
  await click(q('[data-pick="0"]'));
  await until(() => q('[data-pick-panel="0"] [data-colour="#111111"]'), 'the picker opens');
  await click(q('[data-pick-panel="0"] [data-colour="#111111"]'));   // one black spool: picked at once
  await until(() => !q('[data-pick-panel="0"]'), 'closed');
  await until(dialogOpen, 'link question');
  assert(dialogText().includes('pressure advance'), 'the pressure advance reset is said before the write (#313): ' + dialogText());
  await yes();
  eq(cmds('bind_spool').length, 1, 'bind asked');
  eq(last('cmd', 'bind_spool').args.reset_pa, true, 'the confirmed reset goes with the link');
  assert(q('.hc .oui-slot-amount'), 'the pick shows at once (the spool weight), before the plugin replied');
  await post({type: 'status', data: VIEW()});   // a status with the old links in between must not undo it
  assert(q('.hc .oui-slot-amount'), 'a status refresh keeps it');
  await fail(last('cmd', 'bind_spool'), 'printer said no');
  await settle();
  assert(!q('.hc .oui-slot-amount'), 'refused: the old link is back');
`);

for (const ok of [true, false]) test(`spool links: ignore a late ${ok ? 'success' : 'failure'} after switching printers`, `
  const spool = {...ROWS[0], initial: 1000};
  const setup = async gen => {
    await connect('stock', gen);
    await post({type: 'status', data: VIEW()});
    await reply(last('cmd', 'spools'), {spools: [spool], bindings: {}, via: 'direct'});
  };
  const link = async () => {
    await click(q('[data-pick="0"]'));
    await until(() => q('[data-pick-panel="0"] [data-colour="#111111"]'));
    await click(q('[data-pick-panel="0"] [data-colour="#111111"]'));
    await yes();
  };
  await setup(1);
  await link();
  const first = last('cmd', 'bind_spool');
  await post({type: 'selection_changed'});
  await setup(2);
  assert(!q('[data-pick="0"]').disabled, 'the previous printer cannot block this chooser');
  if (${ok}) await reply(first, {bindings: {'0': 7}});
  else await fail(first, 'the selected printer changed');
  assert(!q('.hc .oui-slot-amount'), 'no stale binding');
  await post({type: 'status', data: VIEW({bindings: {'0': 7}})});
  assert(q('.hc .oui-slot-amount'), 'a fresh binding from the new printer');
  await post({type: 'status', data: VIEW()});
  await link();
  eq(cmds('bind_spool').map(m => m.gen), [1, 2], 'new assignment on the new printer');
  await reply(last('cmd', 'bind_spool'), {bindings: {'0': 7}});
  assert(q('.hc .oui-slot-amount'), 'new link applied');
`);

test('spool links: Stock ignores a late assignment from another printer', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await reply(last('cmd', 'stock'), STOCK());
  await tab('stock');
  await click(q('[data-stock="7"]')); await yes();
  const pending = last('cmd', 'stock_assign');
  await post({type: 'selection_changed'});
  await connect('stock', 2);
  await post({type: 'status', data: VIEW()});
  await reply(last('cmd', 'stock'), STOCK());
  await reply(pending, {bindings: {'0': 7}});
  assert(!q('[data-linked="7"]') && q('[data-stock="7"]'), 'stale Stock link not applied');
  await click(q('[data-stock="7"]')); await yes();
  eq(cmds('stock_assign').map(m => m.gen), [1, 2], 'second printer accepts a new assignment');
  await reply(last('cmd', 'stock_assign'), {bindings: {'0': 7}});
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}, via: 'direct'});
  assert(q('[data-linked="7"]'), 'a read started before the Stock assignment cannot undo it');
`);

test('spool links: a failed read on the old printer cannot suppress the next one with polling off', `
  await post({type: 'config', settings: {spoolman_refresh_s: 0}});
  await connect();
  const first = last('cmd', 'spools');
  await post({type: 'selection_changed'});
  await connect('stock', 2);
  await fail(first, 'stale selection');
  eq(cmds('spools').map(m => m.gen), [1, 2], 'one immediate read for each printer');
`);

test('the printer photo: spools in the Spoolman colour, else the printer colour, else empty; the active spool lit', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', filename: 'cube.gcode', progress: 0.5, extruders: [0, 1, 2, 3].map(i => ({temp: 20, target: 0, active: i === 1})),
    heads: [head('PLA', {colour: '#00ff00'}), head('PETG', {colour: '#3e63dd'}), head(''), head('PLA', {colour: '#ffffff'})]})});
  await until(() => last('cmd', 'spools'), 'spools asked');
  await reply(last('cmd', 'spools'), {spools: [{id: 7, name: 'Orange', vendor: 'G', material: 'PETG', colour: '#ff7a00', remaining: 250, initial: 1000},
    {id: 12, name: 'Tri', vendor: 'G', material: 'PLA', colour: '#e5484d', colours: ['#e5484d', '#f5d90a', '#3e63dd'], remaining: 900, initial: 1000}], bindings: {'0': 7, '3': 12}, via: 'direct'});
  await settle();
  const fig = q('[data-test="job-card"] [data-test="printer-figure"]');
  assert(fig, 'the printer is shown in the status card');
  assert(!q('[data-test="job-card"] .art-printer'), 'the old icon is gone');
  const reel = n => fig.querySelector('.pf-reel[data-head="' + n + '"]');
  const paint = n => reel(n).style.getPropertyValue('--pf-paint');
  eq([reel(1).dataset.colour, paint(1)], ['#ff7a00', '#ff7a00'], 'T1: the linked Spoolman spool colour');
  eq([reel(2).dataset.colour, paint(2)], ['#3e63dd', '#3e63dd'], 'T2: the printer colour');
  assert(reel(3).hasAttribute('data-empty') && !reel(3).dataset.colour, 'T3: empty reel');
  for (const c of ['#e5484d', '#f5d90a', '#3e63dd']) assert(paint(4).includes(c), 'T4: every colour of a multi-colour spool: ' + paint(4));
  assert(reel(2).hasAttribute('data-active') && !reel(1).hasAttribute('data-active') && fig.querySelector('.pf-halo'), 'the active toolhead spool is lit');
  assert(qa('img', fig).every(i => i.complete && i.naturalWidth > 0), 'photo and light maps load');
  // The toolhead cards' spools: the linked spool's real fill; loaded with no Spoolman spool (amount unknown) the full
  // reel in its colour with the "?" badge, not the empty reel; nothing loaded the bare reel.
  const cardSpool = n => qa('.hc').find(c => text(c.querySelector('.oui-slot-badge')) === 'T' + n).querySelector('.oui-spool');
  const drawn = n => [cardSpool(n).dataset.level, cardSpool(n).hasAttribute('data-unknown'), cardSpool(n).querySelector('.oui-spool-unknown')?.textContent ?? null];
  eq(drawn(1), ['6', false, null], 'T1: 250 of 1000 g left');
  eq(drawn(2), ['1', true, '?'], 'T2: loaded, amount unknown: full reel with the unknown badge');
  { const t3 = qa('.hc').find(c => text(c.querySelector('.oui-slot-badge')) === 'T3'); assert(t3 && !t3.querySelector('.oui-spool') && text(t3).includes('No filament'), 'T3: nothing loaded says so, with no reel: ' + text(t3)); }
  eq(drawn(4), ['2', false, null], 'T4: 900 of 1000 g left');
  eq(fig.getAttribute('role'), 'img');
  eq(fig.getAttribute('aria-label'), 'Printer and spools: T1 orange PETG, T2 blue PETG (in use), T3 empty, T4 multicolour PLA', 'says what each toolhead holds');
  await post({type: 'offline', error: 'timed out'});
  await until(() => q('[data-test="printer-figure"][data-stale]'), 'last known values');
  const old = q('[data-test="printer-figure"]');
  assert(!old.querySelector('.pf-halo') && !old.getAttribute('aria-label').includes('(in use)'), 'stale: no spool lit, nothing said in use');
  await post({type: 'status', data: VIEW()});
  await settle();
  const idle = q('[data-test="job-card"] [data-test="printer-figure"]');
  assert(idle && !idle.querySelector('.pf-halo'), 'idle: still shown, no spool lit');
  assert(!idle.getAttribute('aria-label').includes('(in use)'), 'idle: no toolhead in use');
`);

test('thumbnails only for visible rows, two at a time, dropped on folder change', `
  await connect();
  await tab('files');
  await trees();
  await until(() => last('cmd', 'files'), 'files listed');
  const files = Array.from({length: 500}, (_, i) => ({name: 'f' + i + '.gcode', size: 1, modified: 500 - i, time: 60, thumb: '.thumbs/f' + i + '-300x300.png'}));
  await reply(last('cmd', 'files'), {path: 'gcodes', dirs: [{name: 'sub'}], files, disk: {free: 2e9}});
  await sleep(200);
  const asked = cmds('thumbnail');
  eq(asked.length, 2, 'two at a time');
  eq(asked[0].args, {path: 'gcodes/f0.gcode', thumb: '.thumbs/f0-300x300.png'}, 'listing thumb reused');
  await reply(asked[0], 'data:image/png;base64,AA');
  await until(() => cmds('thumbnail').length === 3, 'next one after a reply');
  const old = cmds('thumbnail')[1];
  await click(q('[data-folder="gcodes/sub"]'));
  eq(last('cmd', 'files').args.path, 'gcodes/sub', 'opened the folder');
  await reply(old, 'data:image/png;base64,BB');
  await reply(cmds('thumbnail')[2], 'data:image/png;base64,CC');
  await sleep(100);
  eq(cmds('thumbnail').length, 3, "the old folder's queue was dropped");
  assert(cmds('thumbnail').length < 50, 'never asks for every row');
`);

test('extended settings render the release format and an unfinished log is not Applied', `
  await connect('extended');
  await until(() => last('cmd', 'spools'));
  await reply(last('cmd', 'spools'), {spools: [], bindings: {}, via: 'direct'});
  await tab('settings');
  await until(() => last('cmd', 'ext_settings'), 'firmware settings asked');
  await reply(last('cmd', 'ext_settings'), {status: {Version: 'x'}, settings: GROUPS});
  const body = text(q('#fw-h').closest('section'));
  assert(body.includes('SSH Access') && body.includes('Remote Access') && body.includes('Remote Screen'), 'items and group labels shown: ' + body);
  assert(!body.includes('Debug only'), 'hidden setting left out');
  const sel = q('#ext-l-spoolman').closest('.fw-item').querySelector('.oui-select');
  sel.click(); await until(() => q('.oui-select-overlay') && !q('.oui-select-overlay[class*="enter-active"]'));
  eq(qa('.oui-select-overlay [role=option]').map(text), ['Enabled', 'Disabled'], 'hidden option left out');
  await mouse(qa('.oui-select-overlay [role=option]')[0]); await until(() => !q('.oui-select-overlay')); await settle();
  await click(btn('Apply Spoolman Integration'));
  await until(dialogOpen);
  assert(dialogText().includes('Spoolman URL'), 'asks the input the firmware declares');
  await until(() => document.activeElement === q('#dlg-input'), 'the field has focus');
  await type(q('#dlg-input'), 'http://10.0.0.2:7912');
  assert(q('#dlg-input').value === 'http://10.0.0.2:7912' && !q('[data-dlg="yes"]').disabled, 'typed: ' + q('#dlg-input').value);
  await yes();
  await until(dialogOpen);
  assert(dialogText().includes('Enable Spoolman integration?'), "shows the firmware's own confirmation");
  await yes();
  const set = last('cmd', 'ext_set');
  eq(set.args, {setting_id: 'spoolman', value: 'enabled', inputs: {SPOOLMAN_URL: 'http://10.0.0.2:7912'}}, 'inputs sent');
  await reply(set, {ok: null, log: 'Applying changes...\\n', error: "the printer didn't report how this ended"});
  assert(alerts().includes('Result unknown'), 'an unfinished log is not Applied: ' + alerts());
  await until(() => cmds('ext_settings').length === 2, 'read again after Apply (U1-063)');
  assert(q('#ext-l-spoolman') && text(q('.fw-log')).includes('Applying changes'), 'the card and its log stay while it reads again');
`, { needsGroups: true });

test('extended settings: a failed Apply shows the value in force again (U1-063)', `
  await connect('extended');
  await until(() => last('cmd', 'spools'));
  await reply(last('cmd', 'spools'), {spools: [], bindings: {}, via: 'direct'});
  await tab('settings');
  await until(() => last('cmd', 'ext_settings'), 'firmware settings asked');
  await reply(last('cmd', 'ext_settings'), {status: {Version: 'x'}, settings: GROUPS});
  const item = () => q('#ext-l-spoolman').closest('.fw-item').querySelector('.oui-select');
  const before = text(item());
  await pick(item(), 'Enabled');
  await click(btn('Apply Spoolman Integration'));
  await until(dialogOpen);
  await until(() => document.activeElement === q('#dlg-input'), 'the field has focus');
  await type(q('#dlg-input'), 'http://10.0.0.2:7912');
  await yes();
  await yes();
  await fail(last('cmd', 'ext_set'), 'refused');
  await until(() => text(item()) === before, 'back to the value in force: ' + text(item()));
`, { needsGroups: true });


test('settings draft survives mode switch; Saved needs the plugin answer', `
  await connect();
  const config = {type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {installed: true},
    settings: {mode: 'automagic', host: '', api_key: '', printer_name: 'Bench U1', spoolman_url: '', rfid_auto_sync: false, purifier: 'auto'},
    automations: [{key: 'rfid_auto_sync', label: 'RFID sync', help: 'h', automagic: true, choices: null},
                  {key: 'purifier', label: 'Top cover', help: 'h', automagic: 'auto', choices: ['auto', 'off']}]};
  await post(config);
  await tab('settings');
  await click(q('[data-mode="expert"]'));
  await click(q('#auto-rfid_auto_sync'));
  assert(document.body.textContent.includes('Unsaved changes'), 'unsaved change shown');
  await click(q('[data-mode="automagic"]'));
  await click(q('[data-mode="expert"]'));
  assert(q('#auto-rfid_auto_sync').checked, 'draft kept across Automagic/Expert');
  await click(byTest('save'));
  const save = last('save_settings');
  eq([save.settings.mode, save.settings.rfid_auto_sync], ['expert', true], 'draft sent');
  assert(!document.body.textContent.includes('Settings saved'), 'no Saved before the answer');
  await fail(save, 'disk full');
  assert(alerts().includes('Not saved') && alerts().includes('disk full'), 'failure shown and kept');
  assert(q('#auto-rfid_auto_sync').checked, 'typed value kept after a failure');
  await click(byTest('save'));
  const again = last('save_settings');
  await post({...config, mode: 'expert', settings: {...config.settings, mode: 'expert', rfid_auto_sync: true}, stored: {rfid_auto_sync: true}});
  await reply(again, {saved: true});
  assert(document.body.textContent.includes('Settings saved'), 'Saved after the answer');
  assert(!document.body.textContent.includes('Unsaved changes'), 'nothing pending after saving');
  eq(q('#c-key').type, 'password', 'API key masked');
`);

test('console routes M112 to the urgent path and shows replies', `
  await connect();
  await EXPERT();
  await type(q('#console-cmd'), 'm112');
  await press('Enter');
  await until(dialogOpen, 'M112 asks like the E-stop button');
  assert(btn('Stop now', dialogEl()), 'explicit confirm label');
  await yes();
  eq(cmds('emergency_stop').length, 1, 'urgent path');
  eq(cmds('gcode'), [], 'not queued as G-code');
  await type(q('#console-cmd'), 'M105');
  await press('Enter');
  await until(() => last('cmd', 'gcode'));
  await reply(last('cmd', 'gcode'), {ok: true, output: ['ok T0:21.0 /0.0'], note: 'replies since'});
  const log = text(q('[role=log]'));
  assert(log.includes('accepted') && log.includes('T0:21.0'), log);
`);

const SETUP_BUSY = { ...SETUP_FULL, printer: { ...SETUP_FULL.printer, busy: true, doing: ['BED_LEVELING', 'standby'] } };
test('setup: the print, the printer, a card per filament with its head, spool and the preview', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  eq(text(byTest('job-meta')), '2h 12m 34s · 26.4 g', 'time and weight');
  eq(text(byTest('job-meta2')), '175 layers · 522 tool changes', 'layers and tool changes');
  const line = text(byTest('printer'));
  assert(line.includes('Snapmaker U1') && line.includes('192.168.1.40') && line.includes('Ready'), 'printer: ' + line);
  eq(qa('.su-card').length, 4, 'one card per filament');
  const c0 = q('.su-card[data-f="0"]');
  eq(text(c0.querySelector('.su-card-title')), 'Filament 1 · PETG', 'card title in words, no bracket');
  assert(text(c0).includes('Head 1') && text(c0).includes('Generic Leaf Green'), 'card 1: ' + text(c0));
  assert(!c0.querySelector('.hp text'), 'no head number inside the drawing: the text under it says it');
  assert(c0.getAttribute('aria-haspopup') === 'dialog' && c0.querySelector('.su-card-chev'), 'a real button with a visible change sign');
  eq(getComputedStyle(c0.querySelector('.hp-strand')).stroke, 'rgb(108, 191, 90)', 'strand in the Spoolman colour');
  eq(getComputedStyle(q('.su-card[data-f="3"] .hp-strand')).stroke, 'rgb(245, 158, 11)', 'no spool: the printer colour');
  assert(byTest('preview') && byTest('preview').getAttribute('aria-label').includes('Top view'), 'preview drawn');
  const pv = byTest('preview'), k = pv.width / 200, cellAt = (x, y) => {   // the fixture's 120-cell map in 188 px
    const d = pv.getContext('2d').getImageData(Math.round((6 + (x + 0.5) * 188 / 120) * k), Math.round((6 + (119 - y + 0.5) * 188 / 120) * k), 1, 1).data;
    return [d[0], d[1], d[2], d[3]];
  };
  const tray = cellAt(100, 60), inlay = cellAt(30, 88), outside = cellAt(1, 1);
  assert(tray[3] === 255 && tray[1] > tray[0] && tray[1] > tray[2], 'tray in its head colour (green): ' + tray);
  assert(inlay[2] > tray[2] + 40, 'the filament under the top shows through (blue): ' + inlay + ' vs ' + tray);
  eq(outside[3], 0, 'nothing printed: transparent');
  assert(byTest('menu') && byTest('flow-more') && byTest('cover-more'), 'extra controls offered');
  eq(byTest('flow-more').getAttribute('aria-label'), 'Flow calibration heads', 'flow options say what opens');
  eq(byTest('cover-more').getAttribute('aria-label'), 'Top cover options: Auto', 'cover options say what opens, with the value');
  assert(!text(byTest('flow-more')).includes('…') && !text(byTest('cover-more')).includes('…'), 'no bare ellipsis buttons');
  assert(!alerts() && !byTest('send').disabled && text(byTest('send')) === 'Apply & continue', 'nothing to confirm');
  await click(byTest('send'));
  const s0 = __t.submits[0];
  eq(s0.map, {0: 0, 1: 2, 2: 1, 3: 3}, 'map');
  eq([s0.prefs.tangle_level, s0.prefs.exhaust_fan, s0.remember], ['medium', 60, true], 'prefs as offered');
  assert(!('schedule' in s0), 'Print now sends no schedule');
`, { mode: 'setup', data: SETUP_FULL });

test('setup: a scheduled start is sent only when chosen and valid', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(!byTest('start-at') && !byTest('start-hours') && !byTest('start-hint'), 'Print now: no inputs');
  const [now, at, delay] = qa('button', byTest('start-when'));
  eq([text(now), text(at), text(delay)], ['Print now', 'At date & time', 'After delay'], 'choices');
  const type = async (el, v) => { el.value = v; el.dispatchEvent(new Event('input', { bubbles: true })); await settle(); };
  await click(at);
  assert(byTest('start-at').value.endsWith(':00') && !byTest('send').disabled, 'a full hour, ready to send');
  await type(byTest('start-at'), '2000-01-01T00:00');
  assert(byTest('send').disabled && text(document.body).includes('between 1 minute and 72 hours'), 'a past time blocks Send and says why');
  await click(delay);
  await type(byTest('start-hours'), '0');
  assert(byTest('send').disabled, '0 minutes blocks Send');
  await type(byTest('start-hours'), '2');
  await type(byTest('start-minutes'), '30');
  assert(byTest('start-hint') && !byTest('send').disabled, 'hint shown, ready');
  await click(byTest('send'));
  eq(__t.submits[0].schedule, { mode: 'delay', delay_s: 9000 }, 'schedule sent');
`, { mode: 'setup', data: SETUP_FULL });

test('setup: a colour mismatch is a warning with both colours, each named', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  const c0 = q('.su-card[data-f="0"]'), hint = c0.querySelector('[data-test="colour-hint"]');
  assert(hint, 'filament 1 (blue) on T1 (green): flagged');
  eq(hint.dataset.tone, 'warn', 'warning tone');
  const probe = document.createElement('span'); probe.style.color = 'var(--oui-warning)'; hint.append(probe);
  eq(getComputedStyle(hint.querySelector('.su-mismatch-title')).color, getComputedStyle(probe).color, 'in the warning colour, not grey');
  probe.remove();
  assert(hint.querySelector('.oui-icon, svg'), 'warning icon');
  assert(text(hint).includes('Colour differs'), 'says it in words: ' + text(hint));
  const proj = hint.querySelector('[data-test="hint-project"]'), load = hint.querySelector('[data-test="hint-loaded"]');
  eq([text(proj), text(load)], ['Project', 'Loaded'], 'each colour labelled');
  eq(getComputedStyle(proj.querySelector('.oui-swatch')).backgroundColor, 'rgb(59, 130, 246)', 'project swatch: the filament colour');
  eq(getComputedStyle(load.querySelector('.oui-swatch')).backgroundColor, 'rgb(108, 191, 90)', 'loaded swatch: the head colour');
  assert(proj.compareDocumentPosition(load) & Node.DOCUMENT_POSITION_FOLLOWING, 'project then loaded');
  assert(c0.getAttribute('aria-label').includes('T1 holds another colour'), 'in the card name too: ' + c0.getAttribute('aria-label'));
  assert(!q('.su-card[data-f="3"] [data-test="colour-hint"]'), 'filament 4 (yellow) on T4 (amber): no flag');
  assert(c0.querySelector('.su-card-id [data-test="card-warn"]'), 'the head itself is marked, next to its name');
  assert(!q('.su-card[data-f="3"] [data-test="card-warn"]'), 'a head that matches is not marked');
`, { mode: 'setup', data: SETUP_FULL });

test('setup: at 900 px the four cards are two by two', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  const r = qa('.su-card').map(c => c.getBoundingClientRect());
  eq(r.length, 4, 'four cards');
  assert(Math.abs(r[0].top - r[1].top) < 1 && Math.abs(r[2].top - r[3].top) < 1 && r[2].top > r[0].bottom, 'two rows of two: ' + r.map(x => Math.round(x.left) + ',' + Math.round(x.top)));
  assert(Math.abs(r[0].left - r[2].left) < 1 && Math.abs(r[1].left - r[3].left) < 1 && Math.abs(r[0].width - r[3].width) < 1, 'two equal columns, no orphan');
`, { mode: 'setup', data: SETUP_FULL, size: [900, 900] });

test('setup: the top view drawn after the window opened takes the placeholder\'s place', `
  assert(byTest('preview-wait') && !byTest('preview'), 'a placeholder while the plugin draws the top view');
  const box = byTest('preview-wait').getBoundingClientRect();
  await post({preview: ${JSON.stringify(SETUP_FULL.job.preview)}});
  await until(() => byTest('preview'), 'the top view arrives');
  assert(!byTest('preview-wait'), 'the placeholder is gone');
  const r = byTest('preview').getBoundingClientRect();
  eq([r.width, r.height], [box.width, box.height], 'same size: nothing moves');
`, { mode: 'setup', data: { ...SETUP_FULL, job: { ...SETUP_FULL.job, preview: null, preview_pending: true } } });

test('setup: no top view at all leaves no placeholder', `
  await post({preview: null});
  await settle();
  assert(!byTest('preview-wait') && !byTest('preview'), 'nothing shown');
`, { mode: 'setup', data: { ...SETUP_FULL, job: { ...SETUP_FULL.job, preview: null, preview_pending: true } } });

test('setup: a control the printer lacks is not shown', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(!byTest('flow-more') && !q('#su-p-flow_calibrate') && !q('#su-p-time_lapse_camera') && !byTest('preview'), 'only what was offered');
  assert(q('#su-p-bed_level'), 'bed leveling offered');
  await click(byTest('menu')); await until(() => q('.oui-menu'), 'menu');
  eq(qa('.oui-menu [data-menu]').map(b => b.dataset.menu), ['plugin-settings'], 'no print preferences to offer: only plugin settings');
  await press('Escape'); await until(() => !q('.oui-menu'), 'menu closed');
  await click(byTest('cover-more'));
  await until(() => byTest('cover-pop'), 'cover popover');
  assert(!byTest('exhaust-mode') && !byTest('inner-mode'), 'no fan control without the command');
`, { mode: 'setup' });

test('setup: choose a head on the card; another material needs a confirmation tied to the mapping', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  const card = () => q('.su-card[data-f="1"]');
  card().focus();
  await press('Enter');
  await until(() => q('.su-pick'), 'head picker open');
  await until(() => document.activeElement && document.activeElement.matches('.su-pick-head'), 'focus in the picker');
  await click(q('.su-pick-head[data-pick="2"]'));            // PETG -> empty T3
  await until(() => !q('.su-pick'), 'picker closed');
  eq(card().dataset.t, '2', 'mapped to T3');
  assert(document.activeElement === card(), 'focus back on the card');
  assert(alerts().includes('T3'), 'warning announced: ' + alerts());
  assert(byTest('card-warn'), 'warning sign on the card');
  assert(byTest('send').disabled, 'send waits for the confirmation');
  await click(q('#su-ack'));
  assert(!byTest('send').disabled && text(byTest('send')).includes('warning'), 'says it sends with a warning');
  await click(card()); await until(() => q('.su-pick'), 'open again');
  await click(q('.su-pick-head[data-pick="3"]'));            // PETG -> PLA T4: another warning set
  assert(!q('#su-ack').checked && byTest('send').disabled, 'a new warning needs a new confirmation');
  assert(document.body.textContent.includes('previous check'), 'says why the box was cleared');
  await click(q('#su-ack'));
  await click(byTest('send'));
  eq(__t.submits.map(m => m.acknowledged), [['material:1:3']], 'sends the ids it confirmed');
  await click(byTest('send'));
  eq(__t.submits.length, 1, 'a second click does not send twice');
`, { mode: 'setup' });

test('setup: the Print dialog\'s slots survive a toolhead refresh; Auto map still re-picks', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  const before = qa('.su-card').map(c => c.dataset.t);
  await post({heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: false, map: {0: 3, 1: 3, 2: 3, 3: 3}});
  eq(qa('.su-card').map(c => c.dataset.t), before, 'a refresh keeps the slots picked in OrcaSlicer');
  await click(byTest('automap'));
  await post({heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: false, map: {0: 3, 1: 3, 2: 3, 3: 3}});
  eq(q('.su-card[data-f="0"]').dataset.t, '3', 'Auto map replaces them');
`, { mode: 'setup', data: {...SETUP_FULL, keep_map: true} });

test('setup: saved printers: pick one next to Send; Send waits for its toolheads, the stored PA hides', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  const pick = byTest('printer-pick');
  assert(pick, 'printer picker shown');
  assert(text(q('.su-printer-name')).includes('Bench U1'), 'the preset printer by the printer name: ' + text(q('.su-printer-name')));
  assert(byTest('stored-pa'), 'stored PA offered for the first printer');
  await click(pick); await until(() => q('.oui-select-overlay'), 'options open');
  eq(qa('.oui-select-overlay [role="option"] .oui-truncate:first-child').map(o => o.textContent.trim()), ['Bench U1', 'Right'], 'printers by name, each with its address under it');
  await click(qa('.oui-select-overlay [role="option"]')[1]);
  await until(() => sent().some(m => m.printer === 1), 'pick posted');
  assert(text(q('.su-printer-name')).includes('Right') && text(byTest('printer')).includes('192.0.2.20'), 'header follows the pick');
  assert(byTest('send').disabled, 'Send waits for the picked printer');
  await post({printer: 0, heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: false, map: {}});
  assert(byTest('send').disabled, 'a late read of the first printer is ignored');
  await post({printer_offline: 1});
  assert(text(byTest('printer')).includes('Offline') && byTest('send').disabled, 'an unreachable pick is said, Send off');
  assert(!byTest('stored-pa'), "the first printer's stored PA is not offered");
  await post({printer: 1, heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: true, map: {0: 2}});
  eq(q('.su-card[data-f="0"]').dataset.t, '2', 'cards mapped again for that printer');
  assert(byTest('busy'), 'that printer busy: said');
  eq(byTest('send').getAttribute('aria-describedby'), 'su-why', 'Send waits only for the warnings of the new map, not for the busy printer');
  await post({heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: false, map: ${JSON.stringify(SETUP_FULL.map)}});
  assert(!byTest('send').disabled, 'Send on once read and idle');
  await click(byTest('send'));
  eq(__t.submits[0].printer, 1, 'the answer names the printer shown');
`, { mode: 'setup', data: { ...SETUP_FULL, pa: { 0: 0.04 }, printers: [{ name: '', address: '192.0.2.10' }, { name: 'Right', address: '192.0.2.20' }], printer_index: 0,
  printer: { ...SETUP_FULL.printer, name: 'Bench U1' } } });

test('setup: a picked printer brings its own multiACE, options and stored PA', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(byTest('stored-pa') && !byTest('multiace') && q('#su-p-bed_level'), 'the first printer: its PA, toolhead cards, its options');
  await click(byTest('printer-pick')); await until(() => q('.oui-select-overlay'), 'options open');
  await click(qa('.oui-select-overlay [role="option"]')[1]);
  await post({printer: 1, heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: false, map: {}, multiace: true, prefs: {flow_calibrate: true}, pa: {1: 0.06}});
  assert(byTest('multiace') && !q('.su-card'), 'multiACE on the picked printer: no toolhead choice');
  assert(!q('#su-p-bed_level') && q('#su-p-flow_calibrate'), 'only the options the picked printer offers');
  assert(text(q('label[for="su-pa"]')).includes('T2 0.06'), "the picked printer's stored PA: " + text(q('label[for="su-pa"]')));
  await click(byTest('send'));
  eq(Object.keys(__t.submits[0].prefs), ['flow_calibrate'], 'the answer holds the picked printer options only');
`, { mode: 'setup', data: { ...SETUP_FULL, pa: { 0: 0.04 }, printers: [{ name: '', address: '192.0.2.10' }, { name: 'Right', address: '192.0.2.20' }], printer_index: 0,
  printer: { ...SETUP_FULL.printer, name: 'Bench U1' } } });

test('setup: multiACE suggestions clear during printer switch', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(text(byTest('ace-advice')).includes('T1'), 'initial hint');
  await click(byTest('printer-pick')); await until(() => q('.oui-select-overlay'), 'options open');
  await click(qa('.oui-select-overlay [role="option"]')[1]);
  assert(!byTest('ace-advice'), 'old hint removed before next printer answers');
  await post({printer: 0, heads: ${JSON.stringify(SETUP_FULL.heads)}, multiace: true, ace_advice: [{filament: 0, unit: 0, slot: 0, head: 0}]});
  assert(!byTest('ace-advice'), 'old printer refresh cannot restore stale hints');
  await post({printer: 1, heads: ${JSON.stringify(SETUP_FULL.heads)}, multiace: true, ace_advice: [{filament: 0, unit: 1, slot: 1, head: 1}]});
  assert(text(byTest('ace-advice')).includes('T2'), 'picked printer hint only');
  assert(!q('.su-card'), 'suggestion does not enable routing choices');
  await post({printer_offline: 1});
  assert(!byTest('ace-advice'), 'offline printer hints hidden');
`, { mode: 'setup', data: { ...SETUP_FULL, multiace: true, ace_advice: [{filament: 0, unit: 0, slot: 0, head: 0}],
  printers: [{ name: 'Left', address: '192.0.2.10' }, { name: 'Right', address: '192.0.2.20' }], printer_index: 0 } });

test('setup: Heads settings follow a picked printer (NEON M20)', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await click(byTest('heads'));
  await until(() => last('cmd', 'spools'), 'spools asked');
  eq(q('#hs-v-0').value, 'Generic', "the first printer's T1");
  await click(byTest('printer-pick')); await until(() => q('.oui-select-overlay'), 'options open');
  await click(qa('.oui-select-overlay [role="option"]')[1]);
  await until(() => sent().some(m => m.printer === 1), 'pick posted');
  assert(!q('#hs-v-0'), 'no edits while the picked printer is read: the old form is gone');
  const other = ${JSON.stringify(SETUP_FULL.heads)}.map((h, i) => i === 0 ? {...h, vendor: 'Sunlu', type: 'ASA'} : h);
  await post({printer: 1, heads: other, busy: false, map: ${JSON.stringify(SETUP_FULL.map)}});
  await until(() => q('#hs-v-0') && q('#hs-v-0').value === 'Sunlu', "the picked printer's T1: " + (q('#hs-v-0') || {}).value);
  assert(!q('#hs-v-0').disabled, 'editable again');
`, { mode: 'setup', data: { ...SETUP_FULL, pa: { 0: 0.04 }, printers: [{ name: '', address: '192.0.2.10' }, { name: 'Right', address: '192.0.2.20' }], printer_index: 0,
  printer: { ...SETUP_FULL.printer, name: 'Bench U1' } } });

test('setup: a printer that can\'t be picked puts the choice back', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await click(byTest('printer-pick')); await until(() => q('.oui-select-overlay'), 'options open');
  await click(qa('.oui-select-overlay [role="option"]')[1]);
  await post({printer_index: 0});
  assert(text(q('.su-printer-name')).includes('Bench U1') && !byTest('send').disabled, 'back on the first printer, Send on');
`, { mode: 'setup', data: { ...SETUP_FULL, pa: { 0: 0.04 }, printers: [{ name: '', address: '192.0.2.10' }, { name: 'Right', address: '192.0.2.20' }], printer_index: 0,
  printer: { ...SETUP_FULL.printer, name: 'Bench U1' } } });

test('setup: no saved printers, no picker', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(!byTest('printer-pick'), 'no picker');
`, { mode: 'setup', data: SETUP_FULL });

test('setup: a busy printer: Send stores the file, pre-print options locked', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(text(byTest('busy')).includes('stored and not started'), 'busy notice: ' + text(byTest('busy')));
  assert(text(byTest('busy')).includes('Leveling the bed'), 'busy says what the printer is doing: ' + text(byTest('busy')));
  await post({heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: true, doing: ['PRINTING', 'printing']});
  await until(() => text(byTest('busy')).includes('Printing'), 'a print: its state in words');
  assert(!byTest('send').disabled && !q('.su-card').disabled, 'Send and the toolheads stay on: the file is stored for later');
  assert(q('#su-p-bed_level').disabled && q('#su-p-time_lapse_camera').disabled, 'pre-print options locked: nothing runs on a busy printer');
  // Orca Cloud report (2026-12-28): a ticked, greyed box read as "it will level later"; the U1 takes none of them now
  assert(!q('#su-p-bed_level').checked && !q('#su-p-flow_calibrate').checked && !q('#su-p-time_lapse_camera').checked,
    'never shown ticked on a busy U1, saved defaults on or off');
  // GitHub #244: what goes into the stored file stays editable for a send to a busy U1
  assert(!byTest('cover-more').disabled, 'the top cover mode is written into the file: still editable');
  assert(q('#su-pa') && !q('#su-pa').disabled, 'stored pressure advance is written into the file: still editable');
  const why = text(byTest('busy-options'));
  assert(why.includes('takes no print options') && why.includes('keeps neither them nor the toolhead mapping for a later start'), 'what the file does not keep: ' + why);
  assert(why.includes('Settings > Printing > Printer print options') && why.includes('Auto bed leveling') && why.includes('from Files'), 'how to set it once idle: ' + why);
  assert(!q('#su-why'), 'busy is not said again above the buttons');
  eq(document.body.textContent.split('stored and not started').length - 1, 1, 'busy said once');
  eq(byTest('send').getAttribute('aria-describedby'), 'su-busy', 'Apply points at the banner for why');
  eq(byTest('busy').id, 'su-busy', 'the banner is that reason');
  await click(byTest('menu')); await until(() => q('.oui-menu'), 'menu');
  assert(q('.oui-menu [data-menu="prefs"]').disabled && !q('.oui-menu [data-menu="plugin-settings"]').disabled, 'preferences locked, plugin settings still open');
  await press('Escape'); await until(() => !q('.oui-menu'), 'menu closed');
  await post({heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: false, map: {}});
  assert(!byTest('busy') && !byTest('busy-options') && !byTest('send').disabled && !q('.su-card').disabled, 'unlocked when ready');
  assert(q('#su-p-bed_level').checked && !q('#su-p-flow_calibrate').checked && q('#su-p-time_lapse_camera').checked && !q('#su-p-bed_level').disabled,
    'idle again: the saved choices show again, none lost');
  await post({heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: true, multiace: true, map: {}});
  await until(() => byTest('busy'), 'busy again, now with multiACE');
  assert(byTest('cover-more').disabled && q('#su-pa').disabled && !byTest('busy-options'), 'multiACE leaves the file as sliced: nothing to change on a busy U1');
`, { mode: 'setup', data: { ...SETUP_BUSY, pa: { 0: 0.04 } } });

test('setup: a busy U1 that OrcaSlicer uploads to itself gets nothing, so the window never says stored there', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  const busy = text(byTest('busy'));
  assert(busy.includes('Nothing is sent to a busy printer from here') && busy.includes('Send it again when it’s free'), 'refused, said: ' + busy);
  assert(!busy.includes('stored') && !byTest('busy-options'), 'no stored file to print from Files later: ' + busy);
  await click(byTest('printer-pick')); await until(() => q('.oui-select-overlay'), 'options open');
  await click(qa('.oui-select-overlay [role="option"]')[1]);
  await until(() => text(byTest('busy')).includes('stored and not started'), 'another saved printer: U1 Control uploads and stores it');
  assert(byTest('busy-options'), 'and what the stored file keeps');
`, { mode: 'setup', data: { ...SETUP_BUSY, busy_refused: 0, printers: [{ name: '', address: '192.0.2.10' }, { name: 'Right', address: '192.0.2.20' }], printer_index: 0 } });

test('setup: the printer agent refuses a busy U1 at every step: the window says nothing is sent', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(text(byTest('busy')).includes('Nothing is sent to a busy printer from here') && !byTest('busy-options'), text(byTest('busy')));
`, { mode: 'setup', data: { ...SETUP_BUSY, busy_refused: true } });

test('setup: Send to a busy U1 leaves the saved print options as they were, defaults on', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(byTest('busy') && !q('#su-p-bed_level').checked && !q('#su-p-time_lapse_camera').checked, 'busy: shown unticked');
  await click(q('#su-p-bed_level'));
  assert(!q('#su-p-bed_level').checked, 'a locked box does not change');
  await click(byTest('send'));
  eq(__t.submits.length, 1, 'stored');
  const p = __t.submits[0].prefs;
  eq([p.bed_level, p.flow_calibrate, p.time_lapse_camera], [true, false, true], 'the saved choices go back unchanged (the plugin sends none to a busy U1)');
  eq(__t.submits[0].shown_busy, true, 'says it was confirmed while shown busy: the plugin then sends and starts nothing, even if the U1 is free by then');
`, { mode: 'setup', data: SETUP_BUSY });

test('setup: a busy U1 with leveling off by default: unticked busy and idle, nothing turned on', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(!q('#su-p-bed_level').checked && !q('#su-p-time_lapse_camera').checked, 'busy: unticked');
  await post({heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: false, map: {}});
  await until(() => !byTest('busy'), 'idle');
  assert(!q('#su-p-bed_level').checked && !q('#su-p-time_lapse_camera').checked && !q('#su-p-bed_level').disabled, 'idle: still off, and can be ticked now');
  await click(q('#su-p-bed_level'));
  assert(q('#su-p-bed_level').checked, 'ticked on the idle U1');
  await click(byTest('send'));
  eq(__t.submits[0].prefs.bed_level, true, 'the choice made on the idle U1 is sent');
  eq(__t.submits[0].shown_busy, false, 'confirmed while shown idle');
`, { mode: 'setup', data: { ...SETUP_BUSY, prefs: { ...SETUP_FULL.prefs, bed_level: false, time_lapse_camera: false } } });

test('setup: auto mapping, plugin settings, print preferences and the top-cover fans', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await click(q('.su-card[data-f="0"]')); await until(() => q('.su-pick'));
  await click(q('.su-pick-head[data-pick="3"]'));
  await click(byTest('automap'));
  assert(sent().some(m => m.refresh), 'asks the plugin to match again');
  await post({heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: false, map: {0: 0, 1: 2, 2: 1, 3: 3}});
  eq(q('.su-card[data-f="0"]').dataset.t, '0', 'auto mapping replaces a hand choice');
  assert(!byTest('plugin-settings') && !byTest('prefs'), 'no separate settings buttons: one overflow');
  assert(!document.body.textContent.includes('once this window is closed'), 'no sentence explaining where it opens');
  byTest('menu').focus();
  await press('Enter');
  await until(() => q('.oui-menu'), 'the overflow opens from the keyboard');
  eq(byTest('menu').getAttribute('aria-haspopup'), 'menu', 'announced as a menu');
  eq(qa('.oui-menu [role=menuitem]').map(b => text(b)), ['Print preferences', 'Plugin settings'], 'both destinations in one menu');
  await until(() => document.activeElement && document.activeElement.dataset.menu === 'prefs', 'focus on the first item');
  await press('ArrowDown');
  eq(document.activeElement.dataset.menu, 'plugin-settings', 'arrows move');
  await press('Enter');
  await until(() => sent().some(m => m.open_settings), 'asks the tab to open Settings');
  assert(document.activeElement === byTest('menu'), 'focus back on the menu button');
  await press('Enter'); await until(() => q('.oui-menu [data-menu="prefs"]'));
  await press('Enter');
  await until(() => byTest('prefs-dialog'), 'preferences dialog');
  assert(text(byTest('prefs-dialog')).includes('Air printing'), 'tangle detection named as air printing');
  eq(qa('[data-level="spaghetti_level"] [role=radio], [data-level="spaghetti_level"] button').length, 2, 'spaghetti: low/high only');
  await click([...qa('[data-level="tangle_level"] button')].find(b => text(b) === 'High'));
  await click(btn('Close', q('.oui-dialog')));
  await until(() => !q('.oui-dialog'), 'dialog closed');
  await click(byTest('cover-more')); await until(() => byTest('exhaust-mode'), 'exhaust control in a cooling mode');
  assert(!byTest('inner-mode'), 'no recirculation fan outside keep warm');
  await click([...qa('[data-test="exhaust-mode"] button')].find(b => text(b) === 'Off'));
  await click(byTest('send'));
  const s0 = __t.submits[0];
  eq([s0.prefs.tangle_level, s0.prefs.exhaust_fan], ['high', 0], 'chosen preferences sent');
`, { mode: 'setup', data: SETUP_FULL });

test('setup: Heads settings show and keep a head type outside the 14 offered (U1-062)', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await click(byTest('heads'));
  await until(() => last('cmd', 'spools'), 'spools asked');
  await reply(last('cmd', 'spools'), {spools: [], bindings: {}});
  assert(text(q('[data-head="0"]')).includes('PPS'), 'shown: ' + text(q('[data-head="0"]')));
  await click(q('[data-head="0"] button[type="submit"]'));
  await yes();
  await until(() => cmds('set_filament').length, 'saved');
  eq(cmds('set_filament')[0].args.type, 'PPS', 'kept');
`, { mode: 'setup', data: {...SETUP_FULL, heads: SETUP_FULL.heads.map(h => (h.index === 0 ? {...h, type: 'PPS'} : h))} });

test('setup: Heads settings keep a multi-colour head unless its colour is picked (#313)', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await click(byTest('heads'));
  await until(() => last('cmd', 'spools'), 'spools asked');
  await reply(last('cmd', 'spools'), {spools: [], bindings: {}});
  const save = () => click(q('[data-head="0"] button[type="submit"]'));
  await save();
  await until(dialogOpen, 'asks about the pressure advance reset');
  await no();
  eq(cmds('set_filament'), [], 'Go back writes nothing');
  await save();
  await yes();
  await until(() => cmds('set_filament').length === 1, 'sent after yes');
  eq([cmds('set_filament')[0].args.colour, cmds('set_filament')[0].args.one_colour], ['#3065CA', false], 'colour untouched: colours kept');
  await reply(cmds('set_filament')[0], {written: false, note: 'nothing to change'});
  await until(() => text(q('[data-head="0"] .hs-status')) === 'nothing to change', 'nothing written, said so: ' + text(q('[data-head="0"]')));
  const c = q('[data-head="0"] input[type=color]'); c.value = '#3065ca'; c.dispatchEvent(new Event('input', {bubbles: true})); await settle();
  await save();
  await yes();
  await until(() => cmds('set_filament').length === 2, 'picked colour save');
  eq(cmds('set_filament')[1].args.one_colour, true, 'a picked colour: one colour, as chosen');
  await reply(cmds('set_filament')[1], true);
  await until(() => text(q('[data-head="0"] .hs-status')) === 'T1 saved', 'written: saved');
`, { mode: 'setup', data: {...SETUP_FULL, heads: SETUP_FULL.heads.map(h => (h.index === 0 ? {...h, vendor: 'SUNLU', type: 'PLA', colour: '#3065CA', colours: ['#3065CA', '#27A869', '#8546BA']} : h))} });

test('setup: Heads settings ask before overwriting a tagged spool; a set fan speed of 60 % stays set', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await click(byTest('heads'));
  await until(() => last('cmd', 'spools'), 'spools asked');
  await reply(last('cmd', 'spools'), {spools: [{id: 7, vendor: 'Generic', name: 'Matte Black', material: 'PLA', colour: '#111111'}], bindings: {}});
  await click(q('[data-head="1"] button[type="submit"]'));     // T2 holds an official spool
  await until(dialogOpen, 'asks first');
  eq(cmds('set_filament'), [], 'nothing sent before the answer');
  await no();
  eq(cmds('set_filament'), [], 'nothing sent on Go back');
  await click(q('[data-head="1"] button[type="submit"]'));
  await until(dialogOpen, 'asks again');
  await yes();
  await until(() => cmds('set_filament').length, 'sent after yes');
  eq(cmds('set_filament')[0].args.force, true, 'force only after the confirmation');
  await click(q('[data-head="0"] button[type="submit"]'));     // not tagged: the pressure advance question, no force
  await until(dialogOpen, 'asks about the pressure advance reset (#313)');
  assert(dialogText().includes('pressure advance'), 'says the reset: ' + dialogText());
  eq(cmds('set_filament').length, 1, 'nothing sent before the answer');
  await yes();
  await until(() => cmds('set_filament').length === 2, 'second save');
  eq([cmds('set_filament')[1].args.force, cmds('set_filament')[1].args.reset_pa], [false, true], 'no force, the confirmed reset');
  await click(q('[data-head="2"] button[type="submit"]'));     // an RFID tag the head read: asks too
  await until(dialogOpen, 'asks for a read tag');
  await yes();
  await until(() => cmds('set_filament').length === 3, 'third save');
  eq(cmds('set_filament')[2].args.force, true, 'force after yes');
  await click(byTest('cover-more')); await until(() => byTest('exhaust-mode'));
  await click([...qa('[data-test="exhaust-mode"] button')].find(b => text(b) === 'Set'));
  assert(q('.su-slider'), 'slider shown');
  const range = q('.su-slider [role=slider]');
  assert(range && range.getAttribute('aria-valuenow') === '50', 'slider starts at 50 % (keyboard and screen readers)');
  range.focus(); await press('ArrowRight', true);
  await settle();
  assert(q('.su-slider') && text(q('.su-slider')).includes('60'), 'still Set at 60 %: ' + text(q('.su-slider') || document.body));
`, { mode: 'setup', data: { ...SETUP_FULL, tags: [false, false, true, false] } });

test('setup: Heads settings: a spool link that is cancelled shows the bound spool again (U1-014)', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await click(byTest('heads'));
  await until(() => last('cmd', 'spools'), 'spools asked');
  await reply(last('cmd', 'spools'), {spools: [{id: 7, vendor: 'Generic', name: 'Matte Black', material: 'PLA', colour: '#111111'}], bindings: {}});
  const sel = () => q('[data-head="0"] .hs-spool');
  const none = text(sel());
  await reveal(sel()); sel().click();
  await until(() => q('.oui-select-overlay') && !q('.oui-select-overlay[class*="enter-active"]'), 'spools listed');
  await mouse(qa('.oui-select-overlay [role=option]').find(o => text(o).includes('Matte Black')));
  await until(dialogOpen, 'asks first');
  await no();
  await until(() => text(sel()) === none, 'no spool again: ' + text(sel()));
  eq(cmds('bind_spool'), [], 'nothing linked');
`, { mode: 'setup', data: SETUP_FULL });

test('setup: Escape closes the More settings menu alone; with nothing open it cancels (U1-015)', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await click(byTest('menu'));
  await until(() => q('.oui-menu') && q('.oui-menu').contains(document.activeElement), 'menu open with focus');
  await press('Escape');
  await until(() => !q('.oui-menu'), 'menu closed');
  eq(__t.submits.length, 0, 'the print setup is not cancelled');
  await press('Escape');
  await until(() => __t.submits.length === 1, 'Escape with nothing open cancels');
  eq(__t.submits[0].cancelled, true, 'cancelled');
`, { mode: 'setup', data: SETUP_FULL });

test('setup: keep warm hides the exhaust fan and never sends it', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await click(byTest('cover-more')); await until(() => byTest('cover-pop'));
  assert(text(byTest('exhaust-blocked')).includes('stays off'), 'says why: ' + text(byTest('exhaust-blocked')));
  assert(byTest('inner-mode'), 'recirculation fan in keep warm');
  await click(byTest('send'));
  assert(!('exhaust_fan' in __t.submits[0].prefs) && __t.submits[0].prefs.inner_fan === 60, 'exhaust left out');
`, { mode: 'setup', data: { ...SETUP_FULL, purifier: 'keep-warm' } });

test('setup: remembers on request and in Portuguese at 380 px', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  eq(text(byTest('send')), 'Aplicar e continuar', 'pt-BR');
  assert(document.documentElement.scrollWidth <= innerWidth, 'no horizontal scroll: ' + document.documentElement.scrollWidth);
  await click(q('#su-remember'));
  await click(byTest('send'));
  eq(__t.submits.map(m => m.remember), [false], 'sends the remember choice');
`, { mode: 'setup', data: SETUP_FULL, lang: 'pt_BR', size: [380, 900] });

test('stock: without Spooler the tab stays, says why in one row and asks for no stock lease', `
  await connect();
  await until(() => last('cmd', 'stock'));
  await reply(last('cmd', 'stock'), {spooler: {...SP('absent'), text: "Spooler isn't running"}, stock: {state: 'unavailable', rows: [], key: ''}, same_spoolman: null, usage: 'u1control', bindings: {}});
  assert(q('[data-tab="stock"]') && !q('[data-tab="stock"] .oui-appbar-count'), 'the Stock tab stays, with no count');
  await tab('stock');
  assert(!stockRows().length && !q('.sc-table') && text(byTest('stock-card')).includes('Spooler isn’t running'), 'solo U1 Control: one row saying why, no list: ' + text(byTest('stock-card')));
  await sleep(2100);
  eq(last('lease').stock, false, 'no stock lease without Spooler');
`);

test('stock: without Spooler\'s list the tab lists U1 Control\'s own Spoolman and links from it', `
  await connect('stock', 4);
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  await reply(last('cmd', 'stock'), {spooler: SP('absent'), stock: {state: 'ok', code: 'own', text: '', rows: ROWS, key: 'spoolman:http://box:7912', origin: 'http://box:7912', source: 'spoolman'}, same_spoolman: null, usage: 'u1control', bindings: {}});
  eq(text(q('[data-tab="stock"] .oui-appbar-count')), '2', 'the Stock tab counts the spools');
  await tab('stock');
  eq(stockRows().length, 2, 'the spools are listed, not a wait for Spooler');
  assert(!byTest('stock-own') && !q('.sc-notes .oui-banner'), 'ST1: the list works, so no banner about Spooler');
  assert(text(byTest('stock-meta')).startsWith('2 spools'), 'the header counts the spools: ' + text(byTest('stock-meta')));
  assert(!text(byTest('stock-about')).includes('through the printer'), 'not read through the printer');
  await click(q('[data-stock="7"]'));
  await until(dialogOpen, 'link question');
  assert(dialogText().includes('pressure advance'), 'the pressure advance reset is said before the write (#313): ' + dialogText());
  await yes();
  eq(cmds('stock_assign').map(m => m.args.key), ['spoolman:http://box:7912'], 'links with the own list key');
  eq(last('cmd', 'stock_assign').args.reset_pa, true, 'the confirmed reset goes with the link');
`);

test('stock: incompatible Spooler is explained alongside the own list or its error', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  const fallback = (detail, stock) => STOCK({spooler: {...SP('incompatible'), detail}, stock, same_spoolman: null});
  const own = {...STOCK().stock, code: 'own', rows: [{...ROWS[0], id: 51}], key: 'spoolman:http://box:7912'};
  await reply(last('cmd', 'stock'), fallback('stock list version 2', own));
  await tab('stock');
  const note = () => byTest('stock-incompatible');
  assert(q('[data-stock="51"]:enabled') && text(byTest('stock-meta')).startsWith('1 spool'), 'own spool stays usable');
  assert(note()?.checkVisibility() && note().closest('[role=status][aria-live=polite]')
    && text(note()).includes('stock list version 2') && text(note()).includes('own Spoolman list'), 'explain the offer and the list source');
  assert(document.documentElement.scrollWidth <= innerWidth && note().scrollWidth <= note().clientWidth, 'note fits the dock');
  await click(btn('Refresh stock'));
  const error = {state: 'error', code: 'own_error', detail: 'read failed', rows: [], key: ''};
  await reply(last('cmd', 'stock'), fallback('presence version 2', error));
  assert(text(note()).includes('presence version 2') && !text(note()).includes('own Spoolman list'), 'explain the presence without claiming a list');
  assert(text(byTest('stock-card')).includes('read failed') && byTest('stock-retry') && byTest('stock-settings'), 'keep the own error and actions');
  await click(byTest('stock-retry'));
  await reply(last('cmd', 'stock'), fallback('stock list version None', {...error, code: 'no_spoolman', detail: ''}));
  assert(text(note()).includes('Spooler') && text(byTest('stock-card')).includes('has no Spoolman address')
    && !text(note()).includes('None'), 'missing version and missing address');
  await click(byTest('stock-retry'));
  await reply(last('cmd', 'stock'), fallback('presence version None', {state: 'unavailable', code: 'unavailable', rows: [], key: ''}));
  assert(!note() && text(byTest('stock-card')).includes('Spooler') && !text(byTest('stock-card')).includes('None'), 'one clean explanation without a fallback');
  await click(btn('Refresh stock'));
  await reply(last('cmd', 'stock'), STOCK());
  assert(!note() && stockRows().length === 2, 'no notice for compatible stock');
`, { size: [320, 720] });

test('stock: with no Spoolman anywhere the tab says what to set, with the way to Settings', `
  await connect();
  await until(() => last('cmd', 'stock'));
  await reply(last('cmd', 'stock'), {spooler: SP('absent'), stock: {state: 'error', code: 'no_spoolman', text: 'x', rows: [], key: '', source: 'spoolman'}, same_spoolman: null, usage: 'u1control', bindings: {}});
  await tab('stock');
  assert(text(byTest('stock-card')).includes('has no Spoolman address'), 'says no address is set: ' + text(byTest('stock-card')));
  assert(!text(byTest('stock-card')).includes('Waiting'), 'no wait');
  await click(byTest('stock-settings'));
  await until(() => q('[aria-labelledby="oui-tab-settings"]')?.checkVisibility());
`);

test('stock lists, filters and links with the list key and printer generation', `
  await connect('stock', 4);
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  await reply(last('cmd', 'stock'), STOCK());
  assert(!byTest('stock-card').checkVisibility() && !q('[aria-labelledby="oui-tab-dash"] [data-stock]'), 'the stock is not on the Dashboard');
  eq(text(q('[data-tab="stock"] .oui-appbar-count')), '2', 'the Stock tab counts the spools');
  await sleep(2100);
  eq(last('lease').stock, true, 'the Dashboard keeps the stock lease: its spool links follow Spooler');
  await tab('stock');
  const page = q('[aria-labelledby="oui-tab-stock"]');
  assert(byTest('stock-card').checkVisibility(), 'list shown while Spooler runs');
  eq(text(q('.oui-pagehead-title', page)), 'Spools', 'ST1: named for what it lists, not the plugin that shares it');
  assert(/^2 spools · updated /.test(text(byTest('stock-meta'))) && !text(q('.oui-pagehead', page)).includes('Spooler 0'), 'ST1: count and age, no plugin version: ' + text(byTest('stock-meta')));
  eq(stockRows().length, 2, 'both spools listed');
  assert(text(byTest('stock-about')).includes('recorded in Spoolman by U1 Control'), 'says who records filament use, behind the (i)');
  assert(!qa('p', page).some(e => text(e).includes('recorded in Spoolman')), 'no helper paragraph under the list');
  await type(q('input[type=search]', page), 'white');
  eq(stockRows().length, 1, 'search filters');
  await type(q('input[type=search]', page), '');
  await pick(q('[aria-label="Material"]').closest('.oui-select') || q('[aria-label="Material"]'), 'PLA');
  eq(stockRows().map(b => b.dataset.stock), ['7'], 'material filter');
  eq(byTest('stock-head').getAttribute('role'), 'radiogroup', 'the link target is a list of the four toolheads');
  eq(qa('[data-stock-target]').map(b => [text(b.querySelector('.oui-slot-badge')), b.getAttribute('aria-checked')]), [['T1', 'true'], ['T2', 'false'], ['T3', 'false'], ['T4', 'false']], 'T1 chosen at first');
  q('[data-stock-target="0"]').focus();
  await press('ArrowDown');
  eq(qa('[data-stock-target]').map(b => b.getAttribute('aria-checked')), ['false', 'true', 'false', 'false'], 'arrow keys move the choice');
  eq(document.activeElement.dataset.stockTarget, '1', 'and the keyboard with it');
  assert(text(q('label[for="stock-fit"]')).includes('T2'), 'the same-material filter names the chosen toolhead');
  const b7 = q('[data-stock="7"]');
  eq(text(b7), 'Link to T2', 'the button names the full target (U07)');
  assert(b7.getAttribute('aria-label').includes('T2'), 'accessible name names the toolhead');
  await click(b7);
  assert(dialogText().includes('T2') && dialogText().includes('Bench U1'), 'asks first, naming head and printer');
  await no();
  eq(cmds('stock_assign'), [], 'cancel sends nothing');
  await click(q('[data-stock="7"]'));
  await yes();
  eq(cmds('stock_assign').map(m => [m.args, m.gen]), [[{head: 1, spool_id: 7, key: 's1:3', force: false, reset_pa: true}, 4]], 'one link, keyed, with the confirmed pressure advance reset');
  await reply(last('cmd', 'stock_assign'), {bindings: {'1': 7}});
  await until(() => q('[data-linked="7"]'), 'the spool now in T2 says so instead of offering the same link');
  eq([text(q('[data-linked="7"]')), !!q('[data-stock="7"]')], ['Linked', false], 'Linked, no button');
  eq(text(q('.sc-table .oui-slot-badge')), 'T2', 'and its row carries the toolhead badge');
  await click(q('[data-stock-target="0"]'));
  eq(text(q('[data-stock="7"]')), 'Link to T1', 'another target: the link is offered again');
`);

for (const size of [[420, 800], [1280, 720], [1900, 1000]]) test(`stock: at ${size.join('x')} a long list is the tab's one scroller`, `
  await connect('stock', 4);
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  const rows = Array.from({length: 60}, (_, i) => ({...ROWS[0], id: 100 + i, name: 'Spool ' + i}));
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, rows}}));
  await tab('stock');
  await until(() => stockRows().length > 5, 'the list is drawn');
  await sleep(100); await settle();
  eq(nestedScrolls(), [], 'no scroll in a scroll');
  const list = q('.sv-list').getBoundingClientRect();
  assert(list.bottom <= innerHeight + 1 && document.documentElement.scrollHeight <= innerHeight + 1, 'the list ends in the window and the page does not scroll: ' + list.bottom + ' / ' + innerHeight);
`, { size });
test('stock: a tagged head needs FORCE confirmation', `
  await connect();
  await post({type: 'status', data: VIEW({rfid: [{uid: 'AA'}, null, null, null]})});
  await until(() => last('cmd', 'stock'));
  await reply(last('cmd', 'stock'), STOCK());
  await tab('stock');
  await click(q('[data-stock="11"]'));
  assert(dialogText().includes('RFID'), 'warns about the tag');
  await yes();
  eq(cmds('stock_assign')[0].args.force, true, 'FORCE only after that confirmation');
`);

test('stock: a late answer for the previous printer is dropped, older answers never replace newer', `
  await connect('stock', 1);
  await until(() => last('cmd', 'stock'));
  const before = last('cmd', 'stock');
  await post({type: 'selection_changed'});
  await reply(before, STOCK({bindings: {'0': 7}}));
  await tab('stock');
  assert(!stockRows().length && !q('.sc-table'), 'an answer asked before the printer changed is not shown');
  await connect('stock', 2);
  await until(() => cmds('stock').length >= 2);
  await reply(last('cmd', 'stock'), STOCK());
  assert(stockRows().length === 2 && !q('.sc-table .oui-slot-badge') && !q('[data-linked]'), 'only the new answer counts');
  await click(btn('Refresh stock'));
  const a = last('cmd', 'stock');
  await click(btn('Refresh stock'));
  await reply(last('cmd', 'stock'), STOCK());
  await reply(a, STOCK({stock: {...STOCK().stock, rows: ROWS.slice(0, 1)}}));
  eq(stockRows().length, 2, 'an older answer arriving late never replaces a newer one');
`);

test('stock: other Spoolman, stale and stopped states, each with its own severity', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  await reply(last('cmd', 'stock'), STOCK({same_spoolman: false}));
  await tab('stock');
  assert(stockRows().every(b => b.disabled), 'no link from another Spoolman');
  assert(q('.sc-notes .oui-banner[data-tone="danger"]') && text(q('.sc-notes .oui-banner[data-tone="danger"]')).includes('different Spoolman'), 'blocking reason as an error');
  assert(text(byTest('stock-why')).includes('Linking unavailable'), 'visible reason (U06)');
  await click(btn('Refresh stock'));
  eq(last('cmd', 'stock').args, {refresh: true}, 'Refresh asks Spooler for a new list');
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, state: 'stale', ts: Date.now() / 1000 - 600}}));
  const stale = byTest('stock-stale');
  assert(stale && stale.dataset.state === 'stale' && stale.closest('.oui-pagehead') && text(stale).includes('updated') && stockRows().length === 2, 'stale list stays; the page header says its age as a stale state');
  assert(text(byTest('stock-about')).includes('out of date'), 'what stale means is behind the (i)');
  assert(!q('[data-test="stock-card"] [data-tone="danger"], [data-test="stock-card"] [data-state="error"]'), 'stale is not shown as an error (U09)');
  await click(btn('Refresh stock'));
  await reply(last('cmd', 'stock'), STOCK({spooler: SP('stopped'), stock: {state: 'unavailable', rows: [], key: '', text: 'x'}}));
  assert(byTest('stock-card') && !stockRows().length && text(byTest('stock-card')).includes('unloaded'), 'stopped Spooler explained');
  await click(btn('Refresh stock'));
  await fail(last('cmd', 'stock'), 'the selected printer changed; nothing was sent to it');
  assert(q('[data-test="stock-card"] .oui-empty[data-state="error"]') && text(byTest('stock-card')).includes('printer changed'), 'errors are shown, not swallowed');
`);

test('stock: busy printer disables links with a visible reason; refresh keeps focus', `
  await connect();
  await post({type: 'status', data: VIEW({busy: true, state: 'printing'})});
  await until(() => last('cmd', 'stock'));
  await reply(last('cmd', 'stock'), STOCK());
  await tab('stock');
  assert(stockRows().every(b => b.disabled), 'busy printer: no link');
  assert(text(q('#heads-why')).includes('busy') && stockRows().every(b => b.getAttribute('aria-describedby') === 'heads-why'), 'reason visible once for the page, and the links point at it (U06/B-06)');
  await post({type: 'status', data: VIEW()});
  const b = q('[data-stock="11"]');
  assert(!b.disabled && !byTest('stock-why'), 'idle again: link allowed');
  b.focus();
  btn('Refresh stock').click();
  await reply(last('cmd', 'stock'), STOCK());
  eq(document.activeElement.dataset.stock, '11', 'keyboard focus survives a refresh');
`);

test('stock: Link to on hover and focus, the row links too; empty spools last and in red; Use first after the name', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  const gone = {...ROWS[0], id: 12, name: 'Used Up', remaining: 0, low: true, use_first: false};
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, rows: [gone, ...ROWS]}}));
  await tab('stock');
  eq(qa('.sc-row').map(r => r.dataset.row), ['7', '11', '12'], 'ST3: the empty spool sorts last');
  const g = q('[data-gone="12"]');
  eq(text(g), 'Empty', 'ST3: 0 g says empty');
  const probe = document.createElement('span'); probe.style.color = 'var(--oui-danger)'; g.parentElement.append(probe);
  eq(getComputedStyle(g).color, getComputedStyle(probe).color, 'ST3: in the danger colour'); probe.remove();
  assert(!g.closest('.u1-low'), 'not the low colour');
  const first = q('[data-test="use-first"]');
  eq(text(first), 'Use first', 'ST6: capitalised');
  assert(first.closest('.sc-id') && first.previousElementSibling && text(first.closest('p')).startsWith('White'), 'ST6: after the name');
  const b = q('[data-stock="11"]');
  await cdp({op: 'mouse', type: 'mouseMoved', x: 2, y: 2}); await sleep(300);   // the pointer may rest on a row from the last test
  if (!matchMedia('(hover: none)').matches) eq(getComputedStyle(b).opacity, '0', 'ST2: the link button waits for hover or focus');
  b.focus(); await settle();
  eq(getComputedStyle(b).opacity, '1', 'ST2: Tab reaches it and shows it');
  b.blur(); await settle();
  await click(q('[data-row="11"] .sc-id'));
  assert(dialogOpen() && dialogText().includes('Acme White') && !dialogText().includes('#11'), 'ST2: the row itself links, asking first, naming the spool: ' + dialogText());
  await yes();
  eq(cmds('stock_assign').map(m => m.args.spool_id), [11], 'linked from the row');
  await reply(last('cmd', 'stock_assign'), {bindings: {'0': 11}});
  await until(() => q('[data-linked="11"]'), 'Linked');
  eq(getComputedStyle(q('[data-linked="11"]')).opacity, '1', 'ST2: the Linked chip always shows');
  await click(q('[data-row="11"] .sc-id'));
  assert(!dialogOpen(), 'a linked row does nothing');
`);

test('stock: no spools and a failed read are centred states, with ways out and no Link-to panel', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, rows: []}}));
  await tab('stock');
  const card = byTest('stock-card');
  assert(q('.oui-empty', card) && text(q('.oui-empty .oui-strong', card)) === 'Spoolman has no spools in stock.', 'ST4: the empty state: ' + text(card));
  assert(!byTest('stock-head') && !q('.sc-table'), 'ST4: no Link-to panel and no table without rows');
  await click(btn('Refresh stock'));
  await fail(last('cmd', 'stock'), 'HTTP 502 from http://box:7912/api/v1/spool');
  const err = q('.oui-empty[data-state="error"]', byTest('stock-card'));
  assert(err, 'ST4: an error state');
  eq(text(q('.oui-strong', err)), 'Couldn’t read your spools.', 'ST4: a plain sentence as the title');
  assert(text(q('.oui-meta', err)).includes('HTTP 502'), 'the detail at most under it');
  const asked = cmds('stock').length;
  await click(byTest('stock-retry'));
  eq(cmds('stock').length, asked + 1, 'ST4: Try again reads again');
  await fail(last('cmd', 'stock'), 'boom');
  await click(byTest('stock-settings'));
  await until(() => q('[aria-labelledby="oui-tab-settings"]')?.checkVisibility(), 'ST4: Open Settings goes to Settings');
`);

test('stock at 900 px: the four Link to targets are one row', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  await reply(last('cmd', 'stock'), STOCK());
  await tab('stock');
  const tops = qa('[data-stock-target]').map(e => Math.round(e.getBoundingClientRect().top));
  eq(new Set(tops).size, 1, 'ST5: one row of four: ' + tops);
`, { size: [900, 900] });

test('stock: narrow dock shows spool, location, weight and action without scrolling sideways', `
  await connect();
  await post({type: 'status', data: VIEW({bindings: {'0': 7}})});
  await until(() => last('cmd', 'stock'));
  const rows = [{...ROWS[0], remaining: 640, use_first: true}, {...ROWS[1], name: 'Cobalt Blue', location: 'Dry box', use_first: false}];
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, rows}, bindings: {'0': 7}}));
  await tab('stock');
  const wrap = q('.sc-wrap'), box = wrap.getBoundingClientRect();
  assert(wrap.scrollWidth <= wrap.clientWidth + 1, 'stock width ' + wrap.scrollWidth + ' in ' + wrap.clientWidth);
  for (const r of rows) {
    const row = q('[data-row="' + r.id + '"]');
    assert(text(row).includes(r.name) && text(row).includes(r.location) && text(row).includes(r.remaining + ' g'), 'details for ' + r.name);
    for (const el of qa('.sc-id p, .sc-id .oui-strong, .sc-first, .sc-where [title], .sc-amount, [data-linked], [data-stock]', row)) {
      const rect = el.getBoundingClientRect();
      assert(rect.width && rect.left >= box.left - 1 && rect.right <= box.left + wrap.clientWidth + 1
        && el.scrollWidth <= el.clientWidth + 1, 'fits without clipping: ' + text(el));
    }
  }
  const link = q('[data-stock="11"]');
  assert(q('[data-linked="7"]') && getComputedStyle(link).opacity === '1', 'linked state and action visible at rest');
  q('#stock-fit').focus(); await press('Tab');
  assert(document.activeElement === link && !wrap.scrollLeft, 'Tab reaches Link in place');
  await press('Enter'); await until(dialogOpen, 'confirm the link');
  assert(dialogText().includes('Acme Cobalt Blue') && dialogText().includes('T1'), 'confirms the right spool and head');
  await no();
  eq(cmds('stock_assign'), [], 'cancel sends nothing');
  await until(() => document.activeElement === link, 'focus returns to Link');
  await post({type: 'status', data: VIEW({busy: true, state: 'printing', bindings: {'0': 7}})});
  assert(link.disabled && link.getAttribute('aria-describedby') === 'heads-why', 'a busy printer still blocks linking with a reason');
`, { size: [420, 800] });

test('stock: narrow virtual rows keep their stride through the last spool', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  const rows = Array.from({length: 320}, (_, k) => ({...ROWS[k % 2], id: 1000 + k, name: 'Matte Black '.repeat(8), location: 'Shelf A '.repeat(10)}));
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, rows}}));
  await tab('stock');
  const sc = q('.sc-wrap .oui-virtualscroller:not(.oui-virtualscroller-off)');
  await until(() => qa('.sc-row').length && sc.clientHeight, 'virtual rows');
  const stride = q('.oui-virtualscroller-spacer', sc).offsetHeight / rows.length;
  assert(qa('.sc-row').length < 60 && qa('.sc-row').every(r => r.getBoundingClientRect().height === stride), 'only the visible range, all at the declared height');
  assert(sc.scrollWidth <= sc.clientWidth + 1, 'no sideways scrolling in the virtual list');
  q('#stock-fit').focus(); await press('Tab');
  if (document.activeElement === sc) await press('Tab');
  await press('Tab');
  eq(document.activeElement.dataset.stock, '1001', 'Tab reaches the next spool');
  assert(q('[data-row="1001"]').getBoundingClientRect().top >= sc.getBoundingClientRect().top - 1, 'the name stays with the focused action');
  sc.scrollTop = sc.scrollHeight;
  await until(() => q('[data-row="1319"]'), 'last spool'); await settle();
  const row = q('[data-row="1319"]'), r = row.getBoundingClientRect(), box = sc.getBoundingClientRect();
  assert(r.top >= box.top - 1 && r.bottom <= Math.min(box.bottom, innerHeight) + 1, 'last spool fully in view');
  const link = q('[data-stock="1319"]');
  assert(link.scrollWidth <= link.clientWidth + 1 && link.getBoundingClientRect().right <= box.left + sc.clientWidth + 1, 'translated action fits');
  assert(link.getAttribute('aria-label').includes(rows.at(-1).name.trim()) && q('.sc-where [title]', row).title === rows.at(-1).location,
    'full name and location are available when shortened');
`, { size: [280, 400, 2], lang: 'ru_RU' });

test('stock with 2000 spools: only the rows in view are drawn; a short list stays a plain table', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  const N = 2000;
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, rows: Array.from({length: N}, (_, k) => ({...ROWS[k % 2], id: 1000 + k, name: 'Spool ' + k, remaining: 100 + k, use_first: false}))}}));
  const t0 = performance.now();
  await tab('stock');
  await until(() => qa('.sc-row').length, 'rows');
  const took = performance.now() - t0;
  assert(qa('.sc-row').length < 60, 'P3: only the rows in view: ' + qa('.sc-row').length);
  assert(took < 1500, 'opens at once: ' + Math.round(took) + ' ms');
  eq([...new Set(qa('.sc-row').map(r => Math.round(r.getBoundingClientRect().height)))], [56], 'every row is exactly the row size');
  const sc = q('.sc-wrap .oui-virtualscroller:not(.oui-virtualscroller-off)');
  for (let k = 0; k < 3; k++) { sc.scrollTop = sc.scrollHeight; sc.dispatchEvent(new Event('scroll')); await settle(); await settle(); }
  assert(qa('.sc-row').some(r => r.dataset.row === String(1000 + N - 1)), 'the last spool scrolls into view');
  const last1 = q('[data-row="' + (1000 + N - 1) + '"]').getBoundingClientRect(), box = sc.getBoundingClientRect();
  assert(last1.bottom <= box.bottom + 1, 'and is not cut off: ' + last1.bottom + ' > ' + box.bottom);
  await type(q('input[type=search]', q('[aria-labelledby="oui-tab-stock"]')), 'Spool 19'); await settle();
  assert(!q('.sc-wrap .oui-virtualscroller:not(.oui-virtualscroller-off)') && qa('.sc-row').length === 111, 'P3: a short result is a plain table again: ' + qa('.sc-row').length);
`);

test('stock: many spools scroll inside the table; the reel never sets the row height; plain note is not a box', `
  await connect();
  await post({type: 'status', data: VIEW({busy: true, state: 'printing'})});
  await until(() => last('cmd', 'stock'));
  const many = Array.from({length: 55}, (_, k) => ({...ROWS[k % 2], id: 100 + k, remaining: 20 * k, initial: 1000}));
  await reply(last('cmd', 'stock'), STOCK({same_spoolman: null, usage: 'printer', stock: {...STOCK().stock, rows: many}}));
  await tab('stock');
  eq(stockRows().length, 55, 'all spools listed');
  // OrcaSlicer's WebKit did not resolve the reel images' height: 100% in a table cell and used their 160 px source
  // height, which grew the reel to 40 x 160 and each row to ~177 px. Force that height: the box must not follow.
  // The reel is the foundation's photo spool (OuiSpool): a fixed px box with its pictures contained in it.
  await settle();
  const figs = qa('.sc-wrap .oui-spool').map(e => e.getBoundingClientRect());
  assert(figs.every(r => Math.round(r.width) === 40 && Math.round(r.height) === 40), 'reel is a fixed 40 px square: ' + JSON.stringify(figs.slice(0, 2)));
  const tall = qa('.sc-wrap tbody tr').map(r => r.getBoundingClientRect().height).filter(h => h > 80);
  eq(tall.length, 0, 'no row taller than its text needs');
  assert(qa('.sc-wrap .oui-spool img').every(e => Math.round(e.getBoundingClientRect().height) <= 40), 'reel pictures contained in their 40 px box');
  const wrap = q('.sc-wrap');
  assert(wrap.scrollHeight > wrap.clientHeight + 100 && getComputedStyle(wrap).overflowY === 'auto', 'long list scrolls inside the table');
  const list = q('.sv-list').getBoundingClientRect();
  assert(list.bottom <= innerHeight + 0.5 && wrap.getBoundingClientRect().bottom <= list.bottom + 0.5, 'the list stays inside the window and its rows scroll inside it');
  const rail = q('[data-test="stock-head"]').getBoundingClientRect();
  assert(rail.right <= q('.sv-list').getBoundingClientRect().left && rail.top < innerHeight, 'the link target stays beside the list');
  const note = byTest('stock-via');
  assert(note && text(note).includes('through the printer') && note.closest('.oui-hint') && !note.closest('.oui-banner'), 'the via-printer note is behind the (i), not a box');
  assert(q('#heads-why').classList.contains('oui-banner'), 'the busy reason keeps its box');
`);

// ------------------------------------------------------------------ new: review findings
test('U01/U12: destructive dialogs name both answers; E-stop apart from Cancel', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true, progress: 0.4})});
  await click(byTest('cancel'));
  assert(btn('Cancel print', dialogEl()) && btn('Keep printing', dialogEl()), 'cancel dialog: Cancel print / Keep printing');
  assert(!qa('button', dialogEl()).some(b => text(b) === 'OK' || text(b) === 'Cancel'), 'no OK / ambiguous Cancel');
  await no();
  eq(cmds('cancel'), [], 'Keep printing sends nothing');
  await click(byTest('estop'));
  assert(btn('Stop now', dialogEl()) && btn('Go back', dialogEl()), 'E-stop dialog labels');
  assert(!/Klipper|E-stop|[(]/.test(dialogText()), 'plain language, nothing in brackets (U10): ' + dialogText());
  await no();
  assert(byTest('estop').closest('.oui-appbar') && !byTest('cancel').closest('.oui-appbar'), 'E-stop in its own group, in the app bar, away from Cancel');
`);

test('status block: Pause only while printing, Resume only while paused, Cancel a red outline; the picture is the small box', `
  await connect();
  await post({type: 'status', data: VIEW()});
  eq([byTest('pause'), byTest('resume'), byTest('cancel')], [null, null, null], 'idle: no print controls');
  const box = () => { const r = q('[data-test="job-card"] .oui-job-thumb').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; };
  eq(box(), [72, 72], 'idle: the printer picture is the 72 px box');
  await post({type: 'status', data: VIEW({state: 'printing', busy: true, filename: 'a.gcode', progress: 0.2})});
  assert(byTest('pause') && !byTest('resume') && byTest('cancel'), 'printing: Pause and Cancel');
  eq(box(), [72, 72], 'printing: still the 72 px box');
  const fig = q('[data-test="job-card"] [data-test="printer-figure"]').getBoundingClientRect();
  assert(fig.height <= 72 && fig.width <= 72 && fig.height > 40, 'the photo is sized by the box, not the other way round: ' + fig.width + 'x' + fig.height);
  assert(byTest('job-card').getBoundingClientRect().height < 260, 'the status block stays compact: ' + byTest('job-card').getBoundingClientRect().height);
  const cancel = byTest('cancel');
  assert(cancel.classList.contains('oui-btn-danger') && cancel.classList.contains('oui-btn-outlined'), 'Cancel is a red outline: ' + cancel.className);
  assert(!byTest('estop').classList.contains('oui-btn-outlined'), 'the only solid red is Emergency stop');
  await post({type: 'status', data: VIEW({state: 'paused', busy: true, filename: 'a.gcode', progress: 0.2})});
  assert(!byTest('pause') && byTest('resume') && byTest('cancel'), 'paused: Resume and Cancel');
  await post({type: 'offline', error: 'timed out'});
  assert(byTest('resume').disabled && byTest('cancel').disabled, 'offline with a print known: shown, off');
  eq(byTest('cancel').getAttribute('aria-describedby'), 'heads-why', 'and pointing at the reason');
`);

test('a busy status dot stays still: no never-ending animation while printing', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true, filename: 'a.gcode', progress: 0.2})});
  const dots = qa('.oui-status[data-state="busy"] .oui-status-dot');
  assert(dots.length, 'a busy status dot is shown');
  for (const dot of dots) {
    eq(getComputedStyle(dot).animationName, 'none', 'the dot does not animate');
    eq(getComputedStyle(dot, '::after').animationName, 'none', 'nor anything drawn on it');
  }
  const running = document.getAnimations().filter(a => a.playState === 'running' && a.effect?.getTiming().iterations === Infinity);
  eq(running.map(a => a.animationName), [], 'no never-ending animation runs while printing');
`);
test('U02: Off while printing confirms; declining keeps heating', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  await click(q('[data-off="0"]'));
  assert(dialogOpen() && btn('Keep heating', dialogEl()) && dialogText().includes('fail'), 'confirms during a print');
  await no();
  eq(cmds('temperature'), [], 'declined: nothing sent');
  await type(q('#temp-0'), '0');
  await click(q('[data-set="0"]'));
  assert(dialogOpen() && dialogText().includes('fail'), 'typed 0 during a print is an Off and confirms too');
  await yes();
  eq(cmds('temperature').map(m => m.args), [{heater: '0', target: 0}], 'sent only after confirming');
`);

test('U03: no target disables every physical command with a visible reason', `
  await until(() => last('hello'));
  await fail(last('hello'), 'Select a Snapmaker U1 printer', {no_target: true});
  assert(text(byTest('target-banner')).includes('No U1 selected'), 'banner says no U1 is selected');
  // No printer: the Dashboard is the first-run state. There is nothing to pause, cancel or stop, so those controls are
  // not on the page at all (the connecting state below keeps them, disabled, with the reason).
  for (const t of ['pause', 'resume', 'cancel', 'estop']) eq(byTest(t), null, t + ' absent with no printer chosen');
  assert(q('#heads-why') === byTest('target-banner') && qa('#heads-why').length === 1, 'reason said once, where the controls would be');
  assert(btn('Open Settings'), 'next step offered');
  await tab('settings');
  eq(qa('#heads-why').length, 1, 'on another tab the reason is still said once (one #heads-why)');
  assert(document.body.textContent.includes('Connect to a U1 to see its firmware'), 'settings explains too');
`);

test('E-stop: in the app bar and usable on every tab; while connecting it is shown, off, with the reason', `
  await until(() => last('hello'));
  assert(byTest('estop') && byTest('estop').disabled, 'connecting: E-stop shown, off');
  eq([byTest('pause'), byTest('cancel')], [null, null], 'no print known: nothing to pause or cancel on the page');
  eq(byTest('estop').getAttribute('aria-describedby'), 'heads-why', 'connecting: E-stop points at the reason');
  assert(text(q('#heads-why')).includes('Connecting'), 'the reason says it is connecting: ' + text(q('#heads-why')));
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  for (const name of ['dash', 'stock', 'files', 'settings']) {
    await tab(name);
    const b = byTest('estop');
    assert(b && b.closest('.oui-appbar') && !b.disabled, name + ': E-stop present, enabled and in the app bar');
    const r = b.getBoundingClientRect();
    assert(r.width > 0 && r.height > 0 && document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)?.closest('[data-test="estop"]') === b, name + ': E-stop visible and on top');
  }
  await click(byTest('estop'));
  assert(btn('Stop now', dialogEl()), 'asks first, from the Settings tab too');
  await yes();
  eq(cmds('emergency_stop').length, 1, 'sent from the Settings tab');
`);

test('a toolhead being edited keeps its heater reading and Off', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: false, extruders: [0, 1, 2, 3].map(i => ({temp: i === 0 ? 210 : 20, target: i === 0 ? 215 : 0, active: i === 0}))})});
  await click(q('[data-edit="0"]'));
  assert(q('#hc-form-0'), 'edit form open');
  assert(q('[data-heater-row="0"]') && text(q('[data-heater-row="0"]')).includes('210'), 'reading still shown while editing');
  assert(q('[data-off="0"]') && !q('[data-off="0"]').disabled, 'Off still there and usable while editing');
  await click(q('[data-off="0"]'));
  assert(dialogOpen() && dialogText().includes('fail'), 'Off during a print still asks');
  await yes();
  eq(cmds('temperature').map(m => m.args), [{heater: '0', target: 0}], 'Off sent from the card being edited');
  assert(q('#hc-form-0'), 'the edit form stays open');
`);

const PRINTERS_CFG = `post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [],
    settings: {mode: 'automagic', host: '', api_key: '', printer_name: 'Bench U1', spoolman_url: '',
      printers: [{name: 'Left', host: '192.0.2.10', api_key: '••••'}, {name: 'Right', host: '192.0.2.20', api_key: ''}],
      printer_choices: [{name: 'Left', address: '192.0.2.10', active: true}, {name: 'Right', address: '192.0.2.20', active: false}]}})`;
test('settings: Printers page adds, edits, removes and picks the printer in use; keys stay masked', `
  await connect(); await ${PRINTERS_CFG};
  await tab('settings');
  const row = i => qa('[data-test="printers"] li')[i];
  eq(qa('[data-test="printers"] li').length, 2, 'two saved printers');
  assert(q('[data-test="printer-active"]', row(0)) && !q('[data-test="printer-active"]', row(1)), 'In use on the one in use');
  eq(text(q('[data-test="printer-active"]', row(0))), 'In use', 'worded In use');
  assert(!q('[data-test="printer-use"]', row(0)), 'no Use on the one in use');
  await click(q('[data-test="printer-use"]', row(1)));
  eq(last('active_printer').value, '192.0.2.20', 'Use switches the printer');
  await click(q('[data-test="printer-edit"]', row(0)));
  await until(() => byTest('printer-edit-form'), 'Edit opens the printer form in its row');
  eq(byTest('printer-edit-address').value, '192.0.2.10', 'its address can be edited, not only its name');
  eq(q('[data-test="printer-key"]', byTest('printer-edit-form')).value, '••••', 'its key opens masked');
  await type(byTest('printer-edit-address'), '192.0.2.20');
  await click(byTest('printer-edit-save'));
  await until(() => text(byTest('printer-edit-form')).includes('Another printer has this address'), 'a taken address is said under the field');
  await type(byTest('printer-edit-address'), 'not an address');
  await click(byTest('printer-edit-save'));
  await until(() => text(byTest('printer-edit-form')).includes('IP address or network name'), 'a bad address is said under the field');
  eq(sent().filter(m => m.type === 'printer_edit').length, 0, 'nothing sent while the form is wrong');
  await type(q('[data-test="printer-name"]', byTest('printer-edit-form')), 'Left side');
  await type(byTest('printer-edit-address'), '192.0.2.11');
  await click(byTest('printer-edit-save'));
  const ed = last('printer_edit');
  eq([ed.host, ed.name, ed.address, ed.api_key], ['192.0.2.10', 'Left side', '192.0.2.11', '••••'], 'name and address edited, the masked key kept');
  await fail(ed, 'Another saved printer already has that address');
  await until(() => toasts().includes('already has that address'), 'what the plugin refuses is said: ' + toasts());
  await click(q('[data-test="printer-edit"]', row(1)));
  await until(() => byTest('printer-edit-form'), 'Edit opens again');
  await type(q('[data-test="printer-key"]', byTest('printer-edit-form')), 'new-key');
  await click(byTest('printer-edit-save'));
  eq([last('printer_edit').host, last('printer_edit').address, last('printer_edit').api_key], ['192.0.2.20', '192.0.2.20', 'new-key'], 'a new key is sent with the edit');
  const before = sent().filter(m => m.type === 'printers').length;
  await click(q('[data-test="printer-remove"]', row(0)));
  await until(() => q('.oui-dialog [data-dlg="confirm"]'), 'remove asks first');
  assert(text(q('.oui-dialog')).includes('Remove Left?'), 'the question names it: ' + text(q('.oui-dialog')));
  eq(sent().filter(m => m.type === 'printers').length, before, 'nothing removed before the answer');
  await click(q('.oui-dialog [data-dlg="confirm"]'));
  eq(last('printers').value, [{name: 'Right', host: '192.0.2.20', api_key: ''}], 'removed');
  await until(() => !q('.oui-dialog'), 'the question closed (focus back on the list)'); await settle();
  await type(byTest('printer-add-name'), 'Third'); await type(byTest('printer-address'), '192.0.2.30');
  eq(q('[data-test="printer-key"]', byTest('printer-add')).type, 'password', 'the API key comes after the address, hidden');
  assert(text(byTest('printer-add')).includes('Printer address'), 'worded Printer address');
  await click(byTest('printer-add-btn'));
  eq(last('printers').value.at(-1), {name: 'Third', host: '192.0.2.30', api_key: ''}, 'added');
  await type(byTest('printer-address'), 'two words'); await click(byTest('printer-add-btn'));
  await until(() => text(byTest('printer-add')).includes('IP address or network name'), 'Add checks the address too');
`);
test('printers: an unreachable pick is named, list edits are said, the default printer is one line', `
  await until(() => last('hello'));
  await ${PRINTERS_CFG};
  await fail(last('hello'), 'the connection timed out. Check that the printer is on and on the same network');
  const panel = byTest('unreachable');
  assert(text(panel).includes('Left doesn’t answer') && !text(panel).includes('U1 doesn’t answer'), 'names the printer picked, not "U1": ' + text(panel));
  await tab('settings');
  assert(text(byTest('target-alert')).includes('Left doesn’t answer'), 'the banner names it too: ' + text(byTest('target-alert')));
  eq(text(byTest('conn-default')), 'Bench U1, at the selected U1 preset’s address', 'the default printer is one line');
  assert(!q('#c-host').checkVisibility(), 'its fields wait behind Change');
  await click(q('summary', byTest('conn-default-edit')));
  assert(q('#c-host').checkVisibility(), 'Change opens them');
  eq(text(q('label[for="c-name"]')), 'Printer name', 'no internal wording');
  await post({type: 'notice', text: 'Saved as Garage 2: another printer already uses the name Garage U1'});
  await until(() => toasts().includes('Saved as Garage 2'), 'a changed name is said: ' + toasts());
`);
test('header: the printer select switches the printer every tab shows; hidden with one', `
  await connect(); await ${PRINTERS_CFG};
  const sel = byTest('printer-select');
  assert(sel && text(sel).includes('Left'), 'shows the printer in use');
  await click(sel); await until(() => q('.oui-select-overlay'), 'options open');
  eq(qa('.oui-select-overlay [role="option"] .oui-truncate:first-child').map(o => o.textContent.trim()), ['Left', 'Right'], 'printers by name, each with its address under it');
  await click(qa('.oui-select-overlay [role="option"]')[1]);
  eq(last('active_printer').value, '192.0.2.20', 'switch asked for');
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic', printers: [], printer_choices: []}});
  assert(!byTest('printer-select'), 'no select without saved printers');
`);

test('job confirmation: another job cannot inherit Cancel on the Dashboard', `
  await connect();
  const current = changes => post({type: 'status', data: VIEW({state: 'printing', busy: true,
    filename: 'folder/a.gcode', job_id: 'first', total_duration: 130, print_duration: 120, progress: 0.4, ...changes})});
  for (const changes of [
    [{job_id: 'second'}], [{filename: 'folder/b.gcode'}], [{filename: 'other/a.gcode'}], [{total_duration: 3, print_duration: 2, progress: 0}],
    [{state: 'complete', busy: false}, {}], [{filename: 'b.gcode'}, {}], [{state: 'standby', busy: false}],
  ]) {
    await current({});
    await click(byTest('cancel'));
    await until(() => q('[data-dlg="yes"]'), 'confirmation');
    for (const change of changes) await current(change);
    if (dialogOpen() && q('[data-dlg="yes"]')) await yes();
    await until(() => !dialogOpen(), 'stale confirmation closed');
    eq(cmds('cancel').length, 0, 'stale request ' + JSON.stringify(changes));
  }
`);

test('job confirmation: a pause or normal progress does not invalidate the same print', `
  await connect();
  const job = {state: 'printing', busy: true, filename: 'folder/a.gcode', job_id: 'first', total_duration: 130, print_duration: 120, progress: 0.4};
  await post({type: 'status', data: VIEW(job)});
  await click(byTest('cancel'));
  await until(() => q('[data-dlg="yes"]'), 'confirmation');
  assert(dialogText().includes(job.filename), 'show the confirmed file');
  await post({type: 'status', data: VIEW({...job, state: 'paused', total_duration: 132, progress: 0.41})});
  await yes();
  eq(cmds('cancel').length, 1, 'one confirmed cancellation');
  eq(last('cmd', 'cancel').args.job, {filename: job.filename, job_id: job.job_id}, 'cancellation is bound to the print');
`);

test('job confirmation: another job cannot inherit Cancel on a fleet card', `
  await connect();
  await ${PRINTERS_CFG};
  await tab('fleet');
  await until(() => last('fleet'), 'first poll');
  const first = last('fleet');
  const card = {host: '192.0.2.10', name: 'Left', active: true, online: true, error: '', state: 'printing',
    filename: 'first.gcode', job_id: 'first', total_duration: 185, progress: 0.42, left: 4320, nozzle: null, bed: null, image: null};
  await reply(first, {printers: [card]});
  await until(() => byTest('fleet-cancel'), 'printing');
  await click(byTest('fleet-cancel'));
  await until(() => q('[data-dlg="yes"]'), 'confirmation');
  await until(() => last('fleet') !== first, 'next poll', 8000);
  await reply(last('fleet'), {printers: [{...card, filename: 'next.gcode'}]});
  if (dialogOpen() && q('[data-dlg="yes"]')) await yes();
  await until(() => !dialogOpen(), 'stale confirmation closed');
  eq(sent().filter(m => m.type === 'fleet_action').length, 0, 'no cancellation on the next job');
`);

test('printers tab: every printer with its state, file, temperatures and picture; Open switches; only with two', `
  await connect();
  assert(!q('[data-tab="fleet"]'), 'no Printers tab with one printer');
  await ${PRINTERS_CFG};
  await until(() => q('[data-tab="fleet"]'), 'the Printers tab with two');
  eq(sent().filter(m => m.type === 'fleet').length, 0, 'nothing asked before the tab is looked at');
  await tab('fleet');
  await until(() => last('fleet'), 'the tab asks for every printer');
  assert(last('fleet').camera === true, 'with their pictures');
  const PIC = 'data:image/gif;base64,R0lGODlhAQABAAAAACw=';
  await reply(last('fleet'), {printers: [
    {host: '192.0.2.10', name: 'Left', active: true, online: true, error: '', state: 'printing', filename: 'benchy.gcode', job_id: 'fleet-1', progress: 0.42,
     left: 4320, nozzle: {temp: 219.6, target: 220}, bed: {temp: 60, target: 60}, image: PIC},
    {host: '192.0.2.20', name: 'Right', active: false, online: false, error: 'timed out', state: 'offline', filename: '', progress: null,
     left: null, nozzle: null, bed: null, image: null}]});
  await until(() => qa('[data-test="fleet"] > li').length === 2, 'one card per printer');
  const [a, b] = qa('[data-test="fleet"] > li');
  eq(text(q('[data-test="fleet-state"]', a)), 'Printing', 'its state');
  assert(text(a).includes('benchy.gcode') && text(a).includes('42') && text(a).includes('220 / 220 °C') && text(a).includes('60 / 60 °C'), 'file, progress, temperatures: ' + text(a));
  assert(text(a).includes('left'), 'time left: ' + text(a));
  eq(q('img', a)?.alt, 'Camera picture of Left', 'the picture, named');
  assert(q('[data-test="fleet-active"]', a) && !q('[data-test="fleet-active"]', b), 'In use on the printer in use');
  eq(text(q('[data-test="fleet-state"]', b)), 'Offline', 'an offline printer says so');
  assert(text(b).includes('No camera picture') && !q('img', b), 'no picture said in its place');
  eq(q('[data-test="fleet-open"]', b).getAttribute('aria-label'), 'Open Right', 'Open names its printer');
  eq(qa('[data-test="fleet-summary"] li').map(text), ['1 Printing', '1 Offline'], 'a count per state over the grid');
  assert(!q('[data-test="fleet"][data-dense]'), 'full-size cards for two printers');
  assert(!q('[data-test="fleet-pause"]', b) && !q('[data-test="fleet-cancel"]', b), 'no print, no print actions');
  await click(q('[data-test="fleet-pause"]', a));
  eq([last('fleet_action').host, last('fleet_action').action], ['192.0.2.10', 'pause'], 'Pause on that printer, no question');
  await reply(last('fleet_action'), {host: '192.0.2.10', action: 'pause'});
  const before = sent().filter(m => m.type === 'fleet_action').length;
  await click(q('[data-test="fleet-cancel"]', a));
  await until(() => q('[data-dlg="yes"]'), 'Cancel asks first');
  assert(text(q('.oui-dialog')).includes('Left'), 'the question names the printer: ' + text(q('.oui-dialog')));
  eq(sent().filter(m => m.type === 'fleet_action').length, before, 'nothing sent before the answer');
  await click(q('[data-dlg="yes"]'));
  eq(last('fleet_action').action, 'cancel', 'cancelled after yes');
  eq(last('fleet_action').job, {filename: 'benchy.gcode', job_id: 'fleet-1'}, 'only the run shown');
  await until(() => !q('.oui-dialog'), 'question closed'); await settle();
  await click(q('[data-test="fleet-open"]', b));
  eq(last('active_printer').value, '192.0.2.20', 'Open makes it the printer in use');
  await until(() => q('[data-tab="dash"][aria-selected="true"]'), 'and shows its Dashboard');
  await tab('fleet');
  await until(() => sent().filter(m => m.type === 'fleet').length >= 2, 'asked again');
  eq(last('fleet').camera, false, 'pictures every other poll');
  await reply(last('fleet'), {printers: [
    {host: '192.0.2.10', name: 'Left', active: false, online: true, error: '', state: 'printing', filename: 'benchy.gcode', progress: 0.5,
     left: 60, nozzle: null, bed: null, image: null},
    {host: '192.0.2.20', name: 'Right', active: true, online: false, error: '', state: 'offline', filename: '', progress: null,
     left: null, nozzle: null, bed: null, image: null, permission: true}]});
  await until(() => byTest('fleet-allow'), 'a printer OrcaSlicer does not let us reach offers Allow');
  eq(q('img', qa('[data-test="fleet"] > li').find(li => text(li).includes('Left')))?.alt, 'Camera picture of Left', 'the last picture stays between pictures');
  const right = qa('[data-test="fleet"] > li').find(li => text(li).includes('Right'));
  eq(text(q('[data-test="fleet-state"]', right)), 'Permission needed', 'and says why');
  eq(byTest('fleet-allow').getAttribute('aria-label'), 'Let U1 Control reach Right', 'Allow names the printer');
  await click(byTest('fleet-allow'));
  eq(last('fleet_allow').host, '192.0.2.20', 'Allow asks for that printer');
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic', printers: [], printer_choices: []}});
  await until(() => !q('[data-tab="fleet"]'), 'the tab goes with the second printer');
`);
test('printers tab: a poll that fails after cards were shown marks them as not updating (U1-058)', `
  await connect();
  await ${PRINTERS_CFG};
  await until(() => q('[data-tab="fleet"]'), 'the Printers tab with two');
  await tab('fleet');
  await until(() => last('fleet'), 'first poll');
  const first = last('fleet');
  await reply(first, {printers: [
    {host: '192.0.2.10', name: 'Left', active: true, online: true, error: '', state: 'printing', filename: 'benchy.gcode', progress: 0.42,
     left: 4320, nozzle: null, bed: null, image: null},
    {host: '192.0.2.20', name: 'Right', active: false, online: true, error: '', state: 'standby', filename: '', progress: null,
     left: null, nozzle: null, bed: null, image: null}]});
  await until(() => qa('[data-test="fleet"] > li').length === 2, 'cards shown');
  assert(!byTest('fleet-stale'), 'no notice while polls answer');
  await until(() => last('fleet') !== first, 'second poll', 8000);
  await fail(last('fleet'), 'plugin busy');
  await until(() => byTest('fleet-stale'), 'the failed poll is said');
  assert(text(byTest('fleet-stale')).includes('not updating') && text(byTest('fleet-stale')).includes('plugin busy'), 'why and since when: ' + text(byTest('fleet-stale')));
  eq(qa('[data-test="fleet"] > li').length, 2, 'the cards stay');
`);
test('settings: Discard drops what was typed and shows the saved values', `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [],
    settings: {mode: 'automagic', host: 'u1.saved', api_key: '', printer_name: 'Bench U1', spoolman_url: ''}});
  await tab('settings');
  await type(q('#c-host'), 'typed.host');
  assert(document.body.textContent.includes('Unsaved changes') && !byTest('discard').disabled, 'unsaved change shown, Discard on');
  await click(byTest('discard'));
  eq(q('#c-host').value, 'u1.saved', 'saved value back');
  assert(!document.body.textContent.includes('Unsaved changes') && byTest('discard').disabled, 'nothing pending');
  eq(last('save_settings'), undefined, 'nothing saved');
`);

test('offline after a status: the reason is announced assertively; stock links off and point at it; connecting too', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  await reply(last('cmd', 'stock'), STOCK());
  await tab('stock');
  assert(stockRows().length === 2 && stockRows().every(b => !b.disabled), 'online and idle: links on');
  await post({type: 'offline', error: 'timed out'});
  assert(text(byTest('target-alert')).includes('doesn') && byTest('target-alert').getAttribute('aria-live') === 'assertive', 'offline: assertive reason: ' + text(byTest('target-alert')));
  eq(qa('#heads-why').length, 1, 'said once');
  for (const b of stockRows()) {
    assert(b.disabled, 'offline: link ' + b.dataset.stock + ' off');
    eq(b.getAttribute('aria-describedby'), 'heads-why', 'offline: link ' + b.dataset.stock + ' points at the reason');
  }
  await post({type: 'selection_changed'});
  await until(() => byTest('estop') && byTest('estop').disabled, 'connecting again');
  assert(text(q('#heads-why')).includes('Connecting'), 'connecting: the reason says so: ' + text(q('#heads-why')));
  if (!stockRows().length) { await until(() => last('cmd', 'stock')); await reply(last('cmd', 'stock'), STOCK()); }
  assert(stockRows().length, 'stock still listed while connecting');
  for (const b of stockRows()) {
    assert(b.disabled, 'connecting: link ' + b.dataset.stock + ' off');
    eq(b.getAttribute('aria-describedby'), 'heads-why', 'connecting: link ' + b.dataset.stock + ' points at the reason');
  }
`);

test('stale status: the banner is announced once; its ticking age is kept out of the live region', `
  await connect();
  await post({type: 'status', data: VIEW()});
  const real = Date.now;
  Date.now = () => real() + 20000;   // the page's clock moves on; no wall-clock wait
  try {
    await until(() => byTest('stale'), 'stale banner');
    const banner = byTest('stale');
    eq(banner.closest('[aria-live]').getAttribute('aria-live'), 'polite', 'stale is a polite notice');
    const age = q('.u1-stale-age', banner);
    eq(age && age.getAttribute('aria-hidden'), 'true', 'the age is hidden from assistive tech');
    assert(age && /ago|s\b|min/.test(text(age)), 'age shown, hidden from the announcement: ' + text(age));
    const spoken = () => { const c = banner.cloneNode(true); c.querySelectorAll('[aria-hidden="true"]').forEach(e => e.remove()); return text(c); };
    const first = spoken(), shownFirst = text(age);
    Date.now = () => real() + 47000;
    await until(() => text(age) !== shownFirst, 'age ticked');
    eq(spoken(), first, 'what is announced does not change when the age ticks');
    assert(first.includes('out of date'), 'says the values may be out of date: ' + first);
  } finally { Date.now = real; }
`);

test('U03: known target offline keeps E-stop on the urgent path; other commands off', `
  await until(() => last('hello'));
  await fail(last('hello'), 'the U1 did not answer in 5 s');
  // A printer that never answered: the Dashboard is one panel saying so, with the way out, not a page of empty cards.
  const panel = byTest('unreachable');
  assert(panel && text(panel).includes('U1 unreachable') && text(panel).includes('did not answer in 5 s'), 'unreachable, not "no target": ' + text(panel));
  eq(panel.getAttribute('role'), 'alert', 'unreachable is announced at once, as before 0.9.0');
  assert(q('#heads-why') === panel && qa('#heads-why').length === 1, 'the reason is said once, by the panel');
  eq([byTest('job-card'), byTest('temps-fans'), byTest('controls'), q('.oui-dash-grid')], [null, null, null, null], 'no dashboard of empty cards');
  assert(btn('Try again', panel) && btn('Open Settings', panel), 'both ways out');
  eq([byTest('pause'), byTest('cancel')], [null, null], 'no print known: nothing to pause or cancel');
  await tab('files');
  assert(text(byTest('target-alert')).includes('U1 unreachable') && byTest('target-alert').getAttribute('aria-live') === 'assertive', 'on another tab the banner says it, assertively');
  eq(q('#heads-why').closest('[aria-live]'), byTest('target-alert'), 'the reason is in the assertive region');
  eq(q('#heads-why').getAttribute('role'), 'none', 'the banner does not add a second live region');
  eq(qa('#heads-why').length, 1, 'still said once');
  await tab('dash');
  assert(byTest('sync').disabled && byTest('sync').getAttribute('aria-describedby') === 'heads-why', 'normal commands off, pointing at the reason');
  assert(!byTest('estop').disabled, 'E-stop available for the known target');
  await click(byTest('estop'));
  await yes();
  eq(cmds('emergency_stop').length, 1, 'E-stop sent without fresh telemetry');
  eq(cmds('emergency_stop')[0].gen, undefined, 'no stale generation attached');
`);

test('B-04/B-05: one command per action, visible waiting, unknown after timeout, no automatic retry; E-stop independent', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  byTest('pause').click(); byTest('pause').click(); await settle();
  eq(cmds('pause').length, 1, 'double click sends once');
  assert(byTest('pause').disabled, 'pause disabled while waiting');
  assert(text(q('.notices [role=status]')).includes('Pause: waiting for the printer'), 'waiting is announced');
  assert(!byTest('estop').disabled, 'E-stop never waits behind another command');
  await click(byTest('estop')); await yes();
  eq(cmds('emergency_stop').length, 1, 'E-stop sent while pause is pending');
  await fail(last('cmd', 'emergency_stop'), 'printer not reachable');
  assert(alerts().includes('Emergency stop failed') && alerts().includes('printer not reachable'), 'E-stop error shown: ' + alerts());
  await sleep(15500);
  assert(alerts().includes('no answer after 15 s'), 'unknown outcome reported: ' + alerts());
  assert(!alerts().includes('Pausing'), 'never shown as success');
  eq(cmds('pause').length, 1, 'no automatic retry');
  assert(!byTest('pause').disabled, 'user may decide again: ' + text(q('.st-controls')) + ' / ' + byTest('pause').outerHTML.slice(0, 200));
  assert(alerts().includes('Emergency stop failed'), 'error still shown after 15 s (B-05)');
  await reply(cmds('pause')[0], true);
  assert(!alerts().includes('no answer after'), 'late answer replaces the unknown notice');
  assert(document.body.textContent.includes('answered late'), 'late answer reported');
  const dismiss = qa('.oui-toast').find(m => text(m).includes('Emergency stop failed')).querySelector('.oui-toast-close');
  await click(dismiss);
  assert(!alerts().includes('Emergency stop failed'), 'dismissed by the user');
`, { slow: true });

test('a command waiting for the printer does not move the page: announced, no box in the flow, no flash', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  const layout = () => [byTest('job-card'), q('.u1-top'), q('.notices')].map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.top), Math.round(r.height)]; });
  const before = layout(), seen = [];
  const watch = new MutationObserver(() => { if (q('.notices .oui-banner')) seen.push('banner'); });
  watch.observe(q('.notices'), {childList: true, subtree: true});
  await click(byTest('pause')); await settle();
  eq(cmds('pause').length, 1, 'sent');
  assert(text(q('.notices [role=status]')).includes('Pause: waiting for the printer'), 'announced to assistive tech');
  assert(!q('.notices .oui-banner') && q('.notices [role=status]').classList.contains('oui-sr'), 'no banner box in the page flow');
  eq(layout(), before, 'layout unchanged while the command waits');
  await reply(cmds('pause')[0], true); await settle();
  eq(layout(), before, 'layout unchanged after the answer');
  watch.disconnect();
  eq(seen, [], 'a banner never flashed');
`);

test('B-01: focus and typed values survive 2 s status ticks; dialogs return focus after a tick', `
  await connect();
  await post({type: 'status', data: VIEW()});
  const load = q('[data-load="0"]');
  load.focus();
  for (let i = 0; i < 3; i++) await post({type: 'status', data: VIEW({extruders: [0, 1, 2, 3].map(k => ({temp: 20 + i, target: 0, active: k === 0}))})});
  assert(document.activeElement === load && load.isConnected, 'Load T1 keeps focus across ticks');
  await type(q('#temp-bed'), '55');
  await post({type: 'status', data: VIEW({bed: {temp: 30, target: 0}})});
  eq(q('#temp-bed').value, '55', 'typed target kept');
  assert(document.activeElement === q('#temp-bed'), 'field keeps focus');
  load.focus(); await press('Enter');
  await until(dialogOpen);
  await post({type: 'status', data: VIEW({bed: {temp: 31, target: 0}})});
  await press('Escape');
  await until(() => !dialogOpen());
  await until(() => document.activeElement && document.activeElement.dataset.load === '0', 'focus back on Load T1');
`);

test('U05: unconfirmed use listed with identity; marking checked is local and needs confirmation', `
  await connect();
  await until(() => last('cmd', 'usage'));
  const entry = {id: 'abc', at: null, spool: 7, spool_name: 'Prusament Matte Black', grams: 12.5, head: 1, file: 'gcodes/benchy.gcode', error: 'timeout', printer: 'u1:80', printer_name: 'Bench U1'};
  await reply(last('cmd', 'usage'), {pending: [], unconfirmed: [entry], acknowledged: [], acknowledged_total: 0, save_error: '', restore_notice: '2 unreadable unconfirmed entries were skipped'});
  const card = byTest('usage-card');
  assert(card, 'card shown');
  assert(text(card).includes('1 filament use') || text(card).includes('benchy.gcode'), 'the banner names the use before Review: ' + text(card));
  await click(byTest('usage-review'));   // the list and "I checked it in Spoolman" are behind Review
  const t = text(card);
  assert(!text(card).includes('#7'), 'the spool by its name, not its number: ' + text(card));
  for (const s of ['1 unconfirmed use', 'benchy.gcode', 'T2', '12.5', 'Prusament Matte Black', 'time unknown', 'Spoolman didn’t answer in time', 'never sends them again', 'unreadable'])
    assert(t.includes(s), 'shows ' + s + ': ' + t);
  const before = __t.sent.length;
  await click(btn('Mark the use on T2 of benchy.gcode as checked'));
  assert(dialogText().includes('nothing is sent to Spoolman'), 'says nothing is booked');
  await no();
  eq(cmds('usage_ack'), [], 'cancel changes nothing');
  await click(btn('Mark the use on T2 of benchy.gcode as checked'));
  await yes();
  eq(cmds('usage_ack').map(m => m.args), [{id: 'abc'}], 'only the local acknowledgement');
  assert(!__t.sent.slice(before).some(m => m.type === 'cmd' && !['usage_ack', 'usage', 'stock', 'spools'].includes(m.cmd)), 'no booking command');
  await reply(last('cmd', 'usage_ack'), {pending: [], unconfirmed: [], acknowledged: [{...entry, acknowledged_at: 1794300000}], acknowledged_total: 1, save_error: '', restore_notice: ''});
  assert(!byTest('usage-card').checkVisibility(), 'gone once checked');
`);

test('U05: a failed acknowledgement keeps the entry and says why', `
  await connect();
  await until(() => last('cmd', 'usage'));
  const entry = {id: 'abc', at: 1794300000, spool: null, grams: 3, head: 0, file: 'a.gcode', error: 'restart', printer: 'u1:80'};
  await reply(last('cmd', 'usage'), {pending: [], unconfirmed: [entry], acknowledged: [], acknowledged_total: 0, save_error: '', restore_notice: ''});
  await click(byTest('usage-review'));
  await click(btn('Mark the use on T1 of a.gcode as checked')); await yes();
  await fail(last('cmd', 'usage_ack'), "can't save the print ledger (disk full)");
  assert(alerts().includes('disk full') && byTest('usage-card') && text(byTest('usage-card')).includes('a.gcode'), 'entry kept, error shown');
  assert(text(byTest('usage-card')).includes('none linked'), 'unlinked spool said, not hidden');
`);

test('U05: a print that finished while OrcaSlicer was closed is recorded in Spoolman only after confirmation', `
  await connect();
  await until(() => last('cmd', 'usage'));
  const entry = {id: 'r1', at: 1794300000, spool: 7, spool_name: 'Prusament Matte Black', grams: 12.5, head: 1, file: 'gcodes/benchy.gcode', error: 'restart', printer: 'u1:80', can_book: true, same_spoolman: true, same_printer: true};
  await reply(last('cmd', 'usage'), {pending: [], unconfirmed: [entry], acknowledged: [], acknowledged_total: 0, save_error: '', restore_notice: ''});
  await click(byTest('usage-review'));
  const book = q('[data-book="r1"]');
  assert(book && text(book) === 'Record in Spoolman', 'Record in Spoolman offered: ' + text(byTest('usage-card')));
  assert(btn('Mark the use on T2 of benchy.gcode as checked'), 'Checked in Spoolman still offered beside it');
  await click(book);
  for (const s of ['12.5 g', 'Prusament Matte Black', 'T2', 'benchy.gcode', 'finished'])
    assert(dialogText().includes(s), 'the confirmation names ' + s + ': ' + dialogText());
  await no();
  eq(cmds('usage_book'), [], 'cancel sends nothing');
  await click(q('[data-book="r1"]'));
  await yes();
  eq(cmds('usage_book').map(m => m.args), [{id: 'r1'}], 'the entry, on its own spool');
  await reply(last('cmd', 'usage_book'), {pending: [], unconfirmed: [], acknowledged: [{...entry, acknowledged_at: 1794300100, booked_at: 1794300100}], acknowledged_total: 1, save_error: '', restore_notice: ''});
  assert(!byTest('usage-card').checkVisibility() || !text(byTest('usage-card')).includes('Record in Spoolman'), 'no longer listed');
  assert(text(document.body).includes('recorded in Spoolman'), 'the recent list says it was recorded: ' + text(document.body));
`);

test('U05: an entry without a spool asks which spool, the one on that toolhead first', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'spools'), 'spools asked');
  await reply(last('cmd', 'spools'), {spools: [{id: 3, vendor: 'Generic', name: 'Galaxy Blue', material: 'PETG'}, {id: 9, vendor: 'Generic', name: 'Matte Black', material: 'PLA'}], bindings: {'0': 9}, via: 'direct'});
  await until(() => last('cmd', 'usage'));
  const entry = {id: 'u1', at: 1794300000, spool: null, grams: 3, head: 0, file: 'a.gcode', error: 'unseen', printer: 'u1:80', can_book: true, same_spoolman: true, same_printer: true};
  await reply(last('cmd', 'usage'), {pending: [], unconfirmed: [entry], acknowledged: [], acknowledged_total: 0, save_error: '', restore_notice: ''});
  await click(byTest('usage-review'));
  await click(q('[data-book="u1"]'));
  await until(dialogOpen, 'spool chooser');
  const choices = qa('.dlg-choice', dialogEl()).map(text);
  eq(choices, ['Generic Matte Black (on T1 now)', 'Generic Galaxy Blue'], 'the spool on T1 first, labelled');
  await no();
  eq(cmds('usage_book'), [], 'cancel at the chooser sends nothing');
  await click(q('[data-book="u1"]'));
  await until(dialogOpen, 'spool chooser');
  await click(qa('.dlg-choice', dialogEl()).find(b => text(b) === 'Generic Galaxy Blue'));
  await until(() => dialogOpen() && q('[data-dlg="yes"]', dialogEl()), 'confirmation');
  assert(dialogText().includes('Generic Galaxy Blue') && dialogText().includes('3.0 g'), 'confirmation names the chosen spool: ' + dialogText());
  await yes();
  eq(cmds('usage_book').map(m => m.args), [{id: 'u1', spool_id: 3}], 'the chosen spool sent');
`);

test('U05: an entry whose Spoolman call was tried is never offered for recording', `
  await connect();
  await until(() => last('cmd', 'usage'));
  const entry = {id: 't1', at: 1794300000, spool: 7, grams: 2, head: 0, file: 'a.gcode', error: 'timeout', printer: 'u1:80', can_book: false, same_spoolman: true, same_printer: true};
  await reply(last('cmd', 'usage'), {pending: [], unconfirmed: [entry], acknowledged: [], acknowledged_total: 0, save_error: '', restore_notice: ''});
  await click(byTest('usage-review'));
  assert(!q('[data-book]') && !qa('button', byTest('usage-card')).some(b => text(b) === 'Record in Spoolman'), 'no Record in Spoolman');
  assert(btn('Mark the use on T1 of a.gcode as checked'), 'only Checked in Spoolman');
`);

test('U05: a failed recording reloads the list, so the entry shows why and is no longer recordable', `
  await connect();
  await until(() => last('cmd', 'usage'));
  const entry = {id: 'r2', at: 1794300000, spool: 7, spool_name: 'Black', grams: 2, head: 0, file: 'a.gcode', error: 'restart', printer: 'u1:80', can_book: true, same_spoolman: true, same_printer: true};
  await reply(last('cmd', 'usage'), {pending: [], unconfirmed: [entry], acknowledged: [], acknowledged_total: 0, save_error: '', restore_notice: ''});
  await click(byTest('usage-review'));
  const asked = cmds('usage').length;
  await click(q('[data-book="r2"]')); await yes();
  await fail(last('cmd', 'usage_book'), 'Spoolman may not have recorded 2 g on Black (T1): Spoolman didn’t answer in time.');
  await until(() => cmds('usage').length > asked, 'usage asked again');
  await reply(last('cmd', 'usage'), {pending: [], unconfirmed: [{...entry, error: 'timeout', can_book: false}], acknowledged: [], acknowledged_total: 0, save_error: '', restore_notice: ''});
  assert(!q('[data-book]'), 'Record in Spoolman gone');
  assert(text(byTest('usage-card')).includes('Spoolman didn’t answer in time'), 'says why: ' + text(byTest('usage-card')));
`);

test('X02: official firmware is named, never "stock"', `
  await connect('stock');
  eq(text(byTest('firmware')), 'Official firmware 1', 'firmware pill');
  assert(byTest('firmware').closest('.oui-pagehead') && !text(q('.oui-pagehead')).toLowerCase().includes('stock'), 'the page header never calls the firmware "stock"');
  assert(!text(q('.oui-appbar-status')).includes('firmware') && !text(q('.oui-appbar-status')).includes('u1:80'), 'the app bar holds the state only');
`);

test('dashboard header: the Portuguese ready state remains legible near the tab breakpoint', `
  await ${PRINTERS_CFG};
  await connect();
  await post({type: 'status', data: VIEW()});
  await document.fonts.ready; await settle();
  const label = q('.oui-status-label', byTest('conn-state'));
  eq(text(label), 'Pronta', 'Portuguese state');
  const rect = label.getBoundingClientRect(), clip = q('.oui-appbar-status').getBoundingClientRect();
  assert(rect.width > 0 && label.scrollWidth <= label.clientWidth + 1 &&
    rect.left >= clip.left - 1 && rect.right <= clip.right + 1, 'whole status word is visible');
`, { lang: 'pt_BR', size: [1080, 800] });

test('dashboard header: project sync wraps without horizontal scrolling in Russian', `
  await ${PRINTERS_CFG};
  await connect();
  await post({type: 'status', data: VIEW()});
  await document.fonts.ready; await settle();
  const sync = byTest('sync'), rect = sync.getBoundingClientRect();
  const head = sync.closest('.u1-head');
  assert(text(sync).includes('Применить к филаментам проекта'), 'Russian sync action');
  assert(rect.width > 0 && rect.left >= 0 && rect.right <= innerWidth &&
    document.documentElement.scrollWidth <= innerWidth && head.scrollWidth <= head.clientWidth + 1 && sync.scrollWidth <= sync.clientWidth + 1, 'sync fits the dock');
`, { lang: 'ru_RU', size: [320, 700] });

test('X04: host language pt_BR gives Portuguese, including safety dialogs', `
  await until(() => last('hello'));
  eq(document.documentElement.lang, 'pt-BR', 'lang attribute');
  assert(text(q('[data-tab="dash"]')).includes('Painel') && text(q('[data-tab="settings"]')).includes('Ajustes'), 'nav in pt-BR');
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  assert(text(byTest('state')).startsWith('Imprimindo'), 'state translated');
  await click(byTest('cancel'));
  assert(btn('Cancelar impressão', dialogEl()) && btn('Continuar imprimindo', dialogEl()), 'cancel dialog in pt-BR');
  await no();
  await click(byTest('estop'));
  assert(btn('Parar agora', dialogEl()) && btn('Voltar', dialogEl()), 'E-stop dialog in pt-BR');
  await no();
  await fail(last('cmd', 'spools') || {id: -1}, 'x');
  await click(byTest('pause'));
  await fail(last('cmd', 'pause'), 'timeout');
  assert(alerts().includes('Pausar falhou: timeout'), 'errors in pt-BR: ' + alerts());
`, { lang: 'pt_BR' });

test('X04: an explicit language choice wins over the host and is kept', `
  await connect();
  await tab('settings');
  await pick(byTest('lang'), 'English');
  assert(text(q('[data-tab="settings"]')).includes('Settings'), 'switched to English');
  eq(last('ui_language').value, 'en', 'kept in the plugin settings');
  await pick(byTest('lang'), 'Automático (Português (Brasil))'.replace('Automático', 'Automatic').replace('Português (Brasil)', 'Português (Brasil)'));
  eq(last('ui_language').value, 'auto', 'automatic again');
  assert(text(q('[data-tab="settings"]')).includes('Ajustes'), 'back to the host language');
`, { lang: 'pt_BR' });

test('appearance: light or dark can be forced in Settings and is kept', `
  await connect();
  await tab('settings');
  await pick(byTest('theme'), 'Dark');
  await until(() => document.documentElement.dataset.orcaUiTheme === 'dark', 'dark theme applied');
  eq(last('ui_theme').value, 'dark', 'kept in the plugin settings');
  await pick(byTest('theme'), 'Light');
  await until(() => document.documentElement.dataset.orcaUiTheme === 'light', 'light theme applied');
  eq(last('ui_theme').value, 'light', 'light kept');
  await pick(byTest('theme'), 'Automatic');
  eq(last('ui_theme').value, 'auto', 'automatic again');
`);

test('clock: a 24-hour or 12-hour clock can be picked in Settings and is kept', `
  await connect();
  await tab('settings');
  await pick(byTest('clock'), '24-hour (14:30)');
  eq(last('ui_clock').value, '24', 'kept in the plugin settings');
  await pick(byTest('clock'), '12-hour (2:30 PM)');
  eq(last('ui_clock').value, '12', '12-hour kept');
  await pick(byTest('clock'), 'Automatic');
  eq(last('ui_clock').value, 'auto', 'automatic again');
`);

test('i18n: host language de_DE gives de, including safety dialogs and errors', `
  await until(() => last('hello'));
  eq(document.documentElement.lang, 'de', 'lang attribute');
  assert(text(q('[data-tab="dash"]')).includes('Übersicht') && text(q('[data-tab="settings"]')).includes('Einstellungen'), 'nav in de');
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  assert(text(byTest('state')).startsWith('Druckt'), 'state translated: ' + text(byTest('state')));
  await click(byTest('cancel'));
  assert(btn('Druck abbrechen', dialogEl()) && btn('Weiterdrucken', dialogEl()), 'cancel dialog in de');
  await no();
  await click(byTest('estop'));
  assert(btn('Jetzt stoppen', dialogEl()) && btn('Zurück', dialogEl()), 'E-stop dialog in de');
  await no();
  await fail(last('cmd', 'spools') || {id: -1}, 'x');
  await click(byTest('pause'));
  await fail(last('cmd', 'pause'), 'timeout');
  assert(alerts().includes('Pause fehlgeschlagen') && alerts().includes('timeout'), 'errors in de, printer text as given: ' + alerts());
`, { lang: 'de_DE' });

test('i18n: host language es_ES gives es, including safety dialogs and errors', `
  await until(() => last('hello'));
  eq(document.documentElement.lang, 'es', 'lang attribute');
  assert(text(q('[data-tab="dash"]')).includes('Panel') && text(q('[data-tab="settings"]')).includes('Ajustes'), 'nav in es');
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  assert(text(byTest('state')).startsWith('Imprimiendo'), 'state translated: ' + text(byTest('state')));
  await click(byTest('cancel'));
  assert(btn('Cancelar impresión', dialogEl()) && btn('Seguir imprimiendo', dialogEl()), 'cancel dialog in es');
  await no();
  await click(byTest('estop'));
  assert(btn('Detener ahora', dialogEl()) && btn('Volver', dialogEl()), 'E-stop dialog in es');
  await no();
  await fail(last('cmd', 'spools') || {id: -1}, 'x');
  await click(byTest('pause'));
  await fail(last('cmd', 'pause'), 'timeout');
  assert(alerts().includes('Pausar falló') && alerts().includes('timeout'), 'errors in es, printer text as given: ' + alerts());
`, { lang: 'es_ES' });

test('i18n: host language zh_CN gives zh-CN, including safety dialogs and errors', `
  await until(() => last('hello'));
  eq(document.documentElement.lang, 'zh-CN', 'lang attribute');
  assert(text(q('[data-tab="dash"]')).includes('仪表盘') && text(q('[data-tab="settings"]')).includes('设置'), 'nav in zh-CN');
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  assert(text(byTest('state')).startsWith('打印中'), 'state translated: ' + text(byTest('state')));
  await click(byTest('cancel'));
  assert(btn('取消打印', dialogEl()) && btn('不取消', dialogEl()), 'cancel dialog in zh-CN');
  await no();
  await click(byTest('estop'));
  assert(btn('立即停止', dialogEl()) && btn('返回', dialogEl()), 'E-stop dialog in zh-CN');
  await no();
  await fail(last('cmd', 'spools') || {id: -1}, 'x');
  await click(byTest('pause'));
  await fail(last('cmd', 'pause'), 'timeout');
  assert(alerts().includes('暂停失败') && alerts().includes('timeout'), 'errors in zh-CN, printer text as given: ' + alerts());
`, { lang: 'zh_CN' });

test('i18n: host language pl_PL gives pl, including safety dialogs and errors', `
  await until(() => last('hello'));
  eq(document.documentElement.lang, 'pl', 'lang attribute');
  assert(text(q('[data-tab="dash"]')).includes('Pulpit') && text(q('[data-tab="settings"]')).includes('Ustawienia'), 'nav in pl');
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  assert(text(byTest('state')).startsWith('Drukowanie'), 'state translated: ' + text(byTest('state')));
  await click(byTest('cancel'));
  assert(btn('Anuluj druk', dialogEl()) && btn('Drukuj dalej', dialogEl()), 'cancel dialog in pl');
  await no();
  await click(byTest('estop'));
  assert(btn('Zatrzymaj teraz', dialogEl()) && btn('Wróć', dialogEl()), 'E-stop dialog in pl');
  await no();
  await fail(last('cmd', 'spools') || {id: -1}, 'x');
  await click(byTest('pause'));
  await fail(last('cmd', 'pause'), 'timeout');
  assert(alerts().includes('Wstrzymaj – błąd') && alerts().includes('timeout'), 'errors in pl, printer text as given: ' + alerts());
`, { lang: 'pl_PL' });

test('i18n: host language cs_CZ gives cs, including safety dialogs and errors', `
  await until(() => last('hello'));
  eq(document.documentElement.lang, 'cs', 'lang attribute');
  assert(text(q('[data-tab="dash"]')).includes('Přehled') && text(q('[data-tab="settings"]')).includes('Nastavení'), 'nav in cs');
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  assert(text(byTest('state')).startsWith('Tiskne'), 'state translated: ' + text(byTest('state')));
  await click(byTest('cancel'));
  assert(btn('Zrušit tisk', dialogEl()) && btn('Pokračovat v tisku', dialogEl()), 'cancel dialog in cs');
  await no();
  await click(byTest('estop'));
  assert(btn('Zastavit hned', dialogEl()) && btn('Zpět', dialogEl()), 'E-stop dialog in cs');
  await no();
  await fail(last('cmd', 'spools') || {id: -1}, 'x');
  await click(byTest('pause'));
  await fail(last('cmd', 'pause'), 'timeout');
  assert(alerts().includes('Pozastavit selhalo') && alerts().includes('timeout'), 'errors in cs, printer text as given: ' + alerts());
`, { lang: 'cs_CZ' });

test('i18n: host language ru_RU gives ru, including safety dialogs and errors', `
  await until(() => last('hello'));
  eq(document.documentElement.lang, 'ru', 'lang attribute');
  assert(text(q('[data-tab="dash"]')).includes('Панель') && text(q('[data-tab="settings"]')).includes('Настройки'), 'nav in ru');
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  assert(text(byTest('state')).startsWith('Печать'), 'state translated: ' + text(byTest('state')));
  await click(byTest('cancel'));
  assert(btn('Отменить печать', dialogEl()) && btn('Продолжить печать', dialogEl()), 'cancel dialog in ru');
  await no();
  await click(byTest('estop'));
  assert(btn('Остановить сейчас', dialogEl()) && btn('Назад', dialogEl()), 'E-stop dialog in ru');
  await no();
  await fail(last('cmd', 'spools') || {id: -1}, 'x');
  await click(byTest('pause'));
  await fail(last('cmd', 'pause'), 'timeout');
  assert(alerts().includes('Пауза: ошибка') && alerts().includes('timeout'), 'errors in ru, printer text as given: ' + alerts());
`, { lang: 'ru_RU' });

test('i18n: host language fr_FR gives fr, including safety dialogs, errors and French spacing', `
  await until(() => last('hello'));
  eq(document.documentElement.lang, 'fr', 'lang attribute');
  assert(text(q('[data-tab="dash"]')).includes('Tableau de bord') && text(q('[data-tab="settings"]')).includes('Paramètres'), 'nav in fr');
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  assert(text(byTest('state')).startsWith('Impression'), 'state translated: ' + text(byTest('state')));
  await click(byTest('cancel'));
  assert(btn('Annuler l’impression', dialogEl()) && btn('Continuer l’impression', dialogEl()), 'cancel dialog in fr');
  await no();
  await click(byTest('estop'));
  assert(btn('Arrêter maintenant', dialogEl()) && btn('Retour', dialogEl()), 'E-stop dialog in fr');
  await no();
  await fail(last('cmd', 'spools') || {id: -1}, 'x');
  await click(byTest('pause'));
  await fail(last('cmd', 'pause'), 'timeout');
  // text() folds whitespace, U+00A0 included, so the no-break spaces are checked on the toast's raw text.
  assert(alerts().includes('Échec de l’action « Mettre en pause » : timeout'), 'errors in fr, printer text as given: ' + alerts());
  assert(qa('.oui-toast strong').some(e => e.textContent.includes('Échec de l’action «\u00a0Mettre en pause\u00a0»\u00a0:')), 'no-break spaces in the French error');
  assert(!/[\u202f\u0178]/.test(document.body.textContent), 'no narrow no-break space or Ÿ, which the font lacks');
`, { lang: 'fr_FR' });

test('i18n: French Canadian OrcaSlicer reads French', `
  await until(() => last('hello'));
  eq(document.documentElement.lang, 'fr', 'fr_CA -> fr');
  assert(text(q('[data-tab="settings"]')).includes('Paramètres'), 'nav in French');
`, { lang: 'fr_CA' });

test('i18n: Traditional Chinese OrcaSlicer reads Simplified Chinese', `
  await until(() => last('hello'));
  eq(document.documentElement.lang, 'zh-CN', 'zh_TW -> zh-CN');
  assert(text(q('[data-tab="settings"]')).includes('设置'), 'nav in Chinese');
`, { lang: 'zh_TW' });

test('i18n: unknown host language falls back to English', `
  await until(() => last('hello'));
  eq(document.documentElement.lang, 'en', 'nl_NL -> en');
  assert(text(q('[data-tab="settings"]')).includes('Settings'), 'nav in English');
`, { lang: 'nl_NL' });

test('i18n: Deutsch, Español, 简体中文, Polski, Čeština, Français and Русский can be chosen by hand and are kept', `
  await connect();
  await tab('settings');
  await pick(byTest('lang'), 'Deutsch');
  assert(text(q('[data-tab="settings"]')).includes('Einstellungen'), 'switched to German');
  eq(last('ui_language').value, 'de', 'kept in the plugin settings');
  await pick(byTest('lang'), 'Español');
  assert(text(q('[data-tab="settings"]')).includes('Ajustes'), 'switched to Spanish');
  eq(last('ui_language').value, 'es', 'Spanish kept');
  await pick(byTest('lang'), '简体中文');
  assert(text(q('[data-tab="settings"]')).includes('设置'), 'switched to Chinese');
  eq(last('ui_language').value, 'zh-CN', 'Chinese kept');
  await pick(byTest('lang'), 'Polski');
  assert(text(q('[data-tab="settings"]')).includes('Ustawienia'), 'switched to Polish');
  eq(last('ui_language').value, 'pl', 'Polish kept');
  await pick(byTest('lang'), 'Čeština');
  assert(text(q('[data-tab="settings"]')).includes('Nastavení'), 'switched to Czech');
  eq(last('ui_language').value, 'cs', 'Czech kept');
  await pick(byTest('lang'), 'Français');
  assert(text(q('[data-tab="settings"]')).includes('Paramètres'), 'switched to French');
  eq(last('ui_language').value, 'fr', 'French kept');
  await pick(byTest('lang'), 'Русский');
  assert(text(q('[data-tab="settings"]')).includes('Настройки'), 'switched to Russian');
  eq(last('ui_language').value, 'ru', 'Russian kept');
  await pick(byTest('lang'), 'Автоматически (English)');
  eq(last('ui_language').value, 'auto', 'automatic from Russian');
  await pick(byTest('lang'), 'Polski');
  await pick(byTest('lang'), 'Automatycznie (English)');
  eq(last('ui_language').value, 'auto', 'automatic from Polish');
  await pick(byTest('lang'), '简体中文');
  await pick(byTest('lang'), '自动（English）');
  eq(last('ui_language').value, 'auto', 'automatic again');
  assert(text(q('[data-tab="settings"]')).includes('Settings'), 'back to the host language');
`);

test('i18n: a saved German choice wins over a Chinese host at load', `
  await until(() => last('hello'));
  assert(text(q('[data-tab="settings"]')).includes('Einstellungen'), 'German kept although the host is zh_CN');
`, { lang: 'zh_CN', pref: 'de' });

test('X04: the saved explicit choice wins over the host language at load', `
  await until(() => last('hello'));
  assert(text(q('[data-tab="settings"]')).includes('Settings'), 'English kept although the host is pt_BR');
`, { lang: 'pt_BR', pref: 'en' });

test('B-11: theme follows the host colour while the page runs', `
  const root = document.documentElement;
  root.style.setProperty('--orca-bg', '#f4f4f4');
  await until(() => !root.classList.contains('orca-dark'), 'light', 4000);
  root.style.setProperty('--orca-bg', '#151515');
  await until(() => root.classList.contains('orca-dark'), 'dark after the host changed', 4000);
  eq(getComputedStyle(document.body).backgroundColor, 'rgb(36, 36, 40)', "dark palette background (OrcaSlicer's neutral, foundation 5.0)");
`);

// ------------------------------------------------------------------ 2026-11 audit: firmware, files, camera
test('a late Extended answer in the status turns the Firmware card on', `
  await connect('stock');
  await until(() => last('cmd', 'spools'));
  await reply(last('cmd', 'spools'), {spools: [], bindings: {}, via: 'direct'});
  await tab('settings');
  assert(text(q('#fw-h').closest('section')).includes('Official Snapmaker firmware'), 'stock first: ' + text(q('#fw-h').closest('section')));
  await post({type: 'status', data: VIEW({firmware: {kind: 'stock', version: '1'}})});
  eq(cmds('ext_settings').length, 0, 'stock: no firmware settings asked');
  await post({type: 'status', data: VIEW({firmware: {kind: 'extended', version: '1.2.0'}})});
  await until(() => last('cmd', 'ext_settings'), 'asked once the printer turned out Extended');
  assert(text(document.body).includes('Extended firmware 1.2.0'), 'header follows');
`);

test('firmware settings that restart Klipper wait for the print; the others stay', `
  await connect('extended');
  await until(() => last('cmd', 'spools'));
  await reply(last('cmd', 'spools'), {spools: [], bindings: {}, via: 'direct'});
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  await tab('settings');
  await until(() => last('cmd', 'ext_settings'));
  await reply(last('cmd', 'ext_settings'), {status: {}, settings: GROUPS});
  assert(btn('Apply Spoolman Integration').disabled, 'Spoolman restarts Klipper: waits');
  assert(!btn('Apply Remote Screen').disabled && !btn('Apply SSH Access').disabled, 'safe ones stay');
  assert(btn('Restart Klipper').disabled && btn('Reboot printer').disabled, 'print-ending actions wait');
  assert(!btn('Restart connection service').disabled, 'Moonraker restart stays');
  assert(text(byTest('ext-print-why')).includes('print'), 'says why: ' + text(byTest('ext-print-why')));
  await post({type: 'status', data: VIEW()});
  assert(!btn('Apply Spoolman Integration').disabled && !btn('Restart Klipper').disabled, 'idle again: all on');
  eq(byTest('ext-print-why'), null, 'no reason when idle');
`, { needsGroups: true });

const FILES = {path: 'gcodes', dirs: [{name: 'sub'}], disk: {free: 2e9},
  files: [{name: 'benchy.gcode', size: 10, modified: 5, time: 60, weight: 12.3}, {name: 'clip.gcode', size: 5, modified: 4, time: 30}]};
test('files: a newly selected printer starts at the top folder', `
  await connect();
  await tab('files');
  await trees();
  await until(() => last('cmd', 'files'));
  await reply(last('cmd', 'files'), ${JSON.stringify(FILES)});
  await click(q('[data-folder="gcodes/sub"]'));
  eq(last('cmd', 'files').args.path, 'gcodes/sub', 'in the folder');
  await reply(last('cmd', 'files'), {path: 'gcodes/sub', dirs: [], files: []});
  const before = cmds('files').length;
  await post({type: 'selection_changed'});
  await connect('stock', 2);
  await trees();
  await until(() => cmds('files').length > before, 'listed again');
  eq(last('cmd', 'files').args.path, 'gcodes', 'top folder of the new printer');
`);

test('files: rename in place, from the details or the context menu; an unchanged name sends nothing', `
  await connect();
  await tab('files');
  await trees();
  await until(() => last('cmd', 'files'));
  await reply(last('cmd', 'files'), ${JSON.stringify(FILES)});
  assert(!btn('Rename benchy.gcode'), 'the actions of one file show once it is selected');
  await click(q('[data-file="gcodes/benchy.gcode"]'));
  await click(btn('Rename benchy.gcode'));
  const field = () => q('[data-files-newname]');
  await until(() => document.activeElement === field(), 'the name opens in its row');
  eq([field().value, field().value.slice(field().selectionStart, field().selectionEnd), !!field().closest('[data-file="gcodes/benchy.gcode"]')], ['benchy.gcode', 'benchy', true], 'the name without its extension is selected, in the row');
  await press('Enter');
  await until(() => !field(), 'closed');
  eq(cmds('rename'), [], 'same name: nothing sent');
  await click(btn('Rename benchy.gcode'));
  await until(() => document.activeElement === field());
  await type(field(), 'clip.gcode'); await press('Enter');
  eq(text(q('.oui-files-nameerror')), 'This folder already has one with that name.', 'a name the folder already has is refused here');
  await type(field(), 'boat.gcode');
  await mouse(q('.oui-files-detail'));
  await until(() => last('cmd', 'rename'), 'a click elsewhere commits');
  eq(last('cmd', 'rename').args, {path: 'gcodes/benchy.gcode', name: 'boat.gcode'}, 'path and new name');
  assert(field() && field().readOnly, 'the field waits for the printer');
  await fail(last('cmd', 'rename'), 'gcodes/boat.gcode exists');
  await until(() => text(q('.oui-files-nameerror')) === 'gcodes/boat.gcode exists', 'the printer refusal stays under the field: ' + text(q('.oui-files-nameerror')));
  assert(!toasts().includes('exists'), 'said once, there, not in a toast too');
  await press('Enter');
  await until(() => cmds('rename').length === 2, 'tried again');
  const listed = cmds('files').length;
  await reply(last('cmd', 'rename'), {path: 'gcodes/boat.gcode'});
  await trees();
  await until(() => cmds('files').length > listed, 'listed again after the rename');
  await reply(last('cmd', 'files'), {...${JSON.stringify(FILES)}, files: [{name: 'boat.gcode', size: 10, modified: 5}, {name: 'clip.gcode', size: 5, modified: 4}]});
  await until(() => !field(), 'the field closes once it is done');
  eq(qa('.oui-files-row[aria-selected="true"]').map(r => r.dataset.file), ['gcodes/boat.gcode'], 'the renamed file stays selected');
  assert(!byTest('folder-rename'), 'a file root is never renamed');
  // The context menu of a file, and F2.
  q('[data-file="gcodes/clip.gcode"]').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: centre(q('[data-file="gcodes/clip.gcode"]'))[0], clientY: centre(q('[data-file="gcodes/clip.gcode"]'))[1]}));
  await until(() => q('.oui-menu'), 'a menu');
  eq(qa('.oui-menu [role=menuitem]').map(text), ['Print', 'Save', 'Rename', 'Move to…', 'Delete'], 'the page\\u2019s actions, then rename, move and delete');
  eq(qa('.oui-files-row[aria-selected="true"], .oui-files-row[aria-current]').map(r => r.dataset.file), ['gcodes/clip.gcode'], 'a file outside the selection is looked at alone');
  await click(qa('.oui-menu [role=menuitem]').find(b => text(b) === 'Rename'));
  await until(() => document.activeElement === field() && field().value === 'clip.gcode', 'renamed from the menu');
  await press('Escape');
  await until(() => !field(), 'Escape leaves');
  q('[data-file="gcodes/clip.gcode"]').focus(); await press('F2');
  await until(() => document.activeElement === field(), 'F2 renames the focused file');
  await press('Escape');
  eq(cmds('rename').length, 2, 'Escape sends nothing');
`);

test('files: the kind tag only in a folder with more than one kind', `
  await connect();
  await tab('files');
  await trees();
  await until(() => last('cmd', 'files'));
  await reply(last('cmd', 'files'), {...${JSON.stringify(FILES)}, files: [{name: 'benchy.gcode', size: 10, modified: 5}, {name: 'part.3mf', size: 5, modified: 4}]});
  eq(qa('.oui-files-row .oui-chip').map(text), ['G-code', '3MF'], 'F1: mixed folder: each row says its kind');
`);

test('files: filter by name and show each file\'s filament', `
  await connect();
  await tab('files');
  await trees();
  await until(() => last('cmd', 'files'));
  await reply(last('cmd', 'files'), ${JSON.stringify(FILES)});
  const rows = () => qa('.oui-files-row').map(r => r.dataset.file);
  await click(q('[data-file="gcodes/benchy.gcode"]'));
  assert(text(q('.oui-files-detail')).includes('12 g'), 'filament weight in the details of the file: ' + text(q('.oui-files-detail')));
  await type(q('#files-filter'), 'BNCH');
  eq(rows(), ['gcodes/benchy.gcode'], 'fuzzy: case-insensitive, the letters in order');
  eq(qa('.oui-files-row .oui-files-hit').map(text).join(''), 'bnch', 'the matched letters are marked');
  assert(text(q('.oui-files-bar')).includes('Showing 1 of 2 files'), 'with nothing selected the bar says how many of the files are shown: ' + text(q('.oui-files-bar')));
  eq([q('#files-filter').placeholder, q('#files-filter').getAttribute('aria-label')], ['Search by name', 'Search files'], 'the search field, named as in the other printer plugin');
  eq(qa('.oui-files-row .oui-chip').length, 0, 'F1: print files are all G-code, so no row carries a kind tag');
  assert(q('[data-folder="gcodes/sub"]'), 'the folder tree is not filtered');
  await type(q('#files-filter'), 'zzz');
  assert(text(byTest('files')).includes('No file matches'), 'says nothing matches');
  await type(q('#files-filter'), '');
  eq(rows().length, 2, 'all back');
`);

// ------------------------------------------------------------------ 0.15.0: the file browser (foundation 5.0)
const ABC = {path: 'gcodes', dirs: [{name: 'sub'}], disk: {free: 2e9},
  files: ['a', 'b', 'c'].map((n, i) => ({name: n + '.gcode', size: 1000 * (i + 1), modified: 100 - i, time: 60}))};
const FILES_OPEN = `
  await connect();
  await tab('files');
  const TREE = ['gcodes', 'gcodes/sub', 'gcodes/sub/deep'];
  await trees(TREE);
  await until(() => last('cmd', 'files'), 'the open folder asked for');
  await reply(last('cmd', 'files'), ${JSON.stringify(ABC)});
  // After a change the browser reads the trees and the open folder again, side by side.
  let listed = last('cmd', 'files').id;
  const again = async (tree, answer) => { await trees(tree); await until(() => last('cmd', 'files').id !== listed, 'listed again'); listed = last('cmd', 'files').id; if (answer) await reply(last('cmd', 'files'), answer); };
  const row = n => q('[data-file="gcodes/' + n + '.gcode"]');
  const picked = () => qa('.oui-files-row[aria-selected="true"]').map(r => r.dataset.file.split('/').pop());
  const tick = el => { el.dispatchEvent(new MouseEvent('click', {bubbles: true, ctrlKey: true})); return settle(); };   // a plain click only looks at a file (5.14)
  const folderEl = id => q('[data-folder="' + id + '"]');
  const bar = () => q('.oui-files-bar');
`;
for (const command of ['delete','move','rename','print_file']) test(`files: preserve the listed revision for ${command}`, `
  ${FILES_OPEN.replace(JSON.stringify(ABC), JSON.stringify({ ...ABC, files: ABC.files.map(f => ({...f, revision: 'seen-' + f.name})) }))}
  await post({type: 'status', data: VIEW({options: {bed_level: false}})});
  const cmd = '${command}';
  if (cmd === 'delete') {
    await tick(row('b')); await click(btn('Delete', bar()));
    await until(dialogOpen); await click(q('[data-dlg="confirm"]', dialogEl()));
  } else if (cmd === 'move') {
    await mdown(row('b')); await mmove(folderEl('gcodes/sub')); await mup(folderEl('gcodes/sub'));
  } else if (cmd === 'rename') {
    row('b').focus(); await press('F2');
    await until(() => q('[data-files-newname]'));
    await type(q('[data-files-newname]'), 'bee.gcode'); await press('Enter');
  } else {
    row('b').focus(); await press('Enter'); await until(dialogOpen); await yes();
  }
  await until(() => last('cmd', cmd));
  const {path, revision} = last('cmd', cmd).args;
  eq([path,revision], ['gcodes/b.gcode','seen-b.gcode'], 'send exactly what was reviewed');
`);
test('Print again: a new job during the file check leaves no old confirmation', `
  await connect();
  const finished = filename => post({type:'status', data:VIEW({state:'complete',filename,progress:1})});
  await finished('old.gcode');
  await click(byTest('print-again'));
  await until(() => last('cmd', 'file_revision'));
  eq(last('cmd', 'file_revision').args, {path:'gcodes/old.gcode'}, 'check the identified path');
  await finished('new.gcode');
  await reply(last('cmd','file_revision'), 'old');
  await settle();
  assert(!dialogOpen(), 'the job changed during the check');
  eq(cmds('print_file'), [], 'nothing dispatched');
`);
// The page refresh keeps the list interactive while the answer is in flight.
const FILES_REFRESH = `
  ${FILES_OPEN}
  await reply(last('cmd', 'timelapses'), {supported: false, videos: []});
  await mouse(byTest('files-refresh'));
  const next = ${JSON.stringify(ABC)};
`;
for (const action of ['print', 'delete']) test(`files: identity of the file awaiting ${action} changes during a refresh`, `
  ${FILES_REFRESH}
  await post({type: 'status', data: VIEW()});
  if ('${action}' === 'print') { row('b').focus(); await press('Enter'); }
  else { await tick(row('b')); await tick(row('c')); await mouse(btn('Delete', bar())); }
  await until(dialogOpen);
  assert(dialogText().includes('b.gcode'), 'the old file is being confirmed');
  next.files[1].size++;
  if ('${action}' === 'print') await reply(last('cmd', 'files'), next);   // the trees are still pending
  else { document.activeElement.blur(); await again(TREE, next); }   // another window took focus
  await until(() => !dialogOpen(), 'the old question is no longer actionable');
  eq([cmds('print_file'), cmds('delete')], [[], []], 'no action on the replacement');
  eq(picked(), '${action}' === 'delete' ? ['c.gcode'] : [], 'only unchanged selections survive');
  assert(document.activeElement.closest('[data-test="files"]'), 'keyboard stays in the file browser');
`);

test('files: identity of a file being renamed changes before Enter', `
  ${FILES_REFRESH}
  await mouse(row('b')); await mouse(byTest('file-rename'));
  await type(q('[data-files-newname]'), 'new.gcode');
  next.files[1].modified++;
  await again(TREE, next);
  if (q('[data-files-newname]')) await press('Enter');
  await settle();
  eq(cmds('rename'), [], 'neither Enter nor losing focus renames the replacement');
  assert(!q('[data-files-newname]'), 'the stale name field is gone');
`);

test('files: identity is checked again between two deletes', `
  ${FILES_REFRESH}
  await tick(row('a')); await tick(row('b')); await mouse(btn('Delete', bar()));
  await until(dialogOpen); await mouse(q('[data-dlg="confirm"]'));
  next.files[1].modified++;
  await again(TREE, next);
  await reply(cmds('delete')[0], true);
  eq(cmds('delete').map(m => m.args.path), ['gcodes/a.gcode'], 'the second file was replaced');
`);

test('files: identity cannot be inferred from two versions at the same path', `
  ${FILES_REFRESH}
  next.files.push({...next.files[0], weight: 9});
  await again(TREE, next);
  assert(!row('a') && row('b'), 'omit the ambiguous path, keep its sibling');
`);

test('files: identity of a context menu target changes while the window is unfocused', `
  ${FILES_REFRESH}
  row('a').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true}));
  await until(() => q('.oui-menu [role="menuitem"]'));
  document.activeElement.blur();
  next.files[0].time++;
  await again(TREE, next);
  assert(!q('.oui-menu'), 'menu commands must not refer to the new file');
  eq(picked(), [], 'no implicit selection');
`);

test('files: identity of a vanished folder is not transferred to a previewed file', `
  ${FILES_REFRESH}
  await mouse(row('b'));
  folderEl('gcodes/sub').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true}));
  await until(() => q('.oui-menu [data-menu="delete"]'));
  await click(q('.oui-menu [data-menu="delete"]')); await until(dialogOpen);
  await again(['gcodes'], {...next, dirs: []});
  await until(() => !dialogOpen(), 'no question about a missing folder');
  eq([picked(), row('b').getAttribute('aria-current'), cmds('delete')], [[], 'true', []], 'still only looking');
`);

test('files: identity and keyboard focus do not follow a printer switch', `
  ${FILES_OPEN}
  await tick(row('b')); await mouse(btn('Delete', bar())); await until(dialogOpen);
  await post({type: 'selection_changed'}); await connect('stock', 2);
  await again(TREE, ${JSON.stringify(ABC)});
  eq([dialogOpen(), picked(), cmds('delete')], [false, [], []], 'the old question and selection are gone');
  eq(document.activeElement.dataset.tab, 'files', 'focus returns to the tab, away from the new targets');
`);

for (const action of ['delete', 'move']) for (const phase of ['connecting', 'connected']) for (const ok of [true, false]) {
  test(`files: stop batch ${action} while ${phase} to another printer after ${ok ? 'success' : 'failure'}`, `
    ${FILES_OPEN}
    await tick(row('a')); await tick(row('b'));
    if ('${action}' === 'delete') {
      await click(btn('Delete', bar()));
      await until(dialogOpen);
      await click(q('[data-dlg="confirm"]', dialogEl()));
    } else await pick(q('.oui-files-move'), 'Print files / sub');
    await until(() => cmds('${action}').length === 1, 'first request sent');
    const first = cmds('${action}')[0];
    eq([first.args.path, first.gen], ['gcodes/a.gcode', 1], 'first request on the original printer');
    await post({type: 'selection_changed'});
    if ('${phase}' === 'connected') await connect('stock', 2);
    const before = cmds('files').length;
    if (${ok}) await reply(first, true);
    else await fail(first, 'the selected printer changed');
    await settle();
    eq(cmds('${action}').length, 1, 'no further change, with or without a new generation');
    eq(cmds('files').length, before, 'an obsolete batch cannot reload the new device');
  `);
}

for (const action of ['delete', 'move']) test(`files: active print skips ${action} for that file but not its siblings`, `
  ${FILES_OPEN}
  await post({type: 'status', data: VIEW({busy: true, state: 'printing', filename: '/gcodes/a.gcode'})});
  await click(row('a'));
  assert(text(row('a')).includes('In use'), 'the active job is marked');
  assert(byTest('file-rename').disabled && !byTest('file-save').disabled, 'it can still be downloaded');
  await tick(row('a')); await tick(row('b'));
  if ('${action}' === 'delete') {
    await click(btn('Delete', bar())); await until(dialogOpen); await click(q('[data-dlg="confirm"]', dialogEl()));
  } else await pick(q('.oui-files-move'), 'Print files / sub');
  await until(() => cmds('${action}').length === 1);
  eq(cmds('${action}').map(m => m.args.path), ['gcodes/b.gcode'], 'only the sibling is changed');
  assert(toasts().includes('Wait for the print'), 'says why the active file was skipped');
`);

test('files: active print keeps parent folders safe even while paused', `
  ${FILES_OPEN}
  const status = state => post({type: 'status', data: VIEW({state, busy: state !== 'complete', filename: 'sub/deep/part.gcode'})});
  await status('paused');
  await click(folderEl('gcodes/sub'));
  await reply(last('cmd', 'files'), {path: 'gcodes/sub', files: [{name: 'part.gcode'}]});
  const actions = () => ['rename', 'move', 'delete'].map(key => byTest('folder-' + key).disabled);
  eq(actions(), [true, true, true], 'parent folder protected');
  await click(q('[data-file="gcodes/sub/part.gcode"]'));
  assert(!byTest('file-rename').disabled, 'same filename in a different folder');
  await status('complete');
  eq(actions(), [false, false, false], 'the controls come back when the print ends');
`);

test('files: stop batch delete on unmount, even with the same printer selected', `
  ${FILES_OPEN}
  await tick(row('a')); await tick(row('b'));
  await click(btn('Delete', bar()));
  await until(dialogOpen);
  await click(q('[data-dlg="confirm"]', dialogEl()));
  await until(() => cmds('delete').length === 1);
  await post({type: 'config', settings: {snapmaker_cloud: true, cloud_text: {read_only: 'Read only'}}});
  await until(() => byTest('files-read-only'));
  await reply(cmds('delete')[0], true);
  await settle();
  eq(cmds('delete').length, 1, 'no second delete in read-only mode');
`);

for (const source of ['Files', 'Print again']) test(`${source}: a changed toolhead map invalidates the previous confirmation`, `
  ${source === 'Files' ? FILES_OPEN : 'await connect();'}
  const show = extruder_map => post({type: 'status', data: VIEW({state: 'complete', options: {bed_level: false}, filename: 'a.gcode', progress: 1, extruder_map})});
  await show([2, 1, 0, 3]);
  if ('${source}' === 'Files') await click(row('a'));
  const start = async () => {
    await click(byTest('${source === 'Files' ? 'file-print' : 'print-again'}'));
    if ('${source}' === 'Print again') await reply(last('cmd', 'file_revision'), 'checked');
  };
  await start();
  await until(dialogOpen);
  assert(dialogText().includes('T1→T3, T3→T1'), 'first map shown');
  await show([1, 0, 2, 3]);
  await yes();
  eq(cmds('print_file').length, 0, 'cannot confirm a different map');
  assert(toasts().includes('toolhead map'), 'explains why printing did not start');
  await show([1, 0]);
  await start();
  await until(dialogOpen);
  assert(dialogText().includes('T1→T2, T2→T1'), 'partial swapped map shown');
  await yes();
  eq(cmds('print_file').length, 0, 'cannot confirm an incomplete map');
  await show([1, 0, 2, 3]);
  await start();
  await until(dialogOpen);
  assert(dialogText().includes('T1→T2, T2→T1'), 'new map shown');
  await yes();
  eq(cmds('print_file').map(m => [m.args, m.gen]), [[{path: 'gcodes/a.gcode', ...('${source}' === 'Print again' ? {revision:'checked'} : {}), bed_level: false, extruder_map: [1, 0, 2, 3]}, 1]], 'only the reviewed map');
`);

test('files: a tree of the printer\'s folders, several files selected, moved by the menu and by dragging onto a folder', `
  ${FILES_OPEN}
  eq(cmds('folders').map(m => [m.args.root, m.gen]).sort(), [['camera', 1], ['gcodes', 1]], 'one walk a root, for the selected printer');
  eq(qa('[data-folder]').map(f => [f.dataset.folder, text(f.querySelector('.oui-files-foldername')), f.getAttribute('aria-level')]),
    [['gcodes', 'Print files', '1'], ['gcodes/sub', 'sub', '2'], ['camera', 'Time-lapses', '1']], 'roots named and open, print files first; a folder inside a closed one is not shown');
  eq(folderEl('gcodes').getAttribute('aria-selected'), 'true', 'the open folder is marked');
  eq(text(q('[aria-labelledby="oui-tab-files"] .oui-pagehead-meta')), '2 GB free', 'free space in the page header');
  assert(text(bar()).includes('3 files'), 'the bar counts the files: ' + text(bar()));
  await tick(row('a'));
  eq(picked(), ['a.gcode'], 'Ctrl-click selects one');
  row('c').dispatchEvent(new MouseEvent('click', {bubbles: true, shiftKey: true})); await settle();
  eq(picked(), ['a.gcode', 'b.gcode', 'c.gcode'], 'Shift-click selects the range');
  assert(text(bar()).includes('3 selected') && !btn('Print a.gcode'), 'the bar says how many; the actions of one file are gone: ' + text(bar()));
  await pick(q('.oui-files-move'), 'Print files / sub');
  await until(() => cmds('move').length === 1, 'the first move sent');
  await settle();
  eq(cmds('move').map(m => [m.args, m.gen]), [[{path: 'gcodes/a.gcode', folder: 'gcodes/sub'}, 1]], 'one file at a time, with the folder it goes to');
  await reply(cmds('move')[0], {path: 'gcodes/sub/a.gcode'});
  await until(() => cmds('move').length === 2, 'then the second');
  await fail(cmds('move')[1], 'gcodes/sub already has something named b.gcode; nothing was moved');
  await until(() => cmds('move').length === 3, 'a failure does not stop the rest');
  await reply(cmds('move')[2], {path: 'gcodes/sub/c.gcode'});
  await until(() => toasts().includes('2 files moved.'), 'one message for the files that went: ' + toasts());
  assert(alerts().includes('Move failed') && alerts().includes('b.gcode'), 'the one that stayed says why: ' + alerts());
  await again(TREE, {...${JSON.stringify(ABC)}, files: ${JSON.stringify(ABC.files.slice(1, 2))}});
  eq(qa('.oui-files-row').map(r => r.dataset.file), ['gcodes/b.gcode'], 'what is left');
  // Dragging onto a folder, with the real mouse: trusted pointer events. OrcaSlicer's macOS web view never delivers HTML5
  // drops (it replaces WKWebView's drop handling), so the browser drags with pointer events.
  await mdown(row('b'));
  assert(!q('.oui-files-ghost'), 'a press alone does not drag');
  await mmove(folderEl('camera'));
  const ghost = q('.oui-files-ghost');
  assert(ghost && text(ghost).includes('b.gcode') && !q('.oui-files-ghostcount'), 'the file follows the pointer, by name: ' + text(ghost));
  const at = (el, g = ghost.getBoundingClientRect()) => { const [x, y] = centre(el); return Math.abs(g.left - (x - 14)) < 2 && Math.abs(g.top - (y - 14)) < 2; };
  assert(at(folderEl('camera')), 'under the pointer: ' + JSON.stringify(ghost.getBoundingClientRect()) + ' / ' + centre(folderEl('camera')));
  eq(getComputedStyle(ghost).pointerEvents, 'none', 'never in the way of what is under the pointer');
  assert(row('b').hasAttribute('data-dragged'), 'the dragged row dims');
  assert(folderEl('camera').hasAttribute('data-refused') && folderEl('gcodes').hasAttribute('data-refused'), 'a read-only root and the folder the file is in are refused');
  assert(!folderEl('gcodes/sub').hasAttribute('data-refused') && !folderEl('gcodes/sub').hasAttribute('data-drop'), 'a folder that takes it looks as it did');
  eq([qa('[data-drop]').length, document.documentElement.dataset.ouiDrag], [0, 'refused'], 'a refused folder is never marked; the cursor says no');
  await mmove(folderEl('gcodes/sub'));
  assert(at(folderEl('gcodes/sub')), 'the file went with the pointer');
  eq(qa('[data-drop]').map(f => f.dataset.folder), ['gcodes/sub'], 'only the folder under the pointer is marked');
  eq(document.documentElement.dataset.ouiDrag, 'move', 'a grabbing cursor over a folder that takes it');
  await mmove(folderEl('gcodes'));
  eq(qa('[data-drop]').length, 0, 'leaving it clears the mark');
  await mup(folderEl('gcodes'));
  await until(() => !q('.oui-files-ghost'), 'dropped on the folder it is in: the file goes back to its row');
  eq(cmds('move').length, 3, 'and nothing is moved');
  assert(!document.documentElement.dataset.ouiDrag && !q('[data-refused]') && !q('[data-dragged]'), 'the folders and the row are as before');
  eq(picked(), ['b.gcode'], 'the release is not a click');
  await mdown(row('b')); await mmove(folderEl('camera')); await mup(folderEl('camera'));
  await until(() => !q('.oui-files-ghost'), 'dropped on a read-only folder: back to its row');
  await mdown(row('b')); await mmove(folderEl('gcodes/sub')); await press('Escape');
  await until(() => !q('.oui-files-ghost') && !q('[data-drop]'), 'Escape ends the drag');
  await mup(folderEl('gcodes/sub'));
  eq(cmds('move').length, 3, 'a refused drop and Escape move nothing');
  eq(picked(), ['b.gcode'], 'and keep the selection');
  await mdown(row('b')); await mmove(folderEl('gcodes/sub')); await mup(folderEl('gcodes/sub'));
  assert(!q('.oui-files-ghost'), 'the drop takes the file away at once');
  eq(cmds('move').length, 4, 'the drop moves it');
  eq(last('cmd', 'move').args, {path: 'gcodes/b.gcode', folder: 'gcodes/sub'}, 'into the folder it was dropped on');
  await reply(last('cmd', 'move'), {path: 'gcodes/sub/b.gcode'});
  await until(() => toasts().includes('File moved.'), 'said once: ' + toasts());
`);

test('files: dragging a selected file takes the whole selection; an unselected one goes alone', `
  ${FILES_OPEN}
  // ui-foundation 5.26.1: a file only looked at (plain click) is not ticked, so both are ticked here
  row('a').dispatchEvent(new MouseEvent('click', {bubbles: true, ctrlKey: true})); await settle();
  row('c').dispatchEvent(new MouseEvent('click', {bubbles: true, ctrlKey: true})); await settle();
  await mdown(row('c')); await mmove(folderEl('gcodes/sub'));
  eq([text(q('.oui-files-ghost .oui-truncate')), text(q('.oui-files-ghostcount'))], ['c.gcode', '2'], 'the file taken, and how many: ' + text(q('.oui-files-ghost')));
  eq(qa('[data-dragged]').map(r => r.dataset.file), ['gcodes/a.gcode', 'gcodes/c.gcode'], 'both rows dim');
  await mup(folderEl('gcodes/sub'));
  await until(() => cmds('move').length === 1, 'the first move sent');
  eq(cmds('move')[0].args, {path: 'gcodes/a.gcode', folder: 'gcodes/sub'}, 'each selected file');
  await reply(cmds('move')[0], {path: 'gcodes/sub/a.gcode'});
  await until(() => cmds('move').length === 2);
  eq(cmds('move')[1].args, {path: 'gcodes/c.gcode', folder: 'gcodes/sub'}, 'goes');
  await reply(cmds('move')[1], {path: 'gcodes/sub/c.gcode'});
  await until(() => toasts().includes('2 files moved.'), toasts());
  await again(TREE, {...${JSON.stringify(ABC)}, files: ${JSON.stringify(ABC.files.slice(1, 2))}.concat([{name: 'd.gcode', size: 5, modified: 1}])});
  await click(row('b'));
  await mdown(row('d')); await mmove(folderEl('gcodes/sub'));
  eq([text(q('.oui-files-ghost .oui-truncate')), q('.oui-files-ghostcount')], ['d.gcode', null], 'an unselected file is dragged alone');
  eq(picked(), ['d.gcode'], 'and becomes the selection');
  await mup(folderEl('gcodes/sub'));
  await until(() => cmds('move').length === 3);
  eq(cmds('move')[2].args, {path: 'gcodes/d.gcode', folder: 'gcodes/sub'}, 'only it moves');
`);

test('files: the context menu of a file of the selection acts for the selection', `
  ${FILES_OPEN}
  // ui-foundation 5.26.1: a file only looked at (plain click) is not ticked, so both are ticked here
  row('a').dispatchEvent(new MouseEvent('click', {bubbles: true, ctrlKey: true})); await settle();
  row('c').dispatchEvent(new MouseEvent('click', {bubbles: true, ctrlKey: true})); await settle();
  row('c').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: centre(row('c'))[0], clientY: centre(row('c'))[1]}));
  await until(() => q('.oui-menu'));
  eq(qa('.oui-menu [role=menuitem]').map(text), ['Move to…', 'Delete'], 'for two files: no rename, no print');
  eq(picked(), ['a.gcode', 'c.gcode'], 'the selection is kept');
  await mouse(q('.oui-files-detail'));
  await until(() => !q('.oui-menu'), 'a press outside closes it');
  row('c').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: centre(row('c'))[0], clientY: centre(row('c'))[1]}));
  await until(() => q('.oui-menu') && document.activeElement === q('.oui-menu [role=menuitem]'), 'open again, its first item focused');
  await press('ArrowDown');
  eq(text(document.activeElement), 'Delete', 'arrow keys move through the menu');
  await press('Enter');
  await until(dialogOpen, 'asks first');
  assert(dialogText().includes('Delete 2 files?') && dialogText().includes('a.gcode') && dialogText().includes('c.gcode'), dialogText());
  await click(q('[data-dlg="confirm"]', dialogEl()));
  await until(() => cmds('delete').length === 1);
  eq(cmds('delete')[0].args, {path: 'gcodes/a.gcode'}, 'each file of the selection');
  await reply(cmds('delete')[0], true);
  await until(() => cmds('delete').length === 2);
  eq(cmds('delete')[1].args, {path: 'gcodes/c.gcode'}, 'goes');
  await reply(cmds('delete')[1], true);
  await again(TREE, {...${JSON.stringify(ABC)}, files: ${JSON.stringify(ABC.files.slice(1, 2))}});
  // Move to… from the menu: the folders the file can go to.
  row('b').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: centre(row('b'))[0], clientY: centre(row('b'))[1]}));
  await until(() => q('.oui-menu'));
  await click(qa('.oui-menu [role=menuitem]').find(b => text(b) === 'Move to…'));
  await until(() => q('[data-files-moveto]'));
  await pick(q('[data-files-moveto]'), 'Print files / sub');
  await click(q('[data-dlg="confirm"]'));
  eq(last('cmd', 'move').args, {path: 'gcodes/b.gcode', folder: 'gcodes/sub'}, 'moved where chosen');
`);

test('files: a grid of pictures, kept for next time; selecting, the menu, rename and dragging work there too', `
  ${FILES_OPEN}
  const withThumbs = {...${JSON.stringify(ABC)}, files: ${JSON.stringify(ABC.files)}.map(f => ({...f, thumb: '.thumbs/' + f.name + '-300x300.png'}))};
  await click(q('[data-files-view="grid"]'));
  eq([q('[data-files-view="grid"]').getAttribute('aria-pressed'), qa('.oui-files-card[data-file]').length, !!q('.oui-files-table')], ['true', 3, false], 'cards instead of the table');
  eq(localStorage.getItem('oui-files-view:' + location.pathname + ':u1control'), 'grid', 'kept for the plugin');
  await click(byTest('files-refresh'));
  await again(TREE, withThumbs);
  await until(() => cmds('thumbnail').length, 'the pictures of the cards on screen are asked for');
  await reply(cmds('thumbnail')[0], 'data:image/png;base64,${'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='}');
  await until(() => q('.oui-files-card img'), 'and shown on the card');
  eq(q('.oui-files-card img').closest('[data-file]').dataset.file, cmds('thumbnail')[0].args.path, 'on its own card');
  assert(q('.oui-files-card[data-file="gcodes/b.gcode"] .oui-files-cardpic svg'), 'a file without its picture yet shows the file icon');
  await click(row('a'));
  row('c').dispatchEvent(new MouseEvent('click', {bubbles: true, shiftKey: true})); await settle();
  eq(picked(), ['a.gcode', 'b.gcode', 'c.gcode'], 'Shift-click selects the range');
  row('a').focus(); await press('Escape');
  eq(picked(), [], 'Escape clears');
  row('b').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: centre(row('b'))[0], clientY: centre(row('b'))[1]}));
  await until(() => q('.oui-menu'));
  await click(qa('.oui-menu [role=menuitem]').find(b => text(b) === 'Rename'));
  const field = () => q('[data-files-newname]');
  await until(() => document.activeElement === field() && field().closest('.oui-files-card'), 'renamed on its card');
  await type(field(), 'bee.gcode'); await press('Enter');
  eq(last('cmd', 'rename').args, {path: 'gcodes/b.gcode', name: 'bee.gcode'}, 'sent');
  await reply(last('cmd', 'rename'), {path: 'gcodes/bee.gcode'});
  await again(TREE, withThumbs);
  await mdown(row('c')); await mmove(folderEl('gcodes/sub'));
  eq(text(q('.oui-files-ghost .oui-truncate')), 'c.gcode', 'a card drags like a row');
  await mup(folderEl('gcodes/sub'));
  eq(last('cmd', 'move').args, {path: 'gcodes/c.gcode', folder: 'gcodes/sub'}, 'dropped on the folder');
`);

test('files: the search is fuzzy, best match first', `
  ${FILES_OPEN}
  const names = ['my_bench_2.gcode', 'xbenchx.gcode', 'benchy_PLA.gcode', 'Bench.gcode', 'clip.gcode', 'b-e-n-c-h.gcode'];
  await click(byTest('files-refresh'));
  await again(TREE, {...${JSON.stringify(ABC)}, files: names.map((name, i) => ({name, size: 1, modified: i}))});
  const shown = () => qa('.oui-files-row').map(r => r.dataset.file.split('/').pop());
  await type(q('#files-filter'), 'bench');
  eq(shown(), ['Bench.gcode', 'b-e-n-c-h.gcode', 'benchy_PLA.gcode', 'my_bench_2.gcode', 'xbenchx.gcode'], 'exact, then without separators, prefix, word start, inside a word');
  eq(text(q('.oui-files-row .oui-files-hit')), 'Bench', 'the match is marked');
  await type(q('#files-filter'), 'bnch pla');
  eq(shown(), ['benchy_PLA.gcode'], 'letters in order, separators skipped');
  await type(q('#files-filter'), 'BÊNCHY');
  eq(shown(), ['benchy_PLA.gcode'], 'case and accents do not matter');
  assert(text(q('.oui-files-bar')).includes('Showing 1 of 6 files'), text(q('.oui-files-bar')));
  await type(q('#files-filter'), '');
  eq(shown().length, 6, 'all back, in the column order');
`);

test('files: no files left after a move says 0 files, in every language', `
  ${FILES_OPEN}
  await click(row('a')); row('c').dispatchEvent(new MouseEvent('click', {bubbles: true, shiftKey: true})); await settle();
  await pick(q('.oui-files-move'), 'Arquivos de impressão / sub');
  for (const n of [0, 1, 2]) { await until(() => cmds('move').length === n + 1); await reply(cmds('move')[n], {path: 'x'}); }
  await again(TREE, {...${JSON.stringify(ABC)}, files: []});
  assert(text(byTest('files')).includes('Nenhum arquivo nesta pasta.'), 'the folder is empty');
  eq(text(q('.oui-files-bar [aria-live]')), '0 arquivos', 'and the count says so (Portuguese puts 0 in the plural rule "one", which read "1 arquivo")');
`, { lang: 'pt-BR' });

test('files: right-click anywhere: the empty list, the empty tree, a root, a time-lapse', `
  ${FILES_OPEN}
  const menuAt = (el, x, y) => { const [cx, cy] = centre(el); el.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: x ?? cx, clientY: y ?? cy})); };
  const items = () => qa('.oui-menu [role=menuitem]').map(text);
  const close = async () => { await press('Escape'); await until(() => !q('.oui-menu'), 'closed'); };
  // The empty part of the list (under the rows).
  const scroll = q('.oui-files-scroll'), sr = scroll.getBoundingClientRect();
  menuAt(scroll, sr.left + sr.width / 2, sr.bottom - 8);
  await until(() => q('.oui-menu'), 'a menu on the empty list');
  eq(items(), ['New folder', 'Select all files', 'Grid', 'Refresh'], 'what can be done in the open folder');
  await click(q('.oui-menu [data-menu="select-all"]'));
  eq(picked(), ['a.gcode', 'b.gcode', 'c.gcode'], 'Select all');
  menuAt(scroll, sr.left + sr.width / 2, sr.bottom - 8);
  await until(() => q('.oui-menu'));
  await click(q('.oui-menu [data-menu="view"]'));
  assert(q('.oui-files-cards') && q('[data-files-view="grid"]').getAttribute('aria-pressed') === 'true', 'the grid, from the menu');
  menuAt(q('.oui-files-scroll'), sr.left + sr.width / 2, sr.bottom - 8);
  await until(() => q('.oui-menu'));
  eq(items()[2], 'List', 'and back');
  await click(q('.oui-menu [data-menu="view"]'));
  assert(q('.oui-files-table'), 'the list again');
  menuAt(scroll, sr.left + sr.width / 2, sr.bottom - 8);
  await until(() => q('.oui-menu'));
  await click(q('.oui-menu [data-menu="new-folder"]'));
  await until(() => q('[data-files-newname]') && q('[data-files-newname]').closest('.oui-files-newrow'), 'New folder from the empty list: at the top of the list');
  await press('Escape');
  menuAt(scroll, sr.left + sr.width / 2, sr.bottom - 8);
  await until(() => q('.oui-menu'));
  await click(q('.oui-menu [data-menu="refresh"]'));
  await again(TREE, ${JSON.stringify(ABC)});
  // The empty part of the tree, and a root.
  const tree = q('.oui-files-tree'), tr = tree.getBoundingClientRect();
  menuAt(tree, tr.left + 20, tr.bottom - 6);
  await until(() => q('.oui-menu'), 'a menu on the empty tree');
  eq(items(), ['New folder', 'Refresh'], 'a new folder in the open one, or read again');
  await close();
  menuAt(folderEl('gcodes'));
  await until(() => q('.oui-menu'));
  eq(items(), ['New folder', 'Refresh'], 'a root: no rename, move or delete');
  await close();
  menuAt(folderEl('camera'));
  await until(() => q('.oui-menu'));
  eq([items(), q('.oui-menu [data-menu="new-folder"]').disabled], [['New folder', 'Refresh'], true], 'the read-only root: nothing can be made there');
  await close();
  // A row of the time-lapses card.
  await until(() => last('cmd', 'timelapses'), 'time-lapses asked for');
  await reply(last('cmd', 'timelapses'), {supported: true, videos: [{path: 'timelapse/v.mp4', file: 'v.mp4', name: 'v', size: 1000, modified: 1794842000, cover: null}]});
  const tl = () => q('[data-timelapse="timelapse/v.mp4"]');
  await until(tl, 'a time-lapse row');
  menuAt(tl());
  await until(() => q('.oui-menu'), 'its menu');
  eq(items(), ['Save', 'Delete'], 'what its buttons do');
  await click(q('.oui-menu [data-menu="save"]'));
  eq(last('cmd', 'download').args, {path: 'timelapse/v.mp4'}, 'Save from the menu');
  await reply(last('cmd', 'download'), '/tmp/v.mp4');
  menuAt(tl());
  await until(() => q('.oui-menu'));
  await click(q('.oui-menu [data-menu="delete"]'));
  await until(dialogOpen, 'Delete asks first');
  await no();
  eq(cmds('timelapse_delete'), [], 'Go back deletes nothing');
`);

test('files: a folder dragged in the tree goes into another folder; itself, inside itself and where it is are refused', `
  ${FILES_OPEN}
  await click(byTest('files-refresh'));
  await again(['gcodes', 'gcodes/Spares', 'gcodes/sub', 'gcodes/sub/deep'], ${JSON.stringify(ABC)});
  await click(q('[data-folder="gcodes/sub"] .oui-files-twisty'));
  assert(folderEl('gcodes/sub/deep'), 'the folder inside is shown');
  await mdown(folderEl('gcodes/sub')); await mmove(folderEl('gcodes/Spares'));
  eq(text(q('.oui-files-ghost .oui-truncate')), 'sub', 'the folder follows the pointer');
  assert(folderEl('gcodes/sub').hasAttribute('data-dragged'), 'and dims in the tree');
  eq(qa('[data-refused]').map(f => f.dataset.folder).sort(), ['camera', 'gcodes', 'gcodes/sub', 'gcodes/sub/deep'], 'itself, inside itself, where it is and another root are refused');
  eq(qa('[data-drop]').map(f => f.dataset.folder), ['gcodes/Spares'], 'the folder under the pointer is marked');
  await mmove(folderEl('gcodes/sub/deep')); await mup(folderEl('gcodes/sub/deep'));
  await until(() => !q('.oui-files-ghost'), 'dropped inside itself: back');
  eq(cmds('move'), [], 'nothing moved');
  eq(last('cmd', 'files').args.path, 'gcodes', 'and the release is not a click that opens the folder');
  await mdown(folderEl('gcodes/sub')); await mmove(folderEl('gcodes/Spares')); await press('Escape');
  await until(() => !q('.oui-files-ghost'), 'Escape ends it'); await mup(folderEl('gcodes/Spares'));
  eq(cmds('move'), [], 'still nothing');
  await mdown(folderEl('gcodes/sub')); await mmove(folderEl('gcodes/Spares')); await mup(folderEl('gcodes/Spares'));
  await until(() => last('cmd', 'move'), 'the drop moves it');
  eq(last('cmd', 'move').args, {path: 'gcodes/sub', folder: 'gcodes/Spares'}, 'the folder, whole, into the one it was dropped on');
  await reply(last('cmd', 'move'), {path: 'gcodes/Spares/sub'});
  await again(['gcodes', 'gcodes/Spares', 'gcodes/Spares/sub', 'gcodes/Spares/sub/deep'], ${JSON.stringify(ABC)});
  assert(!folderEl('gcodes/sub'), 'gone from where it was');
  await click(q('[data-folder="gcodes/Spares"] .oui-files-twisty'));
  assert(folderEl('gcodes/Spares/sub'), 'inside the folder it was dropped on');
  // Back to the root: a root takes a folder dropped on it.
  await mdown(folderEl('gcodes/Spares/sub')); await mmove(folderEl('gcodes'));
  eq(qa('[data-drop]').map(f => f.dataset.folder), ['gcodes'], 'the root takes it');
  await mup(folderEl('gcodes'));
  await until(() => cmds('move').length === 2);
  eq(last('cmd', 'move').args, {path: 'gcodes/Spares/sub', folder: 'gcodes'}, 'to the top');
  await reply(last('cmd', 'move'), {path: 'gcodes/sub'});
  await again(['gcodes', 'gcodes/Spares', 'gcodes/sub', 'gcodes/sub/deep'], ${JSON.stringify(ABC)});
  // Files still drop on folders of the tree.
  await mdown(row('a')); await mmove(folderEl('gcodes/Spares')); await mup(folderEl('gcodes/Spares'));
  await until(() => cmds('move').length === 3);
  eq(last('cmd', 'move').args, {path: 'gcodes/a.gcode', folder: 'gcodes/Spares'}, 'a file onto a folder');
`);

test('files: a card shows its name on two lines at most, broken between words, with the extension under it', `
  ${FILES_OPEN}
  const long = 'CHROMA_V8_50_slots_pull_tray_PLA_84.4g_2h52m_with_a_very_long_tail_name.gcode';
  await click(byTest('files-refresh'));
  await again(TREE, {...${JSON.stringify(ABC)}, files: [{name: 'cable_clip_x10.gcode', size: 2e6, modified: 2}, {name: long, size: 3e6, modified: 1}]});
  await click(q('[data-files-view="grid"]'));
  const card = n => q('.oui-files-card[data-file="gcodes/' + n + '"]');
  const name = n => q('.oui-files-cardname', card(n));
  eq([name('cable_clip_x10.gcode').textContent.replace(/\\u200b/g, ''), text(q('.oui-files-cardmeta', card('cable_clip_x10.gcode')))], ['cable_clip_x10', '.gcode · 2 MB'], 'the name, then the extension and the size');
  eq(card(long).getAttribute('title'), long, 'the whole name in the tooltip');
  const lines = el => Math.round(el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight));
  assert(lines(name(long)) <= 2 && name(long).scrollHeight > name(long).clientHeight, 'a long name is cut at two lines: ' + lines(name(long)));
  // Every line of a short name ends at a separator, never inside a word.
  const range = document.createRange(), node = name('cable_clip_x10.gcode').firstChild;
  const tops = []; for (let i = 0; i < node.length; i++) { range.setStart(node, i); range.setEnd(node, i + 1); tops.push(Math.round(range.getBoundingClientRect().top)); }
  const chars = [...node.textContent];
  for (let i = 1; i < tops.length; i++) if (tops[i] !== tops[i - 1]) assert(/[\\u200b_]/.test(chars[i - 1]), 'a line ends inside a word at ' + i + ': ' + node.textContent);
  await click(q('[data-files-view="list"]'));
`);

test('files: Portuguese delete warning identifies the selected items', `
  ${FILES_OPEN}
  await tick(row('a')); await click(btn('Excluir', bar())); await until(dialogOpen);
  assert(dialogText().includes('a.gcode') && dialogText().includes('itens da impressora'), 'names what is being removed');
  await click(q('[data-dlg="cancel"]', dialogEl())); await until(() => !dialogOpen());
  eq(cmds('delete'), [], 'cancel keeps the file');
`, { lang: 'pt-BR' });

test('files: Delete asks once, with the names; the camera folder is read only and says why', `
  ${FILES_OPEN}
  await tick(row('a'));
  await tick(row('b'));
  eq(picked(), ['a.gcode', 'b.gcode'], 'Ctrl-click adds one');
  const del = btn('Delete', bar());
  assert(del.classList.contains('oui-btn-danger') && del.classList.contains('oui-btn-outlined'), 'Delete is a red outline in the page');
  await click(del);
  await until(dialogOpen, 'asks first');
  assert(dialogText().includes('Delete 2 files?') && dialogText().includes('a.gcode') && dialogText().includes('b.gcode') && dialogText().includes('can’t be undone'), 'the count and the names: ' + dialogText());
  const confirm = q('[data-dlg="confirm"]', dialogEl());
  assert(confirm.classList.contains('oui-btn-danger') && !confirm.classList.contains('oui-btn-outlined'), 'the solid red is the confirmation');
  await click(q('[data-dlg="cancel"]', dialogEl()));
  await until(() => !dialogOpen(), 'left');
  eq([cmds('delete').length, picked().length], [0, 2], 'Go back deletes nothing and keeps the selection');
  await click(btn('Delete', bar()));
  await until(dialogOpen);
  await click(q('[data-dlg="confirm"]', dialogEl()));
  await until(() => cmds('delete').length === 1, 'the first delete sent');
  await until(() => !dialogOpen(), 'the question closes');
  eq(cmds('delete')[0].args, {path: 'gcodes/a.gcode'}, 'a file, not a folder');
  await reply(cmds('delete')[0], true);
  assert(!dialogOpen(), 'no second question from the page');
  await until(() => cmds('delete').length === 2);
  eq(cmds('delete')[1].args, {path: 'gcodes/b.gcode'}, 'then the other');
  await reply(cmds('delete')[1], true);
  await until(() => toasts().includes('2 files deleted.'), 'one message: ' + toasts());
  assert(document.activeElement && document.activeElement.dataset.file === 'gcodes/b.gcode', 'the question closed before the printer answered: the keyboard is back on a row that is about to go');
  await again(TREE, {...${JSON.stringify(ABC)}, files: ${JSON.stringify(ABC.files.slice(2))}});
  await until(() => document.activeElement && document.activeElement.dataset.file === 'gcodes/c.gcode', 'the keyboard stays in the list, on the row that is left');
  // Enter on a row is the page's main action for it: Print, which asks first.
  await post({type: 'status', data: VIEW()});   // Print waits for the printer's status (U1-059)
  await click(row('c'));
  assert(btn('Print c.gcode') && !btn('Print c.gcode').classList.contains('oui-btn-secondary'), 'Print is the one primary action');
  row('c').focus();
  await press('Enter');
  await until(dialogOpen, 'Enter prints, and asks');
  assert(dialogText().includes('c.gcode') && dialogText().includes('Bench U1'), dialogText());
  assert(dialogText().includes('not your print setup choices') && dialogText().includes('does not report Auto bed leveling') && !dialogText().includes('stay as last set'),
    'no promise that print options apply; an unreported value is unknown, not a default: ' + dialogText());
  eq(text(q('[data-dlg="extra"]', dialogEl())), 'Printer print options', 'the way to change it, beside Start print and Go back');
  await no();
  eq(cmds('print_file'), [], 'Go back prints nothing');
  // A busy U1: the button, the menu item and Enter follow one rule, and nothing asks first (U1-059).
  await post({type: 'status', data: VIEW({busy: true, state: 'printing'})});
  assert(btn('Print c.gcode').disabled && btn('Print c.gcode').getAttribute('aria-describedby') === 'heads-why', 'Print off, pointing at the reason');
  row('c').focus();
  await press('Enter');
  await settle();
  assert(!dialogOpen(), 'Enter on a busy U1 asks nothing');
  eq(cmds('print_file'), [], 'nor prints');
  await post({type: 'status', data: VIEW()});
  await click(folderEl('camera'));
  eq(last('cmd', 'files').args.path, 'camera', 'the other root');
  await reply(last('cmd', 'files'), {path: 'camera', dirs: [], files: [{name: 'shot.jpg', size: 2000, modified: 9}]});
  await tick(q('[data-file="camera/shot.jpg"]'));
  assert(q('#files-ro') && text(q('#files-ro')) === 'Read only', 'says it is read only, once');
  assert(btn('Delete', bar()).disabled && btn('Delete', bar()).getAttribute('aria-describedby') === 'files-ro', 'Delete off, pointing at the reason');
  assert(q('.oui-files-move').classList.contains('oui-disabled') && !q('[data-files-mkdir]') && !byTest('folder-delete'), 'Move off; no folder is made, renamed or deleted here');
  await mdown(q('[data-file="camera/shot.jpg"]')); await mmove(folderEl('gcodes/sub'));
  assert(!q('.oui-files-ghost') && !q('[data-drop]'), 'nothing to drag'); await mup(folderEl('gcodes/sub'));
  eq(cmds('move'), [], 'and nothing moved');
  assert(btn('Save shot.jpg') && !btn('Print shot.jpg') && !btn('Rename shot.jpg'), 'a picture can be saved, not printed or renamed');
  await click(btn('Save shot.jpg'));
  eq(last('cmd', 'download').args, {path: 'camera/shot.jpg'}, 'saved from its own root');
`);

test('files: newest first; a read that fails says so, keeps the tree and reads again on Try again', `
  await connect();
  await tab('files');
  await trees();
  await until(() => last('cmd', 'files'));
  await fail(last('cmd', 'files'), 'the U1 did not answer in 5 s');
  assert(text(byTest('files')).includes('Couldn’t read the file list') && text(byTest('files')).includes('did not answer'), 'what failed and why: ' + text(byTest('files')));
  assert(q('[data-folder="gcodes/sub"]') && !q('.oui-files-row'), 'the folders stay; no rows are made up');
  await click(q('[data-files-retry]'));
  await trees();
  await until(() => cmds('files').length === 2, 'read again');
  await reply(last('cmd', 'files'), {path: 'gcodes', dirs: [], files: [{name: 'old.gcode', modified: 1}, {name: 'new.gcode', modified: 9}, {name: 'mid.gcode', modified: 5}]});
  const rows = () => qa('.oui-files-row').map(r => r.dataset.file.split('/').pop());
  eq(rows(), ['new.gcode', 'mid.gcode', 'old.gcode'], 'newest first, as the printer lists them');
  await click(q('.oui-files-sort'));
  eq(rows(), ['mid.gcode', 'new.gcode', 'old.gcode'], 'any column can still be sorted');
  // a camera root the firmware does not share is still listed: opening it says what is wrong
  await click(byTest('files-refresh'));
  const walks = cmds('folders').slice(-2);
  await reply(walks.find(m => m.args.root === 'gcodes'), ['gcodes']);
  await fail(walks.find(m => m.args.root === 'camera'), 'no such root');
  await until(() => cmds('files').length === 3);
  await reply(last('cmd', 'files'), {path: 'gcodes', dirs: [], files: []});
  assert(q('[data-folder="camera"]') && !alerts(), 'a root that cannot be walked stays in the tree, without an error');
`);

// A narrow tab: the folders go above the list and the open file's details under it. The list keeps its rows.
for (const size of [[420, 900], [600, 720]]) test(`files: at ${size.join('x')} the rows stay in sight with a file's details open`, `
  ${FILES_OPEN}
  await tick(row('b'));
  await until(() => btn('Print b.gcode'), 'the details of the file are open');
  await settle();
  const box = sel => q(sel).getBoundingClientRect();
  const rows = box('.oui-files-scroll'), tools = box('.oui-files-toolbar'), bulk = box('.oui-files-bar'), detail = box('.oui-files-detail'), all = box('.oui-files-grid');
  assert(rows.height >= 110, 'room for the column heads and at least two rows: ' + rows.height);
  for (const n of ['a', 'b']) { const r = row(n).getBoundingClientRect(); assert(r.top >= rows.top - 1 && r.bottom <= rows.bottom + 1, n + '.gcode is in sight: ' + r.top + '..' + r.bottom + ' in ' + rows.top + '..' + rows.bottom); }
  assert(tools.bottom <= bulk.top + 1 && box('#files-filter').bottom <= tools.bottom + 1, 'the path, New folder and the filter keep their own lines: ' + tools.bottom + ' / ' + bulk.top);
  assert(bulk.bottom <= rows.top + 1 && box('.oui-files-bar .oui-btn-danger').bottom <= bulk.bottom + 1, 'Move to and Delete are whole, over the rows');
  assert(detail.top >= rows.bottom - 1, 'the details sit under the list: ' + detail.top + ' / ' + rows.bottom);
  eq(nestedScrolls(), [], 'stacked, the browser takes its content height: the page is the one scroller');
  assert(document.documentElement.scrollWidth <= innerWidth, 'no sideways scrolling');
`, { size });

test('files: a new folder, and the open folder renamed, moved and deleted', `
  ${FILES_OPEN}
  // New folder, as in Finder: a folder at the top of the list with its name selected; a click elsewhere commits.
  const field = () => q('[data-files-newname]');
  assert(!q('[data-files-mkdir]').classList.contains('oui-btn-text'), 'New folder reads as a button');
  await mouse(q('[data-files-mkdir]'));
  await until(() => document.activeElement === field(), 'the name field');
  eq([field().value, field().value.slice(field().selectionStart, field().selectionEnd), !!field().closest('.oui-files-table .oui-files-newrow')], ['New folder', 'New folder', true], 'at the top of the list, the name selected');
  await type(field(), 'SUB'); await press('Enter');
  assert(field() && text(q('.oui-files-nameerror')) === 'This folder already has one with that name.' && field().getAttribute('aria-invalid') === 'true', 'a name its sibling has is refused: ' + text(q('.oui-files-nameerror')));
  await type(field(), 'a/b'); await mouse(q('.oui-files-detail'));
  eq([!!field(), text(q('.oui-files-nameerror'))], [true, 'A name can’t contain / or be . or ..'], 'a click elsewhere with a bad name says why and keeps the field');
  await type(field(), ''); await press('Enter');
  eq(text(q('.oui-files-nameerror')), 'Type a name.', 'an empty name is refused');
  await press('Escape');
  await until(() => !field(), 'Escape leaves');
  eq(cmds('mkdir'), [], 'nothing sent for a refused name or Escape');
  await mouse(q('[data-files-mkdir]'));
  await until(() => document.activeElement === field());
  await type(field(), 'Spares');
  await mouse(q('.oui-files-detail'));
  await until(() => last('cmd', 'mkdir'), 'a click elsewhere commits');
  eq(last('cmd', 'mkdir').args, {path: 'gcodes/Spares'}, 'in the open folder');
  await reply(last('cmd', 'mkdir'), {item: {path: 'Spares', root: 'gcodes'}, action: 'create_dir'});
  await until(() => toasts().includes('Folder created'), 'said: ' + toasts());
  await again(['gcodes', 'gcodes/Spares', ...TREE.slice(1)], {path: 'gcodes/Spares', dirs: [], files: []});
  eq(last('cmd', 'files').args.path, 'gcodes/Spares', 'the new folder is opened');
  eq(folderEl('gcodes/Spares').getAttribute('aria-selected'), 'true', 'and marked in the tree');
  // A refusal from the printer is shown under the field, which stays open with the name.
  await mouse(q('[data-files-mkdir]'));
  await until(() => document.activeElement === field());
  await type(field(), 'bad#name'); await press('Enter');
  await until(() => cmds('mkdir').length === 2);
  await fail(last('cmd', 'mkdir'), "folder names use letters, digits, spaces, '-', '_' and '.'");
  await until(() => text(q('.oui-files-nameerror')).includes('folder names use'), 'the reason, under the field: ' + text(q('.oui-files-nameerror')));
  eq(field().value, 'bad#name', 'the name is kept to fix');
  await press('Escape');
  // The new folder takes files like any other: drag one there.
  await click(folderEl('gcodes'));
  listed = last('cmd', 'files').id;
  await reply(last('cmd', 'files'), ${JSON.stringify(ABC)});
  await mdown(row('a')); await mmove(folderEl('gcodes/Spares'));
  eq(qa('[data-drop]').map(f => f.dataset.folder), ['gcodes/Spares'], 'a place to drop');
  await mup(folderEl('gcodes/Spares'));
  eq(last('cmd', 'move').args, {path: 'gcodes/a.gcode', folder: 'gcodes/Spares'}, 'moved into the new folder');
  await reply(last('cmd', 'move'), {path: 'gcodes/Spares/a.gcode'});
  await again(['gcodes', 'gcodes/Spares', ...TREE.slice(1)], {...${JSON.stringify(ABC)}, files: ${JSON.stringify(ABC.files.slice(1))}});
  // A folder's context menu in the tree: New folder there, named in the tree.
  const menuAt = el => el.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: centre(el)[0], clientY: centre(el)[1]}));
  menuAt(folderEl('gcodes/sub'));
  await until(() => q('.oui-menu [role=menuitem]'), 'a menu');
  eq(qa('.oui-menu [role=menuitem]').map(text), ['New folder', 'Rename', 'Move to…', 'Delete', 'Refresh'], 'what can be done with a folder');
  eq(document.activeElement, q('.oui-menu [role=menuitem]'), 'the first item has focus');
  await press('Escape');
  await until(() => !q('.oui-menu'), 'Escape closes it');
  menuAt(folderEl('gcodes'));
  await until(() => q('.oui-menu'));
  eq(qa('.oui-menu [role=menuitem]').map(text), ['New folder', 'Refresh'], 'a root is never renamed, moved or deleted');
  await press('Escape');
  menuAt(folderEl('gcodes/sub'));
  await until(() => q('.oui-menu'));
  await mouse(q('.oui-menu [role=menuitem]'));
  await until(() => field() && document.activeElement === field(), 'the name field');
  eq(field().closest('[role=treeitem]').previousElementSibling.dataset.folder, 'gcodes/sub', 'in the tree, under that folder');
  await type(field(), 'inner'); await press('Enter');
  await until(() => cmds('mkdir').length === 3);
  eq(last('cmd', 'mkdir').args, {path: 'gcodes/sub/inner'}, 'in the folder of the menu');
  await reply(last('cmd', 'mkdir'), {item: {path: 'sub/inner', root: 'gcodes'}, action: 'create_dir'});
  await again(['gcodes', 'gcodes/Spares', 'gcodes/sub', 'gcodes/sub/inner', 'gcodes/sub/deep'], {path: 'gcodes/sub/inner', dirs: [], files: []});
  await click(folderEl('gcodes/sub'));
  listed = last('cmd', 'files').id;
  await reply(last('cmd', 'files'), {path: 'gcodes/sub', dirs: [{name: 'deep'}, {name: 'inner'}], files: []});
  assert(text(byTest('files')).includes('No files in this folder'), 'an empty folder says so');
  // The open folder's own buttons beside the path: move (a question with the folders it can go to), rename in place, delete.
  await click(byTest('folder-move'));
  await until(() => q('[data-files-moveto]'), 'asks where');
  await pick(q('[data-files-moveto]'), 'Print files / Spares');
  await click(q('[data-dlg="confirm"]'));
  eq(last('cmd', 'move').args, {path: 'gcodes/sub', folder: 'gcodes/Spares'}, 'the folder moves whole');
  await reply(last('cmd', 'move'), {path: 'gcodes/Spares/sub'});
  await again(['gcodes', 'gcodes/Spares', 'gcodes/Spares/sub', 'gcodes/Spares/sub/deep', 'gcodes/Spares/sub/inner'], {path: 'gcodes/Spares/sub', dirs: [{name: 'deep'}], files: []});
  eq(last('cmd', 'files').args.path, 'gcodes/Spares/sub', 'the page follows it');
  eq(folderEl('gcodes/Spares/sub').getAttribute('aria-selected'), 'true', 'open and marked where it is now');
  assert(!folderEl('gcodes/sub'), 'gone from where it was');
  await click(byTest('folder-rename'));
  await until(() => document.activeElement === field(), 'the name opens in the tree');
  assert(field().closest('[data-folder="gcodes/Spares/sub"]'), 'in its own row');
  await type(field(), 'old'); await mouse(q('.oui-files-detail'));
  await until(() => last('cmd', 'rename'), 'a click elsewhere commits');
  eq(last('cmd', 'rename').args, {path: 'gcodes/Spares/sub', name: 'old'}, 'renamed where it is');
  await reply(last('cmd', 'rename'), {path: 'gcodes/Spares/old'});
  await again(['gcodes', 'gcodes/Spares', 'gcodes/Spares/old'], {path: 'gcodes/Spares/old', dirs: [], files: []});
  eq(last('cmd', 'files').args.path, 'gcodes/Spares/old', 'the page follows the new name');
  const del = byTest('folder-delete');
  assert(del.classList.contains('oui-btn-danger') && del.classList.contains('oui-btn-text'), 'deleting a folder is red, an icon like its neighbours');
  await click(del);
  await until(dialogOpen);
  assert(dialogText().includes('old') && dialogText().includes('everything in it'), 'asks, naming the folder and what goes with it: ' + dialogText());
  await click(q('[data-dlg="cancel"]', dialogEl()));
  await until(() => !dialogOpen());
  eq(cmds('delete'), [], 'Keep deletes nothing');
  menuAt(folderEl('gcodes/Spares/old'));
  await until(() => q('.oui-menu'));
  await click(qa('.oui-menu [role=menuitem]').find(b => text(b) === 'Delete'));
  await until(dialogOpen, 'the menu asks too');
  await click(q('[data-dlg="confirm"]', dialogEl()));
  await until(() => last('cmd', 'delete'));
  eq(last('cmd', 'delete').args, {path: 'gcodes/Spares/old', is_dir: true}, 'the folder and what is in it');
  await reply(last('cmd', 'delete'), true);
  await again(['gcodes', 'gcodes/Spares'], {path: 'gcodes/Spares', dirs: [], files: []});
  eq(last('cmd', 'files').args.path, 'gcodes/Spares', 'back in the folder above');
  assert(!folderEl('gcodes/Spares/old'), 'and out of the tree');
`);

// ------------------------------------------------------------------ 0.11.0: time-lapses
const PIXEL = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==';
const TL = {supported: true, videos: [
  {path: 'timelapse/benchy_20261116130921.mp4', file: 'benchy_20261116130921.mp4', name: 'benchy', size: 375588, modified: 1794842000, cover: 'timelapse/benchy_20261116130921_cover.jpg'},
  {path: 'timelapse/vase_20261115080000.mp4', file: 'vase_20261115080000.mp4', name: 'vase', size: 2400000, modified: 1794760000, cover: 'timelapse/vase_20261115080000.jpg'},
  {path: 'timelapse/no cover.mp4', file: 'no cover.mp4', name: 'no cover', size: 1000, modified: null, cover: null}]};
const TL_OPEN = `
  await connect();
  await tab('files');
  await until(() => last('cmd', 'timelapses'), 'time-lapses asked for');
  const panel = byTest('timelapses');
  const row = file => q('[data-timelapse="timelapse/' + file + '"]', panel);
`;

test('files: replacing a file discards its preview, including late pictures, and keeps unrelated pictures', `
  ${FILES_OPEN}
  await click(q('[data-files-view="grid"]'));
  const rows = [
    {name: 'a.gcode', thumb: '.thumbs/a.png', modified: 100, size: 500},
    {name: 'b.gcode', thumb: '.thumbs/b.png', modified: 80, size: 250},
  ];
  const refresh = async (files = rows) => {
    await tab('dash'); await tab('files');
    await again(TREE, {...${JSON.stringify(ABC)}, files});
  };
  const shots = n => cmds('thumbnail').filter(m => m.args.path === 'gcodes/' + n + '.gcode');
  const img = n => q('img', row(n));
  await refresh();
  await until(() => shots('a').length && shots('b').length);
  for (const shot of cmds('thumbnail')) await reply(shot, ${JSON.stringify(PIXEL)});
  await until(() => img('a') && img('b'), 'both previews shown');
  rows[0].modified++;
  await refresh();
  assert(!img('a') && img('b'), 'only the modified file loses its old preview');
  await until(() => shots('a').length === 2, 'a new preview requested');
  const late = shots('a')[1];
  rows[0].thumb = '.thumbs/new.png';
  await refresh();
  await reply(late, ${JSON.stringify(PIXEL)});
  assert(!img('a'), 'the earlier reply cannot supply the replacement');
  await until(() => shots('a').some(m => m.args.thumb === '.thumbs/new.png'), 'replacement thumb requested');
  await reply(shots('a').at(-1), ${JSON.stringify(PIXEL)});
  await until(() => img('a'));
  rows[0].size++;
  await refresh();
  assert(!img('a'), 'a size change also invalidates the preview');
  await until(() => shots('a').length === 4, 'preview after resizing');
  await reply(shots('a').at(-1), ${JSON.stringify(PIXEL)});
  await until(() => img('a'));
  eq(shots('b').length, 1, 'the unchanged file is still cached');
  await refresh(rows.slice(0, 1));
  await refresh();
  assert(!img('b'), 're-adding a removed file must fetch a new preview');
  await until(() => shots('b').length === 2, 'request a fresh preview for a removed and re-added file');
`);

test('time-lapses: a context menu cannot follow a printer change', `
  ${TL_OPEN}
  await reply(last('cmd', 'timelapses'), ${JSON.stringify(TL)});
  row('benchy_20261116130921.mp4').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 30, clientY: 40}));
  await until(() => q('.oui-menu [role=menuitem]'));
  await post({type: 'selection_changed'});
  await connect('stock', 2);
  assert(!q('.oui-menu [role=menuitem]'), 'no actions from the previous printer');
`);

test('time-lapses: one row per video with its cover; saving says where the file went', `
  ${TL_OPEN}
  eq([last('cmd', 'timelapses').args, last('cmd', 'timelapses').gen], [{}, 1], 'asked for the selected printer');
  assert(text(panel).includes('Listing time-lapses'), 'loading is said');
  await reply(last('cmd', 'timelapses'), ${JSON.stringify(TL)});
  eq(qa('.tl-name', panel).map(text), ['benchy', 'vase', 'no cover'], 'print names, in the order the plugin gave');
  assert(!text(row('benchy_20261116130921.mp4')).includes('benchy_20261116130921.mp4') && text(row('benchy_20261116130921.mp4')).includes('376 kB'), 'F4: print name and size, no raw file name on screen: ' + text(row('benchy_20261116130921.mp4')));
  eq(q('[title]', row('benchy_20261116130921.mp4')).title, 'benchy_20261116130921.mp4', 'F4: the file name stays as the row’s title');
  assert(text(panel).includes('3 videos'), 'count in the header');
  eq(text(q('#timelapses-h')), 'Time-lapses', 'its own titled section');
  eq(panel.getAttribute('aria-labelledby'), 'timelapses-h', 'labelled by its title');
  await until(() => cmds('timelapse_cover').length === 2, 'covers asked for');
  eq(cmds('timelapse_cover').map(m => m.args), [{path: 'timelapse/benchy_20261116130921_cover.jpg'}, {path: 'timelapse/vase_20261115080000.jpg'}], 'only the videos that have a picture');
  await trees();
  await until(() => last('cmd', 'files'), 'print files asked for');
  await reply(last('cmd', 'files'), ${JSON.stringify(FILES)});
  await click(byTest('files-refresh'));
  await reply(cmds('timelapse_cover')[0], ${JSON.stringify(PIXEL)});
  await until(() => q('.tl-cover img', row('benchy_20261116130921.mp4')), 'cover shown, although the print files were listed again meanwhile');
  eq(q('.tl-cover img', row('benchy_20261116130921.mp4')).getAttribute('alt'), '', 'decorative: the name is next to it');
  assert(!q('img', row('no cover.mp4')) && q('.tl-cover svg', row('no cover.mp4')), 'an icon where there is no cover');
  await fail(cmds('timelapse_cover')[1], 'printer response too large');
  assert(!q('img', row('vase_20261115080000.mp4')) && !alerts(), 'a cover that fails is an icon, not an error');
  eq(cmds('thumbnail'), [], 'covers never use the print-file thumbnails');
  const save = btn('Save the time-lapse benchy_20261116130921.mp4');
  eq(text(save), 'Save', 'same word as the file list');
  save.click(); save.click(); await settle();
  eq(cmds('download').map(m => [m.args, m.gen]), [[{path: 'timelapse/benchy_20261116130921.mp4'}, 1]], 'one download, from the writable root');
  assert(btn('Delete the time-lapse benchy_20261116130921.mp4').disabled, 'no delete while that video is being saved');
  assert(!btn('Delete the time-lapse vase_20261115080000.mp4').disabled && !btn('Save the time-lapse vase_20261115080000.mp4').disabled, 'the other rows stay usable');
  await reply(last('cmd', 'download'), '/example/user/Downloads/u1control/benchy_20261116130921.mp4');
  await until(() => toasts().includes('Saved to /example/user/Downloads/u1control/benchy_20261116130921.mp4'), 'says where it was saved');
  assert(!btn('Delete the time-lapse benchy_20261116130921.mp4').disabled, 'delete is back');
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  assert(!btn('Save the time-lapse vase_20261115080000.mp4').disabled && !btn('Delete the time-lapse vase_20261115080000.mp4').disabled, 'saving and deleting stay on while printing');
`);

test('time-lapses: delete asks first, names both answers, takes the video and keeps the keyboard in the list', `
  ${TL_OPEN}
  await reply(last('cmd', 'timelapses'), ${JSON.stringify(TL)});
  const del = btn('Delete the time-lapse benchy_20261116130921.mp4');
  del.focus();
  await click(del);
  assert(dialogOpen() && dialogText().includes('benchy_20261116130921.mp4') && dialogText().includes('cover pictures'), 'says what goes: ' + dialogText());
  assert(btn('Delete', dialogEl()) && btn('Go back', dialogEl()), 'both answers named');
  await until(() => document.activeElement === q('[data-dlg="no"]'), 'focus starts on the way back');
  await no();
  eq(cmds('timelapse_delete'), [], 'cancel deletes nothing');
  await until(() => document.activeElement === del, 'focus returns to Delete');
  await click(del);
  await yes();
  eq(cmds('timelapse_delete').map(m => [m.args, m.gen]), [[{path: 'timelapse/benchy_20261116130921.mp4'}, 1]], 'only the video is named; the plugin pairs the pictures');
  assert(btn('Save the time-lapse benchy_20261116130921.mp4').disabled, 'no save while that video is being deleted');
  const listed = cmds('timelapses').length;
  await reply(last('cmd', 'timelapse_delete'), {deleted: ['timelapse/benchy_20261116130921_cover.jpg', 'timelapse/benchy_20261116130921.mp4']});
  await until(() => cmds('timelapses').length > listed, 'listed again after the delete');
  await reply(last('cmd', 'timelapses'), ${JSON.stringify({ ...TL, videos: TL.videos.slice(1) })});
  eq(qa('[data-timelapse]', panel).map(r => r.dataset.timelapse), ['timelapse/vase_20261115080000.mp4', 'timelapse/no cover.mp4'], 'the row is gone');
  assert(text(panel).includes('2 videos'), 'count follows');
  await until(() => document.activeElement === q('[data-timelapse="timelapse/vase_20261115080000.mp4"] .tl-del', panel), 'focus goes to the next video’s Delete, not to the top of the page');
  assert(toasts().includes('Deleted'), 'success is said');
  btn('Delete the time-lapse no cover.mp4').focus();
  await click(btn('Delete the time-lapse no cover.mp4'));
  await yes();
  const again = cmds('timelapses').length;
  await fail(last('cmd', 'timelapse_delete'), 'printer said: delete failed');
  assert(alerts().includes('Delete time-lapse failed: printer said: delete failed'), 'the failure is shown: ' + alerts());
  await until(() => cmds('timelapses').length > again, 'listed again after a failure too');
  await reply(last('cmd', 'timelapses'), ${JSON.stringify({ ...TL, videos: TL.videos.slice(1) })});
  assert(row('no cover.mp4'), 'the video is still there to try again');
  await until(() => document.activeElement === btn('Delete the time-lapse no cover.mp4'), 'focus is back on its Delete');
`);

test('time-lapses: no printer, empty, error with a way out, firmware without the folder, another printer', `
  await until(() => last('hello'), 'hello sent');
  await tab('files');
  const panel = byTest('timelapses');
  assert(text(panel).includes('Connect to a U1 to see its time-lapses.'), 'no printer yet: ' + text(panel));
  assert(!byTest('tl-refresh') && byTest('files-refresh').disabled, 'F3: one Refresh for the page, and nothing to refresh without a printer');
  eq(cmds('timelapses'), [], 'nothing asked without a printer');
  await connect();
  await until(() => last('cmd', 'timelapses'), 'asked once connected');
  await reply(last('cmd', 'timelapses'), {supported: true, videos: []});
  assert(text(panel).includes('No time-lapses yet.') && !q('table', panel), 'empty state: ' + text(panel));
  await click(byTest('files-refresh'));
  eq(cmds('timelapses').length, 2, 'the page Refresh asks for the time-lapses again too');
  assert(q('[aria-busy="true"]', panel) || q('.oui-btn-loading', panel), 'busy while it waits');
  await fail(last('cmd', 'timelapses'), 'printer said: boom');
  eq(text(q('[role=alert]', panel)).includes('Couldn’t list the time-lapses: printer said: boom'), true, 'the error is announced in the section: ' + text(panel));
  await click(btn('Try again', panel));
  await reply(last('cmd', 'timelapses'), {supported: false, videos: []});
  assert(text(panel).includes('This printer shares no time-lapse folder.') && !q('[role=alert]', panel), 'a firmware without the folder is said, not shown as an error');
  await click(byTest('files-refresh'));
  await reply(last('cmd', 'timelapses'), ${JSON.stringify(TL)});
  eq(qa('[data-timelapse]', panel).length, 3, 'listed');
  const before = cmds('timelapses').length;
  await post({type: 'selection_changed'});
  eq(qa('[data-timelapse]', panel).length, 0, "the other printer's videos are never shown");
  await connect('stock', 2);
  await until(() => cmds('timelapses').length > before, 'asked from the new printer');
  eq(last('cmd', 'timelapses').gen, 2, 'for its generation');
  const late = last('cmd', 'timelapses');
  await tab('dash');
  await post({type: 'selection_changed'});
  await connect('stock', 3);
  await reply(late, ${JSON.stringify(TL)});
  await tab('files');
  eq(qa('[data-timelapse]', panel).length, 0, 'an answer that was on its way for the previous printer is dropped');
  eq(last('cmd', 'timelapses').gen, 3, 'and the list is asked from the printer now selected');
`);

test('time-lapses: Portuguese, including the delete question', `
  ${TL_OPEN}
  await reply(last('cmd', 'timelapses'), ${JSON.stringify(TL)});
  eq(text(q('#timelapses-h')), 'Timelapses', 'title');
  assert(text(panel).includes('3 vídeos') && text(panel).includes('Gravado em'), 'header and columns: ' + text(panel));
  await click(btn('Excluir o timelapse vase_20261115080000.mp4'));
  assert(dialogText().includes('Excluir o timelapse vase_20261115080000.mp4 e as imagens de capa dele da impressora?'), dialogText());
  assert(btn('Excluir', dialogEl()) && btn('Voltar', dialogEl()), 'both answers in pt-BR');
  await no();
  eq(cmds('timelapse_delete'), [], 'nothing deleted');
`, { lang: 'pt_BR' });

test('camera: save the picture on screen', `
  await connect();
  await post({type: 'status', data: VIEW()});
  eq(byTest('cam-save'), null, 'no button while the camera is off');
  const box = () => { const r = q('.oui-camera').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; };
  const off = box();
  assert(text(q('.oui-camera')).includes('Camera off') && Math.abs(off[0] / off[1] - 16 / 9) < 0.02, 'off: one sentence in the 16:9 box: ' + off);
  await click(byTest('camera'));
  eq(byTest('cam-save'), null, 'no button before the first picture');
  eq([box(), text(q('.oui-camera'))], [off, 'Starting the camera…'], 'starting: the same box, saying so');
  assert(!sent().some(m => m.type === 'frame_ack'), 'nothing acknowledged before a picture is shown');
  await post({type: 'frame', image: ${JSON.stringify(PIXEL)}});
  await until(() => last('frame_ack'), 'the picture on screen is acknowledged, so the plugin sends the next one');
  eq(box(), off, 'turning the camera on does not move the page');
  assert(text(q('.oui-camera-overlay')).includes('Live'), 'live is said over the picture');
  await post({type: 'frame', image: 'data:image/jpeg;base64,/9j/'});
  await click(byTest('cam-save'));
  const cmd = last('cmd', 'snapshot');
  eq(cmd.args, {}, 'asks the plugin to save its last picture');
  await reply(cmd, '/example/user/Downloads/u1control/Bench U1 2026-11-14 10-00-00.jpg');
  await until(() => toasts().includes('Saved to'), 'says where it was saved');
`);

test('camera: the frame rate is a setting of its widget, starts at the stored rate, is sent to the plugin and says its limits', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await post({type: 'config', mode: 'automagic', stored: {}, version: '0.7.0', spooler: {}, automations: [], settings: {mode: 'automagic', camera_fps: 10}});
  eq(byTest('cam-fps'), null, 'no rate in the card header');
  await click(byTest('camera'));
  await post({type: 'frame', image: ${JSON.stringify(PIXEL)}});
  await until(() => q('.oui-camera-overlay'), 'live');
  assert(text(q('.oui-camera-overlay')).includes('10 fps'), 'the picture says the stored rate: ' + text(q('.oui-camera-overlay')));
  const help = text(q('#cam-fps-help'));
  assert(help.includes('can be lower') && help.includes('about once a second') && help.includes('30 fps at 1080p30'), 'promises no more than each firmware gives: ' + help);
  eq(last('camera_fps'), undefined, 'nothing sent while the rate is the stored one');
  await click(byTest('dash-edit'));
  await click(q('[data-settings="camera"]'));
  const sel = q('[data-setting="fps"]', byTest('dash-settings'));
  assert(text(sel).includes('10 fps'), 'the setting starts at the stored rate: ' + text(sel));
  await pick(sel, '15 fps');
  await click(byTest('dash-save'));
  await until(() => last('camera_fps'), 'choice sent to the plugin');
  eq(last('camera_fps'), {type: 'camera_fps', value: 15}, 'the rate chosen');
  const layout = last('dashboard').value;
  eq(layout.layouts[layout.active].items.find(i => i.id === 'camera').cfg, {fps: 15}, 'kept with the layout');
  assert(text(q('.oui-camera-overlay')).includes('15 fps'), 'and said over the picture');
`);

// H.264 as the Extended Firmware streams it (tests/camera_30fps.h264: 2 s at 30 fps, 640 x 360), made into payloads by the
// plugin's own camera.py: "at" is when H264Relay would send each.
const CAMERA = JSON.parse(execFileSync('python3', ['-c', `import base64, json, re, sys
sys.path.insert(0, "src/u1control")
import camera
raw = open("tests/camera_30fps.h264", "rb").read()
cuts = [m.start() for m in re.finditer(b"\\x00\\x00\\x00\\x01\\x09", raw)] + [len(raw)]
remux, batch, out, init, frames = camera.AnnexBRemuxer(), camera.Batcher(), [], None, 0
for n, (a, b) in enumerate(zip(cuts, cuts[1:])):
    now, payloads = n / 30, []
    for e in remux.feed(raw[a:b], now * 1000):
        if e[0] == "init":
            init = e
        else:
            payloads, frames = payloads + batch.add(e[1], e[2]), frames + 1
    out += [(now, p) for p in payloads + batch.due(now)]
b64 = lambda x: base64.b64encode(x).decode()
print(json.dumps({"codec": init[1], "init": b64(init[2]), "frames": frames, "media": [{"at": at * 1000, "data": b64(d), "key": k} for at, (d, k) in out]}))`],
  { cwd: repo, encoding: 'utf8', maxBuffer: 64 << 20 }));

test('camera: the page plays the printer\'s H.264 at 30 pictures a second, live, with Save picture', `
  await connect('extended');
  await post({type: 'status', data: VIEW()});
  await click(byTest('camera'));
  eq(last('lease').mse, true, 'the lease says this page plays H.264');
  await until(() => last('video_reset'), 'the attached player asks for the init segment');
  const cam = ${JSON.stringify(CAMERA)};
  const v = q('[data-test="cam-video"]');
  assert(cam.media.length < cam.frames * 0.7, 'batched: ' + cam.media.length + ' payloads for ' + cam.frames + ' pictures');
  await post({type: 'video', codec: cam.codec, init: cam.init});
  assert(text(q('.oui-camera')).includes('Starting the camera') && !byTest('cam-save'), 'still starting until it plays');
  const began = performance.now();
  for (const m of cam.media) {
    await sleep(Math.max(0, began + m.at - performance.now()));
    await post({type: 'video', data: m.data, key: m.key});
  }
  eq(sent().filter(m => m.type === 'video_ack').length, cam.media.length, 'every payload acknowledged, the init segment not');
  await until(() => v.videoWidth === 640 && v.currentTime > 1, 'plays: ' + v.videoWidth + ' t=' + v.currentTime + ' ' + (v.error && v.error.message));
  const shown = v.getVideoPlaybackQuality().totalVideoFrames, end = v.buffered.end(v.buffered.length - 1);
  assert(shown > cam.frames * 0.8 && end > 1.8 && end - v.currentTime <= 1.1, 'smooth and live: ' + shown + ' of ' + cam.frames + ', ' + v.currentTime + ' of ' + end);
  assert(!v.classList.contains('cam-waiting') && !q('.oui-camera .oui-empty') && !q('img.oui-camera-picture'), 'the video is what is shown');
  const over = text(q('.oui-camera-overlay'));
  assert(over.includes('Live') && !over.includes('fps'), 'live, with no rate claimed: ' + over);
  assert(!last('video_error') && !last('frame_ack'), 'no failure, no single picture');
  await click(byTest('cam-save'));
  eq(last('cmd', 'snapshot').args, {}, 'Save picture asks the plugin');
  await post({type: 'camera_error', error: 'gone'});
  assert(text(q('.oui-camera')).includes('Camera unavailable') || byTest('cam-retry'), 'an error replaces it');
  assert(v.classList.contains('cam-waiting') && !byTest('cam-save'), 'no video behind it');
  await post({type: 'frame', image: ${JSON.stringify(PIXEL)}});
  assert(q('img.oui-camera-picture') && byTest('cam-save') && text(q('.oui-camera-overlay')).includes('fps'), 'single pictures take over');
`);

test('camera: a stream the page cannot decode is handed back to the plugin', `
  await connect('extended');
  await post({type: 'status', data: VIEW()});
  await click(byTest('camera'));
  await until(() => last('video_reset'), 'player attached');
  await post({type: 'video', codec: 'avc1.ffffff', init: ${JSON.stringify(CAMERA.init)}});
  await until(() => last('video_error'), 'video_error');
  assert(text(q('.oui-camera')).includes('Starting the camera') && !byTest('cam-save'), 'nothing is shown as playing');
  await post({type: 'frame', image: ${JSON.stringify(PIXEL)}});
  await until(() => last('frame_ack'), 'the plugin sends single pictures instead');
`);

test('settings: says whether the process preset runs the toolhead choice and when its pop-up opens', `
  await connect();
  const cfg = (pipeline, dialog, auto = true) => post({type: 'config', mode: 'automagic', stored: {}, version: '0.7.0', spooler: {}, automations: [],
    settings: {mode: 'automagic', print_dialog: dialog, auto_add_pipeline: auto}, pipeline});
  await tab('settings');
  await cfg({preset: '0.20 Standard @U1', on: false}, false);
  assert(byTest('ps-off') && text(byTest('ps-off')).includes('0.20 Standard @U1') && text(byTest('ps-off')).includes('without choosing toolheads'), 'missing step is a warning: ' + text(byTest('ps-off')));
  assert(byTest('ps-off').classList.contains('oui-banner') && byTest('ps-off').dataset.tone === 'warn', 'shown as a warning');
  assert(text(byTest('ps-off')).includes('again after OrcaSlicer'), 'auto-add on: says when it is added');
  await cfg({preset: '0.20 Standard @U1', on: false}, false, false);
  assert(text(byTest('ps-off')).includes('Adding it automatically is off') && !text(byTest('ps-off')).includes('U1 Control adds it'), 'auto-add off: no promise it is added: ' + text(byTest('ps-off')));
  assert(text(byTest('ps-rule')).includes('never opens'), 'off: the never rule (NEON M12, the plugin sends a boolean): ' + text(byTest('ps-rule')));
  assert(text(byTest('print-setup')).includes('Use printer agents instead of print hosts'), 'names the OrcaSlicer option that skips it');
  assert(text(byTest('ps-agent')).includes('Printer Agent to u1control'), 'says how to pick U1 Control as the printer agent: ' + text(byTest('ps-agent')));
  assert(text(byTest('ps-agent')).includes('start ticked'), 'says the dialog boxes start ticked and the settings decide');
  assert(text(byTest('ps-agent')).includes('OrcaSlicer remembers the box'), 'says OrcaSlicer keeps an unticked box');
  eq(qa('details', byTest('print-setup')).map(d => [text(q('summary', d)), d.open]), [['When it runs', false], ['With printer agents (optional)', false]], 'the long texts sit behind two closed disclosures');
  assert(!byTest('ps-rule').checkVisibility() && !byTest('ps-agent').checkVisibility(), 'closed: not on screen');
  await cfg({preset: '0.20 Standard @U1', on: true}, true);
  assert(!byTest('ps-off') && text(byTest('ps-on')).includes('runs for the process preset'), 'running: a status line');
  eq(text(q('.oui-status', byTest('ps-on'))), 'On', 'with an On chip');
  await click(q('summary', byTest('ps-when')));
  assert(byTest('ps-rule').checkVisibility(), 'opens on a click');
  assert(text(byTest('ps-rule')).includes('every print'), 'always rule');
  assert(text(byTest('ps-rule')).includes('Resending G-code'), 'the already-prepared file exception');
  await cfg(null, false);
  assert(!byTest('ps-off') && !byTest('ps-on'), 'no U1 preset: nothing claimed about it');
`);

// InputNumber reads only the locale's decimal sign; '.' typed or pasted must not turn 2.5 into 25.
for (const [lang, shown] of [['de_DE', '2,5'], ['es_ES', '2,5'], ['pt_BR', '2,5'], ['pl_PL', '2,5'], ['cs_CZ', '2,5'], ['ru_RU', '2,5'], ['en', '2.5']]) {
  test(`decimal input: "2.5" typed or pasted is 2.5 in ${lang}`, `
    await connect();
    await post({type: 'status', data: VIEW()});
    const field = q('#temp-0');
    await type(field, '2.5');
    eq(field.value, '${shown}', 'typed');
    await type(field, '');
    field.focus();
    const data = new DataTransfer();
    data.setData('text/plain', '2.5');
    field.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true}));
    await settle();
    eq(field.value, '${shown}', 'pasted');
    if ('${shown}' === '2,5') { await type(field, '2,5'); eq(field.value, '2,5', 'the locale sign still works'); }
  `, { lang });
}

// ------------------------------------------------------------------ requirements (Settings > Requirements)

for (const [name, firmware, shown] of [['ForgeU1', {kind: 'extended', version: '2.2.0-forgeu1-1', fork: 'bloodf', brand: 'ForgeU1'}, true],
  ['paxx12', {kind: 'extended', version: '2.0.0-paxx12-24', fork: 'paxx12', brand: ''}, false]]) {
  test('requirements: ' + name + ' firmware row ' + (shown ? 'names ForgeU1' : 'stays as before'), `
    await until(() => last('hello'), 'hello sent');
    await reply(last('hello'), {firmware: ${JSON.stringify(firmware)}, address: 'u1:80', printer: 'Bench U1', generation: 1, limits: {hotend: 320, bed: 110}});
    await post({type: 'status', data: VIEW()});
    await until(() => last('cmd', 'spools'));
    await reply(last('cmd', 'spools'), {spools: [], bindings: {}, via: 'direct'});
    await tab('settings');
    await until(() => last('requirements'), 'the page asks which requirements are there');
    await post({type: 'requirements', items: REQS('ok', 'ok', 'ok')});
    eq(reqStatus('ext'), 'Ready', 'the firmware is there');
    const detail = text(q('.oui-req-detail', reqRow('ext')));
    ${shown ? "eq(detail, 'ForgeU1 · Version 1.0', 'the brand beside the version');" : "eq(detail, 'Version 1.0', 'the version only');"}
  `);
}

test('requirements: one section; each row says status, why and how; Check again asks anew', `
  await connect('stock');
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'spools'));
  await reply(last('cmd', 'spools'), {spools: [], bindings: {}, via: 'direct'});
  await tab('settings');
  await until(() => last('requirements'), 'the page asks which requirements are there');
  eq(last('requirements').recheck, false, 'a plain ask, not a recheck');
  await post({type: 'requirements', items: REQS('unknown', 'missing', 'missing', 'missing')});
  eq(qa('[data-test="requirements"]').length, 1, 'one Requirements section');
  eq(qa('[data-test="requirements"] .oui-req').map(r => r.dataset.test), ['req-ext', 'req-spoolman', 'req-spooler', 'req-agents'], 'four rows, the optional one last');
  eq(reqStatus('agents'), 'Optional', 'agents off: optional, never missing');
  assert(text(reqRow('agents')).includes('Not in use') && text(reqRow('agents')).includes('work without it'), 'says nothing is needed: ' + text(reqRow('agents')));
  eq(q('.oui-status', reqRow('agents')).dataset.state, 'idle', 'neutral: no warning, no error');
  eq(reqSteps('agents').length, 0, 'no steps to turn it on: it is not required');
  eq(reqStatus('ext'), 'Missing', 'stock firmware');
  assert(text(reqRow('ext')).includes('Official firmware'), 'the detail says it is the official firmware');
  assert(reqSteps('ext').some(x => x.includes('firmware_config: true')), 'how to install the Extended Firmware');
  assert(text(q('.oui-req-link', reqRow('ext'))).length && !q('a[target]', reqRow('ext')), 'links the project, never as a link OrcaSlicer would load in the tab');
  await click(q('.oui-req-link', reqRow('ext')));
  await until(() => last('open_url'), 'opened by the plugin, in the system browser');
  eq(last('open_url').url, 'https://github.com/bloodf/ForgeU1', 'the recommended project page');
  eq(reqStatus('spoolman'), 'Missing', 'no Spoolman');
  assert(text(reqRow('spoolman')).includes('Not set'), 'the detail says none is set');
  assert(reqSteps('spoolman').some(x => x.startsWith('macOS')) && reqSteps('spoolman').some(x => x.startsWith('Linux')), 'one line per OS: ' + reqSteps('spoolman'));
  await click(q('.oui-req-link', reqRow('spoolman')));
  await until(() => last('open_url').url === 'https://github.com/Donkie/Spoolman', 'official Spoolman link');
  eq(reqRow('spooler').dataset.status, 'missing', 'Spooler from the plugin check');
  await click(q('.oui-req-link', reqRow('spooler')));
  await until(() => last('open_url').url === 'https://example.invalid/spooler', 'Spooler install link');
  assert(q('.oui-req-link', reqRow('agents')), 'agents off: its documentation is linked (the steps are there)');
  await post({type: 'requirements', items: REQS('ok', 'ok', 'ok')});
  eq(reqStatus('agents'), 'Ready', 'agents on');
  eq(reqStatus('spoolman'), 'Ready', 'Spoolman set');
  eq(['ext', 'spoolman', 'spooler', 'agents'].map(reqStatus), ['Ready', 'Ready', 'Ready', 'Ready'], 'one chip word for every row');
  assert(text(reqRow('spoolman')).includes('http://box:7912'), 'shows the address');
  eq(qa('[data-test="requirements"] .oui-req-install').length, 0, 'nothing to install: no steps');
  const before = cmds('spools').length;
  await click(byTest('req-check'));
  assert(sent().some(m => m.type === 'requirements' && m.recheck === true), 'Check again rechecks');
  assert(cmds('spools').length > before, 'and asks the printer for its Spoolman link again');
`);

test('requirements: another installed copy of U1 Control says where it is', `
  await connect('stock');
  await tab('settings');
  await until(() => last('requirements'), 'the page asks which requirements are there');
  await post({type: 'requirements', items: REQS('ok', 'ok', 'ok')});
  eq(qa('[data-test="req-copies"]').length, 0, 'alone: no warning');
  await post({type: 'requirements', items: REQS('ok', 'ok', 'ok'), copies: ['Another copy of U1 Control is installed at /data/orca_plugins/u1control_any (1).whl. Remove one in Plugins.']});
  eq(qa('[data-test="req-copies"]').length, 1, 'one warning per other copy');
  const w = text(byTest('req-copies'));
  assert(w.includes('Another copy of U1 Control is installed at /data/orca_plugins/u1control_any (1).whl'), 'names the folder: ' + w);
  assert(w.includes('Remove one in Plugins'), 'says how to remove one: ' + w);
  await post({type: 'requirements', items: REQS('ok', 'ok', 'ok'), copies: []});
  eq(qa('[data-test="req-copies"]').length, 0, 'gone once removed');
`);

test('requirements: printer screen stays on stock firmware, off, with its reason', `
  await connect('stock');
  await post({type: 'status', data: VIEW()});
  assert(byTest('screen-card'), 'the card is not hidden on stock firmware');
  eq(byTest('screen-show'), null, 'no Show screen that cannot work');
  assert(text(byTest('screen-card')).includes('Needs the U1 Extended Firmware') && !text(byTest('screen-card')).includes('>'), 'one-line reason, without a path to follow by hand: ' + text(byTest('screen-card')));
  await click(byTest('screen-req'));
  await until(() => q('#requirements') && q('#requirements').getClientRects().length, 'the button opens the requirements');
  await tab('dash');
  await post({type: 'selection_changed'});
  await connect('extended');
  await post({type: 'status', data: VIEW()});
  assert(!byTest('screen-show').disabled, 'on the Extended Firmware it can be shown');
`);

const SCREEN_PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAeAAAAFACAIAAADrqjgsAAADa0lEQVR42u3UMQ0AAAzDsEIv9NLYJBtCjqQAnBQJAAwaAIMGMGgADBrAoAEwaAAMGsCgATBoAIMGwKABMGgAgwbAoAEMGgCDBjBoAAwaAIMGMGgADBrAoAEwaAAMGsCgATBoAIMGwKABDBoAgwbAoAEMGgCDBjBoAAwaAIMGMGgADBrAoAEwaACDBsCgATBoAIMGwKABDBoAgwbAoAEMGgCDBjBoAAwaAIMGMGgADBrAoAEwaACDBsCgATBoAIMGwKABDBoAgwbAoAEMGgCDBjBoAAwawKABMGgADBrAoAEwaACDBsCgATBoAIMGwKABDBoAgwYwaAAMGgCDBjBoAAwawKABMGgADBrAoAEwaACDBsCgATBoAIMGwKABDBoAgwYwaAAMGgCDBjBoAAwawKABMGgADBrAoAEwaACDBsCgAQwaAIMGwKABDBoAgwYwaAAMGgCDBjBoAAwawKABMGgAgwbAoAEwaACDBsCgAQwaAIMGwKABDBoAgwYwaAAMGgCDBjBoAAwawKABMGgAgwbAoAEwaACDBsCgAQwaAIMGwKABDBoAgwYwaAAMGsCgATBoAAwawKABMGgAgwbAoAEwaACDBsCgAQwaAIMGMGgADBoAgwYwaAAMGsCgATBoAAwawKABMGgAgwbAoAEwaACDBsCgAQwaAIMGMGgADBoAgwYwaAAMGsCgATBoAAwawKABMGgAgwbAoAEMGgCDBsCgAQwaAIMGMGgADBoAgwYwaAAMGsCgATBoAIMGwKABMGgAgwbAoAEMGgCDBsCgAQwaAIMGMGgADBoAgwYwaAAMGsCgATBoAIMGwKABMGgAgwbAoAEMGgCDBsCgAQwaAIMGMGgADBrAoAEwaAAMGsCgATBoAIMGwKABMGgAgwbAoAEMGgCDBjBoAAwaAIMGMGgADBrAoAEwaAAMGsCgATBoAIMGwKABDFoCAIMGwKABDBoAgwYwaAAMGgCDBjBoAAwawKABMGgADBrAoAEwaACDBsCgAQwaAIMGwKABDBoAgwYwaAAMGgCDBjBoAAwawKABMGgAgwbAoAEwaACDBsCgAQwaAIMGwKABDBoAgwYwaAAMGsCgATBoAAwawKABMGgAgwbAoAEwaACDBsCgAQwaAIMGwKABDBoAgwYwaAAMGsCgATBoAAwa4KMBzpk0vRTU3HUAAAAASUVORK5CYII=';   // 480 x 320, as the U1 sends it
test('printer screen: the whole 480 x 320 picture is shown, nothing cut off', `
  await connect('extended');
  await post({type: 'status', data: VIEW()});
  await click(byTest('screen-show'));
  await post({type: 'screen', image: '${SCREEN_PNG}'});
  await until(() => { const i = q('.u1-view-screen img'); return i && i.complete && i.naturalWidth; }, 'the picture loads');
  const img = q('.u1-view-screen img');
  await until(() => { const f = q('.u1-view-screen').getBoundingClientRect(); return Math.abs(f.width / f.height - 1.5) < 0.02; }, 'the frame takes the picture proportions (3:2)');
  const f = q('.u1-view-screen').getBoundingClientRect(), r = img.getBoundingClientRect();
  assert(r.height <= f.height + 1 && r.width <= f.width + 1, 'the picture fits its frame: ' + JSON.stringify([r.width, r.height, f.width, f.height]));
`);

test('screen: a tap on the picture waits without moving the page, can be repeated, and says nothing when answered', `
  await connect('extended');
  await post({type: 'status', data: VIEW()});
  await click(byTest('screen-show'));
  const svg = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="600"><rect width="1024" height="600" fill="#123"/></svg>');
  await post({type: 'screen', image: svg});
  await until(() => q('.u1-view-screen img') && q('.u1-view-screen img').naturalWidth === 1024, 'the screen picture is shown');
  q('.u1-view-screen img').scrollIntoView({block: 'center'}); await settle();   // the real click scrolls first: do it before measuring
  const layout = () => [q('.u1-top'), q('.notices'), q('.u1-view-screen'), byTest('job-card')].map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.top), Math.round(r.height)]; });
  const before = layout(), banners = [];
  const watch = new MutationObserver(() => { if (q('.notices .oui-banner')) banners.push('banner'); });
  watch.observe(q('.notices'), {childList: true, subtree: true});
  await mouse(q('.u1-view-screen img')); await settle();
  eq(cmds('screen_touch').length, 1, 'the tap is sent');
  eq(q('.u1-view-screen').getAttribute('aria-busy'), 'true', 'busy for assistive tech while the printer has not answered');
  eq(getComputedStyle(q('.u1-view-screen img')).cursor, 'progress', 'the cursor says the tap is waiting');
  assert(text(q('.notices [role=status]')).includes('waiting for the printer'), 'waiting is announced');
  eq(layout(), before, 'layout unchanged while the tap waits');
  await mouse(q('.u1-view-screen img')); await settle();
  eq(cmds('screen_touch').length, 2, 'a second tap is sent while the first waits');
  eq(layout(), before, 'layout unchanged after a repeat tap');
  for (const m of cmds('screen_touch')) await reply(m, true);
  await settle();
  eq(q('.u1-view-screen').getAttribute('aria-busy'), 'false', 'not busy once answered');
  eq(getComputedStyle(q('.u1-view-screen img')).cursor, 'pointer', 'the cursor is a pointer again');
  eq(layout(), before, 'layout unchanged after the answers');
  eq(qa('.oui-toast').length, 0, 'an answered tap says nothing');
  watch.disconnect();
  eq(banners, [], 'a banner never flashed');

`);

const SCREEN_JS = `
  await connect('extended');
  await post({type: 'status', data: VIEW()});
  await click(byTest('screen-show'));
  const cv = document.createElement('canvas'); cv.width = 200; cv.height = 100;
  await post({type: 'screen', image: cv.toDataURL('image/png')});
  await until(() => q('.u1-view-screen img') && q('.u1-view-screen img').naturalWidth === 200, 'the picture loads');
  const img = q('.u1-view-screen img'); img.scrollIntoView({block: 'center'}); await settle();
  const r = img.getBoundingClientRect(), k = Math.min(r.width / 200, r.height / 100), ox = (r.width - 200 * k) / 2, oy = (r.height - 100 * k) / 2;
  const at = (px, py) => [r.left + ox + (px + 0.5) * k, r.top + oy + (py + 0.5) * k];
  const mouseAt = (type, x, y) => cdp({op: 'mouse', type, x, y});
`;
test('printer screen: dragging on the picture sends one swipe with the screen\'s own pixels', SCREEN_JS + `
  const [x0, y0] = at(20, 30), [x1, y1] = at(180, 70);
  await mouseAt('mousePressed', x0, y0);
  for (let i = 1; i <= 8; i++) await mouseAt('mouseMoved', x0 + (x1 - x0) * i / 8, y0 + (y1 - y0) * i / 8);
  await mouseAt('mouseMoved', r.right + 300, r.top - 300);   // leaves the picture: the swipe ends where it left
  await mouseAt('mouseReleased', r.right + 300, r.top - 300);
  await until(() => cmds('screen_swipe').length, 'the swipe is sent');
  await sleep(150);
  eq(cmds('screen_swipe').length, 1, 'one command for the whole drag');
  eq(cmds('screen_touch').length, 0, 'and no tap');
  const pts = cmds('screen_swipe')[0].args.points;
  assert(Math.abs(pts[0][0] - 20) <= 1 && Math.abs(pts[0][1] - 30) <= 1, 'starts where it went down (give or take a whole pixel): ' + JSON.stringify(pts[0]));
  eq(pts[pts.length - 1], [199, 0], 'ends clamped to the picture corner');
  assert(pts.length >= 5 && pts.length <= 12, 'points are thinned: ' + pts.length);
  assert(pts.every(p => p[0] >= 0 && p[0] < 200 && p[1] >= 0 && p[1] < 100), 'all inside the picture');
  eq(getComputedStyle(img).touchAction, 'none', 'the page does not scroll while dragging');
  eq(getComputedStyle(img).userSelect, 'none', 'nor select');
`);

test('printer screen: a press without movement still sends exactly one tap', SCREEN_JS + `
  const [x, y] = at(100, 50);
  await mouseAt('mousePressed', x, y);
  await mouseAt('mouseMoved', x + 2, y + 1);
  await mouseAt('mouseReleased', x, y);
  await until(() => cmds('screen_touch').length, 'the tap is sent');
  await sleep(150);
  eq(cmds('screen_touch').length, 1, 'one tap');
  eq(cmds('screen_swipe').length, 0, 'no swipe');
  const a = cmds('screen_touch')[0].args;
  assert(Math.abs(a.x - 100) <= 1 && Math.abs(a.y - 50) <= 1, 'at the pixel pressed (give or take a whole pixel): ' + JSON.stringify(a));
`);

test('requirements: no Spoolman turns stock links off with the reason', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  await reply(last('cmd', 'stock'), STOCK({same_spoolman: null}));
  await tab('stock');
  assert(stockRows().length && stockRows().every(b => !b.disabled), 'links on while Spoolman is not known missing');
  await post({type: 'requirements', items: REQS('unknown', 'missing', 'missing')});
  assert(stockRows().every(b => b.disabled && b.getAttribute('aria-describedby') === 'stock-why'), 'links off, pointing at the reason');
  assert(text(byTest('stock-why')).includes('no Spoolman'), 'visible reason: ' + text(byTest('stock-why')));
  await post({type: 'requirements', items: REQS('unknown', 'missing', 'ok')});
  assert(stockRows().every(b => !b.disabled) && !byTest('stock-why'), 'Spoolman set: links on again');
`);

test('project_auto_sync: the toolheads go to the project when the tab first sees them and when a head changes', `
  const syncs = () => sent().filter(x => x.type === 'sync_project');
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const FULL = extra => VIEW({heads_read: true, ...extra});
  await connect();
  await post({type: 'config', mode: 'expert', stored: {}, version: 't', spooler: {}, automations: [],
    settings: {mode: 'expert', project_auto_sync: true, rfid_auto_sync: true}});
  const partial = VIEW({heads_read: false}); partial.heads = partial.heads.map(h => ({...h, loaded: false}));
  await post({type: 'status', data: partial});
  await wait(1800);
  eq(syncs().length, 0, 'a read without the records of the heads is no toolhead change');
  await post({type: 'status', data: FULL()});
  await until(() => syncs().length === 1, 'the first toolheads seen: one sync');
  eq([syncs()[0].auto, syncs()[0].id], ['project', undefined], 'an automatic one of project_auto_sync (the plugin says the result as a notice)');
  await post({type: 'status', data: FULL({progress: 3})});
  await post({type: 'status', data: partial});
  await post({type: 'status', data: FULL({progress: 4})});
  await wait(1800);
  eq(syncs().length, 1, 'the same toolheads again, a partial read between: nothing');
  const changed = FULL(); changed.heads[2] = head('PETG', {index: 2});
  await post({type: 'status', data: changed});
  await post({type: 'rfid', heads: [2], tags: [null, null, {type: 'PETG'}, null]});
  await until(() => syncs().length === 2, 'a head changed (and its tag read): one sync');
  await wait(1800);
  eq(syncs().length, 2, 'the tag read gave no second one');
  const pending = FULL(); pending.heads[0] = head('TPU', {index: 0});
  await post({type: 'status', data: pending});
  await post({type: 'config', mode: 'expert', stored: {}, version: 't', spooler: {}, automations: [],
    settings: {mode: 'expert', project_auto_sync: false, rfid_auto_sync: false}});
  await wait(1800);
  eq(syncs().length, 2, 'turned off before the debounce ends: the pending sync is dropped');
  const other = FULL(); other.heads[1] = head('ABS', {index: 1});
  await post({type: 'status', data: other});
  await wait(1800);
  eq(syncs().length, 2, 'off: nothing by itself');
`);

test('Apply to project filaments: busy until the plugin answers, then says what it applied or why not', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await click(byTest('sync'));
  const m = last('sync_project');
  assert(typeof m.id === 'number', 'asked with an id, so the plugin answers this click');
  assert(byTest('sync').disabled, 'busy while OrcaSlicer applies');
  await click(byTest('sync'));
  eq(sent().filter(x => x.type === 'sync_project').length, 1, 'a second click sends nothing');
  await reply(m, {text: 'Project filaments set: 1: Generic PLA, 2: Generic PETG.', done: 2, problems: 0, tone: 'success'});
  await until(() => q('.oui-toast[data-toast-tone=success]') && toasts().includes('Generic PETG'), 'what was applied is shown, as a success: ' + toasts());
  assert(!byTest('sync').disabled, 'free again');
  await click(byTest('sync'));
  await reply(last('sync_project'), {text: 'Project filaments set: 1: Generic PLA. Set the colours by hand.', done: 1, problems: 1, tone: 'warn'});
  await until(() => q('.oui-toast[data-toast-tone=warn]') && toasts().includes('by hand'), 'something left to do by hand: a warning, not an error: ' + toasts());
  assert(!q('.oui-toast[role=alert]'), 'no error tone for a sync that worked');
  await click(byTest('sync'));
  await reply(last('sync_project'), {text: "Filament 1 wasn't changed.", done: 0, problems: 1, tone: 'error'});
  await until(() => q('.oui-toast[role=alert]') && toasts().includes("wasn't changed"), 'nothing set: an error: ' + toasts());
`);

test('toolhead cards: the matched preset can be hidden in Settings, and comes back', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('preset_matches'), 'the cards ask for the presets');
  await reply(last('preset_matches'), {matches: [{head: 0, name: 'Generic PLA @U1', source: 'auto', score: 35, reasons: [], confident: true, candidates: [], remembered_key: ''}]});
  await until(() => q('[data-match="0"]'), 'shown by default');
  const cfg = show => post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic', show_preset_match: show}});
  await cfg(false);
  await until(() => !q('[data-match="0"]'), 'hidden when switched off');
  await cfg(true);
  await until(() => q('[data-match="0"]'), 'back when switched on');
  await tab('settings');
  await until(() => byTest('match-show'), 'the switch in Settings');
`);

test('toolhead cards: a late preset lookup cannot relabel a changed material', `
  await connect();
  const change = async type => {
    const old = last('preset_matches');
    const data = VIEW(); data.heads[0] = head(type, {index: 0});
    await post({type: 'status', data});
    await until(() => last('preset_matches') !== old);
    return last('preset_matches');
  };
  const match = name => ({matches: [{head: 0, name, source: 'auto', score: 35, reasons: [], confident: true, candidates: [], remembered_key: ''}]});
  const pla = await change('PLA');
  const petg = await change('PETG');
  await reply(petg, match('Generic PETG @U1'));
  await until(() => q('[data-match="0"]'));
  await reply(pla, match('Generic PLA @U1'));
  assert(text(q('[data-match="0"]')).includes('Generic PETG'), 'PETG still shown');
  const abs = await change('ABS');
  assert(!q('[data-match="0"]'), 'no obsolete material while looking up ABS');
  await fail(abs, 'no presets available');
  assert(!q('[data-match="0"]'), 'no obsolete material after a failed lookup');
`);

test('toolhead cards: the OrcaSlicer preset Apply gives each head, without score or reasons; Change remembers another', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('preset_matches'), 'the cards ask for the presets once the heads are known');
  const ask = last('preset_matches');
  const choices = [{name: 'Generic PLA @U1', score: 35, reasons: [['material', 'PLA'], ['generic', ''], ['printer', '']]},
                   {name: 'Generic PLA Silk @U1', score: 29, reasons: [['material', 'PLA'], ['extra_word', 'silk']]}];
  const row = {head: 0, name: 'Generic PLA @U1', source: 'auto', score: 35, reasons: choices[0].reasons, confident: false, candidates: choices, remembered_key: ''};
  await reply(ask, {matches: [row]});
  await until(() => q('[data-match="0"]'), 'T1 shows its preset');
  const card = q('[data-match="0"]');
  assert(text(card).includes('Generic PLA') && !text(card).includes('@U1') && !text(card).includes('material PLA') && !text(card).includes('35'), 'only the clean name: ' + text(card));
  assert(!q('.oui-status', card) && q('.oui-match-unsure svg', card) && q('.oui-match-unsure', card).title.includes('Not sure'), 'a close call: one warning icon, said in words');
  assert(!q('[data-match="1"]'), 'no line for a head the plugin gave no preset');
  await click(q('.oui-match-change', card));
  await until(() => qa('.oui-match-option', card).length === 2, 'the candidates, no Automatic while nothing was picked by hand');
  await click(qa('.oui-match-option', card)[1]);
  const pick = last('preset_pick');
  eq([pick.head, pick.name], [0, 'Generic PLA Silk @U1'], 'remembered for T1');
  await reply(pick, {matches: [{...row, name: 'Generic PLA Silk @U1', source: 'remembered', score: 29, reasons: choices[1].reasons, confident: true, remembered_key: 'mat:g|pla|'}]});
  await until(() => text(q('[data-match="0"]')).includes('Generic PLA Silk'), 'the new pick');
  assert(!q('.oui-match-unsure'), 'a pick by hand is not doubted');
  await click(q('.oui-match-change', q('[data-match="0"]')));
  const auto = () => qa('.oui-match-option', q('[data-match="0"]')).find(b => text(b).includes('Automatic'));
  await until(auto, 'Automatic offered');
  await click(auto());
  eq(last('preset_pick').name, null, 'Automatic forgets the pick');
`);
test('toolhead cards: a Spooler preset shows without Spooler/ and @printer, long names wrap, a pick sends the real name', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('preset_matches'), 'asked');
  const real = '_local/spooler/Acme Extra Long Matte Silk Dual Colour PLA Plus @Snapmaker U1 0.4 nozzle';
  const shown = 'Spooler/Acme Extra Long Matte Silk Dual Colour PLA Plus @Snapmaker U1 0.4 nozzle';
  await reply(last('preset_matches'), {matches: [{head: 0, name: real, shown, source: 'spooler', score: 40, reasons: [], confident: true, remembered_key: '',
    candidates: [{name: 'Generic PLA @U1', shown: 'Generic PLA @U1', score: 35, reasons: []}, {name: real, shown, score: 40, reasons: []}]}]});
  await until(() => q('[data-match="0"]'), 'T1 line');
  const clean = 'Acme Extra Long Matte Silk Dual Colour PLA Plus';
  const line = q('.oui-match-name', q('[data-match="0"]'));
  eq([text(line), line.title], [clean, clean], 'the line shows the clean name');
  assert(!text(q('[data-match="0"]')).includes('Spooler') && !q('.oui-match-unsure'), 'no internal prefix, no doubt: ' + text(q('[data-match="0"]')));
  await click(q('.oui-match-change', q('[data-match="0"]')));
  await until(() => qa('.oui-match-option', q('[data-match="0"]')).length === 2, 'both candidates');
  const row = qa('.oui-match-option', q('[data-match="0"]'))[1], name = q('.oui-truncate', row);
  eq(text(name), clean, 'the list row shows the clean name');
  eq([row.getAttribute('aria-current'), qa('.oui-match-option', q('[data-match="0"]'))[0].hasAttribute('aria-current')], ['true', false],
    'the selected row is still the current one');
  assert(q('.oui-match-option-name svg', row), 'the selected row keeps its check mark');
  assert(!text(q('[data-match="0"]')).includes('_local'), 'no _local on the card: ' + text(q('[data-match="0"]')));
  eq(getComputedStyle(name).whiteSpace, 'normal', 'a long name wraps');
  await click(row);
  eq([last('preset_pick').head, last('preset_pick').name], [0, real], 'picked by its real name');
`);

// ------------------------------------------------------------------ foundation 4.2.0 on: toasts, dismissible notices, requirements
test('toasts: bottom-right, each with a Close button, gone once closed', `
  await connect();
  await post({type: 'notice', text: 'Project filaments updated'});
  await until(() => q('.oui-toast'), 'toast shown');
  const host = q('.oui-toasts');
  eq(qa('.oui-toasts').length, 1, 'one toast host on the page');
  const toast = q('.oui-toast'), r = toast.getBoundingClientRect();
  assert(innerWidth - r.right <= 40 && innerHeight - r.bottom <= 40 && r.bottom <= innerHeight, 'bottom-right: ' + JSON.stringify(r));
  eq(toast.getAttribute('role'), 'status', 'an info toast is polite');
  assert(toasts().includes('Project filaments updated'), 'text shown: ' + toasts());
  const close = q('.oui-toast-close', toast);
  eq(close && close.getAttribute('aria-label'), 'Close', 'Close button named');
  await click(close);
  await until(() => !toasts().includes('Project filaments updated'), 'toast closed');
  await post({type: 'reply', id: 99999, error: 'boom'});
  const err = qa('.oui-toast').find(t => text(t).includes('boom'));
  assert(err && err.getAttribute('role') === 'alert', 'an error toast is an alert');
  assert(err.parentElement.closest('.oui-toasts') === host, 'in the same host');
`);

test('notices: a closed banner stays closed while its condition holds and comes back when it starts again', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  const busyBanner = () => qa('.oui-banner').find(b => text(b).includes('busy'));
  assert(busyBanner(), 'busy banner shown');
  const close = q('.oui-banner-close', busyBanner());
  eq(close && close.getAttribute('aria-label'), 'Close', 'Close button named');
  await click(close);
  assert(!busyBanner(), 'closed');
  await post({type: 'status', data: VIEW({state: 'printing', busy: true, progress: 0.5})});
  await post({type: 'status', data: VIEW({state: 'printing', busy: true, progress: 0.6})});
  assert(!busyBanner(), 'stays closed across polls with the same condition');
  await post({type: 'status', data: VIEW()});
  await sleep(5);
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  assert(busyBanner(), 'back when the printer is busy again');
  // unconfirmed filament use: keyed on the entries
  const entry = id => ({id, at: null, spool: 7, grams: 1, head: 0, file: 'a.gcode', error: 'x', printer: 'u1:80', printer_name: 'Bench U1'});
  const usage = list => ({pending: [], unconfirmed: list, acknowledged: [], acknowledged_total: 0, save_error: '', restore_notice: ''});
  await until(() => last('cmd', 'usage'), 'usage asked');
  await reply(last('cmd', 'usage'), usage([entry('a')]));
  await until(() => byTest('usage-banner'), 'usage banner');
  await click(q('.oui-banner-close', byTest('usage-banner')));
  assert(!byTest('usage-banner'), 'usage banner closed');
  await post({type: 'status', data: VIEW({progress: 0.1})});
  assert(!byTest('usage-banner'), 'same entries: stays closed across a poll');
`);

test('settings: requirements say what was found; one Check again asks again', `
  await connect();
  await tab('settings');
  await click(q('.oui-settings-link[data-section="about"]'));
  await post({type: 'requirements', items: REQS('unknown', 'unknown', 'unknown', 'missing')});
  const sp = byTest('req-spooler'), sm = byTest('req-spoolman');
  assert(sp && sm, 'Spoolman and Spooler rows');
  eq(qa('.oui-req .oui-req-check', byTest('requirements')).filter(b => b.getClientRects().length).length, 0, 'no Check again on the rows');
  eq(qa('[data-test="req-check"]').length, 1, 'one Check again for the list');
  eq(sp.dataset.status, 'missing', 'Spooler not found');
  assert(text(sp).includes('Missing') && text(sp).includes('Install Spooler'), 'says so and how to get it: ' + text(sp));
  eq(reqStatus('ext'), 'Not checked', 'not checked yet');
  assert(getComputedStyle(q('.oui-req-detail', byTest('req-ext'))).fontFamily === getComputedStyle(q('.oui-req-name', byTest('req-ext'))).fontFamily, 'details in the normal font');
  assert(text(sp).includes('Stock tab') && !text(sp).includes('Dashboard'), 'the stock is its own tab: ' + text(sp));
  await click(byTest('req-check'));
  const ask = [...sent()].reverse().find(m => m.type === 'requirements' && m.recheck === true);
  assert(ask, 'Check again asks the plugin to look again');
  eq(byTest('req-spooler').dataset.status, 'checking', 'checking while it looks');
  assert(byTest('req-check').disabled, 'Check again off while it looks');
  await post({type: 'requirements', items: REQS('unknown', 'unknown', 'unknown', 'ok')});
  eq(byTest('req-spooler').dataset.status, 'found', 'found after installing');
  assert(text(byTest('req-spooler')).includes('Ready') && !q('.oui-req-link', byTest('req-spooler')), 'no install link once found');
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}, via: 'direct'});
  await post({type: 'requirements', items: REQS('unknown', 'unknown', 'ok', 'ok')});
  eq(byTest('req-spoolman').dataset.status, 'found', 'Spoolman reached');
  await post({type: 'status', data: VIEW()});
  const before = cmds('spools').length;
  await click(byTest('req-check'));
  eq(cmds('spools').length, before + 1, 'Check again also loads the spools again');
  await fail(last('cmd', 'spools'), 'connection refused');
  eq(byTest('req-spoolman').dataset.status, 'missing', 'Spoolman not reached');
  assert(text(byTest('req-spoolman')).includes('connection refused'), 'says why');
`);

test('settings: requirements Check again stops after 10 s without an answer and says so', `
  await connect();
  await tab('settings');
  await click(q('.oui-settings-link[data-section="about"]'));
  await post({type: 'requirements', items: REQS('unknown', 'unknown', 'unknown', 'missing')});
  await click(byTest('req-check'));
  eq(byTest('req-spooler').dataset.status, 'checking', 'checking while it looks');
  await sleep(10500);
  eq(byTest('req-spooler').dataset.status, 'missing', 'Checking ends after 10 s');
  assert(alerts().includes('did not answer within 10 s'), 'says the plugin did not answer: ' + alerts());
`);

test('settings: a toast sits above the sticky save bar', `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {installed: true},
    settings: {mode: 'automagic', host: '', api_key: '', printer_name: 'Bench U1', spoolman_url: ''}, automations: []});
  await tab('settings');
  await post({type: 'notice', text: 'Project filaments updated'});
  await until(() => q('.oui-toast'), 'toast shown');
  await sleep(400); await frame();
  const bar = q('.oui-settings-foot').getBoundingClientRect(), toast = q('.oui-toast').getBoundingClientRect();
  assert(bar.height > 0, 'save bar on screen');
  assert(toast.bottom <= bar.top, 'toast bottom ' + toast.bottom + ' <= save bar top ' + bar.top);
`);

test('power loss: the banner with Resume and Discard cannot be closed', `
  await connect();
  await post({type: 'status', data: VIEW({power_loss: true})});
  const b = byTest('power-loss');
  assert(b && qa('button', b).length === 2, 'banner with its two actions: ' + text(b));
  assert(!q('.oui-banner-close', b), 'no Close button');
`);

// Snapmaker Cloud: a U1 that is off is a state. No toast, no banner, nothing alarming; the app bar says Offline and when
// it was last seen; commands are off with a reason for screen readers. Coming back is silent. Its sign-in failing is one
// banner with the way to fix it, and stays closed once closed.
test('cloud offline at start: a calm panel, no toast, no alert banner', `
  await until(() => last('hello'), 'hello sent');
  await fail(last('hello'), "The U1 didn't answer through Snapmaker Cloud. Check that it is on and online.", {kind: 'cloud', seen: Date.now() / 1000 - 600});
  await until(() => byTest('unreachable'), 'the panel');
  eq(byTest('unreachable').getAttribute('role'), 'status', 'a state, not an alert');
  assert(!last('discover'), 'offline cloud printer must not start a LAN search');
  assert(text(byTest('unreachable')).includes('is offline'), 'says offline: ' + text(byTest('unreachable')));
  assert(!text(byTest('unreachable')).includes('didn'), 'no error text in the panel');
  for (let i = 0; i < 4; i++) await post({type: 'offline', error: "The U1 didn't answer through Snapmaker Cloud.", kind: 'cloud', seen: Date.now() / 1000 - 600});
  await settle();
  eq(toasts(), '', 'no toast while offline');
  eq(visibleBanners(), '', 'no banner while offline');
  assert(text(byTest('conn-state')).includes('Offline'), 'app bar: ' + text(byTest('conn-state')));
`);

test('cloud session held by another window: calm, and says so instead of "offline"', `
  await until(() => last('hello'), 'hello sent');
  const why = 'Snapmaker Cloud is connected in another OrcaSlicer window. This one connects once that window closes.';
  await fail(last('hello'), why, {kind: 'elsewhere', seen: null});
  await until(() => byTest('unreachable'), 'the panel');
  eq(byTest('unreachable').getAttribute('role'), 'status', 'a state, not an alert');
  assert(!last('discover'), 'offline cloud printer must not start a LAN search');
  assert(text(byTest('unreachable')).includes('another OrcaSlicer window'), 'says why: ' + text(byTest('unreachable')));
  assert(!text(byTest('unreachable')).includes('is offline'), 'never says the U1 is off: ' + text(byTest('unreachable')));
  await post({type: 'offline', error: why, kind: 'elsewhere', seen: null});
  await settle();
  eq(toasts(), '', 'no toast');
  eq(visibleBanners(), '', 'no banner');
`);

test('cloud session held after a live update: the reason is visible once and clears on recovery', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await post({type: 'offline', kind: 'elsewhere', error: 'Another window owns the session', seen: Date.now() / 1000});
  await settle();
  const reason = byTest('cloud-offline-why');
  assert(reason && text(reason).includes('another OrcaSlicer window'), 'the other window is identified');
  const box = reason.getBoundingClientRect();
  assert(box.height > 10 && box.width > 30 && box.bottom > 0 && box.top < innerHeight, 'the explanation is visible');
  eq(qa('#heads-why').length, 1, 'one explanation for the disabled controls');
  eq(toasts(), '', 'no toast');
  eq(visibleBanners(), '', 'no alert banner');
  assert(!last('discover'), 'no LAN search');
  await post({type: 'offline', kind: 'cloud', error: 'Offline'});
  await settle();
  assert(byTest('cloud-offline-why').classList.contains('oui-sr'), 'ordinary cloud downtime stays quiet');
  await post({type: 'status', data: VIEW()});
  await settle();
  assert(!byTest('cloud-offline-why'), 'reason gone after recovery');
`);

test('cloud U1 goes offline mid-session and back: state only, no toast, no banner, controls off with a reason', `
  await connect();
  await post({type: 'status', data: VIEW()});
  for (let i = 0; i < 5; i++) await post({type: 'offline', error: "The U1 didn't answer through Snapmaker Cloud.", kind: 'cloud', seen: Date.now() / 1000 - 120});
  await settle();
  eq(toasts(), '', 'no toast, however often it is said');
  eq(visibleBanners(), '', 'no banner');
  assert(text(byTest('conn-state')).includes('Offline · seen'), 'app bar says offline and when it was seen: ' + text(byTest('conn-state')));
  assert(byTest('cloud-offline-why') && text(byTest('cloud-offline-why')).includes('offline'), 'a reason for the controls (screen readers)');
  eq(byTest('cloud-offline-why').id, 'heads-why', 'controls point at it');
  eq(qa('#heads-why').length, 1, 'said once');
  assert(q('[data-load="0"]').disabled, 'printer commands off');
  eq(q('[data-load="0"]').getAttribute('aria-describedby'), 'heads-why', 'and point at the reason');
  assert(!byTest('estop').disabled, 'E-stop still tried');
  eq(byTest('target-alert').textContent.trim(), '', 'nothing announced assertively');
  await post({type: 'status', data: VIEW()});
  await settle();
  eq(toasts(), '', 'back online: silent');
  assert(!byTest('cloud-offline-why'), 'reason gone');
  assert(!text(byTest('conn-state')).includes('Offline'), 'app bar live again: ' + text(byTest('conn-state')));
`);

test('cloud sign-in problem: one banner with the way to Settings, closed stays closed', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await post({type: 'offline', error: "Snapmaker Cloud refused this account's printer connection.", kind: 'account'});
  await until(() => byTest('cloud-account'), 'account banner');
  assert(text(byTest('cloud-account')).includes('sign in again'), 'title: ' + text(byTest('cloud-account')));
  eq(toasts(), '', 'a banner, not a toast');
  await click(q('.oui-banner-close', byTest('cloud-account')));
  for (let i = 0; i < 3; i++) await post({type: 'offline', error: "Snapmaker Cloud refused this account's printer connection.", kind: 'account'});
  await settle();
  assert(!byTest('cloud-account'), 'stays closed while it lasts');
  eq(toasts(), '', 'no toast');
`);

test('notices: dismissals are keyed on the condition, survive a remount and are forgotten when it clears', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await post({type: 'offline', error: 'timed out'});
  await until(() => byTest('heads-why'), 'offline banner');
  await click(q('.oui-banner-close', byTest('heads-why')));
  assert(!byTest('heads-why'), 'closed');
  eq(sessionStorage.getItem('oui-banner:offline:u1:80'), '1', 'remembered under the printer, not a time (survives a reload)');
  await post({type: 'offline', error: 'timed out again'});
  assert(!byTest('heads-why'), 'stays closed while still offline');
  await post({type: 'status', data: VIEW()});
  eq(sessionStorage.getItem('oui-banner:offline:u1:80'), null, 'forgotten once the printer answers');
  await post({type: 'offline', error: 'timed out'});
  assert(byTest('heads-why') && text(byTest('heads-why')).includes('doesn'), 'shown again when it goes offline again');
  // the unconfirmed-use card is hidden (v-show) when empty, so its banner sees its condition clear
  const entry = id => ({id, at: null, spool: 7, grams: 1, head: 0, file: 'a.gcode', error: 'x', printer: 'u1:80', printer_name: 'Bench U1'});
  const usage = list => ({pending: [], unconfirmed: list, acknowledged: [], acknowledged_total: 0, save_error: '', restore_notice: ''});
  await until(() => last('cmd', 'usage'), 'usage asked');
  await reply(last('cmd', 'usage'), usage([entry('a')]));
  await click(q('.oui-banner-close', byTest('usage-banner')));
  assert(!byTest('usage-banner'), 'usage banner closed');
  eq(sessionStorage.getItem('oui-banner:unconfirmed:a'), '1', 'keyed on the entry ids');
`);

// ------------------------------------------------------------------ settings pages (one page per section)
const PAGES = ['general', 'printing', 'connection', 'printers', 'ai', 'cloud', 'printer', 'about'];
const PAGES_JS = `
const PAGES = ${JSON.stringify(PAGES)};
const link = id => q('.oui-settings-link[data-section="' + id + '"]');
const shown = () => PAGES.filter(id => q('#' + id) && !q('#' + id).hidden);
const onHeading = id => document.activeElement === q('#' + id + ' .oui-panel-title');
const listShown = () => getComputedStyle(q('.oui-settings-nav')).display !== 'none';
const pageShown = () => getComputedStyle(q('.oui-settings-body')).display !== 'none';
const CFG = () => post({type: 'config', mode: 'automagic', stored: {}, version: '0.7.0', spooler: {}, automations: [], settings: {mode: 'automagic'}});
`;
test('settings pages: list beside one page; a page opens with focus on its heading and is remembered', PAGES_JS + `
  await connect(); await CFG();
  await tab('settings');
  eq(qa('.oui-settings-link').map(e => e.dataset.section), PAGES, 'one page per section');
  eq(shown(), ['general'], 'only the first page');
  assert(listShown() && pageShown() && !byTest('settings-back').getClientRects().length, 'wide: list and page side by side, no Back');
  await click(link('printer'));
  eq(shown(), ['printer'], 'only Printer');
  assert(onHeading('printer'), 'focus on the page heading');
  assert(Object.entries(localStorage).some(([k, v]) => k.startsWith('oui-settings:') && v === 'printer'), 'last page stored');
  link('printer').focus(); await press('ArrowDown'); await settle();
  eq([shown(), document.activeElement.dataset.section], [['about'], 'about'], 'arrow keys move along the list');
  await click(link('general'));
  eq(qa('[data-test="save"]').length, 1, 'one save bar');
`);
test('AI assistants: each printer\'s AI control is sent on its own; the warning is a note, not a banner; calls are listed', PAGES_JS + `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic',
    ai: {available: true, printers: [{name: 'Garage U1', address: '10.0.0.5', level: 'off'}]}}});
  await tab('settings');
  await click(link('ai'));
  eq(shown(), ['ai'], 'AI assistants page');
  assert(byTest('ai-warn') && !q('#ai .oui-banner') && !byTest('ai-needs'), 'a plain warning, no banner; 2.6 needs no note');
  assert(text(byTest('ai-activity-none')).length > 0, 'no calls yet');
  await pick(q('[data-ai="10.0.0.5"]'), 'Full');
  eq([last('ai_control').host, last('ai_control').value], ['10.0.0.5', 'full'], 'the level for that printer');
  await post({type: 'ai_activity', items: [{at: 1700000000, op: 'pause', printer: 'Garage U1', ok: false}, {at: 1700000000, op: 'status', printer: 'Garage U1', ok: true}]});
  const rows = qa('[data-test="ai-activity"] li');
  eq(rows.length, 2, 'two calls listed');
  assert(text(rows[0]).includes('pause') && !q('[data-state="error"]', rows[0]), 'a refusal is a warning, never an error: ' + text(rows[0]));
  assert(q('[data-state="ok"]', rows[1]), 'a call that was done is ok');
`);
test('AI assistants: a level change that fails shows the stored level again (U1-014)', PAGES_JS + `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic',
    ai: {available: true, printers: [{name: 'Garage U1', address: '10.0.0.5', level: 'full'}]}}});
  await tab('settings');
  await click(link('ai'));
  await pick(q('[data-ai="10.0.0.5"]'), 'Off');
  eq(last('ai_control').value, 'off', 'sent');
  await fail(last('ai_control'), 'refused');
  await until(() => text(q('[data-ai="10.0.0.5"]')) === 'Full', 'Full again, never the Off that was not stored: ' + text(q('[data-ai="10.0.0.5"]')));
`);
test('Snapmaker Cloud: through the account the camera and touchscreen say they need the LAN', `
  await connect('extended');
  const why = 'Not available through Snapmaker Cloud: connect to the U1 on your network for this.';
  await post({type: 'status', data: VIEW({lan_only: why})});
  assert(byTest('camera').disabled && text(q('.oui-camera')).includes(why), 'no camera start that never answers: ' + text(q('.oui-camera')));
  assert(byTest('screen-show').disabled && text(byTest('screen-card')).includes(why), 'nor a touchscreen: ' + text(byTest('screen-card')));
  assert(!q('[data-load="0"]').disabled, 'the controls stay on');
`);
test('Snapmaker Cloud: through the account, Extended settings, file saves and previews say they need the LAN (r4 #11, #12, #25)', PAGES_JS + `
  const why = 'Not available through Snapmaker Cloud: connect to the U1 on your network for this.';
  await until(() => last('hello'), 'hello sent');
  await reply(last('hello'), {firmware: {kind: 'extended', version: '1'}, address: 'Snapmaker Cloud', printer: 'Shop', generation: 1, limits: {hotend: 320, bed: 110}, lan_only: why});
  await tab('settings');
  await click(link('printer'));
  await until(() => byTest('fw-remote'), 'the firmware card says why');
  assert(text(byTest('fw-remote')).includes('on your network'), text(byTest('fw-remote')));
  await settle();
  eq(cmds('ext_settings'), [], 'no Extended settings read that can only fail, even before the first status');
  await post({type: 'status', data: VIEW({lan_only: why})});
  await tab('files');
  await trees();
  await until(() => last('cmd', 'files'));
  await reply(last('cmd', 'files'), {...${JSON.stringify(FILES)}, files: [{name: 'benchy.gcode', size: 10, modified: 5, time: 60, thumb: '.thumbs/benchy.png'}]});
  await click(q('[data-file="gcodes/benchy.gcode"]'));
  await until(() => byTest('file-save'), 'details');
  assert(byTest('file-save').disabled, 'Save off');
  await settle();
  eq(cmds('thumbnail'), [], 'no preview asked for');
`);
test('Snapmaker Cloud: on official firmware the screen card says the cloud reason, not Requirements (r4 #25)', `
  await connect('stock');
  await post({type: 'status', data: VIEW({lan_only: 'Not available through Snapmaker Cloud: connect to the U1 on your network for this.'})});
  assert(text(byTest('screen-card')).includes('on your network'), text(byTest('screen-card')));
  assert(!byTest('screen-req'), 'no Requirements button under the cloud reason');
`);
test('Snapmaker Cloud: read-only status turns controls and E-stop off with the reason', `
  await connect();
  const why = "Not available through Snapmaker Orca's connection";
  await post({type: 'status', data: VIEW({read_only: why})});
  for (const sel of ['[data-load="0"]', '[data-unload="0"]', '[data-edit="0"]']) assert(q(sel).disabled, sel + ' disabled');
  assert(text(byTest('heads-why')).includes(why), 'the reason is shown: ' + text(byTest('heads-why')));
  assert(q('[data-test="estop"]').disabled, 'E-stop off too: nothing can be sent');
  assert(byTest('camera').disabled && text(q('.oui-camera')).includes(why), 'no camera that way, and it says why: ' + text(q('.oui-camera')));

  await EXPERT();
  await until(() => q('#console-cmd'), 'the console is on the expert dashboard');
  assert(q('#console-cmd').disabled && text(byTest('console')).includes(why), 'the console is off and says why: ' + text(byTest('console')));
  await tab('files');
  await settle();
  assert(text(byTest('files-read-only')).includes(why), 'the Files tab says why it is empty: ' + text(byTest('files-read-only')));
  eq(cmds('folders').length + cmds('files').length + cmds('timelapses').length, 0, 'no file list is asked for');
  assert(!byTest('timelapses'), 'no time-lapses card');
`);
test('multiACE preflight: opt-in is explicit and survives mode changes', PAGES_JS + `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [],
    settings: {mode: 'automagic', multiace_preflight: false, multiace_select: 'auto', multiace_tolerance: 'exact', multiace_text: {title: 'multiACE head-mode preflight',
      enable: 'Prepare head-mode jobs', help: 'Experimental, off by default.', note: 'Send only stores; no loads.'}}});
  await tab('settings');
  await click(link('printing'));
  const toggle = q('#multiace-preflight-toggle');
  assert(toggle && !toggle.checked, 'off by default');
  await click(toggle);
  assert(q('#multiace-preflight-toggle').checked, 'explicit opt-in');
  await click(q('[data-mode="expert"]'));
  await click(q('[data-mode="automagic"]'));
  assert(q('#multiace-preflight-toggle').checked, 'Automagic does not override explicit opt-in');
  assert(text(byTest('multiace_select')).includes('Auto') && text(byTest('multiace_tolerance')).includes('Exact'), 'spool choices editable in Automagic');
  await pick(byTest('multiace_select'), 'Manual');
  await pick(byTest('multiace_tolerance'), 'Near');
  await click(byTest('save'));
  eq(last('save_settings').settings.multiace_preflight, true, 'only explicit draft enables preflight');
  eq([last('save_settings').settings.multiace_select, last('save_settings').settings.multiace_tolerance], ['manual', 'near'], 'spool choices saved from Automagic');
`);

test('Spoolman location mirror: its own switch in Connection & Spoolman, saved from Automagic (U1-021)', PAGES_JS + `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [],
    settings: {mode: 'automagic', spoolman_mirror_location: false}});
  await tab('settings');
  await click(link('connection'));
  const sw = () => q('#sm-mirror-location');
  await until(sw, 'the switch on Connection & Spoolman');
  assert(!sw().checked && !sw().disabled, 'off and editable in Automagic');
  assert(text(q('#connection')).includes('Mirror loaded spools'), 'labelled');
  await click(sw());
  await click(byTest('save'));
  eq(last('save_settings').settings.spoolman_mirror_location, true, 'saved from Automagic');
`);

test('standby: Settings > Printing offers the corner move off by default and saves it (#311)', PAGES_JS + `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [],
    settings: {mode: 'automagic', standby_corner: false}});
  await tab('settings');
  await click(link('printing'));
  const sw = () => q('#standby-corner');
  await until(sw, 'the switch on Printing');
  assert(!sw().checked && !sw().disabled, 'off and editable');
  assert(text(byTest('standby-corner').closest('section') || q('#standby-settings')).includes('X5 Y5'), 'explained');
  await click(sw());
  await click(byTest('save'));
  eq(last('save_settings').settings.standby_corner, true, 'saved');
`);

test('external print setup: the saved choice and the active owner are distinct until restart', PAGES_JS + `
  await connect();
  const mode = (active, saved) => post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [],
    external_setup_active: active, pipeline: {on:true, preset:'U1'},
    settings: {mode:'automagic', external_print_setup:saved}});
  await mode(undefined, false);
  await tab('settings');
  await click(link('printing'));
  assert(!byTest('external-setup'), 'old host does not offer the option');
  await mode(false, false);
  const input = () => q('#external-setup');
  assert(input() && !input().checked && byTest('ps-on'), 'normal setup by default');
  await click(input());
  assert(!last('save_settings'), 'a draft leaves registration untouched');
  await click(byTest('save'));
  const request = last('save_settings');
  eq(request.settings.external_print_setup, true, 'explicit even in Automagic');
  await mode(false, true);
  await post({type:'reply', id:request.id, result:{saved:true}});
  assert(text(byTest('external-setup-status')).includes('Restart'), 'waiting to opt in');
  assert(!byTest('ps-on') && !byTest('ps-off'), 'never claim that a matching entry belongs to us');
  await mode(true, true);
  assert(input().checked && text(byTest('external-setup-status')).includes('LAN'), 'active and explains direct connection');
  assert(!byTest('ps-when') && !byTest('ps-agent'), 'no conflicting instructions');
  await mode(true, false);
  assert(text(byTest('external-setup-status')).includes('Restart'), 'waiting to opt out');
  await mode(false, false);
  assert(byTest('ps-on') && !byTest('external-setup-status'), 'normal setup restored');
`, { width: 380 });

test('switch to the U1 Control tab after a print: offered only when OrcaSlicer can, off by default, saved when turned on', PAGES_JS + `
  await connect();
  const showCfg = (can, on) => post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [],
    can_show_page: can, settings: {mode: 'automagic', show_tab_after_print: on}});
  await showCfg(false, false);
  await tab('settings');
  await click(link('printing'));
  assert(!byTest('show-tab-after-print'), 'an OrcaSlicer without show_page: no setting');
  await showCfg(true, false);
  await until(() => byTest('show-tab-after-print'), 'offered once OrcaSlicer can show the tab');
  assert(!q('#show-tab-after-print').checked, 'off by default');
  await click(q('#show-tab-after-print'));
  assert(q('#show-tab-after-print').checked, 'turned on');
  await click(byTest('save'));
  eq(last('save_settings').settings.show_tab_after_print, true, 'the switch is saved');
`);

test('Snapmaker Cloud: the switch saves at once; the chip says what Snapmaker Orca shows', PAGES_JS + `
  await connect();
  const cloudCfg = on => post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic',
    snapmaker_cloud: on, cloud_text: {title: 'Snapmaker Cloud (experimental)', help: 'Help.', enable: 'Use Snapmaker Cloud', note: 'Note.', read_only: 'Read-only.'}}});
  await cloudCfg(false);
  await tab('settings');
  await click(link('cloud'));
  eq(shown(), ['cloud'], 'its own page');
  assert(!byTest('cloud-chip'), 'off: no chip');
  await click(q('#c-cloud'));
  await until(() => last('save_settings'), 'saved at once');
  eq(last('save_settings').settings, {snapmaker_cloud: true}, 'the switch alone is sent, nothing typed elsewhere (r4 #15)');
  await reply(last('save_settings'), {saved: true});
  await cloudCfg(true);
  await until(() => last('cloud_state'), 'asks for the state');
  await reply(last('cloud_state'), {state: 'signed_out', text: 'Sign in to Snapmaker Orca to see your U1 through Snapmaker Cloud.'});
  await until(() => byTest('cloud-chip'), 'chip shown');
  assert(text(byTest('cloud-chip')).includes('Sign in'), 'the state in words: ' + text(byTest('cloud-chip')));
`, { lastPage: 'about' });
test('Snapmaker Cloud: the chip is read again each time its page opens, and a late answer never replaces a newer one', PAGES_JS + `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic',
    snapmaker_cloud: true, cloud_text: {title: 'Snapmaker Cloud (experimental)', help: 'Help.', enable: 'Use Snapmaker Cloud', note: 'Note.', read_only: 'Read-only.'}}});
  await tab('settings');
  const asks = () => sent().filter(m => m.type === 'cloud_state');
  await click(link('cloud'));
  await until(() => asks().length === 1, 'asks when the page opens');
  const first = asks()[0];
  await click(link('general'));
  await click(link('cloud'));
  await until(() => asks().length === 2, 'asks again when the page opens again');
  await reply(asks()[1], {state: 'connected', text: 'Connected to Workshop U1'});
  await until(() => byTest('cloud-chip'), 'chip shown');
  await reply(first, {state: 'not_running', text: "Snapmaker Orca isn't running."});
  await settle();
  assert(text(byTest('cloud-chip')).includes('Connected'), 'the older answer is dropped: ' + text(byTest('cloud-chip')));
`, { lastPage: 'about' });
const CLOUD_TEXT = "{title: 'Snapmaker Cloud (experimental)', help: 'Help.', enable: 'Use Snapmaker Cloud', note: 'Note.', account: 'Snapmaker account', " +
  "account_help: 'Never kept.', email: 'Email', password: 'Password', code: 'Code from the email', region: 'Region', region_global: 'Global', " +
  "region_cn: 'China mainland', sign_in: 'Sign in', send_code: 'Email me a code', code_sent: 'Code sent.', use_password: 'Use my password', " +
  "signed_in_as: 'Signed in as %s', sign_out: 'Sign out', printer: 'Printer', choose_printer: 'Choose your U1', no_printers: 'No printer.', reload: 'Reload'}";
test('Snapmaker Cloud: an unreachable cloud printer recovers through the account, without LAN discovery', PAGES_JS + `
  await until(() => last('hello'));
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [],
    settings: {mode: 'automagic', snapmaker_cloud: true, cloud_text: ${CLOUD_TEXT}}});
  await fail(last('hello'), 'Could not get a response.');
  await until(() => byTest('unreachable'));
  assert(!last('discover'), 'no local printer search for a cloud account');
  await click(btn('Open Settings', byTest('unreachable')));
  eq(shown(), ['cloud'], 'recover through Cloud settings');
`, { lastPage: 'about' });

test('Snapmaker Cloud: account setup has a direct path from the Dashboard without an external slicer', PAGES_JS + `
  await until(() => last('hello'));
  const cfg = gateway => post({type:'config', mode:'automagic', stored:{}, version:'t', spooler:{}, automations:[],
    settings:{mode:'automagic', snapmaker_cloud:true, snapmaker_gateway:gateway, cloud_text:{...${CLOUD_TEXT},
       gateway:'Also allow the read-only Snapmaker Orca connection', gateway_help:'Read only when it is open.', read_only:'Sign in to continue.'}}});
  await cfg(false);
  await fail(last('hello'), 'Sign in to continue.', {no_target:true});
  const first = byTest('target-banner');
  assert(text(first).includes('Snapmaker Cloud') && text(first).includes('Sign in to continue.'), text(first));
  assert(!sent().some(m=>m.type==='discover'), 'no automatic network discovery during cloud setup');
  await click(btn('Open Settings', first));
  await until(() => last('cloud_state'), 'goes straight to the account page');
  eq(shown(), ['cloud'], 'no LAN setup');
  assert(!q('#heads-why'), 'do not repeat a stale sign-in warning above the live cloud form');
  await reply(last('cloud_state'), {state:'sign_in',text:'Sign in below.',signed_in:false, email:'', region:'global'});
  await until(() => byTest('cloud-login'), 'direct login shown');
  eq(byTest('cloud-chip').dataset.state, 'idle', 'first use is neutral');
  assert(!q('#c-gateway').checked, 'gateway off by default');
  await type(byTest('cloud-email'),'owner@example.invalid');
  await type(byTest('cloud-password'),'temporary');
  await click(q('#c-gateway'));
  await until(() => last('save_settings'), 'explicit fallback');
  eq(last('save_settings').settings, {snapmaker_gateway:true}, 'the choice alone');
  await reply(last('save_settings'), {saved:true});
  await cfg(true);
  await until(() => sent().filter(m=>m.type==='cloud_state').length===2, 'reread optional status');
  await reply(last('cloud_state'), {state:'not_running',text:'Sign in here.',signed_in:false});
  assert(q('#c-gateway').checked, 'explicit choice confirmed');
  assert(!JSON.stringify(sent()).includes('temporary'), 'no password in ordinary messages');
  await cfg(false);
  await post({type:'config',mode:'automagic',stored:{},version:'t',spooler:{},automations:[],settings:{mode:'automagic',snapmaker_cloud:false,cloud_text:${CLOUD_TEXT}}});
  await cfg(false);
  await until(()=>sent().filter(m=>m.type==='cloud_state').length>=3, 'another direct state');
  await reply(last('cloud_state'), {state:'sign_in',text:'Sign in here.',signed_in:false});
  await until(()=>byTest('cloud-login'), 'form again');
  eq(byTest('cloud-password').value,'','password cleared when cloud disabled');
`, { lastPage:'about', width:380 });
test('Snapmaker Cloud: only the current account can supply a selection, including a late reload', PAGES_JS + `
  await connect();
  const cfg = choice => post({type:'config', mode:'automagic',stored:{},version:'t',spooler:{},automations:[],
    settings:{mode:'automagic', snapmaker_cloud:true,cloud_printer:choice,cloud_text:${CLOUD_TEXT}}});
  await cfg({sn:'U1SN0001',id:'1',name:'Earlier'});
  await tab('settings');
  await click(link('cloud'));
  await until(()=>last('cloud_state'), 'state');
  await reply(last('cloud_state'), {state:'no_printer',text:'The account is signed in. Choose the printer to use in Snapmaker Cloud.',signed_in:true,email:'long.printer.account.owner.for.layout.check@example.invalid',region:'global'});
  await until(()=>last('cloud_printers'), 'list');
  for (const node of [byTest('cloud-account'), q('.oui-status-label', byTest('cloud-chip'))]) {
    const r = node.getBoundingClientRect();
    assert(r.left >= 0 && r.right <= innerWidth && node.scrollWidth <= node.clientWidth + 1, 'readable cloud details: ' + text(node));
  }
  const owner='a'.repeat(64);
  await reply(last('cloud_printers'), {printers:[{id:'2',sn:'SN2',name:'Shop',model:'U1',owner,online:true}]});
  await click(byTest('cloud-printer')); await until(()=>q('.oui-select-overlay'), 'options');
  eq(qa('.oui-select-overlay [role=option]').map(text),['Shop (SN2)'],'old account disappears from a complete list');
  await click(q('.oui-select-overlay [role=option]'));
  await until(()=>last('save_settings'),'choice');
  eq(last('save_settings').settings.cloud_printer,{sn:'SN2',id:'2',name:'Shop',owner},'selection includes account binding');
`, { lastPage:'about', width:280 });
test('Snapmaker Cloud: sign in with email and password, choose the U1; the password is never kept in the page', PAGES_JS + `
  await connect();
  const cfg = (printer, ro) => post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic',
    snapmaker_cloud: true, cloud_printer: printer, cloud_text: {...${CLOUD_TEXT}, read_only: ro}}});
  await cfg({}, 'Read-only.');
  await tab('settings');
  await click(link('cloud'));
  await until(() => last('cloud_state'), 'asks for the state');
  await reply(last('cloud_state'), {state: 'not_running', text: "Snapmaker Orca isn't running.", signed_in: false, email: '', region: 'global'});
  await until(() => byTest('cloud-login'), 'the sign-in form');
  eq(byTest('cloud-chip').dataset.state, 'idle', 'signed out with no Snapmaker Orca: neutral, not a warning (U1-019)');
  assert(byTest('cloud-sign-in').disabled, 'nothing to send yet');
  await type(byTest('cloud-email'), 'me@example.com');
  await type(byTest('cloud-password'), 'hunter2');
  await settle();
  assert(!byTest('cloud-sign-in').disabled, 'filled: can sign in');
  await click(byTest('cloud-sign-in'));
  await until(() => last('cloud_sign_in'), 'sign-in sent');
  const asked = last('cloud_sign_in');
  eq([asked.email, asked.password, asked.region], ['me@example.com', 'hunter2', 'global'], 'what the plugin gets');
  await fail(asked, "Snapmaker didn't accept the sign-in: Incorrect account or password");
  await until(() => byTest('cloud-problem'), 'the reason is shown');
  assert(text(byTest('cloud-problem')).includes('Incorrect'), text(byTest('cloud-problem')));
  await click(byTest('cloud-sign-in'));
  await until(() => sent().filter(m => m.type === 'cloud_sign_in').length === 2, 'tried again');
  await reply(last('cloud_sign_in'), {signed_in: true, email: 'me@example.com', region: 'global'});
  await until(() => sent().filter(m => m.type === 'cloud_state').length === 2, 'state read again');
  assert(!byTest('cloud-password') || byTest('cloud-password').value === '', 'the password field is emptied');
  await reply(last('cloud_state'), {state: 'no_printer', text: 'Signed in. Choose your U1 below.', signed_in: true, email: 'me$&@example.com', region: 'global'});
  await until(() => byTest('cloud-account'), 'signed in');
  eq(text(byTest('cloud-account')), 'Signed in as me$&@example.com', 'the address as it is, never read as a pattern (U1-089)');
  eq(byTest('cloud-chip').dataset.state, 'warn', 'signed in without a U1 chosen: a warning');
  await until(() => last('cloud_printers'), 'asks for the printers');
  await reply(last('cloud_printers'), {printers: [{id: '42', sn: 'U1SN0001', name: 'Shop', model: 'U1', online: true}]});
  await pick(byTest('cloud-printer'), 'Shop (U1SN0001)');
  await until(() => last('save_settings'), 'the choice is saved at once');
  eq(last('save_settings').settings.cloud_printer, {sn: 'U1SN0001', id: '42', name: 'Shop'}, 'the U1 chosen');
  assert(!JSON.stringify(sent().filter(m => m.type !== 'cloud_sign_in')).includes('hunter2'), 'the password went only with the sign-in');
`, { lastPage: 'about' });
test('Snapmaker Cloud: sign in with an emailed code instead of the password', PAGES_JS + `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic',
    snapmaker_cloud: true, cloud_text: ${CLOUD_TEXT}}});
  await tab('settings');
  await click(link('cloud'));
  await until(() => last('cloud_state'), 'asks for the state');
  await reply(last('cloud_state'), {state: 'signed_out', text: 'Signed out.', signed_in: false});
  await until(() => byTest('cloud-email'), 'form');
  await type(byTest('cloud-email'), 'me@example.com');
  await pick(byTest('cloud-region'), 'China mainland');
  await click(byTest('cloud-send-code'));
  await until(() => last('cloud_send_code'), 'code asked for');
  eq([last('cloud_send_code').email, last('cloud_send_code').region], ['me@example.com', 'cn'], 'email and region');
  await reply(last('cloud_send_code'), {sent: true});
  await until(() => byTest('cloud-code'), 'the code field');
  assert(!byTest('cloud-password'), 'no password field meanwhile');
  await type(byTest('cloud-code'), '123456');
  await click(byTest('cloud-sign-in'));
  await until(() => last('cloud_sign_in'), 'sign-in sent');
  eq([last('cloud_sign_in').code, last('cloud_sign_in').password, last('cloud_sign_in').region], ['123456', undefined, 'cn'], 'the code, no password');
`, { lastPage: 'about' });
test('Snapmaker Cloud: signed in, controls are on; signing out asks again', PAGES_JS + `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic',
    snapmaker_cloud: true, cloud_printer: {sn: 'U1SN0001', id: '42', name: 'Shop'}, cloud_text: {...${CLOUD_TEXT}, read_only: ''}}});
  await settle();
  assert(byTest('estop') && !byTest('estop').disabled, 'E-stop usable through the account');
  await tab('settings');
  await click(link('cloud'));
  await until(() => last('cloud_state'), 'asks for the state');
  await reply(last('cloud_state'), {state: 'connected', text: 'Connected to Shop', signed_in: true, email: 'me@example.com', region: 'global'});
  await until(() => last('cloud_printers'), 'printers');
  await reply(last('cloud_printers'), {printers: []});
  await until(() => byTest('cloud-printer'), 'select');
  await click(byTest('cloud-sign-out'));
  await until(() => last('cloud_sign_out'), 'sign-out sent');
  await reply(last('cloud_sign_out'), {signed_in: false});
  await until(() => sent().filter(m => m.type === 'cloud_state').length === 2, 'state read again');
  await reply(last('cloud_state'), {state: 'signed_out', text: 'Signed out.', signed_in: false});
  await until(() => byTest('cloud-login'), 'the sign-in form again');
`, { lastPage: 'about' });
test('Snapmaker Cloud: a printer list asked for an earlier account never replaces the list of the account now', PAGES_JS + `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic',
    snapmaker_cloud: true, cloud_text: ${CLOUD_TEXT}}});
  await tab('settings');
  await click(link('cloud'));
  await until(() => last('cloud_state'), 'asks for the state');
  await reply(last('cloud_state'), {state: 'no_printer', text: 'Signed in. Choose your U1 below.', signed_in: true, email: 'a@example.com', region: 'global'});
  await until(() => last('cloud_printers'), 'the printers of a@ asked');
  const old = last('cloud_printers');
  document.dispatchEvent(new Event('visibilitychange'));   // back to the page: another window signed in as b@ meanwhile
  await until(() => sent().filter(m => m.type === 'cloud_state').length === 2, 'state read again');
  await reply(last('cloud_state'), {state: 'no_printer', text: 'Signed in. Choose your U1 below.', signed_in: true, email: 'b@example.com', region: 'global'});
  await until(() => sent().filter(m => m.type === 'cloud_printers').length === 2, 'the printers of b@ asked');
  await reply(last('cloud_printers'), {printers: [{id: '2', sn: 'SNB', name: 'B', model: 'U1', online: true}]});
  await reply(old, {printers: [{id: '1', sn: 'SNA', name: 'A', model: 'U1', online: true}]});   // a@'s answer, late
  await settle();
  await click(byTest('cloud-printer')); await until(() => q('.oui-select-overlay'), 'options open');
  eq(qa('.oui-select-overlay [role=option]').map(text), ['B (SNB)'], 'only the U1s of the account signed in now');
`, { lastPage: 'about' });
test('Snapmaker Cloud: a failed state read says why and offers Try again', PAGES_JS + `
  await connect();
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic',
    snapmaker_cloud: true, cloud_text: ${CLOUD_TEXT}}});
  await tab('settings');
  await click(link('cloud'));
  await until(() => last('cloud_state'), 'asks for the state');
  await fail(last('cloud_state'), 'no storage folder');
  await until(() => byTest('cloud-problem'), 'the reason');
  assert(text(byTest('cloud-problem')).includes('no storage folder'), 'says it: ' + text(byTest('cloud-problem')));
  await click(byTest('cloud-retry'));
  await until(() => sent().filter(m => m.type === 'cloud_state').length === 2, 'asked again');
  await reply(last('cloud_state'), {state: 'signed_out', text: 'Signed out.', signed_in: false});
  await until(() => byTest('cloud-login'), 'the sign-in form');
  assert(!byTest('cloud-problem'), 'the earlier failure is gone');
`, { lastPage: 'about' });
test('Snapmaker Cloud: E-stop and controls are off from the saved setting before any status arrives', `
  await connect();
  const why = "Not available through Snapmaker Orca's connection";
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic',
    snapmaker_cloud: true, cloud_text: {read_only: why}}});
  await settle();
  assert(byTest('estop') && byTest('estop').disabled, 'E-stop off while the status is still missing');
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic', snapmaker_cloud: false}});
  await settle();
  assert(!byTest('estop').disabled, 'a LAN printer keeps its E-stop with no status yet');
`);
test('settings pages: narrow shows the list, then one page with Back', PAGES_JS + `
  await connect(); await CFG();
  await tab('settings');
  assert(listShown() && !pageShown(), 'narrow: the list first');
  await click(link('connection'));
  assert(!listShown() && pageShown(), 'then the page alone');
  eq(shown(), ['connection'], 'Connection only');
  assert(onHeading('connection'), 'focus on its heading');
  assert(byTest('settings-back').getClientRects().length, 'Back shown');
  await click(byTest('settings-back'));
  assert(listShown() && !pageShown(), 'Back returns to the list');
  eq(document.activeElement, link('connection'), 'focus back on the page it came from');
`, { size: [600, 900] });
test('settings pages: the last page opens again; Plugin settings opens Print setup, also before the config came', PAGES_JS + `
  await connect();
  await tab('settings');
  eq(shown(), ['about'], 'remembered page');
  await tab('dash');
  await post({type: 'show_tab', tab: 'settings'});
  eq(shown(), ['about'], 'Print setup is not there yet: the page stays');
  await CFG();
  await until(() => shown()[0] === 'printing', 'Printing (with Print setup) opened once it exists');
  assert(onHeading('print-setup'), 'Print setup heading focused');
`, { lastPage: 'about' });
test('settings pages: with no printer the address entered in Connection is saved and connects', PAGES_JS + `
  await until(() => last('hello'));
  const first = last('hello');
  // The plugin sends the config along with the no-target answer (plugin.py hello), so Settings can save.
  await CFG();
  await fail(first, 'Select a Snapmaker U1 printer', {no_target: true});
  await click(btn('Open Settings'));
  eq(shown(), ['connection'], 'Connection page');
  await type(q('#c-host'), '192.0.2.10');
  assert(!byTest('save').disabled, 'Save is on');
  await click(byTest('save'));
  const save = last('save_settings');
  eq(save.settings.host, '192.0.2.10', 'address sent');
  await reply(save, {saved: true});
  await until(() => last('hello') !== first, 'saved: the page says hello again, which connects');
`, { lastPage: 'about' });
test('settings pages: Open Settings with no printer opens Connection', PAGES_JS + `
  await until(() => last('hello'));
  await fail(last('hello'), 'Select a Snapmaker U1 printer', {no_target: true});
  await click(btn('Open Settings'));
  eq(shown(), ['connection'], 'Connection page');
  assert(onHeading('connection'), 'heading focused');
`, { lastPage: 'about' });
const SAVE_CFG = `post({type: 'config', mode: 'automagic', stored: {}, version: '0.7.0', spooler: {}, automations: [{key: 'purifier', label: 'Top cover', help: 'h', automagic: 'auto', choices: ['auto', 'keep-warm', 'off']}],
  settings: {mode: 'automagic', host: 'u1.saved', api_key: '', printer_name: 'Bench U1', spoolman_url: '', purifier: 'auto'}})`;
test('settings pages: edits during Save remain visible and unsaved', PAGES_JS + `
  await connect(); await ${SAVE_CFG};
  await tab('settings'); await click(link('connection'));
  await type(q('#c-host'), '192.0.2.10');
  await click(byTest('save'));
  const first = last('save_settings');
  eq(first.settings.host, '192.0.2.10', 'first value submitted');
  await type(q('#c-host'), '192.0.2.20');
  await post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [],
    settings: {mode: 'automagic', host: first.settings.host, api_key: '', printer_name: 'Bench U1', spoolman_url: ''}});
  await reply(first, {saved: true});
  eq(q('#c-host').value, '192.0.2.20', 'later edit survived');
  assert(!byTest('save').disabled && !byTest('discard').disabled, 'new value still unsaved');
  await click(byTest('save'));
  eq(last('save_settings').settings.host, '192.0.2.20', 'second save submits the latest value');
  await type(q('#c-host'), '192.0.2.30');
  await fail(last('save_settings'), 'write refused');
  eq(q('#c-host').value, '192.0.2.30', 'a refusal also keeps the latest edit');
  await click(byTest('discard'));
  eq(q('#c-host').value, '192.0.2.10', 'Discard returns to the last successful save');
`);

test('settings pages: saved but the printer did not answer is no error (NEON M26)', PAGES_JS + `
  await connect(); await ${SAVE_CFG};
  await tab('settings');
  await click(link('connection'));
  await type(q('#c-host'), '192.0.2.10');
  await click(byTest('save'));
  await reply(last('save_settings'), {saved: true, connect_error: 'timed out'});
  await until(() => toasts().includes('timed out'), 'the reason is shown: ' + toasts());
  const toast = qa('.oui-toast').find(m => text(m).includes('timed out'));
  assert(toast.dataset.toastTone !== 'error', 'saved, so not in an error tone: ' + toast.dataset.toastTone);
`, { lastPage: 'about' });
test('settings pages: Save is off until something changed; the bar shows only where there is something to save, or a change waits', PAGES_JS + `
  await connect(); await ${SAVE_CFG};
  await tab('settings');
  await click(link('connection'));
  assert(byTest('save').disabled && byTest('discard').disabled, 'clean: Save and Discard off');
  eq(byTest('save').getAttribute('aria-describedby'), 'set-clean', 'Save says why it is off');
  assert(text(q('#set-clean')).includes('No changes to save'), 'nothing to save, said');
  q('#c-host').focus(); await press('Enter');
  eq(last('save_settings'), undefined, 'Enter saves nothing while nothing changed');
  for (const id of ['printing', 'printer', 'about']) { await click(link(id)); assert(!byTest('save'), id + ': no save bar (changes there apply at once)'); }
  await click(link('general'));
  assert(byTest('save'), 'General has the bar');
  await click(link('connection'));
  await type(q('#c-host'), 'u1.typed');
  assert(!byTest('save').disabled && !byTest('save').hasAttribute('aria-describedby'), 'Save on after an edit');
  await click(link('about'));
  assert(byTest('save') && text(q('.oui-settings-foot')).includes('Unsaved changes'), 'a waiting change keeps the bar on every page');
  await click(link('connection'));
  q('#c-host').focus(); await press('Enter');
  eq(last('save_settings')?.settings.host, 'u1.typed', 'Enter saves once something changed');
`);
test('settings pages: the older page ids open the page that now holds them, at that group', PAGES_JS + `
  await connect(); await CFG();
  await tab('settings');
  const HOMES = {mode: 'general', language: 'general', 'print-setup': 'printing', options: 'printing', connection: 'connection',
    calibration: 'printer', firmware: 'printer', requirements: 'about', about: 'about'};
  for (const [old, page] of Object.entries(HOMES)) {
    await click(link(page === 'general' ? 'about' : 'general'));
    location.hash = '#' + old; await sleep(50); await settle();
    eq(shown(), [page], '#' + old + ' opens ' + page);
    if (old !== page) assert(onHeading(old), '#' + old + ': focus on its group heading');
  }
  location.hash = '';
  await click(link('about'));
  await post({type: 'show_tab', tab: 'settings'});
  await until(() => shown()[0] === 'printing', 'openSettings("print-setup") opens Printing');
`);
test('settings: mode is one SelectButton; choices are words, not values', `
  await connect();
  await ${SAVE_CFG};
  await tab('settings');
  const group = byTest('mode');
  assert(group.classList.contains('oui-selectbutton'), 'a SelectButton');
  const pressed = () => qa('button', group).filter(b => b.getAttribute('aria-pressed') === 'true').map(text);
  eq(pressed(), ['Automagic'], 'Automagic chosen');
  assert(text(q('#mode')).includes('Top cover') && text(q('#mode')).includes('Auto') && !q('[data-auto]'), 'automagic: values read out, no fields');
  await click(q('[data-mode="expert"]'));
  eq(pressed(), ['Expert'], 'Expert chosen');
  assert(q('[data-auto="purifier"]') && text(q('[data-auto="purifier"]')).includes('Auto'), 'the choice shown as a word: ' + text(q('[data-auto="purifier"]')));
  assert(!byTest('save').disabled, 'a mode change waits for Save');
  await click(q('[data-mode="expert"]'));
  eq(pressed(), ['Expert'], 'pressing the chosen one keeps it');
  await click(q('[data-mode="automagic"]'));
  eq(pressed(), ['Automagic'], 'back to Automagic');
  assert(byTest('save').disabled, 'nothing changed any more');
`);
test('settings: About links the changes, the documentation, issues and licences; calibrations say what they do', `
  await connect(); await ${SAVE_CFG};
  await post({type: 'status', data: VIEW()});
  await tab('settings');
  const links = qa('a', byTest('about-links'));
  eq(links.map(a => text(a)), ['What’s new', 'Documentation', 'Report a problem', 'Licences'], 'four links');
  assert(links.every(a => a.href.startsWith('https://github.com/bloodf/u1control') && !a.target), 'the project pages');
  await click(links[3]);
  await until(() => last('open_url'), 'opened by the plugin, in the system browser: OrcaSlicer would load a link in the tab');
  eq(last('open_url').url, 'https://github.com/bloodf/u1control/blob/main/docs/credits.md', 'the licences page');
  assert(location.protocol !== 'https:', 'the page stayed');
  await reply(last('open_url'), {opened: false});
  await until(() => toasts().includes('docs/credits.md'), 'not opened: the address to copy');
  const cal = ['bed_mesh', 'input_shaper', 'flow'].map(k => q('[data-cal="' + k + '"]'));
  eq(new Set(cal.map(b => q('svg', b).innerHTML)).size, 3, 'a different icon each');
  assert(cal.every(b => text(q('.oui-formrow-label .oui-meta', b.closest('.oui-formrow'))).length > 20), 'one line each on what it does');
  eq(cal[0].getAttribute('aria-label'), 'Run the Bed mesh calibration', 'named for its calibration');
`);
// U1: what the shared dashboard scenarios need to know about this page.
const DASH_PLUGIN = `
// The shared scenarios arrange every widget, the console too: an expert's dashboard (the console is on the default only in Expert mode).
const STORE = dash => EXPERT(dash);
async function READY(dash) { await connect(); await STORE(dash); await post({type: 'status', data: VIEW()}); }
const DEFAULT_IDS = ['job', 'heads', 'temps', 'controls', 'camera', 'screen', 'console', 'bed_mesh'];
const DEFAULT_ORDER = ['job', 'heads', 'controls', 'temps', 'camera', 'screen', 'console', 'bed_mesh'];
const ALL_IDS = ['job', 'heads', 'temps', 'controls', 'camera', 'console', 'screen', 'files', 'bed_mesh', 'ace'];
const MOVER = 'camera', MOVER_FROM = '6 / span 4 | 9 / span 7', MOVE_COLS = -3, MOVER_TO = '9 / span 4 | 9 / span 7';
const CAM_W = 4, CAM_H = 7, TEMPS = 'temps', CONSOLE_LEAST = 'span 3 | span 5';
const OLD_DEFAULT = [{id: 'job', x: 0, y: 0, w: 12, h: 3}, {id: 'heads', x: 0, y: 3, w: 12, h: 10}, {id: 'controls', x: 0, y: 13, w: 8, h: 6},
  {id: 'camera', x: 8, y: 13, w: 4, h: 6}, {id: 'temps', x: 0, y: 19, w: 8, h: 7}, {id: 'screen', x: 8, y: 19, w: 4, h: 7}, {id: 'console', x: 0, y: 26, w: 12, h: 7}];
const MINE_CAMERA = '9 / span 4 | 14 / span 8';
// 0.16.0's default, also replaced while untouched
const DEFAULT_016 = [{id: 'job', x: 0, y: 0, w: 6, h: 2}, {id: 'heads', x: 0, y: 2, w: 6, h: 14}, {id: 'controls', x: 6, y: 0, w: 6, h: 4},
  {id: 'temps', x: 6, y: 4, w: 3, h: 8}, {id: 'camera', x: 9, y: 4, w: 3, h: 8}, {id: 'screen', x: 6, y: 12, w: 6, h: 4}, {id: 'console', x: 0, y: 16, w: 12, h: 6}];
// Narrow, a fan's field goes under its name instead of beside it.
const TEMPS_COMPACT = () => { const c = qa('.tf-fan-set', cell('temps')); return c.length > 0 && c.every(e => e.getBoundingClientRect().top >= e.parentElement.firstElementChild.getBoundingClientRect().bottom - 1); };
`;
const CONSOLE_CHECK = `
  assert(q('#console-cmd', cell('console')) && q('[role=log]', cell('console')), 'the command line and its log');
`;
const SETTINGS_CHECK = `
  await click(q('[data-settings="temps"]'));
  await click(q('input', q('[data-setting="chamber"]', byTest('dash-settings'))));
`;
const SETTINGS_AFTER = `
  assert(!text(cell('temps')).includes('Chamber'), 'the temperatures widget leaves the chamber out: ' + text(cell('temps')));
  eq(itemOf(saved(), 'temps').cfg, {chamber: false}, 'its setting is saved');
`;
// ------------------------------------------------------------------ the dashboard as a layout the user arranges (OuiDashboard)
// Real pointer input (Input.dispatchMouseEvent): HTML5 drag and drop never reaches a page in OrcaSlicer on macOS.
const DASH_JS = DASH_PLUGIN + `
const cell = id => q('.oui-dash-cell[data-widget="' + id + '"]');
const frame = id => q('[data-frame="' + id + '"]');
const handle = (id, h) => q('[data-frame="' + id + '"] [data-handle="' + h + '"]');
const place = id => { const c = cell(id); return c ? c.style.gridColumn + ' | ' + c.style.gridRow : null; };
// Outside edit mode a cell sits at row 1 and is as tall as its content (foundation 5.14): there only its column is its place.
const col = id => { const p = place(id); return p && p.split(' | ')[0]; };
const colOf = p => p.split(' | ')[0];
const step = () => (q('.oui-dash-grid').getBoundingClientRect().width + 12) / 12;
const ROW = 44;
const mouseAt = (type, x, y) => cdp({op: 'mouse', type, x, y});
async function grab(el, at) { el.scrollIntoView({block: 'center'}); await settle(); const r = el.getBoundingClientRect(); const p = at ? at(r) : [r.left + r.width / 2, r.top + r.height / 2]; await mouseAt('mousePressed', ...p); return p; }
async function dragBy(el, dx, dy, opts = {}) {
  const [x, y] = await grab(el, opts.at);
  for (let i = 1; i <= 5; i++) await mouseAt('mouseMoved', x + dx * i / 5, y + dy * i / 5);
  if (opts.during) await opts.during();
  await mouseAt('mouseReleased', x + dx, y + dy);
}
const saved = () => last('dashboard') && last('dashboard').value;
const itemOf = (st, id) => st.layouts[st.active].items.find(i => i.id === id);
const shown = () => qa('.oui-dash-cell').filter(c => c.getClientRects().length).map(c => c.dataset.widget);
async function menuItem(n) { await click(byTest('dash-menu')); await click(q('[data-menu="dash-' + n + '"]')); }
async function edit() { await click(byTest('dash-edit')); assert(q('.oui-dash-board[data-editing]'), 'edit mode on'); }
`;

test('dashboard: the console is a widget of the default layout and there is no Console tab', DASH_JS + `
  await READY();
  assert(!q('[data-tab="console"]'), 'no Console tab');
  assert(cell('console') && cell('console').contains(byTest('console')), 'the console sits in a dashboard cell');
  eq(shown(), DEFAULT_IDS, 'the default layout');
  assert(!q('.oui-dash-frame') && !q('.oui-dash-handle'), 'no frames or handles outside edit mode');
` + CONSOLE_CHECK);

test('dashboard: the bed mesh is read again only after a mesh was probed, not on every return (U1-093)', DASH_JS + `
  await READY({v: 1, active: 0, layouts: [{name: 'Mesh', items: [{id: 'bed_mesh', x: 0, y: 0, w: 3, h: 4}]}]});
  await until(() => last('cmd', 'bed_mesh'), 'reads the printer mesh');
  await reply(last('cmd', 'bed_mesh'), {points: [[-0.15, 0, 0.1], [-0.05, 0.02, 0.2]], origin: [20, 10], size: [160, 80], profile: 'default'});
  await until(() => byTest('bed-mesh-plot'), 'plot');
  await tab('settings'); await tab('dash'); await settle();
  eq(cmds('bed_mesh').length, 1, 'no second read for a return to the Dashboard');
  assert(byTest('bed-mesh-plot'), 'the plot stays');
  await post({type: 'status', data: VIEW({machine_state: 'BED_LEVELING', busy: true})});
  await post({type: 'status', data: VIEW()});
  await until(() => cmds('bed_mesh').length === 2, 'read again once the bed was probed');
`);

test('dashboard: bed mesh rotates by pointer and keyboard and fits a 3 by 4 widget', DASH_JS + `
  const layout = {v: 1, active: 0, layouts: [{name: 'Mesh', items: [{id: 'bed_mesh', x: 0, y: 0, w: 3, h: 4}]}]};
  await READY(layout);
  await until(() => last('cmd', 'bed_mesh'), 'reads the printer mesh');
  const mesh = {points: [[-0.15, 0, 0.1], [-0.05, 0.02, 0.2]], origin: [20, 10], size: [160, 80], profile: 'default'};
  await reply(last('cmd', 'bed_mesh'), mesh);
  const plot = byTest('bed-mesh-plot');
  const faces = () => qa('polygon', plot).map(p => p.getAttribute('points')).join(' ');
  eq(qa('polygon', plot).length, 18, 'coarse cells are subdivided for a smoother surface');
  eq(text(q('.u1-mesh-front', plot)), 'Bed front', 'the front edge is labelled');
  eq(qa('circle', plot).length, 6, 'each measured point has a marker');
  eq(text(q('circle title', plot)), '-0.150 mm', 'a measured height appears on its marker');
  assert(text(q('.u1-mesh-stats', cell('bed_mesh'))).includes('3 × 2 · default'), 'mesh size and profile');
  assert(text(q('.u1-mesh-span strong', cell('bed_mesh'))).includes('0.350 mm'), 'the displayed range is peak to peak');
  const plate = () => byTest('bed-mesh-plate').getAttribute('d');
  const framing = plot.getAttribute('viewBox');
  const scale = plot.getScreenCTM().a;
  const meshTop = () => Math.min(...qa('polygon', plot).map(p => p.getBBox().y));
  const withRelief = meshTop();
  const flatPlate = plate();
  const vertices = () => plate().slice(1, -1).split(' ').map(pair => pair.split(',').map(Number));
  const straight = vertices();
  assert(Math.abs(straight[0][1] - straight[1][1]) < 0.001, 'the front is level in the starting view');
  assert(Math.abs(straight[2][0] - straight[3][0]) < 0.001, 'no skew across the width of the bed');
  await click(byTest('bed-mesh-refresh'));
  await reply(last('cmd', 'bed_mesh'), {...mesh, points: [[0, 0, 0], [0, 0, 0]]});
  const relief = Math.abs(meshTop() - withRelief);
  assert(relief > 0.5 && relief < 7, 'the measured relief is visible and shallow');
  eq(plate(), flatPlate, 'the rigid base does not move with the height measurements');
  await click(byTest('bed-mesh-refresh'));
  await reply(last('cmd', 'bed_mesh'), mesh);
  const footprint = plate(), sample = faces();
  await click(byTest('bed-mesh-refresh'));
  await reply(last('cmd', 'bed_mesh'), {...mesh, origin: [85, 40]});
  eq(plate(), footprint, 'the U1 plate stays in the same position');
  assert(faces() !== sample, 'the measured surface moves with its printer coordinates');
  eq(qa('figcaption span', byTest('bed-mesh')).map(text).filter(Boolean), ['Lower', 'Higher'], 'the colour scale identifies low and high points');
  const before = faces();
  plot.focus();
  await cdp({op: 'key', key: 'ArrowRight'});
  assert(faces() !== before && plate() !== footprint, 'arrow keys rotate the mesh and plate together');
  const turned = faces();
  await dragBy(q('.u1-mesh-front', plot), 30, 12);
  assert(faces() !== turned, 'dragging from the front label rotates');
  eq(window.getSelection().toString(), '', 'the front label is not selected');
  eq(plot.getAttribute('viewBox'), framing, 'rotation keeps the camera framing');
  eq(plot.getScreenCTM().a, scale, 'rotation keeps the scale on screen');
  const rotated = vertices();
  for (const [a, b, dimension] of [[0, 1, 0], [0, 1, 1], [2, 3, 0], [2, 3, 1]]) {
    const count = rotated.length;
    const opposite = (i) => (i + count / 2) % count;
    assert(Math.abs(rotated[b][dimension] - rotated[a][dimension]
      + rotated[opposite(b)][dimension] - rotated[opposite(a)][dimension]) < 0.001,
      'opposite bed edges remain parallel and equal');
  }
  for (let i = 0; i < 10; i++) plot.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown'}));
  await settle();
  const ink = plot.getBBox(), svgBounds = plot.viewBox.baseVal;
  assert(ink.x >= svgBounds.x && ink.y >= svgBounds.y && ink.x + ink.width <= svgBounds.x + svgBounds.width &&
    ink.y + ink.height <= svgBounds.y + svgBounds.height, 'the plate, mesh and labels fit');
  const body = q('.oui-panel-body', cell('bed_mesh'));
  assert(body.scrollHeight <= body.clientHeight + 1 && body.scrollWidth <= body.clientWidth + 1, 'the graph fits');
  await edit();
  eq(place('bed_mesh'), '1 / span 3 | 1 / span 4', 'a three-column, four-row layout is retained');
  await click(byTest('dash-cancel'));
  await click(byTest('bed-mesh-refresh'));
  await reply(last('cmd', 'bed_mesh'), null);
  assert(!byTest('bed-mesh-plot') && text(byTest('bed-mesh')).includes('No active bed mesh'), 'an empty reply clears the plot');
`);

test('dashboard: drag a widget with the pointer; the others make room; Escape puts it back', DASH_JS + `
  await READY();
  await edit();
  eq(place(MOVER), MOVER_FROM, 'starts at its default place');
  const before = JSON.stringify(qa('.oui-dash-cell').map(c => [c.dataset.widget, c.style.gridColumn]));
  await dragBy(frame(MOVER), -MOVE_COLS * step(), 0, { during: async () => { await settle();
    assert(q('.oui-dash-slot'), 'the place it would land is marked');
    assert(cell(MOVER).dataset.dragged !== undefined && cell(MOVER).style.transform.includes('translate'), 'the widget follows the pointer'); } });
  await settle();
  eq(place(MOVER), MOVER_TO, 'dropped where the pointer left it');
  assert(!q('.oui-dash-slot'), 'no marker after the release');
  const cells = qa('.oui-dash-cell').map(c => c.getBoundingClientRect());
  assert(cells.every((a, i) => cells.every((b, j) => i === j || a.right <= b.left + 1 || b.right <= a.left + 1 || a.bottom <= b.top + 1 || b.bottom <= a.top + 1)), 'no widgets overlap');
  // a drag cancelled with Escape changes nothing
  const now = place(MOVER);
  const [x, y] = await grab(frame(MOVER));
  for (let i = 1; i <= 4; i++) await mouseAt('mouseMoved', x + i * step(), y + i * ROW);
  await cdp({op: 'key', key: 'Escape'});
  await mouseAt('mouseReleased', x + 4 * step(), y + 4 * ROW);
  eq(place(MOVER), now, 'Escape cancels the drag');
  eq(last('dashboard'), undefined, 'nothing stored before Save');
  await click(byTest('dash-cancel'));
  eq(JSON.stringify(qa('.oui-dash-cell').map(c => [c.dataset.widget, c.style.gridColumn])), before, 'Cancel drops the edit');
`);

test('dashboard: resize from a corner and from an edge snaps to the grid, keeps a least size and is saved', DASH_JS + `
  await READY();
  await edit();
  await dragBy(handle('camera', 'se'), 2 * step(), 2 * ROW);
  eq(place('camera').replace(/\\d+ \\/ /g, ''), 'span ' + (CAM_W + 2) + ' | span ' + (CAM_H + 2), 'the corner grows width and height by whole cells');
  await dragBy(handle('camera', 's'), 0, -1 * ROW);
  eq(place('camera').split(' | ')[1].replace(/\\d+ \\/ /, ''), 'span ' + (CAM_H + 1), 'the bottom edge changes the height only');
  await dragBy(handle('camera', 'w'), 2 * step(), 0);
  eq(place('camera').split(' | ')[0].replace(/\\d+ \\/ /, ''), 'span ' + CAM_W, 'the left edge changes the width and the column');
  await dragBy(handle('camera', 'se'), -12 * step(), -12 * ROW);
  eq(place('camera').replace(/\\d+ \\/ /g, ''), 'span 3 | span 4', 'not smaller than the least size of the camera');
  await click(byTest('dash-save'));
  const cam = itemOf(saved(), 'camera');
  eq([cam.w, cam.h], [3, 4], 'the size is saved');
  assert(!q('.oui-dash-board[data-editing]'), 'Save ends edit mode');
  eq(col('camera').replace(/\\d+ \\/ /g, ''), 'span 3', 'and stays after it');
`);

test('dashboard: widget content follows its size: the camera keeps its shape, the console shows more lines, temperatures go compact', DASH_JS + `
  await READY();
  const ratio = () => { const r = q('.oui-camera', cell('camera')).getBoundingClientRect(); return r.width / r.height; };
  assert(Math.abs(ratio() - 16 / 9) < 0.05, 'camera 16:9: ' + ratio());
  const logH = () => byTest('console-log').getBoundingClientRect().height;
  const small = logH();
  await edit();
  await dragBy(handle('camera', 'e'), 3 * step(), 0);
  await dragBy(handle('console', 's'), 0, 4 * ROW);
  if (!cell(TEMPS)) { await click(byTest('dash-add')); await click(q('[data-add="' + TEMPS + '"]')); }
  await dragBy(handle(TEMPS, 'e'), -12 * step(), 0);
  await dragBy(handle(TEMPS, 's'), 0, -12 * ROW);
  await click(byTest('dash-save'));
  assert(Math.abs(ratio() - 16 / 9) < 0.05, 'camera still 16:9 when wider: ' + ratio());
  assert(logH() > small + 3 * ROW, 'a taller console has a taller log: ' + small + ' -> ' + logH());
  assert(TEMPS_COMPACT(), 'a small temperatures widget is compact');
  await edit();
  await click(q('[data-settings="camera"]'));
  await pick(q('[data-setting="aspect"]', byTest('dash-settings')), '4:3');
  await click(byTest('dash-save'));
  eq(itemOf(saved(), 'camera').cfg, {aspect: '4/3'}, 'the setting is saved');
  assert(Math.abs(ratio() - 4 / 3) < 0.05, 'camera 4:3: ' + ratio());
`);

test('dashboard: keyboard moves, resizes and removes; the catalogue adds; settings apply', DASH_JS + `
  await READY();
  await edit();
  await click(byTest('dash-add'));
  const cat = byTest('dash-catalogue');
  eq(qa('[data-widget]', cat).map(e => e.dataset.widget), ALL_IDS, 'every widget is in the catalogue');
  assert(!q('[data-add="console"]', cat) && q('[data-add="files"]', cat), 'widgets on the layout are marked, the others can be added');
  await click(q('[data-add="files"]', cat));
  assert(cell('files') && frame('files'), 'added');
  frame('files').focus();
  const at = () => cell('files').style.gridColumn;
  const was = at();
  await cdp({op: 'key', key: 'ArrowRight'}); await cdp({op: 'key', key: 'ArrowRight'});
  assert(at() !== was, 'arrows move it: ' + was + ' -> ' + at());
  eq(document.activeElement, frame('files'), 'focus stays on the widget');
  const w = () => Number(/span (\\d+)/.exec(cell('files').style.gridColumn)[1]);
  const w0 = w();
  await cdp({op: 'key', key: 'ArrowLeft', shift: true});
  eq(w(), w0 - 1, 'Shift and an arrow resize');
  assert(text(q('.oui-dash-board > .oui-sr')).includes('column'), 'the new place is said');
  await cdp({op: 'key', key: 'Delete'});
  assert(!cell('files'), 'Delete removes it');
  await click(q('[data-remove="console"]'));
  assert(!cell('console'), 'Remove takes a widget off');
  assert(byTest('dash-catalogue'), 'the catalogue stays open');
  await click(q('[data-add="console"]'));
  await click(q('[data-settings="console"]'));
  await pick(q('[data-setting="lines"]', byTest('dash-settings')), '100');
` + SETTINGS_CHECK + `
  await click(byTest('dash-save'));
  eq(itemOf(saved(), 'console').cfg.lines, 100, 'console keeps 100 lines');
  assert(!itemOf(saved(), 'files'), 'the removed widget is not saved');
` + SETTINGS_AFTER);

test('dashboard: named layouts are created, switched, renamed, reset and deleted, and come back after a reload', DASH_JS + `
  await READY();
  await edit();
  await menuItem('new');
  await type(q('[data-test="dash-name"]'), 'default');
  await click(byTest('dash-name-ok'));
  assert(text(byTest('dash-strip')).includes('Another layout has this name'), 'a name in use is refused');
  await type(q('[data-test="dash-name"]'), 'Watch');
  await click(byTest('dash-name-ok'));
  eq(saved().layouts.map(l => l.name), ['Default', 'Watch'], 'created');
  eq(saved().active, 1, 'and opened');
  await click(q('[data-remove="console"]'));
  await click(q('[data-remove="' + MOVER + '"]'));
  await click(byTest('dash-save'));
  eq(shown().includes('console'), false, 'Watch has no console');
  await pick(byTest('dash-layout'), 'Default');
  eq(saved().active, 0, 'switching is stored');
  assert(cell('console'), 'Default still has its console');
  await pick(byTest('dash-layout'), 'Watch');
  await edit();
  await menuItem('rename');
  await type(q('[data-test="dash-name"]'), 'Camera view');
  await press('Enter');
  eq(saved().layouts.map(l => l.name), ['Default', 'Camera view'], 'renamed');
  await click(byTest('dash-reset'));
  eq(shown(), DEFAULT_IDS, 'reset brings the default widgets back');
  await click(byTest('dash-cancel'));
  eq(shown().includes('console'), false, 'a reset is kept only by Save');
  await edit();
  await menuItem('delete');
  await click(byTest('dash-delete-ok'));
  eq(saved().layouts.map(l => l.name), ['Default'], 'deleted');
  assert(!byTest('dash-delete') || byTest('dash-delete').disabled, 'the last layout cannot be deleted');
  await click(byTest('dash-cancel'));
  // a second layout to bring back after the reload
  await edit();
  await menuItem('new');
  await type(q('[data-test="dash-name"]'), 'Night');
  await press('Enter');
  await click(q('[data-remove="camera"]'));
  await click(byTest('dash-save'));
  return { carry: saved() };
`, { after: DASH_JS + `
  await READY(CARRY);
  eq(q('.oui-dash-pick .oui-select-label') && text(q('.oui-dash-pick .oui-select-label')), 'Night', 'the open layout is the one saved');
  assert(!cell('camera') && cell('console'), 'its widgets as saved');
  await pick(byTest('dash-layout'), 'Default');
  assert(cell('camera'), 'the other layout is there too');
` });

test('dashboard: a stored layout is checked: unknown widgets dropped, sizes brought within limits, broken data gives the default', DASH_JS + `
  await READY({v: 1, active: 0, layouts: [{name: 'Mine', items: [{id: 'ghost', x: 0, y: 0, w: 4, h: 4}, {id: 'camera', x: 9, y: 3, w: 99, h: 1}, {id: 'console', x: 0, y: 0, w: 2, h: 2, cfg: {lines: 7}}]}]});
  eq(shown().sort(), ['camera', 'console'], 'the unknown widget is dropped');
  await edit();
  eq(place('camera').replace(/\\d+ \\/ /g, ''), 'span 12 | span 4', 'too wide and too short: brought within limits');
  eq(place('console').replace(/\\d+ \\/ /g, ''), CONSOLE_LEAST, 'the least size of the console');
  await click(byTest('dash-cancel'));
  await STORE('not a dashboard');
  eq(shown(), DEFAULT_IDS, 'broken data: the default layout');
`);

test('dashboard: a widget is maximised and restored', DASH_JS + `
  await READY();
  await click(q('[data-test="widget-max"]', cell('console')));
  eq(shown(), ['console'], 'only the console');
  assert(cell('console').getBoundingClientRect().height > 400, 'as tall as the window allows');
  await cdp({op: 'key', key: 'Escape'});
  eq(shown(), DEFAULT_IDS, 'Escape restores the dashboard');
`);

test('dashboard: a narrow window shows one column in reading order and is not edited', DASH_JS + `
  await READY();
  assert(q('.oui-dash-grid[data-narrow]'), 'one column');
  const tops = DEFAULT_ORDER.map(id => cell(id).getBoundingClientRect().top);
  assert(tops.every((t, i) => !i || t > tops[i - 1]), 'in reading order: ' + tops.join());
  assert(byTest('dash-edit').disabled, 'Edit layout is off');
`, { size: [480, 900] });


test('dashboard: a layout still as the first default gets the new one; an arranged one stays; Reset gives the new one', DASH_JS + `
  await READY({v: 1, active: 0, layouts: [{name: 'Default', items: OLD_DEFAULT}, {name: 'Mine', items: OLD_DEFAULT.map(i => i.id === 'camera' ? {...i, h: i.h + 2} : i)}]});
  eq(shown(), DEFAULT_IDS, 'the untouched default shows the new default');
  eq(col(MOVER), colOf(MOVER_FROM), 'at its new place');
  await pick(byTest('dash-layout'), 'Mine');
  eq(col('camera'), colOf(MINE_CAMERA), 'the arranged layout is as it was saved');
  await edit();
  await click(byTest('dash-reset'));
  await click(byTest('dash-save'));
  eq(saved().layouts[1].items.map(i => i.id), DEFAULT_IDS, 'Reset to default gives the new default');
  eq(col(MOVER), colOf(MOVER_FROM), 'with its places');
`);
test('dashboard: 0.16.0\'s untouched default gets the arranged one; with multiACE the filament units join under the toolheads', DASH_JS + `
  await READY({v: 1, active: 0, layouts: [{name: 'Default', items: DEFAULT_016}]});
  eq(shown(), DEFAULT_IDS, 'the new default');
  eq(col(MOVER), colOf(MOVER_FROM), 'camera at its new place');
  await post({type: 'status', data: {...VIEW(), ace: {mode: 'multi', swapping: false, heads: {'0': [0, 1]}, units: []}}});
  await settle();
  eq(col('ace'), '1 / span 5', 'filament units under the toolheads');
  eq(col(MOVER), colOf(MOVER_FROM), 'nothing else moved');
`);
const SCREEN_SHOWN = `
  await click(byTest('screen-show'));
  await post({type: 'screen', image: '${SCREEN_PNG}'});
  await until(() => { const i = q('.u1-view-screen img'); return i && i.complete && i.naturalWidth; }, 'the picture loads');
`;
test('printer screen on the dashboard: bottom row beside the camera; a click on the picture is sent in its own pixels', DASH_JS + `
  await connect('extended');
  await EXPERT();
  await post({type: 'status', data: VIEW()});
` + SCREEN_SHOWN + `
  const r = id => cell(id).getBoundingClientRect(), s = r('screen'), cam = r('camera'), c = r('console');
  assert(Math.abs(s.top - cam.top) < 120 && s.left >= cam.right - 1, 'the screen sits beside the camera, in the bottom row: ' + JSON.stringify([s.top, cam.top, s.left, cam.right]));
  assert(s.top >= r('controls').bottom - 1 && s.bottom <= c.top + 1, 'under the controls, above the console');
  const f = q('.u1-view-screen').getBoundingClientRect(), i = q('.u1-view-screen img').getBoundingClientRect();
  assert(f.bottom <= s.bottom + 1 && f.right <= s.right + 1 && i.height <= f.height + 1, 'the picture is not cut off by its widget');
  await mouse(q('.u1-view-screen img'));   // the centre: 480 x 320 -> 240, 160
  await until(() => cmds('screen_touch').length, 'a touch is sent');
  const near = (a, x, y) => Math.abs(a.x - x) <= 1 && Math.abs(a.y - y) <= 1;   // the click lands on a CSS pixel
  assert(near(cmds('screen_touch').at(-1).args, 240, 160), 'the centre of the picture: ' + JSON.stringify(cmds('screen_touch').at(-1).args));
  await reply(last('cmd', 'screen_touch'), true);   // the first touch is done: the page takes the next
  const j = q('.u1-view-screen img').getBoundingClientRect(), k = j.width / 480;   // after the first click scrolled it into view
  await cdp({op: 'clickAt', x: j.left + 120 * k, y: j.top + 80 * k});   // a quarter in: 120, 80
  await until(() => cmds('screen_touch').length === 2, 'the second touch is sent');
  assert(near(cmds('screen_touch').at(-1).args, 120, 80), 'a point off the centre keeps its place: ' + JSON.stringify(cmds('screen_touch').at(-1).args));
`, { size: [1280, 800] });

test('printer screen in a narrow window: after the camera, before the console; a click is sent in the picture pixels', DASH_JS + `
  await connect('extended');
  await EXPERT();
  await post({type: 'status', data: VIEW()});
` + SCREEN_SHOWN + `
  assert(q('.oui-dash-grid[data-narrow]'), 'one column');
  const top = id => cell(id).getBoundingClientRect().top;
  assert(top('camera') < top('screen') && top('screen') < top('console'), 'reading order: ' + [top('camera'), top('screen'), top('console')]);
  const f = q('.u1-view-screen').getBoundingClientRect();
  assert(Math.abs(f.width / f.height - 1.5) < 0.02, 'the frame keeps 3:2: ' + f.width + 'x' + f.height);
  await mouse(q('.u1-view-screen img'));
  await until(() => cmds('screen_touch').length, 'a touch is sent');
  const a = cmds('screen_touch').at(-1).args;
  assert(Math.abs(a.x - 240) <= 1 && Math.abs(a.y - 160) <= 1, 'the centre of the picture: ' + JSON.stringify(a));
`, { size: [480, 900] });

for (const size of [[900, 800], [1280, 800], [1400, 900], [1920, 1080]]) test(`dashboard: at ${size.join('x')} no widget of the default layout clips or scrolls inside`, DASH_JS + `
  await READY();
  const bad = qa('.oui-dash-cell').map(c => [c.dataset.widget, q('.oui-panel-body', c)]).filter(([, b]) => b && (b.scrollHeight > b.clientHeight + 1 || b.scrollWidth > b.clientWidth + 1))
    .map(([id, b]) => id + ' ' + b.scrollHeight + '/' + b.clientHeight);
  eq(bad, [], 'every widget fits');
  const out = ['temps', 'heads'].flatMap(id => { const c = cell(id), r = c.getBoundingClientRect(); return qa('.tf-fans > *, .tf-cover > div, button', c).filter(e => e.getBoundingClientRect().width && e.getBoundingClientRect().right > r.right + 1).map(e => id + ' ' + e.className); });
  eq(out, [], 'fan setters, cover readouts and Change buttons stay inside their widget');
`, { size });


test('dashboard: a stored size too small for its content shows all of it and is kept as stored', DASH_JS + `
  await READY({v: 1, active: 0, layouts: [{name: 'Tiny', items: [{id: 'job', x: 0, y: 0, w: 6, h: 2}, {id: 'console', x: 0, y: 2, w: 12, h: 6}]}]});
  const body = q('.oui-panel-body', cell('job'));
  assert(body.scrollHeight <= body.clientHeight + 1 && cell('job').getBoundingClientRect().height > 76, 'its rows grew to the content: ' + cell('job').getBoundingClientRect().height);
  await edit();
  eq(place('job'), '1 / span 6 | 1 / span 2', 'its stored size is not changed');
  eq(last('dashboard'), undefined, 'nothing is saved');
`);

// ------------------------------------------------------------------ toolhead cards: multi-colour, unnamed filament, no gap
// The fake U1 of the GUI tests: T2 a three-colour silk (filament_color_multi), T4 loaded but never named (all NONE).
for (const size of [[1440, 1000], [1920, 1080]]) test(`toolheads at ${size.join('x')}: every colour of a multi-colour spool, unnamed filament is not empty, no gap inside a card`, DASH_JS + `
  await READY();
  await post({type: 'status', data: VIEW({feed: [0, 1, 2, 3].map(() => ({state: 'load_finish'})), heads: [
    head('PLA', {index: 0, colour: '#E53935', colours: ['#E53935']}),
    head('PLA', {index: 1, sub_type: 'Silk', colour: '#FF0000', colours: ['#FF0000', '#00FF00', '#0000FF']}),
    head('PLA', {index: 2, sub_type: 'Silk', colour: '#FDD835', colours: ['#FDD835']}),
    {index: 3, loaded: false, unnamed: true, type: '', vendor: '', sub_type: '', colour: '#FFFFFF', colours: ['#FFFFFF'], official: false}]})});
  const cards = qa('.hc', cell('heads'));
  eq(cards.length, 4, 'four cards');
  const RGB = ['rgb(255, 0, 0)', 'rgb(0, 255, 0)', 'rgb(0, 0, 255)'];
  const strip = getComputedStyle(q('.oui-slot-strip', cards[1])).backgroundImage;
  assert(RGB.every(c => strip.includes(c)), 'T2: the strip shows every colour: ' + strip);
  const paint = q('.oui-spool', cards[1]).style.getPropertyValue('--oui-spool-paint').toUpperCase();
  assert(['#FF0000', '#00FF00', '#0000FF'].every(c => paint.includes(c)), 'T2: so does the spool: ' + paint);
  assert(!getComputedStyle(q('.oui-slot-strip', cards[0])).backgroundImage.includes('gradient'), 'T1: one colour, no segments');
  assert(cards[3].hasAttribute('data-unnamed') && !cards[3].hasAttribute('data-empty'), 'T4: loaded, not empty');
  assert(text(cards[3]).includes('Unnamed filament') && !text(cards[3]).includes('No filament') && !/\\bEmpty\\b/.test(text(cards[3])), 'T4 says so: ' + text(cards[3]));
  assert(q('.oui-slot-strip', cards[3]) && q('.oui-spool', cards[3]).style.getPropertyValue('--oui-spool-paint').toUpperCase() === '#FFFFFF', 'T4: in its colour');
  for (const [a, b] of [[0, 1], [2, 3]]) {
    const ra = cards[a].getBoundingClientRect(), rb = cards[b].getBoundingClientRect();
    eq([Math.round(ra.top), Math.round(ra.height)], [Math.round(rb.top), Math.round(rb.height)], 'T' + (a + 1) + ' and T' + (b + 1) + ' share a row');
    const inner = c => { const acts = q('.oui-slot-actions', c); return Math.round(acts.getBoundingClientRect().top - acts.previousElementSibling.getBoundingClientRect().bottom); };
    const gaps = [inner(cards[a]), inner(cards[b])];
    assert(Math.min(...gaps) <= 8, 'the fuller card of the row has its actions right after its content: ' + gaps);
    assert(Math.max(...gaps) <= 48, 'the other only what its neighbour has more: ' + gaps);
  }
  const body = q('.oui-panel-body', cell('heads'));
  assert(body.scrollHeight <= body.clientHeight + 1, 'the widget still fits its content');
`, { size });

test('spool chooser: a colour with several spools opens a dialog fullest first; material chips start at the head’s; unlink', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'spools'), 'spools asked');
  const row = (id, colour, material, remaining) => ({id, name: 'Spool ' + id, vendor: 'Acme', material, colour, remaining, initial: 1000});
  await reply(last('cmd', 'spools'), {spools: [row(21, '#E5484D', 'PLA', 100), row(22, '#e5484d', 'PLA+', 800), row(23, '#e5484d', 'PLA', null),
    row(24, '#3e63dd', 'PETG', 500), row(25, '#111111', 'ABS', 900)], bindings: {}, via: 'direct'});
  await click(q('[data-pick="1"]'));   // T2 holds PLA
  const panel = () => q('[data-pick-panel="1"]');
  await until(panel, 'picker open');
  eq(text(q('.oui-spick-mat[aria-pressed="true"]', panel())), 'PLA', 'the material chip starts at the head’s family (PLA+ counts as PLA)');
  eq(qa('[data-colour]', panel()).map(e => e.dataset.colour), ['#e5484d'], 'one swatch per colour of that material, not one row per spool');
  await click(q('.oui-spick-mat:not([data-material])', panel()));
  eq(qa('[data-colour]', panel()).length, 3, 'All: every colour');
  await click(q('.oui-spick-mat[data-material="PLA"]', panel()));
  await click(q('[data-colour="#e5484d"]', panel()));
  await until(() => qa('[data-spick="dialog"] [data-spool]').length === 3, 'the dialog of red');
  eq(qa('[data-spick="dialog"] [data-spool]').map(e => e.dataset.spool), ['22', '21', '23'], 'fullest first, an unknown weight last');
  eq(cmds('bind_spool').length, 0, 'nothing is linked before a spool is chosen');
  await click(q('[data-spick="dialog"] [data-spool="21"]'));
  await until(() => !q('[data-spick="dialog"]') && !panel(), 'dialog and picker closed');
  assert(dialogOpen() && dialogText().includes('21'), 'bind asks: ' + dialogText()); await yes();
  eq(cmds('bind_spool').map(m => [m.args.head, m.args.spool_id]), [[1, 21]], 'the spool chosen in the dialog is linked');
  await reply(last('cmd', 'bind_spool'), true);
  await post({type: 'status', data: VIEW({bindings: {'1': 21}})});
  await until(() => text(q('[data-pick="1"]')).includes('Acme Spool 21') && !text(q('[data-pick="1"]')).includes('#'), 'the card shows it: ' + text(q('[data-pick="1"]')));
  await click(q('[data-pick="1"]')); await until(panel, 'opened again');
  eq(q('[data-colour][aria-current="true"]', panel())?.dataset.colour, '#e5484d', 'the linked colour is marked');
  document.body.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true})); await settle();
  assert(!panel(), 'a press outside closes it');
  await click(q('[data-pick="1"]')); await until(panel, 'opened again');
  await click(q('[data-spick="none"]', panel()));
  assert(dialogOpen() && dialogText().includes('21'), 'unlink asks: ' + dialogText()); await yes();
  eq(cmds('unbind_spool').map(m => m.args.head), [1], 'No spool unlinks');
`);

test('spool chooser with 2000 spools: opens at once with one swatch per colour; search finds one by id', `
  const N = 2000, COLOURS = ['#e5484d', '#3e63dd', '#30a46c', '#ffc53d', '#8e4ec6', '#f76b15', '#12a594', '#d6409f', '#111111', '#fafafa', '#8d8d8d', '#a18072', '#0090ff', '#bdee63', '#ff977d'];
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'spools'), 'spools asked');
  await reply(last('cmd', 'spools'), {spools: Array.from({length: N}, (_, k) => ({id: k + 1, name: 'Spool ' + (k + 1), vendor: 'Acme', material: k % 3 ? 'PLA' : 'PETG',
    colour: COLOURS[k % COLOURS.length], remaining: 500, initial: 1000})), bindings: {}, via: 'direct'});
  await until(() => q('[data-pick="0"]'), 'the chooser');
  const long = []; new PerformanceObserver(l => l.getEntries().forEach(e => long.push(e.duration))).observe({entryTypes: ['longtask']});
  const t0 = performance.now();
  q('[data-pick="0"]').click();
  await until(() => qa('[data-pick-panel="0"] [data-colour]').length, 'the picker opens');
  const opened = performance.now() - t0;
  await click(q('[data-pick-panel="0"] .oui-spick-mat:not([data-material])'));
  eq(qa('[data-pick-panel="0"] [data-colour]').length, COLOURS.length, 'one swatch per colour, not ' + N + ' rows');
  assert(opened < 750, 'opens at once: ' + Math.round(opened) + ' ms');
  for (let k = 0; k < 3; k++) await post({type: 'status', data: VIEW({bed: {temp: 21 + k, target: 0}})});
  assert(q('[data-pick-panel="0"]'), 'status refreshes leave the picker open');
  await type(q('[data-pick-panel="0"] .oui-spick-q'), '#1999'); await settle();
  eq(qa('[data-pick-panel="0"] [data-colour]').map(e => e.dataset.colour), [COLOURS[1998 % COLOURS.length]], 'search finds one spool among ' + N);
  assert(!long.some(d => d > 250), 'no long main-thread block: ' + long.map(Math.round));
  await press('Escape'); await settle();
`);
// ------------------------------------------------------------------ 2026-11 UX review: the Dashboard
test('an out-of-range temperature or speed stays as typed when the field is left: refused, never turned into the limit', `
  await connect('stock', 7);
  await post({type: 'status', data: VIEW()});
  await type(q('#temp-1'), '999');
  await press('Tab');
  assert(q('#temp-1').value.includes('999'), 'the typed value stays when the field is left, it is not made 320: ' + q('#temp-1').value);
  assert(q('[data-set="1"]').disabled, 'Set stays off for 999 °C');
  assert(text(q('#temp-why-1')).includes('320'), 'and the row says the limit: ' + text(q('#temp-why-1')));
  await type(q('#temp-bed'), '500');
  await press('Tab');
  assert(q('#temp-bed').value.includes('500') && q('[data-set="bed"]').disabled && text(q('#temp-why-bed')).includes('110'), 'the bed too: ' + q('#temp-bed').value);
  await type(q('#speed'), '999');
  await press('Tab');
  assert(q('#speed').value.includes('999') && q('[data-focus-key="speed"]').disabled && text(q('#speed-why')).includes('10 to 300'), 'and the speed: ' + q('#speed').value);
  await type(q('#temp-1'), '-5');
  await press('Tab');
  assert(q('[data-set="1"]').disabled, 'a negative target is refused as well');
  eq([cmds('temperature').length, cmds('speed').length, dialogOpen()], [0, 0, false], 'nothing sent, nothing asked');
`);

test('printer errors and a power cut are said in words, never as the record the printer sent', `
  await connect('extended');
  await post({type: 'status', data: VIEW({exceptions: [{code: 522, level: 2, msg: 'filament_entangle'}, {code: 7}, {level: 2, extra: {a: 1}}, {code: 522, level: 2, msg: 'filament_entangle'}],
    power_loss: true, reprint: {file: 'gcodes/sub/part.gcode', layer: 41}})});
  const ex = byTest('exceptions');
  eq(qa('li', ex).map(text), ['Filament entangle (code 522)', 'Error code 7', 'An error it doesn’t describe. Look at the printer’s screen.'], 'one line an error, the same one said once');
  assert(!/[{}"]|level/.test(text(ex)), 'no record on screen: ' + text(ex));
  const pl = text(byTest('power-loss'));
  assert(pl.includes('part.gcode stopped at layer 41.') && !/[{}"]|Options|gcodes\\//.test(pl), 'the power cut names the file and the layer: ' + pl);
  await post({type: 'status', data: VIEW({power_loss: true, reprint: {something: [1, 2]}})});
  assert(!/[{}\\[\\]]/.test(text(byTest('power-loss'))) && qa('button', byTest('power-loss')).length === 2, 'a record it cannot read adds nothing: ' + text(byTest('power-loss')));
`);

test('camera and printer screen are not streamed to while their card is scrolled out of view', `
  await connect('extended');
  await post({type: 'status', data: VIEW()});
  const show = async el => { el.scrollIntoView({block: 'center'}); await settle(); };
  await show(byTest('camera'));
  await click(byTest('camera'));
  await until(() => last('lease').camera === true, 'in view: the camera is asked for');
  window.scrollTo(0, 0);
  await until(() => last('lease').camera === false, 'scrolled away: no more pictures are asked for');
  assert(q('.oui-camera').dataset.state !== 'off', 'the camera stays on for when it is back in view');
  await show(q('.oui-camera'));
  await until(() => last('lease').camera === true, 'back in view: asked for again');
  await click(byTest('camera'));
  await show(byTest('screen-show'));
  await click(byTest('screen-show'));
  await until(() => last('lease').screen === true, 'in view: the screen is asked for');
  window.scrollTo(0, 0);
  await until(() => last('lease').screen === false && last('lease').camera === false, 'scrolled away: neither is asked for');
`, { size: [600, 700] });

test('default layout: every card is as tall as its rows; the console only in Expert mode; the old default moves to it', `
  const cell = id => q('.oui-dash-cell[data-widget="' + id + '"]');
  const place = id => cell(id).style.gridColumn;
  const ids = () => qa('.oui-dash-cell').map(c => c.dataset.widget);
  const cfg = (mode, dash) => post({type: 'config', mode, stored: {}, version: 't', spooler: {}, automations: [], settings: {mode, ...(dash ? {dashboard: dash} : {})}});
  await connect('extended');
  await post({type: 'status', data: VIEW()});
  await cfg('automagic');
  eq(ids(), ['job', 'heads', 'temps', 'controls', 'camera', 'screen', 'bed_mesh'], 'Automagic: no G-code console on the default');
  eq([place('camera'), place('screen')], ['6 / span 7', '6 / span 4'], 'its rows go to the camera and the screen');
  await cfg('expert');
  eq(ids(), ['job', 'heads', 'temps', 'controls', 'camera', 'screen', 'console', 'bed_mesh'], 'Expert: the console is on the default');
  eq([place('job'), place('heads'), place('temps'), place('controls'), place('camera'), place('screen'), place('console')],
     ['1 / span 5', '1 / span 5', '6 / span 3', '9 / span 4', '6 / span 4', '10 / span 3', '6 / span 7'], 'the default places');
  // rows are 32 px with 12 px between them: a card of n rows is 44 n - 12 px high unless its content stretched it
  const high = id => Math.round(cell(id).getBoundingClientRect().height);
  assert(high('job') <= 164 && high('temps') <= 340 && high('controls') <= 340 && high('camera') <= 296 && high('screen') <= 296, 'no card is taller than its rows: ' + [high('job'), high('temps'), high('controls'), high('camera'), high('screen')]);
  const cam = q('.oui-camera', cell('camera')).getBoundingClientRect();
  assert(cam.width >= cell('camera').getBoundingClientRect().width - 2, 'the 16:9 camera box fills its cell: ' + Math.round(cam.width) + ' x ' + Math.round(cam.height));
  await cfg('expert', {v: 1, active: 0, layouts: [{name: 'Default', items: [{id: 'job', x: 0, y: 0, w: 5, h: 4}, {id: 'heads', x: 0, y: 4, w: 5, h: 14}, {id: 'temps', x: 5, y: 0, w: 3, h: 7},
    {id: 'controls', x: 8, y: 0, w: 4, h: 7}, {id: 'camera', x: 5, y: 7, w: 3, h: 8}, {id: 'screen', x: 8, y: 7, w: 4, h: 8}, {id: 'console', x: 5, y: 15, w: 7, h: 6}]}]});
  eq([place('heads'), place('camera')], ['1 / span 5', '6 / span 4'], 'a layout still as the last default gets the new one');
`, { size: [1400, 900] });

test('status block: a print that ended says what it took and offers Print again; a failure says why; an idle printer leads to the files', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'complete', options: {bed_level: false}, filename: 'sub/part.gcode', progress: 1, layer: 110, total_layers: 110, total_duration: 4500, message: 'Printer is ready'})});
  const card = byTest('job-card');
  assert(!q('[role=progressbar]', card) && !text(card).includes('100'), 'no full bar for a print that ended: ' + text(card));
  assert(/Took\\s*1 h 15 min/.test(text(card)) && /Layers\\s*110/.test(text(card)), 'how long it took and its layers: ' + text(card));
  assert(text(byTest('job-name')) === 'sub/part.gcode' && !text(card).includes('Bench U1'), 'named by its file, not by the printer again');
  await click(byTest('print-again'));
  await reply(last('cmd', 'file_revision'), 'checked');
  assert(dialogText().includes('part.gcode') && dialogText().includes('Bench U1'), 'asks first, like Print on the Files tab: ' + dialogText());
  await yes();
  eq(cmds('print_file').map(m => m.args), [{path: 'gcodes/sub/part.gcode', revision: 'checked', bed_level: false}], 'the same file is printed again');
  await reply(last('cmd', 'print_file'), true);
  await post({type: 'status', data: VIEW({state: 'error', filename: 'part.gcode', message: 'Heater extruder not heating at expected rate', layer: 3, total_layers: 110, machine_state: 'ABNORMAL', busy: true})});
  const err = byTest('job-error');
  assert(err && text(err) === 'Heater extruder not heating at expected rate' && err.scrollWidth <= err.clientWidth + 1, 'the printer’s message whole, not cut: ' + text(err));
  assert(getComputedStyle(err).color !== getComputedStyle(byTest('job-name')).color, 'in the error colour, not as plain text');
  assert(!/Machine|abnormal/i.test(text(card)), 'no firmware state name: ' + text(card));
  assert(byTest('print-again').disabled && byTest('print-again').getAttribute('aria-describedby') === 'heads-why', 'Print again waits for an idle printer, with the reason');
  await post({type: 'status', data: VIEW()});
  eq(text(byTest('job-name')), 'Ready to print', 'idle: what it is ready for');
  assert(!byTest('print-again') && !text(card).includes('No print is running'), 'idle: ' + text(card));
  await post({type: 'status', data: VIEW({busy: true, machine_state: 'BED_LEVELING'})});
  eq(text(byTest('job-name')), 'Leveling the bed', 'what the machine does is said in words');
  await post({type: 'status', data: VIEW({busy: true, machine_state: 'SOME_NEW_STATE'})});
  assert(!/some new state|Machine/i.test(text(card)), 'a state without words is left out: ' + text(card));
  await post({type: 'status', data: VIEW({state: 'printing', busy: true, filename: 'part.gcode', progress: 0.4, layer: 41, total_layers: 110, machine_state: 'PRINTING'})});
  assert(q('[role=progressbar]', card) && text(card).includes('Layer 41 of 110') && !/Machine|printing ·/.test(text(card)), 'printing: bar and layer, no "Machine: printing": ' + text(card));
  await post({type: 'status', data: VIEW()});
  await click(byTest('choose-file'));
  eq(q('[data-tab="files"]').getAttribute('aria-selected'), 'true', 'Choose a file opens the Files tab');
`);

test('status block: after an emergency stop Klipper is shut down; only Restart firmware is offered, after a question', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'shutdown', filename: 'part.gcode', progress: 0.4, layer: 12, total_layers: 110, message: 'Shutdown due to webhooks request'})});
  const card = byTest('job-card');
  eq(text(byTest('state')), 'Shut down', 'the state, by name');
  eq(byTest('state').dataset.state, 'error', 'as an error chip');
  eq(byTest('conn-state').dataset.state, 'error', 'the app bar chip too');
  eq(text(q('.oui-status-label', byTest('conn-state'))), 'Shut down', 'and its name');
  for (const t of ['pause', 'resume', 'cancel', 'print-again']) eq(byTest(t), null, t + ' is not offered');
  assert(!q('[role=progressbar]', card), 'no progress bar for a halted print');
  eq(text(byTest('job-name')), 'part.gcode', 'the file it was printing');
  eq(text(byTest('job-error')), 'Shutdown due to webhooks request', 'what Klipper said');
  assert(text(byTest('shutdown-hint')).includes('Restart the firmware'), 'how to get back to ready: ' + text(byTest('shutdown-hint')));
  const b = byTest('firmware-restart');
  assert(b && !b.disabled && text(b) === 'Restart firmware', 'Restart firmware offered');
  await click(b);
  assert(dialogText().includes('Bench U1') && btn('Restart firmware', dialogEl()) && btn('Go back', dialogEl()), 'asks first: ' + dialogText());
  await no();
  eq(cmds('firmware_restart'), [], 'Go back sends nothing');
  await click(byTest('firmware-restart'));
  await yes();
  eq(cmds('firmware_restart').length, 1, 'sent after yes');
  await reply(last('cmd', 'firmware_restart'), 'ok');
  await post({type: 'status', data: VIEW({state: 'shutdown', filename: '', message: ''})});
  eq(text(byTest('job-name')), 'Klipper stopped', 'no file: named by what happened, not by a guessed cause');
  assert(!byTest('job-error') && byTest('firmware-restart'), 'no message line, still Restart firmware');
  await post({type: 'status', data: VIEW()});
  assert(!byTest('firmware-restart') && byTest('choose-file'), 'ready again: back to the files');
`);

test('status block: Klipper in its error state (halted) is shut down too, not a failed print to start again', `
  await connect();
  await post({type: 'status', data: VIEW({state: 'error', halted: true, filename: 'part.gcode', progress: 0.4, message: "MCU 'mcu' shutdown: Timer too close"})});
  eq(byTest('state').dataset.state, 'error', 'an error chip');
  for (const t of ['pause', 'resume', 'cancel', 'print-again']) eq(byTest(t), null, t + ' is not offered');
  eq(text(byTest('job-name')), 'part.gcode', 'the file it was printing');
  eq(text(byTest('job-error')), "MCU 'mcu' shutdown: Timer too close", 'what Klipper said');
  assert(byTest('shutdown-hint') && byTest('firmware-restart'), 'Restart firmware offered, with how to get back to ready');
  await post({type: 'status', data: VIEW({state: 'error', halted: false, filename: 'part.gcode', message: 'Heater extruder not heating at expected rate'})});
  assert(byTest('print-again') && !byTest('firmware-restart'), 'a failed print (not halted): Print again, no Restart firmware');
`);

test('printers tab: a printer shut down by an emergency stop shows an error chip named Shut down', `
  await connect();
  await ${PRINTERS_CFG};
  await until(() => q('[data-tab="fleet"]'), 'the Printers tab with two');
  await tab('fleet');
  await until(() => last('fleet'), 'the tab asks for every printer');
  await reply(last('fleet'), {printers: [
    {host: '192.0.2.10', name: 'Left', active: true, online: true, error: '', state: 'shutdown', filename: '', progress: null,
     left: null, nozzle: null, bed: null, image: null},
    {host: '192.0.2.20', name: 'Right', active: false, online: true, error: '', state: 'standby', filename: '', progress: null,
     left: null, nozzle: null, bed: null, image: null}]});
  await until(() => qa('[data-test="fleet"] > li').length === 2, 'one card per printer');
  const a = qa('[data-test="fleet"] > li')[0];
  eq(text(q('[data-test="fleet-state"]', a)), 'Shut down', 'its state, by name');
  eq(q('[data-test="fleet-state"]', a).dataset.state, 'error', 'as an error');
  assert(!q('[data-test="fleet-pause"]', a) && !q('[data-test="fleet-cancel"]', a), 'no print actions');
`);

test('controls: a light switch the printer refuses shows the light as it is again (U1-014)', `
  await connect('extended');
  await post({type: 'status', data: VIEW({light: false})});
  assert(!q('#light').checked, 'off to start');
  await mouse(q('#light'));
  await until(() => last('cmd', 'light'), 'light sent');
  eq(last('cmd', 'light').args, {on: true}, 'asked to turn on');
  await fail(last('cmd', 'light'), 'refused');
  await until(() => !q('#light').checked, 'the switch is off again');
`);

test('controls: the top cover says its mode and Apply waits for a different one; a cover that is not fitted has no control', `
  await connect('extended');
  await post({type: 'status', data: VIEW({purifier: {fitted: true, mode: 3, recirculating: true}})});
  const row = () => byTest('cover-row'), apply = () => q('[data-focus-key="purifier"]');
  assert(text(q('.oui-control-row-value', row())) === 'Keep warm' && text(byTest('cover-mode')).includes('Keep warm'), 'the current mode is the row value and the choice shown: ' + text(row()));
  assert(apply().disabled, 'nothing to apply while the choice is the current mode');
  await pick(byTest('cover-mode'), 'Strong cooling');
  assert(!apply().disabled, 'another mode can be applied');
  await click(apply());
  eq(cmds('purifier').map(m => m.args), [{mode: 'strong'}], 'sent');
  await reply(last('cmd', 'purifier'), true);
  await post({type: 'status', data: VIEW({purifier: {fitted: true, mode: 1}})});
  assert(text(q('.oui-control-row-value', row())) === 'Strong cooling' && apply().disabled, 'the mode this page set is shown, and Apply rests: ' + text(row()));
  await post({type: 'selection_changed'});
  await connect('extended');
  await post({type: 'status', data: VIEW({purifier: {fitted: true, mode: 0}})});
  assert(text(q('.oui-control-row-value', row())) === 'Idle' && apply().disabled, 'idle is said too: ' + text(row()));
  await post({type: 'status', data: VIEW({purifier: {fitted: false}})});
  assert(text(row()).includes('Not detected') && !byTest('cover-mode') && !apply(), 'not fitted: the row says so, without a control: ' + text(row()));
  const v = q('.oui-control-row-value', row());
  assert(v.scrollWidth <= v.clientWidth + 1, 'and the text is not cut');
`);

test('camera: off offers Start inside the picture box; an error is plain words with Try again; a lost printer keeps the last picture, named as that', `
  await connect();
  await post({type: 'status', data: VIEW()});
  const box = () => q('.oui-camera');
  assert(text(box()).includes('Camera off') && box().contains(byTest('camera')) && text(byTest('camera')) === 'Start camera', 'off: Start camera in the box: ' + text(box()));
  assert(!text(box()).includes('only runs'), 'no sentence about how it works: ' + text(box()));
  await click(byTest('camera'));
  await post({type: 'camera_error', error: 'HTTP Error 502: Bad Gateway'});
  assert(text(box()).includes('Camera unavailable') && !/502|HTTP|Gateway/.test(text(box())), 'an error in plain words, without the transport text: ' + text(box()));
  await click(byTest('cam-retry'));
  assert(text(box()).includes('Starting the camera') && last('lease').camera === true, 'Try again starts it anew: ' + text(box()));
  await post({type: 'frame', image: ${JSON.stringify(PIXEL)}});
  await until(() => q('.oui-camera-overlay'), 'live');
  assert(text(q('.oui-camera-overlay')).includes('Live') && !byTest('cam-last'), 'live while the printer answers');
  await post({type: 'offline', error: 'timed out'});
  assert(byTest('cam-last') && text(byTest('cam-last')) === 'Last picture' && !text(q('.oui-camera-overlay')).includes('Live'), 'the printer went away: the last picture, not live: ' + text(q('.oui-camera-overlay')));
  assert(box().dataset.stale !== undefined, 'and it is drawn as old');
`);

test('unreachable, busy, connecting, plugin errors and the Spooler suggestion are each said once, in plain words', `
  await until(() => last('hello'));
  assert(q('#heads-why') && q('#heads-why').classList.contains('oui-sr') && !q('.oui-banner'), 'connecting: no banner, the reason is kept for the controls that point at it');
  await connect();
  await post({type: 'config', mode: 'expert', stored: {}, version: 't', spooler: {installed: false, url: 'https://example.invalid/spooler'}, automations: [], settings: {mode: 'expert'}});
  await post({type: 'status', data: VIEW({state: 'printing', busy: true, filename: 'a.gcode'})});
  const wrap = byTest('busy-wrap');
  assert(wrap.classList.contains('oui-sr') && wrap.contains(q('#heads-why')) && text(q('#heads-why')).includes('busy'), 'a print is the normal case: the busy reason is kept, not drawn');
  eq(byTest('cancel').getAttribute('aria-describedby'), null, 'Cancel is on');
  eq(q('[data-load="0"]').getAttribute('aria-describedby'), 'heads-why', 'and what is off still points at the reason');
  await post({type: 'status', data: VIEW({busy: true, machine_state: 'BED_LEVELING'})});
  assert(!wrap.classList.contains('oui-sr') && byTest('heads-why').getClientRects().length, 'busy without a print is shown');
  await post({type: 'status', data: VIEW()});
  await post({type: 'reply', id: 99999, error: 'boom'});
  assert(toasts().includes('boom') && !toasts().includes('U1 Control'), 'a plugin error without the plugin’s own name in front: ' + toasts());
  const hint = byTest('spooler-dash'), get = byTest('spooler-get');
  assert(get && get.getAttribute('href') === 'https://example.invalid/spooler' && text(get) === 'Get Spooler', 'Get Spooler is a button of the suggestion');
  assert(!text(hint).includes('https://') && !text(hint).trim().endsWith(':'), 'no bare address in the sentence: ' + text(hint));
  assert(!text(q('.oui-panel-head', byTest('console')) || byTest('console')).includes('Bench U1'), 'the console does not name the printer again');
  await post({type: 'selection_changed'});
  await until(() => sent().filter(m => m.type === 'hello').length === 2);
  await fail(last('hello'), 'Select a Snapmaker U1 printer, or set "host" in the plugin config.', {no_target: true});
  const first = byTest('target-banner');
  assert(text(first).includes('No U1 selected') && !/host|Details/.test(text(first)), 'no printer: said once, without the config key: ' + text(first));
`);

// ------------------------------------------------------------------ U1s found on the network (discover)
test('found: first run: the U1s on the network are offered; Use saves and connects', `
  await until(() => last('hello'));
  await fail(last('hello'), 'Select a Snapmaker U1 printer', {no_target: true});
  await until(() => last('discover'), 'the network searched by itself');
  eq(last('discover').force, false, 'the automatic search keeps the once-a-minute rule');
  await reply(last('discover'), {printers: [{ip: '10.0.0.7', name: 'Workshop', state: 'new', needs_allow: false},
    {ip: '10.0.0.8', name: 'Garage', state: 'new', needs_allow: true}], moved: []});
  const panel = byTest('target-banner');
  assert(text(panel).includes('Workshop') && text(panel).includes('10.0.0.8'), 'both listed with name and address: ' + text(panel));
  eq(text(q('[data-found-add="10.0.0.7"]')), 'Use', 'reachable: Use');
  eq(text(q('[data-found-add="10.0.0.8"]')), 'Allow and use', 'OrcaSlicer must allow it first: said on the button');
  eq(sent().filter(m => m.type === 'discover_add').length, 0, 'nothing used by itself');
  await click(q('[data-found-add="10.0.0.8"]'));
  const add = last('discover_add');
  eq([add.ip, add.use], ['10.0.0.8', true], 'the pick is sent');
  assert(qa('[data-found-add]').every(b => b.disabled), 'one pick at a time');
  await reply(add, {host: '10.0.0.8'});
  await post({type: 'selection_changed'});
  await until(() => sent().filter(m => m.type === 'hello').length === 2, 'hello again for the saved U1');
  assert(!q('.oui-toast[data-toast-tone="error"]'), 'no error: ' + toasts());
`);
test('found: first run: a refused pick says why, as an error', `
  await until(() => last('hello'));
  await fail(last('hello'), 'Select a Snapmaker U1 printer', {no_target: true});
  await until(() => last('discover'));
  await reply(last('discover'), {printers: [{ip: '10.0.0.8', name: 'Garage', state: 'new', needs_allow: true}], moved: []});
  await click(q('[data-found-add="10.0.0.8"]'));
  await fail(last('discover_add'), 'OrcaSlicer did not allow U1 Control to reach 10.0.0.8');
  assert(q('.oui-toast[data-toast-tone="error"]') && toasts().includes('did not allow'), toasts());
  assert(!q('[data-found-add="10.0.0.8"]').disabled, 'can be picked again');
`);
test('found: offline: a saved U1 followed to its new address gets a neutral note; one to allow is offered', `
  await until(() => last('hello'));
  await fail(last('hello'), 'the connection timed out. Check that the printer is on and on the same network');
  await until(() => last('discover'), 'an unreachable printer: the network searched');
  await reply(last('discover'), {printers: [{ip: '10.0.0.9', name: 'Workshop', state: 'moved', needs_allow: true},
    {ip: '10.0.0.5', name: 'Shed', state: 'new', needs_allow: false}], moved: [{name: 'Garage', ip: '10.0.0.8'}]});
  const note = q('.oui-toast[data-toast-tone="info"]');
  assert(note && text(note).includes('Garage moved to 10.0.0.8'), 'moved said in one neutral line: ' + toasts());
  assert(!q('.oui-toast[data-toast-tone="error"]'), 'never in error tone');
  const panel = byTest('unreachable');
  eq(qa('[data-found-add]', panel).map(b => b.dataset.foundAdd), ['10.0.0.9'], 'only the saved U1 at a new address, here');
  eq(text(q('[data-found-add="10.0.0.9"]', panel)), 'Allow and use', 'allowed on click');
`);
test('found: Settings > Printers: search the network on demand; saved U1s are not offered again', `
  await connect();
  await tab('settings');
  const search = byTest('found-search');
  assert(search, 'search offered under the saved printers');
  eq(sent().filter(m => m.type === 'discover').length, 0, 'not searched until asked');
  await click(search);
  eq(last('discover').force, true, 'asked by the user: searched now');
  await reply(last('discover'), {printers: [{ip: '10.0.0.7', name: 'Workshop', state: 'saved', needs_allow: false},
    {ip: '10.0.0.5', name: 'Shed', state: 'new', needs_allow: false}], moved: []});
  eq(qa('[data-found-add]').map(b => b.dataset.foundAdd), ['10.0.0.5'], 'only the new one');
  await click(byTest('found-search'));
  await reply(last('discover'), {printers: [{ip: '10.0.0.7', name: 'Workshop', state: 'saved', needs_allow: false}], moved: []});
  assert(text(byTest('found-none')).includes('No new U1 answered'), 'nothing new: said, not an empty box');
  assert(!q('.oui-toast[data-toast-tone="error"]'), 'not an error');
`);
test('found: a key draft cannot follow a changed or missing offer', `
  await connect(); await tab('settings');
  const ip = '192.0.2.10', locked = {ip, name: 'Workshop', state: 'new', needs_allow: false, needs_key: true};
  const field = () => q('[data-found-key="' + ip + '"]');
  const offer = async (...printers) => {
    await click(byTest('found-search'));
    await reply(last('discover'), {printers, moved: []});
  };
  const use = async () => {
    await click(q('[data-found-add="' + ip + '"]'));
    return last('discover_add');
  };
  await offer(locked);
  await type(field(), 'draft');
  const refused = await use();
  await fail(refused, 'try a different key');
  await offer(locked);
  eq(field().value, 'draft', 'same offer can retry after refusal');
  await offer({...locked, name: 'Garage'});
  eq(field().value, '', 'different printer at this address');
  await type(field(), 'old');
  await offer(); await offer({...locked, name: 'Garage'});
  eq(field().value, '', 'removed offer gets a new field');
  await type(field(), 'not-for-another-printer');
  await offer({ip, name: 'Office', state: 'new', needs_allow: false});
  assert(!field(), 'no key field');
  const open = await use();
  eq(open.api_key, '', 'the hidden key is never submitted');
  eq(open.offer.name, 'Office', 'the host can check which offer was shown');
  await offer(locked);
  await reply(open, {host: ip});
  assert(field(), 'an old success does not hide the current printer');
  await type(field(), 'submitted');
  await reply(await use(), {host: ip});
  assert(!field(), 'successful add clears the field');
  await offer(locked);
  eq(field().value, '', 'no draft retained after saving');
`);

for (const lang of ['en', 'pt_BR', 'es', 'de', 'zh_CN', 'pl', 'cs', 'ru', 'fr']) test(`found: identify printer controls by keyboard in ${lang}`, `
  await until(() => last('hello'));
  await fail(last('hello'), 'no target', {no_target: true});
  await until(() => last('discover'));
  const printers = ['192.0.2.9', '192.0.2.10'].map(ip => ({ip, name: 'Workshop', state: 'new', needs_allow: false, needs_key: true}));
  await reply(last('discover'), {printers, moved: []});
  const panel = byTest('target-banner');
  for (const {ip, name} of printers) {
    const key = q('[data-found-key="' + ip + '"]', panel), use = q('[data-found-add="' + ip + '"]', panel);
    for (const [el, label] of [[key, key.placeholder], [use, text(use)]]) {
      const accessible = el.getAttribute('aria-label') || '';
      assert(accessible.includes(label) && accessible.includes(name) && accessible.includes(ip), 'named for this printer: ' + accessible);
    }
    key.focus(); await press('Tab');
    assert(document.activeElement === use, 'Tab moves to the corresponding Use button');
  }
  await press('Enter');
  await until(() => last('discover_add'));
  eq(last('discover_add').ip, printers[1].ip, 'keyboard selected the second printer');
`, {lang});

test('found: a saved printer that now needs a different key offers a fresh field', `
  await connect(); await tab('settings');
  await click(byTest('found-search'));
  await reply(last('discover'), {printers: [{ip: '192.0.2.8', name: 'Workshop', state: 'saved', needs_allow: false, needs_key: true}], moved: []});
  const field = q('[data-found-key="192.0.2.8"]');
  assert(field && field.value === '', 'the saved key failed, so a new one can be entered');
  await type(field, 'replacement');
  await click(q('[data-found-add="192.0.2.8"]'));
  eq(last('discover_add').api_key, 'replacement', 'only the new entry was sent');
`);

test('found: a U1 that asks for a login: its API key typed in and sent with Use', `
  await until(() => last('hello'));
  await fail(last('hello'), 'Select a Snapmaker U1 printer', {no_target: true});
  await until(() => last('discover'));
  await reply(last('discover'), {printers: [{ip: '10.0.0.7', name: 'Workshop', state: 'new', needs_allow: false, needs_key: true},
    {ip: '10.0.0.8', name: 'Garage', state: 'new', needs_allow: false}], moved: []});
  const key = q('[data-found-key="10.0.0.7"]');
  assert(key && key.type === 'password', 'a hidden key field for the U1 with a login');
  eq(key.getAttribute('aria-label'), 'API key · Workshop · 10.0.0.7', 'labelled with the printer');
  assert(!q('[data-found-key="10.0.0.8"]'), 'none for the open one');
  key.value = ' sekret '; key.dispatchEvent(new Event('input'));
  await click(q('[data-found-add="10.0.0.7"]'));
  const add = last('discover_add');
  eq([add.ip, add.api_key], ['10.0.0.7', 'sekret'], 'the key goes with the pick');
  await fail(add, 'the U1 at 10.0.0.7 asks for a login: type its API key');
  assert(toasts().includes('asks for a login'), 'a wrong key says so: ' + toasts());
  await click(q('[data-found-add="10.0.0.8"]'));
  eq(last('discover_add').api_key, '', 'no key for the open one');
`);
test('found: list in every language', `
  await until(() => last('hello'));
  await fail(last('hello'), 'x', {no_target: true});
  await until(() => last('discover'));
  await reply(last('discover'), {printers: [{ip: '10.0.0.8', name: 'Garage', state: 'new', needs_allow: true}], moved: []});
  eq(text(q('[data-found-add="10.0.0.8"]')), 'Zezwól i użyj', 'Polish');
  eq(text(byTest('found-search')), 'Przeszukaj sieć', 'Polish search');
`, {lang: 'pl'});
test('found: list in Russian', `
  await until(() => last('hello'));
  await fail(last('hello'), 'x', {no_target: true});
  await until(() => last('discover'));
  await reply(last('discover'), {printers: [{ip: '10.0.0.8', name: 'Garage', state: 'new', needs_allow: true}], moved: []});
  eq(text(q('[data-found-add="10.0.0.8"]')), 'Разрешить и использовать', 'Russian');
  eq(text(byTest('found-search')), 'Искать в сети', 'Russian search');
`, {lang: 'ru'});

test('found: a saved U1 with an API key at a new address waits for Accept or Ignore (review H2)', `
  await connect();
  const held = (name, old, ip) => ({name, old, ip, yes: 'Accept', no: 'Ignore',
    text: name + ' answers at ' + ip + ', not at its saved address ' + old + '. Move it there?'});
  await post({type: 'held', items: [held('Workshop', '10.0.0.5', '10.0.0.7'), held('Garage', '10.0.0.6', '10.0.0.8')]});
  const banner = name => qa('.oui-banner').find(b => text(b).includes(name + ' answers'));
  await until(() => banner('Workshop') && banner('Garage'), 'a banner per held move');
  const b = text(banner('Workshop'));
  assert(b.includes('10.0.0.5') && b.includes('10.0.0.7'), 'printer, old and new address: ' + b);
  eq(banner('Workshop').dataset.tone, 'info', 'never the error tone');
  await click([...banner('Workshop').querySelectorAll('button')].find(x => text(x) === 'Accept'));
  const yes = last('held');
  eq([yes.ip, yes.accept], ['10.0.0.7', true], 'Accept sent');
  await post({type: 'held', items: [held('Garage', '10.0.0.6', '10.0.0.8')]});
  await until(() => !banner('Workshop'), 'accepted: its banner gone');
  await click([...banner('Garage').querySelectorAll('button')].find(x => text(x) === 'Ignore'));
  const no = last('held');
  eq([no.ip, no.accept], ['10.0.0.8', undefined], 'Ignore sent');
  await post({type: 'held', items: []});
  await until(() => !banner('Garage'), 'ignored: no banner left');
  assert(!q('.oui-toast[data-toast-tone="error"]'), 'no error: ' + toasts());
`);
// ------------------------------------------------------------------ review 2026-12 leftovers (NEON M23, M27, L8, L9, L15)
test('temperatures & fans: the top-cover fans wait for an idle U1, like part and aux (NEON M23)', `
  await connect();
  await post({type: 'status', data: VIEW({busy: true, state: 'printing', features: ['cover_fan'], purifier: {fitted: true, mode: 3, recirculating: false, exhaust: 0.2, inner: 0.3}})});
  await until(() => q('#fan-inner'), 'the cover fan setters are drawn');
  for (const id of ['inner', 'exhaust']) {
    assert(q('#fan-' + id).disabled, id + ' field off while printing');
    eq(q('#fan-' + id).getAttribute('aria-describedby'), 'heads-why', id + ' field points at the busy reason');
    assert(q('[data-focus-key="fan-' + id + '"]').disabled, id + ' Set off while printing');
  }
  assert(text(byTest('heads-why')).includes('busy'), 'the reason is said: ' + text(byTest('heads-why')));
  eq(cmds('cover_fan'), [], 'nothing sent');
`, { size: [1400, 900] });

test('stock: a list drawn after the tab opened still fills the window (NEON M27)', `
  await connect('stock', 4);
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  await tab('stock');
  await settle();
  const rows = Array.from({length: 60}, (_, i) => ({...ROWS[0], id: 100 + i, name: 'Spool ' + i}));
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, rows}}));
  await until(() => stockRows().length > 5, 'the list is drawn');
  await sleep(100); await settle();
  eq(nestedScrolls(), [], 'no scroll in a scroll');
  const list = q('.sv-list').getBoundingClientRect();
  assert(list.bottom <= innerHeight + 1 && document.documentElement.scrollHeight <= innerHeight + 1, 'the list ends in the window and the page does not scroll: ' + list.bottom + ' / ' + innerHeight);
`, { size: [1280, 720] });

for (const size of [[1280, 900], [1280, 400]]) test(`stock: at ${size.join('x')} a very long list is still the one scroller (NEON M27)`, `
  await connect('stock', 4);
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'stock'));
  const rows = Array.from({length: 320}, (_, i) => ({...ROWS[0], id: 1000 + i, name: 'Spool ' + i}));
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, rows}}));
  await tab('stock');
  await until(() => stockRows().length > 3, 'the list is drawn');
  await sleep(100); await settle();
  assert(q('.sc-wrap[data-virtual]'), 'the long list is virtual');
  eq(nestedScrolls(), [], 'no scroll in a scroll');
  assert(stockRows().length < 100, 'only the rows in view are drawn: ' + stockRows().length);
  const list = q('.sv-list').getBoundingClientRect();
  assert(list.bottom >= innerHeight - 40 && list.bottom <= innerHeight + 1 && document.documentElement.scrollHeight <= innerHeight + 1,
    'the list takes the rest of the window and the page does not scroll: ' + list.bottom + ' / ' + innerHeight);
`, { size });

test('setup: no warnings, no "check the warnings" line while Send waits for the picked printer (NEON L8)', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(!byTest('ack'), 'no warnings to acknowledge');
  await click(byTest('printer-pick')); await until(() => q('.oui-select-overlay'), 'options open');
  await click(qa('.oui-select-overlay [role="option"]')[1]);
  await until(() => sent().some(m => m.printer === 1), 'pick posted');
  assert(byTest('send').disabled, 'Send waits for the picked printer');
  assert(!q('#su-why'), 'no warning line while switching: ' + text(q('#su-why')));
  await post({printer_offline: 1});
  assert(byTest('send').disabled && !q('#su-why'), 'offline: Send off, still no warning line');
`, { mode: 'setup', data: { ...SETUP_FULL, map: { 0: 0, 1: 1, 2: 2, 3: 3 },
  filaments: SETUP_FULL.heads.map(h => ({ index: h.index, type: h.type, colour: h.colour, weight: 5 })),
  printers: [{ name: 'Left', address: '192.0.2.10' }, { name: 'Right', address: '192.0.2.20' }], printer_index: 0 } });

test('setup: the top view placeholder shimmers at the normal window width (NEON L9)', `
  const w = byTest('preview-wait');
  assert(w, 'placeholder shown');
  const cs = getComputedStyle(w);
  eq(cs.animationName, 'tv-wait', 'it animates at ' + innerWidth + ' px');
  assert(cs.backgroundImage.includes('gradient'), 'and has its shimmer: ' + cs.backgroundImage);
`, { mode: 'setup', size: [900, 900], motion: 'no-preference', data: { ...SETUP_FULL, job: { ...SETUP_FULL.job, preview: null, preview_pending: true } } });

test('setup: the top view placeholder stands still with Reduce Motion on', `
  const w = byTest('preview-wait');
  assert(w && matchMedia('(prefers-reduced-motion: reduce)').matches, 'placeholder shown, motion reduced');
  eq(getComputedStyle(w).animationName, 'none', 'no shimmer');
`, { mode: 'setup', size: [900, 900], motion: 'reduce', data: { ...SETUP_FULL, job: { ...SETUP_FULL.job, preview: null, preview_pending: true } } });

test('toolheads: a linked spool missing from the list is not named " · " (NEON L15d)', `
  await connect();
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'spools'));
  await reply(last('cmd', 'spools'), {spools: [{id: 7, vendor: 'Acme', name: 'Red', material: 'PLA', colour: '#ff0000', remaining: 500, initial: 1000}], bindings: {'0': 99}, via: 'direct'});
  await until(() => q('[data-pick="0"]'), 'the spool chooser is drawn');
  const label = text(q('[data-pick="0"] .oui-truncate'));
  assert(label && !/^\\s*·|·\\s*$/.test(label), 'a real name, not a lone dot: "' + label + '"');
  eq(label, 'a spool', 'the generic name');
`);

test('extended settings: a printer pattern longer than 128 characters is not run (NEON L15e)', `
  await connect('extended');
  await until(() => last('cmd', 'spools'));
  await reply(last('cmd', 'spools'), {spools: [], bindings: {}, via: 'direct'});
  await tab('settings');
  await until(() => last('cmd', 'ext_settings'), 'firmware settings asked');
  const long = '^zz' + 'a?'.repeat(70);
  const groups = JSON.parse(JSON.stringify(GROUPS).split('"^https?://.+"').join(JSON.stringify(long)));
  assert(JSON.stringify(groups).includes(long), 'pattern replaced');
  await reply(last('cmd', 'ext_settings'), {status: {Version: 'x'}, settings: groups});
  const sel = q('#ext-l-spoolman').closest('.fw-item').querySelector('.oui-select');
  sel.click(); await until(() => q('.oui-select-overlay') && !q('.oui-select-overlay[class*="enter-active"]'));
  await mouse(qa('.oui-select-overlay [role=option]')[0]); await until(() => !q('.oui-select-overlay')); await settle();
  await click(btn('Apply Spoolman Integration'));
  await until(dialogOpen);
  await until(() => document.activeElement === q('#dlg-input'), 'the field has focus');
  await type(q('#dlg-input'), 'http://10.0.0.2:7912');
  await yes();
  await until(dialogOpen, 'the firmware confirmation, not a rejection: ' + alerts());
  await yes();
  eq(last('cmd', 'ext_set').args.inputs, {SPOOLMAN_URL: 'http://10.0.0.2:7912'}, 'the printer checks it');
`, { needsGroups: true });

// ------------------------------------------------------------------ the page shell (app.html) and its loader
// The shell asks the plugin for app.js and app.css in parts (__asset): the mock answers from the built files.
test('shell shows its loading line until the parts arrive, then the app', `
  await until(() => __t.assetAsked.length >= 2, 'parts asked for');
  await sleep(200);
  const box = q('#u1-load');
  eq(text(box), 'U1 Control wird geladen…', 'loading line in the page language');
  assert(!box.getAttribute('role'), 'not an alert');
  assert(!q('#app > *'), 'no app before its parts');
  __t.releaseAssets();
  await until(() => q('#app > *'), 'app mounted');
  await until(() => !q('#u1-load'), 'loading line gone');
  assert(__t.assetAsked.filter(a => a.startsWith('app.js:')).length > 1, 'the script came in several parts: ' + __t.assetAsked);
  eq(qa('script[type=module]').length, 1, 'one inserted module script');
  eq(sent().filter(m => m.type === '__asset'), [], 'the app never sees the parts');
`, { noMount: true, pref: 'de', init: '__t.assetHold = true;' });

test('shell says it could not load when a part never comes, in the page language', `
  await until(() => q('#u1-load[role=alert]'), 'error shown', 8000);
  const box = q('#u1-load');
  assert(text(box).startsWith('Não foi possível carregar o U1 Control'), 'localized: ' + text(box));
  assert(text(box).includes('app.js part 2: no answer'), 'says which part: ' + text(box));
  eq(__t.assetAsked.filter(a => a === 'app.js:1').length, 2, 'asked once more before giving up');
  assert(!q('#app > *'), 'no half app');
`, { noMount: true, lang: 'pt_BR', init: '__t.assetDrop = "app.js:1"; window.__u1AssetWait = 300;' });

test('shell refuses a part from another version', `
  await until(() => q('#u1-load[role=alert]'), 'error shown');
  assert(text(q('#u1-load')).includes('another version'), text(q('#u1-load')));
`, { noMount: true, init: '__assets["app.css"].sha256 = "0".repeat(64);' });

test('shell refuses a part whose text was changed on the way', `
  await until(() => q('#u1-load[role=alert]'), 'error shown');
  assert(text(q('#u1-load')).includes('app.css: damaged'), text(q('#u1-load')));
  assert(!q('#app > *'), 'no app');
`, { noMount: true, init: '__t.assetTamper = "app.css:0";' });

// The app's module, swapped as the shell inserts it: one that throws, one that never mounts.
const SWAP_MODULE = code => `{ const add = HTMLHeadElement.prototype.appendChild;
  HTMLHeadElement.prototype.appendChild = function (el) { if (el.type === 'module') el.textContent = ${JSON.stringify(code)}; return add.call(this, el); }; }`;
test('shell shows its error when the app script throws before it mounts', `
  await until(() => q('#u1-load[role=alert]'), 'error shown');
  assert(text(q('#u1-load')).startsWith('U1 Control couldn’t load') && text(q('#u1-load')).includes('boom'), text(q('#u1-load')));
  __t.errors.length = 0;   // the thrown error is the point here
`, { noMount: true, init: SWAP_MODULE('throw new Error("boom")') });

test('shell shows its error when the app never mounts', `
  await until(() => q('#u1-load[role=alert]'), 'error shown');
  assert(text(q('#u1-load')).includes('did not start'), text(q('#u1-load')));
`, { noMount: true, init: 'window.__u1AssetWait = 500;' + SWAP_MODULE('/* nothing */') });

// Runs `code` as the shell inserts the app's module (before the app runs), then inserts it.
const ON_MODULE = code => `{ const add = HTMLHeadElement.prototype.appendChild;
  HTMLHeadElement.prototype.appendChild = function (el) { if (el.type === 'module') { ${code} } return add.call(this, el); }; }`;
test('shell: an unrelated window error before the app mounts leaves the app shown, no alert', `
  await until(() => q('#app > *'), 'app mounted');
  await until(() => !q('#u1-load'), 'loading box gone');
  assert(!q('[role=alert]') || !text(q('[role=alert]')).includes('couldn'), 'no load error');
  await connect();
  __t.errors.length = 0;   // the host's own error is the point here
`, { noMount: true, init: ON_MODULE("dispatchEvent(new ErrorEvent('error', { message: 'ResizeObserver loop completed with undelivered notifications.' }));") });

test('shell: an app that mounts after the start timer still replaces the error', `
  await until(() => q('#u1-load[role=alert]'), 'error shown first');
  await until(() => q('#app > *'), 'app mounted later', 8000);
  await until(() => !q('#u1-load'), 'error gone once the app shows');
  await connect();
`, { noMount: true, init: 'window.__u1AssetWait = 400;' + ON_MODULE("el.textContent = 'await new Promise(r => setTimeout(r, 1200));' + el.textContent;") });

test('shell: a failure while starting the app is shown once', `
  await until(() => q('#u1-load[role=alert]'), 'error shown');
  await sleep(900);   // past the start timer
  eq(qa('#u1-load strong').length, 1, 'one error, not two');
  assert(text(q('#u1-load')).includes('no head'), text(q('#u1-load')));
`, { noMount: true, init: 'window.__u1AssetWait = 300;' + ON_MODULE("throw new Error('no head');") });

test('shell: a send that fails after its part timed out does not stop the retry', `
  await until(() => q('#app > *'), 'app mounted', 8000);
  assert(__t.lateSendFailed, 'the expired send failed');
  assert(!q('#u1-load'), 'no error');
  await connect();
`, { noMount: true, init: `window.__u1AssetWait = 15000;
  { const o = window.orca, post = o.postMessage; const schedule = window.setTimeout;
    delete window.orca;
    // Expire only the first part, then expose the bridge once its retry is waiting.
    window.setTimeout = function (fn, ms, ...args) {
      if (ms !== window.__u1AssetWait) return schedule(fn, ms, ...args);
      window.setTimeout = schedule;
      return schedule(() => { fn(); window.orca = o; }, 0);
    };
    o.postMessage = function (m) { if (m && m.type === '__asset' && !__t.lateSendFailed) { __t.lateSendFailed = true; throw new Error('late send failure'); } return post.call(this, m); }; }` });

test('shell finds window.orca injected after it starts', `
  await until(() => q('#app > *'), 'app mounted');
  await connect();
`, { noMount: true, init: '{ const o = window.orca; delete window.orca; setTimeout(() => { window.orca = o; }, 300); }' });

// ------------------------------------------------------------------ bloodf Extended Firmware (Wave 7)
const W7_SETTINGS = [{id: 'web', label: 'Web', items: [
  {id: 'mirror', label: 'Mirror location', description: '', help_url: '', current: 'off', hidden: false, print_safe: true, options: [
    {value: 'on', label: 'On', confirm: '', hidden: false, print_safe: true, inputs: [{name: 'PRINTER_NAME', label: 'Printer name', placeholder: '', regex: '', optional: true}]},
    {value: 'off', label: 'Off', confirm: '', hidden: false, print_safe: true, inputs: []}]},
  {id: 'mixed', label: 'Mixed', description: '', help_url: '', current: 'a', hidden: false, print_safe: true, options: [
    {value: 'a', label: 'Alpha', confirm: '', hidden: false, print_safe: true, inputs: []},
    {value: 'b', label: 'Beta', confirm: '', hidden: false, print_safe: false, inputs: []}]}]}];
const W7_STATUS = [{id: 'version', title: 'System Information', items: [{label: 'Version', value: '2.1.0'}, {label: 'Active Layer', value: '7.0.3'}]}];
const W7_ACTIONS = [{id: 'troubleshooting', label: 'Troubleshooting', items: [
  {id: 'download-logs', label: 'Download logs', description: 'Pack the logs', help_url: '', confirm: 'Collect the logs?', background: false, download: true, print_safe: true, quick: false},
  {id: 'reboot-system', label: 'Reboot', description: '', help_url: '', confirm: '', background: false, download: false, print_safe: false, quick: false}]}];
const W7_REPLY = {status: W7_STATUS, settings: W7_SETTINGS, actions: W7_ACTIONS, source_url: 'https://github.com/bloodf/SnapmakerU1-Extended-Firmware'};

test('bloodf firmware: its sections, its project page and its own actions; a download is saved', `
  await connect('extended');
  await until(() => last('cmd', 'spools'));
  await reply(last('cmd', 'spools'), {spools: [], bindings: {}, via: 'direct'});
  await tab('settings');
  await until(() => last('cmd', 'ext_settings'), 'firmware settings asked');
  await reply(last('cmd', 'ext_settings'), ${JSON.stringify(W7_REPLY)});
  const body = text(q('#fw-h').closest('section'));
  assert(body.includes('System Information') && body.includes('7.0.3'), 'the firmware sections, as text: ' + body);
  assert(!body.includes('[object') && !body.includes('{"'), 'no section printed as an object: ' + body);
  assert(byTest('fw-source') && byTest('fw-source').getAttribute('href').includes('/bloodf/'), 'the firmware links its own project page');
  assert(!btn('Restart Klipper'), 'its own actions replace the three restarts');
  await click(btn('Run Download logs'));
  await until(dialogOpen);
  assert(dialogText().includes('Collect the logs?'), "the action's own question: " + dialogText());
  await yes();
  await reply(last('cmd', 'ext_action'), {ok: true, log: 'SUCCESS: done'});
  eq(last('cmd', 'ext_action').args, {action_id: 'download-logs'}, 'runs the action');
  await until(() => last('cmd', 'ext_download'), 'then saves its file');
  await reply(last('cmd', 'ext_download'), '/example/Downloads/logs.tar.gz');
  await until(() => toasts().includes('Saved to'), 'says where: ' + toasts());
`);

test('bloodf firmware: an optional input may stay empty; a value of its own can wait for the print', `
  await connect('extended');
  await until(() => last('cmd', 'spools'));
  await reply(last('cmd', 'spools'), {spools: [], bindings: {}, via: 'direct'});
  await tab('settings');
  await until(() => last('cmd', 'ext_settings'));
  await reply(last('cmd', 'ext_settings'), ${JSON.stringify(W7_REPLY)});
  await pick(q('#ext-l-mirror').closest('.fw-item').querySelector('.oui-select'), 'On');
  await click(btn('Apply Mirror location'));
  await until(dialogOpen);
  assert(dialogText().includes('Optional'), 'says it may stay empty: ' + dialogText());
  assert(!q('[data-dlg="yes"]').disabled, 'Apply works with the field empty');
  await yes();
  await until(dialogOpen);
  await yes();
  eq(last('cmd', 'ext_set').args, {setting_id: 'mirror', value: 'on', inputs: {PRINTER_NAME: ''}}, 'sent empty');
  await reply(last('cmd', 'ext_set'), {ok: true, log: 'SUCCESS'});
  await until(() => cmds('ext_settings').length === 2);
  await reply(last('cmd', 'ext_settings'), ${JSON.stringify(W7_REPLY)});
  await post({type: 'status', data: VIEW({state: 'printing', busy: true})});
  assert(!btn('Apply Mixed').disabled, 'Alpha is print safe');
  await pick(q('#ext-l-mixed').closest('.fw-item').querySelector('.oui-select'), 'Beta');
  assert(btn('Apply Mixed').disabled, 'Beta blocks while printing');
  assert(btn('Run Reboot').disabled && !btn('Run Download logs').disabled, 'actions follow their own block_while_printing');
`);

test('bloodf firmware: the USB camera beside the internal one, and the picture controls', `
  await connect('extended');
  await post({type: 'status', data: VIEW()});
  eq(byTest('cam-pick'), null, 'one camera: no picker');
  eq(byTest('cam-ctl'), null, 'no controls on firmware without them');
  await post({type: 'status', data: VIEW({cameras: ['internal', 'usb'], camera: 'internal', camera_controls: true})});
  await until(() => byTest('cam-pick'), 'two cameras: the picker');
  await click(qa('button', byTest('cam-pick')).find(b => text(b) === 'USB'));
  eq(last('cmd', 'select_camera').args, {camera: 'usb'}, 'asks for the USB camera');
  await reply(last('cmd', 'select_camera'), {camera: 'usb'});
  await click(byTest('cam-ctl'));
  await until(() => last('cmd', 'camera_controls'), 'controls read when opened');
  eq(last('cmd', 'camera_controls').args, {camera: 'usb'});
  await reply(last('cmd', 'camera_controls'), {available: true, brightness: 4, contrast: null, exposure: null, gain: null, white_balance: null,
    flip: {horizontal: false, vertical: null}, ranges: {brightness: [-64, 64, 1]}, presets: ['light_on']});
  const box = byTest('cam-controls');
  assert(text(box).includes('Brightness') && !text(box).includes('Contrast'), 'only the controls the camera has: ' + text(box));
  await click(btn('Flip horizontally'));
  eq(last('cmd', 'camera_controls').args, {camera: 'usb', values: {flip: {horizontal: true}}}, 'flip sent');
`);

test('bloodf firmware: a view-only remote screen shows the picture and sends no touch', `
  await connect('extended');
  await post({type: 'status', data: VIEW({screen_view_only: true})});
  await click(byTest('screen-show'));
  await post({type: 'screen', image: ${JSON.stringify(PIXEL)}});
  await until(() => byTest('screen-view-only'), 'says view only');
  await mouse(q('.u1-view-screen img')); await settle();
  eq(cmds('screen_touch').length + cmds('screen_swipe').length, 0, 'no touch sent');
  await post({type: 'status', data: VIEW({screen_view_only: false})});
  await until(() => !byTest('screen-view-only'), 'touch back on');
`);

test('bloodf firmware: a locked exhaust is set in recirculation, one held by hand goes back to automatic; the mainboard reads', `
  await connect('extended');
  await post({type: 'status', data: VIEW({features: ['cover_fan'], mainboard_temp: 44.2,
    purifier: {fitted: true, mode: 3, recirculating: true, exhaust: 0.4, inner: 0.3, exhaust_lock: true, exhaust_override: true}})});
  assert(!q('#fan-exhaust').disabled, 'the firmware keeps a hand-set speed: the field stays on');
  assert(text(byTest('tf-mainboard')).includes('44 °C'), 'mainboard: ' + text(byTest('tf-mainboard')));
  await click(btn('Back to automatic'));
  eq(cmds('unlock_exhaust').length, 1, 'unlock sent');
  await post({type: 'status', data: VIEW({features: ['cover_fan'], purifier: {fitted: true, mode: 3, recirculating: true, exhaust: 0, inner: 0.3}})});
  assert(q('#fan-exhaust').disabled && !byTest('tf-exhaust-held') && !byTest('tf-mainboard'), 'stock and paxx12: as before');
`);

test('a gradient spool (filament_color_multi mode 1) blends its colours; segments otherwise', DASH_JS + `
  await READY();
  await post({type: 'status', data: VIEW({heads: [
    head('PLA', {index: 0, colour: '#FF0000', colours: ['#FF0000', '#0000FF'], gradient: true}),
    head('PLA', {index: 1, colour: '#FF0000', colours: ['#FF0000', '#0000FF']}),
    head('PLA', {index: 2}), head('PLA', {index: 3})]})});
  const cards = qa('.hc', cell('heads'));
  const strip = i => getComputedStyle(q('.oui-slot-strip', cards[i])).backgroundImage;
  assert(cards[0].hasAttribute('data-gradient') && !strip(0).includes('%'), 'T1 blends: ' + strip(0));
  assert(!cards[1].hasAttribute('data-gradient') && strip(1).includes('%'), 'T2 segments: ' + strip(1));
`);

// ------------------------------------------------------------------ bloodf Wave 7 features (Slice 2)
const W7_FEATS = ['rfid_api', 'print_schedule', 'calibration_api', 'u1_health', 'chamber_soak', 'pause_at_layer', 'quiet_mode',
  'night_mode_schedule', 'ai_detection', 'print_preflight', 'quick_reprint'];
const W7_CMDS = ['schedule_status', 'schedule_cancel', 'rfid_peek', 'rfid_write', 'rfid_status', 'preflight', 'quick_reprint', 'health',
  'calibration_summary', 'ai_status', 'night_mode_status', 'night_mode_toggle', 'chamber_soak', 'pause_at_layer'];
const W7_UI = '[data-test^="w7-"], [data-rfid-peek], #w7-health, #w7-cal, #w7-ai';
const W7_JS = `
const W7 = (wave7, extra) => VIEW({capabilities: {features: ${JSON.stringify(W7_FEATS)}}, wave7: {chamber_soak: null, pause_at_layer: null,
  quiet_mode: null, schedule: null, night_mode: null, health_alerts: [], ...wave7}, ...extra});
const w7Asked = () => ${JSON.stringify(W7_CMDS)}.flatMap(c => cmds(c).map(m => m.cmd));
`;

for (const [name, kind, caps] of [['stock', 'stock', undefined], ['paxx12 (capabilities 404)', 'extended', null]]) {
  test(`Wave 7: ${name} shows none of it and asks nothing`, W7_JS + `
    await connect('${kind}');
    await post({type: 'status', data: VIEW({state: 'complete', filename: 'a.gcode', ${caps === null ? 'capabilities: null, ' : ''}heads: [0, 1, 2, 3].map(i => head('PLA', {index: i}))})});
    await settle();
    eq(qa('${W7_UI}').length, 0, 'no Wave 7 element on the dashboard');
    await tab('settings'); await settle();
    eq(qa('${W7_UI}').length, 0, 'no Wave 7 card in the settings');
    eq(w7Asked(), [], 'no Wave 7 command sent');
  `);
}

test('Wave 7: the printer keeps the scheduled start; cancel asks first', W7_JS + `
  await connect('extended');
  await post({type: 'status', data: W7({schedule: {scheduled: true, state: 'waiting', filename: 'a.gcode', start_at: Date.now() / 1000 + 3600,
    preheat_bed_temp: 60, preheat_lead_s: 900, preheat_started: false, error: ''}})});
  await until(() => byTest('w7-schedule'), 'the schedule strip');
  assert(text(byTest('w7-schedule')).includes('a.gcode') && text(byTest('w7-schedule')).includes('60 °C'), 'file and preheat: ' + text(byTest('w7-schedule')));
  await click(byTest('w7-sched-cancel'));
  await until(dialogOpen, 'asks first');
  await no();
  eq(cmds('schedule_cancel').length, 0, 'Go back cancels nothing');
  await click(byTest('w7-sched-cancel'));
  await until(dialogOpen);
  await yes();
  await until(() => last('cmd', 'schedule_cancel'), 'cancel sent');
  await reply(last('cmd', 'schedule_cancel'), {scheduled: false, state: 'cancelled'});
  await post({type: 'status', data: W7({schedule: {scheduled: false, state: 'cancelled', filename: 'a.gcode'}})});
  await until(() => !byTest('w7-schedule'), 'strip gone');
  await post({type: 'status', data: W7({schedule: {scheduled: false, state: 'missed_schedule_window', filename: 'a.gcode', error: 'printer was off'}})});
  await until(() => byTest('w7-sched-missed'), 'a missed start is said');
  assert(text(byTest('w7-sched-missed')).includes('printer was off'), text(byTest('w7-sched-missed')));
`);

test('Wave 7: pause at a layer of the running print, then cancel it', W7_JS + `
  await connect('extended');
  await post({type: 'status', data: W7({pause_at_layer: {enabled: false, current_layer: 3, total_layer: 40}}, {state: 'printing', busy: true, filename: 'a.gcode'})});
  await until(() => byTest('w7-pal'), 'pause at layer row');
  assert(byTest('w7-pal-set').disabled, 'Apply waits for a layer');
  await type(q('#w7-pal'), '12');
  q('#w7-pal').blur(); await settle();
  await click(byTest('w7-pal-set'));
  eq(last('cmd', 'pause_at_layer').args, {enable: true, layer: 12}, 'layer sent');
  await reply(last('cmd', 'pause_at_layer'), true);
  await post({type: 'status', data: W7({pause_at_layer: {enabled: true, target_layer: 12, current_layer: 4}}, {state: 'printing', busy: true, filename: 'a.gcode'})});
  await until(() => text(byTest('w7-pal')).includes('12'), 'says the layer');
  await click(byTest('w7-pal-off'));
  eq(last('cmd', 'pause_at_layer').args, {enable: false}, 'cleared');
`);

test('Wave 7: quick reprint shows the printer check, asks on a mismatch (409), says busy', W7_JS + `
  await connect('extended');
  await post({type: 'status', data: W7({}, {state: 'complete', filename: 'a.gcode'})});
  await until(() => last('cmd', 'preflight'), 'the check asked for the last file');
  eq(last('cmd', 'preflight').args, {filename: 'a.gcode'});
  await reply(last('cmd', 'preflight'), {ok: false, filename: 'a.gcode', mismatches: [{message: 'T2 holds PETG, the file wants PLA'}], warnings: [], clean_bed: true});
  await until(() => byTest('w7-preflight'), 'issues listed');
  assert(text(byTest('w7-preflight')).includes('PETG'), text(byTest('w7-preflight')));
  await click(byTest('w7-quick-reprint'));
  eq(last('cmd', 'quick_reprint').args, {filename: 'a.gcode', force: false, run_bed_check: false}, 'first try, not forced');
  await reply(last('cmd', 'quick_reprint'), {started: false, reason: 'mismatch', message: 'Preflight failed: T2 PETG != PLA'});
  await until(dialogOpen, 'asks to start anyway');
  assert(dialogText().includes('T2 PETG'), dialogText());
  await yes();
  await until(() => cmds('quick_reprint').length === 2, 'forced');
  eq(last('cmd', 'quick_reprint').args.force, true);
  await reply(last('cmd', 'quick_reprint'), {started: true, ok: false});
  await until(() => toasts().includes('Reprint started'), 'started: ' + toasts());
  await click(byTest('w7-quick-reprint'));
  await reply(last('cmd', 'quick_reprint'), {started: false, reason: 'busy', message: 'Cannot reprint while printer is printing'});
  await until(() => toasts().includes('Cannot reprint'), 'busy said: ' + toasts());
  await click(byTest('w7-quick-reprint'));
  await fail(last('cmd', 'quick_reprint'), 'quick reprint is disabled');
  await until(() => toasts().includes('disabled'), 'a 403 is an error toast: ' + toasts());
`);

test('Wave 7: night mode toggle and settings; chamber soak start and cancel', W7_JS + `
  await connect('extended');
  await post({type: 'status', data: W7({night_mode: {active: false, schedule_enabled: true, start_time: '22:00', end_time: '07:00', dim_backlight: true,
    backlight_available: true, backlight_pct: 15}, chamber_soak: {active: false, stage: 'idle'}})});
  await until(() => byTest('w7-night') && byTest('w7-soak'), 'both rows');
  assert(text(byTest('w7-night')).includes('22:00'), text(byTest('w7-night')));
  await click(q('[role=switch], input[type=checkbox]', byTest('w7-night')));
  eq(last('cmd', 'night_mode_toggle').args, {enable: true}, 'toggled');
  await reply(last('cmd', 'night_mode_toggle'), {active: true});
  await click(byTest('w7-night-edit'));
  await until(() => byTest('w7-night-form'), 'settings form');
  await click(byTest('w7-night-save'));
  await until(() => last('cmd', 'night_mode_config'), 'saved');
  eq(last('cmd', 'night_mode_config').args.cfg.start_time, '22:00');
  await reply(last('cmd', 'night_mode_config'), {});
  await click(byTest('w7-soak-start'));
  eq(last('cmd', 'chamber_soak').args, {target: 45, hold: 600}, 'soak with its defaults');
  await reply(last('cmd', 'chamber_soak'), true);
  await post({type: 'status', data: W7({chamber_soak: {active: true, stage: 'holding', current_temp: 44, target_temp: 45, hold_remaining_s: 300}})});
  await until(() => text(byTest('w7-soak')).includes('44 / 45'), 'soak progress: ' + text(byTest('w7-soak')));
  await click(btn('Cancel the chamber soak'));
  await until(() => last('cmd', 'chamber_soak_cancel'), 'cancel sent');
`);

test('Wave 7: RFID Studio inspects a tag and writes one, then the printer reads it in', W7_JS + `
  await connect('extended');
  await post({type: 'status', data: W7({})});
  await until(() => q('[data-rfid-peek="1"]'), 'inspect button');
  await click(q('[data-rfid-peek="1"]'));
  eq(last('cmd', 'rfid_peek').args, {head: 1});
  await reply(last('cmd', 'rfid_peek'), {writer_enabled: true, state: 'idle', uid: '04A1B2C3D4E5F6', chip: 'NTAG215', writable: true, free_bytes: 400,
    progress: null, total: null, error_code: '', message: '', openspool: {VENDOR: 'Acme', MAIN_TYPE: 'PLA'}});
  await until(() => q('[data-rfid-result="1"]'), 'the tag');
  assert(text(q('[data-rfid-result="1"]')).includes('NTAG215') && text(q('[data-rfid-result="1"]')).includes('Acme PLA'), text(q('[data-rfid-result="1"]')));
  await click(q('[data-rfid-write="1"]'));
  await until(() => q('[data-rfid-form="1"]'), 'write form');
  await click(q('[data-rfid-send="1"]'));
  await until(() => last('cmd', 'rfid_write'), 'write sent');
  const w = last('cmd', 'rfid_write').args;
  eq([w.head, w.payload.uid, w.payload.type, w.payload.overwrite], [1, '04A1B2C3D4E5F6', 'PLA', true], 'what is written');
  await reply(last('cmd', 'rfid_write'), {state: 'writing', progress: 0, total: 5});
  await until(() => last('cmd', 'rfid_status'), 'follows the write', 3000);
  await reply(last('cmd', 'rfid_status'), {state: 'done', progress: 5, total: 5});
  await until(() => last('cmd', 'reread_rfid'), 'the printer reads the tag in');
  eq(last('cmd', 'reread_rfid').args, {head: 1});
  await until(() => toasts().includes('Tag of T2 written'), toasts());
`);

test('Wave 7: health alert on the dashboard; health, calibration and camera checks in the settings', W7_JS + `
  await connect('extended');
  await post({type: 'status', data: W7({health_alerts: [{code: 'emmc_wear', severity: 'warning', message: 'eMMC wear B 80%'}]})});
  await until(() => byTest('w7-health-banner'), 'the alert banner');
  assert(text(byTest('w7-health-banner')).includes('eMMC wear'), text(byTest('w7-health-banner')));
  await tab('settings');
  await until(() => last('cmd', 'health') && last('cmd', 'calibration_summary') && last('cmd', 'ai_status'), 'the three cards read');
  await reply(last('cmd', 'health'), {emmc: {pre_eol: 'normal'}, memory: {}, thermal: {}, modular_layer: {}, toolchanger: {},
    alerts: [{code: 'emmc_wear', severity: 'warning', message: 'eMMC wear B 80%'}]});
  await reply(last('cmd', 'calibration_summary'), {smart_flow: {}, input_shaper: {graphs_enabled: true, artifacts: [{name: 'shaper_calibrate_x.png', kind: 'png'}]}, phase_stepping: {}, wave7_flows: {},
    macros: {smart_flow: false, apa: false, phase: false}});
  await reply(last('cmd', 'ai_status'), {available: true, lmd_running: true, main_enable: true, sensitivity: 'low',
    noodle: {enable: true, sensitivity: 'low'}, clean_bed: {enable: false, sensitivity: ''}, wraphead: {enable: null, sensitivity: ''}});
  await until(() => byTest('w7-health-alerts'), 'alerts in the card');
  await until(() => q('[data-graph="shaper_calibrate_x.png"]'), 'the shaper graph button');
  await click(q('[data-graph="shaper_calibrate_x.png"]'));
  await reply(last('cmd', 'calibration_artifact'), {name: 'shaper_calibrate_x.png', png: 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='});
  await until(() => byTest('w7-graph'), 'graph shown');
  assert(q('img', byTest('w7-graph')).src.startsWith('data:image/png;base64,'), 'a data: picture');
  await until(() => byTest('w7-ai-lmd'), 'detector state');
  await click(byTest('w7-ai-bed'));
  await fail(last('cmd', 'ai_trigger'), 'the U1 is busy; wait for it to finish first');
  await until(() => toasts().includes('busy'), 'a 409 says busy: ' + toasts());
`);

// ------------------------------------------------------------------ experimental prime tower features (#288, #289, #290)
const TW_OFF = { tower_savings_hint: false, towerless_diagnostics: false, experimental_swapless: false, swapless_batch: 2, swapless_clear_radius_mm: 35,
  swapless_max_dz_mm: 1.2, swapless_z_hop_mm: 1, experimental_inpart_prime: false, inpart_prime_max_mm: 3 };
const TW_JS = `const twConfig = extra => post({type: 'config', mode: 'automagic', stored: {}, version: 't', spooler: {}, automations: [], settings: {mode: 'automagic', ...${JSON.stringify(TW_OFF)}, ...extra}});
const isOn = id => { const el = q('#' + id); return el.checked === true || el.getAttribute('aria-checked') === 'true'; };
`;
test('experimental: every switch in Settings is off, asks for supervision when turned on and is saved', TW_JS + `
  await connect();
  await post({type: 'status', data: VIEW()});
  await twConfig({});
  await tab('settings');
  await until(() => byTest('experimental'), 'the group');
  assert(text(byTest('experimental')).includes('Experimental: less prime tower'), 'labelled experimental');
  for (const id of ['tw-hint', 'tw-diag', 'tw-swapless', 'tw-inpart']) assert(!isOn(id), id + ' is off');
  assert(!byTest('tw-warn') && !q('#swapless_clear_radius_mm') && !q('#inpart_prime_max_mm') && !byTest('strip-make') && !byTest('tw-stats'), 'nothing more while all is off');
  await click(q('#tw-swapless'));
  await until(() => byTest('tw-warn'), 'the supervision banner');
  assert(text(byTest('tw-warn')).includes('supervise') && text(byTest('tw-warn')).includes('Stay with the printer'), text(byTest('tw-warn')));
  eq(['swapless_clear_radius_mm', 'swapless_max_dz_mm', 'swapless_z_hop_mm'].map(k => q('#' + k).value), ['35', '1.2', '1'], 'its numbers, at their defaults');
  await click(q('#tw-inpart'));
  eq(q('#inpart_prime_max_mm').value, '3', 'the prime limit');
  await type(q('#swapless_clear_radius_mm'), '10');
  q('#swapless_clear_radius_mm').blur(); await settle();
  eq(q('#swapless_clear_radius_mm').value, '25', 'never below 25 mm');
  await click(q('#tw-diag'));
  assert(!byTest('strip-make'), 'the tools come once it is saved');
  await click(btn('Save'));
  await until(() => last('save_settings'), 'saved');
  const saved = last('save_settings').settings;
  eq([saved.experimental_swapless, saved.experimental_inpart_prime, saved.towerless_diagnostics, saved.swapless_clear_radius_mm, !!saved.tower_savings_hint], [true, true, true, 25, false], 'what is saved');
`);

test('experimental: swap times and their reset; the strip test only after its warning, never started', TW_JS + `
  await connect();
  await post({type: 'status', data: VIEW({swap_times: {count: 12, median: 5.6, mean: 6, tower_count: 11, tower_median: 13, tower_mean: 13.8, updated: 1, needed: 10}})});
  await twConfig({towerless_diagnostics: true});
  await tab('settings');
  await until(() => byTest('tw-stats'), 'the times');
  assert(text(byTest('tw-stats')).includes('12 timed') && text(byTest('tw-stats')).includes('11 visits') && text(byTest('tw-stats')).includes('13.8 s'), text(byTest('tw-stats')));
  await click(byTest('tw-reset'));
  await until(() => last('cmd', 'swap_times_reset'), 'reset sent');
  await reply(last('cmd', 'swap_times_reset'), {reset: true});
  assert(byTest('strip-make').disabled, 'no file chosen yet');
  const select = byTest('strip-file');
  await reveal(select);
  const asked = cmds('files').length;
  select.click();
  await until(() => cmds('files').length > asked, 'the files are read');
  await reply(last('cmd', 'files'), {path: 'gcodes', dirs: [], files: [{name: 'four colours.gcode', revision: 'r1'}, {name: 'notes.txt'}], free: 1});
  const option = () => qa('.oui-select-overlay [role=option]').find(o => text(o) === 'four colours.gcode');
  await until(option, 'the G-code files, read when the list opens');
  eq(qa('.oui-select-overlay [role=option]').length, 1, 'only G-code');
  await mouse(option());
  await until(() => !q('.oui-select-overlay'), 'chosen');
  await click(byTest('strip-make'));
  assert(dialogOpen() && ['experimental', 'Bench U1', 'empty', 'stay with the printer'].every(x => dialogText().includes(x)), dialogText());
  await no();
  eq(cmds('strip_test').length, 0, 'going back sends nothing');
  await click(byTest('strip-make'));
  await yes();
  await until(() => last('cmd', 'strip_test'), 'sent once confirmed');
  eq(last('cmd', 'strip_test').args, {path: 'gcodes/four colours.gcode', mode: 'quick', confirmed: true, revision: 'r1'}, 'what is asked for');
  const strip = (n, tool, measured) => ({n, tool, treat: 'part2', measured, column: 0, row: n - 1, x: 12, y: 22 + 5 * n, idle: measured ? 125 : null});
  await reply(last('cmd', 'strip_test'), {mode: 'quick', minutes: 13, bed: 270, length: 50, height: 2.75, temps: [220, 220, 220, 220], filename: 'U1 strip test quick 0a1b2c3d.gcode', strips: [strip(1, 0, false), strip(2, 1, true)]});
  await until(() => byTest('strip-map'), 'the strip map');
  assert(text(byTest('strip-stored')).includes('not started') && text(byTest('strip-stored')).includes('U1 strip test quick 0a1b2c3d.gcode'), text(byTest('strip-stored')));
  eq(qa('.tw-strip', byTest('strip-map')).length, 2, 'one bar per strip');
  assert(byTest('strip-map').textContent.includes('T2, 2 mm extra, rested 125 s') && byTest('strip-map').textContent.includes('T1, not measured'), text(byTest('strip-map')));
  eq(cmds('print_file').length, 0, 'nothing is printed');
  await post({type: 'selection_changed'});
  await post({type: 'status', data: VIEW()});
  await connect();
  await until(() => !byTest('strip-map') && byTest('strip-make').disabled, 'another printer: its test and its file are gone');
`);

test('experimental: the strip test is off through Snapmaker Cloud and says why; the prime stops at 3 mm', TW_JS + `
  await connect();
  await post({type: 'status', data: VIEW({lan_only: 'Not available through Snapmaker Cloud: connect to the U1 on your network for this.'})});
  await twConfig({towerless_diagnostics: true, experimental_inpart_prime: true});
  await tab('settings');
  await until(() => byTest('strip-remote'), 'the reason');
  assert(text(byTest('strip-remote')).includes('on your network') && byTest('strip-make').disabled, text(byTest('strip-remote')));
  await type(q('#inpart_prime_max_mm'), '8');
  q('#inpart_prime_max_mm').blur(); await settle();
  eq(q('#inpart_prime_max_mm').value, '3', 'never above what a prime can be');
`);

const TW_KINDS = { filaments: { 0: 'plain', 1: 'plain', 2: 'plain', 3: 'plain' }, heads: ['plain', 'plain', 'plain', 'plain'] };
const TW_SETUP = { ...SETUP_FULL, experimental: { kinds: TW_KINDS } };
const TRIAL = { tower_box: [1, 1, 9, 9],
  savings: { toolchanges: 522, tower_grams_total: 11.4, tower_pct: 43.2, tower_grams_per_tool: { 0: 3, 1: 2.8, 2: 2.8, 3: 2.8 }, total_grams: 26.4, slicer_time_s: 7954, estimated_time_s: 7204, swap_s: 13.8, swap_s_source: 'default' },
  swapless: { swaps_before: 522, swaps_after: 264, windows: 87, blocked: 4, layers: 175, saved_s: 1548 },
  inpart: { primed: 400, skipped: { visible: 119, first: 3, unknown: 0, short: 0 }, added_mm: { 0: 120.5, 1: 99 }, e_before: { 0: 900, 1: 800 }, e_after: { 0: 1020.5, 1: 899 }, infill_first: true },
  inpart_after: { primed: 200, skipped: { visible: 61, first: 3, unknown: 0, short: 0 }, added_mm: { 0: 60, 1: 50 }, e_before: { 0: 900, 1: 800 }, e_after: { 0: 960, 1: 850 }, infill_first: false } };
test('setup: with everything experimental off there is no such section and nothing about it is sent', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(!byTest('experimental'), 'no section');
  await click(byTest('send'));
  assert(!('experimental' in __t.submits[0]), 'the answer is as before');
`, { mode: 'setup', data: SETUP_FULL });

test('setup: the tower cost, the dry run and both switches, off for every print', TW_JS + `
  await until(() => byTest('exp-wait'), 'the file is being read');
  assert(!byTest('send').disabled, 'Send does not wait for it');
  await post({experimental: ${JSON.stringify(TRIAL)}});
  await until(() => byTest('tower-cost'), 'the cost');
  const cost = text(byTest('tower-cost'));
  assert(['11.4 g', '43.2 %', '120 min', '522 tool changes at a typical 13.8 s', 'T3 2.8 g'].every(x => cost.includes(x)), cost);
  eq(byTest('tower-advice').dataset.advice, 'try_off', 'all plain PLA: worth a test');
  assert(text(byTest('swapless-dry')).includes('522 → 264') && text(byTest('swapless-dry')).includes('26 min'), text(byTest('swapless-dry')));
  assert(text(byTest('exp-swapless')).includes('merged: 87') && text(byTest('exp-swapless')).includes('too close: 4'), text(byTest('exp-swapless')));
  assert(text(byTest('inpart-dry')).includes('400 of 522') && !byTest('infill-first'), text(byTest('exp-inpart')));
  assert(text(byTest('inpart-balance')).includes('T1 900.0 → 1020.5 mm'), text(byTest('inpart-balance')));
  assert(!byTest('exp-warn') && !isOn('su-exp-sl') && !isOn('su-exp-ip'), 'both off, no banner');
  await click(q('#su-exp-sl'));
  assert(text(byTest('exp-warn')).includes('supervise this print'), 'the banner: ' + text(byTest('exp-warn')));
  assert(text(byTest('inpart-dry')).includes('200 of 264'), 'the prime follows SwapLess: ' + text(byTest('inpart-dry')));
  assert(byTest('infill-first'), 'infill first is recommended');
  await click(byTest('send'));
  eq(__t.submits[0].experimental, {swapless: true, inpart: false}, 'what is asked for this print');
`, { mode: 'setup', data: TW_SETUP });

test('setup: a filament that oozes keeps the tower; unknown ones get the numbers only', `
  await post({experimental: {savings: ${JSON.stringify(TRIAL.savings)}}});
  await until(() => byTest('tower-advice'), 'advice');
  eq(byTest('tower-advice').dataset.advice, 'keep', 'Silk on T3');
  assert(!byTest('exp-swapless') && !byTest('exp-inpart'), 'only what is on in Settings');
  await post({heads: ${JSON.stringify(SETUP_FULL.heads)}, busy: false, map: {}, kinds: ${JSON.stringify({ ...TW_KINDS, heads: ['plain', 'plain', 'unknown', 'plain'] })}});
  await until(() => !byTest('tower-advice'), 'another spool, not known: no advice');
  assert(byTest('tower-cost'), 'the cost stays');
  await click(byTest('send'));
  eq(__t.submits[0].experimental, {swapless: false, inpart: false}, 'nothing asked for');
`, { mode: 'setup', data: { ...TW_SETUP, experimental: { kinds: { ...TW_KINDS, heads: ['plain', 'plain', 'stringy', 'plain'] } } } });

test('setup: no card without a tower or with one filament when only its cost is asked for; short times in seconds', `
  await post({experimental: {tower_box: null, savings: null}});
  assert(!byTest('experimental'), 'nothing to say: no card');
  await post({experimental: {savings: ${JSON.stringify({ ...TRIAL.savings, estimated_time_s: 41 })}, swapless: ${JSON.stringify({ ...TRIAL.swapless, saved_s: 12, short: 7 })}}});
  await until(() => byTest('tower-cost'), 'the cost');
  assert(text(byTest('tower-cost')).includes('about 41 s') && !text(byTest('tower-cost')).includes('min'), text(byTest('tower-cost')));
  assert(text(byTest('swapless-dry')).includes('about 12 s less'), text(byTest('swapless-dry')));
  assert(text(byTest('swapless-short')).endsWith('cool: 7.'), text(byTest('swapless-short')));
`, { mode: 'setup', data: TW_SETUP });
test('setup: one filament: the experimental card never shows while the file is read', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(!byTest('experimental'), 'no card');
`, { mode: 'setup', data: { ...TW_SETUP, filaments: TW_SETUP.filaments.slice(0, 1), map: { 0: 0 } } });
test('setup: one filament: the finished dry run stays silent too, whatever it answers', `
  await until(() => sent().some(m => m.ready), 'ready posted');
  const no = {why: 'it prints with one toolhead only'};
  for (const answer of [{savings: null, tower_box: null, swapless: no, inpart: no}, {swapless: no}, {inpart: no}, null]) {
    await post({experimental: answer});
    assert(!byTest('experimental') && !byTest('swapless-why') && !byTest('inpart-why'), 'no card: ' + JSON.stringify(answer));
  }
  await click(byTest('send'));
  eq(__t.submits[0].experimental, {swapless: false, inpart: false}, 'nothing asked for');
`, { mode: 'setup', data: { ...TW_SETUP, filaments: TW_SETUP.filaments.slice(0, 1), map: { 0: 0 } } });

test('setup: another toolhead or printer asks for a new dry run and switches both features off', `
  await post({experimental: ${JSON.stringify(TRIAL)}});
  await until(() => byTest('use-swapless'), 'the first dry run');
  await click(q('#su-exp-sl'));
  await post({heads: HEADS_NOW, busy: false, map: {0: 1, 1: 0}});
  await until(() => byTest('exp-wait'), 'the numbers are gone');
  const first = sent().filter(m => 'trial' in m).at(-1);
  eq([first.map['0'], first.map['1']], [1, 0], 'asked for the toolheads shown now');
  await post({experimental: ${JSON.stringify(TRIAL)}, trial: first.trial - 1});
  assert(byTest('exp-wait'), 'a late answer to the last question is not shown');
  await post({experimental: ${JSON.stringify(TRIAL)}, trial: first.trial});
  await until(() => byTest('use-swapless'), 'the new one');
  assert(!q('#su-exp-sl').checked && q('#su-exp-sl').getAttribute('aria-checked') !== 'true', 'off again');
`.replace('HEADS_NOW', JSON.stringify(SETUP_FULL.heads)), { mode: 'setup', data: TW_SETUP });

test('setup: what does not fit this print says why and cannot be switched on', `
  await post({experimental: {savings: null, swapless: {why: 'it has a prime tower; slice it again with the prime tower off'},
    inpart: ${JSON.stringify({ ...TRIAL.inpart, primed: 0, added_mm: {}, infill_first: false })}}});
  await until(() => byTest('swapless-why'), 'the reason');
  assert(text(byTest('swapless-why')).includes('prime tower off') && text(byTest('tower-cost')).includes('no prime tower'), text(byTest('experimental')));
  assert(q('#su-exp-sl').disabled && q('#su-exp-ip').disabled && byTest('inpart-none'), 'both switches stay off');
  await post({experimental: null});
  assert(!byTest('experimental'), 'a file that could not be read: no section');
  assert(!byTest('send').disabled, 'the print can be sent');
`, { mode: 'setup', data: TW_SETUP });

// ------------------------------------------------------------------ runner
const workers = workerCount();   // WORKERS: default 2, 1..4
const filter = process.argv[2];
const chosen = scenarios.filter(s => !filter || s.name.includes(filter));
// LIST=1: the names that would run, as JSON, without a browser (test_ui_page.py sizes its time budget and checks that
// every one of them ran).
if (process.env.LIST) { console.log(JSON.stringify(chosen.map(s => s.name))); process.exit(0); }
const page = await builtPage();
const dir = await mkdtemp(join(tmpdir(), 'u1-page-'));
// One browser for the run; each worker is a page in its own browser context and window (never a hidden tab).
const browser = await launch();

// Register the host on a fresh about:blank. It runs only on navigation, after the previous window has closed.
async function prepare(sc) {
  let p;
  try {
    p = await browser.newPage();
    const started = Date.now();
    await p.size(...(sc.size ?? [1280, 900]));
    // The system's own Reduce Motion setting reaches headless Chrome: a scenario about motion says which one it means.
    if (sc.motion) await p.call('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: sc.motion }] });
    // seed: the settings page remembered from an earlier visit (OuiSettings' own key: page path and its page ids)
    const seed = sc.lastPage ? `localStorage.setItem('oui-settings:' + location.pathname + ':' + ${JSON.stringify(PAGES.join(','))}, ${JSON.stringify(sc.lastPage)});` : '';
    await p.init(MOCK_HOST + `try { localStorage.clear(); ${seed} } catch {}` + (sc.init ?? ''));
    return { p, setupMs: Date.now() - started };
  } catch (error) {
    return { p, error };   // report a failed setup when its scenario starts
  }
}

const lanes = Array.from({ length: Math.min(workers, chosen.length) }, (_, worker) => worker);
let failed = 0;
const results = [];
try {
  await Promise.all(lanes.map(async worker => {
    let next;
    for (let k = worker; k < chosen.length; k += workers) {
      const sc = chosen[k];
      const boot = sc.mode === 'setup' ? { mode: 'setup', version: 'test', lang: sc.lang ?? 'en', data: sc.data ?? SETUP_DATA }
        : { mode: 'app', version: 'test', lang: sc.lang ?? 'en', pref: sc.pref ?? 'auto' };
      const file = join(dir, `p${k}.html`);
      await writeFile(file, preparePage(page, boot));
      const ready = await (next ?? prepare(sc));
      next = undefined;
      const { p } = ready;
      if (!p) throw ready.error;
      const started = Date.now();
      try {
        if ('error' in ready) throw ready.error;
        await p.goto(pathToFileURL(file).href);
        if (workers === 1 && k + 1 < chosen.length) next = prepare(chosen[k + 1]);
        // A scenario may return { carry }; its `after` runs on the same page loaded again (what the plugin stored, CARRY).
        const body = (code, carry) => `(async () => { ${HELPERS} ${PRELUDE} const GROUPS = ${JSON.stringify(GROUPS)}; const HEADS = ${JSON.stringify(SETUP_DATA.heads)};
          const CARRY = ${JSON.stringify(carry ?? null)};
          ${sc.noMount ? '' : "await until(() => document.querySelector('#app > *'), 'app mounted');"}
          const __r = await (async () => { ${code} })();
          await settle();
          return { carry: __r && __r.carry, violations: __t.violations, rejections: __t.rejections, errors: __t.errors };
        })()`;
        let probe = await p.evaluate(body(sc.body));
        if (probe.violations.length || probe.rejections.length || probe.errors.length) throw new Error('page problems: ' + JSON.stringify(probe));
        if (sc.after) {
          await p.goto(pathToFileURL(file).href);
          probe = await p.evaluate(body(sc.after, probe.carry));
          if (probe.violations.length || probe.rejections.length || probe.errors.length) throw new Error('page problems after reload: ' + JSON.stringify(probe));
        }
        results.push({ name: sc.name, ok: true, ms: ready.setupMs + (Date.now() - started) });
        console.log(`ok   ${sc.name}`);
      } catch (e) {
        failed++;
        results.push({ name: sc.name, ok: false, error: String(e.message || e) });
        console.log(`FAIL ${sc.name}\n     ${String(e.message || e).split('\n')[0]}`);
      } finally {
        await p.close();
      }
    }
  }));
} finally {
  await browser.close();
  await rm(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
}
if (process.env.RESULTS) await writeFile(process.env.RESULTS, JSON.stringify(results, null, 2));
console.log(`${chosen.length - failed}/${chosen.length} page scenarios passed`);
if (failed || !chosen.length) process.exit(1);
console.log('PASS');

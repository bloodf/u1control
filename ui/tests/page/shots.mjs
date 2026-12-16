// MOCK evidence: the built page in owned headless Chrome (CSP, scripted bridge), screenshots in light/dark,
// en/pt-BR (LANGS=… any host language), 1280/720 px and 200 % zoom, with overflow and DOM measurements. Not a substitute for OrcaSlicer.
//   OUT=<dir> PAGE=<page with icons> node tests/page/shots.mjs
import { writeFile, mkdtemp, rm, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { launch, MOCK_HOST, HELPERS, preparePage } from './cdp.mjs';
import { SETUP_FULL } from './setup-data.mjs';

const OUT = process.env.OUT; const page = await readFile(process.env.PAGE, 'utf8');
const SETUP = SETUP_FULL;
const STATE = `
await until(() => __t.sent.find(m => m.type === 'hello'));
const hello = __t.sent.find(m => m.type === 'hello');
const IDLE = SCN === 'idle';
const VIEW = {state: IDLE ? 'standby' : 'printing', message: '', filename: IDLE ? '' : 'desk_organiser_plate_1.gcode', progress: IDLE ? 0 : 0.37, layer: IDLE ? 0 : 142, total_layers: IDLE ? 0 : 380, print_duration: 4100, total_duration: 4500, left: IDLE ? null : 6981,
  extruders: [0,1,2,3].map(i => ({temp: i === 0 ? 219.6 : 25, target: i === 0 ? 220 : 0, active: i === 0})), bed: {temp: 59.8, target: 60},
  heads: ['PLA','PETG','','PLA'].map((t, i) => ({loaded: !!t, type: t, vendor: t ? 'Generic' : '', sub_type: t ? 'Basic' : '', colour: ['#e5484d','#3e63dd','','#78cfd5'][i], official: i === 0})),
  rfid: [{vendor: 'Snapmaker', type: 'PLA', uid: '04A1', official: true}, null, null, null], options: {bed_level: true, flow_calibrate: true, time_lapse_camera: false, unload_when_done: false},
  purifier: {fitted: true, exhaust: 0.6, inner: 0.3}, chamber: 38.4, fan: IDLE ? 0 : 1, aux_fan: IDLE ? 0 : 0.4,
  drivers: [['X', 45], ['Y', 47], ['Z', null], ['T1', null], ['T2', null], ['T3', null], ['T4', null]].map(([name, temp]) => ({name, temp, state: IDLE ? null : 'ok'})), feed: [{state: 'loaded'},{state: 'loaded'},{state: 'empty'},{state: 'loaded'}], busy: !IDLE, machine_state: IDLE ? 'IDLE' : 'PRINTING', bindings: {'0': 7}, light: true, speed_factor: 1};
if (SCN !== 'notarget') {
  __t.handler({type: 'reply', id: hello.id, result: {firmware: {kind: 'stock', version: '2.0.0.205'}, address: '192.168.1.40', printer: 'Bench U1', generation: 1, limits: {hotend: 320, bed: 110}}});
  __t.handler({type: 'status', data: VIEW});
} else __t.handler({type: 'reply', id: hello.id, error: 'Select a Snapmaker U1 printer, or set "host" in U1 Control’s plugin config.', no_target: true});
await settle();
const ans = (cmd, r) => { const m = [...__t.sent].reverse().find(x => x.type === 'cmd' && x.cmd === cmd); if (m) __t.handler({type: 'reply', id: m.id, result: r}); };
await sleep(50);
ans('spools', {spools: [{id: 7, name: 'Matte Black', vendor: 'Generic', material: 'PLA', colour: '#111111', remaining: 640, initial: 1000}, {id: 11, name: 'Cobalt Blue', vendor: 'Acme', material: 'PETG', colour: '#2850a8', remaining: 40, initial: 1000},
  {id: 12, name: 'Tricolour Silk', vendor: 'Acme', material: 'PLA', colour: '#e5484d', colours: ['#e5484d', '#f5d90a', '#3e63dd'], remaining: 310, initial: 1000}], bindings: {'0': 7, '3': 12}, via: 'direct'});
ans('stock', {spooler: {state: 'active', text: '', version: '0.20.1'}, stock: {state: 'stale', code: 'stale', text: '', key: 's:1', ts: Date.now() / 1000 - 300,
  rows: [{id: 7, name: 'Matte Black', vendor: 'Generic', material: 'PLA', colour: '#111111', colours: [], remaining: 640, initial: 1000, low: false, use_first: true, location: 'Shelf A'},
         {id: 11, name: 'Cobalt Blue', vendor: 'Acme', material: 'PETG', colour: '#2850a8', colours: [], remaining: 40, initial: 1000, low: true, use_first: false, location: 'Dry box'}]},
  same_spoolman: true, usage: 'u1control', bindings: {'0': 7}});
ans('usage', {pending: [], unconfirmed: [{id: 'a', at: null, spool: 7, grams: 12.5, head: 0, file: 'gcodes/benchy.gcode', error: 'Spoolman timed out', printer: '192.168.1.40', printer_name: 'Bench U1'}],
  acknowledged: [], acknowledged_total: 0, save_error: '', restore_notice: ''});
// Each loaded head's preset for Apply to project filaments (T1 picked by hand, T2 a close call).
{ const m = [...__t.sent].reverse().find(x => x.type === 'preset_matches'); const R = (n, s, r) => ({name: n, score: s, reasons: r});
  if (m) __t.handler({type: 'reply', id: m.id, result: {matches: [
    {head: 0, ...R('Snapmaker PLA SnapSpeed @U1', 59, [['material', 'PLA'], ['vendor', 'Snapmaker'], ['printer', '']]), source: 'remembered', confident: true, remembered_key: 'tag:04a1', candidates: []},
    {head: 1, ...R('Generic PETG @U1', 35, [['material', 'PETG'], ['generic', ''], ['printer', '']]), source: 'auto', confident: false, remembered_key: '',
     candidates: [R('Generic PETG @U1', 35, [['material', 'PETG']]), R('Generic PETG HF @U1', 29, [['extra_word', 'hf']])]},
    {head: 3, ...R('Generic PLA @U1', 35, [['material', 'PLA'], ['generic', ''], ['printer', '']]), source: 'auto', confident: true, remembered_key: '', candidates: []}]}}); }
__t.handler({type: 'config', mode: 'expert', stored: {}, version: '0.5.0', spooler: {installed: true}, settings: {mode: 'expert', host: '', api_key: '••••', printer_name: 'Bench U1', spoolman_url: 'http://192.168.1.10:7912', rfid_auto_sync: true, purifier: 'auto'},
  automations: [{key: 'rfid_auto_sync', label: 'Apply RFID tags', help: 'When a toolhead reads a new tag.', automagic: true, choices: null}, {key: 'purifier', label: 'Top cover', help: 'auto follows the rule.', automagic: 'auto', choices: ['auto','strong','off']}]});
await settle();
// Toasts (bottom-left): what a command answered, one that leaves and an error that stays.
if (SCN === 'dash') { __t.handler({type: 'notice', text: 'Project filaments updated: T1 PLA, T2 PETG'}); __t.handler({type: 'reply', id: 424242, error: 'Spoolman timed out'}); }
if (SCN === 'settings' || SCN === 'stock' || SCN === 'files') { document.querySelector('[data-tab="' + SCN + '"]').click(); await sleep(300); }
if (SCN === 'settings') { document.querySelector('.oui-settings-link[data-section="connection"]').click(); await sleep(100); }
if (SCN === 'files') {
  // the browser reads both folder trees, then the open folder
  for (const m of __t.sent.filter(x => x.type === 'cmd' && x.cmd === 'folders')) __t.handler({type: 'reply', id: m.id, result: m.args.root === 'gcodes' ? ['gcodes', 'gcodes/archive', 'gcodes/archive/2025', 'gcodes/calibration'] : ['camera']});
  await until(() => __t.sent.some(x => x.type === 'cmd' && x.cmd === 'files'));
  ans('files', {path: 'gcodes', dirs: [{name: 'archive'}, {name: 'calibration'}], files: [{name: 'desk_organiser_plate_1.gcode', size: 4200000, modified: Date.now()/1000 - 3600, time: 7440, weight: 84.4},
    {name: 'benchy.gcode', size: 900000, modified: Date.now()/1000 - 86400, time: 2700, weight: 12.1}, {name: 'cable_clip_x8.gcode', size: 310000, modified: Date.now()/1000 - 200000, time: 1500, weight: 6}], disk: {free: 5.2e9}});
  ans('timelapses', {supported: true, videos: [{path: 'timelapse/benchy_20261116130921.mp4', file: 'benchy_20261116130921.mp4', name: 'benchy', size: 375588, modified: Date.now()/1000 - 90000, cover: null}]});
  await settle(); document.querySelector('[data-file="gcodes/benchy.gcode"]')?.click();
}
if (SCN === 'console') { const i = document.querySelector('#console-cmd'); i.value = 'M105'; i.dispatchEvent(new Event('input')); }
// The dashboard in edit mode: grid dots, frames and handles, one widget's settings open.
if (SCN === 'edit') { document.querySelector('[data-test="dash-edit"]').click(); await sleep(100); document.querySelector('[data-settings="console"]')?.click(); }
if (SCN === 'dialog') { document.querySelector('[data-test="cancel"]').focus(); document.querySelector('[data-test="cancel"]').click(); await until(() => document.querySelector('.oui-dialog')); }
await sleep(400);
`;
const SCENES = [
  ['dash', 'light', 'en', 1280, 1], ['dash', 'dark', 'pt_BR', 1280, 1], ['dash', 'light', 'pt_BR', 720, 1], ['dash', 'dark', 'en', 640, 2], ['dash', 'light', 'en', 380, 1],
  ['notarget', 'light', 'pt_BR', 1280, 1], ['notarget', 'dark', 'en', 720, 1], ['dialog', 'dark', 'pt_BR', 720, 1], ['dialog', 'light', 'en', 640, 2],
  ['settings', 'light', 'en', 1280, 1], ['settings', 'dark', 'pt_BR', 720, 1], ['files', 'light', 'pt_BR', 1280, 1], ['files', 'dark', 'en', 640, 2],
  ['stock', 'light', 'en', 1280, 1], ['stock', 'dark', 'pt_BR', 720, 1], ['console', 'dark', 'en', 1280, 1], ['edit', 'light', 'en', 1280, 1], ['edit', 'dark', 'en', 1280, 1], ['dash', 'light', 'en', 380, 1], ['dash', 'dark', 'en', 380, 1],
  ['idle', 'light', 'en', 1280, 1], ['idle', 'dark', 'en', 1280, 1], ['idle', 'light', 'pt_BR', 380, 1], ['idle', 'dark', 'en', 380, 1], ['setup', 'light', 'pt_BR', 720, 1], ['setup', 'dark', 'en', 1280, 1], ['setup', 'light', 'en', 360, 2],
  ['setup', 'light', 'en', 1280, 1], ['setup', 'dark', 'en', 380, 1], ['setup', 'light', 'en', 380, 1],
  // One scroll owner per view (nested below): the window sizes the owner checks, and a docked tab.
  ...['dash', 'stock', 'files', 'settings', 'setup'].flatMap(scn => [[scn, 'light', 'en', 1280, 1, 720], [scn, 'dark', 'en', 1900, 1, 1000], [scn, 'light', 'en', 420, 1, 800]]),
];
// LANGS=de_DE,zh_CN,...: every scene in those languages instead, wide light and narrow dark (and the reverse).
// SCENES=<json>: these scenes only, [scene, theme, lang, width, scale, height (900 when left out)].
if (process.env.SCENES) SCENES.splice(0, SCENES.length, ...JSON.parse(process.env.SCENES));
if (process.env.LANGS) SCENES.splice(0, SCENES.length, ...process.env.LANGS.split(',').flatMap(lang =>
  ['dash', 'notarget', 'dialog', 'settings', 'stock', 'files', 'console', 'setup'].flatMap(scn =>
    [[scn, 'light', lang, 1280, 1], [scn, 'dark', lang, 400, 1], [scn, 'dark', lang, 1280, 1], [scn, 'light', lang, 400, 1]])));
// ONLY=dash,idle: just those scenes.
if (process.env.ONLY) { const only = process.env.ONLY.split(','); SCENES.splice(0, SCENES.length, ...SCENES.filter(x => only.includes(x[0]))); }
const dir = await mkdtemp(join(tmpdir(), 'u1-shots-'));
const browser = await launch();
const metrics = [];
try {
  for (const [scn, theme, lang, width, scale, height = 900] of SCENES) {
    const boot = scn === 'setup-busy' ? { mode: 'setup', version: '0.5.0', lang, data: { ...SETUP, printer: { ...SETUP.printer, busy: true } } }
      : scn === 'setup' ? { mode: 'setup', version: '0.5.0', lang, data: SETUP } : { mode: 'app', version: '0.5.0', lang };
    const file = join(dir, `${scn}.html`);
    await writeFile(file, preparePage(page, boot));
    const p = await browser.newPage();
    await p.size(width, height, scale);
    await p.init(MOCK_HOST);
    await p.goto(pathToFileURL(file).href + '?theme=' + theme);
    const m = await p.evaluate(`(async () => { ${HELPERS} const SCN = ${JSON.stringify(scn)};
      await until(() => document.querySelector('#app > *'));
      ${scn.startsWith('setup') ? 'await sleep(300);' : (process.env.LAYOUT ? `{ const h0 = __t.handler; __t.handler = m => h0(m && m.type === 'config' ? {...m, settings: {...m.settings, dashboard: ${process.env.LAYOUT}}} : m); }` : '') + STATE}
      const over = [...document.querySelectorAll('body *')].filter(e => { const r = e.getBoundingClientRect(); return r.width && r.right > innerWidth + 1 && getComputedStyle(e).position !== 'fixed'; })
        .slice(0, 5).map(e => e.tagName + '.' + String(e.className).slice(0, 40));
      // Each dashboard widget: its cell's height, what its content needs (header, padding and children), and whether its body
      // clips or scrolls (MEASURE evidence for the default layout).
      const natural = [...document.querySelectorAll('.oui-dash-cell')].map(c => { const p = c.querySelector('.oui-panel'); const b = p && p.querySelector(':scope > .oui-panel-body');
        if (!b) return [c.dataset.widget, 0, 0, false]; const pr = p.getBoundingClientRect(), pad = parseFloat(getComputedStyle(b).paddingBottom);
        const bottom = Math.max(...[...b.children].map(k => k.getBoundingClientRect().bottom), b.getBoundingClientRect().top + pad);
        return [c.dataset.widget, Math.round(c.getBoundingClientRect().width), Math.round(c.getBoundingClientRect().height), Math.round(bottom - pr.top + pad), b.scrollHeight > b.clientHeight + 1 || b.scrollWidth > b.clientWidth + 1]; });
      const b = document.querySelector('.oui-btn'); const cs = b ? getComputedStyle(b) : null;
      // Scroll in a scroll: a box that scrolls inside another scrolling box, or inside a page that scrolls itself
      // (popovers and dialogs, position: fixed, and boxes marked data-scroll-ok are left out).
      const scrolls = e => { const s = getComputedStyle(e); return /auto|scroll/.test(s.overflowY) && e.clientHeight > 0 && e.scrollHeight > e.clientHeight + 1; };
      const fixed = e => { for (let a = e; a; a = a.parentElement) if (getComputedStyle(a).position === 'fixed') return true; return false; };
      const scrollers = [...document.querySelectorAll('body *')].filter(scrolls), pageScrolls = document.documentElement.scrollHeight > innerHeight + 1;
      const tag = e => e.tagName.toLowerCase() + '.' + String(e.className).split(' ')[0];
      const nested = scrollers.filter(e => !e.closest('[data-scroll-ok]') && !fixed(e)).flatMap(e => { const up = scrollers.filter(a => a !== e && a.contains(e));
        return up.length ? [tag(e) + ' in ' + up.map(tag).join(' > ')] : pageScrolls ? [tag(e) + ' in the scrolling page'] : []; });
      return { nested, overflowX: document.documentElement.scrollWidth > innerWidth, scrollWidth: document.documentElement.scrollWidth, innerWidth, overflowing: over,
        dom: document.getElementsByTagName('*').length, lang: document.documentElement.lang, dark: document.documentElement.classList.contains('orca-dark'),
        bodyFont: getComputedStyle(document.body).fontSize, buttonRadius: cs && cs.borderRadius, buttonFont: cs && cs.fontSize,
        natural, violations: __t.violations, errors: __t.errors, rejections: __t.rejections }; })()`);
    const name = `MOCK-u1-${scn}-${theme}-${lang}-${width}${height === 900 ? '' : 'x' + height}${scale > 1 ? '-zoom200' : ''}.png`;
    await writeFile(join(OUT, name), await p.screenshot());
    metrics.push({ name, ...m });
    console.log(name, JSON.stringify({ nested: m.nested, overflowX: m.overflowX, dom: m.dom, lang: m.lang, dark: m.dark }));
    await p.close();
  }
} finally { await browser.close(); await rm(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 }); }
await writeFile(join(OUT, 'metrics-u1control.json'), JSON.stringify(metrics, null, 2));
if (metrics.some(m => m.overflowX || m.nested.length || m.violations.length || m.errors.length || m.rejections.length)) { console.log('PROBLEMS'); process.exit(1); }
console.log('OK');

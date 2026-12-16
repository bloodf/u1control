// Headless Chrome over the DevTools protocol through the shared foundation launcher (testing/chrome.mjs: real input
// events, --use-mock-keychain --password-store=basic, a machine-wide cap). The page's mock host, helpers and CSP stay here.
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
export { launch, workers } from '@orca-plugins/ui-foundation/testing/chrome.mjs';   // one browser per run, at most 4 on the machine

export const CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; media-src blob:; connect-src 'none'; font-src data:";

// The page is a shell whose loader asks for the app's script and styles ({type: "__asset", name, part}): the mock
// answers from the built files in the plugin's parts (plugin.ASSET_PART characters, the whole text's sha256).
const PART = 256 * 1024;
const ASSETS = Object.fromEntries(await Promise.all(['app.js', 'app.css'].map(async name => {
  const text = await readFile(new URL(`../../../src/u1control/ui/${name}`, import.meta.url), 'utf8');
  const parts = [];
  for (let i = 0; i < text.length; i += PART) parts.push(text.slice(i, i + PART));
  return [name, { parts, sha256: createHash('sha256').update(text).digest('hex') }];
})));

/** Installed before the page's own scripts: a scripted OrcaSlicer bridge plus probes for CSP, errors and rejections.
 *  The shell's loader registers its handler first (__t.loader, asset replies only); the app's is __t.handler.
 *  __t.assetHold: asset replies wait until __t.releaseAssets(); __t.assetDrop: "name:part" never answered;
 *  __t.assetTamper: "name:part" answered with its first character changed (same size, right sha256 claimed). */
export const MOCK_HOST = `
window.__assets = ${JSON.stringify(ASSETS).replace(/</g, '\\u003c')};
window.__t = { sent: [], handler: null, loader: null, submits: [], violations: [], rejections: [], errors: [], acks: new Set(), seq: 0,
  assetHold: false, assetDrop: null, assetTamper: null, assetAsked: [], assetQueue: [],
  releaseAssets() { __t.assetHold = false; __t.assetQueue.splice(0).forEach(f => f()); } };
window.orca = {
  postMessage(m) {
    if (m && m.type === '__asset') {
      __t.assetAsked.push(m.name + ':' + m.part);
      if (__t.assetDrop === m.name + ':' + m.part) return;
      const a = __assets[m.name];
      let text = a && a.parts[m.part];
      if (text !== undefined && __t.assetTamper === m.name + ':' + m.part) text = (text[0] === 'x' ? 'y' : 'x') + text.slice(1);
      const r = text === undefined ? { type: 'reply', id: m.id, error: 'no such asset' }
        : { type: 'reply', id: m.id, result: { text, parts: a.parts.length, sha256: a.sha256 } };
      const answer = () => setTimeout(() => __t.loader && __t.loader(r), 0);
      if (__t.assetHold) __t.assetQueue.push(answer); else answer();
      return;
    }
    __t.sent.push(JSON.parse(JSON.stringify(m)));
  },
  onMessage(h) { if (!__t.loader) __t.loader = h; else __t.handler = h; },
  submit(r) { __t.submits.push(JSON.parse(JSON.stringify(r))); },
};
document.addEventListener('securitypolicyviolation', e => __t.violations.push(e.violatedDirective + ' ' + e.blockedURI));
window.addEventListener('unhandledrejection', e => __t.rejections.push(String(e.reason && e.reason.message || e.reason)));
window.addEventListener('error', e => __t.errors.push(String(e.message)));
`;

const STALL_MS = Number(process.env.PAGE_STALL_MS) || 30000;   // PAGE_STALL_MS: a longer wait on a slow or busy machine

/** Scenario helpers, evaluated in the page before each scenario body. */
export const HELPERS = `
const doc = document;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const frame = () => new Promise(r => requestAnimationFrame(() => r()));
async function settle() { await sleep(0); await frame(); await frame(); await sleep(30); }
async function until(test, what, ms = 4000) { const end = performance.now() + ms; while (!test()) { if (performance.now() > end) throw new Error('timed out: ' + (what || test)); await sleep(20); } }
function assert(c, what) { if (!c) throw new Error('assertion failed: ' + what); }
function eq(a, b, what) { const x = JSON.stringify(a), y = JSON.stringify(b); if (x !== y) throw new Error(what + ': ' + x + ' !== ' + y); }
const sent = () => __t.sent;
const last = (type, cmd) => [...__t.sent].reverse().find(m => m.type === type && (cmd === undefined || m.cmd === cmd));
const cmds = name => __t.sent.filter(m => m.type === 'cmd' && m.cmd === name);
async function post(m) { if (!__t.handler) await until(() => __t.handler, 'bridge handler'); __t.handler(JSON.parse(JSON.stringify(m))); await settle(); }
const reply = (msg, result) => post({ type: 'reply', id: msg.id, result });
const fail = (msg, error, extra) => post({ type: 'reply', id: msg.id, error, ...(extra || {}) });
const q = (sel, root = document) => root.querySelector(sel);
const qa = (sel, root = document) => [...root.querySelectorAll(sel)];
const byTest = name => document.querySelector('[data-test="' + name + '"]');
const text = el => (el ? el.textContent.replace(/\\s+/g, ' ').trim() : '');
const btn = (label, root = document) => qa('button', root).find(b => text(b) === label || b.getAttribute('aria-label') === label);
const dialogEl = () => document.querySelector('.oui-dialog');
const dialogOpen = () => !!dialogEl();
// Settings show one section at a time (OuiSettings tabs): acting on a field in another section opens its tab first, as a user would.
async function reveal(el) { const sec = el && el.closest && el.closest('.oui-settings-body [hidden]'); if (!sec) return;
  const tab = document.querySelector('.oui-settings-link[data-section="' + CSS.escape(sec.id) + '"]'); if (tab) { tab.click(); await settle(); } }
async function click(el) { assert(el, 'element to click'); await reveal(el); el.click(); await settle(); }
let __n = 0;
// Trusted input is real work in Chrome (typing a word is two round trips a character), not a UI condition: it gets
// PAGE_STALL_MS (default 30 s), the wait for a slow or busy machine, instead of until()'s 4 s.
async function cdp(req) { const id = 'r' + (++__n); __cdp(JSON.stringify({ ...req, id })); await until(() => __t.acks.has(id), 'cdp ' + req.op, ${STALL_MS}); await settle(); }
async function type(el, value) { assert(el, 'element to type into'); await reveal(el); el.focus(); if (el.select) el.select(); await cdp({ op: 'key', key: 'Backspace' }); if (value !== '') await cdp({ op: 'type', text: value }); }
const press = (key, shift) => cdp({ op: 'key', key, shift: !!shift });
// A drag with the real mouse: press on an element, move to others with the button held, release (each at the element's centre).
const centre = el => { const r = el.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; };
async function mdown(el) { assert(el, 'element to press'); el.scrollIntoView({ block: 'nearest' }); await settle(); const [x, y] = centre(el); await cdp({ op: 'mouse', type: 'mousePressed', x, y }); }
async function mmove(el) { assert(el, 'element to move to'); const [x, y] = centre(el); await cdp({ op: 'mouse', type: 'mouseMoved', x, y }); }
async function mup(el) { assert(el, 'element to release on'); const [x, y] = centre(el); await cdp({ op: 'mouse', type: 'mouseReleased', x, y }); }
async function mouse(el) { assert(el, 'element for a real click'); await reveal(el); el.scrollIntoView({ block: 'center' }); await settle(); const r = el.getBoundingClientRect(); await cdp({ op: 'clickAt', x: r.left + r.width / 2, y: r.top + r.height / 2 }); }
async function answer(which) { await until(dialogOpen, 'dialog'); const el = dialogEl(); await click(q('[data-dlg="' + which + '"]', el)); await until(() => dialogEl() !== el, 'dialog closed'); }
const yes = () => answer('yes');
const no = () => answer('no');
const dialogText = () => text(dialogEl());
`;

/** Fill the boot JSON the way the plugin does (json_for_html) and add the CSP meta. */
export function preparePage(html, boot) {
  const json = JSON.stringify(boot).replace(/</g, '\\u003c').replace(/>/g, '\\u003e').replace(/&/g, '\\u0026');
  if (!html.includes('__BOOT__')) throw new Error('page has no __BOOT__ slot');
  return html.replace('__BOOT__', () => json).replace('<head>', `<head><meta http-equiv="Content-Security-Policy" content="${CSP}">`);
}

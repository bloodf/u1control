// Split the single-file build into the page shell, app.js and app.css at the plugin's asset path and record their hashes, so tests can tell the committed
// page from a stale or hand-edited one. Usage: node scripts/emit.mjs (after vite build).
import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { gzipSync } from 'node:zlib';

const html = await readFile(new URL('../dist/index.html', import.meta.url), 'utf8');
if (html.split('__BOOT__').length !== 2) throw new Error('built page must contain __BOOT__ exactly once');
// OrcaSlicer shows a plugin page with SetPage (WebView2 caps it at about 2 MB): the page ships as a small shell plus the
// app's own script and styles, byte for byte what vite inlined, which the shell's loader (scripts/loader.js) asks the
// plugin for. The script's end is its first "</script>" (the HTML parser ends it there); the bundle's text holds
// "<style" and "</style>" strings, so the stylesheet is looked for after it.
const jsMatch = /<script type="module"(?:\s+crossorigin)?>/.exec(html);
const OPEN_CSS = '<style rel="stylesheet" crossorigin>';
const js0 = jsMatch?.index ?? -1, js1 = js0 < 0 ? -1 : html.indexOf('</script>', js0);
const css0 = js1 < 0 ? -1 : html.indexOf(OPEN_CSS, js1), css1 = css0 < 0 ? -1 : html.indexOf('</style>', css0);
if (js0 < 0 || js1 < 0 || css0 < 0 || css1 < 0 || /<script type="module"(?:\s+crossorigin)?>/.test(html.slice(js1)) || html.indexOf(OPEN_CSS, css1) >= 0)
  throw new Error('built page must have one inline module script followed by one stylesheet');
const assets = { 'app.js': html.slice(js0 + jsMatch[0].length, js1), 'app.css': html.slice(css0 + OPEN_CSS.length, css1) };
const digest = text => createHash('sha256').update(text).digest('hex');
const expected = Object.fromEntries(Object.entries(assets).map(([name, text]) => [name, [digest(text), Buffer.byteLength(text)]]));
const loader = (await readFile(new URL('./loader.js', import.meta.url), 'utf8')).replace(/^\s*\/\/.*\n/gm, '').replace('__ASSETS__', () => JSON.stringify(expected));
const body = '<div id="u1-load" aria-live="polite" style="font:14px/1.5 system-ui,sans-serif;padding:24px;max-width:640px"></div>\n<div id="app"></div>\n';
const shell = (html.slice(0, js0) + `<script>${loader}</script>` + html.slice(js1 + '</script>'.length, css0) + html.slice(css1 + '</style>'.length))
  .replace('<div id="app"></div>\n', () => body);
if (!shell.includes('id="u1-load"') || shell.split('__BOOT__').length !== 2) throw new Error('shell not made');
const files = { 'app.html': shell, ...assets };
for (const [name, text] of Object.entries(files)) {
  if (/<script[^>]+src=|<link[^>]+href="http|@import\s*(?:url\(|['"])|url\(http/i.test(text)) throw new Error(`${name} references an external resource`);
  if (/\bnew Function\b|\beval\(/.test(text)) throw new Error(`${name} uses eval / new Function`);
}
const info = {};
for (const [name, text] of Object.entries(files)) {
  await writeFile(new URL(`../../src/u1control/ui/${name}`, import.meta.url), text);
  info[name] = { file: `src/u1control/ui/${name}`, sha256: digest(text), bytes: Buffer.byteLength(text), gzip: gzipSync(text, { level: 9 }).length };
}
await writeFile(new URL('../build.json', import.meta.url), JSON.stringify(info, null, 2) + '\n');
console.log(JSON.stringify(info));
// The shared filament matcher (Python) ships in the foundation package; the plugin keeps a committed copy among its
// modules, with LF line ends (a git checkout on Windows may give CRLF).
// projectsync (the project filament sync) imports filmatch and ships beside it.
// filmatch, mesh and wizard: the foundation's slim copies (no docstrings or comments; filmatch without the Open
// Filament Database client, which U1 Control does not use: U1-078).
const SLIM = new Set(['filmatch', 'mesh', 'wizard']);
for (const name of ['filmatch', 'projectsync', 'pagehost', 'mesh', 'wizard']) {
  const from = SLIM.has(name) ? `slim/${name}` : name;
  const text = await readFile(new URL(`../node_modules/@orca-plugins/ui-foundation/python/${from}.py`, import.meta.url), 'utf8');
  await writeFile(new URL(`../../src/u1control/${name}.py`, import.meta.url), text.replace(/\r\n/g, '\n'));
}
// The toolhead art the start wizard's window shows (never the tab's page).
for (const name of ['toolhead-dark-256.webp', 'toolhead-light-256.webp', 'toolhead-filament-mask-256.webp']) {
  await writeFile(new URL(`../../src/u1control/ui/${name}`, import.meta.url),
                  await readFile(new URL(`../node_modules/@orca-plugins/ui-foundation/assets/toolhead/${name}`, import.meta.url)));
}
// plugin.py names the foundation version mesh.py and wizard.py come from (published in the mesh entry): the installed one.
const { version: foundation } = JSON.parse(await readFile(new URL('../node_modules/@orca-plugins/ui-foundation/package.json', import.meta.url), 'utf8'));
const pluginPy = new URL('../../src/u1control/plugin.py', import.meta.url);
const pluginText = await readFile(pluginPy, 'utf8');
const pinned = pluginText.replace(/^FOUNDATION = "[^"]*"/m, `FOUNDATION = "${foundation}"`);
if (!/^FOUNDATION = "/m.test(pluginText)) throw new Error('plugin.py has no FOUNDATION line');
if (pinned !== pluginText) await writeFile(pluginPy, pinned);

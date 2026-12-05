// Copy the single-file build to the plugin's asset path and record its hash, so tests can tell the committed
// page from a stale or hand-edited one. Usage: node scripts/emit.mjs (after vite build).
import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { gzipSync } from 'node:zlib';

const html = await readFile(new URL('../dist/index.html', import.meta.url), 'utf8');
if (html.split('__BOOT__').length !== 2) throw new Error('built page must contain __BOOT__ exactly once');
// "@import" alone also matches PrimeVue 5's CSS sanitizer regex; only a real @import url(...)/"..." counts.
if (/<script[^>]+src=|<link[^>]+href="http|@import\s*(?:url\(|['"])|url\(http/i.test(html)) throw new Error('built page references an external resource');
if (/\bnew Function\b|\beval\(/.test(html)) throw new Error('built page uses eval / new Function');
const out = new URL('../../src/u1control/ui/app.html', import.meta.url);
await writeFile(out, html);
const sha256 = createHash('sha256').update(html).digest('hex');
const info = { file: 'src/u1control/ui/app.html', sha256, bytes: Buffer.byteLength(html), gzip: gzipSync(html, { level: 9 }).length };
await writeFile(new URL('../build.json', import.meta.url), JSON.stringify(info, null, 2) + '\n');
console.log(JSON.stringify(info));
// The shared filament matcher (Python) ships in the foundation package; the plugin keeps a committed copy among its
// modules, with LF line ends (a git checkout on Windows may give CRLF).
// projectsync (the project filament sync) imports filmatch and ships beside it.
// mesh and wizard (the plugin mesh and the start wizard): the foundation's slim copies (no docstrings or comments).
const SLIM = new Set(['mesh', 'wizard']);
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

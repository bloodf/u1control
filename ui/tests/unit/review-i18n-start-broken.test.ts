// How the page language starts (a broken boot block, a refused local cache, a browser without a language list): one start per process, as i18n.ts reads its preference once on load.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

registerHooks({   // the sources import without extensions (Vite resolves them)
  resolve(spec, ctx, next) {
    try { return next(spec, ctx); } catch (e) {
      try { return next(spec + '.ts', ctx); } catch { throw e; }
    }
  },
});
const g = globalThis as Record<string, unknown>;
g.document = { getElementById: (id: string) => (id === 'u1-boot' ? { textContent: '{not json' } : null), createElement: () => ({ setAttribute() {} }) };
Object.defineProperty(g, 'localStorage', { configurable: true, value: { getItem: (k: string) => { throw new Error('denied: ' + k); }, setItem() {}, removeItem() {} } });
Object.defineProperty(g, 'navigator', { configurable: true, value: { language: 'pl-PL' } });
const { boot } = await import('../../src/core/boot.ts');
const i18n = await import('../../src/core/i18n.ts');

test('a broken boot block keeps the defaults', () => {
  assert.deepEqual(boot, { mode: 'app', version: 'dev', lang: null });
});

test('a refused local cache starts on auto', () => {
  assert.equal(i18n.langPref.value, 'auto');
});

test('without navigator.languages the browser\'s one language decides', () => {
  assert.equal(i18n.locale.value, 'pl');
});

test('a key no dictionary has reads as the key itself', () => {
  assert.equal(i18n.t('no.such.key' as never), 'no.such.key');
});

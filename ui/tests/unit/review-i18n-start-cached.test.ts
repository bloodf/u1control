// How the page language starts (a boot block with no text, one language in the local cache): one start per process, as i18n.ts reads its preference once on load.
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
g.document = { getElementById: (id: string) => (id === 'u1-boot' ? { textContent: null } : null), createElement: () => ({ setAttribute() {} }) };
Object.defineProperty(g, 'localStorage', { configurable: true, value: { getItem: (k: string) => { return k === 'u1control.lang' ? 'cs' : null; }, setItem() {}, removeItem() {} } });

const { boot } = await import('../../src/core/boot.ts');
const i18n = await import('../../src/core/i18n.ts');

test('the local cache\'s language is used when the plugin has no saved choice', () => {
  assert.deepEqual(boot, { mode: 'app', version: 'dev', lang: null });
  assert.equal(i18n.langPref.value, 'cs');
  assert.equal(i18n.locale.value, 'cs');
  assert.equal(i18n.clockPref.value, 'auto');
});

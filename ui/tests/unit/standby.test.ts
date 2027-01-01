import { test } from 'node:test';
import { strict as assert } from 'node:assert';
import { standbyEligible, standbyResult } from '../../src/core/standby.ts';
import type { Status } from '../../src/app/types.ts';

const status = (): Status => ({ state: 'ready', busy: false, extruders: [], bed: { temp: 20, target: 0 }, heads: [],
  standby: { allowed: true, head: 0, token: 'opaque', cool: false, reason: '' } });
test('standby eligibility fails closed for unsafe and malformed status', () => {
  assert.equal(standbyEligible(status(), false), true);
  assert.equal(standbyEligible(status(), true), false);
  for (const change of [{ state: 'paused' }, { busy: true }, { power_loss: true }, { standby: null },
    { standby: { ...status().standby!, head: 4 } }, { standby: { ...status().standby!, token: '' } },
    { standby: { ...status().standby!, allowed: false } }]) {
    assert.equal(standbyEligible({ ...status(), ...change }, false), false);
  }
});
test('standby requires a complete well-formed success and preserves partial failures', () => {
  assert.deepEqual(standbyResult({ ok: true, failed: [] }), { success: true, failed: [], corner: null });
  assert.deepEqual(standbyResult({ ok: false, failed: ['heaters', 'light'] }), { success: false, failed: ['heaters', 'light'], corner: null });
  assert.deepEqual(standbyResult({ ok: true, failed: ['park'] }), { success: false, failed: ['park'], corner: null });
  for (const bad of [null, {}, { ok: true, failed: ['unexpected'] }]) assert.equal(standbyResult(bad).success, false);
});
test('standby reports the optional corner move only with a known outcome (#311)', () => {
  assert.deepEqual(standbyResult({ ok: true, failed: [], corner: 'moved' }), { success: true, failed: [], corner: 'moved' });
  assert.deepEqual(standbyResult({ ok: true, failed: [], corner: 'skipped' }), { success: true, failed: [], corner: 'skipped' });
  assert.deepEqual(standbyResult({ ok: false, failed: ['corner'] }), { success: false, failed: ['corner'], corner: null });
  for (const corner of ['MOVED', true, 1, null]) assert.equal(standbyResult({ ok: true, failed: [], corner }).corner, null);
});
test('standby names a failed homing step (#304)', () => {
  assert.deepEqual(standbyResult({ ok: false, failed: ['home'] }), { success: false, failed: ['home'], corner: null });
  assert.deepEqual(standbyResult({ ok: true, failed: [], corner: 'moved' }), { success: true, failed: [], corner: 'moved' });
});

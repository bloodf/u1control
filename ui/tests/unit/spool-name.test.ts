// How a spool is named to the user in confirmations and toasts: never by its Spoolman number when it is listed.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spoolName } from '../../src/core/spool-name.ts';

test('a listed spool is named by vendor and name, or material', () => {
  const list = [{ id: 7, vendor: 'Elegoo', name: 'PLA Matte', material: 'PLA' }, { id: 9, vendor: 'Generic', name: '', material: 'PETG' }];
  assert.equal(spoolName(list, 7), 'Elegoo PLA Matte');
  assert.equal(spoolName(list, 9), 'Generic PETG');
  assert.equal(spoolName(list, 12), '');   // not in the list: never its Spoolman number
  assert.equal(spoolName(list, 12, 'a spool'), 'a spool');
});

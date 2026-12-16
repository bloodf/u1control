// The print setup's scheduled start (node --test runs this TypeScript directly).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { MAX_SCHEDULE_S, defaultStartAt, localStamp, scheduleDelay } from '../../src/core/schedule.ts';

const now = new Date(2026, 5, 1, 10, 20, 0).getTime();

test('now waits nothing, whatever else was typed', () => {
  assert.equal(scheduleDelay('now', '', 'x', -1, now), 0);
});

test('at a date and time: 1 minute to 72 hours ahead', () => {
  assert.equal(scheduleDelay('at', localStamp(now + 60_000), 0, 0, now), 60);
  assert.equal(scheduleDelay('at', localStamp(now + MAX_SCHEDULE_S * 1000), 0, 0, now), MAX_SCHEDULE_S);
  for (const at of ['', 'soon', localStamp(now), localStamp(now - 60_000), localStamp(now + MAX_SCHEDULE_S * 1000 + 60_000)])
    assert.equal(scheduleDelay('at', at, 0, 0, now), null, at);
});

test('after a delay: whole hours and minutes, 1 minute to 72 hours', () => {
  assert.equal(scheduleDelay('delay', '', 0, 1, now), 60);
  assert.equal(scheduleDelay('delay', '', '2', '', now), 7200);
  assert.equal(scheduleDelay('delay', '', 72, 0, now), MAX_SCHEDULE_S);
  for (const [h, m] of [[0, 0], [72, 1], [73, 0], [1, 60], [-1, 30], [1.5, 0]])
    assert.equal(scheduleDelay('delay', '', h, m, now), null, `${h}:${m}`);
});

test('the date offered first is a full hour, one to two hours ahead', () => {
  assert.equal(defaultStartAt(now), '2026-06-01T12:00');
  assert.equal(defaultStartAt(new Date(2026, 5, 1, 23, 0, 0).getTime()), '2026-06-02T00:00');
  assert.equal(defaultStartAt(new Date(2026, 5, 1, 23, 59, 0).getTime()), '2026-06-02T01:00');
});

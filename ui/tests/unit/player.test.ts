// The camera's player (src/core/player.ts) on a scripted MediaSource: what is appended, skipped and given up.
import { afterEach, beforeEach, mock, test } from 'node:test';
import assert from 'node:assert/strict';
import { LIVE_EDGE_S, LIVE_LAG_S, MAX_QUEUE, Player, playable } from '../../src/core/player.ts';

type Any = any;
const G = globalThis as Any;
const b64 = (s: string) => Buffer.from(s).toString('base64');

class FakeBuffer extends EventTarget {
  updating = false; mode = ''; range: [number, number] | null = null;
  appended: string[] = []; removed: number[][] = []; refuse: string[] = [];
  get buffered() { const r = this.range; return { length: r ? 1 : 0, start: () => r![0], end: () => r![1] }; }
  appendBuffer(b: Uint8Array) {
    const name = this.refuse.shift();
    if (name) throw Object.assign(new Error(name), { name });
    this.appended.push(Buffer.from(b).toString()); this.updating = true;
  }
  remove(a: number, b: number) { this.removed.push([a, b]); this.updating = true; }
  /** What the browser does once it has taken the last append. */
  done() { this.updating = false; this.dispatchEvent(new Event('updateend')); }
  drain() { while (this.updating) this.done(); }
}
class FakeSource extends EventTarget {
  static made: FakeSource[] = [];
  static supported = true;
  static isTypeSupported(t: string) { return FakeSource.supported && t.includes('avc1'); }
  readyState = 'closed'; sb = new FakeBuffer(); codec = ''; bad = false;
  constructor() { super(); FakeSource.made.push(this); }
  addSourceBuffer(codec: string) { if (this.bad) throw new Error('NotSupportedError'); this.codec = codec; return this.sb; }
  open() { this.readyState = 'open'; this.dispatchEvent(new Event('sourceopen')); }
}
class FakeVideo extends EventTarget {
  currentTime = 0; paused = false; plays = 0; src = ''; srcObject: unknown = null;
  play() { this.plays++; this.paused = false; return Promise.resolve(); }
  load() {}
  removeAttribute() { this.src = ''; }
}

let video: FakeVideo, said: string[], player: Player;
const source = () => FakeSource.made.at(-1)!;
function started(): FakeBuffer {
  player.init('avc1.640028', b64('INIT'));
  source().open();
  source().sb.drain();
  return source().sb;
}

beforeEach(() => {
  mock.timers.enable({ apis: ['setTimeout'] });
  FakeSource.made = []; FakeSource.supported = true;
  G.MediaSource = FakeSource; delete G.ManagedMediaSource;
  mock.method(URL, 'createObjectURL', () => 'blob:x');
  mock.method(URL, 'revokeObjectURL', () => {});
  video = new FakeVideo(); said = [];
  player = new Player(video as Any, { playing: () => said.push('playing'), failed: () => said.push('failed'), reset: () => said.push('reset') });
});
afterEach(() => { mock.timers.reset(); mock.restoreAll(); delete G.MediaSource; delete G.ManagedMediaSource; });

test('playable: what the browser says of H.264 High, and false without Media Source Extensions', () => {
  assert.equal(playable(), true);
  FakeSource.supported = false;
  assert.equal(playable(), false);
  delete G.MediaSource;
  assert.equal(playable(), false);
  G.ManagedMediaSource = { isTypeSupported() { throw new Error('x'); } };
  assert.equal(playable(), false);
});

test('the init segment goes first, then payloads one at a time from the first keyframe', () => {
  player.init('avc1.640028', b64('INIT'));
  assert.equal(video.src, 'blob:x');
  player.append(b64('p0'), false);   // nothing to decode it from
  player.append(b64('K1'), true);
  player.append(b64('p1'), false);
  source().open();
  const sb = source().sb;
  assert.equal(source().codec, 'video/mp4; codecs="avc1.640028"');
  assert.deepEqual(sb.appended, ['INIT']);
  sb.done();
  assert.deepEqual(sb.appended, ['INIT', 'K1']);
  sb.drain();
  assert.deepEqual(sb.appended, ['INIT', 'K1', 'p1']);
  video.dispatchEvent(new Event('playing'));
  assert.deepEqual(said, ['playing']);
});

test('WebKit plays a ManagedMediaSource through srcObject', () => {
  G.ManagedMediaSource = FakeSource;
  player.init('avc1.640028', b64('INIT'));
  assert.equal(video.srcObject, source());
  assert.equal(video.src, '');
});

test('payloads before any init segment ask for it once', () => {
  player.append(b64('K'), true); player.append(b64('p'), false);
  assert.deepEqual(said, ['reset']);
});

test('more than a second behind: back to just before the newest picture; less is left alone', () => {
  const sb = started();
  video.currentTime = 5; sb.range = [0, 5 + LIVE_LAG_S - 0.05];
  player.append(b64('K'), true);
  assert.equal(video.currentTime, 5);
  sb.drain();
  sb.range = [0, 8];
  player.append(b64('p'), false);
  assert.equal(video.currentTime, 8 - LIVE_EDGE_S);
});

test('a paused video is played on, and old pictures are removed', () => {
  const sb = started();
  sb.range = [0, 30]; video.currentTime = 29.9; video.paused = true;
  player.append(b64('K'), true);
  assert.equal(video.plays, 1);
  assert.deepEqual(sb.removed, [[0, 19.9]]);
  sb.range = [19.9, 30];
  sb.drain();
  assert.equal(sb.appended.at(-1), 'K');
});

test('a queue that is full is dropped up to the next keyframe', () => {
  const sb = started();
  player.append(b64('K0'), true);   // being appended: the rest waits
  for (let i = 0; i < MAX_QUEUE; i++) player.append(b64('w' + i), false);
  player.append(b64('lost'), false);
  player.append(b64('lost too'), false);
  player.append(b64('K1'), true);
  sb.drain();
  assert.deepEqual(sb.appended, ['INIT', 'K0', 'K1']);
});

test('a full buffer makes room and tries the same payload again; without room it goes on at a keyframe', () => {
  const sb = started();
  sb.range = [0, 5]; video.currentTime = 4.9; sb.refuse = ['QuotaExceededError'];
  player.append(b64('K0'), true);
  assert.equal(sb.removed.length, 1);
  sb.drain();
  assert.deepEqual(sb.appended, ['INIT', 'K0']);
  sb.range = [4, 5]; sb.refuse = ['QuotaExceededError'];
  player.append(b64('p0'), false);
  player.append(b64('p1'), false);
  player.append(b64('K1'), true);
  sb.drain();
  assert.deepEqual(sb.appended, ['INIT', 'K0', 'K1']);
  assert.deepEqual(said, []);
});

for (const [what, broke] of [
  ['the codec is refused', () => { player.init('x', b64('I')); source().bad = true; source().open(); }],
  ['the source never opens', () => { player.init('x', b64('I')); mock.timers.tick(5000); }],
  ['an append fails', () => { const sb = started(); sb.refuse = ['InvalidStateError']; player.append(b64('K'), true); }],
  ['the decoder fails', () => { started(); video.dispatchEvent(new Event('error')); }],
  ['the browser closes the source', () => { started(); source().dispatchEvent(new Event('sourceclose')); }],
  ['there is no MediaSource', () => { delete G.MediaSource; player.init('x', b64('I')); }],
] as [string, () => void][]) test(`failed, once, when ${what}`, () => {
  broke();
  video.dispatchEvent(new Event('error'));
  assert.deepEqual(said, ['failed']);
});

test('close(): nothing more is said or appended, and a new stream starts afresh', () => {
  const sb = started(), old = source();
  player.close();
  old.dispatchEvent(new Event('sourceclose'));
  video.dispatchEvent(new Event('playing'));
  sb.done();
  assert.deepEqual(said, []);
  assert.notEqual(started(), sb);
  assert.deepEqual(source().sb.appended, ['INIT']);
});

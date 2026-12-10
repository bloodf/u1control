// Host transport: OrcaSlicer's window.orca (postMessage / onMessage / submit). Same message contract as the
// previous page: {type:"cmd", id, cmd, args, gen} → {type:"reply", id, result|error}.
type Handler = (m: any) => void;
interface Waiter { resolve: (v: any) => void; reject: (e: unknown) => void; timer?: ReturnType<typeof setTimeout> }

const listeners = new Set<Handler>();
const waiters = new Map<number, Waiter>();
let seq = 0;
let attached = false;

/** kind/seen: the plugin's word on an outage (cloudlink.describe): 'cloud' = a Snapmaker Cloud U1 that is off or out
 *  of reach (a state, shown calmly), 'account' = its sign-in needs the user; seen = when it was last heard (s). */
export class ReplyError extends Error {
  constructor(message: string, readonly noTarget = false, readonly kind = '', readonly seen: number | null = null) { super(message); }
}
/** request() with a timeout got no reply in time; a reply after it is dropped. */
export class NoAnswer extends Error {}

function host(): OrcaHostBridge {
  if (!window.orca) throw new Error('OrcaSlicer bridge missing');
  return window.orca;
}

export function attach(): void {
  if (attached) return;
  attached = true;
  host().onMessage(m => {
    if (!m || typeof m !== 'object') return;
    if (m.type === 'reply' && typeof m.id === 'number' && waiters.has(m.id)) {
      const w = waiters.get(m.id)!;
      waiters.delete(m.id);
      clearTimeout(w.timer);
      if ('error' in m) w.reject(new ReplyError(String(m.error), m.no_target === true, String(m.kind ?? ''), typeof m.seen === 'number' ? m.seen : null)); else w.resolve(m.result);
      return;
    }
    listeners.forEach(h => { try { h(m); } catch (e) { reportError(e); } });
  });
}

export function onMessage(h: Handler): () => void { listeners.add(h); return () => listeners.delete(h); }
export function post(message: Record<string, unknown>): void { host().postMessage(message); }

/** A message that the plugin answers with a reply carrying the same id. timeoutMs > 0: rejects with NoAnswer when
 *  no reply came by then (a lost reply never keeps a page busy); without it, waits as long as it takes. */
export function request(message: Record<string, unknown>, timeoutMs = 0): Promise<any> {
  const id = ++seq;
  return new Promise((resolve, reject) => {
    const timer = timeoutMs > 0 ? setTimeout(() => { waiters.delete(id); reject(new NoAnswer()); }, timeoutMs) : undefined;
    waiters.set(id, { resolve, reject, timer });
    post({ ...message, id });
  });
}

export function command(cmd: string, args: Record<string, unknown> = {}, gen?: number): Promise<any> {
  return request({ type: 'cmd', cmd, args, gen });
}

export function submit(result: unknown): void { host().submit?.(result); }

let errorSink: (e: unknown) => void = () => {};
export function setErrorSink(fn: (e: unknown) => void): void { errorSink = fn; }
export function reportError(e: unknown): void { errorSink(e); }

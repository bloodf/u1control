// The print setup's scheduled start: what the window asks for, as seconds from now. The plugin checks it again.
export type StartMode = 'now' | 'at' | 'delay';
export const MIN_SCHEDULE_S = 60;
export const MAX_SCHEDULE_S = 72 * 3600;

/** A datetime-local value in this computer's time: "YYYY-MM-DDTHH:mm". */
export function localStamp(ms: number): string {
  const d = new Date(ms), two = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}T${two(d.getHours())}:${two(d.getMinutes())}`;
}

/** The first full hour at least an hour away. */
export const defaultStartAt = (now: number): string => {
  const d = new Date(now + 3600_000);
  if (d.getMinutes() || d.getSeconds() || d.getMilliseconds()) d.setHours(d.getHours() + 1, 0, 0, 0);
  return localStamp(d.getTime());
};

/** Seconds to wait (0: now), or null when what was typed isn't a start between 1 minute and 72 hours away. */
export function scheduleDelay(mode: StartMode, at: string, hours: number | string, minutes: number | string, now: number): number | null {
  if (mode === 'now') return 0;
  let seconds: number;
  if (mode === 'at') seconds = Math.round((new Date(at).getTime() - now) / 1000);
  else {
    const h = hours === '' ? 0 : Number(hours), m = minutes === '' ? 0 : Number(minutes);
    if (!Number.isInteger(h) || !Number.isInteger(m) || h < 0 || h > 72 || m < 0 || m > 59) return null;
    seconds = h * 3600 + m * 60;
  }
  return seconds >= MIN_SCHEDULE_S && seconds <= MAX_SCHEDULE_S ? seconds : null;
}

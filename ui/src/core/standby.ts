import type { Status } from '../app/types';
export type StandbyStep = 'park' | 'heaters' | 'light' | 'home' | 'corner' | 'motors' | 'state';
const steps: StandbyStep[] = ['park', 'heaters', 'light', 'home', 'corner', 'motors', 'state'];
export function standbyEligible(status: Status | null | undefined, blocked: boolean): boolean {
  const v = status?.standby;
  return !blocked && !!status && !status.busy && !status.halted && !status.power_loss &&
    ['standby', 'ready', 'complete', 'cancelled'].includes(status.state) && !!v && v.allowed === true &&
    typeof v.token === 'string' && v.token.length > 0 &&
    (v.head === null || (Number.isInteger(v.head) && v.head >= 0 && v.head < 4)) &&
    (v.cool === null || typeof v.cool === 'boolean') && v.reason === '';
}
export type StandbyCorner = 'moved' | 'skipped' | null;
export function standbyResult(value: unknown): { success: boolean; failed: StandbyStep[]; corner: StandbyCorner } {
  if (!value || typeof value !== 'object') return { success: false, failed: ['state'], corner: null };
  const v = value as { ok?: unknown; failed?: unknown; corner?: unknown };
  if (!Array.isArray(v.failed) || v.failed.some(x => !steps.includes(x))) return { success: false, failed: ['state'], corner: null };
  const corner = v.corner === 'moved' || v.corner === 'skipped' ? v.corner : null;
  return { success: v.ok === true && v.failed.length === 0, failed: v.failed.length ? v.failed : v.ok === true ? [] : ['state'], corner };
}

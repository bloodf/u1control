import type { Status } from '../app/types';
export type StandbyStep = 'park' | 'heaters' | 'light' | 'motors' | 'state';
const steps: StandbyStep[] = ['park', 'heaters', 'light', 'motors', 'state'];
export function standbyEligible(status: Status | null | undefined, blocked: boolean): boolean {
  const v = status?.standby;
  return !blocked && !!status && !status.busy && !status.halted && !status.power_loss &&
    ['standby', 'ready', 'complete', 'cancelled'].includes(status.state) && !!v && v.allowed === true &&
    typeof v.token === 'string' && v.token.length > 0 &&
    (v.head === null || (Number.isInteger(v.head) && v.head >= 0 && v.head < 4)) &&
    (v.cool === null || typeof v.cool === 'boolean') && v.reason === '';
}
export function standbyResult(value: unknown): { success: boolean; failed: StandbyStep[] } {
  if (!value || typeof value !== 'object') return { success: false, failed: ['state'] };
  const v = value as { ok?: unknown; failed?: unknown };
  if (!Array.isArray(v.failed) || v.failed.some(x => !steps.includes(x))) return { success: false, failed: ['state'] };
  return { success: v.ok === true && v.failed.length === 0, failed: v.failed.length ? v.failed : v.ok === true ? [] : ['state'] };
}

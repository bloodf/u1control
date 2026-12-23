// bloodf Extended Firmware (Wave 7): which of its parts this printer has. Every Wave 7 card and control asks has7(),
// so a printer that lists none (the stock firmware, paxx12's, Snapmaker Cloud) shows none of them and asks nothing.
import { computed } from 'vue';
import { s, remoteWhy } from './store';

export const feats7 = computed<string[]>(() => (remoteWhy.value ? [] : s.status?.capabilities?.features ?? s.info?.capabilities?.features ?? []));
export const has7 = (feature: string): boolean => feats7.value.includes(feature);
export const w7 = computed(() => s.status?.wave7 ?? null);

/** save_pa's confirmed arguments for head i (its linked spool, its pressure advance now, its nozzle), or null. */
export function paArgs(i: number) {
  const id = s.bindings[String(i)], spool = id != null ? s.spools.find(x => x.id === id) : undefined;
  const pa = s.status?.extruders[i]?.pa;
  if (!spool || !Number.isSafeInteger(spool.id) || spool.id <= 0 || pa == null || !Number.isFinite(pa) || pa < 0 || pa >= 2) return null;
  return { head: i, expected_spool_id: spool.id, expected_pa: pa, expected_nozzle: s.status?.heads[i]?.nozzle ?? '' };
}


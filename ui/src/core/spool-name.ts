/** A spool as the page names it to the user: vendor and name (or material); `fallback` (never its Spoolman number) when
 * the spool isn't in the list. */
export function spoolName(spools: readonly { id: number; vendor?: string; name?: string; material?: string }[], id: number, fallback = ''): string {
  const sp = spools.find(x => x.id === id);
  return (sp ? [sp.vendor, sp.name || sp.material].filter(Boolean).join(' ') : '') || fallback;
}

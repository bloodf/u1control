import * as bridge from '../core/bridge';
import { t } from '../core/i18n';
import { tracker } from './store';

/** An address in the system browser. OrcaSlicer loads any link (new window or not) in the plugin's own tab, which
 *  navigates U1 Control away, so the plugin opens it (only its own GitHub and Orca Cloud addresses). When it can't,
 *  the address is said, to copy. */
export async function openUrl(url: string): Promise<void> {
  try {
    const r = await bridge.request({ type: 'open_url', url }) as { opened?: boolean } | undefined;
    if (r?.opened) return;
  } catch { /* said below */ }
  tracker.notify('error', t('link.unopened', { url }));
}

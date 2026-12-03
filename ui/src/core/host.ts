// Imported first by main.ts, before anything asks for window.orca. In OrcaSlicer's Device tab (printer agents off, the
// U1 printer preset on the print bridge) the plugin's bridge serves the page without window.orca: the foundation's
// browser host stands in for it (messages over the bridge, python/pagehost.py).
import { ref } from 'vue';
import { browserHostState, inBrowserHost, installBrowserHost, onBrowserHostState } from '@orca-plugins/ui-foundation/src/browserHost';
import { t } from './i18n';

installBrowserHost({ offlineText: () => t('devicetab.offline') });

/** The page runs in OrcaSlicer's Device tab: what needs OrcaSlicer itself is off and says where it works. */
export const deviceTab = inBrowserHost();
/** The bridge channel's state there: refused (no key: outside OrcaSlicer, or its first load) or offline. */
export const hostState = ref(browserHostState());
onBrowserHostState(next => { hostState.value = next; });

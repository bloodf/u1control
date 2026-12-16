import './core/host';
import { createApp, watch } from 'vue';
import { installOrcaUI } from '@orca-plugins/ui-foundation/src';
import { setOuiLocale } from '@orca-plugins/ui-foundation/src/components';
import { boot } from './core/boot';
import { locale, setHostLanguage } from './core/i18n';
import { followHostTheme } from './core/theme';
import './styles.css';
import App from './App.vue';
import SetupApp from './setup/SetupApp.vue';

document.body.classList.add('orca-ui');
setHostLanguage(boot.lang);
followHostTheme();
const app = createApp(boot.mode === 'setup' ? SetupApp : App);
installOrcaUI(app, 'en', 'cobalt');
// The foundation's own labels (dialog close, select filter…) follow the page language too.
watch(locale, l => {
  document.documentElement.lang = l;
  setOuiLocale(l);
}, { immediate: true });
app.mount('#app');

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiFormRow, OuiFormSection, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { external } from '@orca-plugins/ui-foundation/src/icons';
import { config, saveOnly, saving } from '../app/settings';
import * as bridge from '../core/bridge';
import { message } from '../core/tracker';
import { deviceTab } from '../core/host';
import { useSnapBack } from '../core/snapback';
import { t } from '../core/i18n';
// Snapmaker Cloud (src/u1control/snapid.py, cloudlink.py): signed in to the user's own Snapmaker account, the tab
// controls the chosen U1 directly. The optional helper is read-only and only runs while signed out. Texts come
// translated with the config (settings.cloud_text), so the page carries no copy of them per language.
// The password and code only pass through here on their way to the plugin; the page never gets a token back.
interface CloudState {
  state: 'sign_in' | 'not_running' | 'signed_out' | 'no_printer' | 'no_answer' | 'no_access' | 'offline' | 'connected'; text: string;
  signed_in?: boolean; email?: string; region?: string;
}
interface CloudPrinter { owner?: string; id: string; sn: string; name: string; model: string; online: boolean }
/** shown: this page is the one open in Settings. The chip is read again each time it is, so it never shows an old state. */
const props = defineProps<{ shown?: boolean }>();
const text = computed<Record<string, string>>(() => config.value?.settings.cloud_text ?? {});
const saved = computed(() => config.value?.settings.snapmaker_cloud === true);
const gateway = computed(() => config.value?.settings.snapmaker_gateway === true);
const chosen = computed<Partial<CloudPrinter>>(() => config.value?.settings.cloud_printer ?? {});
const state = ref<CloudState | null>(null);
// A U1 that is off is a state (grey), not a warning. Signed out with no Snapmaker Orca to fall back on, the sign-in
// form below is the way in: a neutral state, not a warning (U1-019).
const tone = computed(() => {
  const st = state.value;
  if (st?.state === 'connected') return 'ok';
  if (st?.state === 'offline') return 'offline';
  return !st?.signed_in && (st?.state === 'sign_in' || st?.state === 'not_running' || st?.state === 'no_access') ? 'idle' : 'warn';
});
const account = computed(() => (state.value?.signed_in ? state.value : null));
let asked = 0;   // only the newest answer is shown: an older one arriving late (switch flipped meanwhile) is dropped

const login = reactive({ email: '', password: '', code: '', region: 'global', byCode: false, codeSent: false });
// Actions can overlap (a sign-in reads the printers too): busy until the last one ends, not the first.
const pending = ref(0);
const busy = computed(() => pending.value > 0);
const problem = ref('');
const printers = ref<CloudPrinter[] | null>(null);
const regions = computed(() => [{ value: 'global', label: text.value.region_global ?? t('cloud.regionGlobal') },
  { value: 'cn', label: text.value.region_cn ?? t('cloud.regionCn') }]);
// The address goes in as it is: a function replacement, so a "$&" or "$1" in it is never read as a pattern (U1-089).
const signedInAs = (email: string) => (text.value.signed_in_as ? text.value.signed_in_as.replace('%s', () => email) : t('cloud.signedInAs', { email }));
const printerOptions = computed(() => {
  const list = printers.value ?? [];
  const known = printers.value !== null || !chosen.value.sn ? list
    : [{ id: chosen.value.id ?? '', sn: chosen.value.sn, name: chosen.value.name || chosen.value.sn, model: '', online: false }, ...list];
  return known.map(p => ({ value: p.sn, label: p.name === p.sn ? p.sn : `${p.name} (${p.sn})` }));
});
const canSignIn = computed(() => !busy.value && !!login.email.trim() && !!(login.byCode ? login.code.trim() : login.password));

let listed = 0;   // the account the printer list is for: a list asked for an earlier one is dropped
const signedAs = (s: CloudState | null): string => (s?.signed_in ? `${s.email}|${s.region}` : '');

async function check(): Promise<void> {
  const mine = ++asked;
  try {
    const answer = await bridge.request({ type: 'cloud_state' }) as CloudState;
    if (mine === asked && saved.value) {
      if (signedAs(answer) !== signedAs(state.value)) {
        listed++; printers.value = null;
        Object.assign(login, { password: '', code: '', codeSent: false });
      }   // signed in or out here or elsewhere
      state.value = answer;
      if (!busy.value) problem.value = '';   // read again fine: an earlier failure is over (a running action says its own)
      if (answer.signed_in && printers.value === null) void loadPrinters();
    }
  } catch (e) {   // said, with Check again: never a section with no sign-in, sign-out or reason
    if (mine === asked && saved.value) { state.value = null; problem.value = message(e); }
  }
}
watch([saved, () => props.shown !== false, gateway], ([on, look], old) => {
  if (!on || !look) Object.assign(login, { password: '', code: '', codeSent: false });
  if (on !== old?.[0]) { asked++; listed++; state.value = null; printers.value = null; problem.value = ''; }   // switched: nothing of the other setting stays on screen
  if (on && look) void check();
}, { immediate: true });
const onVisible = () => { if (!document.hidden && saved.value && props.shown !== false) void check(); };
onMounted(() => document.addEventListener('visibilitychange', onVisible));
onBeforeUnmount(() => document.removeEventListener('visibilitychange', onVisible));

/** The switch is saved at once, like choosing a printer: the tab moves to (or away from) the cloud's U1. */
// Only this setting is sent: whatever is typed but unsaved elsewhere in Settings stays a draft (saveOnly).
const enable = useSnapBack(), printerPick = useSnapBack(), fallback = useSnapBack();
function toggleGateway(on: boolean): void {
  void saveOnly({ snapmaker_gateway: on }).then(ok => (ok ? undefined : fallback.snap()));
}
function toggle(on: boolean): void {
  void saveOnly({ snapmaker_cloud: on }).then(ok => (ok ? undefined : enable.snap()));
}

async function run(job: () => Promise<void>): Promise<void> {
  pending.value++;
  problem.value = '';
  try { await job(); } catch (e) { problem.value = message(e); } finally { pending.value--; }
}

function signIn(): Promise<void> {
  return run(async () => {
    const ask = login.byCode ? { code: login.code.trim() } : { password: login.password };
    await bridge.request({ type: 'cloud_sign_in', email: login.email.trim(), region: login.region, ...ask });
    Object.assign(login, { password: '', code: '', codeSent: false });
    printers.value = null;
    await check();
  });
}

function sendCode(): Promise<void> {
  return run(async () => {
    await bridge.request({ type: 'cloud_send_code', email: login.email.trim(), region: login.region });
    Object.assign(login, { byCode: true, codeSent: true, password: '' });
  });
}

function usePassword(): void {
  Object.assign(login, { byCode: false, codeSent: false, code: '' });
  problem.value = '';
}

function signOut(): Promise<void> {
  return run(async () => {
    await bridge.request({ type: 'cloud_sign_out' });
    printers.value = null;
    await check();
  });
}

function loadPrinters(): Promise<void> {
  const mine = listed;
  return run(async () => {
    const r = await bridge.request({ type: 'cloud_printers' }) as { printers: CloudPrinter[] };
    if (mine === listed) printers.value = r.printers;
  });
}

/** Saved at once: the tab moves to that U1. */
function choose(sn: string): void {
  const p = (printers.value ?? []).find(x => x.sn === sn);
  if (!p) return;
  void saveOnly({ cloud_printer: { sn: p.sn, id: p.id, name: p.name, ...(p.owner && { owner: p.owner }) } }).then(ok => (ok ? check() : printerPick.snap()));
}
</script>

<template>
  <OuiFormSection id="cloud" :icon="external" tone="teal" :title="text.title ?? t('cloud.title')" :aria-label="text.title ?? t('cloud.title')" :description="text.help">
    <template v-if="saved && state" #status><OuiStatus class="cloud-status" :state="tone" data-test="cloud-chip">{{ state.text }}</OuiStatus></template>
    <OuiFormRow :label="text.enable" for="c-cloud" :hint="text.note">
      <ToggleSwitch :key="enable.key.value" :model-value="saved" input-id="c-cloud" :disabled="saving || busy" data-test="cloud-enable" @update:model-value="toggle($event as boolean)" />
    </OuiFormRow>
    <template v-if="saved && state">
      <template v-if="account">
        <OuiFormRow :label="text.account" :hint="text.account_help">
          <span class="cloud-row">
            <span data-test="cloud-account">{{ signedInAs(account.email ?? '') }}</span>
            <Button size="small" severity="secondary" :label="text.sign_out" :disabled="busy" data-test="cloud-sign-out" @click="signOut" />
          </span>
        </OuiFormRow>
        <OuiFormRow :label="text.printer" for="c-cloud-printer" :hint="printers && !printers.length ? text.no_printers : undefined">
          <span class="cloud-row">
            <Select :key="printerPick.key.value" input-id="c-cloud-printer" :model-value="chosen.sn" :options="printerOptions" option-label="label" option-value="value"
              :placeholder="text.choose_printer" :disabled="busy || saving" :aria-label="text.printer" data-test="cloud-printer"
              @update:model-value="choose($event as string)" />
            <Button size="small" severity="secondary" :label="text.reload" :disabled="busy" data-test="cloud-reload" @click="loadPrinters" />
          </span>
        </OuiFormRow>
      </template>
      <p v-else-if="deviceTab" class="oui-meta" data-test="cloud-tab-only">{{ t('devicetab.tabOnly') }}</p>
      <form v-else class="cloud-login" data-test="cloud-login" @submit.prevent="canSignIn && signIn()">
        <OuiFormRow :label="text.account" :hint="text.account_help">
          <span class="cloud-row">
            <InputText id="c-cloud-email" v-model="login.email" type="email" autocomplete="username" :placeholder="text.email" :aria-label="text.email" data-test="cloud-email" />
            <Select :model-value="login.region" :options="regions" option-label="label" option-value="value" :aria-label="text.region" data-test="cloud-region"
              @update:model-value="login.region = $event as string" />
          </span>
        </OuiFormRow>
        <OuiFormRow v-if="!login.byCode" :label="text.password" for="c-cloud-password">
          <InputText id="c-cloud-password" v-model="login.password" type="password" autocomplete="current-password" data-test="cloud-password" />
        </OuiFormRow>
        <OuiFormRow v-else :label="text.code" for="c-cloud-code" :hint="login.codeSent ? text.code_sent : undefined">
          <InputText id="c-cloud-code" v-model="login.code" inputmode="numeric" autocomplete="one-time-code" class="oui-mono" data-test="cloud-code" />
        </OuiFormRow>
        <OuiFormRow label="">
          <span class="cloud-row">
            <Button type="submit" size="small" :label="text.sign_in" :disabled="!canSignIn" :loading="busy" data-test="cloud-sign-in" />
            <Button v-if="!login.byCode" size="small" severity="secondary" text :label="text.send_code" :disabled="busy || !login.email.trim()"
              data-test="cloud-send-code" @click="sendCode" />
            <Button v-else size="small" severity="secondary" text :label="text.use_password" :disabled="busy" data-test="cloud-use-password" @click="usePassword" />
          </span>
        </OuiFormRow>
      </form>
      <OuiFormRow v-if="!account && !deviceTab && text.gateway" :label="text.gateway" for="c-gateway" :hint="text.gateway_help">
        <ToggleSwitch :key="fallback.key.value" input-id="c-gateway" :model-value="gateway" :disabled="saving || busy"
                      data-test="cloud-gateway" @update:model-value="toggleGateway($event as boolean)" />
      </OuiFormRow>
    </template>
    <p v-if="saved && problem" class="cloud-problem" role="alert" data-test="cloud-problem">{{ problem }}</p>
    <OuiFormRow v-if="saved && !state && problem" label="">
      <Button size="small" severity="secondary" :label="t('common.retry')" data-test="cloud-retry" @click="check" />
    </OuiFormRow>
  </OuiFormSection>
</template>

<style scoped>
.cloud-row { min-width: 0; max-width: 100%; overflow-wrap: anywhere; display: flex; flex-wrap: wrap; align-items: center; gap: var(--oui-s2); }
.cloud-login { display: contents; }
.cloud-row > :deep(*) { min-width: 0; max-width: 100%; }
.cloud-status { height: auto; min-height: 22px; padding-block: 4px; }
.cloud-status :deep(.oui-status-label) { white-space: normal; overflow-wrap: anywhere; line-height: 1.3; }
.cloud-problem { overflow-wrap: anywhere; margin: 0; color: var(--oui-danger); font-size: 0.875rem; }
</style>

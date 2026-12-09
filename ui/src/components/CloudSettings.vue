<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import ToggleSwitch from 'primevue/toggleswitch';
import { OuiFormRow, OuiFormSection, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { external } from '@orca-plugins/ui-foundation/src/icons';
import { config, form, save, saving } from '../app/settings';
import * as bridge from '../core/bridge';
// Snapmaker Cloud through Snapmaker Orca (src/u1control/snapcloud.py): off by default, read-only. Its texts come
// translated with the config (settings.cloud_text), so the page carries no copy of them per language.
interface CloudState { state: 'not_running' | 'signed_out' | 'no_printer' | 'no_answer' | 'no_access' | 'connected'; text: string }
/** shown: this page is the one open in Settings. The chip is read again each time it is, so it never shows an old state. */
const props = defineProps<{ shown?: boolean }>();
const text = computed<Record<string, string>>(() => config.value?.settings.cloud_text ?? {});
const saved = computed(() => config.value?.settings.snapmaker_cloud === true);
const state = ref<CloudState | null>(null);
const tone = computed(() => (state.value?.state === 'connected' ? 'ok' : 'warn'));
let asked = 0;   // only the newest answer is shown: an older one arriving late (switch flipped meanwhile) is dropped

async function check(): Promise<void> {
  const mine = ++asked;
  try {
    const answer = await bridge.request({ type: 'cloud_state' }) as CloudState;
    if (mine === asked && saved.value) state.value = answer;
  } catch {
    if (mine === asked) state.value = null;
  }
}
watch([saved, () => props.shown !== false], ([on, look], old) => {
  if (on !== old?.[0]) { asked++; state.value = null; }   // switched: nothing of the other setting stays on screen
  if (on && look) void check();
}, { immediate: true });
const onVisible = () => { if (!document.hidden && saved.value && props.shown !== false) void check(); };
onMounted(() => document.addEventListener('visibilitychange', onVisible));
onBeforeUnmount(() => document.removeEventListener('visibilitychange', onVisible));

/** The switch is saved at once, like choosing a printer: the tab moves to (or away from) Snapmaker Orca's U1. */
function toggle(on: boolean): void {
  form.draft = { ...form.draft, snapmaker_cloud: on };
  void save();
}
</script>

<template>
  <OuiFormSection id="cloud" :icon="external" tone="teal" :title="text.title ?? 'Snapmaker Cloud'" :aria-label="text.title ?? 'Snapmaker Cloud'" :description="text.help">
    <template v-if="saved && state" #status><OuiStatus :state="tone" data-test="cloud-chip">{{ state.text }}</OuiStatus></template>
    <OuiFormRow :label="text.enable" for="c-cloud" :hint="text.note">
      <ToggleSwitch :model-value="saved" input-id="c-cloud" :disabled="saving" data-test="cloud-enable" @update:model-value="toggle($event as boolean)" />
    </OuiFormRow>
  </OuiFormSection>
</template>

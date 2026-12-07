<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import ToggleSwitch from 'primevue/toggleswitch';
import { OuiFormRow, OuiFormSection, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { external } from '@orca-plugins/ui-foundation/src/icons';
import { config, form, save, saving } from '../app/settings';
import * as bridge from '../core/bridge';
// Snapmaker Cloud through Snapmaker Orca (src/u1control/snapcloud.py): off by default, read-only. Its texts come
// translated with the config (settings.cloud_text), so the page carries no copy of them per language.
interface CloudState { state: 'not_running' | 'signed_out' | 'no_printer' | 'connected'; text: string }
const text = computed<Record<string, string>>(() => config.value?.settings.cloud_text ?? {});
const saved = computed(() => config.value?.settings.snapmaker_cloud === true);
const state = ref<CloudState | null>(null);
const tone = computed(() => (state.value?.state === 'connected' ? 'ok' : 'warn'));

async function check(): Promise<void> {
  try {
    state.value = await bridge.request({ type: 'cloud_state' });
  } catch {
    state.value = null;
  }
}
watch(saved, on => { state.value = null; if (on) void check(); }, { immediate: true });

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

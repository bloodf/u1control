<script setup lang="ts">
import { computed } from 'vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import { OuiFormRow, OuiFormSection, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { shieldCheck } from '@orca-plugins/ui-foundation/src/icons';
import { s, tracker } from '../app/store';
import { config } from '../app/settings';
import { message } from '../core/tracker';
import { t, fmt } from '../core/i18n';
import * as bridge from '../core/bridge';
import { deviceTab } from '../core/host';
import { useSnapBack } from '../core/snapback';

// Settings > AI assistants (Discussion #158): what an AI assistant may do with each U1 through OrcaSlicer 2.6's MCP
// server (the plugin's mcp_ops.py), and the calls it made this session. Reading is always allowed; the level is
// stored per printer and changed only here, in the U1 Control tab.
interface AiPrinter { name: string; address: string; level: string }
const ai = computed<{ available: boolean; printers: AiPrinter[] }>(() => config.value?.settings.ai ?? { available: false, printers: [] });
const LEVELS = computed(() => (['off', 'pause', 'full'] as const).map(value => ({ value, label: t(`ai.${value}`) })));
const levels = useSnapBack();
async function setLevel(p: AiPrinter, value: string) {
  try {
    await bridge.request({ type: 'ai_control', host: p.address, value });
  } catch (err) {
    tracker.notify('error', message(err));
    levels.snap();   // a failed change shows the stored level again, never the one picked (U1-014)
  }
}
</script>

<template>
  <OuiFormSection id="ai" :icon="shieldCheck" :title="t('ai.title')" :aria-label="t('ai.title')" :description="t('ai.help')">
    <div class="oui-stack u1-pad">
      <p v-if="config && !ai.available" role="note" class="oui-meta" data-test="ai-needs">{{ t('ai.needs') }}</p>
      <p role="note" class="u1-ai-warn" data-test="ai-warn"><OuiStatus state="warn" variant="plain">{{ t('ai.warn') }}</OuiStatus></p>
      <p v-if="deviceTab" class="oui-meta">{{ t('devicetab.tabOnly') }}</p>
      <p v-else-if="!ai.printers.length" class="oui-meta" data-test="ai-none">{{ t('ai.noPrinters') }}</p>
    </div>
    <template v-if="!deviceTab">
      <OuiFormRow v-for="p in ai.printers" :key="p.address" :label="p.name" :hint="p.address">
        <Select :key="levels.key.value" :model-value="p.level" :options="LEVELS" option-label="label" option-value="value" :aria-label="`${t('ai.level')}: ${p.name}`"
                :data-ai="p.address" @update:model-value="setLevel(p, $event as string)" />
      </OuiFormRow>
    </template>
    <div class="oui-stack u1-pad">
      <h3 class="oui-strong u1-ai-head">{{ t('ai.activity') }}</h3>
      <ul v-if="s.aiActivity.length" class="oui-list" data-test="ai-activity" :aria-label="t('ai.activity')">
        <li v-for="(a, i) in s.aiActivity" :key="`${a.at}-${i}`" class="oui-listrow">
          <span class="oui-listrow-main"><span class="oui-meta">{{ fmt.time(a.at) }}</span><code>{{ a.op }}</code><span>{{ a.printer }}</span></span>
          <OuiStatus :state="a.ok ? 'ok' : 'warn'">{{ t(a.ok ? 'ai.done' : 'ai.refused') }}</OuiStatus>
        </li>
      </ul>
      <p v-else class="oui-meta" data-test="ai-activity-none">{{ t('ai.activityNone') }}</p>
    </div>
  </OuiFormSection>
</template>

<style>
.u1-ai-head { margin: 0; font-size: inherit; }
.u1-ai-warn { margin: 0; }
</style>

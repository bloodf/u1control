<script setup lang="ts">
import { computed, onMounted, reactive } from 'vue';
import Button from 'primevue/button';
import InputText from 'primevue/inputtext';
import { OuiIcon } from '@orca-plugins/ui-foundation/src/components';
import { printer, refresh } from '@orca-plugins/ui-foundation/src/icons';
import { s, findPrinters, addFound } from '../app/store';
import { t } from '../core/i18n';

// U1s the network search found, as Kobra Control offers its printers: only offered, never used before the user picks
// one (then saved and used). Saved U1s are not listed: they are above, and one at a new address follows by itself.
// `moved`: only saved U1s at a new address OrcaSlicer was not asked about yet (the offline panel); `auto`: search when
// shown (at most once a minute, the plugin's rule).
const props = defineProps<{ moved?: boolean; auto?: boolean }>();
const rows = computed(() => s.found.filter(f => (props.moved ? f.state === 'moved' : f.state !== 'saved') && (f.state === 'new' || f.needs_allow || f.needs_key)));
const keys = reactive<Record<string, string>>({});   // typed API keys, per address: sent with Use, never kept
onMounted(() => { if (props.auto) void findPrinters(false); });
</script>

<template>
  <div v-if="!moved || rows.length" class="u1-found" data-test="found">
    <ul v-if="rows.length" class="oui-list" :aria-label="t('conn.printers')">
      <li v-for="f in rows" :key="f.ip" class="oui-listrow">
        <div class="oui-listrow-main">
          <OuiIcon :icon="printer" :size="16" tile tone="cobalt" />
          <span class="u1-found-id"><span class="oui-strong">{{ f.name || 'U1' }}</span><span class="oui-meta oui-mono">{{ f.ip }}</span></span>
        </div>
        <div class="oui-listrow-actions">
          <InputText v-if="f.needs_key" v-model="keys[f.ip]" type="password" size="small" class="oui-mono" autocomplete="off"
                     :aria-label="t('conn.key')" :placeholder="t('conn.key')" :data-found-key="f.ip" />
          <Button size="small" :label="t(f.needs_allow ? 'found.allow' : 'found.use')" :loading="s.adding === f.ip" :disabled="!!s.adding"
                  :data-found-add="f.ip" @click="addFound(f, keys[f.ip] || '')" />
        </div>
      </li>
    </ul>
    <p v-else-if="s.searched && !s.searching" class="oui-meta" data-test="found-none">{{ t('found.none') }}</p>
    <Button v-if="!moved" severity="secondary" text size="small" :label="t('found.find')" :loading="s.searching" data-test="found-search"
            @click="findPrinters(true)"><template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button>
  </div>
</template>

<style>
.u1-found { display: grid; gap: var(--oui-s2); justify-items: center; text-align: start; }
.u1-found > .oui-list { justify-self: stretch; }
.u1-found-id { display: grid; min-width: 0; }
</style>

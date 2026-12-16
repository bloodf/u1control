<script setup lang="ts">
import { computed, onMounted, reactive, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import { OuiIcon } from '@orca-plugins/ui-foundation/src/components';
import { printer, refresh } from '@orca-plugins/ui-foundation/src/icons';
import { s, findPrinters, addFound, offerId, type Found } from '../app/store';
import { t } from '../core/i18n';

// U1s the network search found, as Kobra Control offers its printers: only offered, never used before the user picks
// one (then saved and used). A saved U1 only needs another offer for a failed key or a move awaiting permission.
// `moved`: only saved U1s at a new address OrcaSlicer was not asked about yet (the offline panel); `auto`: search when
// shown (at most once a minute, the plugin's rule).
const props = defineProps<{ moved?: boolean; auto?: boolean }>();
const rows = computed(() => s.found.filter(f => {
  if (props.moved && f.state !== 'moved') return false;
  return f.state === 'new' || f.needs_key || (f.state === 'moved' && f.needs_allow);
}));
const keys = reactive<Record<string, string>>({});
const label = (f: Found, action: string) => [action, f.name || 'U1', f.ip].join(' · ');
// A failed add can be retried. Once the offer changes or disappears, discard its draft even if the IP returns.
watch(rows, list => {
  const active = new Set(list.filter(f => f.needs_key).map(offerId));
  for (const id of Object.keys(keys)) if (!active.has(id)) delete keys[id];
});
onMounted(() => { if (props.auto) void findPrinters(false); });
</script>

<template>
  <div v-if="!moved || rows.length" class="u1-found" data-test="found">
    <ul v-if="rows.length" class="oui-list" :aria-label="t('conn.printers')">
      <li v-for="f in rows" :key="offerId(f)" class="oui-listrow">
        <div class="oui-listrow-main">
          <OuiIcon :icon="printer" :size="16" tile tone="cobalt" />
          <span class="u1-found-id"><span class="oui-strong">{{ f.name || 'U1' }}</span><span class="oui-meta oui-mono">{{ f.ip }}</span></span>
        </div>
        <div class="oui-listrow-actions">
          <InputText v-if="f.needs_key" v-model="keys[offerId(f)]" type="password" size="small" class="oui-mono" autocomplete="off"
                     :aria-label="label(f, t('conn.key'))" :placeholder="t('conn.key')" :data-found-key="f.ip" />
          <Button size="small" :label="t(f.needs_allow ? 'found.allow' : 'found.use')" :loading="s.adding === f.ip" :disabled="!!s.adding"
                  :aria-label="label(f, t(f.needs_allow ? 'found.allow' : 'found.use'))"
                  :data-found-add="f.ip" @click="addFound(f, keys[offerId(f)])" />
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

<script setup lang="ts">
// Heads settings inside the print setup: each toolhead's filament (vendor, type, colour) and its Spoolman spool,
// written with the Dashboard's own commands (set_filament, bind_spool, unbind_spool) through the U1 Control tab's
// service. The plugin re-reads the toolheads after each change, so the mapping above follows.
import { onMounted, reactive, ref } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import { OuiSpool } from '@orca-plugins/ui-foundation/src/components';
import { spoolFraction } from '../core/spool-level';
import * as bridge from '../core/bridge';
import { ask } from '../core/dialog';
import { useSnapBack } from '../core/snapback';
import { t } from '../core/i18n';
import { spoolName } from '../core/spool-name';
import { typeOptions, type SetupHead } from '../core/logic';

interface Spool { id: number; vendor: string; name: string; material: string; colour?: string | null; colours?: string[]; remaining?: number | null; initial?: number | null }
const props = defineProps<{ heads: SetupHead[]; tags?: boolean[]; disabled: boolean }>();
// Tagged as on the Dashboard (HeadCard.vue): an official spool or one whose RFID tag the head read.
const tagged = (i: number) => !!(props.heads[i]?.official || props.tags?.[i]);

// one: the colour was picked (HeadCard.vue): a multi-colour head gets that one colour, else the plugin keeps them all (#313).
const forms = reactive(props.heads.map(h => ({ vendor: h.vendor || 'Generic', type: h.type || 'PLA', colour: h.colour || '#ffffff', one: false })));
const spools = ref<Spool[]>([]);
const bindings = ref<Record<string, number>>({});
const status = reactive<Record<number, { busy: boolean; text: string; error: boolean }>>({});
const say = (i: number, busy: boolean, text = '', error = false) => { status[i] = { busy, text, error }; };

onMounted(async () => {
  try {
    const r = await bridge.command('spools');
    spools.value = r?.spools ?? [];
    bindings.value = r?.bindings ?? {};
  } catch (e) { say(-1, false, String((e as Error).message ?? e), true); }
});

// Each save asks first, as on the Dashboard (HeadCard.vue): a tagged spool's data is overwritten (force) only after
// that yes, and every write resets the head's pressure advance (#313).
async function save(i: number) {
  const f = forms[i], h = props.heads[i], n = i + 1, force = tagged(i);
  if (!await ask(force ? { title: t('edit.title', { n }), text: t('confirm.overwrite.text', { n, kind: h.official ? t('edit.official') : t('edit.tagged') }),
    yes: t('confirm.overwrite.yes'), no: t('common.goBack'), danger: true }
    : { title: t('edit.title', { n }), text: t('confirm.edit.pa', { n }), yes: t('common.save'), no: t('common.goBack') })) return;
  say(i, true);
  try {
    const r = await bridge.command('set_filament', { head: i, vendor: f.vendor, type: f.type, colour: f.colour, sub_type: h.sub_type || 'Basic', force, reset_pa: true, one_colour: f.one });
    say(i, false, r?.note || t('setup.headSaved', { n: i + 1 }));
  } catch (e) { say(i, false, String((e as Error).message ?? e), true); }
}
const spoolPick = useSnapBack();
// A cancelled or failed link shows the bound spool again, never the one picked (U1-014).
async function link(i: number, id: number) {
  await linkNow(i, id);
  if ((bindings.value[String(i)] ?? 0) !== id) spoolPick.snap();
}
async function linkNow(i: number, id: number) {
  const n = i + 1, force = tagged(i);
  if (id && !await ask({ title: t('act.bind', { n }), text: force ? t('confirm.bind.force', { n, spool: spoolName(spools.value, id, t('usage.spool')) }) : `${t('confirm.bind.text', { n, spool: spoolName(spools.value, id, t('usage.spool')) })} ${t('confirm.bind.pa', { n })}`,
    yes: t('confirm.bind.yes', { n }), no: t('common.goBack'), danger: force })) return;
  if (!id && bindings.value[String(i)] != null && !await ask({ title: t('act.unbind', { n }),
    text: t('confirm.unbind.text', { spool: spoolName(spools.value, bindings.value[String(i)], t('usage.spool')), n }), yes: t('confirm.unbind.yes'), no: t('common.goBack') })) return;
  say(i, true);
  try {
    const r = id ? await bridge.command('bind_spool', { head: i, spool_id: id, force, reset_pa: true })
      : await bridge.command('unbind_spool', { head: i });
    bindings.value = r?.bindings ?? bindings.value;
    say(i, false, t('setup.headSaved', { n: i + 1 }));
  } catch (e) { say(i, false, String((e as Error).message ?? e), true); }
}
const spoolOptions = () => [{ id: 0, label: t('setup.noSpool') }, ...spools.value.map(sp => ({ id: sp.id, label: `${sp.vendor} ${sp.name} · ${sp.material}`, sp }))];
</script>

<template>
  <section class="hs" aria-labelledby="hs-title">
    <h3 id="hs-title" class="hs-title">{{ t('setup.headsSettings') }}</h3>
    <p class="oui-meta">{{ t('setup.headsHint') }}</p>
    <p v-if="status[-1]?.error" class="u1-note" data-tone="error" role="alert">{{ status[-1].text }}</p>
    <form v-for="(h, i) in heads" :key="h.index" class="hs-row" :data-head="i" @submit.prevent="save(i)">
      <span class="hs-name"><span class="oui-slot-badge oui-num" :data-tool="i + 1">T{{ i + 1 }}</span></span>
      <label class="oui-sr" :for="`hs-v-${i}`">{{ t('edit.vendor') }}</label>
      <InputText :id="`hs-v-${i}`" v-model="forms[i].vendor" size="small" class="hs-vendor" :placeholder="t('edit.vendor')" :disabled="disabled" />
      <Select v-model="forms[i].type" :options="typeOptions(heads[i]?.type)" size="small" :aria-label="t('edit.type') + ' T' + (i + 1)" :disabled="disabled" />
      <input v-model="forms[i].colour" type="color" class="hs-colour" @input="forms[i].one = true" :aria-label="t('edit.colour') + ' T' + (i + 1)" :disabled="disabled">
      <Button type="submit" size="small" severity="secondary" :label="t('common.save')" :loading="status[i]?.busy" :disabled="disabled" />
      <Select v-if="spools.length" :key="spoolPick.key.value" :model-value="bindings[String(i)] ?? 0" :options="spoolOptions()" option-label="label" option-value="id" size="small" class="hs-spool"
              :aria-label="t('setup.spoolFor', { n: i + 1 })" :disabled="disabled || status[i]?.busy" @update:model-value="v => link(i, v)">
        <template #option="{ option }"><span class="hs-opt"><OuiSpool v-if="option.sp" :color="option.sp.colour" :colors="option.sp.colours" :fraction="spoolFraction(option.sp.remaining, option.sp.initial)" :size="24" />{{ option.label }}</span></template>
      </Select>
      <p v-if="status[i]?.text" class="u1-note hs-status" :data-tone="status[i].error ? 'error' : undefined" role="status">{{ status[i].text }}</p>
    </form>
  </section>
</template>

<style>
.hs { display: grid; gap: var(--oui-s2); padding: var(--oui-s3) var(--oui-s4); border-radius: var(--oui-radius-lg); background: var(--oui-raised); box-shadow: inset 0 0 0 1px var(--oui-border); }
.hs-title { font-weight: 700; }
.hs-row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--oui-s2); padding-top: var(--oui-s2); border-top: 1px solid var(--oui-border); }
.hs-vendor { width: 9rem; min-width: 0; }
.hs-spool { flex: 1 1 14rem; min-width: 0; }
.hs-colour { width: 40px; height: var(--oui-control-sm); padding: 0; border: 1px solid var(--oui-control-border); border-radius: var(--oui-radius); background: none; }
.hs-opt { display: inline-flex; align-items: center; gap: 6px; }
.hs-status { flex-basis: 100%; margin: 0; }
</style>

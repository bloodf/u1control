<script setup lang="ts">
// Print setup: the experimental prime tower features Settings > Printing > Experimental turned on. What the tower costs,
// what SwapLess and the in-part prime would do to this very file (the plugin's dry run), and one switch each, off for
// every print. Nothing is changed until the print is sent with a switch on.
import { computed, watch } from 'vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiBanner, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { t } from '../core/i18n';
import { towerAdvice, type MaterialKinds } from '../core/logic';

export interface Savings { toolchanges: number; tower_grams_total: number; tower_pct: number; tower_grams_per_tool: Record<string, number>;
  estimated_time_s: number; swap_s: number; swap_s_source: 'default' | 'measured' }
interface No { why: string }
export interface Swaps { swaps_before: number; swaps_after: number; windows: number; blocked: number; short?: number; saved_s: number }
export interface Primes { primed: number; skipped: Record<string, number>; added_mm: Record<string, number>; e_before: Record<string, number>;
  e_after: Record<string, number>; infill_first: boolean }
export interface Trial { savings?: Savings | null; swapless?: Swaps | No; inpart?: Primes | No; inpart_after?: Primes | No }

const props = defineProps<{ trial: Trial | null; pending: boolean; kinds: MaterialKinds; map: Record<string, number>; disabled: boolean }>();
const swapless = defineModel<boolean>('swapless', { required: true });
const inpart = defineModel<boolean>('inpart', { required: true });
/** "about 40 s" under a minute, else whole minutes. */
const span = (s: number) => (Math.round(s) < 60 ? t('dur.s', { s: Math.max(0, Math.round(s)) }) : t('dur.m', { m: Math.round(s / 60) }));
/** A filament of the file by the toolhead it is mapped to. */
const head = (f: string) => `T${(props.map[f] ?? +f) + 1}`;
const list = (o: Record<string, number>, unit: string) => Object.entries(o).map(([f, v]) => `${head(f)} ${v} ${unit}`).join(' · ');
const why = (r?: object | null) => (r && 'why' in r ? (r as No).why : '');
const savings = computed(() => props.trial?.savings);
const advice = computed(() => towerAdvice(props.kinds, props.map));
const swaps = computed(() => (props.trial?.swapless && !why(props.trial.swapless) ? props.trial.swapless as Swaps : null));
const merges = computed(() => !!swaps.value && swaps.value.swaps_after < swaps.value.swaps_before);
// With SwapLess on, the prime works on its result: fewer changes, other places.
const inpartNow = computed(() => (swapless.value && props.trial?.inpart_after) || props.trial?.inpart);
const primes = computed(() => (inpartNow.value && !why(inpartNow.value) ? inpartNow.value as Primes : null));
const changes = computed(() => (primes.value ? primes.value.primed + Object.values(primes.value.skipped).reduce((a, b) => a + b, 0) : 0));
const balance = computed(() => (primes.value ? Object.keys(primes.value.added_mm).map(f =>
  `${head(f)} ${primes.value!.e_before[f]?.toFixed(1)} → ${primes.value!.e_after[f]?.toFixed(1)} mm`).join(' · ') : ''));
watch(merges, on => { if (!on) swapless.value = false; });
watch(() => !!primes.value?.primed, on => { if (!on) inpart.value = false; });
</script>

<template>
  <section class="su-exp" aria-labelledby="su-exp-h" data-test="experimental">
    <h2 id="su-exp-h" class="su-section">{{ t('tw.title') }}</h2>
    <OuiStatus v-if="pending" state="busy" role="status" data-test="exp-wait">{{ t('tw.checking') }}</OuiStatus>
    <template v-else-if="trial">
      <div v-if="'savings' in trial" class="su-exp-item" data-test="tower-cost">
        <template v-if="savings">
          <p class="oui-strong oui-num">{{ t('tw.cost', { g: savings.tower_grams_total, pct: savings.tower_pct, time: span(savings.estimated_time_s) }) }}</p>
          <p class="oui-meta oui-num">{{ t(`tw.source.${savings.swap_s_source}`, { n: savings.toolchanges, s: savings.swap_s }) }}</p>
          <p class="oui-meta oui-num">{{ t('tw.perTool', { list: list(savings.tower_grams_per_tool, 'g') }) }}</p>
          <p v-if="advice" class="u1-note" :data-tone="advice === 'keep' ? 'warn' : undefined" :data-advice="advice" data-test="tower-advice">{{ t(`tw.advice.${advice}`) }}</p>
        </template>
        <p v-else class="oui-meta">{{ t('tw.noTower') }}</p>
      </div>
      <div v-if="trial.swapless" class="su-exp-item" data-test="exp-swapless">
        <label class="su-check oui-strong" for="su-exp-sl"><ToggleSwitch v-model="swapless" input-id="su-exp-sl" :disabled="disabled || !merges" aria-describedby="su-exp-sl-d" data-test="use-swapless" />{{ t('tw.swapless') }}</label>
        <div id="su-exp-sl-d">
          <p v-if="why(trial.swapless)" class="oui-meta" data-test="swapless-why">{{ t('tw.cant', { why: why(trial.swapless) }) }}</p>
          <template v-else-if="swaps && merges">
            <p class="oui-num" data-test="swapless-dry">{{ t('tw.swaps', { a: swaps.swaps_before, b: swaps.swaps_after, time: span(swaps.saved_s) }) }}</p>
            <p class="oui-meta oui-num">{{ t('tw.windows', { n: swaps.windows, m: swaps.blocked }) }}</p>
          </template>
          <p v-else-if="swaps" class="oui-meta oui-num" data-test="swapless-none">{{ t('tw.noSwaps', { m: swaps.blocked }) }}</p>
          <p v-if="swaps?.short" class="oui-meta oui-num" data-test="swapless-short">{{ t('tw.short', { m: swaps.short }) }}</p>
        </div>
      </div>
      <div v-if="inpartNow" class="su-exp-item" data-test="exp-inpart">
        <label class="su-check oui-strong" for="su-exp-ip"><ToggleSwitch v-model="inpart" input-id="su-exp-ip" :disabled="disabled || !primes?.primed" aria-describedby="su-exp-ip-d" data-test="use-inpart" />{{ t('tw.inpart') }}</label>
        <div id="su-exp-ip-d">
          <p v-if="why(inpartNow)" class="oui-meta" data-test="inpart-why">{{ t('tw.cant', { why: why(inpartNow) }) }}</p>
          <template v-else-if="primes">
            <template v-if="primes.primed">
              <p class="oui-num" data-test="inpart-dry">{{ t('tw.primes', { n: primes.primed, m: changes, list: list(primes.added_mm, 'mm') }) }}</p>
              <p class="oui-meta oui-num" data-test="inpart-balance">{{ t('tw.balance', { list: balance }) }}</p>
            </template>
            <p v-else class="oui-meta" data-test="inpart-none">{{ t('tw.noPrimes') }}</p>
            <p v-if="!primes.infill_first" class="u1-note" data-tone="warn" data-test="infill-first">{{ t('tw.infillFirst') }}</p>
          </template>
        </div>
      </div>
      <div role="status" class="u1-live"><OuiBanner v-if="swapless || inpart" tone="warn" role="none" :title="t('tw.warn')" data-test="exp-warn">{{ t('tw.warnText') }}</OuiBanner></div>
    </template>
  </section>
</template>

<style>
.su-exp { display: grid; gap: var(--oui-s3); padding-top: var(--oui-s3); border-top: 1px solid var(--oui-border); }
.su-exp .su-section { margin-bottom: 0; }
.su-exp-item { display: grid; gap: 4px; }
</style>

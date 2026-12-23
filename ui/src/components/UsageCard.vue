<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import { OuiBanner, OuiDisclosure, OuiIcon, OuiPanel } from '@orca-plugins/ui-foundation/src/components';
import { check, eye, scale, warning } from '@orca-plugins/ui-foundation/src/icons';
import { s, run, tracker, loadSpools, loadStock, loadUsage } from '../app/store';
import { ask, choose } from '../core/dialog';
import { spoolName } from '../core/spool-name';
import { t, tn, tMaybe, fmt } from '../core/i18n';
import type { UsageEntry } from '../app/types';

// U05: prints whose Spoolman update wasn't confirmed stay listed with their identity until the user marks them
// checked. Marking is local and audited by the plugin (usage_ack). Only an entry no Spoolman call was made for
// (can_book: finished while OrcaSlicer was closed, or never seen printing) may be recorded in Spoolman from here
// (usage_book), once, after an explicit confirmation; a call that was tried is never sent again.
// One banner says it; Review opens the list.
const u = computed(() => s.usage);
const list = computed(() => u.value?.unconfirmed ?? []);
const show = computed(() => !!(list.value.length || u.value?.save_error || u.value?.restore_notice || s.usageError));
const fileName = (e: UsageEntry) => (e.file ? e.file.split('/').pop() : '') || t('common.unknown');
// The spool by the name saved with the entry, else by the page's list when it is the same Spoolman; older entries kept
// only its Spoolman number.
const spool = (e: UsageEntry) => e.spool_name
  || (e.spool != null ? (e.same_spoolman && spoolName(s.spools, e.spool)) || t('usage.spool', { id: e.spool }) : t('usage.noSpool'));
// Recordable: the plugin allows it, and a spool is known or can be chosen from the same Spoolman's list.
const canBook = (e: UsageEntry) => Boolean(e.can_book && (e.spool != null || (e.same_spoolman && s.spools.length > 0)));
const rowBusy = (e: UsageEntry) => tracker.isBusy(`book:${e.id}`) || tracker.isBusy(`ack:${e.id}`);
// Why: a code said in the page's language; older entries kept the English text itself.
const why = (e: UsageEntry) => (e.error ? tMaybe(`usage.why.${e.error}`, e.error) : '');
const when = (e: UsageEntry) => (e.at ? fmt.dateTime(e.at) : t('usage.unknownTime'));
const open = ref(false);
watch(() => list.value.length, n => { if (!n) open.value = false; });
const first = computed(() => {
  const e = list.value[0];
  if (!e) return '';
  return [fileName(e), `T${(e.head ?? 0) + 1}`, `${fmt.number(e.grams ?? 0, 1)} g`, spool(e), why(e),
    list.value.length > 1 ? t('usage.more', { n: list.value.length - 1 }) : ''].filter(Boolean).join(' · ');
});

async function ack(e: UsageEntry) {
  const n = (e.head ?? 0) + 1;
  if (!await ask({ title: t('confirm.ack.title'), text: t('confirm.ack.text', { grams: fmt.number(e.grams ?? 0, 1), n, file: fileName(e) }),
    yes: t('confirm.ack.yes'), no: t('common.goBack') })) return;
  const r = await run({ key: `ack:${e.id}`, label: t('act.usageAck'), cmd: 'usage_ack', args: { id: e.id } });
  if (r.ok) s.usage = r.result;
}

/** The spool to record an entry without one on: the page's Spoolman list, the spool on that toolhead now first. */
async function pickSpool(e: UsageEntry, n: number): Promise<number | null> {
  const current = e.same_printer ? s.bindings[String(e.head ?? 0)] : undefined;
  const ordered = [...s.spools].sort((a, b) => Number(b.id === current) - Number(a.id === current));
  const choices = ordered.map(sp => {
    const name = spoolName(s.spools, sp.id, t('usage.spool', { id: sp.id }));
    return { value: String(sp.id), label: sp.id === current ? t('usage.currentOnHead', { name, n }) : name };
  });
  const picked = await choose({ title: t('confirm.pick.title', { n }),
    text: t('confirm.pick.text', { n, file: fileName(e), grams: fmt.number(e.grams ?? 0, 1) }), choices, no: t('common.goBack') });
  return picked == null ? null : Number(picked);
}

async function book(e: UsageEntry) {
  const n = (e.head ?? 0) + 1, grams = fmt.number(e.grams ?? 0, 1);
  const spoolId = e.spool != null ? e.spool : await pickSpool(e, n);
  if (spoolId == null) return;
  const spoolLabel = e.spool != null ? spool(e) : spoolName(s.spools, spoolId, t('usage.spool', { id: spoolId }));
  if (!await ask({ title: t('confirm.book.title'), text: t('confirm.book.text', { grams, spool: spoolLabel, n, file: fileName(e) }),
    yes: t('confirm.book.yes', { grams }), no: t('common.goBack') })) return;
  const r = await run({ key: `book:${e.id}`, label: t('act.usageBook'), cmd: 'usage_book',
    args: e.spool != null ? { id: e.id } : { id: e.id, spool_id: spoolId } });
  if (r.ok) {
    s.usage = r.result;
    void loadSpools(true);   // the spool's remaining weight changed in Spoolman
    void loadStock(false);
  } else {
    void loadUsage();   // a failed call leaves it listed as maybe applied: no longer recordable
  }
}
</script>
<template>
  <!-- v-show, not v-if: its banners stay mounted, so each one sees its condition clear and forgets a dismissal. -->
  <div v-show="show" class="oui-stack" data-test="usage-card">
    <div role="alert" class="u1-live uc-alerts">
      <OuiBanner :show="!!s.usageError" role="none" tone="error" :title="t('usage.loadError', { error: s.usageError })" dismissible :dismiss-key="`usage-load:${s.usageError}`" :close-label="t('common.close')" />
      <OuiBanner :show="!!u?.save_error" role="none" tone="error" :title="t('usage.saveError', { error: u?.save_error })" dismissible :dismiss-key="`usage-save:${u?.save_error}`" :close-label="t('common.close')" />
      <OuiBanner :show="!!u?.restore_notice" role="none" tone="warn" :title="t('usage.notice', { text: u?.restore_notice })" dismissible :dismiss-key="`usage-restore:${u?.restore_notice}`" :close-label="t('common.close')" />
    </div>
    <OuiBanner :show="list.length > 0" role="note" tone="warn" :title="tn('usage.banner', list.length)" data-test="usage-banner"
               dismissible :dismiss-key="`unconfirmed:${list.map(e => e.id).join(',')}`" :close-label="t('common.close')">
      {{ first }}
      <template #actions>
        <Button size="small" severity="secondary" :label="open ? t('usage.hide') : t('usage.review')" :aria-expanded="open" aria-controls="usage-list" data-focus-key="usage-review" data-test="usage-review" @click="open = !open">
          <template #icon><OuiIcon :icon="eye" :size="14" /></template></Button>
      </template>
    </OuiBanner>
    <OuiPanel v-if="open && list.length" id="usage-list" :icon="warning" tone="warn" flush aria-labelledby="usage-h" :hint="t('usage.intro')" :hint-label="t('usage.title')">
      <template #title><span id="usage-h">{{ t('usage.title') }}</span></template>
      <template #meta><span class="oui-chip" data-tone="warn">{{ tn('usage.count', list.length) }}</span></template>
      <div class="oui-table-wrap">
        <table class="u1-table">
          <thead><tr><th scope="col">{{ t('usage.col.file') }}</th><th scope="col">{{ t('usage.col.head') }}</th><th scope="col" class="oui-num">{{ t('usage.col.grams') }}</th>
            <th scope="col">{{ t('usage.col.spool') }}</th><th scope="col">{{ t('usage.col.when') }}</th><th scope="col">{{ t('usage.col.why') }}</th>
            <th scope="col" class="oui-end"><span class="oui-sr">{{ t('usage.col.action') }}</span></th></tr></thead>
          <tbody>
            <tr v-for="e in list" :key="e.id">
              <td class="uc-file"><span class="oui-strong">{{ fileName(e) }}</span><div class="oui-meta">{{ e.printer_name || e.printer }}</div></td>
              <td><span class="oui-slot-badge oui-num" :data-tool="(e.head ?? 0) + 1">T{{ (e.head ?? 0) + 1 }}</span></td>
              <td class="oui-num">{{ fmt.number(e.grams ?? 0, 1) }} g</td>
              <td :class="{ 'oui-muted': e.spool == null }">{{ spool(e) }}</td>
              <td>{{ when(e) }}</td>
              <td class="oui-meta uc-why">{{ why(e) }}</td>
              <td class="oui-end"><div class="uc-actions">
                <Button v-if="canBook(e)" size="small" :label="t('usage.book')" :loading="tracker.isBusy(`book:${e.id}`)" :disabled="rowBusy(e)"
                        :aria-label="t('usage.bookLabel', { n: (e.head ?? 0) + 1, file: fileName(e) })" :data-book="e.id" :data-focus-key="`book:${e.id}`" @click="book(e)">
                  <template #icon><OuiIcon :icon="scale" :size="14" /></template></Button>
                <Button size="small" severity="secondary" :label="t('usage.ack')" :loading="tracker.isBusy(`ack:${e.id}`)" :disabled="rowBusy(e)"
                        :aria-label="t('usage.ackLabel', { n: (e.head ?? 0) + 1, file: fileName(e) })" :data-focus-key="`ack:${e.id}`" @click="ack(e)">
                  <template #icon><OuiIcon :icon="check" :size="14" /></template></Button></div></td>
            </tr>
          </tbody>
        </table>
      </div>
    </OuiPanel>
    <div v-if="(open || !list.length) && (u?.pending.length || u?.acknowledged.length)" class="oui-stack uc-more">
      <p v-if="u?.pending.length" class="oui-meta">{{ tn('usage.tracking', u.pending.length) }}</p>
      <OuiDisclosure v-if="u?.acknowledged.length" :title="t('usage.recent', { total: u.acknowledged_total })">
        <ul class="oui-meta uc-recent"><li v-for="e in u.acknowledged" :key="e.id">{{ fileName(e) }} · T{{ (e.head ?? 0) + 1 }} · {{ fmt.number(e.grams ?? 0, 1) }} g ·
          {{ e.booked_at ? t('usage.bookedAt', { when: fmt.dateTime(e.booked_at) })
            : t('usage.checkedAt', { when: e.acknowledged_at ? fmt.dateTime(e.acknowledged_at) : t('usage.unknownTime') }) }}</li></ul></OuiDisclosure>
    </div>
  </div>
</template>
<style>
.uc-file, .uc-why { overflow-wrap: anywhere; max-width: 260px; }
.uc-alerts:empty { display: none; }   /* no stack gap for an empty live region; it comes back with its first message */
.uc-more { padding-inline: var(--oui-s2); gap: var(--oui-s1); }
.uc-actions { display: inline-flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--oui-s2); }
.uc-recent { margin: var(--oui-s1) 0 0; padding-inline-start: var(--oui-s4); }
</style>

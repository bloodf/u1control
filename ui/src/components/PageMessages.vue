<script setup lang="ts">
import { computed } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import { OuiBanner, OuiIcon } from '@orca-plugins/ui-foundation/src/components';
import { refresh, settings } from '@orca-plugins/ui-foundation/src/icons';
import { s, openSettings, cloudSetup, tracker, hello, printerName, printing, statusAge, controlsOff, busy, cloudOffline, cloudElsewhere, cloudAccount, STALE_STATUS_S } from '../app/store';
import { t, fmt } from '../core/i18n';
import { deviceTab, hostState } from '../core/host';
import { post } from '../core/bridge';

// What the whole page has to say, once, under the page header of the open tab (App.vue moves it there): why the printer's controls are off (no
// printer, offline, still connecting, busy) and which commands are still waiting for an answer. What a command
// answered is a toast (App.vue's OuiToastHost). Controls that are off for one of these reasons point at it
// (#heads-why) instead of repeating it.
// Every banner can be closed. Each is bound to its condition (`show`, never v-if) and keyed on the printer it is about,
// so a closed banner stays closed through every poll and a reload, and OuiBanner forgets the dismissal once the
// condition clears: it comes back the next time the printer goes offline, gets busy, and so on.
// Live regions are the persistent wrappers below (polite, assertive, status): they are in the page before anything
// is added, so additions are announced. Each banner inside drops its own role (role="none") so nothing is announced
// twice.
// foundation-gap: OuiBanner (5.0.7) still always sets role alert/status; it should take `live: false` (and use
// role="note" for static banners itself). Until then the role is overridden here and on static banners (role="note").
const offline = computed(() => s.phase === 'unreachable' || !!s.offline);
// A Snapmaker Cloud U1 that is off is a state, not an error: the app bar says Offline (and when it was last seen), the
// controls point at a reason only a screen reader hears; no banner, no toast. Its sign-in failing is said once (banner).
const firstRun = computed(() => s.phase === 'noTarget' && s.tab === 'dash');   // the Dashboard says it itself, with the way out
const neverAnswered = computed(() => s.phase === 'unreachable' && !s.status && s.tab === 'dash');   // and this one too
const waiting = computed(() => [...tracker.pending.values()].filter(p => p.key !== 'spools'));
const addr = computed(() => s.info?.address ?? '');
// One reason at a time, in this order (offline, no printer, connecting, no status yet, stale); busy can join stale.
const show = computed(() => ({
  offline: offline.value && !cloudOffline.value && !cloudAccount.value,
  account: cloudAccount.value,
  none: s.phase === 'noTarget' && !(cloudSetup.value && s.tab === 'settings'),   // Cloud Settings shows its own live state
  connecting: !offline.value && s.phase === 'connecting',
  noStatus: !offline.value && s.phase === 'connected' && !s.status,
  stale: !offline.value && s.phase === 'connected' && !!s.status && statusAge.value > STALE_STATUS_S,
  busy: !controlsOff.value && busy.value,
readOnly: !offline.value && !!s.status?.read_only,   // Snapmaker Cloud through Snapmaker Orca: nothing can be sent
}));
const close = computed(() => t('common.close'));
</script>
<template>
  <div class="u1-top">
    <!-- Why the controls are off. Offline and unreachable are announced at once (assertive), as before 0.9.0; the
         other reasons politely. Both regions stay in the page so what appears in them is announced. -->
    <div class="u1-live" aria-live="assertive" data-test="target-alert">
      <!-- A printer that never answered is said by the Dashboard itself, in the page: hidden there, kept mounted. -->
      <OuiBanner :show="show.offline" :id="neverAnswered ? undefined : 'heads-why'" :style="neverAnswered ? 'display: none' : undefined" role="none" :data-test="neverAnswered ? undefined : 'heads-why'" tone="error" dismissible :dismiss-key="`offline:${addr}`" :close-label="close" :title="t('target.offline.title')">
        {{ t('target.offline.body', { printer: printerName, error: s.offline || s.error }) }}
        <template #actions><Button size="small" severity="secondary" :label="t('common.retry')" @click="hello()"><template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button></template>
      </OuiBanner>
    </div>
    <div class="u1-live" aria-live="polite" :data-test="firstRun ? undefined : 'target-banner'">
      <p v-if="cloudOffline && !neverAnswered" id="heads-why" :class="cloudElsewhere ? 'oui-meta' : 'oui-sr'" data-test="cloud-offline-why">{{ cloudElsewhere ? t('cloud.elsewhere.title') : t('cloud.offline.why', { printer: printerName }) }}</p>
      <OuiBanner :show="show.account" :id="neverAnswered ? undefined : 'heads-why'" :style="neverAnswered ? 'display: none' : undefined" role="none" tone="error"
                 dismissible :dismiss-key="`cloud-account:${addr}`" :close-label="close" :title="t('cloud.account.title')" data-test="cloud-account">
        {{ s.offline || s.error }}
        <template #actions><Button v-if="s.tab !== 'settings'" size="small" severity="secondary" :label="t('common.openSettings')" @click="openSettings('cloud')"><template #icon><OuiIcon :icon="settings" :size="14" /></template></Button></template>
      </OuiBanner>
      <!-- On the Dashboard's first run the Dashboard says it itself: hidden there, kept mounted so a dismissal holds. -->
      <OuiBanner :show="show.none" :id="firstRun ? undefined : 'heads-why'" :style="firstRun ? 'display: none' : undefined" role="none" tone="warn" dismissible dismiss-key="no-target" :close-label="close" :title="cloudSetup ? t('cloud.title') : t('target.none.title')">
        {{ cloudSetup ? s.error : t('target.none.body') }}
        <template #actions>
          <Button v-if="s.tab !== 'settings'" size="small" severity="secondary" :label="t('common.openSettings')" @click="openSettings(cloudSetup ? 'cloud' : 'connection')"><template #icon><OuiIcon :icon="settings" :size="14" /></template></Button>
          <Button size="small" severity="secondary" :label="t('common.retry')" @click="hello()"><template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button>
        </template>
      </OuiBanner>
        <!-- Connecting is said by the app bar's state and the cards' skeletons: here only as the reason the controls
             point at, for a screen reader. -->
        <p v-if="show.connecting" id="heads-why" class="oui-sr">{{ t('target.connecting') }}</p>
        <OuiBanner :show="show.noStatus" id="heads-why" role="none" tone="neutral" :title="t('reason.waiting')"
                   dismissible :dismiss-key="`no-status:${addr}`" :close-label="close" />
        <!-- The age ticks every second: it is kept out of the announcement (the app bar's state says it too). -->
        <OuiBanner :show="show.stale" role="none" tone="warn" :title="t('target.staleTitle')" data-test="stale"
                   dismissible :dismiss-key="`stale:${addr}`" :close-label="close">
          <span class="u1-stale-age" aria-hidden="true">{{ t('target.staleAge', { age: fmt.ago(s.statusAt / 1000, s.now / 1000) }) }}</span></OuiBanner>
        <OuiBanner :show="show.readOnly" id="heads-why" role="none" data-test="heads-why" tone="info" dismissible :dismiss-key="`read-only:${addr}`"
                   :close-label="close" :title="s.status?.read_only ?? ''" />

        <!-- A print is the normal case: while one runs the reason is kept for the controls that point at it, and not
             drawn. Busy without a print (loading, calibrating) is shown. -->
        <div :class="{ 'oui-sr': printing }" :inert="printing || undefined" data-test="busy-wrap">
          <OuiBanner :show="show.busy" id="heads-why" role="none" data-test="heads-why" tone="info" dismissible :dismiss-key="`busy:${addr}`" :close-label="close" :title="t('reason.busy') + t('common.period')">{{ t('busy.body') }}</OuiBanner>
        </div>
    </div>
    <!-- OrcaSlicer's Device tab (core/host.ts): the bridge refused the page (no key) or stopped answering. What works only in
         the U1 Control tab says so where it is. -->
    <div v-if="deviceTab" class="u1-live" aria-live="polite">
      <OuiBanner :show="hostState === 'refused'" role="none" tone="error" :title="t('devicetab.refusedTitle')" data-test="devicetab-refused">{{ t('devicetab.refusedBody') }}</OuiBanner>
      <OuiBanner :show="hostState === 'offline'" role="none" tone="error" :title="t('devicetab.offline')" data-test="devicetab-offline" />
    </div>
    <!-- A saved U1 with an API key found at another address: never followed by itself (its key would go there); the
         owner accepts (OrcaSlicer asks about the address first when needed; the plugin says hello again) or ignores it
         for the session. The plugin sends the list again ("held"); a refusal is a toast (store.ts, reply). -->
    <OuiBanner v-for="m in s.held" :key="m.ip" :title="m.text"><template #actions>
        <Button size="small" :label="m.yes" @click="post({ type: 'held', ip: m.ip, accept: true })" />
        <Button size="small" severity="secondary" :label="m.no" @click="post({ type: 'held', ip: m.ip })" />
      </template>
    </OuiBanner>
    <section class="notices" :aria-label="t('msg.region')">
      <!-- Commands still waiting for the printer: announced, never drawn in the page flow. A box that appeared and
           left on every click pushed the page down and up; the pressed control shows its own spinner (:loading)
           and what the command answered is a toast. -->
      <div role="status" aria-live="polite" class="oui-sr" data-test="pending">
        <p v-for="p in waiting" :key="'p-' + p.key">{{ t('msg.waiting', { action: p.label }) }}</p>
      </div>
    </section>
  </div>
</template>

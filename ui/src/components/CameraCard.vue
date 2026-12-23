<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputNumber from '@orca-plugins/ui-foundation/src/ui/InputNumber.vue';
import SelectButton from '@orca-plugins/ui-foundation/src/ui/SelectButton.vue';
import { OuiCamera, OuiEmpty, OuiIcon, OuiPanel, OuiWidgetMaximize } from '@orca-plugins/ui-foundation/src/components';
import { camera, cameraOff, download, refresh, settings } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { s, lease, run, tracker, targetKnown, printerName, stale, remoteWhy } from '../app/store';
import { t } from '../core/i18n';
import { watchInView } from '../core/in-view';
import { Player } from '../core/player';
import { config as stored } from '../app/settings';

// The widget's settings: the picture's shape (the box keeps it at any widget size, the picture is shown whole in it)
// and the most pictures a second to ask for. The rate is the plugin's (settings camera_fps, 5 by default): a choice
// made here is stored there.
const props = withDefaults(defineProps<{ config?: { aspect?: string; fps?: number } }>(), { config: () => ({}) });
const shape = computed(() => { const [w, h] = (props.config.aspect ?? '16/9').split('/'); return { '--oui-camera-w': w, '--oui-camera-h': h }; });
function start(on: boolean) {
  s.camOn = on;
  s.frame = ''; s.video = false; s.camError = '';
  lease();
}
// Extended Firmware's video, played here (core/player.ts). Otherwise the plugin sends single pictures (s.frame).
const vid = ref<HTMLVideoElement | null>(null);
let player: Player | null = null;
const events = {
  playing: () => { if (s.camOn) { s.video = true; s.frame = ''; s.camError = ''; } },
  failed: () => { s.video = false; bridge.post({ type: 'video_error' }); },   // the plugin sends pictures instead
  reset: () => bridge.post({ type: 'video_reset' }),
};
watch(vid, el => {
  player?.close();
  player = el ? new Player(el, events) : null;
  if (player) events.reset();   // a (re)attached player needs the current stream's init segment
});
let unlisten = () => {};
onMounted(() => { unlisten = bridge.onMessage(m => {
  if (m?.type !== 'video') return;
  if (typeof m.data === 'string') bridge.post({ type: 'video_ack' });   // the plugin's backpressure: taken, played or not
  if (!player) return;
  if (typeof m.init === 'string') { s.video = false; player.init(String(m.codec), m.init); }
  else if (typeof m.data === 'string') player.append(m.data, m.key === true);
}); });
onBeforeUnmount(() => { unlisten(); player?.close(); player = null; });
/** After an error: ask again from the start. */
function retry() { start(false); start(true); }
async function save() {
  const r = await run({ key: 'snapshot', label: t('act.snapshot'), cmd: 'snapshot' });
  if (r.ok) tracker.notify('success', t('ok.saved', { path: r.result }));
}
const fps = computed(() => props.config.fps ?? stored.value?.settings.camera_fps ?? 5);
watch(() => props.config.fps, n => { if (n && stored.value && n !== stored.value.settings.camera_fps) bridge.post({ type: 'camera_fps', value: n }); });
// A card scrolled out of view (or behind a maximised widget) is not streamed to: the lease says so.
const panel = ref<{ $el: Element }>();
watchInView(() => panel.value?.$el, seen => { s.camSeen = seen; lease(); });
// Snapmaker Cloud (Snapmaker Orca's read-only connection, or the account's) has no camera: the card says so and never starts one.
const ro = computed(() => remoteWhy.value);
const on = computed(() => s.camOn && !ro.value);
const live = computed(() => s.video || !!s.frame);
const alt = computed(() => t('cam.alt', { printer: printerName.value }));
const title = computed(() => (ro.value ? ro.value : !s.camOn ? t('cam.off') : s.camError ? t('cam.unavailable') : t('cam.starting')));
const text = computed(() => (ro.value ? undefined : !s.camOn ? (targetKnown.value ? undefined : t('cam.noTarget')) : s.camError ? t('cam.unavailableText') : undefined));

// bloodf Extended Firmware: a USB camera beside the internal one (/webcam2/), picked here only when both are there,
// and the picture's controls (camera_controls), behind a button, read when opened.
const cams = computed(() => s.status?.cameras ?? s.info?.cameras ?? ['internal']);
const camId = computed(() => s.status?.camera ?? 'internal');
const camOptions = computed(() => cams.value.map(id => ({ value: id, label: t(id === 'usb' ? 'cam.usb' : 'cam.internal') })));
async function pick(id: string | null) {
  if (!id || id === camId.value) return;
  const r = await run({ key: 'cam:pick', label: t('cam.pick'), cmd: 'select_camera', args: { camera: id } });
  if (r.ok && s.status) s.status = { ...s.status, camera: id };
}
interface Controls { available: boolean; exposure: number | null; gain: number | null; brightness: number | null; contrast: number | null;
  white_balance: number | null; flip: { horizontal: boolean | null; vertical: boolean | null }; ranges: Record<string, [number, number, number]>; presets: string[] }
const KEYS = ['brightness', 'contrast', 'exposure', 'gain', 'white_balance'] as const;
const CTL_LABEL = { brightness: 'cam.ctl.brightness', contrast: 'cam.ctl.contrast', exposure: 'cam.ctl.exposure', gain: 'cam.ctl.gain', white_balance: 'cam.ctl.white_balance' } as const;
const hasControls = computed(() => !!s.status?.camera_controls && !ro.value);
const ctlOpen = ref(false);
const ctl = ref<Controls | null>(null);
const ctlDraft = ref<Record<string, number | null>>({});
watch(() => [s.epoch, camId.value], () => { ctl.value = null; ctlDraft.value = {}; if (ctlOpen.value) void readControls(); });
async function readControls() {
  const r = await run({ key: 'cam:ctl', label: t('cam.controls'), cmd: 'camera_controls', args: { camera: camId.value } });
  if (r.ok) { ctl.value = r.result; ctlDraft.value = {}; }
}
function toggleControls() { ctlOpen.value = !ctlOpen.value; if (ctlOpen.value && !ctl.value) void readControls(); }
async function setControls(values: Record<string, unknown>) {
  const r = await run({ key: 'cam:ctl', label: t('cam.controls'), cmd: 'camera_controls', args: { camera: camId.value, values }, okText: t('ok.camControls') });
  if (r.ok) { ctl.value = r.result; ctlDraft.value = {}; }
}
const typed = computed(() => Object.fromEntries(Object.entries(ctlDraft.value).filter(([, v]) => typeof v === 'number')) as Record<string, number>);
const range = (k: string) => ctl.value?.ranges?.[k];
</script>
<template>
  <!-- The picture box keeps its 16:9 whatever the camera does, so turning it on does not move the page. The snapshot
       and on/off are the module's header; the rate is one of the widget's settings, and what it means is its (i). -->
  <OuiPanel ref="panel" :icon="camera" tone="sky" flush aria-labelledby="cam-h" :hint="t('cam.fpsHelp')" hint-id="cam-fps-help" :hint-label="t('cam.about')">
    <template #title><span id="cam-h">{{ t('cam.title') }}</span></template>
    <template #actions>
      <Button v-if="on && live" severity="secondary" text size="small" :aria-label="t('cam.save')" :title="t('cam.saveHint')" :loading="tracker.isBusy('snapshot')"
              data-focus-key="cam-save" data-test="cam-save" @click="save"><template #icon><OuiIcon :icon="download" :size="14" /></template></Button>
      <SelectButton v-if="cams.length > 1" :model-value="camId" :options="camOptions" option-label="label" option-value="value" :allow-empty="false" size="small"
                    :aria-label="t('cam.pick')" data-test="cam-pick" @update:model-value="pick" />
      <Button v-if="hasControls" severity="secondary" text size="small" :aria-label="t('cam.controls')" :title="t('cam.controls')" :aria-expanded="ctlOpen"
              aria-controls="cam-ctl" data-focus-key="cam-ctl" data-test="cam-ctl" @click="toggleControls"><template #icon><OuiIcon :icon="settings" :size="14" /></template></Button>
      <Button v-if="on" severity="secondary" size="small" :label="t('cam.stop')" data-focus-key="camera" data-test="camera" @click="start(false)">
        <template #icon><OuiIcon :icon="cameraOff" :size="14" /></template></Button>
      <OuiWidgetMaximize />
    </template>
    <!-- Every picture shown is acknowledged, so the plugin sends the next one. The camera's picture is shown whole.
         The <video> is there from the start (it must be, to play at all) and shows once it plays; until then a single
         picture, or what the camera is doing. A printer the page no longer hears from keeps its last picture, greyed and
         named as that, never as live. -->
    <OuiCamera fit="contain" :style="shape" :alt="alt" :state="on ? 'live' : 'off'" :title="title" :text="text" :data-stale="stale || undefined">
      <template #picture>
        <video ref="vid" class="oui-camera-picture" :class="{ 'cam-waiting': !s.video }" muted autoplay playsinline disablepictureinpicture
               data-test="cam-video" :aria-label="alt" :aria-hidden="!s.video || undefined"></video>
        <img v-if="!s.video && s.frame" class="oui-camera-picture" :src="s.frame" :alt="alt" draggable="false" @load="bridge.post({ type: 'frame_ack' })">
        <OuiEmpty v-else-if="!s.video" :state="s.camError ? 'error' : 'loading'" :icon="cameraOff" :title="title" :text="text">
          <template v-if="s.camError" #actions>
            <Button severity="secondary" :label="t('common.retry')" data-focus-key="cam-retry" data-test="cam-retry" @click="retry">
              <template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button>
          </template>
        </OuiEmpty>
      </template>
      <template #actions>
        <Button severity="secondary" :label="t('cam.start')" :disabled="!targetKnown || !!ro" data-focus-key="camera" data-test="camera" @click="start(true)">
          <template #icon><OuiIcon :icon="camera" :size="14" /></template></Button>
      </template>
      <template v-if="live" #overlay>
        <span v-if="stale" class="oui-chip" data-test="cam-last">{{ t('cam.last') }}</span>
        <!-- The video runs at the printer's own rate: no number is claimed for it. -->
        <template v-else><span class="oui-chip">{{ t('cam.live') }}</span><span v-if="!s.video" class="oui-chip oui-num">{{ t('cam.fpsOption', { n: fps }) }}</span></template>
      </template>
    </OuiCamera>
    <div v-if="hasControls && ctlOpen" id="cam-ctl" class="cam-ctl" role="group" :aria-label="t('cam.controls')" data-test="cam-controls">
      <p v-if="!ctl" class="oui-meta" role="status">{{ tracker.isBusy('cam:ctl') ? t('cam.ctlReading') : t('cam.ctlNone') }}</p>
      <p v-else-if="!ctl.available" class="oui-meta" role="status">{{ t('cam.ctlNone') }}</p>
      <template v-else>
        <div class="cam-ctl-row">
          <template v-for="k in KEYS" :key="k">
            <label v-if="ctl[k] != null" class="cam-ctl-field">
              <span class="oui-label">{{ t(CTL_LABEL[k]) }}</span>
              <InputNumber :model-value="ctlDraft[k] ?? ctl[k]" :min="range(k)?.[0]" :max="range(k)?.[1]" :step="range(k)?.[2] ?? 1" :use-grouping="false" size="small" fluid
                           @update:model-value="v => (ctlDraft = { ...ctlDraft, [k]: v })" />
            </label>
          </template>
        </div>
        <div class="cam-ctl-row">
          <Button severity="secondary" size="small" :label="t('common.apply')" :disabled="!Object.keys(typed).length" :loading="tracker.isBusy('cam:ctl')" @click="setControls(typed)" />
          <Button v-if="ctl.flip.horizontal != null" severity="secondary" size="small" :label="t('cam.flipH')" :aria-pressed="ctl.flip.horizontal" @click="setControls({ flip: { horizontal: !ctl.flip.horizontal } })" />
          <Button v-if="ctl.flip.vertical != null" severity="secondary" size="small" :label="t('cam.flipV')" :aria-pressed="ctl.flip.vertical" @click="setControls({ flip: { vertical: !ctl.flip.vertical } })" />
          <Button v-for="p in ctl.presets.filter(x => x !== 'default')" :key="p" severity="secondary" text size="small" :label="t(p === 'light_on' ? 'cam.presetOn' : 'cam.presetOff')" @click="setControls({ preset: p })" />
          <Button severity="secondary" text size="small" :label="t('cam.ctlReset')" @click="setControls({ preset: 'default' })" />
        </div>
      </template>
    </div>
  </OuiPanel>
</template>
<style>
.cam-ctl { display: grid; gap: var(--oui-s2); padding: var(--oui-s3) var(--oui-s4); border-top: 1px solid var(--oui-border); }
.cam-ctl-row { display: flex; flex-wrap: wrap; align-items: end; gap: var(--oui-s2); }
.cam-ctl-field { display: grid; gap: 2px; width: 104px; }
.oui-camera[data-stale] .oui-camera-picture { filter: grayscale(1); opacity: .6; }
/* Not display: none: WebKit may not decode a hidden video, and it must play to say it plays. */
.oui-camera > video.cam-waiting { position: absolute; inset: 0; opacity: 0; pointer-events: none; }
</style>

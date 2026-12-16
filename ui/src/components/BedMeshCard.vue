<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import { OuiIcon, OuiPanel, OuiWidgetMaximize } from '@orca-plugins/ui-foundation/src/components';
import { grid, refresh } from '@orca-plugins/ui-foundation/src/icons';
import { s } from '../app/store';
import { command } from '../core/bridge';
import { fmt, t } from '../core/i18n';

interface Mesh { points: number[][]; origin: [number, number]; size: [number, number]; profile?: string }

// Printable bounds from the Snapmaker U1 profile in OrcaSlicer, in printer millimetres.
const BED_X = 0.5, BED_Y = 1, BED_SIZE = 270;
const PLATE = [[0.025, 0], [0.975, 0], [1, 0.025], [1, 0.975],
  [0.975, 1], [0.025, 1], [0, 0.975], [0, 0.025]];

const COLORS = [[30, 134, 211], [43, 149, 123], [100, 147, 65], [176, 120, 55], [220, 65, 50]];
const ramp = `linear-gradient(90deg, ${COLORS.map(rgb => `rgb(${rgb.join(',')})`).join(',')})`;
function meshColor(level: number) {
  const index = Math.max(0, Math.min(1, level)) * (COLORS.length - 1);
  const start = Math.min(Math.floor(index), COLORS.length - 2);
  const blend = index - start;
  return `rgb(${COLORS[start].map((channel, i) => Math.round(channel + blend * (COLORS[start + 1][i] - channel))).join(',')})`;
}

const mesh = ref<Mesh | null>(null);
const loading = ref(false);
const error = ref(false);
const yaw = ref(0);
const pitch = ref(0.52);
let read = 0;
let stale = true;   // the mesh shown is not known to be current: read it when the Dashboard shows
const connected = computed(() => s.phase === 'connected' && s.info != null);

async function load() {
  if (!connected.value || loading.value) return;
  const id = ++read;
  loading.value = true;
  error.value = false;
  try {
    const result: Mesh | null = await command('bed_mesh', {}, s.info?.generation);
    if (id === read) mesh.value = result;
  } catch {
    if (id === read) {
      mesh.value = null;
      error.value = true;
      stale = true;   // tried again on the next return to the Dashboard
    }
  } finally {
    if (id === read) loading.value = false;
  }
}

// The mesh changes only with another printer or after a bed mesh was probed (a calibration or a print's start): read
// then, once the Dashboard shows, not on every return to it (U1-093).
function reload() {
  if (stale && s.tab === 'dash' && connected.value) { stale = false; void load(); }
}
watch([() => s.epoch, connected], () => {
  ++read;
  mesh.value = null;
  loading.value = false;
  error.value = false;
  stale = true;
  reload();
}, { immediate: true });
watch(() => s.status?.machine_state, (now, was) => { if (was === 'BED_LEVELING' && now !== was) { stale = true; reload(); } });
watch(() => s.tab, reload);

const surface = computed(() => {
  if (!mesh.value) return null;
  const { points, size, origin } = mesh.value;
  const width = points[0].length;
  const height = points.length;
  const values = points.flat();
  const min = Math.min(...values), max = Math.max(...values);
  const range = max - min;
  // Amplify millimetres by a fixed factor, with a cap for unusually uneven meshes.
  const zScale = Math.min(60 / BED_SIZE, range ? 0.07 / range : Infinity);
  const startX = (origin[0] - BED_X) / BED_SIZE;
  const startY = (origin[1] - BED_Y) / BED_SIZE;
  const meshW = size[0] / BED_SIZE, meshH = size[1] / BED_SIZE;
  const cos = Math.cos(yaw.value), sin = Math.sin(yaw.value);
  const cp = Math.cos(pitch.value), sp = Math.sin(pitch.value);
  function project(x: number, y: number, z: number) {
    const dx = x - 0.5;
    const dy = y - 0.5;
    const across = dx * cos - dy * sin;
    const away = dx * sin + dy * cos;
    // Orthographic projection after yaw and tilt, with the same scale on both screen axes.
    return { x: across * 100, y: (-away * sp - z * cp) * 100, depth: away * cp - z * sp };
  }
  // Split coarser cells for a smoother color surface, keeping every measured point.
  const steps = Math.max(width, height) <= 10 ? 3 : 1;
  const columns = (width - 1) * steps;
  const rows = (height - 1) * steps;
  const projected = Array.from({ length: rows + 1 }, (_, row) =>
    Array.from({ length: columns + 1 }, (_, column) => {
      const x = Math.floor(column / steps), y = Math.floor(row / steps);
      const u = (column % steps) / steps, v = (row % steps) / steps;
      const nextX = Math.min(x + 1, width - 1);
      const nextY = Math.min(y + 1, height - 1);
      const near = points[y][x] * (1 - u) + points[y][nextX] * u;
      const far = points[nextY][x] * (1 - u) + points[nextY][nextX] * u;
      const value = near * (1 - v) + far * v;
      const px = startX + meshW * column / columns;
      const py = startY + meshH * row / rows;
      return { ...project(px, py, (value - min) * zScale + 0.005), value };
    }));
  const xy = (p: { x: number; y: number }) => `${p.x},${p.y}`;
  const base = (x: number, y: number) => xy(project(x, y, 0));
  const outline = (vertices: number[][]) => `M${vertices.map(([x, y]) => base(x, y)).join(' ')}Z`;
  const plate = outline(PLATE);
  const rim = outline(PLATE.map(([x, y]) => [0.025 + 0.95 * x, 0.025 + 0.95 * y]));
  const guides = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9].map(v =>
    `M${base(v, 0.025)}L${base(v, 0.975)}M${base(0.025, v)}L${base(0.975, v)}`).join('');
  const front = project(0.5, -0.035, 0);
  const corners = [[startX, startY], [startX + meshW, startY],
    [startX + meshW, startY + meshH], [startX, startY + meshH]];
  const footprint = outline(corners);
  const dots = points.flatMap((row, y) => row.map((_, x) => projected[y * steps][x * steps]));
  const faces = [];
  for (let y = 0; y < rows; y++) {
    for (let x = 0; x < columns; x++) {
      const corners = [projected[y][x], projected[y][x + 1], projected[y + 1][x + 1], projected[y + 1][x]];
      const level = range ? corners.reduce((sum, p) => sum + (p.value - min) / range, 0) / 4 : 0.5;
      faces.push({
        id: y * columns + x,
        depth: corners.reduce((sum, p) => sum + p.depth, 0),
        points: corners.map(xy).join(' '),
        fill: meshColor(level),
      });
    }
  }
  return { min, max, range, columns: width, rows: height, plate, rim, guides, front, footprint, dots, faces: faces.sort((a, b) => b.depth - a.depth) };
});

const signed = (z: number) => (z >= 0 ? '+' : '') + fmt.number(z, 3);

function rotate(dx: number, dy: number) {
  yaw.value = (yaw.value + dx) % (2 * Math.PI);
  pitch.value = Math.max(0.32, Math.min(0.64, pitch.value + dy));
}

let drag: { id: number; x: number; y: number } | null = null;
function start(event: PointerEvent) {
  if (drag || event.button !== 0) return;
  (event.currentTarget as SVGSVGElement).setPointerCapture(event.pointerId);
  drag = { id: event.pointerId, x: event.clientX, y: event.clientY };
}
function move(event: PointerEvent) {
  if (drag?.id !== event.pointerId) return;
  rotate((event.clientX - drag.x) * 0.018, (event.clientY - drag.y) * 0.018);
  drag.x = event.clientX;
  drag.y = event.clientY;
}
function stop(event: PointerEvent) {
  if (drag?.id === event.pointerId) drag = null;
}
</script>

<template>
  <OuiPanel :icon="grid" :title="t('cal.bed_mesh')" flush data-test="bed-mesh">
    <template #actions>
      <Button size="small" severity="secondary" text :aria-label="t('common.refresh')" :aria-busy="loading"
              :disabled="!connected || loading" data-test="bed-mesh-refresh" @click="load">
        <template #icon><OuiIcon :icon="refresh" :size="14" /></template>
      </Button>
      <OuiWidgetMaximize />
    </template>
    <figure v-if="surface" class="u1-mesh">
      <div class="u1-mesh-stats">
        <div>
          <div>{{ surface.columns }} × {{ surface.rows }}<template v-if="mesh?.profile"> · {{ mesh.profile }}</template></div>
          <div>{{ t('mesh.min') }} <b>{{ signed(surface.min) }}</b> · {{ t('mesh.max') }} <b>{{ signed(surface.max) }}</b></div>
        </div>
        <div class="u1-mesh-span">{{ t('mesh.span') }}<strong>{{ fmt.number(surface.range, 3) }} <small>mm</small></strong></div>
      </div>
      <svg class="u1-mesh-plot" viewBox="-76 -51 152 97" tabindex="0" :aria-label="t('mesh.rotate')"
           data-test="bed-mesh-plot" @pointerdown="start" @pointermove="move" @lostpointercapture="stop"
           @keydown.left.prevent="rotate(-0.15, 0)" @keydown.right.prevent="rotate(0.15, 0)"
           @keydown.up.prevent="rotate(0, -0.15)" @keydown.down.prevent="rotate(0, 0.15)">
        <path class="u1-mesh-base" :d="surface.plate" data-test="bed-mesh-plate" />
        <path class="u1-mesh-rim" :d="surface.rim" />
        <path class="u1-mesh-guides" :d="surface.guides" />
        <path class="u1-mesh-footprint" :d="surface.footprint" />
        <polygon v-for="face in surface.faces" :key="face.id" :points="face.points" :fill="face.fill" />
        <circle v-for="(dot, i) in surface.dots" :key="i" :cx="dot.x" :cy="dot.y" r=".65" class="u1-mesh-point">
          <title>{{ signed(dot.value) }} mm</title>
        </circle>
        <text class="u1-mesh-front" :x="surface.front.x" :y="surface.front.y + 5">{{ t('mesh.front') }}</text>
      </svg>
      <figcaption class="u1-mesh-range oui-meta" :title="t('mesh.rotate')">
        <span>{{ t('mesh.lower') }}</span>
        <span class="u1-mesh-scale" :style="{ background: surface.min === surface.max ? meshColor(0.5) : ramp }" aria-hidden="true" />
        <span>{{ t('mesh.higher') }}</span>
      </figcaption>
    </figure>
    <p v-else-if="!loading" class="u1-mesh-message oui-meta" role="status">
      {{ error ? t('mesh.error') : !connected ? t('fw.connecting') : t('mesh.empty') }}
    </p>
  </OuiPanel>
</template>

<style scoped>
.u1-mesh { margin: 0; height: 100%; display: grid; grid-template-rows: auto minmax(0, 1fr) auto; background: radial-gradient(ellipse at 50% 38%, var(--oui-surface), var(--oui-inset) 85%); color: var(--oui-muted); }
.u1-mesh-stats { display: flex; justify-content: space-between; align-items: start; gap: 5px; padding: 6px 9px 0; font-size: 11px; font-variant-numeric: tabular-nums; }
.u1-mesh-stats > div:first-child { min-width: 0; }
.u1-mesh-stats > div:first-child > div:first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.u1-mesh-stats b { color: var(--oui-text); }
.u1-mesh-span { text-align: right; text-transform: uppercase; }
.u1-mesh-span strong { display: block; color: var(--oui-text); font-size: 23px; line-height: 1; }
.u1-mesh-span small { font-size: 11px; color: var(--oui-muted); text-transform: none; }
.u1-mesh-plot { display: block; width: 100%; height: 100%; touch-action: none; -webkit-user-select: none; user-select: none; cursor: grab; }
.u1-mesh-plot:active { cursor: grabbing; }
.u1-mesh-plot polygon { stroke: #181f26; stroke-opacity: .38; stroke-width: .32; }
.u1-mesh-base { fill: #32373e; stroke: #565e67; stroke-width: .45; }
.u1-mesh-rim, .u1-mesh-guides { fill: none; stroke: #77808c; opacity: .31; stroke-width: .34; }
.u1-mesh-footprint { fill: none; stroke: #459cce; stroke-width: .42; stroke-dasharray: 1.6 1.2; }
.u1-mesh-point { fill: #f0f3f5; }
.u1-mesh-front { fill: var(--oui-muted); font-size: 3.6px; letter-spacing: .3px; text-anchor: middle; text-transform: uppercase; }
.u1-mesh-range { display: flex; align-items: center; gap: 5px; padding: 3px 9px 7px; justify-self: end; width: min(100%, 190px); font-size: 10px; white-space: nowrap; font-variant-numeric: tabular-nums; }
.u1-mesh-scale { flex: 1; min-width: 8px; height: 5px; border-radius: 4px; }
.u1-mesh-message { margin: 0; padding: var(--oui-s2); }
.oui-dash-grid[data-narrow] .u1-mesh { height: 220px; }
</style>

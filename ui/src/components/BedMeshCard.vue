<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Button from 'primevue/button';
import { OuiIcon, OuiPanel, OuiWidgetMaximize } from '@orca-plugins/ui-foundation/src/components';
import { grid, refresh } from '@orca-plugins/ui-foundation/src/icons';
import { s } from '../app/store';
import { command } from '../core/bridge';
import { fmt, t } from '../core/i18n';

interface Mesh { points: number[][]; origin: [number, number]; size: [number, number] }

// Printable bounds from the Snapmaker U1 profile in OrcaSlicer, in printer millimetres.
const BED_X = 0.5, BED_Y = 1, BED_SIZE = 270;
const PLATE = [[0.025, 0], [0.975, 0], [1, 0.025], [1, 0.975],
  [0.975, 1], [0.025, 1], [0, 0.975], [0, 0.025]];

const COLORS = [[61, 105, 203], [70, 159, 202], [132, 193, 174], [234, 181, 109], [216, 101, 75]];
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
const yaw = ref(-0.63);
const pitch = ref(0.68);
let read = 0;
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
    }
  } finally {
    if (id === read) loading.value = false;
  }
}

watch([() => s.epoch, connected, () => s.tab], () => {
  ++read;
  mesh.value = null;
  loading.value = false;
  error.value = false;
  if (s.tab === 'dash') void load();
}, { immediate: true });

const surface = computed(() => {
  if (!mesh.value) return null;
  const { points, size, origin } = mesh.value;
  const width = points[0].length;
  const height = points.length;
  const values = points.flat();
  const min = Math.min(...values), max = Math.max(...values);
  const range = max - min;
  // Amplify millimetres by a fixed factor, with a cap for unusually uneven meshes.
  const zScale = Math.min(42 / BED_SIZE, range ? 0.08 / range : Infinity);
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
    return { x: across * 100, y: (-away * sp - z * cp) * 100, depth: away * cp - z * sp };
  }
  // Split coarser cells for a smoother color surface, keeping every measured point.
  const steps = Math.max(width, height) <= 16 ? 2 : 1;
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
      return { ...project(px, py, (value - min - range / 2) * zScale), value };
    }));
  const floor = -range * zScale / 2 - 0.005;
  const xy = (p: { x: number; y: number }) => `${p.x},${p.y}`;
  const base = (x: number, y: number) => xy(project(x, y, floor));
  const plateTop = PLATE.map(([x, y]) => project(x, y, floor));
  const plateBottom = PLATE.map(([x, y]) => project(x, y, floor - 0.025));
  const sides = plateTop.map((top, i) => {
    const next = (i + 1) % plateTop.length;
    return [top, plateTop[next], plateBottom[next], plateBottom[i]];
  }).filter(([a, b]) => b.x > a.x);
  const outline = (vertices: typeof plateTop) => `M${vertices.map(xy).join(' ')}Z`;
  const plate = outline(plateTop);
  const rim = outline(PLATE.map(([x, y]) => project(0.025 + 0.95 * x, 0.025 + 0.95 * y, floor)));
  const guides = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9].map(v =>
    `M${base(v, 0.025)}L${base(v, 0.975)}M${base(0.025, v)}L${base(0.975, v)}`).join('');
  const axes = [
    { label: 'X', end: project(1.08, 0, floor) },
    { label: 'Y', end: project(0, 1.08, floor) },
    { label: 'Z', end: project(0, 0, floor + 0.14) },
  ].map(axis => ({ ...axis, line: `M${base(0, 0)}L${xy(axis.end)}` }));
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
  return { min, max, plate, rim, sides: sides.map(outline), guides, axes, faces: faces.sort((a, b) => b.depth - a.depth) };
});

function rotate(dx: number, dy: number) {
  yaw.value = (yaw.value + dx) % (2 * Math.PI);
  pitch.value = Math.max(0.15, Math.min(1.5, pitch.value + dy));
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
      <svg class="u1-mesh-plot" viewBox="-78 -85 156 164" tabindex="0" :aria-label="t('mesh.rotate')"
           data-test="bed-mesh-plot" @pointerdown="start" @pointermove="move" @lostpointercapture="stop"
           @keydown.left.prevent="rotate(-0.15, 0)" @keydown.right.prevent="rotate(0.15, 0)"
           @keydown.up.prevent="rotate(0, -0.15)" @keydown.down.prevent="rotate(0, 0.15)">
        <path v-for="side in surface.sides" :key="side" class="u1-mesh-edge" :d="side" />
        <path class="u1-mesh-base" :d="surface.plate" data-test="bed-mesh-plate" />
        <path class="u1-mesh-rim" :d="surface.rim" />
        <path class="u1-mesh-guides" :d="surface.guides" />
        <path v-for="axis in surface.axes" :key="axis.label" class="u1-mesh-axis" :d="axis.line" />
        <polygon v-for="face in surface.faces" :key="face.id" :points="face.points" :fill="face.fill" />
        <text v-for="axis in surface.axes" class="u1-mesh-axis-label" :key="axis.label" :x="axis.end.x" :y="axis.end.y - 2">{{ axis.label }}</text>
      </svg>
      <figcaption class="u1-mesh-range oui-meta" :title="t('mesh.rotate')">
        <span>{{ fmt.number(surface.min, 3) }}</span>
        <span class="u1-mesh-scale" :style="{ background: surface.min === surface.max ? meshColor(0.5) : ramp }" aria-hidden="true" />
        <span>{{ fmt.number(surface.max, 3) }} mm</span>
      </figcaption>
    </figure>
    <p v-else-if="!loading" class="u1-mesh-message oui-meta" role="status">
      {{ error ? t('mesh.error') : !connected ? t('fw.connecting') : t('mesh.empty') }}
    </p>
  </OuiPanel>
</template>

<style scoped>
.u1-mesh { margin: 0; height: 100%; display: grid; grid-template-rows: minmax(0, 1fr) auto; }
.u1-mesh-plot { display: block; width: 100%; height: 100%; touch-action: none; -webkit-user-select: none; user-select: none; background: radial-gradient(ellipse at 50% 38%, var(--oui-surface), var(--oui-inset) 85%); cursor: grab; }
.u1-mesh-plot:active { cursor: grabbing; }
.u1-mesh-plot polygon { stroke: #121e34; stroke-opacity: .16; stroke-width: .35; }
.u1-mesh-edge { fill: #10161d; stroke: #10161d; stroke-width: .4; }
.u1-mesh-base { fill: #303944; stroke: #8995a1; stroke-width: .55; }
.u1-mesh-rim { fill: none; stroke: #9ba9b6; opacity: .62; stroke-width: .35; }
.u1-mesh-guides { fill: none; stroke: #bac8d5; opacity: .24; stroke-width: .32; }
.u1-mesh-axis { fill: none; stroke: currentColor; opacity: .45; stroke-width: .65; }
.u1-mesh-plot text { fill: currentColor; font-size: 6px; font-weight: 600; text-anchor: middle; paint-order: stroke; stroke: var(--oui-surface); stroke-width: 1.5px; }
.u1-mesh-range { display: flex; align-items: center; gap: var(--oui-s1); padding: var(--oui-s1) var(--oui-s2); font-variant-numeric: tabular-nums; }
.u1-mesh-scale { flex: 1; min-width: 8px; height: 5px; border-radius: 4px; }
.u1-mesh-message { margin: 0; padding: var(--oui-s2); }
.oui-dash-grid[data-narrow] .u1-mesh { height: 200px; }
</style>

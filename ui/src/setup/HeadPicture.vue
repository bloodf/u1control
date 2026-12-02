<script setup lang="ts">
// A U1 toolhead, drawn for U1 Control (an original illustration, not a photo): the dark head with its tube on top,
// the front plate (the head number is in the text under it), and the filament strand coming out of the nozzle in the mapped spool's colour.
defineProps<{ strand?: string | null }>();
</script>

<template>
  <svg class="hp" viewBox="0 0 80 120" aria-hidden="true">
    <path class="hp-tube" d="M40 2v14" />
    <rect class="hp-cap" x="31" y="12" width="18" height="10" rx="3" />
    <rect class="hp-body" x="16" y="20" width="48" height="58" rx="8" />
    <rect class="hp-plate" x="23" y="28" width="34" height="30" rx="4" />
    <circle class="hp-fan" cx="40" cy="43" r="9" />
    <circle class="hp-hub" cx="40" cy="43" r="2.5" />
    <rect class="hp-band" x="16" y="62" width="48" height="10" />
    <path class="hp-nozzle" d="M33 78h14l-4 9h-6z" />
    <path class="hp-strand" :data-empty="strand ? undefined : true" :style="strand ? { stroke: strand } : undefined" d="M40 88v28" />
  </svg>
</template>

<style>
/* The head's own colours as tokens: a dark device, a shade lighter with an edge on a dark page so it never sinks into the
   surface. The band is the U1's yellow in both themes. */
.hp { display: block; width: 72px; height: 108px;
  --hp-body: #24242a; --hp-cap: #3a3a40; --hp-plate: #303037; --hp-edge: #45454d; --hp-band: #f2c94c; --hp-nozzle: #b9bbc3; }
.orca-dark .hp { --hp-body: #2e2e35; --hp-cap: #45454d; --hp-plate: #3a3a42; --hp-edge: #5c5c66; }
.hp-tube { stroke: color-mix(in srgb, var(--oui-text) 35%, transparent); stroke-width: 3; stroke-linecap: round; fill: none; }
.hp-cap { fill: var(--hp-cap); }
.hp-body { fill: var(--hp-body); stroke: var(--hp-edge); stroke-width: 1.5; }
.hp-plate { fill: var(--hp-plate); }
.hp-fan { fill: none; stroke: var(--oui-muted); stroke-width: 2; }
.hp-hub { fill: var(--oui-muted); }
.hp-band { fill: var(--hp-band); }
.hp-nozzle { fill: var(--hp-nozzle); }
.hp-strand { stroke-width: 3; stroke-linecap: round; fill: none; }
.hp-strand[data-empty] { stroke: var(--oui-border); stroke-dasharray: 2 4; }
</style>

import { onBeforeUnmount, onMounted, type Ref } from 'vue';

/**
 * One scroll owner per view: a box that scrolls inside (a long list) gets at most what is left of the window under its
 * top and above the page's bottom padding, so the page itself never scrolls around it. A fixed estimate of the bars
 * above it (100vh - N px) was wrong as soon as anything above it wrapped (a narrow window, a banner, a longer language).
 * Measured again when the window, the page or the box changes size (a tab shown, a banner closed).
 * A window too short to leave `min` px: the box takes its content's height and the page scrolls instead, unless
 * bounded() (a virtual list needs its own scroller: then it keeps `min`; ponytail: a scroll in a scroll there).
 */
export function useFill(target: Ref<HTMLElement | { $el: HTMLElement } | null | undefined>, min = 320, bounded = () => false): void {
  const el = (): HTMLElement | null => { const v = target.value; return v ? (v instanceof HTMLElement ? v : v.$el) : null; };
  const fit = () => {
    const box = el();
    if (!box || !box.offsetParent) return;   // a hidden tab: measured when it shows (the observer sees it grow)
    box.style.maxHeight = '';
    const page = box.closest('main') ?? document.body;
    const pad = parseFloat(getComputedStyle(page).paddingBottom) || 0;
    const top = box.getBoundingClientRect().top + scrollY;
    const room = Math.floor(innerHeight - top - pad);
    box.style.maxHeight = room >= min ? room + 'px' : bounded() ? min + 'px' : 'none';
  };
  let seen: ResizeObserver | undefined;
  let frame = 0;
  const later = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(fit); };
  onMounted(() => {
    addEventListener('resize', later);
    seen = new ResizeObserver(later);
    seen.observe(document.body);
    const box = el(); if (box) seen.observe(box);
    fit();
  });
  onBeforeUnmount(() => { removeEventListener('resize', later); seen?.disconnect(); cancelAnimationFrame(frame); });
}

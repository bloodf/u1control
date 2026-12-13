import { ref } from 'vue';

/** PrimeVue switches and selects keep their own copy of the picked value and only redraw from `model-value` when it
 *  changes. A one-way bound control whose change is refused, fails or is cancelled keeps the bound value, so it would
 *  keep showing the pick: bind `key` as the control's `:key` and call `snap()` then, which redraws it from the
 *  plugin's value (U1-014). */
export function useSnapBack() {
  const key = ref(0);
  const snap = (): void => { key.value++; };
  return { key, snap };
}

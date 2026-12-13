import { nextTick, ref } from 'vue';

/** PrimeVue switches and selects keep their own copy of the picked value and only redraw from `model-value` when it
 *  changes. A one-way bound control whose change is refused, fails or is cancelled keeps the bound value, so it would
 *  keep showing the pick: bind `key` as the control's `:key` and call `snap()` then, which redraws it from the
 *  plugin's value. Focus goes back to the redrawn control when it has a fixed id (`input-id` / `label-id`). */
export function useSnapBack() {
  const key = ref(0);
  async function snap(): Promise<void> {
    const id = (document.activeElement as HTMLElement | null)?.id;
    key.value++;
    await nextTick();
    if (id) document.getElementById(id)?.focus();
  }
  return { key, snap };
}

<script setup lang="ts">
// One printer's files: the shared OuiFileBrowser over useFileBackend, which reads, shows a failed read with its way out,
// runs a move or delete and reads again. This component gives the storage (the plugin's Moonraker file commands, with the
// printer's own paths as ids: "gcodes/sub/a.gcode") and what the page adds: print and save a file, on its details and its
// context menu. Naming (a new folder, a rename) is typed in the browser itself; moving and deleting a folder are the
// browser's too (its context menus, and the buttons beside the path). FilesView makes a new one for every printer.
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import { fuzzyFilter, OuiFileBrowser, OuiHint, OuiIcon, useFileBackend, type OuiFile, type OuiFileBackend, type OuiFileBrowserLabels, type OuiFileMenuItem } from '@orca-plugins/ui-foundation/src/components';
import { download as downloadIcon, folderMove, printer, rename, trash } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { cancelDialog, dialog } from '../core/dialog';
import { s, run, tracker, lanOnly, guidedWhy, printFile } from '../app/store';
import { newFolder, watchThumb } from '../app/thumbs';
import { t, tn, fmt } from '../core/i18n';
import { fileKind, folderTree, rootOf } from '../core/logic';

/** A file as the printer listed it. Its texts, kind, picture and facts are added where it is shown, in the page's language. */
interface Listed extends OuiFile { revision?: string; time?: number; weight?: number | null; rel?: string }
const sameVersion = (a: Listed, b: Listed) => a.revision === b.revision && a.size === b.size && a.modified === b.modified
  && a.time === b.time && a.weight === b.weight && a.rel === b.rel;
// The U1 serves its camera folder read only (Moonraker answers 405 to a delete there): its files can only be saved.
const READ_ONLY = ['camera'];
const rootLabel = (r: string) => (r === 'gcodes' ? t('files.root.gcodes') : t('tl.title'));
const nameOf = (id: string) => id.slice(id.lastIndexOf('/') + 1);
// This browser belongs to one connection. A batch may still be awaiting an answer when the browser is gone.
const epoch = s.epoch, generation = s.info?.generation;
let mounted = true;
const current = () => mounted && epoch === s.epoch && generation !== undefined && generation === s.info?.generation;
const command = (cmd: string, args: Record<string, unknown>) => bridge.command(cmd, args, generation);
// Explain a known refusal here. The service checks the printer again before changing anything.
const activeJob = computed(() => {
  const st = s.status;
  if (!st || !['printing', 'paused'].includes(st.state) || typeof st.filename !== 'string') return '';
  const path = st.filename.trim().toLowerCase().replaceAll('\\', '/');
  const root = path.startsWith('/') ? path.indexOf('/gcodes/') : -1;
  const rel = root >= 0 ? path.slice(root + '/gcodes/'.length) : path.replace(/^\/?(gcodes\/)?/, '');
  return rel ? `gcodes/${rel}` : '';
});
function inUse(id: string): boolean {
  const path = id.toLowerCase();
  return activeJob.value === path || activeJob.value.startsWith(path + '/');
}
async function change(o: Parameters<typeof run>[0]): ReturnType<typeof run> {
  if (!current()) return { ok: false, reason: 'busy' };
  if (typeof o.args?.path === 'string' && inUse(o.args.path)) {
    const error = t('files.inUseWhy');
    if (!o.quiet) tracker.notify('info', error);
    return { ok: false, reason: 'error', error };
  }
  const path = o.args?.path;
  const revision = typeof path === 'string' ? versions.value.get(path)?.revision : undefined;
  return run(revision ? { ...o, args: { ...o.args, revision } } : o);
}
const disk = ref('');
let gen = 0;   // the newest listing's turn in the picture queue (app/thumbs): pictures asked for an older one are dropped

// Several files: one command a file, in order. A file that fails says so itself (the tracker's message) and the rest
// still go; one message says how many were done. Rejects when any failed: the list is read again either way.
async function each(ids: string[], done: string, send: (id: string) => Promise<{ ok: boolean }>): Promise<void> {
  const reviewed = versions.value;
  let ok = 0;
  for (const id of ids) {
    if (!current()) return;
    if (!reviewed.has(id) || versions.value.get(id) !== reviewed.get(id)) break;
    if ((await send(id)).ok) ok++;
  }
  if (!current()) return;
  if (ok) tracker.notify('success', tn(done, ok));
  if (ok < ids.length) throw new Error(`${ok} of ${ids.length}`);
}
const backend: OuiFileBackend = {
  // ponytail: the plugin walks a root one folder at a time (cmd_folders, at most 200 folders a root); the open folder's
  // files are read beside it. One flat server.files.list a root would be a single request, but it leaves empty folders out.
  // A root that can't be walked is still listed: opening it says what is wrong.
  folders: async () => current() ? folderTree((await Promise.all(['gcodes', 'camera'].map(root => command('folders', { root }).then(l => (Array.isArray(l) ? l as string[] : [root]), () => [root])))).flat(), rootLabel, READ_ONLY) : [],
  async list(folder) {
    if (!current()) return [];   // the backend reloads after a batch, even one interrupted by a switch
    const mine = gen = newFolder();
    const r = await command('files', { path: folder }).catch(error => {
      if (current() && mine === gen) files.files = [];
      throw error;
    });
    if (!current() || mine !== gen || files.folder !== folder) return [];
    if (r?.path !== folder || !Array.isArray(r.files) || (r.dirs != null && !Array.isArray(r.dirs))) {
      files.files = [];
      throw new Error(t('files.loadFailed'));
    }
    disk.value = r.disk ? t('files.free', { size: fmt.bytes(r.disk.free) }) : '';
    // A path can address only one file. Collapse identical repeats, but never pick one of two different versions.
    const directories = new Set((r.dirs ?? []).map((d: { name: string }) => d?.name));
    const rows = new Map<string, Listed | null>();
    for (const e of r.files) {
      if (!e?.name || typeof e.name !== 'string' || e.name.startsWith('.') || /[\/\0]/.test(e.name)) continue;
      const id = `${folder}/${e.name}`;
      const row: Listed = { id, name: e.name, revision: e.revision, size: e.size ?? null, modified: e.modified ?? null, time: e.time ?? undefined, weight: e.weight ?? null, rel: e.thumb ?? undefined };
      const old = rows.get(id);
      if (directories.has(e.name) || old === null || (old && !sameVersion(old, row))) rows.set(id, null);
      else rows.set(id, row);
    }
    // A quiet refresh asks for the tree and files together. Withdraw obsolete rows as soon as we know,
    // even if the tree is still pending. Keep the same row (and its preview) only for the same version.
    const kept = (files.files as Listed[]).filter(old => {
      const row = rows.get(old.id);
      if (!row || !sameVersion(old, row)) return false;
      rows.set(old.id, old);
      return true;
    });
    const next = [...rows.values()].filter((f): f is Listed => !!f);
    if (next.length !== rows.size) tracker.notify('error', t('files.nameErr.taken'));
    if (kept.length !== files.files.length) {
      // During a write the editor is locked and a successful rename has already selected its new path.
      files.files = files.busy ? next : kept;
      await nextTick();   // the browser must see the removal before the new row at that path
    }
    return next;
  },
  // The browser asked first (its own confirmation, with the count and the names).
  remove: ids => each(ids, 'files.deleted', id => change({ key: `del:${id}`, label: t('act.delete'), cmd: 'delete', args: { path: id } })),
  move: (ids, to) => each(ids, 'files.moved', id => change({ key: `mv:${id}`, label: t('act.move'), cmd: 'move', args: { path: id, folder: to } })),
  // Typed in the browser: it checked the name, opens a new folder and follows a renamed one; a refusal is shown under the name.
  async createFolder(parent, name) {
    const path = `${parent}/${name}`;
    await quiet({ key: 'mkdir', label: t('act.mkdir'), cmd: 'mkdir', args: { path }, okText: t('ok.mkdir') });
    return path;
  },
  rename: async (id, name) => (await quiet({ key: `ren:${id}`, label: t('act.rename'), cmd: 'rename', args: { path: id, name }, okText: t('ok.rename') }))?.path ?? `${parentOf(id)}/${name}`,
  // The browser asked first (its own question, with what goes with the folder); a failure says why itself.
  async moveFolder(id, to) {
    const r = await change({ key: `mv:${id}`, label: t('act.move'), cmd: 'move', args: { path: id, folder: to }, okText: t('ok.move') });
    if (!r.ok) throw new Error(r.reason);
    return r.result?.path ?? `${to}/${nameOf(id)}`;
  },
  async removeFolder(id) { if (!(await change({ key: `del:${id}`, label: t('act.delete'), cmd: 'delete', args: { path: id, is_dir: true }, okText: t('ok.delete') })).ok) throw new Error(id); },
};
/** A command whose failure the name field shows (no toast): rejects with the printer's reason. */
async function quiet(o: Parameters<typeof run>[0]) {
  const r = await change({ ...o, quiet: true });
  if (!r.ok) throw new Error(r.reason === 'error' ? r.error ?? '' : t('msg.unknown', { action: o.label, seconds: 20 }));
  return r.result;
}
const parentOf = (id: string) => id.slice(0, Math.max(0, id.lastIndexOf('/')));
// A file that failed has already said why (each, above): nothing to add here.
const files = useFileBackend(backend, { folder: 'gcodes', onError: () => {} });
defineExpose({ reload: () => files.reload({ quiet: true }), disk, loading: computed(() => files.loading) });
const browser = ref<InstanceType<typeof OuiFileBrowser>>();
const wrap = ref<HTMLElement>();
let pointerId = 0;
const revoking = ref(false);
const versions = computed(() => new Map((files.files as Listed[]).map(f => [f.id, f])));
let menuFolder: string | undefined;
function rememberOrigin(event: Event) {
  if (event.type === 'pointerdown') pointerId = (event as PointerEvent).pointerId;
  const el = event.target as Element;
  if (el.closest('[role="menu"]')) return;
  menuFolder = el.closest<HTMLElement>('[data-folder]')?.dataset.folder
    ?? (el.closest('[data-test^="folder-"]') ? files.folder : undefined);
}
let printing: string | undefined;
// The shared print question outlives this component. Relinquish it as soon as the user answers it.
watch(() => dialog.visible, visible => { if (!visible) printing = undefined; }, { flush: 'sync' });

function keepFocus(tree = false) {
  const from = document.activeElement;
  if (!wrap.value?.contains(from) && !from?.closest('[data-dlg]')) return;
  const id = from?.closest<HTMLElement>('[data-file]')?.dataset.file;
  void nextTick(() => {
    if (s.tab !== 'files' || dialog.visible) return;
    const leaving = from === document.activeElement && from?.closest('[data-dlg], [role="menu"]');
    if (document.activeElement !== document.body && !leaving) return;
    const row = id && wrap.value?.querySelector<HTMLElement>(`[data-file="${CSS.escape(id)}"]`);
    const folder = wrap.value?.querySelector<HTMLElement>('[data-folder][aria-selected="true"]');
    ((tree && folder) || row || wrap.value?.querySelector<HTMLElement>('[data-file][aria-selected="true"]')
      || wrap.value?.querySelector<HTMLElement>('[data-file][tabindex="0"]')
      || folder
      || document.querySelector<HTMLElement>('[data-tab="files"]'))?.focus();
  });
}

const root = computed(() => rootOf(files.folder));
const filter = ref('');
// Read-only for a render closes a pending move/delete without turning a preview into a checked row.
function revoke(tree = false) {
  // A menu stays open when the window loses focus. Its captured ids are just as stale then.
  wrap.value?.querySelector('[role="menu"]')?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
  keepFocus(tree);
  if (files.busy || dialog.visible) return;
  // Removing a pressed row need not cancel its pointer. Stop its gesture before the path can reappear.
  const held = wrap.value?.querySelector('[data-file]:active, [data-folder]:active, [data-dragged]');
  held?.dispatchEvent(new PointerEvent('pointercancel', { bubbles: true, pointerId }));
  if (document.querySelector('[data-dlg="confirm"]')) {
    revoking.value = true;
    void nextTick(() => { revoking.value = false; });
  }
}
watch(() => files.folder, (_, previous) => {
  filter.value = '';
  if (!files.folders.some(f => f.id === previous)) revoke(true);
});
watch(() => files.folders, folders => {
  const focused = document.activeElement?.closest<HTMLElement>('[data-folder]')?.dataset.folder;
  if ([menuFolder, focused].some(id => id && !folders.some(f => f.id === id))) {
    menuFolder = undefined;
    revoke(true);
  }
});
watch(versions, (rows, before) => {
  const gone = (id: string) => before.has(id) && before.get(id) !== rows.get(id);
  if (printing && gone(printing)) { cancelDialog(['print-confirm']); keepFocus(); }
  const pressed = wrap.value?.querySelector<HTMLElement>('[data-file]:active')?.dataset.file;
  if (files.selected.some(gone) || (pressed && gone(pressed))) {
    files.selected = files.selected.filter(id => !gone(id));
    if (!menuFolder) revoke();
  }
});
// The filter is fuzzy (case, accents and separators do not matter; the letters in order): best match first, matches marked.
const ranked = computed(() => !!filter.value.trim());
// The kind tag only tells files apart in a folder that holds more than one kind (print files are all G-code).
const mixed = computed(() => new Set((files.files as Listed[]).map(f => fileKind(f.name))).size > 1);
const shown = computed<OuiFile[]>(() => {
  const found = ranked.value ? fuzzyFilter(files.files as Listed[], filter.value, f => f.name) : (files.files as Listed[]).map(item => ({ item, match: null }));
  return found.map(({ item: f, match }) => ({ match: match?.hits,
    id: f.id, name: f.name, size: f.size, sizeText: fmt.bytes(f.size) || undefined, modified: f.modified, modifiedText: f.modified ? fmt.dateTime(f.modified) : undefined,
    kind: inUse(f.id) ? t('files.inUse') : mixed.value ? fileKind(f.name) : undefined, thumb: f.thumb ?? null,
    facts: root.value === 'gcodes' ? [{ label: t('files.col.time'), value: f.time ? fmt.duration(f.time) : null }, { label: t('files.col.weight'), value: f.weight ? fmt.grams(f.weight) : null }] : [],
  }));
});
const labels = computed<OuiFileBrowserLabels>(() => ({
  folders: t('files.folders'), files: t('nav.files'), name: t('files.col.name'), size: t('files.col.size'), modified: t('files.col.modified'),
  selectAll: t('files.selectAll'), select: name => t('files.select', { name }), items: n => (filter.value.trim() ? t('files.showing', { shown: n, total: files.files.length }) : tn('files.count', n)), selected: n => tn('files.selected', n),
  clear: t('files.clear'), moveTo: t('files.moveToFolder'), remove: t('files.delete'), removeTitle: n => tn('files.deleteTitle', n), removeText: t('files.deleteText'),
  andMore: n => t('files.andMore', { n }), cancel: t('common.goBack'),
  empty: filter.value.trim() && files.files.length ? t('files.noMatch', { filter: filter.value.trim() }) : t('files.empty'), loading: t('files.loading'),
  nothingSelected: t('files.none'), nothingSelectedText: root.value === 'gcodes' ? t('files.noneHint') : undefined,
  loadFailed: t('files.loadFailed'), retry: t('common.retry'),
  newFolder: t('files.newFolder'), folderName: t('files.newName'), folderError: reason => t(`files.nameErr.${reason}` as const),
  rename: t('files.rename'), move: t('files.move'), moveTitle: () => t('files.moveToFolder'), removeFolderTitle: name => t('confirm.deleteDir.text', { name }), removeFolderText: t('files.deleteText'),
  listView: t('files.view.list'), gridView: t('files.view.grid'), refresh: t('common.refresh'),
}));

// A print file's preview is asked for only once its row is on screen (app/thumbs): the rows are the browser's, found by
// their data-file hook.
let unwatch: (() => void)[] = [];
function watchRows() {
  unwatch.forEach(stop => stop()); unwatch = [];
  if (!current() || root.value !== 'gcodes' || lanOnly.value) return;   // Snapmaker Cloud: no previews (the U1's web server)
  for (const f of files.files as Listed[]) {
    const el = f.rel && !f.thumb ? wrap.value?.querySelector(`[data-file="${CSS.escape(f.id)}"]`) : null;
    if (el) unwatch.push(watchThumb(el, gen, { path: f.id, thumb: f.rel }, src => { f.thumb = src; }));
  }
}
watch([() => files.files, () => files.loading, filter], () => void nextTick(watchRows), { flush: 'post' });
// The grid draws new elements for the same files: their pictures are watched again.
const onView = () => void nextTick(watchRows);
onBeforeUnmount(() => {
  mounted = false;
  if (printing) cancelDialog(['print-confirm']);
  keepFocus();
  unwatch.forEach(stop => stop());
});

// One rule for the Print button, the menu item and opening a file (double-click, Enter): the guided commands' (U1-059).
const printWhy = guidedWhy;
async function print(id: string) {
  if (!current() || !versions.value.has(id)) return;
  if (printWhy.value) { tracker.notify('info', printWhy.value); return; }
  printing = id;
  await printFile(t('act.print'), nameOf(id), id, versions.value.get(id)?.revision);
}
async function download(id: string) {
  if (!current() || !versions.value.has(id)) return;
  const r = await run({ key: `dl:${id}`, label: t('act.download'), cmd: 'download', args: { path: id }, timeoutMs: 120000 });
  if (r.ok) tracker.notify('success', t('ok.saved', { path: r.result }));
}
const onOpen = (id: string) => (root.value === 'gcodes' ? print(id) : lanOnly.value ? undefined : download(id));
// A file's (the selection's) context menu starts with what the page adds: print it, save it.
const fileMenu = (ids: string[]): OuiFileMenuItem[] => ids.length !== 1 ? [] : [
  ...(root.value === 'gcodes' ? [{ label: t('files.print'), icon: printer, disabled: !!printWhy.value, run: () => void print(ids[0]) }] : []),
  { label: t('files.save'), icon: downloadIcon, disabled: !!lanOnly.value, run: () => void download(ids[0]) }];
</script>
<template>
  <div ref="wrap" class="fv" data-test="files" data-scroll-ok @contextmenu.capture="rememberOrigin" @pointerdown.capture="rememberOrigin" @keydown.capture="rememberOrigin">
    <!-- The printer lists its files newest first; any column can still be sorted. -->
    <OuiFileBrowser ref="browser" v-bind="files.props" :readonly="revoking" :files="shown" :ranked="ranked" :labels="labels" :sort="{ key: 'modified', down: true }" :describedby="root === 'camera' ? 'files-ro' : undefined"
      :file-menu="fileMenu" view-key="u1control" v-on="files.on" @open="onOpen" @update:view="onView">
      <!-- The open folder itself: the tree shows where it is, these act on it. A file root is never renamed, moved or
           deleted, and a read-only folder says so once, here. -->
      <template #folder="{ folder }">
        <template v-if="folder?.readonly"><span id="files-ro" class="oui-chip">{{ t('files.readOnly') }}</span><OuiHint :label="t('files.readOnly')" :text="t('files.readOnlyWhy')" /></template>
        <template v-else-if="folder">
          <template v-if="folder.parent">
            <Button size="small" severity="secondary" text :aria-label="t('files.renameLabel', { name: folder.name })"
                    :disabled="inUse(folder.id)" :title="inUse(folder.id) ? t('files.inUseWhy') : t('files.renameLabel', { name: folder.name })" data-test="folder-rename" @click="browser?.rename(folder.id)"><template #icon><OuiIcon :icon="rename" :size="16" /></template></Button>
            <Button size="small" severity="secondary" text :aria-label="t('files.moveLabel', { name: folder.name })"
                    :disabled="inUse(folder.id)" :title="inUse(folder.id) ? t('files.inUseWhy') : t('files.moveLabel', { name: folder.name })" data-test="folder-move" @click="browser?.moveFolder(folder.id)"><template #icon><OuiIcon :icon="folderMove" :size="16" /></template></Button>
            <Button size="small" severity="danger" text :aria-label="t('files.deleteLabel', { name: folder.name })"
                    :disabled="inUse(folder.id)" :title="inUse(folder.id) ? t('files.inUseWhy') : t('files.deleteLabel', { name: folder.name })" data-test="folder-delete" @click="browser?.deleteFolder(folder.id)"><template #icon><OuiIcon :icon="trash" :size="16" /></template></Button>
          </template>
        </template>
      </template>
      <template #toolbar><InputText id="files-filter" v-model="filter" type="search" size="small" :placeholder="t('files.filter')" :aria-label="t('files.search')" class="fv-q" /></template>
      <template #actions="{ file }">
        <Button v-if="root === 'gcodes'" :label="t('files.print')" :aria-label="t('files.printLabel', { name: file.name })" :disabled="!!printWhy" :aria-describedby="printWhy ? 'heads-why' : undefined" data-test="file-print" @click="print(file.id)">
          <template #icon><OuiIcon :icon="printer" :size="14" /></template></Button>
        <Button severity="secondary" :label="t('files.save')" :aria-label="t('files.saveLabel', { name: file.name })" :loading="tracker.isBusy(`dl:${file.id}`)" :disabled="!!lanOnly" :title="lanOnly || undefined" data-test="file-save" @click="download(file.id)">
          <template #icon><OuiIcon :icon="downloadIcon" :size="14" /></template></Button>
        <Button v-if="root === 'gcodes'" severity="secondary" text :label="t('files.rename')" :aria-label="t('files.renameLabel', { name: file.name })"
                :disabled="inUse(file.id)" :title="inUse(file.id) ? t('files.inUseWhy') : undefined" data-test="file-rename" @click="browser?.rename(file.id)">
          <template #icon><OuiIcon :icon="rename" :size="14" /></template></Button>
      </template>
    </OuiFileBrowser>
  </div>
</template>
<style>
/* The browser fills the window under the bars and leaves the time-lapses' header in sight below it. */
.fv { --oui-files-height: clamp(360px, calc(100vh - 300px), 720px); min-width: 0; }
@supports (height: 100dvh) { .fv { --oui-files-height: clamp(360px, calc(100dvh - 300px), 720px); } }
/* Side by side (wide), the browser is a bounded box whose list scrolls on its own (data-scroll-ok), as a file manager's
   does. Stacked (the foundation puts the details under the list at 980 px and less), its panes would each scroll inside
   a box inside the scrolling page: there it takes its content's height and the page is the one scroller. */
@container oui-page (max-width: 1012px) { .fv .oui-files { height: auto; min-height: 0; } }
.fv-q { width: 220px; max-width: 100%; }
</style>

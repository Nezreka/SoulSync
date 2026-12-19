/**
 * A music library folder taken out on purpose (#2827, api/removed_root.py).
 *
 * Settings asks the moment a folder is removed, Tools lists the ones removed
 * before. Both go through reviewRemovedFolder: check the folder, show what
 * would change, and only on a confirm mark what's really gone as missing.
 * One job at a time on the server, polled through /status.
 */

export interface RemovedFolder {
  root: string;
  files: number;
  tracks: number;
  example?: string;
}

export interface RemovedFolderPreview {
  root: string;
  files: number;
  tracks: number;
  open_files: number;
  already_missing: number;
  still_there: number;
  unavailable_files: number;
  unavailable_tracks: number;
  copy_elsewhere_tracks: number;
  spare_records: number;
  twins_to_fold: number;
  lost_tracks: number;
  reacquire_tracks: number;
  released_tracks: number;
  redownload_deleted: boolean;
  examples: string[];
}

export interface RemovedFolderResult {
  root: string;
  checked: number;
  confirmed: number;
  still_there: number;
  repointed: number;
  folded: number;
  released: number;
  tracks_changed: number;
  wishlist_updates: number;
  stopped: boolean;
}

export interface RemovedFolderState {
  status: 'idle' | 'running' | 'done' | 'error';
  action: 'preview' | 'reconcile' | null;
  root: string | null;
  checked: number;
  total: number;
  result: (RemovedFolderPreview & RemovedFolderResult) | null;
  error: string | null;
}

const BASE = '/api/library/removed-folders';

function toast(message: string, type = 'info') {
  window.showToast?.(message, type);
}

const n = (count: number, one: string, many = `${one}s`) =>
  `${count.toLocaleString()} ${count === 1 ? one : many}`;

async function post(path: string, root: string): Promise<{ ok: boolean; error?: string }> {
  try {
    const response = await fetch(`${BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root }),
    });
    if (response.ok) return { ok: true };
    const data = (await response.json().catch(() => ({}))) as { error?: string };
    return { ok: false, error: data.error || `HTTP ${response.status}` };
  } catch {
    return { ok: false, error: 'network error' };
  }
}

export async function fetchRemovedFolders(): Promise<RemovedFolder[] | null> {
  try {
    const response = await fetch(BASE);
    if (!response.ok) return null;
    return ((await response.json()) as { folders?: RemovedFolder[] }).folders ?? [];
  } catch {
    return null;
  }
}

/** live records under a folder Settings is taking out, no disk read (0 on any doubt) */
export async function countUnderFolder(root: string): Promise<number> {
  try {
    const response = await fetch(`${BASE}/count?root=${encodeURIComponent(root)}`);
    if (!response.ok) return 0;
    return ((await response.json()) as { files?: number }).files || 0;
  } catch {
    return 0;
  }
}

export async function fetchRemovedFolderStatus(): Promise<RemovedFolderState | null> {
  try {
    const response = await fetch(`${BASE}/status`);
    if (!response.ok) return null;
    return (await response.json()) as RemovedFolderState;
  } catch {
    return null;
  }
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** start a job and wait for it to finish */
async function runJob(
  path: '/preview' | '/reconcile',
  root: string,
  onProgress?: (state: RemovedFolderState) => void,
): Promise<RemovedFolderState | null> {
  const started = await post(path, root);
  if (!started.ok) {
    toast(started.error || 'Could not start', 'error');
    return null;
  }
  for (;;) {
    await sleep(1000);
    const state = await fetchRemovedFolderStatus();
    if (!state) continue;
    onProgress?.(state);
    if (state.status === 'running') continue;
    if (state.status === 'error') {
      toast(`Failed: ${state.error || 'unknown error'}`, 'error');
      return null;
    }
    return state;
  }
}

/** what a reconcile would do, in words, for the confirm */
export function previewMessage(p: RemovedFolderPreview): string {
  const lines = [`${p.root} has ${n(p.open_files, 'file')} in your library.`, ''];
  if (p.still_there) {
    lines.push(`${n(p.still_there, 'file is', 'files are')} still there and stay as they are.`);
  }
  lines.push(`${n(p.unavailable_files, "file can't", "files can't")} be found anywhere.`);
  if (p.copy_elsewhere_tracks) {
    const joined = p.twins_to_fold
      ? ` (${n(p.twins_to_fold, 'is', 'are')} joined to that copy)`
      : '';
    lines.push(
      `${n(p.copy_elsewhere_tracks, 'song has', 'songs have')} a copy in your other libraries${joined}.`,
    );
  }
  if (p.reacquire_tracks) {
    lines.push(`${n(p.reacquire_tracks, 'wanted song')} will be looked for again.`);
  }
  if (p.released_tracks) {
    lines.push(
      `${n(p.released_tracks, 'wanted song')} won't be downloaded again (Download again when deleted outside SoulSync is off).`,
    );
  }
  lines.push(
    '',
    'Each file is checked again first, and only the ones that are gone are marked missing. No file is deleted, and playlists, history and monitoring stay.',
  );
  return lines.join('\n');
}

function resultMessage(r: RemovedFolderResult): string {
  const parts = [`${n(r.confirmed, 'file')} marked missing`];
  if (r.folded) parts.push(`${n(r.folded, 'joined', 'joined')} to a copy you have`);
  if (r.repointed) parts.push(`${n(r.repointed, 'found', 'found')} somewhere else`);
  if (r.still_there) parts.push(`${n(r.still_there, 'still there', 'still there')}`);
  return `${r.stopped ? 'Stopped' : 'Done'}: ${parts.join(', ')}`;
}

/**
 * Check a removed folder, show what would change, and reconcile it if the
 * person says so. Returns what the reconcile did, or null when nothing ran.
 */
export async function reviewRemovedFolder(
  root: string,
  onProgress?: (state: RemovedFolderState) => void,
): Promise<RemovedFolderResult | null> {
  toast(`Checking ${root}`);
  const checked = await runJob('/preview', root, onProgress);
  const preview = checked?.result;
  if (!preview) return null;
  if (!preview.unavailable_files) {
    toast(`Every file under ${root} is still there. Nothing to change.`, 'success');
    return null;
  }
  const ok = await window.showConfirmDialog?.({
    title: 'Removed library folder',
    message: previewMessage(preview),
    confirmText: `Mark ${n(preview.unavailable_files, 'file')} missing`,
    cancelText: 'Keep as is',
    destructive: true,
  });
  if (!ok) return null;
  const done = await runJob('/reconcile', root, onProgress);
  const result = done?.result ?? null;
  if (result) toast(resultMessage(result), 'success');
  return result;
}

/**
 * Settings: a folder was just taken out of the list. When the library has
 * records under it, ask whether to keep them or check the folder. `save`
 * saves the removal first: the server never checks a folder still in Settings.
 */
export async function offerRemovedFolder(root: string, save: () => Promise<boolean>) {
  const path = root.trim();
  if (!path) return;
  const files = await countUnderFolder(path);
  if (!files) return;
  const check = await window.showConfirmDialog?.({
    title: 'Removed library folder',
    message:
      `${n(files, 'file')} in your library ${files === 1 ? 'is' : 'are'} under ${path}.\n\n` +
      "Took it out on purpose? Check the folder and mark the files that are gone as missing. If it's only unplugged for now, keep them as they are. You can do this later from Tools > Removed Library Folders.",
    confirmText: 'Check folder',
    cancelText: 'Keep as is',
  });
  if (!check) return;
  if (!(await save())) {
    toast('Settings could not be saved, so the folder was not checked', 'error');
    return;
  }
  await reviewRemovedFolder(path);
}

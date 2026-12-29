/**
 * A music library folder taken out on purpose (#2827, api/removed_root.py).
 *
 * Settings asks the moment a folder is removed, Tools lists the ones removed
 * before. Both go through reviewRemovedFolder: check the folder, show what
 * would change, and only on a confirm mark what's really gone as missing.
 * One job at a time on the server, polled through /status.
 */

import { t as i18nT } from '@/i18n';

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
    return {
      ok: false,
      error: i18nT('tools.removedFoldersApi.networkError', { defaultValue: 'network error' }),
    };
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
    toast(
      started.error ||
        i18nT('tools.removedFoldersApi.couldNotStart', { defaultValue: 'Could not start' }),
      'error',
    );
    return null;
  }
  for (;;) {
    await sleep(1000);
    const state = await fetchRemovedFolderStatus();
    if (!state) continue;
    onProgress?.(state);
    if (state.status === 'running') continue;
    if (state.status === 'error') {
      const error =
        state.error ||
        i18nT('tools.removedFoldersApi.unknownError', { defaultValue: 'unknown error' });
      toast(
        i18nT('tools.removedFoldersApi.failed', { error, defaultValue: 'Failed: {{error}}' }),
        'error',
      );
      return null;
    }
    return state;
  }
}

/** what a reconcile would do, in words, for the confirm */
export function previewMessage(p: RemovedFolderPreview): string {
  const openFiles = i18nT('tools.removedFoldersApi.count.files', {
    count: p.open_files,
    formatted: p.open_files.toLocaleString(),
    defaultValue_one: '{{formatted}} file',
    defaultValue_other: '{{formatted}} files',
  });
  const lines = [
    i18nT('tools.removedFoldersApi.preview.head', {
      root: p.root,
      files: openFiles,
      defaultValue: '{{root}} has {{files}} in your library.',
    }),
    '',
  ];
  if (p.still_there) {
    lines.push(
      i18nT('tools.removedFoldersApi.preview.stillThere', {
        count: p.still_there,
        formatted: p.still_there.toLocaleString(),
        defaultValue_one: '{{formatted}} file is still there and stay as they are.',
        defaultValue_other: '{{formatted}} files are still there and stay as they are.',
      }),
    );
  }
  lines.push(
    i18nT('tools.removedFoldersApi.preview.unavailable', {
      count: p.unavailable_files,
      formatted: p.unavailable_files.toLocaleString(),
      defaultValue_one: "{{formatted}} file can't be found anywhere.",
      defaultValue_other: "{{formatted}} files can't be found anywhere.",
    }),
  );
  if (p.copy_elsewhere_tracks) {
    const joined = p.twins_to_fold
      ? i18nT('tools.removedFoldersApi.preview.twinsJoined', {
          count: p.twins_to_fold,
          formatted: p.twins_to_fold.toLocaleString(),
          defaultValue_one: ' ({{formatted}} is joined to that copy)',
          defaultValue_other: ' ({{formatted}} are joined to that copy)',
        })
      : '';
    lines.push(
      i18nT('tools.removedFoldersApi.preview.copyElsewhere', {
        count: p.copy_elsewhere_tracks,
        formatted: p.copy_elsewhere_tracks.toLocaleString(),
        joined,
        defaultValue_one: '{{formatted}} song has a copy in your other libraries{{joined}}.',
        defaultValue_other: '{{formatted}} songs have a copy in your other libraries{{joined}}.',
      }),
    );
  }
  if (p.reacquire_tracks) {
    lines.push(
      i18nT('tools.removedFoldersApi.preview.reacquire', {
        count: p.reacquire_tracks,
        formatted: p.reacquire_tracks.toLocaleString(),
        defaultValue_one: '{{formatted}} wanted song will be looked for again.',
        defaultValue_other: '{{formatted}} wanted songs will be looked for again.',
      }),
    );
  }
  if (p.released_tracks) {
    lines.push(
      i18nT('tools.removedFoldersApi.preview.released', {
        count: p.released_tracks,
        formatted: p.released_tracks.toLocaleString(),
        defaultValue_one:
          "{{formatted}} wanted song won't be downloaded again (Download again when deleted outside SoulSync is off).",
        defaultValue_other:
          "{{formatted}} wanted songs won't be downloaded again (Download again when deleted outside SoulSync is off).",
      }),
    );
  }
  lines.push(
    '',
    i18nT('tools.removedFoldersApi.preview.footnote', {
      defaultValue:
        'Each file is checked again first, and only the ones that are gone are marked missing. No file is deleted, and playlists, history and monitoring stay.',
    }),
  );
  return lines.join('\n');
}

function resultMessage(r: RemovedFolderResult): string {
  const parts = [
    i18nT('tools.removedFoldersApi.result.confirmed', {
      count: r.confirmed,
      formatted: r.confirmed.toLocaleString(),
      defaultValue_one: '{{formatted}} file marked missing',
      defaultValue_other: '{{formatted}} files marked missing',
    }),
  ];
  if (r.folded) {
    parts.push(
      i18nT('tools.removedFoldersApi.result.folded', {
        count: r.folded,
        formatted: r.folded.toLocaleString(),
        defaultValue: '{{formatted}} joined to a copy you have',
      }),
    );
  }
  if (r.repointed) {
    parts.push(
      i18nT('tools.removedFoldersApi.result.repointed', {
        count: r.repointed,
        formatted: r.repointed.toLocaleString(),
        defaultValue: '{{formatted}} found somewhere else',
      }),
    );
  }
  if (r.still_there) {
    parts.push(
      i18nT('tools.removedFoldersApi.result.stillThere', {
        count: r.still_there,
        formatted: r.still_there.toLocaleString(),
        defaultValue: '{{formatted}} still there',
      }),
    );
  }
  const status = r.stopped
    ? i18nT('tools.removedFoldersApi.result.stopped', { defaultValue: 'Stopped' })
    : i18nT('tools.removedFoldersApi.result.done', { defaultValue: 'Done' });
  return i18nT('tools.removedFoldersApi.result.line', {
    status,
    parts: parts.join(', '),
    defaultValue: '{{status}}: {{parts}}',
  });
}

/**
 * Check a removed folder, show what would change, and reconcile it if the
 * person says so. Returns what the reconcile did, or null when nothing ran.
 */
export async function reviewRemovedFolder(
  root: string,
  onProgress?: (state: RemovedFolderState) => void,
): Promise<RemovedFolderResult | null> {
  toast(i18nT('tools.removedFoldersApi.checking', { root, defaultValue: 'Checking {{root}}' }));
  const checked = await runJob('/preview', root, onProgress);
  const preview = checked?.result;
  if (!preview) return null;
  if (!preview.unavailable_files) {
    toast(
      i18nT('tools.removedFoldersApi.allStillThere', {
        root,
        defaultValue: 'Every file under {{root}} is still there. Nothing to change.',
      }),
      'success',
    );
    return null;
  }
  const ok = await window.showConfirmDialog?.({
    title: i18nT('tools.removedFoldersApi.confirm.title', {
      defaultValue: 'Removed library folder',
    }),
    message: previewMessage(preview),
    confirmText: i18nT('tools.removedFoldersApi.confirm.markMissing', {
      count: preview.unavailable_files,
      formatted: preview.unavailable_files.toLocaleString(),
      defaultValue_one: 'Mark {{formatted}} file missing',
      defaultValue_other: 'Mark {{formatted}} files missing',
    }),
    cancelText: i18nT('tools.removedFoldersApi.confirm.keepAsIs', { defaultValue: 'Keep as is' }),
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
    title: i18nT('tools.removedFoldersApi.confirm.title', {
      defaultValue: 'Removed library folder',
    }),
    message: i18nT('tools.removedFoldersApi.offer.message', {
      count: files,
      formatted: files.toLocaleString(),
      path,
      defaultValue_one:
        "{{formatted}} file in your library is under {{path}}.\n\nTook it out on purpose? Check the folder and mark the files that are gone as missing. If it's only unplugged for now, keep them as they are. You can do this later from Tools > Removed Library Folders.",
      defaultValue_other:
        "{{formatted}} files in your library are under {{path}}.\n\nTook it out on purpose? Check the folder and mark the files that are gone as missing. If it's only unplugged for now, keep them as they are. You can do this later from Tools > Removed Library Folders.",
    }),
    confirmText: i18nT('tools.removedFoldersApi.confirm.checkFolder', {
      defaultValue: 'Check folder',
    }),
    cancelText: i18nT('tools.removedFoldersApi.confirm.keepAsIs', { defaultValue: 'Keep as is' }),
  });
  if (!check) return;
  if (!(await save())) {
    toast(
      i18nT('tools.removedFoldersApi.settingsNotSaved', {
        defaultValue: 'Settings could not be saved, so the folder was not checked',
      }),
      'error',
    );
    return;
  }
  await reviewRemovedFolder(path);
}

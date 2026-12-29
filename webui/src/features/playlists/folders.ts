/** folders for playlists, each person's own (core/playlists/folders.py) */

import { json, send } from './user-playlists';

export interface PlaylistFolder {
  id: number;
  name: string;
  /** the folder it's in; null: on the shelf itself */
  parent_id: number | null;
}

export interface Filed {
  folder_id?: number | null;
}

const url = '/api/player/playlists/folders';
/** this person's folders, for a list that doesn't bring them along */
export const fetchFolders = () =>
  send<{ folders?: PlaylistFolder[] }>(url).then((r) => r.folders ?? []);
export const folderEdits = {
  create: (name: string, parent_id: number | null) =>
    send<{ folder: PlaylistFolder }>(url, json('POST', { name, parent_id })).then((r) => r.folder),
  change: (id: number, to: { name?: string; parent_id?: number | null }) =>
    send(`${url}/${id}`, json('PATCH', to)),
  remove: (id: number) => send(`${url}/${id}`, { method: 'DELETE' }),
  put: (playlist: number, folder_id: number | null) =>
    send(`/api/player/playlists/${playlist}/folder`, json('PUT', { folder_id })),
};

/** what a dragged playlist carries, so a folder can take it */
export const CARRIES = 'application/x-soulsync-playlist';

/** the folder a playlist is in. one that's gone doesn't hide it */
export const folderOf = (row: Filed, folders: readonly PlaylistFolder[]) =>
  folders.find((f) => f.id === row.folder_id) ?? null;

/** a folder with everything in it: itself, the folders inside, and theirs */
export function withInner(folders: readonly PlaylistFolder[], id: number): Set<number> {
  const out = new Set([id]);
  for (let before = 0; before !== out.size; ) {
    before = out.size;
    for (const f of folders) if (f.parent_id !== null && out.has(f.parent_id)) out.add(f.id);
  }
  return out;
}

/** the way to a folder from the shelf, itself last */
export function pathTo(folders: readonly PlaylistFolder[], id: number): PlaylistFolder[] {
  const out: PlaylistFolder[] = [];
  let at = folders.find((f) => f.id === id);
  while (at && !out.includes(at)) {
    out.unshift(at);
    const up = at.parent_id;
    at = folders.find((f) => f.id === up);
  }
  return out;
}

/** every folder under the one it's in, with how deep it is */
export function asTree(
  folders: readonly PlaylistFolder[],
  under: number | null = null,
  depth = 0,
): { folder: PlaylistFolder; depth: number }[] {
  return folders
    .filter((f) => f.parent_id === under)
    .flatMap((folder) => [{ folder, depth }, ...asTree(folders, folder.id, depth + 1)]);
}

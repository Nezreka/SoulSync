/**
 * Collapsible user-created playlist folders bar for /player/music/playlists.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import styles from './playlist-folders.module.css';

export interface PlaylistFolder {
  id: number;
  name: string;
  parent_id: number | null;
  sort_order: number;
  collapsed: boolean;
  playlist_keys: string[];
}

export function PlaylistFoldersBar({
  selectedFolderId,
  onSelectFolder,
}: {
  selectedFolderId: number | null;
  onSelectFolder: (folderId: number | null) => void;
}) {
  const queryClient = useQueryClient();
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState('');

  const query = useQuery<{ folders: PlaylistFolder[] }>({
    queryKey: ['player', 'music', 'playlist-folders'],
    queryFn: async () => {
      const res = await fetch('/api/player/music/playlist-folders', {
        credentials: 'same-origin',
      });
      if (!res.ok) return { folders: [] };
      return (await res.json()) as { folders: PlaylistFolder[] };
    },
    staleTime: 1000 * 60,
  });

  const folders = query.data?.folders ?? [];

  const createFolder = async () => {
    const name = draft.trim();
    if (!name) return;
    const res = await fetch('/api/player/music/playlist-folders', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    });
    if (res.ok) {
      setDraft('');
      setCreating(false);
      await queryClient.invalidateQueries({ queryKey: ['player', 'music', 'playlist-folders'] });
    }
  };

  const toggleCollapse = async (folder: PlaylistFolder) => {
    await fetch(`/api/player/music/playlist-folders/${folder.id}`, {
      method: 'PATCH',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ collapsed: !folder.collapsed }),
    });
    await queryClient.invalidateQueries({ queryKey: ['player', 'music', 'playlist-folders'] });
  };

  return (
    <div className={styles.bar} aria-label="Playlist folders">
      <div className={styles.row}>
        {folders.length > 0 ? (
          <button
            type="button"
            className={styles.folderBtn}
            data-active={selectedFolderId === null ? 'true' : undefined}
            onClick={() => onSelectFolder(null)}
          >
            All folders
          </button>
        ) : null}
        {folders.map((folder) => (
          <button
            key={folder.id}
            type="button"
            className={styles.folderBtn}
            data-active={selectedFolderId === folder.id ? 'true' : undefined}
            onClick={() => {
              onSelectFolder(selectedFolderId === folder.id ? null : folder.id);
              void toggleCollapse(folder);
            }}
          >
            <span>{folder.collapsed ? '▸' : '▾'}</span>
            <span>{folder.name}</span>
            <span>({folder.playlist_keys.length})</span>
          </button>
        ))}
        {creating ? (
          <form
            className={styles.row}
            onSubmit={(e) => {
              e.preventDefault();
              void createFolder();
            }}
          >
            <input
              className={styles.input}
              type="text"
              placeholder="Folder name"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              maxLength={80}
              autoFocus
            />
            <button type="submit" className={styles.folderBtn}>
              Save
            </button>
            <button
              type="button"
              className={styles.folderBtn}
              onClick={() => {
                setCreating(false);
                setDraft('');
              }}
            >
              Cancel
            </button>
          </form>
        ) : (
          <button type="button" className={styles.folderBtn} onClick={() => setCreating(true)}>
            + New folder
          </button>
        )}
      </div>
    </div>
  );
}

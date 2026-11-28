/**
 * Add to video playlist picker: works for movies, episodes, YouTube videos,
 * and home videos from any card, row, or context menu in /player.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, useSyncExternalStore } from 'react';

import {
  addVideoPlaylistItem,
  createVideoPlaylist,
  fetchVideoPlaylists,
  type VideoPlaylistEntry,
} from '../-lib/video-playlists';
import { PlusIcon } from './icons';
import s from './music/music.module.css';
import { Sheet } from './sheet';
import sh from './sheet.module.css';

let pending: VideoPlaylistEntry | null = null;
const listeners = new Set<() => void>();

function emit() {
  for (const l of listeners) l();
}

export function openAddToVideoPlaylist(item: VideoPlaylistEntry) {
  if (!item.item_id) return;
  pending = item;
  emit();
}

function usePending() {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => pending,
    () => null,
  );
}

export function AddToVideoPlaylistHost() {
  const item = usePending();
  if (!item) return null;
  return (
    <AddToVideoPlaylist
      item={item}
      onClose={() => {
        pending = null;
        emit();
      }}
    />
  );
}

function AddToVideoPlaylist({
  item,
  onClose,
}: {
  item: VideoPlaylistEntry;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const lists = useQuery({
    queryKey: ['player', 'video-playlists'],
    queryFn: fetchVideoPlaylists,
    staleTime: 10_000,
  });
  const [busy, setBusy] = useState<number | 'new' | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [making, setMaking] = useState(false);
  const [name, setName] = useState('');

  const refresh = async (id?: number) => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['player', 'video-playlists'] }),
      id ? queryClient.invalidateQueries({ queryKey: ['player', 'video-playlist', id] }) : null,
    ]);
  };

  const addTo = async (id: number, listName: string) => {
    setBusy(id);
    setNote(null);
    try {
      await addVideoPlaylistItem(id, item);
      await refresh(id);
      setNote(`Added to ${listName}`);
    } catch {
      setNote(`Could not add to ${listName}. Try again.`);
    } finally {
      setBusy(null);
    }
  };

  const create = async () => {
    const clean = name.trim();
    if (!clean) return;
    setBusy('new');
    setNote(null);
    try {
      await createVideoPlaylist(clean, '', [item]);
      await refresh();
      setNote(`Created ${clean}`);
      setMaking(false);
      setName('');
    } catch {
      setNote('Could not create that playlist. Try another name.');
    } finally {
      setBusy(null);
    }
  };

  return (
    <Sheet
      title="Add to video playlist"
      subtitle={item.subtitle ? `${item.title} · ${item.subtitle}` : item.title}
      onClose={onClose}
    >
      <div className={s.pickList} role="list">
        {making ? (
          <form
            className={s.pickNew}
            onSubmit={(e) => {
              e.preventDefault();
              void create();
            }}
          >
            <input
              className={sh.input}
              placeholder="Name your video playlist"
              value={name}
              maxLength={120}
              autoFocus
              onChange={(e) => setName(e.target.value)}
              aria-label="New video playlist name"
            />
            <button
              type="submit"
              className={sh.btnPrimary}
              disabled={!name.trim() || busy === 'new'}
            >
              {busy === 'new' ? 'Creating…' : 'Create'}
            </button>
          </form>
        ) : (
          <button type="button" className={s.pickRow} onClick={() => setMaking(true)} data-nav>
            <span className={s.pickPlus}>
              <PlusIcon />
            </span>
            <span className={s.pickName}>New video playlist</span>
          </button>
        )}
        {lists.isLoading ? <p className={s.pickNote}>Loading video playlists…</p> : null}
        {(lists.data ?? []).map((p) => (
          <button
            key={p.id}
            type="button"
            role="listitem"
            className={s.pickRow}
            disabled={busy !== null}
            onClick={() => void addTo(p.id, p.name)}
            data-nav
          >
            <span className={s.pickText}>
              <span className={s.pickName}>{p.name}</span>
              <span className={s.pickSub}>
                {p.item_count} {p.item_count === 1 ? 'video' : 'videos'}
              </span>
            </span>
          </button>
        ))}
        {!lists.isLoading && (lists.data?.length ?? 0) === 0 && !making ? (
          <p className={s.pickNote}>No video playlists yet. Create one above.</p>
        ) : null}
      </div>
      {note ? (
        <p className={s.pickNote} role="status">
          {note}
        </p>
      ) : null}
    </Sheet>
  );
}

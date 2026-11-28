import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute } from '@tanstack/react-router';
import { useState } from 'react';

import {
  createVideoPlaylist,
  deleteVideoPlaylist,
  entryToPlayItem,
  fetchVideoPlaylist,
  fetchVideoPlaylists,
  removeVideoPlaylistItem,
} from './-lib/video-playlists';
import { Empty, PageTitle } from './-ui/kit';
import { playItems } from './-ui/playback/use-player';

export const Route = createFileRoute('/player/video-playlists')({
  component: VideoPlaylistsPage,
});

function formatDuration(sec: number): string {
  const mins = Math.round((sec || 0) / 60);
  if (mins < 60) return `${mins}m`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m ? `${h}h ${m}m` : `${h}h`;
}

function VideoPlaylistsPage() {
  const qc = useQueryClient();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [newName, setNewName] = useState('');
  const [newDesc, setNewDesc] = useState('');

  const listQuery = useQuery({
    queryKey: ['player', 'video-playlists'],
    queryFn: fetchVideoPlaylists,
  });

  const detailQuery = useQuery({
    queryKey: ['player', 'video-playlist', selectedId],
    queryFn: () => (selectedId != null ? fetchVideoPlaylist(selectedId) : Promise.resolve(null)),
    enabled: selectedId != null,
  });

  const createMut = useMutation({
    mutationFn: () => createVideoPlaylist(newName.trim(), newDesc.trim()),
    onSuccess: (pl) => {
      setNewName('');
      setNewDesc('');
      void qc.invalidateQueries({ queryKey: ['player', 'video-playlists'] });
      if (pl) setSelectedId(pl.id);
    },
  });

  const deleteMut = useMutation({
    mutationFn: (id: number) => deleteVideoPlaylist(id),
    onSuccess: (_d, id) => {
      if (selectedId === id) setSelectedId(null);
      void qc.invalidateQueries({ queryKey: ['player', 'video-playlists'] });
    },
  });

  const removeItemMut = useMutation({
    mutationFn: ({ pid, eid }: { pid: number; eid: number }) => removeVideoPlaylistItem(pid, eid),
    onSuccess: (_d, { pid }) => {
      void qc.invalidateQueries({ queryKey: ['player', 'video-playlist', pid] });
      void qc.invalidateQueries({ queryKey: ['player', 'video-playlists'] });
    },
  });

  const playlists = listQuery.data ?? [];
  const active = detailQuery.data;

  const playPlaylist = (shuffle = false) => {
    if (!active?.items.length) return;
    const list = active.items.map(entryToPlayItem);
    if (shuffle) {
      for (let i = list.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [list[i], list[j]] = [list[j], list[i]];
      }
    }
    playItems(list, 0);
  };

  return (
    <div style={{ padding: '16px 24px 48px', maxWidth: 1120, margin: '0 auto' }}>
      <PageTitle>Video Playlists</PageTitle>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (newName.trim()) createMut.mutate();
        }}
        style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 20 }}
      >
        <input
          type="text"
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          placeholder="New video playlist name (e.g. Friday Night Sci-Fi)"
          style={{ flex: '1 1 240px', height: 38, padding: '0 12px', borderRadius: 8 }}
        />
        <input
          type="text"
          value={newDesc}
          onChange={(e) => setNewDesc(e.target.value)}
          placeholder="Optional description"
          style={{ flex: '1 1 200px', height: 38, padding: '0 12px', borderRadius: 8 }}
        />
        <button
          type="submit"
          className="dlc-btn"
          disabled={!newName.trim() || createMut.isPending}
        >
          {createMut.isPending ? 'Creating…' : 'Create playlist'}
        </button>
      </form>

      {!playlists.length && !listQuery.isLoading ? (
        <Empty title="No video playlists yet">
          Create a playlist above, then use the menu on any movie or episode to add titles to it.
        </Empty>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(240px, 320px) 1fr', gap: 20 }}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {playlists.map((pl) => (
              <div
                key={pl.id}
                onClick={() => setSelectedId(pl.id)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') setSelectedId(pl.id);
                }}
                style={{
                  padding: '12px 14px',
                  borderRadius: 10,
                  cursor: 'pointer',
                  border:
                    selectedId === pl.id
                      ? '1px solid var(--accent, #22c55e)'
                      : '1px solid rgba(255,255,255,0.1)',
                  background:
                    selectedId === pl.id ? 'rgba(34,197,94,0.12)' : 'rgba(255,255,255,0.03)',
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: 8,
                }}
              >
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 600, fontSize: 14 }}>{pl.name}</div>
                  <div style={{ fontSize: 12, opacity: 0.7 }}>
                    {pl.item_count} {pl.item_count === 1 ? 'video' : 'videos'}
                    {pl.total_duration_s > 0 ? ` · ${formatDuration(pl.total_duration_s)}` : ''}
                  </div>
                </div>
                <button
                  type="button"
                  className="dlc-btn"
                  aria-label={`Delete ${pl.name}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    deleteMut.mutate(pl.id);
                  }}
                >
                  Delete
                </button>
              </div>
            ))}
          </div>

          <div>
            {active ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                  <h2 style={{ margin: 0, fontSize: 20 }}>{active.name}</h2>
                  {active.description ? (
                    <span style={{ fontSize: 13, opacity: 0.7 }}>{active.description}</span>
                  ) : null}
                  <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
                    <button
                      type="button"
                      className="dlc-btn"
                      disabled={!active.items.length}
                      onClick={() => playPlaylist(false)}
                    >
                      Play all
                    </button>
                    <button
                      type="button"
                      className="dlc-btn"
                      disabled={active.items.length < 2}
                      onClick={() => playPlaylist(true)}
                    >
                      Shuffle
                    </button>
                  </div>
                </div>

                {!active.items.length ? (
                  <p style={{ opacity: 0.7, fontSize: 14 }}>
                    This playlist is empty. Add movies or episodes from their context menu.
                  </p>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {active.items.map((item, idx) => (
                      <div
                        key={item.id ?? `${item.item_type}:${item.item_id}:${idx}`}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: 12,
                          padding: '10px 12px',
                          borderRadius: 8,
                          background: 'rgba(255,255,255,0.04)',
                        }}
                      >
                        <span style={{ opacity: 0.55, width: 22, fontSize: 12 }}>{idx + 1}</span>
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <div style={{ fontWeight: 600, fontSize: 14 }}>{item.title}</div>
                          {item.subtitle ? (
                            <div style={{ fontSize: 12, opacity: 0.72 }}>{item.subtitle}</div>
                          ) : null}
                        </div>
                        <button
                          type="button"
                          className="dlc-btn"
                          onClick={() => playItems(active.items.map(entryToPlayItem), idx)}
                        >
                          Play
                        </button>
                        {item.id != null ? (
                          <button
                            type="button"
                            className="dlc-btn"
                            onClick={() => removeItemMut.mutate({ pid: active.id, eid: item.id! })}
                          >
                            Remove
                          </button>
                        ) : null}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : (
              <p style={{ opacity: 0.65, fontSize: 14 }}>Select a video playlist to view or play it.</p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

import { useCallback, useEffect, useId, useState } from 'react';

import { useAccessibleModal } from '@/components/dialog';
import { openAddToPlaylist } from '@/features/playlists/add-to-playlist';
import {
  compactRows,
  mixCoverArt,
  mixMetaLine,
  mixSelectionBar,
  mixSetAllSelected,
} from '@/routes/discover/-discover.mixes';
import {
  CompactPlaylist,
  MixModalHeader,
  MixSelectionBarView,
  TrackListHead,
} from '@/routes/discover/-ui/mix-modal';
import {
  fetchDeezerLinkPlaylist,
  fetchSpotifyPlaylistTracks,
  postMirrorPlaylist,
} from '@/routes/sync/-sync.api';
import { buildMirrorPayload } from '@/routes/sync/-sync.import';

import type { SearchPlaylist } from '../-search.types';

import { streamSearchTrack } from '../-search.actions';

/** a preview row as the download dialog wants it (#2554). the deezer loader
 *  gives the album as a bare name and the cover beside it */
export function previewTrackForDownload(track: unknown): Record<string, unknown> {
  const t = (track && typeof track === 'object' ? track : {}) as Record<string, unknown>;
  const plain = (v: unknown): string =>
    typeof v === 'string' ? v : typeof v === 'number' ? String(v) : '';
  const text = (v: unknown): string => {
    if (v && typeof v === 'object') {
      const named = v as { name?: unknown; title?: unknown };
      return plain(named.name) || plain(named.title);
    }
    return plain(v);
  };
  const credits = Array.isArray(t.artists) ? t.artists : [t.artist ?? t.artist_name];
  const album =
    t.album && typeof t.album === 'object' ? (t.album as Record<string, unknown>) : null;
  const cover = plain(t.album_cover_url) || plain(t.cover) || plain(t.image_url);
  return {
    id: plain(t.id),
    name: text(t.name ?? t.title ?? t.track_name),
    artists: credits.map(text).filter(Boolean),
    album: album
      ? { ...album, name: text(album) }
      : { name: text(t.album ?? t.album_name), images: cover ? [{ url: cover }] : [] },
    duration_ms: Number(t.duration_ms ?? t.durationMs ?? 0) || 0,
    ...(t.track_number != null ? { track_number: t.track_number } : {}),
  };
}

export interface PlaylistPreviewModalProps {
  playlist: SearchPlaylist;
  onClose: () => void;
  onPlayTrack?: (track: unknown) => void;
}

export function PlaylistPreviewModal({
  playlist,
  onClose,
  onPlayTrack,
}: PlaylistPreviewModalProps) {
  const [tracks, setTracks] = useState<unknown[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mirroring, setMirroring] = useState(false);
  const [mirrored, setMirrored] = useState(false);
  const [playingIndex, setPlayingIndex] = useState<number | null>(null);
  // #2554: tick songs, then get them (the download dialog has Add to Wishlist too)
  const [selected, setSelected] = useState<number[]>([]);

  const titleId = useId();
  const { ref, onBackdropClick } = useAccessibleModal<HTMLDivElement>(onClose);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setTracks(null);
    setMirrored(false);
    setSelected([]);

    const playlistId = String(playlist.id ?? '');
    if (!playlistId) {
      setLoading(false);
      setError('Playlist ID missing');
      return;
    }

    const source = playlist.source || 'deezer';
    const load =
      source === 'deezer'
        ? fetchDeezerLinkPlaylist
        : source === 'spotify'
          ? fetchSpotifyPlaylistTracks
          : null;
    if (!load) {
      setLoading(false);
      setError(`Playlist preview is not supported for ${source}`);
      return;
    }

    load(playlistId)
      .then((data) => {
        if (cancelled) return;
        if (data.error)
          throw new Error(
            typeof data.error === 'string' ? data.error : 'Could not load playlist tracks',
          );
        const list = (data.tracks as unknown[]) || [];
        setTracks(list);
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : 'Could not load playlist tracks');
        setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [playlist.id, playlist.source]);

  const handleMirror = useCallback(async () => {
    if (mirroring || mirrored || !tracks || tracks.length === 0) return;
    setMirroring(true);
    try {
      const payload = buildMirrorPayload(
        playlist.source || 'deezer',
        playlist.id ?? '',
        playlist.name ?? 'Untitled Playlist',
        tracks as never,
        {
          owner: playlist.creator,
          image_url: playlist.image_url,
          description: playlist.link,
        },
      );
      const res = await postMirrorPlaylist(payload);
      if (res.success === false) {
        window.showToast?.(res.error || 'Failed to mirror playlist', 'error');
      } else {
        setMirrored(true);
        window.showToast?.(`Added "${playlist.name}" to Playlists!`, 'success');
      }
    } catch (err) {
      window.showToast?.(err instanceof Error ? err.message : 'Failed to mirror playlist', 'error');
    } finally {
      setMirroring(false);
    }
  }, [mirroring, mirrored, tracks, playlist]);

  const handlePlay = useCallback(
    (index: number) => {
      if (!tracks || !tracks[index]) return;
      setPlayingIndex(index);
      if (onPlayTrack) {
        onPlayTrack(tracks[index]);
      } else {
        const t = tracks[index] as Record<string, unknown>;
        const textName = (value: unknown): string => {
          if (typeof value === 'string') return value;
          if (!value || typeof value !== 'object') return '';
          const record = value as Record<string, unknown>;
          return typeof record.name === 'string'
            ? record.name
            : typeof record.title === 'string'
              ? record.title
              : '';
        };
        const trackTitle = textName(t.title || t.name);
        const credits = Array.isArray(t.artists) ? t.artists : [t.artist || t.artist_name];
        const artistName = credits.map(textName).filter(Boolean).join(', ');
        if (trackTitle && artistName) {
          void streamSearchTrack({
            name: trackTitle,
            artist: artistName,
            album: textName(t.album),
            duration_ms: Number(t.duration_ms || 0),
          });
        } else {
          window.showToast?.('Track title or artist is missing', 'error');
        }
      }
      setTimeout(() => setPlayingIndex(null), 1500);
    },
    [tracks, onPlayTrack],
  );

  const openDownload = useCallback(
    (indices: number[]) => {
      if (!tracks) return;
      const picked = indices
        .map((i) => tracks[i])
        .filter(Boolean)
        .map(previewTrackForDownload);
      if (!picked.length) return;
      const all = picked.length === tracks.length;
      const name = playlist.name || 'Playlist';
      onClose();
      void window.openDownloadMissingModalForYouTube?.(
        `preview_${playlist.source || 'deezer'}_${playlist.id ?? ''}_${Date.now()}`,
        all ? name : `${name} (${picked.length} selected)`,
        picked,
      );
    },
    [tracks, playlist, onClose],
  );

  const toggleTrack = useCallback((index: number) => {
    setSelected((prev) =>
      prev.includes(index) ? prev.filter((i) => i !== index) : [...prev, index],
    );
  }, []);

  const rows = tracks ? compactRows(tracks) : [];
  const trackCountLabel = tracks
    ? mixMetaLine(rows)
    : playlist.track_count
      ? `${playlist.track_count} tracks`
      : '';
  const source = playlist.source ? playlist.source.toUpperCase() : 'DEEZER';

  return (
    <div className="modal-overlay" id="mix-modal-overlay" onClick={onBackdropClick}>
      <div
        className={selected.length > 0 ? 'mix-modal has-selection' : 'mix-modal'}
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <MixModalHeader
          titleId={titleId}
          eyebrow={`Playlist · ${source}`}
          title={playlist.name}
          meta={
            <>
              {playlist.creator ? `by ${playlist.creator} · ` : ''}
              {trackCountLabel}
            </>
          }
          covers={playlist.image_url ? [playlist.image_url] : mixCoverArt(rows)}
          onClose={onClose}
          actions={
            <>
              <button
                type="button"
                className="btn btn--sm btn--primary"
                disabled={mirroring || mirrored || loading || !tracks || tracks.length === 0}
                onClick={() => void handleMirror()}
                title="Add as a mirrored playlist in Playlists"
              >
                {mirroring ? 'Mirroring…' : mirrored ? 'Added ✓' : '+ Add to Playlists'}
              </button>
              <button
                type="button"
                className="btn btn--sm btn--secondary"
                disabled={loading || !tracks || tracks.length === 0}
                onClick={() => openDownload(rows.map((row) => row.index))}
                title="Download these songs or add them to your Wishlist"
              >
                Download or wishlist
              </button>
            </>
          }
        />

        {rows.length > 0 && !loading && !error ? (
          <TrackListHead
            selectAll={{
              id: 'preview-select-all',
              checked: mixSelectionBar(selected.length, rows.length).selectAllChecked,
              onChange: (checked) => setSelected(mixSetAllSelected(rows.length, checked)),
            }}
          />
        ) : null}

        <div className="mix-modal-body" id="mix-modal-tracks">
          {loading ? (
            <div className="discover-empty">
              <p>Loading tracks…</p>
            </div>
          ) : error ? (
            <div className="discover-empty">
              <p>{error}</p>
            </div>
          ) : (
            tracks && (
              <CompactPlaylist
                tracks={tracks}
                selectable
                selected={selected}
                onToggle={toggleTrack}
                onPlay={handlePlay}
                playingIndex={playingIndex}
              />
            )
          )}
        </div>

        {rows.length > 0 && selected.length > 0 ? (
          <MixSelectionBarView
            selected={selected}
            onClearSelection={() => setSelected([])}
            onDownloadSelected={() => openDownload([...selected].sort((a, b) => a - b))}
            onAddSelectedToPlaylist={(anchor) => {
              const picked = new Set(selected);
              openAddToPlaylist(
                rows
                  .filter((row) => picked.has(row.index))
                  .map((row) => ({
                    track_name: row.name,
                    artist_name: row.artist,
                    album_name: row.album,
                  })),
                anchor,
              );
            }}
          />
        ) : null}
      </div>
    </div>
  );
}

/**
 * The server tab's compare editor — _openServerCompareView (pages-extra.js
 * 247-354), _updateCompareStats (356-383), _renderCompareColumns (490-583),
 * _setupScrollLinking (585-610), _compareTrackClick (612-628) and, with slice C,
 * _serverSelectTrack (886-980) and _serverRemoveTrack (982-1020).
 *
 * The two columns render in SOURCE order and are paired by index, so row i on
 * the left and row i on the right are the same pair — that is what
 * `data-pair-id` encodes, and what the click highlight and the linked scrolling
 * both rely on.
 *
 * CORRECTION to slice B: swap / find-and-add / remove were declared there as
 * OPTIONAL PROPS, on the guess that a parent would own them. The read says
 * otherwise — all three mutate `_serverEditorState.tracks` and re-render this
 * view and nothing else, so this component owns them and the three props are
 * gone. Leaving them would have been exactly the declared-but-never-supplied
 * defect the standing sweep looks for.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import type {
  CompareResponse,
  CompareTrack,
  LibrarySearchTrack,
  MirroredMatch,
  ServerOrderTrack,
  ServerPlaylist,
  ServerSearchMode,
} from '../-sync.server';

import {
  addServerTrack,
  adoptServerPlaylist,
  tagServerPlaylistMood,
  addTrackPosition,
  alignMatchedIds,
  alignServerPlaylist,
  applyPickedTrack,
  applyRemovedTrack,
  applyUnmatchedTrack,
  canUnmatch,
  downloadM3u,
  compareConfidenceBadge,
  compareFilterLabel,
  compareFooterText,
  compareMetaText,
  compareSharedLabel,
  compareSharedMark,
  compareSharedText,
  sharedServerRows,
  compareMissingHint,
  compareServerIcon,
  compareServerLabel,
  compareSourceIcon,
  compareSourceLabel,
  compareStats,
  deleteServerPlaylist,
  fetchMirroredMatches,
  exportServerM3u,
  fetchComparePlaylist,
  formatDurationMs,
  m3uExportNote,
  m3uFileName,
  removeConfirmOptions,
  removeServerTrack,
  replaceServerTrack,
  serverM3uTracks,
  unmatchServerTrack,
} from '../-sync.server';
import { ServerOrderModal } from './server-order-modal';
import { ServerSearchOverlay } from './server-search-overlay';

const FILTERS = ['all', 'matched', 'missing', 'extra'] as const;
/** 'shared' is offered only when two source tracks are one song on the server */
type CompareFilter = (typeof FILTERS)[number] | 'shared';

/* ── Rows ─────────────────────────────────────────────────────────────────── */

export function SourceRow({
  track,
  index,
  hidden,
  highlighted,
  onSelect,
}: {
  track: CompareTrack;
  index: number;
  hidden: boolean;
  highlighted: boolean;
  onSelect: () => void;
}) {
  const { t } = useTranslation();
  const src = track.source_track;
  // 521-528: an extra server track has no source side at all — a static slot
  // with NO click handler, unlike the missing slot on the right.
  if (!src) {
    return (
      <div
        className={`server-track-item extra-gap${highlighted ? ' highlighted' : ''}`}
        data-pair-id={`pair-${index}`}
        data-index={index}
        data-status={track.match_status}
        style={hidden ? { display: 'none' } : undefined}
      >
        <div className="server-track-empty-slot extra">
          <span className="empty-slot-label">
            {t('sync.server.noSourceTrack', { defaultValue: 'No source track' })}
          </span>
        </div>
      </div>
    );
  }
  return (
    <div
      className={`server-track-item ${track.match_status}${highlighted ? ' highlighted' : ''}`}
      data-pair-id={`pair-${index}`}
      data-index={index}
      data-status={track.match_status}
      style={hidden ? { display: 'none' } : undefined}
      onClick={onSelect}
    >
      {/* 510: the SOURCE column shows the source's own position when it has
          one — only the server column is always ordinal. */}
      <div className="server-track-num">{src.position != null ? src.position : index + 1}</div>
      <div className="server-track-art">
        {src.image_url ? (
          <img src={src.image_url} alt="" loading="lazy" />
        ) : (
          <div className="server-track-art-empty" />
        )}
      </div>
      <div className="server-track-info">
        <div className="server-track-title">{src.name}</div>
        <div className="server-track-artist">{src.artist || ''}</div>
      </div>
      <div className="server-track-duration">{formatDurationMs(src.duration_ms)}</div>
      <div className="server-track-status-dot" />
    </div>
  );
}

export function ServerRow({
  track,
  index,
  hidden,
  highlighted,
  onSelect,
  onSwap,
  onUnmatch,
  onRemove,
  onFindAndAdd,
  presync = false,
  sharedWith,
}: {
  track: CompareTrack;
  index: number;
  hidden: boolean;
  highlighted: boolean;
  /** the other source tracks matched to this same server track (#2059) */
  sharedWith?: readonly number[];
  onSelect: () => void;
  onSwap: (index: number) => void;
  onUnmatch: (index: number) => void;
  /** no remove before a sync: there is no server playlist to remove from */
  onRemove?: (index: number, serverTrackId: string) => void;
  onFindAndAdd: (index: number) => void;
  /** the pre-sync editor (#1958): the right side is your library, not a server playlist */
  presync?: boolean;
}) {
  const { t } = useTranslation();
  const svr = track.server_track;
  // 564-577: missing on the server — the whole slot is the Find & add button.
  if (!svr) {
    return (
      <div
        className={`server-track-item empty-slot-wrap${highlighted ? ' highlighted' : ''}`}
        data-pair-id={`pair-${index}`}
        data-index={index}
        data-status={track.match_status}
        style={hidden ? { display: 'none' } : undefined}
        onClick={() => onFindAndAdd(index)}
      >
        <div className="server-track-empty-slot missing">
          <div className="empty-slot-icon">
            <svg
              width="18"
              height="18"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            >
              <circle cx="11" cy="11" r="8" />
              <path d="m21 21-4.35-4.35" />
            </svg>
          </div>
          <span className="empty-slot-label">
            {presync
              ? t('sync.server.pickFromLibrary', { defaultValue: 'Pick from your library' })
              : t('sync.server.findAndAdd', { defaultValue: 'Find & add' })}
          </span>
          <span className="empty-slot-hint">
            {presync
              ? t('sync.server.presyncMissingHint', {
                  defaultValue: 'Not in your library, the sync downloads it',
                })
              : compareMissingHint(track)}
          </span>
          {/* #1128: a durable manual match exists but its library track isn't in
              this playlist yet, so it can't pair here. Say so — otherwise this
              row is indistinguishable from one that was never matched and the
              user re-matches the same track forever. The real sync DOES use it. */}
          {track.has_manual_match && !presync ? (
            <span
              className="empty-slot-matched-note"
              title={t('sync.server.manualMatchNote', {
                defaultValue:
                  "Your manual match is saved and will be used on the next sync — this track just isn't in the server playlist yet.",
              })}
            >
              {t('sync.server.manualMatchPending', {
                defaultValue: 'Already matched · will be added on sync',
              })}
            </span>
          ) : null}
        </div>
      </div>
    );
  }

  const badge = compareConfidenceBadge(track);
  return (
    <div
      className={`server-track-item ${track.match_status}${highlighted ? ' highlighted' : ''}`}
      data-pair-id={`pair-${index}`}
      data-index={index}
      data-status={track.match_status}
      style={hidden ? { display: 'none' } : undefined}
      onClick={onSelect}
    >
      {/* 544: ordinal on this side, always. */}
      <div className="server-track-num">{index + 1}</div>
      <div className="server-track-art">
        {svr.thumb ? (
          <img src={svr.thumb} alt="" loading="lazy" />
        ) : (
          <div className="server-track-art-empty" />
        )}
      </div>
      <div className="server-track-info">
        <div className="server-track-title">{svr.title}</div>
        <div className="server-track-artist">{svr.artist || ''}</div>
      </div>
      {sharedWith?.length ? (
        <span
          className="server-track-shared"
          title={t('sync.server.sharedTitle', {
            defaultValue:
              'More than one source track is matched to this song, so it is in the playlist once. Swap one of them for a different version if they should be two.',
          })}
        >
          {compareSharedMark(sharedWith)}
        </span>
      ) : null}
      {badge && (
        <span
          className={`server-track-conf ${badge.className}`}
          title={t('sync.server.titleSimilarity', { defaultValue: 'Title similarity' })}
        >
          {badge.percent}%
        </span>
      )}
      <div className="server-track-duration">{formatDurationMs(svr.duration)}</div>
      <div className="server-track-actions">
        {/* 555: swap is offered for a MATCHED row only — there is nothing to
            swap on an extra. Remove is offered on both. */}
        {track.match_status === 'matched' && (
          <button
            type="button"
            className="server-track-swap-btn"
            title={
              presync
                ? t('sync.server.swapPresyncTitle', {
                    defaultValue: 'Sync a different version from your library',
                  })
                : t('sync.server.swapTitle', { defaultValue: 'Swap for different version' })
            }
            onClick={(event) => {
              event.stopPropagation();
              onSwap(index);
            }}
          >
            <svg
              width="12"
              height="12"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            >
              <path d="M7 16V4m0 0L3 8m4-4l4 4M17 8v12m0 0l4-4m-4 4l-4-4" />
            </svg>
          </button>
        )}
        {/* a wrong pairing: break it, keep the track in the playlist. */}
        {canUnmatch(track) && (
          <button
            type="button"
            className="server-track-unmatch-btn"
            title={
              presync
                ? t('sync.server.unmatchPresyncTitle', {
                    defaultValue: 'Not this one, download it instead',
                  })
                : t('sync.server.unmatchTitle', {
                    defaultValue: 'Remove match (keep in playlist)',
                  })
            }
            aria-label={
              presync
                ? t('sync.server.unmatchPresyncTitle', {
                    defaultValue: 'Not this one, download it instead',
                  })
                : t('sync.server.unmatchTitle', {
                    defaultValue: 'Remove match (keep in playlist)',
                  })
            }
            onClick={(event) => {
              event.stopPropagation();
              onUnmatch(index);
            }}
          >
            <svg
              width="12"
              height="12"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            >
              <path d="M9 17H7A5 5 0 0 1 7 7h2M15 7h2a5 5 0 0 1 4 8M8 12h3M2 2l20 20" />
            </svg>
          </button>
        )}
        {onRemove && (
          <button
            type="button"
            className="server-track-remove-btn"
            title={t('sync.server.removeFromPlaylist', { defaultValue: 'Remove from playlist' })}
            onClick={(event) => {
              event.stopPropagation();
              onRemove(index, svr.id ?? '');
            }}
          >
            <svg
              width="12"
              height="12"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.5"
              strokeLinecap="round"
            >
              <path d="M18 6L6 18M6 6l12 12" />
            </svg>
          </button>
        )}
      </div>
      <div className="server-track-status-dot" />
    </div>
  );
}

/* ── The editor ───────────────────────────────────────────────────────────── */

export interface ServerCompareEditorProps {
  playlist: ServerPlaylist;
  mirrored: MirroredMatch | null;
  onBack: () => void;
  /** adopted into My Playlists: compare against that from now on */
  onAdopted?: (mirrored: MirroredMatch | null) => void;
}

export function ServerCompareEditor({
  playlist,
  mirrored,
  onBack,
  onAdopted,
}: ServerCompareEditorProps) {
  const { t } = useTranslation();
  const [adopting, setAdopting] = useState(false);
  // wolf39us: tag every song with a plex mood, for a smart playlist built on it
  const [tagOpen, setTagOpen] = useState(false);
  const [tagText, setTagText] = useState('');
  const [tagging, setTagging] = useState(false);
  const [data, setData] = useState<CompareResponse | null>(null);
  /**
   * The tracks are state of their own, apart from `data`, because that is the
   * split the vanilla has: the in-place patches rewrite
   * `_serverEditorState.tracks` and _rerenderCompare repaints the stats and the
   * columns from it — while the header line, the column counts and the
   * out-of-order badge keep whatever the FETCH said and go stale until the next
   * full open (732-742 touches none of them).
   *
   * _rerenderCompare's other two jobs need no code here. It saves and restores
   * both columns' scrollTop because it rebuilds them with innerHTML; React
   * reconciles the same elements, so the scroll position was never lost. And it
   * re-applies the active filter (#1005: a reload once left the columns showing
   * everything while the 'Missing' pill stayed lit) because its rows are built
   * fresh and visible; here the filter is state that every render already
   * honours, so the two cannot disagree.
   */
  const [tracks, setTracks] = useState<CompareTrack[]>([]);
  const [meta, setMeta] = useState(
    t('sync.server.loadingComparison', { defaultValue: 'Loading comparison...' }),
  );
  const [filter, setFilter] = useState<CompareFilter>('all');
  const [highlighted, setHighlighted] = useState<number | null>(null);
  const [search, setSearch] = useState<{ index: number; mode: ServerSearchMode } | null>(null);
  const [showOrder, setShowOrder] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const sourceScroll = useRef<HTMLDivElement>(null);
  const serverScroll = useRef<HTMLDivElement>(null);

  /**
   * Plex deletes and recreates a playlist on every write, so the id it answers
   * with replaces ours (939, 1003). It is a ref, not state: no render reads it,
   * and making it state would re-run the loader below and undo the very
   * in-place patch the write just made.
   */
  const playlistIdRef = useRef(playlist.id);
  const runId = useRef(0);

  const loadCompare = useCallback(async () => {
    const id = ++runId.current;
    setData(null);
    setTracks([]);
    setMeta(t('sync.server.loadingComparison', { defaultValue: 'Loading comparison...' }));
    try {
      const response = await fetchComparePlaylist(
        playlistIdRef.current,
        playlist.name,
        mirrored?.id,
      );
      if (runId.current !== id) return;
      if (!response.success) {
        setMeta(
          response.error || t('sync.server.failedToLoad', { defaultValue: 'Failed to load' }),
        );
        return;
      }
      setData(response);
      setTracks(response.tracks ?? []);
      setMeta(compareMetaText(response));
    } catch (error) {
      if (runId.current !== id) return;
      setMeta(
        t('sync.server.errorLine', {
          defaultValue: 'Error: {{message}}',
          message:
            error instanceof Error
              ? error.message
              : t('sync.server.unknownError', { defaultValue: 'unknown error' }),
        }),
      );
    }
  }, [playlist.name, mirrored?.id, t]);

  useEffect(() => {
    playlistIdRef.current = playlist.id;
    void loadCompare();
    return () => {
      runId.current++;
    };
  }, [playlist.id, loadCompare]);

  /**
   * Linked scrolling (597-606) — PROPORTIONAL, not absolute, because the two
   * columns can differ in height. Setting the other column's scrollTop fires
   * a scroll event of its own a frame later; the old one-frame guard cleared
   * before that echo arrived, so the echo synced back, the browser's rounding
   * moved the first column a pixel, and the two chased each other to the top
   * or bottom (#2806, "rubber bands"). Now the position we wrote is remembered
   * per column, and a scroll event that lands on it is our own echo: skipped.
   */
  const echo = useRef(new WeakMap<HTMLElement, number>());
  const syncScroll = useCallback((from: HTMLDivElement | null, to: HTMLDivElement | null) => {
    if (!from || !to) return;
    const wrote = echo.current.get(from);
    if (wrote !== undefined) {
      echo.current.delete(from);
      if (Math.abs(from.scrollTop - wrote) < 2) return;
    }
    const maxFrom = from.scrollHeight - from.clientHeight;
    const maxTo = to.scrollHeight - to.clientHeight;
    if (maxFrom <= 0 || maxTo <= 0) return;
    const target = (from.scrollTop / maxFrom) * maxTo;
    if (Math.abs(to.scrollTop - target) < 1) return;
    to.scrollTop = target;
    // read it back: the browser rounds and clamps what lands
    echo.current.set(to, to.scrollTop);
  }, []);

  /** _compareTrackClick (612-628): highlight the pair, scroll the OTHER side. */
  const selectPair = useCallback((index: number, side: 'source' | 'server') => {
    setHighlighted(index);
    const other = side === 'source' ? serverScroll.current : sourceScroll.current;
    other
      ?.querySelector(`[data-pair-id="pair-${index}"]`)
      ?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, []);

  /* ── The three writes (886-1020) ────────────────────────────────────────── */

  // 747-748: both entry points bail on an index with no track behind it.
  const openSearch = useCallback(
    (index: number, mode: ServerSearchMode) => {
      if (!tracks[index]) return;
      setSearch({ index, mode });
    },
    [tracks],
  );

  /**
   * _serverSelectTrack (886-980). Returns false to leave the overlay open with
   * its Select button restored, which is what the vanilla does at 974/978.
   */
  const selectSearchResult = useCallback(
    async (
      newTrackId: string,
      resolvePicked: () => LibrarySearchTrack | undefined,
    ): Promise<boolean> => {
      if (!search) return false;
      const { index, mode } = search;
      const track = tracks[index];
      if (!track) return false;
      try {
        const response =
          mode === 'replace'
            ? await replaceServerTrack(
                playlistIdRef.current,
                playlist.name,
                track.server_track?.id,
                newTrackId,
                track.source_track,
                mirrored?.source,
              )
            : await addServerTrack(
                playlistIdRef.current,
                playlist.name,
                newTrackId,
                addTrackPosition(tracks, index),
                track.source_track,
                mirrored?.source,
              );
        if (!response.success) {
          window.showToast?.(
            response.error ||
              t('sync.server.failedToUpdateTrack', { defaultValue: 'Failed to update track' }),
            'error',
          );
          return false;
        }
        window.showToast?.(
          response.message || t('sync.server.trackUpdated', { defaultValue: 'Track updated' }),
          'success',
        );
        setSearch(null);
        if (response.new_playlist_id) playlistIdRef.current = response.new_playlist_id;
        // 946: resolved only NOW, after the write — see the seam's doc comment.
        const picked = resolvePicked();
        if (picked) {
          setTracks((current) => applyPickedTrack(current, index, newTrackId, picked));
        } else {
          // 968-971: the pick could not be identified locally, so there is
          // nothing to patch with — fall back to the full reload the patch
          // exists to avoid.
          void loadCompare();
        }
        return true;
      } catch (error) {
        window.showToast?.(
          t('sync.server.errorLine', {
            defaultValue: 'Error: {{message}}',
            message:
              error instanceof Error
                ? error.message
                : t('sync.server.unknownError', { defaultValue: 'unknown error' }),
          }),
          'error',
        );
        return false;
      }
    },
    [loadCompare, mirrored?.source, playlist.name, search, tracks, t],
  );

  /** _serverRemoveTrack (982-1020). */
  const removeTrack = useCallback(
    async (index: number, serverTrackId: string) => {
      // 983: an id-less row is not removable, and the confirm never opens.
      if (!serverTrackId) return;
      const confirmed = await window.showConfirmDialog?.(removeConfirmOptions(tracks[index]));
      if (!confirmed) return;
      try {
        const response = await removeServerTrack(
          playlistIdRef.current,
          playlist.name,
          serverTrackId,
        );
        if (!response.success) {
          window.showToast?.(
            response.error ||
              t('sync.server.failedToRemoveTrack', { defaultValue: 'Failed to remove track' }),
            'error',
          );
          return;
        }
        window.showToast?.(
          response.message || t('sync.server.trackRemoved', { defaultValue: 'Track removed' }),
          'success',
        );
        playlistIdRef.current = response.new_playlist_id || playlistIdRef.current;
        setTracks((current) => applyRemovedTrack(current, index));
      } catch (error) {
        window.showToast?.(
          t('sync.server.errorLine', {
            defaultValue: 'Error: {{message}}',
            message:
              error instanceof Error
                ? error.message
                : t('sync.server.unknownError', { defaultValue: 'unknown error' }),
          }),
          'error',
        );
      }
    },
    [playlist.name, tracks, t],
  );

  /**
   * Break a wrong pairing. The playlist is not edited: the source row goes back
   * to missing and the server track stays as an extra, and the backend files
   * the pairing as rejected so it is never auto-matched again.
   */
  const unmatchTrack = useCallback(
    async (index: number) => {
      const track = tracks[index];
      if (!track || !canUnmatch(track)) return;
      try {
        const response = await unmatchServerTrack(
          playlistIdRef.current,
          playlist.name,
          track.source_track?.source_track_id ?? '',
          track.server_track?.id ?? '',
        );
        if (!response.success) {
          window.showToast?.(
            response.error ||
              t('sync.server.failedToRemoveMatch', { defaultValue: 'Failed to remove the match' }),
            'error',
          );
          return;
        }
        window.showToast?.(
          t('sync.server.matchRemoved', {
            defaultValue: 'Match removed. The track stays in the playlist.',
          }),
          'success',
        );
        setTracks((current) => applyUnmatchedTrack(current, index));
      } catch (error) {
        window.showToast?.(
          t('sync.server.errorLine', {
            defaultValue: 'Error: {{message}}',
            message:
              error instanceof Error
                ? error.message
                : t('sync.server.unknownError', { defaultValue: 'unknown error' }),
          }),
          'error',
        );
      }
    },
    [playlist.name, tracks, t],
  );

  /**
   * _alignPlaylist (448-482). Order-only: the matched server ids are sent in
   * SOURCE order and the backend rewrites the playlist into exactly that
   * sequence, keeping or dropping the extras. Missing tracks are never added —
   * that is a normal sync's job.
   */
  const alignPlaylist = useCallback(
    async (keepExtras: boolean) => {
      // 453: no playlist, nothing to align.
      if (!playlistIdRef.current) return;
      const matchedIds = alignMatchedIds(tracks);
      if (matchedIds.length === 0) {
        // 458: 'warning', not 'error' — nothing went wrong, there is just
        // nothing an order-only rewrite could act on.
        window.showToast?.(
          t('sync.server.nothingToAlign', { defaultValue: 'Nothing to align' }),
          'warning',
        );
        return;
      }
      try {
        const response = await alignServerPlaylist(
          playlistIdRef.current,
          playlist.name,
          matchedIds,
          keepExtras,
        );
        if (!response.success) {
          // 477: the modal STAYS open on failure, so the user can retry.
          window.showToast?.(
            response.error || t('sync.server.alignFailed', { defaultValue: 'Align failed' }),
            'error',
          );
          return;
        }
        window.showToast?.(
          t('sync.server.orderAligned', {
            defaultValue: 'Playlist order aligned ({{count}} tracks)',
            count: response.track_count,
          }),
          'success',
        );
        setShowOrder(false);
        // 475 _serverEditorRefresh: a reorder invalidates order_status and the
        // server column's numbering, so this one really does reload — unlike
        // the row writes, there is nothing to patch in place.
        void loadCompare();
      } catch (error) {
        window.showToast?.(
          t('sync.server.alignFailedWithError', {
            defaultValue: 'Align failed: {{message}}',
            message:
              error instanceof Error
                ? error.message
                : t('sync.server.unknownError', { defaultValue: 'unknown error' }),
          }),
          'error',
        );
      }
    },
    [loadCompare, playlist.name, tracks, t],
  );

  /** exportServerPlaylistM3U (632-696). */
  const exportM3u = useCallback(async () => {
    const m3uTracks = serverM3uTracks(tracks);
    // 652-655: the guard runs BEFORE the button is touched, so an empty
    // playlist never shows the exporting state at all.
    if (m3uTracks.length === 0) {
      window.showToast?.(
        t('sync.server.noServerTracksToExport', { defaultValue: 'No server tracks to export' }),
        'warning',
      );
      return;
    }
    setExporting(true);
    try {
      const data = await exportServerM3u(playlist.name, m3uTracks);
      downloadM3u(data.m3u_content || '', m3uFileName(playlist.name));
      const found = data.stats?.found != null ? data.stats.found : m3uTracks.length;
      // 690: the toast names the playlist WITHOUT the 'Playlist' fallback the
      // body and the filename both use — a nameless playlist really does read
      // 'Exported M3U: (3 tracks)'. Transcribed, not tidied.
      window.showToast?.(
        t('sync.server.exportedM3u', {
          defaultValue: 'Exported M3U: {{name}}{{note}}',
          name: playlist.name,
          note: m3uExportNote(found, m3uTracks.length),
        }),
        'success',
      );
    } catch (error) {
      window.showToast?.(
        t('sync.server.m3uExportFailed', {
          defaultValue: 'M3U export failed: {{message}}',
          message:
            error instanceof Error
              ? error.message
              : t('sync.server.unknownError', { defaultValue: 'unknown error' }),
        }),
        'error',
      );
    } finally {
      setExporting(false);
    }
  }, [playlist.name, tracks, t]);

  /**
   * Delete the whole server playlist. The id sent is playlistIdRef.current,
   * not playlist.id — every edit in this session may have recreated the
   * playlist under a new id, and the ref is where those land. On success the
   * editor closes via onBack(); the list view remounts and re-fetches on
   * mount, so the deleted playlist is gone from it with no extra wiring.
   */
  const deletePlaylist = useCallback(async () => {
    // The SoulSync confirm dialog, never window.confirm.
    const confirmed = await window.showConfirmDialog?.({
      title: t('sync.server.removeFromServer', { defaultValue: 'Remove from Server' }),
      message: t('sync.server.deleteConfirmMessage', {
        defaultValue:
          'Delete the playlist "{{name}}" from the server? This does not touch the music files, or any mirrored source playlist.',
        name: playlist.name,
      }),
      confirmText: t('sync.server.deleteConfirmButton', { defaultValue: 'Delete' }),
      destructive: true,
    });
    if (!confirmed) return;
    setDeleting(true);
    try {
      const response = await deleteServerPlaylist(playlistIdRef.current, playlist.name);
      if (!response.success) {
        window.showToast?.(
          response.error ||
            t('sync.server.failedToDeletePlaylist', { defaultValue: 'Failed to delete playlist' }),
          'error',
        );
        return;
      }
      window.showToast?.(
        t('sync.server.deletedFromServer', {
          defaultValue: 'Deleted from server: {{name}}',
          name: playlist.name,
        }),
        'success',
      );
      onBack();
    } catch (error) {
      window.showToast?.(
        t('sync.server.deleteFailed', {
          defaultValue: 'Delete failed: {{message}}',
          message:
            error instanceof Error
              ? error.message
              : t('sync.server.unknownError', { defaultValue: 'unknown error' }),
        }),
        'error',
      );
    } finally {
      setDeleting(false);
    }
  }, [playlist.name, onBack, t]);

  const adopt = useCallback(async () => {
    setAdopting(true);
    try {
      const result = await adoptServerPlaylist(playlistIdRef.current, playlist.name);
      if (!result.success) {
        window.showToast?.(
          result.error ||
            t('sync.server.couldNotAdopt', { defaultValue: 'Could not adopt the playlist' }),
          'error',
        );
        return;
      }
      const skipped = result.skipped
        ? t('sync.server.adoptedSkipped', {
            defaultValue: ', {{count}} without an artist left out',
            count: result.skipped,
          })
        : '';
      window.showToast?.(
        t('sync.server.adoptedToast', {
          defaultValue: 'Added to My Playlists: {{name}} ({{count}} tracks{{skipped}})',
          name: result.name,
          count: result.track_count,
          skipped,
        }),
        'success',
      );
      const matches = await fetchMirroredMatches(playlist.name, playlistIdRef.current);
      onAdopted?.(matches.find((m) => m.id === result.id) ?? matches[0] ?? null);
    } catch (error) {
      window.showToast?.(
        t('sync.server.adoptFailed', {
          defaultValue: 'Adopt failed: {{message}}',
          message:
            error instanceof Error
              ? error.message
              : t('sync.server.unknownError', { defaultValue: 'unknown error' }),
        }),
        'error',
      );
    } finally {
      setAdopting(false);
    }
  }, [playlist.name, onAdopted, t]);

  const tagMood = useCallback(async () => {
    const tag = tagText.trim();
    if (!tag) return;
    setTagging(true);
    try {
      const result = await tagServerPlaylistMood(playlistIdRef.current, playlist.name, tag);
      if (!result.success) {
        window.showToast?.(
          result.error ||
            t('sync.server.couldNotTagSongs', { defaultValue: 'Could not tag the songs' }),
          'error',
        );
        return;
      }
      window.showToast?.(
        t('sync.server.taggingSongs', {
          count: result.total ?? 0,
          mood: tag,
          defaultValue_one: 'Tagging {{count}} song with the mood "{{mood}}" in Plex',
          defaultValue_other: 'Tagging {{count}} songs with the mood "{{mood}}" in Plex',
        }),
        'success',
      );
      setTagOpen(false);
    } catch (error) {
      window.showToast?.(
        t('sync.server.taggingFailed', {
          defaultValue: 'Tagging failed: {{message}}',
          message:
            error instanceof Error
              ? error.message
              : t('sync.server.unknownError', { defaultValue: 'unknown error' }),
        }),
        'error',
      );
    } finally {
      setTagging(false);
    }
  }, [tagText, playlist.name, t]);

  const stats = compareStats(tracks);
  const outOfOrder = Boolean(data?.order_status?.out_of_order);
  const serverLabel = compareServerLabel(data?.server_type);

  /**
   * 715-721: the filter HIDES rows, it never drops them. That matters — the
   * two columns are paired by index, so removing a row from one side would
   * slide the other side out of alignment.
   */
  const shared = sharedServerRows(tracks);
  // the pill is gone once nothing is shared any more: fall back to everything
  const shown: CompareFilter = filter === 'shared' && shared.size === 0 ? 'all' : filter;
  const isHidden = (track: CompareTrack, index: number) =>
    shown === 'shared' ? !shared.has(index) : shown !== 'all' && track.match_status !== shown;

  return (
    <div id="server-editor">
      {/* index.html 3255-3272. The vanilla only FILLED this markup, so the
          classes here are not decoration: every one of them carries a rule in
          style.css (61126-61367). Emitting the ids alone — which is what the
          first pass did, because the ids are what the vanilla JS looked up —
          leaves the whole view unstyled while every id still resolves. */}
      <div className="server-editor-header">
        <button type="button" className="server-editor-back" onClick={onBack}>
          {t('sync.server.backButton', { defaultValue: '← Back' })}
        </button>
        <div className="server-editor-info">
          <h4 className="server-editor-name" id="server-editor-name">
            {playlist.name}
          </h4>
          <span className="server-editor-meta" id="server-editor-meta">
            {meta}
          </span>
        </div>
        {/* 356-367: the stats live INSIDE the header, between the name and the
            refresh button — not below the banner. */}
        <div className="server-editor-stats" id="server-editor-stats">
          <div className="server-editor-stat">
            <div className="server-editor-stat-num matched">{stats.matched}</div>
            <div className="server-editor-stat-label">
              {t('sync.server.statMatched', { defaultValue: 'Matched' })}
            </div>
          </div>
          <div className="server-editor-stat">
            <div className="server-editor-stat-num missing">{stats.missing}</div>
            <div className="server-editor-stat-label">
              {t('sync.server.statMissing', { defaultValue: 'Missing' })}
            </div>
          </div>
          {/* 366: the Extra tile appears only when there are any. */}
          {stats.extra > 0 && (
            <div className="server-editor-stat">
              <div className="server-editor-stat-num extra">{stats.extra}</div>
              <div className="server-editor-stat-label">
                {t('sync.server.statExtra', { defaultValue: 'Extra' })}
              </div>
            </div>
          )}
        </div>
        {/* _serverEditorRefresh (630-632) re-opens the view, which is a refetch
            and nothing else. It was missing entirely from the first pass. */}
        <button
          type="button"
          className="server-editor-refresh"
          title={t('sync.server.refetchFromServer', { defaultValue: 'Re-fetch from server' })}
          onClick={() => void loadCompare()}
        >
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M21 2v6h-6M3 12a9 9 0 0115.356-6.356L21 8M3 22v-6h6M21 12a9 9 0 01-15.356 6.356L3 16" />
          </svg>
        </button>
      </div>

      {/* 304-306: only when there is no mirrored source at all. The copy is the
          markup's own — the vanilla never wrote this text, it just unhid it. */}
      {data && !mirrored && (
        <div id="server-no-source-banner" className="server-no-source-banner">
          {playlist.readonly ? (
            <span>
              {t('sync.server.readOnlyBanner', {
                defaultValue:
                  "Read-only on the server (a smart playlist, or one you can't edit). The server builds it, so it stays as it is.",
              })}
            </span>
          ) : (
            <>
              <span>
                {t('sync.server.adoptBanner', {
                  defaultValue:
                    'Made outside SoulSync. Adopt it to manage it here: it joins My Playlists under the same name, and syncing it updates this playlist.',
                })}
              </span>
              <button
                type="button"
                className="server-adopt-btn"
                disabled={adopting}
                onClick={() => void adopt()}
              >
                {adopting
                  ? t('sync.server.adopting', { defaultValue: 'Adopting…' })
                  : t('sync.server.adoptButton', { defaultValue: 'Adopt into My Playlists' })}
              </button>
            </>
          )}
        </div>
      )}

      <div className="server-editor-filters">
        {FILTERS.map((f) => (
          <button
            type="button"
            key={f}
            className={`discog-filter${shown === f ? ' active' : ''}`}
            data-filter={f}
            onClick={() => setFilter(f)}
          >
            {compareFilterLabel(f, stats)}
          </button>
        ))}
        {shared.size > 0 ? (
          <button
            type="button"
            className={`discog-filter${shown === 'shared' ? ' active' : ''}`}
            data-filter="shared"
            title={t('sync.server.sharedFilterTitle', {
              defaultValue: 'Source tracks matched to the same song on the server',
            })}
            onClick={() => setFilter('shared')}
          >
            {compareSharedLabel(shared.size)}
          </button>
        ) : null}
        {data?.can_tag ? (
          <button
            type="button"
            className="discog-filter server-editor-tag"
            style={{ marginLeft: 'auto' }}
            aria-expanded={tagOpen}
            title={t('sync.server.tagButtonTitle', {
              defaultValue: 'Add a Plex mood to every song here, to build a smart playlist on it',
            })}
            onClick={() => {
              setTagText((text) => text || playlist.name);
              setTagOpen((o) => !o);
            }}
          >
            {t('sync.server.tagButton', { defaultValue: 'Tag in Plex' })}
          </button>
        ) : null}
        {/* The export button is the fifth pill in this row, pushed right — NOT
            a header button. 657/694: the label IS the button state. */}
        <button
          type="button"
          className="discog-filter server-editor-export"
          id="server-editor-export-btn"
          style={{ marginLeft: data?.can_tag ? undefined : 'auto' }}
          disabled={exporting}
          title={t('sync.server.exportButtonTitle', {
            defaultValue: 'Export this server playlist as an M3U file (for Music Assistant etc.)',
          })}
          onClick={() => void exportM3u()}
        >
          {exporting
            ? t('sync.server.exporting', { defaultValue: '⏳ Exporting…' })
            : t('sync.server.exportButton', { defaultValue: '📋 Export M3U' })}
        </button>
        {/* Sits beside export, same pill styling. Works on any server
            playlist, SoulSync-made or not. */}
        <button
          type="button"
          className="discog-filter server-editor-delete"
          id="server-editor-delete-btn"
          disabled={deleting}
          title={t('sync.server.deleteButtonTitle', {
            defaultValue: 'Delete this playlist from the media server',
          })}
          onClick={() => void deletePlaylist()}
        >
          {deleting
            ? t('sync.server.removing', { defaultValue: '⏳ Removing…' })
            : t('sync.server.removeFromServerButton', { defaultValue: '🗑️ Remove from Server' })}
        </button>
      </div>

      {tagOpen ? (
        <div className="server-tag-row">
          <label className="server-tag-label">
            {t('sync.server.moodLabel', { defaultValue: 'Mood' })}
            <input
              className="server-tag-input"
              value={tagText}
              maxLength={100}
              onChange={(e) => setTagText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void tagMood();
              }}
            />
          </label>
          <button
            type="button"
            className="server-adopt-btn"
            disabled={tagging || !tagText.trim()}
            onClick={() => void tagMood()}
          >
            {tagging
              ? t('sync.server.tagging', { defaultValue: 'Tagging…' })
              : t('sync.server.tagEverySong', { defaultValue: 'Tag every song' })}
          </button>
          <span className="server-tag-hint">
            {t('sync.server.tagHint', {
              defaultValue:
                'Adds the mood in Plex only, never to your files. Then make a smart playlist on Mood is {{mood}} and add rating rules on top.',
              mood: tagText.trim() || '…',
            })}
          </span>
        </div>
      ) : null}

      <div className="server-compare-columns">
        <div className="server-compare-col source" id="server-col-source">
          <div className="server-col-header">
            <span className="server-col-icon" id="server-col-source-icon">
              {mirrored ? compareSourceIcon(mirrored.source) : '📋'}
            </span>
            <span className="server-col-label" id="server-col-source-label">
              {compareSourceLabel(mirrored?.source, Boolean(mirrored))}
            </span>
            <span className="server-col-count" id="server-col-source-count">
              {t('sync.server.tracksCount', {
                count: data?.source_track_count || 0,
                defaultValue: '{{count}} tracks',
              })}
            </span>
          </div>
          <div
            className="server-col-scroll"
            id="server-col-source-scroll"
            ref={sourceScroll}
            onScroll={() => syncScroll(sourceScroll.current, serverScroll.current)}
          >
            {data ? (
              tracks.map((track, index) => (
                <SourceRow
                  key={index}
                  track={track}
                  index={index}
                  hidden={isHidden(track, index)}
                  highlighted={highlighted === index}
                  onSelect={() => selectPair(index, 'source')}
                />
              ))
            ) : (
              <div
                style={{
                  textAlign: 'center',
                  padding: 30,
                  color: 'var(--white-a20)',
                  fontSize: 12,
                }}
              >
                {t('sync.server.loading', { defaultValue: 'Loading...' })}
              </div>
            )}
          </div>
        </div>

        <div className="server-compare-col server" id="server-col-server">
          <div className="server-col-header">
            <span className="server-col-icon" id="server-col-server-icon">
              {compareServerIcon(data?.server_type)}
            </span>
            <span className="server-col-label" id="server-col-server-label">
              {serverLabel}
            </span>
            <span className="server-col-count" id="server-col-server-count">
              {t('sync.server.tracksCount', {
                count: data?.server_track_count || 0,
                defaultValue: '{{count}} tracks',
              })}{' '}
              {outOfOrder && (
                <button
                  type="button"
                  className="server-order-badge"
                  title={t('sync.server.outOfOrderTitle', {
                    defaultValue:
                      'These tracks match the source, but the playlist is in a different order on {{server}}. Click to view the actual server order.',
                    server: serverLabel,
                  })}
                  onClick={() => setShowOrder(true)}
                >
                  {t('sync.server.outOfOrderBadge', { defaultValue: '⚠ out of order' })}
                </button>
              )}
            </span>
          </div>
          <div
            className="server-col-scroll"
            id="server-col-server-scroll"
            ref={serverScroll}
            onScroll={() => syncScroll(serverScroll.current, sourceScroll.current)}
          >
            {data ? (
              tracks.map((track, index) => (
                <ServerRow
                  key={index}
                  track={track}
                  index={index}
                  hidden={isHidden(track, index)}
                  highlighted={highlighted === index}
                  sharedWith={shared.get(index)}
                  onSelect={() => selectPair(index, 'server')}
                  onSwap={(i) => openSearch(i, 'replace')}
                  onUnmatch={(i) => void unmatchTrack(i)}
                  onRemove={(i, id) => void removeTrack(i, id)}
                  onFindAndAdd={(i) => openSearch(i, 'add')}
                />
              ))
            ) : (
              <div
                style={{
                  textAlign: 'center',
                  padding: 30,
                  color: 'var(--white-a20)',
                  fontSize: 12,
                }}
              >
                {t('sync.server.loading', { defaultValue: 'Loading...' })}
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="server-editor-footer" id="server-editor-footer">
        {compareFooterText(stats)}
        {shared.size > 0 ? ` · ${compareSharedText(shared)}` : ''}
      </div>

      {showOrder && (
        <ServerOrderModal
          order={(data?.server_order ?? []) as ServerOrderTrack[]}
          serverType={data?.server_type}
          onClose={() => setShowOrder(false)}
          onAlign={(keepExtras) => void alignPlaylist(keepExtras)}
        />
      )}

      {/* 761-762: each open builds a fresh overlay, so the key remounts it
          rather than re-seeding a live one. */}
      {search && tracks[search.index] && (
        <ServerSearchOverlay
          key={`${search.index}-${search.mode}`}
          track={tracks[search.index]}
          mode={search.mode}
          onClose={() => setSearch(null)}
          onSelect={selectSearchResult}
        />
      )}
    </div>
  );
}

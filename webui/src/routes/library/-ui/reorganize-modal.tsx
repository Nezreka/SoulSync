import { useQuery, useQueryClient } from '@tanstack/react-query';
import { HTTPError } from 'ky';
import { useEffect, useState, type ReactNode } from 'react';

import { useTranslation } from '@/i18n';

import type {
  LibraryV2ReorganizeQueueItem,
  LibraryV2ReorganizeTrackPreview,
} from '../-library-v2.types';

import {
  applyLibraryV2AlbumReorganize,
  applyLibraryV2ArtistReorganizeAll,
  fetchLibraryV2ReorganizeQueueSnapshot,
  LIBRARY_V2_QUERY_KEY,
  previewLibraryV2AlbumReorganize,
  RENAME_CHECK_QUERY_KEY,
} from '../-library-v2.api';
import { FilePathCellBody } from './file-path-cell';
import styles from './library-v2-page.module.css';
import { LibraryToolDialog } from './tool-dialog';

const TERMINAL_QUEUE_STATUSES: ReadonlySet<LibraryV2ReorganizeQueueItem['status']> = new Set([
  'done',
  'failed',
  'cancelled',
]);

/** Poll the (legacy, shared) reorganize queue for one item by ``queueId``
 *  until it reaches a terminal status (deep-dive G7) — turns "N queued"
 *  fire-and-forget into visible live progress. Stops polling once terminal;
 *  a `null` queueId is a no-op. */
function useReorganizeQueueItem(queueId: string | null): LibraryV2ReorganizeQueueItem | null {
  const [item, setItem] = useState<LibraryV2ReorganizeQueueItem | null>(null);

  useEffect(() => {
    setItem(null);
    if (!queueId) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    async function poll() {
      try {
        const snapshot = await fetchLibraryV2ReorganizeQueueSnapshot();
        if (cancelled) return;
        const all = [snapshot.active, ...snapshot.queued, ...snapshot.recent];
        const found = all.find((i) => i?.queueId === queueId) ?? null;
        setItem(found);
        if (found && TERMINAL_QUEUE_STATUSES.has(found.status)) return;
      } catch {
        // Network blip — keep the last known status, retry.
      }
      if (!cancelled) timer = setTimeout(() => void poll(), 1500);
    }
    void poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [queueId]);

  return item;
}

type PreviewTrack = LibraryV2ReorganizeTrackPreview & { release_title?: string };

/** #2194: a release with nothing left to plan (removed, or its files gone
 *  since the page loaded) answers 404. In the all-releases scope that one
 *  release is passed over and named, instead of failing every other one. */
function releaseIsGone(error: unknown): boolean {
  return error instanceof HTTPError && error.response.status === 404;
}

/** a release's files of its own: tracks_present also counts audio held under
 *  another release, which renaming this one can't move */
function releaseFiles(album: { tracks_present: number; own_files_present?: number }): number {
  return album.own_files_present ?? album.tracks_present;
}

/** Compact status line for a polled queue item — queued/running/done/failed. */
function ReorganizeQueueStatusLine({ item }: { item: LibraryV2ReorganizeQueueItem | null }) {
  const { t } = useTranslation();
  if (!item) return null;
  if (item.status === 'queued') {
    return (
      <div className={styles.inlineLoading}>
        {t('library.reorganize.queueWaiting', {
          defaultValue: 'Waiting in the rename / organize queue…',
        })}
      </div>
    );
  }
  if (item.status === 'running') {
    const total = item.progressTotal || 0;
    const done = item.progressProcessed || 0;
    const pct = total > 0 ? Math.round((done / total) * 100) : 0;
    return (
      <div className={styles.inlineLoading}>
        {t('library.reorganize.renamingOrganizing', { defaultValue: 'Renaming / organizing' })}
        {total > 0 ? ` (${done}/${total} · ${pct}%)` : '…'}
        {item.currentTrack ? ` — ${item.currentTrack}` : ''}
      </div>
    );
  }
  if (item.status === 'done') {
    return (
      <div className={`${styles.grabBanner} ${styles.grab_ok}`}>
        {t('library.reorganize.finished', {
          defaultValue: 'Rename / Organize finished{{status}}.',
          status: item.resultStatus ? ` (${item.resultStatus})` : '',
        })}
      </div>
    );
  }
  if (item.status === 'cancelled') {
    return (
      <div className={styles.searchError}>
        {t('library.reorganize.cancelled', { defaultValue: 'Rename / Organize cancelled.' })}
      </div>
    );
  }
  return (
    <div className={styles.searchError}>
      {t('library.reorganize.failed', {
        defaultValue: 'Rename / Organize failed{{status}}.',
        status: item.resultStatus ? ` (${item.resultStatus})` : '',
      })}
    </div>
  );
}

/** Legacy per-album reorganize parity (docs §50): live preview of
 *  current-vs-proposed file paths, then apply — enqueued
 *  onto the same reorganize queue the legacy Enhanced View uses. */
export function AlbumReorganizeModal({
  albumId,
  albumTitle,
  onClose,
  releasePicker,
  bulkAction,
  allReleases,
}: {
  albumId: number;
  albumTitle: string;
  onClose: () => void;
  releasePicker?: ReactNode;
  bulkAction?: ReactNode;
  allReleases?: {
    artistId: number;
    artistName: string;
    albums: Array<{ id: number; title: string }>;
  };
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notQueuedReason, setNotQueuedReason] = useState<string | null>(null);
  const [queueId, setQueueId] = useState<string | null>(null);
  const [showUnchanged, setShowUnchanged] = useState(false);
  const queueItem = useReorganizeQueueItem(queueId);
  const [bulkResult, setBulkResult] = useState<string | null>(null);
  const [watchingBulk, setWatchingBulk] = useState(false);
  const bulkProgress = useArtistReorganizeQueueProgress(
    allReleases?.artistName ?? '',
    watchingBulk,
  );

  // #2141: the artist page's "to rename" counts are stale once files moved
  const finished =
    queueItem?.status === 'done' ||
    (watchingBulk && bulkProgress !== null && !bulkProgress.running && bulkProgress.queued === 0);
  useEffect(() => {
    if (finished) void queryClient.invalidateQueries({ queryKey: RENAME_CHECK_QUERY_KEY });
  }, [finished, queryClient]);

  // The plan is computed from the catalogue, so it does not vary by source or
  // mode and the query key has nothing else to depend on.
  const previewQuery = useQuery({
    queryKey: allReleases
      ? [
          ...LIBRARY_V2_QUERY_KEY,
          'reorganize-preview-all',
          allReleases.artistId,
          allReleases.albums.map((a) => a.id),
        ]
      : [...LIBRARY_V2_QUERY_KEY, 'reorganize-preview', albumId],
    queryFn: async (): Promise<{ tracks: PreviewTrack[]; skipped?: string[] }> => {
      if (!allReleases) return previewLibraryV2AlbumReorganize(albumId, {});
      const tracks: PreviewTrack[] = [];
      const skipped: string[] = [];
      // Bound file-reading work while loading every release in the selected scope.
      for (let offset = 0; offset < allReleases.albums.length; offset += 4) {
        const batch = await Promise.all(
          allReleases.albums.slice(offset, offset + 4).map(async (album) => {
            try {
              const preview = await queryClient.fetchQuery({
                queryKey: [...LIBRARY_V2_QUERY_KEY, 'reorganize-preview', album.id],
                queryFn: () => previewLibraryV2AlbumReorganize(album.id, {}),
              });
              return preview.tracks.map((track) => ({ ...track, release_title: album.title }));
            } catch (caught) {
              if (!releaseIsGone(caught)) throw caught;
              skipped.push(album.title);
              return [];
            }
          }),
        );
        tracks.push(...batch.flat());
      }
      return { tracks, skipped };
    },
  });

  async function apply() {
    setBusy(true);
    setError(null);
    try {
      if (allReleases) {
        const result = await applyLibraryV2ArtistReorganizeAll(allReleases.artistId, {});
        setBulkResult(
          t('library.reorganize.releasesQueued', {
            count: result.enqueued,
            extra: result.alreadyQueued
              ? t('library.reorganize.alreadyQueuedSuffix', {
                  defaultValue: ' · {{n}} already queued',
                  n: result.alreadyQueued,
                })
              : '',
            defaultValue_one: '{{count}} release queued{{extra}}.',
            defaultValue_other: '{{count}} releases queued{{extra}}.',
          }),
        );
        setWatchingBulk(result.enqueued > 0);
        await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
        return;
      }
      const result = await applyLibraryV2AlbumReorganize(albumId, {});
      if (result.queueId) {
        setQueueId(result.queueId);
      } else {
        setNotQueuedReason(
          result.reason === 'already_queued'
            ? t('library.reorganize.alreadyQueued', { defaultValue: 'already queued' })
            : (result.reason ??
                t('library.reorganize.unknownReason', { defaultValue: 'unknown reason' })),
        );
      }
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : t('library.reorganize.failedShort', { defaultValue: 'Rename / Organize failed' }),
      );
    } finally {
      setBusy(false);
    }
  }

  const applied = queueId !== null || notQueuedReason !== null || bulkResult !== null;
  const tracks: PreviewTrack[] = previewQuery.data?.tracks ?? [];
  const skippedReleases = previewQuery.data?.skipped ?? [];
  const moving = tracks.filter(
    (t) => t.matched && !t.unchanged && !t.collision && Boolean(t.new_path_abs || t.new_path),
  );
  const unchangedCount = tracks.filter((track) => track.unchanged).length;
  const blockedCount = tracks.length - moving.length - unchangedCount;
  const visibleTracks = tracks.filter((t) => showUnchanged || !t.unchanged || moving.length === 0);

  return (
    <LibraryToolDialog
      title={t('library.reorganize.previewTitle', {
        defaultValue: 'Preview Rename / Organize — {{album}}',
        album: albumTitle,
      })}
      description={t('library.reorganize.description', {
        defaultValue:
          'File and folder names follow your organization template. Tags are left alone.',
      })}
      onClose={onClose}
      footer={
        <div className={styles.modalActions}>
          {bulkAction}
          <span className={styles.modalActionsText}>
            {t('library.reorganize.readyCount', {
              defaultValue: '{{n}} ready',
              n: moving.length,
            })}{' '}
            ·{' '}
            {t('library.reorganize.unchangedCount', {
              defaultValue: '{{n}} unchanged',
              n: unchangedCount,
            })}
            {blockedCount
              ? t('library.reorganize.skippedSuffix', {
                  defaultValue: ' · {{n}} skipped (see status)',
                  n: blockedCount,
                })
              : ''}
          </span>
          <button type="button" className={styles.btnGhost} onClick={onClose}>
            {applied
              ? t('common.action.close', { defaultValue: 'Close' })
              : t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button
            type="button"
            className={styles.btnPrimary}
            disabled={busy || moving.length === 0 || previewQuery.isError || applied}
            onClick={() => void apply()}
          >
            {busy
              ? t('library.reorganize.queueing', { defaultValue: 'Queueing…' })
              : t('library.reorganize.renameOrganizeCount', {
                  defaultValue: 'Rename / Organize ({{n}})',
                  n: moving.length,
                })}
          </button>
        </div>
      }
    >
      <div className={styles.previewToolbar}>
        {releasePicker || (
          <span>
            {previewQuery.isLoading
              ? t('library.reorganize.computingPaths', { defaultValue: 'Computing paths…' })
              : moving.length
                ? t('library.reorganize.filesWillMove', {
                    count: moving.length,
                    defaultValue_one: '{{count}} file will move',
                    defaultValue_other: '{{count}} files will move',
                  })
                : blockedCount
                  ? t('library.reorganize.noFilesReady', {
                      defaultValue: 'No files ready — review the status column',
                    })
                  : t('library.reorganize.noPathChanges', {
                      defaultValue: 'No path changes needed',
                    })}
          </span>
        )}
        <label className={styles.checkOption}>
          <input
            type="checkbox"
            checked={showUnchanged}
            onChange={(e) => setShowUnchanged(e.target.checked)}
          />
          {t('library.reorganize.showUnchanged', { defaultValue: 'Show unchanged' })}
        </label>
      </div>

      {notQueuedReason ? (
        <div className={styles.searchError}>
          {t('library.reorganize.notQueued', {
            defaultValue: 'Not queued ({{reason}}).',
            reason: notQueuedReason,
          })}
        </div>
      ) : null}
      {queueId ? <ReorganizeQueueStatusLine item={queueItem} /> : null}
      {bulkResult ? <div className={styles.grabBanner}>{bulkResult}</div> : null}
      {watchingBulk && bulkProgress ? (
        <div className={styles.previewQuiet}>
          {bulkProgress.running || bulkProgress.queued
            ? t('library.reorganize.bulkState', {
                defaultValue: '{{state}} · {{queued}} queued',
                state: bulkProgress.running
                  ? t('library.reorganize.renamingOrganizing', {
                      defaultValue: 'Renaming / organizing',
                    })
                  : t('library.reorganize.waiting', { defaultValue: 'Waiting' }),
                queued: bulkProgress.queued,
              })
            : t('library.reorganize.noReleasesRemain', {
                defaultValue: 'No queued or running releases remain for this artist.',
              })}
        </div>
      ) : null}
      {error ? <div className={styles.searchError}>{error}</div> : null}
      {skippedReleases.length ? (
        <div className={styles.previewQuiet}>
          {t('library.reorganize.skippedReleases', {
            count: skippedReleases.length,
            names: skippedReleases.join(', '),
            defaultValue_one: 'Skipped a release with no files left to rename: {{names}}',
            defaultValue_other:
              'Skipped {{count}} releases with no files left to rename: {{names}}',
          })}
        </div>
      ) : null}

      <div className={styles.resultsWrap}>
        {previewQuery.isLoading ? (
          <div className={styles.inlineLoading}>
            {t('library.reorganize.computingPreview', { defaultValue: 'Computing preview…' })}
          </div>
        ) : previewQuery.isError ? (
          <div className={styles.searchError}>
            {previewQuery.error instanceof Error
              ? previewQuery.error.message
              : t('library.reorganize.previewFailed', { defaultValue: 'Preview failed' })}
          </div>
        ) : tracks.length === 0 ? (
          <div className={styles.inlineLoading}>
            {t('library.reorganize.noTracks', { defaultValue: 'No tracks found.' })}
          </div>
        ) : (
          <table className={`${styles.trackTable} ${styles.reorganizeTable}`}>
            <thead>
              <tr>
                <th className={styles.colNum}>#</th>
                <th>{t('library.reorganize.titleColumn', { defaultValue: 'Title' })}</th>
                <th>{t('library.reorganize.currentPath', { defaultValue: 'Current path' })}</th>
                <th>
                  {t('library.reorganize.afterRename', {
                    defaultValue: 'After rename / organize',
                  })}
                </th>
                <th>{t('library.reorganize.status', { defaultValue: 'Status' })}</th>
              </tr>
            </thead>
            <tbody>
              {visibleTracks.map((track, i) => (
                <tr key={track.track_id ?? i}>
                  <td className={styles.colNum}>{track.track_number ?? '—'}</td>
                  <td>
                    {track.title || '—'}
                    {track.release_title ? (
                      <small className={styles.renameReleaseTitle}>{track.release_title}</small>
                    ) : null}
                  </td>
                  <td className={styles.pathComparison}>
                    <FilePathCellBody
                      path={track.current_path_abs || track.current_path}
                      display={track.current_path}
                    />
                  </td>
                  <td className={styles.pathComparison}>
                    <FilePathCellBody
                      path={track.new_path_abs || track.new_path}
                      display={track.new_path}
                    />
                  </td>
                  <td className={styles.qualityText}>
                    {track.collision ? (
                      <span className={styles.statusWarn}>
                        {t('library.reorganize.pathConflict', { defaultValue: 'Path conflict' })}
                      </span>
                    ) : track.unchanged ? (
                      <span className={styles.statusOk}>
                        {t('library.reorganize.unchanged', { defaultValue: 'unchanged' })}
                      </span>
                    ) : track.matched && (track.new_path_abs || track.new_path) ? (
                      <span className={styles.statusWarn}>
                        {t('library.reorganize.willMove', { defaultValue: 'will move' })}
                      </span>
                    ) : (
                      <span className={styles.statusWarn}>
                        {track.reason ??
                          t('library.reorganize.notMatched', { defaultValue: 'not matched' })}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </LibraryToolDialog>
  );
}

/** Poll the reorganize queue for this artist's still-pending items (deep-dive
 *  G7). The bulk enqueue endpoint only returns aggregate counts, not
 *  per-album queue ids, so this matches by `artistName` — a best-effort,
 *  read-only progress indicator, not an action target. Stops polling once
 *  nothing of this artist's is queued or running. */
function useArtistReorganizeQueueProgress(
  artistName: string,
  watch: boolean,
): { queued: number; running: boolean } | null {
  const [progress, setProgress] = useState<{ queued: number; running: boolean } | null>(null);

  useEffect(() => {
    if (!watch) {
      setProgress(null);
      return;
    }
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    async function poll() {
      try {
        const snapshot = await fetchLibraryV2ReorganizeQueueSnapshot();
        if (cancelled) return;
        const running = snapshot.active?.artistName === artistName;
        const queued = snapshot.queued.filter((i) => i.artistName === artistName).length;
        setProgress({ queued, running });
        if (!running && queued === 0) return;
      } catch {
        // Network blip — keep the last known status, retry.
      }
      if (!cancelled) timer = setTimeout(() => void poll(), 1500);
    }
    void poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [artistName, watch]);

  return progress;
}

/** Explicit bulk scope. Each release can be previewed before queueing all. */
export function ArtistReorganizeAllModal({
  artistId,
  artistName,
  onClose,
  onBack,
  albums = [],
}: {
  artistId: number;
  albums?: Array<{ id: number; title: string; tracks_present: number; own_files_present?: number }>;
  artistName: string;
  /** Dismiss the tool entirely. Always what the dialog's ✕ does. */
  onClose: () => void;
  /** Return to the per-release preview this was opened from, when there is
   *  one. Without it the footer's Cancel is the only exit and closes. */
  onBack?: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<string | null>(null);
  const [watching, setWatching] = useState(false);
  const [previewAlbum, setPreviewAlbum] = useState<{ id: number; title: string } | null>(null);
  const releasesWithFiles = albums.filter((a) => releaseFiles(a) > 0);
  const progress = useArtistReorganizeQueueProgress(artistName, watching);
  const finished = watching && progress !== null && !progress.running && progress.queued === 0;
  useEffect(() => {
    if (finished) void queryClient.invalidateQueries({ queryKey: RENAME_CHECK_QUERY_KEY });
  }, [finished, queryClient]);

  async function apply() {
    setBusy(true);
    setError(null);
    try {
      const r = await applyLibraryV2ArtistReorganizeAll(artistId, {});
      setResult(
        t('library.reorganize.queuedSummary', {
          defaultValue: '{{enqueued}} of {{total}} album(s) queued{{extra}}.',
          enqueued: r.enqueued,
          total: r.totalAlbums,
          extra: r.alreadyQueued
            ? t('library.reorganize.alreadyQueuedParen', {
                defaultValue: ' ({{n}} already queued)',
                n: r.alreadyQueued,
              })
            : '',
        }),
      );
      if (r.enqueued > 0) setWatching(true);
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : t('library.reorganize.failedShort', { defaultValue: 'Rename / Organize failed' }),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <LibraryToolDialog
      title={t('library.reorganize.renameAllTitle', {
        defaultValue: 'Rename / Organize All — {{artist}}',
        artist: artistName,
      })}
      description={t('library.reorganize.renameAllDescription', {
        defaultValue: 'Review individual releases, then queue the artist’s full library.',
      })}
      onClose={onClose}
      footer={
        <div className={styles.modalActions}>
          {/* Once the releases are queued there is nothing to go back for, so
              the button stops being a step backwards and dismisses the tool —
              previously it always returned to the per-release preview, which
              left "Close" unable to close anything. */}
          <button
            type="button"
            className={styles.btnGhost}
            onClick={result || !onBack ? onClose : onBack}
          >
            {result
              ? t('common.action.close', { defaultValue: 'Close' })
              : onBack
                ? t('library.reorganize.back', { defaultValue: 'Back' })
                : t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button
            type="button"
            className={styles.btnPrimary}
            disabled={busy || Boolean(result)}
            onClick={() => void apply()}
          >
            {busy
              ? t('library.reorganize.queueing', { defaultValue: 'Queueing…' })
              : t('library.reorganize.renameAllButton', {
                  defaultValue: 'Rename / Organize All Releases',
                })}
          </button>
        </div>
      }
    >
      <p className={styles.subtitle}>
        {t('library.reorganize.renameAllNote', {
          defaultValue:
            'Each release is queued individually. Preview a release below to review its proposed paths before starting the full operation.',
        })}
      </p>

      {releasesWithFiles.length ? (
        <div className={styles.reorganizeReleaseList}>
          {releasesWithFiles.map((album) => (
            <div key={album.id} className={styles.reorganizeRelease}>
              <div>
                <strong>{album.title}</strong>
                <span className={styles.previewQuiet}>
                  {t('library.reorganize.tracksWithFiles', {
                    count: releaseFiles(album),
                    defaultValue_one: '{{count}} track with files',
                    defaultValue_other: '{{count}} tracks with files',
                  })}
                </span>
              </div>
              <button
                type="button"
                className={styles.btnGhost}
                onClick={() => setPreviewAlbum(album)}
              >
                {t('library.reorganize.previewPaths', { defaultValue: 'Preview paths' })}
              </button>
            </div>
          ))}
        </div>
      ) : (
        <p className={styles.previewQuiet}>
          {t('library.reorganize.noPreviews', {
            defaultValue: 'No release previews available in this view.',
          })}
        </p>
      )}

      {result ? <div className={`${styles.grabBanner} ${styles.grab_ok}`}>{result}</div> : null}
      {watching ? (
        progress && progress.queued === 0 && !progress.running ? (
          <div className={`${styles.grabBanner} ${styles.grab_ok}`}>
            {t('library.reorganize.noReleasesRemain', {
              defaultValue: 'No queued or running releases remain for this artist.',
            })}
          </div>
        ) : (
          <div className={styles.inlineLoading}>
            {progress
              ? t('library.reorganize.moreQueued', {
                  defaultValue: '{{state}} — {{n}} more queued for this artist…',
                  state: progress.running
                    ? t('library.reorganize.renamingNow', {
                        defaultValue: 'Renaming / organizing now',
                      })
                    : t('library.reorganize.waitingInQueue', {
                        defaultValue: 'Waiting in queue',
                      }),
                  n: progress.queued,
                })
              : t('library.reorganize.checkingQueue', { defaultValue: 'Checking queue…' })}
          </div>
        )
      ) : null}
      {error ? <div className={styles.searchError}>{error}</div> : null}

      {previewAlbum ? (
        <AlbumReorganizeModal
          albumId={previewAlbum.id}
          albumTitle={previewAlbum.title}
          onClose={() => setPreviewAlbum(null)}
        />
      ) : null}
    </LibraryToolDialog>
  );
}

/** Artist entry point opens an actual path preview; switching releases resets
 * only that release's queue state. Bulk actions retain their explicit scope. */
export function ArtistRenamePreviewModal({
  artistId,
  artistName,
  albums,
  onClose,
}: {
  artistId: number;
  artistName: string;
  albums: Array<{
    id: number;
    title: string;
    tracks_present: number;
    own_files_present?: number;
  }>;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const releases = albums.filter((album) => releaseFiles(album) > 0);
  const [selectedId, setSelectedId] = useState('all');
  const selected = releases.find((album) => String(album.id) === selectedId);
  if (!releases.length)
    return (
      <LibraryToolDialog
        title={t('library.reorganize.previewTitle', {
          defaultValue: 'Preview Rename / Organize — {{album}}',
          album: artistName,
        })}
        onClose={onClose}
      >
        <div className={styles.inlineLoading}>
          {t('library.reorganize.noReleases', {
            defaultValue: 'No releases with files to rename or organize.',
          })}
        </div>
      </LibraryToolDialog>
    );
  return (
    <AlbumReorganizeModal
      key={selectedId}
      albumId={selected?.id ?? releases[0]!.id}
      albumTitle={
        selected?.title ??
        t('library.reorganize.allReleasesTitle', {
          defaultValue: '{{artist}} · All releases',
          artist: artistName,
        })
      }
      allReleases={selected ? undefined : { artistId, artistName, albums: releases }}
      onClose={onClose}
      releasePicker={
        <label className={styles.checkOption}>
          {t('library.reorganize.scope', { defaultValue: 'Scope' })}
          <select
            className={styles.select}
            aria-label={t('library.reorganize.previewRelease', { defaultValue: 'Preview release' })}
            value={selectedId}
            onChange={(e) => setSelectedId(e.target.value)}
          >
            <option value="all">
              {t('library.reorganize.allReleasesOption', {
                count: releases.length,
                defaultValue: 'All releases · {{count}} releases',
              })}
            </option>
            {releases.map((album) => (
              <option key={album.id} value={album.id}>
                {album.title} ·{' '}
                {t('library.reorganize.fileCount', {
                  count: releaseFiles(album),
                  defaultValue_one: '{{count}} file',
                  defaultValue_other: '{{count}} files',
                })}
              </option>
            ))}
          </select>
        </label>
      }
    />
  );
}

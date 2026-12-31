import { useEffect, useMemo, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { FindingAlbumGroup } from '../-tools.api';
import type { FindingTypeInfo } from '../-tools.groups';
import type { RepairFinding } from '../-tools.types';

import {
  albumFindingAction,
  fetchFindingTypes,
  fetchRepairFindings,
  reopenFinding,
} from '../-tools.api';
import {
  findingRedownloadTrackId,
  findingRowFixLabel,
  findingSeverityIcon,
  findingTypeLabel,
} from '../-tools.core';
import { describeFinding } from '../-tools.finding-copy';
import { VinylCoverFallback } from './album-cover-fallback';

export interface AlbumInspectionTrayProps {
  group: FindingAlbumGroup;
  status: string;
  /** the grid's own filters, so the tray lists what the card counted */
  jobId?: string;
  findingType?: string;
  onClose: () => void;
  onFixFinding: (finding: RepairFinding) => Promise<void>;
  onDismissFinding: (id: number) => Promise<void>;
  onInspectRedownload: (finding: RepairFinding) => void;
  onRefresh: () => void;
  onReopenFinding?: (id: number) => Promise<void>;
}

/** what the tray loads at most; the header says when a group holds more */
const TRAY_LIMIT = 100;

// before the served catalog loads, the client list is the only guess
const FALLBACK_DESTRUCTIVE = new Set(['corrupt_audio', 'fake_lossless', 'orphan_file']);

/** the group's identity as the server keys it, or null when it has none.
 *  the tray asks for exactly these rows and never searches by title: a
 *  short title like "FM" matched 100 other albums' findings, and the tray
 *  showed, fixed and dismissed those (review 5 W3-TU-1). */
export function groupIdentity(group: FindingAlbumGroup) {
  const groupBy = group.group_by === 'artist' ? 'artist' : 'album';
  const artist = group.artist == null ? '' : String(group.artist);
  const album = group.album == null ? '' : String(group.album);
  if (!artist || (groupBy === 'album' && !album)) return null;
  return { groupBy, artist, album: groupBy === 'album' ? album : null } as const;
}

export function AlbumInspectionTray({
  group,
  status,
  jobId,
  findingType,
  onClose,
  onFixFinding,
  onDismissFinding,
  onInspectRedownload,
  onRefresh,
  onReopenFinding,
}: AlbumInspectionTrayProps) {
  const { t } = useTranslation();
  const [findings, setFindings] = useState<RepairFinding[] | null>(null);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busyIds, setBusyIds] = useState<Set<number>>(new Set());
  const [actionError, setActionError] = useState<string | null>(null);
  const [types, setTypes] = useState<FindingTypeInfo[]>([]);

  const albumName = group.album || t('tools.tray.unknownAlbum', { defaultValue: 'Unknown Album' });
  const artistName =
    group.artist || t('tools.tray.unknownArtist', { defaultValue: 'Unknown Artist' });
  const coverArt = group.album_thumb_url || group.artist_thumb_url;
  const identity = groupIdentity(group);

  useEffect(() => {
    let live = true;
    void fetchFindingTypes().then((rows) => {
      if (live) setTypes(rows);
    });
    return () => {
      live = false;
    };
  }, []);

  const typeMap = useMemo(() => new Map(types.map((info) => [info.type, info])), [types]);

  /** the row's fix label. the served catalog decides, like the findings list
   *  does: the client list misses types the server can fix (corrupt audio
   *  with a track, mbid mismatch, path mismatch...), so those had no button
   *  here (review 5 W3-TU-1). the client list only covers the first load. */
  const rowFixLabel = (finding: RepairFinding): string | null => {
    const special = findingRowFixLabel(finding);
    if (
      special === i18nT('tools.core.openAlbum', { defaultValue: 'Open album' }) ||
      special === i18nT('tools.core.deleteFile', { defaultValue: 'Delete File' })
    ) {
      return special;
    }
    const info = typeMap.get(finding.finding_type);
    if (info) {
      return info.fixable ? info.verb || t('tools.tray.fix', { defaultValue: 'Fix' }) : null;
    }
    return special;
  };
  const isDestructive = (type: string) => {
    const info = typeMap.get(type);
    return info ? info.destructive : FALLBACK_DESTRUCTIVE.has(type);
  };

  const loadAlbumFindings = async () => {
    setLoading(true);
    setActionError(null);
    if (!identity) {
      // no exact identity, no rows: a guess is how another album's findings
      // got fixed from this tray
      setFindings([]);
      setTotal(0);
      setActionError(
        t('tools.tray.noIdentity', {
          defaultValue: 'This group has no artist or album name, so its issues can’t be matched.',
        }),
      );
      setLoading(false);
      return;
    }
    try {
      const result = await fetchRepairFindings({
        group: identity,
        jobId,
        findingType,
        status: status || 'pending',
        page: 0,
        limit: TRAY_LIMIT,
      });
      setFindings(result.items || []);
      setTotal(result.total || 0);
    } catch (err) {
      setFindings([]);
      setTotal(0);
      setActionError(
        (err as Error).message ||
          t('tools.tray.error.load', { defaultValue: 'Failed to load album issues' }),
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadAlbumFindings();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [group.key, group.group_by, status, jobId, findingType]);

  const handleFixOne = async (finding: RepairFinding) => {
    setBusyIds((prev) => new Set(prev).add(finding.id));
    try {
      await onFixFinding(finding);
      await loadAlbumFindings();
    } finally {
      setBusyIds((prev) => {
        const next = new Set(prev);
        next.delete(finding.id);
        return next;
      });
    }
  };

  const handleDismissOne = async (id: number) => {
    setBusyIds((prev) => new Set(prev).add(id));
    try {
      await onDismissFinding(id);
      await loadAlbumFindings();
    } finally {
      setBusyIds((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
    }
  };

  const handleReopenOne = async (id: number) => {
    setBusyIds((prev) => new Set(prev).add(id));
    try {
      if (onReopenFinding) {
        await onReopenFinding(id);
      } else {
        await reopenFinding(id);
      }
      await loadAlbumFindings();
      onRefresh();
      window.showToast?.(
        t('tools.tray.toast.reopened', {
          defaultValue: 'Issue reopened and moved back to Pending',
        }),
        'info',
      );
    } catch (err) {
      window.showToast?.(
        (err as Error).message ||
          t('tools.tray.error.reopen', { defaultValue: 'Failed to reopen issue' }),
        'error',
      );
    } finally {
      setBusyIds((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
    }
  };

  const markBusy = (ids: number[]) => setBusyIds(new Set(ids));

  const handleFixAllOnAlbum = async () => {
    if (!identity || !findings || findings.length === 0) return;
    const pending = findings.filter((f) => f.status === 'pending');
    // only what has a fix: the server skips the rest anyway
    const fixable = pending.filter((f) => Boolean(rowFixLabel(f)));
    if (fixable.length === 0) return;

    if (fixable.some((f) => isDestructive(f.finding_type))) {
      const confirmed = await window.showConfirmDialog?.({
        title: t('tools.tray.confirm.resolveTitle', { defaultValue: 'Resolve Album Issues' }),
        message: t('tools.tray.confirm.resolveMessage', {
          count: fixable.length,
          defaultValue:
            'This album has {{count}} issues, including files that will be moved to quarantine and re-downloaded. Proceed?',
        }),
        confirmText: t('tools.tray.confirm.resolveReplace', { defaultValue: 'Resolve & Replace' }),
        destructive: false,
      });
      if (!confirmed) return;
    }

    markBusy(fixable.map((f) => f.id));
    let message = '';
    let tone = 'success';
    try {
      // one call, scoped on the server: it fixes only this group's pending
      // rows among these ids, in bulk (never an explicit single fix, so the
      // album completeness gate can't wishlist other artists from here)
      const result = await albumFindingAction(
        'fix',
        identity,
        fixable.map((f) => f.id),
        { jobId, findingType },
      );
      const fixed = result.fixed ?? 0;
      const failed = result.failed ?? 0;
      message =
        failed > 0
          ? t('tools.tray.toast.resolvePartial', {
              fixed,
              total: result.total ?? fixable.length,
              album: albumName,
              failed,
              defaultValue: 'Fixed {{fixed}} of {{total}} issues on "{{album}}", {{failed}} failed',
            })
          : t('tools.tray.toast.resolved', {
              count: fixed,
              album: albumName,
              defaultValue_one: 'Resolved {{count}} issue on "{{album}}"',
              defaultValue_other: 'Resolved {{count}} issues on "{{album}}"',
            });
      if (failed > 0) tone = 'warning';
    } catch (err) {
      message =
        (err as Error).message ||
        t('tools.tray.error.resolve', { defaultValue: 'Failed to resolve album issues' });
      tone = 'error';
    }
    setBusyIds(new Set());
    await loadAlbumFindings();
    onRefresh();
    window.showToast?.(message, tone);
  };

  const handleDismissAllOnAlbum = async () => {
    if (!identity || !findings || findings.length === 0) return;
    const pending = findings.filter((f) => f.status === 'pending');
    if (pending.length === 0) return;
    markBusy(pending.map((f) => f.id));
    let message = '';
    let tone = 'info';
    try {
      const result = await albumFindingAction(
        'dismiss',
        identity,
        pending.map((f) => f.id),
        { jobId, findingType },
      );
      const updated = result.updated ?? 0;
      message = t('tools.tray.toast.dismissed', {
        count: updated,
        album: albumName,
        defaultValue_one: 'Dismissed {{count}} issue on "{{album}}"',
        defaultValue_other: 'Dismissed {{count}} issues on "{{album}}"',
      });
    } catch (err) {
      message =
        (err as Error).message ||
        t('tools.tray.error.dismiss', { defaultValue: 'Failed to dismiss album issues' });
      tone = 'error';
    }
    setBusyIds(new Set());
    await loadAlbumFindings();
    onRefresh();
    window.showToast?.(message, tone);
  };

  const handleReopenAllOnAlbum = async () => {
    if (!findings || findings.length === 0) return;
    const resolvedOrDismissed = findings.filter(
      (f) => f.status === 'resolved' || f.status === 'dismissed',
    );
    for (const f of resolvedOrDismissed) {
      setBusyIds((prev) => new Set(prev).add(f.id));
      try {
        await reopenFinding(f.id);
      } catch {}
    }
    setBusyIds(new Set());
    await loadAlbumFindings();
    onRefresh();
    window.showToast?.(
      t('tools.tray.toast.reopenedAll', {
        album: albumName,
        defaultValue: 'Reopened all issues on "{{album}}"',
      }),
      'info',
    );
  };

  const isRedownloadFinding = (type: string) => {
    return [
      'quality_upgrade',
      'dead_file',
      'short_preview_track',
      'corrupt_audio',
      'fake_lossless',
    ].includes(type);
  };

  return (
    <div
      className="album-inspection-tray"
      id="album-inspection-tray"
      role="region"
      aria-label={t('tools.tray.aria', { defaultValue: 'Album Issue Inspector' })}
    >
      <div className="album-tray-header">
        <div className="album-tray-art-wrap">
          {coverArt ? (
            <img src={coverArt} alt="" className="album-tray-art" />
          ) : (
            <VinylCoverFallback
              name={albumName}
              initialChar={albumName.charAt(0).toUpperCase() || '♪'}
            />
          )}
        </div>

        <div className="album-tray-info">
          <div className="album-tray-badges">
            {group.worst_quality ? (
              <span className="album-tray-quality-badge">{group.worst_quality}</span>
            ) : null}
            {group.error_count && group.error_count > 0 ? (
              <span className="album-tray-error-badge">
                {t('tools.tray.errorCount', {
                  count: group.error_count,
                  defaultValue_one: '{{count}} fix failed',
                  defaultValue_other: '{{count}} fixes failed',
                })}
              </span>
            ) : null}
          </div>
          <h3 className="album-tray-title">{albumName}</h3>
          <p className="album-tray-artist">{artistName}</p>
        </div>

        <div className="album-tray-actions">
          {status === 'pending' || !status ? (
            <>
              <button
                type="button"
                className="btn btn--sm btn--primary album-tray-btn"
                onClick={() => void handleFixAllOnAlbum()}
                title={t('tools.tray.resolveTitle', {
                  defaultValue: 'Automatically resolve all safe issues on this album',
                })}
              >
                {t('tools.tray.resolveAlbum', { defaultValue: 'Resolve Album' })}
              </button>
              <button
                type="button"
                className="btn btn--sm btn--secondary album-tray-btn"
                onClick={() => void handleDismissAllOnAlbum()}
                title={t('tools.tray.dismissAllTitle', {
                  defaultValue: 'Dismiss all issues on this album',
                })}
              >
                {t('tools.tray.dismissAll', { defaultValue: 'Dismiss All' })}
              </button>
            </>
          ) : status === 'resolved' ? (
            <>
              <span className="album-tray-status-tag resolved">
                <svg
                  width="13"
                  height="13"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.5"
                >
                  <polyline points="20 6 9 17 4 12" />
                </svg>
                {t('tools.tray.allResolved', { defaultValue: 'All Resolved' })}
              </span>
              <button
                type="button"
                className="btn btn--sm btn--secondary album-tray-btn"
                onClick={() => void handleReopenAllOnAlbum()}
                title={t('tools.tray.reopenResolvedTitle', {
                  defaultValue: 'Reopen all resolved issues on this album',
                })}
              >
                {t('tools.tray.reopenAlbum', { defaultValue: 'Reopen Album' })}
              </button>
            </>
          ) : status === 'dismissed' ? (
            <>
              <span className="album-tray-status-tag dismissed">
                {t('tools.tray.statusDismissed', { defaultValue: 'Dismissed' })}
              </span>
              <button
                type="button"
                className="btn btn--sm btn--secondary album-tray-btn"
                onClick={() => void handleReopenAllOnAlbum()}
                title={t('tools.tray.reopenDismissedTitle', {
                  defaultValue: 'Reopen all dismissed issues on this album',
                })}
              >
                {t('tools.tray.reopenAlbum', { defaultValue: 'Reopen Album' })}
              </button>
            </>
          ) : null}
          <button
            type="button"
            className="album-tray-close"
            onClick={onClose}
            aria-label={t('tools.tray.closeTray', { defaultValue: 'Close album tray' })}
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
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>
      </div>

      {actionError ? (
        <div className="album-tray-alert error">
          <span>{actionError}</span>
        </div>
      ) : null}

      {!loading && findings && total > findings.length ? (
        <div className="album-tray-alert note" role="note">
          <span>
            {t('tools.tray.truncated', {
              shown: findings.length,
              total: total.toLocaleString(),
              defaultValue:
                'Showing the first {{shown}} of {{total}} issues. Album actions cover the ones shown.',
            })}
          </span>
        </div>
      ) : null}

      <div className="album-tray-body">
        {loading ? (
          <div className="album-tray-loading">
            <div className="server-search-spinner" />
            <span>
              {t('tools.tray.auditing', {
                album: albumName,
                defaultValue: 'Auditing issues for {{album}}...',
              })}
            </span>
          </div>
        ) : !findings || findings.length === 0 ? (
          <div className="album-tray-empty">
            <span>
              {t('tools.tray.empty', {
                defaultValue: 'No issues found on this album for the current filter.',
              })}
            </span>
          </div>
        ) : (
          <div className="album-tray-tracks-list">
            {findings.map((f, idx) => {
              const details = (f.details as Record<string, any>) || {};
              const fixLabel = rowFixLabel(f);
              const busy = busyIds.has(f.id);
              // Only a finding with a catalogue track behind it can open the
              // redownload search; the rest fall back to their row fix.
              const isRedl =
                isRedownloadFinding(f.finding_type) && Boolean(findingRedownloadTrackId(f));

              // Never display database row ID (f.entity_id) as track number!
              const rawNum = details.track_number;
              const trackNumStr =
                typeof rawNum === 'number' && rawNum > 0
                  ? String(rawNum).padStart(2, '0')
                  : typeof rawNum === 'string' && /^\d+$/.test(rawNum.trim())
                    ? String(parseInt(rawNum.trim(), 10)).padStart(2, '0')
                    : String(idx + 1).padStart(2, '0');

              const formatStr = details.current_quality || details.current_format || details.format;

              return (
                <div
                  key={f.id}
                  className={`album-tray-track-card ${f.severity} ${
                    f.last_error ? 'has-error' : ''
                  }`}
                >
                  <div className="album-track-main">
                    <div className="album-track-num-box">{trackNumStr}</div>

                    <div className="album-track-meta">
                      <div className="album-track-title-row">
                        <span className="album-track-title">
                          {details.track_title || details.title || describeFinding(f).title}
                        </span>
                        <span className={`album-track-issue-tag ${f.finding_type}`}>
                          {findingTypeLabel(f.finding_type)}
                        </span>
                        {formatStr ? (
                          <span className="album-track-format-tag">{formatStr}</span>
                        ) : null}
                      </div>

                      <div className="album-track-desc">
                        {describeFinding(f, fixLabel).problem || details.description || f.file_path}
                      </div>

                      {f.finding_type === 'corrupt_audio' ? (
                        <div className="album-track-diagnostic corrupt">
                          <span className="diagnostic-text">
                            <strong>
                              {t('tools.tray.corruptAudio', { defaultValue: 'Corrupt Audio:' })}
                            </strong>{' '}
                            {details.error_type ||
                              t('tools.tray.corruptFallback', {
                                defaultValue:
                                  'Frame checksum mismatch or header damage. Re-downloading replaces and quarantines this file.',
                              })}
                          </span>
                        </div>
                      ) : f.finding_type === 'fake_lossless' ? (
                        <div className="album-track-diagnostic fake">
                          <span className="diagnostic-text">
                            <strong>
                              {t('tools.tray.spectralTranscode', {
                                defaultValue: 'Spectral Transcode:',
                              })}
                            </strong>{' '}
                            {details.spectral_status ||
                              t('tools.tray.spectralFallback', {
                                defaultValue:
                                  'Frequency drops off sharply at 16.0 kHz. File appears to be an upscaled lossy transcode.',
                              })}
                          </span>
                        </div>
                      ) : null}

                      {f.last_error ? (
                        <div className="album-track-error-callout" role="alert">
                          <span className="error-text">
                            <strong>
                              {t('tools.tray.lastTryFailed', { defaultValue: 'Last try failed:' })}
                            </strong>{' '}
                            {f.last_error}
                          </span>
                        </div>
                      ) : null}
                    </div>

                    <div className="album-track-actions">
                      {f.status === 'pending' ? (
                        <>
                          {isRedl ? (
                            <button
                              type="button"
                              className="btn btn--xs btn--primary album-action-btn redownload"
                              disabled={busy}
                              onClick={() => onInspectRedownload(f)}
                              title={t('tools.tray.redownloadTitle', {
                                defaultValue:
                                  'Inspect and re-download across Soulseek, Tidal, Qobuz, Deezer, YouTube',
                              })}
                            >
                              <svg
                                width="12"
                                height="12"
                                viewBox="0 0 24 24"
                                fill="none"
                                stroke="currentColor"
                                strokeWidth="2.5"
                              >
                                <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                                <polyline points="7 10 12 15 17 10" />
                                <line x1="12" y1="15" x2="12" y2="3" />
                              </svg>
                              {t('tools.tray.redownload', { defaultValue: 'Re-download' })}
                            </button>
                          ) : fixLabel ? (
                            <button
                              type="button"
                              className="btn btn--xs btn--primary album-action-btn"
                              disabled={busy}
                              onClick={() => void handleFixOne(f)}
                            >
                              {busy ? '...' : fixLabel}
                            </button>
                          ) : null}

                          <button
                            type="button"
                            className="btn btn--xs btn--secondary album-action-btn dismiss"
                            disabled={busy}
                            onClick={() => void handleDismissOne(f.id)}
                            title={t('tools.tray.dismissIssueTitle', {
                              defaultValue: 'Dismiss issue',
                            })}
                          >
                            {t('tools.tray.dismiss', { defaultValue: 'Dismiss' })}
                          </button>
                        </>
                      ) : f.status === 'resolved' ? (
                        <div className="album-track-status-group">
                          <span className="album-track-status-pill resolved">
                            <svg
                              width="11"
                              height="11"
                              viewBox="0 0 24 24"
                              fill="none"
                              stroke="currentColor"
                              strokeWidth="3"
                            >
                              <polyline points="20 6 9 17 4 12" />
                            </svg>
                            {t('tools.tray.fixed', { defaultValue: 'Fixed' })}
                          </span>
                          <button
                            type="button"
                            className="album-action-reopen-btn"
                            disabled={busy}
                            onClick={() => void handleReopenOne(f.id)}
                            title={t('tools.tray.reopenIssueTitle', {
                              defaultValue: 'Reopen issue and move back to Pending',
                            })}
                          >
                            {t('tools.tray.reopen', { defaultValue: 'Reopen' })}
                          </button>
                        </div>
                      ) : (
                        <div className="album-track-status-group">
                          <span className={`album-track-status-pill ${f.status}`}>{f.status}</span>
                          <button
                            type="button"
                            className="album-action-reopen-btn"
                            disabled={busy}
                            onClick={() => void handleReopenOne(f.id)}
                            title={t('tools.tray.reopenIssueTitle', {
                              defaultValue: 'Reopen issue and move back to Pending',
                            })}
                          >
                            {t('tools.tray.reopen', { defaultValue: 'Reopen' })}
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

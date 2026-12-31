import { useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { EnhancedAlbum, EnhancedTrack } from '../-artist-detail.enhanced';
import type {
  RedownloadMetadataResponse,
  RedownloadMetadataResult,
} from '../-artist-detail.redownload';
import type { InspectorCandidate } from '../../../features/downloads/inspector';
import type { SourceColumnData } from '../../../features/downloads/inspector-columns';

import {
  METADATA_SOURCE_ICONS,
  METADATA_SOURCE_LABELS,
  filesHad,
  followRedownload,
  searchRedownloadMetadata,
  startRedownloadRequest,
  stopRedownloadProgress,
  streamRedownloadSources,
  sureMatch,
  trackFormatBadge,
} from '../-artist-detail.redownload';
import { bestCandidateIndex, msClock, scoreClass } from '../../../features/downloads/inspector';
import { SourceColumn } from '../../../features/downloads/inspector-columns';

/**
 * The 3-step redownload modal (showTrackRedownloadModal, library.js:3348):
 * choose metadata → choose a download source (columns stream in per source) →
 * live download progress. The chosen metadata lives in component state — the
 * vanilla kept it in an implicit global (`selectedMeta`, 3497) that leaked
 * onto window.
 */
export function RedownloadModal({
  track,
  album,
  artistName,
  onReload,
  onClose,
  upgrade = false,
  another,
}: {
  track: EnhancedTrack;
  album: EnhancedAlbum;
  artistName: string;
  /** Hold every hit to the track's quality-profile cutoff: an upgrade, not a swap. */
  upgrade?: boolean;
  /** Another copy of a song that's fine as it is named: its details are taken
   *  as known, so it's either found by itself or picked from the files. */
  another?: 'auto' | 'pick';
  /** A finished download re-fetches the enhanced payload (3871-3873). */
  onReload: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [step, setStep] = useState(1);
  const [metadata, setMetadata] = useState<RedownloadMetadataResponse | null>(null);
  const [metadataError, setMetadataError] = useState('');
  const [choice, setChoice] = useState<{ source: string; index: number } | null>(null);

  const [candidates, setCandidates] = useState<InspectorCandidate[]>([]);
  const [columns, setColumns] = useState<SourceColumnData[]>([]);
  const [streamDone, setStreamDone] = useState(false);
  const [streamError, setStreamError] = useState('');
  const [pickedIdx, setPickedIdx] = useState<number | null>(null);
  const [deleteOld, setDeleteOld] = useState(true);

  const [progress, setProgress] = useState({
    pct: 0,
    text: t('artist.redownloadModal.starting', { defaultValue: 'Starting download...' }),
  });
  const [downloading, setDownloading] = useState<InspectorCandidate | null>(null);
  const [startError, setStartError] = useState('');
  const [had, setHad] = useState<Set<string>>(() => new Set());
  const chosenMetaRef = useRef<RedownloadMetadataResult | null>(null);

  useEffect(() => {
    let cancelled = false;
    searchRedownloadMetadata(track.id)
      .then((data) => {
        if (cancelled) return;
        setMetadata(data);
        const sources = Object.keys(data.metadata_results || {});
        const best = data.best_match?.source || sources[0];
        if (best && (data.metadata_results[best] || []).length > 0) {
          setChoice({ source: best, index: 0 });
        }
        if (!another) return;
        // the song is known: no need to ask which one it is
        chosenMetaRef.current = sureMatch(data) ?? {
          name: String(track.title || ''),
          artist: artistName,
          album: String(album.title || ''),
          duration_ms: data.current_track?.duration_ms,
        };
        if (another === 'auto') void begin(null, data.current_track?.id);
        else search(chosenMetaRef.current, data.current_track?.id);
      })
      .catch((error: Error) => {
        if (!cancelled) setMetadataError(error.message);
      });
    if (another === 'pick') {
      void filesHad(track.id).then((files) => !cancelled && setHad(files));
    }
    return () => {
      cancelled = true;
      stopRedownloadProgress();
    };
    // One search per mounted modal.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [onClose]);

  const goToSources = () => {
    if (!choice || !metadata) {
      window.showToast?.(
        t('artist.redownloadModal.selectMetadataFirst', {
          defaultValue: 'Select a metadata source first',
        }),
        'error',
      );
      return;
    }
    const meta = { ...metadata.metadata_results[choice.source][choice.index] };
    meta._source = choice.source;
    chosenMetaRef.current = meta;
    search(meta, metadata.current_track?.id);
  };

  const search = (meta: RedownloadMetadataResult, id: number | string | undefined) => {
    setStep(2);
    void streamRedownloadSources(
      id ?? track.id,
      meta,
      (source, fresh, all, rejected) => {
        setColumns((prev) => [...prev, { source, candidates: fresh, rejected }]);
        setCandidates([...all]);
      },
      { upgrade },
    )
      .then(() => setStreamDone(true))
      .catch((error: Error) => setStreamError(error.message));
  };

  // The recommendation follows the stream until the user picks for themselves.
  // (The vanilla's freshly-rendered checked radio silently STOLE a manual pick
  // whenever a later column landed — the explicit pick fixes that.)
  const isHad = (c: InspectorCandidate) => had.has(`${c.username}|${c.filename}`);
  const bestIdx = bestCandidateIndex(candidates, (c) => (isHad(c) ? 'had' : null));
  const selectedIdx = pickedIdx ?? (bestIdx >= 0 ? bestIdx : null);
  const anySelectable = candidates.some((c) => !c.blacklisted);

  const startDownload = async (chosen?: InspectorCandidate) => {
    const candidate = chosen ?? (selectedIdx != null ? candidates[selectedIdx] : null);
    if (!candidate) {
      window.showToast?.(
        t('artist.redownloadModal.selectSource', { defaultValue: 'Select a download source' }),
        'error',
      );
      return;
    }
    await begin(candidate, metadata?.current_track?.id);
  };

  /** null: the server finds the file */
  const begin = async (candidate: InspectorCandidate | null, id: number | string | undefined) => {
    setDownloading(candidate);
    setStep(3);
    try {
      const batchId = await startRedownloadRequest(
        id ?? track.id,
        chosenMetaRef.current ?? {},
        candidate,
        deleteOld,
      );
      followRedownload(batchId, {
        onTick: setProgress,
        onComplete: () => {
          setTimeout(() => {
            onClose();
            onReload();
          }, 2000);
        },
        onFailed: (why) =>
          setStartError(
            candidate
              ? why
                ? t('artist.redownloadModal.failedWithReason', {
                    defaultValue: 'Download failed: {{why}}. The file you have is still there.',
                    why,
                  })
                : t('artist.redownloadModal.failed', {
                    defaultValue: 'Download failed. The file you have is still there.',
                  })
              : t('artist.redownloadModal.nothingGoodEnough', {
                  defaultValue:
                    'Nothing else was found that is good enough. The file you have is still there.',
                }),
          ),
        onTimeout: () =>
          setProgress((prev) => ({
            ...prev,
            text: t('artist.redownloadModal.timeoutText', {
              defaultValue: 'You can close this. Downloads shows how it goes.',
            }),
          })),
      });
    } catch (error) {
      setStartError((error as Error).message);
    }
  };

  const now = metadata?.current_track;
  const fmt = trackFormatBadge(track.file_path || now?.file_path);
  const bitrate = track.bitrate || now?.bitrate;
  const thumb = now?.thumb_url;

  return (
    <div
      id="redownload-overlay"
      className="redownload-overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="redownload-modal">
        <div className="redownload-header">
          <div>
            <h3>
              {another
                ? t('artist.redownloadModal.getAnotherCopy', { defaultValue: 'Get another copy' })
                : upgrade
                  ? t('artist.redownloadModal.upgradeTrack', { defaultValue: 'Upgrade Track' })
                  : t('artist.redownloadModal.redownloadTrack', {
                      defaultValue: 'Redownload Track',
                    })}
            </h3>
            <p className="redownload-header-sub">
              {another
                ? t('artist.redownloadModal.subAnother', {
                    defaultValue:
                      'It takes the place of the file you have. Your playlists stay as they are.',
                  })
                : upgrade
                  ? t('artist.redownloadModal.subUpgrade', {
                      defaultValue:
                        'Find a copy that reaches your quality profile, and replace this one',
                    })
                  : t('artist.redownloadModal.subRedownload', {
                      defaultValue:
                        'Find the correct version and download from your preferred source',
                    })}
            </p>
          </div>
          <button className="redownload-close" type="button" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="redownload-current" id="redownload-current">
          <div className="redownload-current-art" id="redownload-current-art">
            {thumb ? <img src={thumb} alt="" /> : <div className="redownload-art-empty">🎵</div>}
          </div>
          <div className="redownload-current-info">
            <div className="redownload-current-title">{String(track.title || '')}</div>
            <div className="redownload-current-meta">
              {artistName} · {String(album.title || '')}
            </div>
          </div>
          <div className="redownload-current-badges">
            {fmt ? <span className="redownload-badge fmt">{fmt}</span> : null}
            {bitrate ? <span className="redownload-badge bitrate">{String(bitrate)}k</span> : null}
          </div>
        </div>
        {another ? null : (
          <div className="redownload-steps">
            <div className={`redownload-step${step === 1 ? ' active' : ''}`} data-step="1">
              <span className="redownload-step-num">1</span>{' '}
              {t('artist.redownloadModal.stepMetadata', { defaultValue: 'Choose Metadata' })}
            </div>
            <div className="redownload-step-line" />
            <div className={`redownload-step${step === 2 ? ' active' : ''}`} data-step="2">
              <span className="redownload-step-num">2</span>{' '}
              {t('artist.redownloadModal.stepSource', { defaultValue: 'Choose Source' })}
            </div>
            <div className="redownload-step-line" />
            <div className={`redownload-step${step === 3 ? ' active' : ''}`} data-step="3">
              <span className="redownload-step-num">3</span>{' '}
              {t('artist.redownloadModal.stepDownloading', { defaultValue: 'Downloading' })}
            </div>
          </div>
        )}

        <div className="redownload-body" id="redownload-body">
          {step === 1 ? (
            metadataError ? (
              <div className="redownload-error">
                {t('artist.redownloadModal.error', {
                  defaultValue: 'Error: {{message}}',
                  message: metadataError,
                })}
              </div>
            ) : !metadata ? (
              <div className="redownload-loading">
                <div className="server-search-spinner" />
                {another
                  ? t('artist.redownloadModal.lookingUp', {
                      defaultValue: 'Looking the song up...',
                    })
                  : t('artist.redownloadModal.searchingMetadata', {
                      defaultValue: 'Searching metadata sources...',
                    })}
              </div>
            ) : Object.keys(metadata.metadata_results).length === 0 ? (
              <div className="redownload-error">
                {t('artist.redownloadModal.noMetadataSources', {
                  defaultValue:
                    'No metadata sources available. Check your Spotify/iTunes/Deezer connections.',
                })}
              </div>
            ) : (
              <MetadataColumns metadata={metadata} choice={choice} onChoose={setChoice} />
            )
          ) : null}

          {step === 2 ? (
            <div className="rdl-src-columns" id="rdl-src-columns">
              {streamError ? (
                <div className="redownload-error">
                  {t('artist.redownloadModal.error', {
                    defaultValue: 'Error: {{message}}',
                    message: streamError,
                  })}
                </div>
              ) : columns.length === 0 ? (
                streamDone ? (
                  <div className="rdl-src-col-empty">
                    {t('artist.redownloadModal.noDownloadSources', {
                      defaultValue: 'No download sources found for this track.',
                    })}
                  </div>
                ) : (
                  <div className="redownload-loading" id="rdl-src-loading">
                    <div className="server-search-spinner" />
                    {t('artist.redownloadModal.searchingSources', {
                      defaultValue: 'Searching download sources...',
                    })}
                  </div>
                )
              ) : (
                columns.map((column) => (
                  <SourceColumn
                    column={column}
                    selectedIdx={selectedIdx}
                    bestIdx={bestIdx}
                    onPick={setPickedIdx}
                    isHad={isHad}
                    expected={chosenMetaRef.current ?? {}}
                    onOverride={(row) => void startDownload(row)}
                    key={column.source}
                  />
                ))
              )}
            </div>
          ) : null}

          {step === 3 ? (
            startError ? (
              <div className="redownload-error">{startError}</div>
            ) : (
              <div className="redownload-progress">
                <div className="redownload-progress-title">
                  {downloading
                    ? t('artist.redownloadModal.downloadingTitle', {
                        defaultValue: 'Downloading: {{name}}',
                        name: downloading.display_name,
                      })
                    : t('artist.redownloadModal.findingAnotherCopy', {
                        defaultValue: 'Finding another copy everywhere you download from',
                      })}
                </div>
                <div className="redownload-progress-from">
                  {downloading
                    ? t('artist.redownloadModal.fromSource', {
                        defaultValue: 'from {{source}}',
                        source:
                          downloading.source_service === 'soulseek'
                            ? downloading.username
                            : downloading.source_service ||
                              t('artist.redownloadModal.unknownSource', {
                                defaultValue: 'unknown',
                              }),
                      })
                    : t('artist.redownloadModal.canClose', {
                        defaultValue: 'You can close this, it carries on.',
                      })}
                </div>
                <div className="redownload-progress-bar-wrap">
                  <div
                    className="redownload-progress-bar"
                    id="redownload-progress-bar"
                    style={{ width: `${progress.pct}%` }}
                  />
                </div>
                <div className="redownload-progress-status" id="redownload-progress-status">
                  {progress.text}
                </div>
              </div>
            )
          ) : null}
        </div>

        {step === 1 && !another && metadata && Object.keys(metadata.metadata_results).length > 0 ? (
          <div className="redownload-sticky-footer">
            <div className="redownload-actions">
              <button className="redownload-btn secondary" type="button" onClick={onClose}>
                {t('artist.redownloadModal.cancel', { defaultValue: 'Cancel' })}
              </button>
              <button
                className="redownload-btn primary"
                id="redownload-next-btn"
                type="button"
                onClick={goToSources}
              >
                {t('artist.redownloadModal.searchSources', {
                  defaultValue: 'Search Download Sources →',
                })}
              </button>
            </div>
          </div>
        ) : null}

        {step === 2 ? (
          <div className="redownload-sticky-footer">
            <label className="redownload-delete-old">
              <input
                type="checkbox"
                id="redownload-delete-old-check"
                checked={deleteOld}
                onChange={(e) => setDeleteOld(e.target.checked)}
              />
              {t('artist.redownloadModal.deleteOld', {
                defaultValue: 'Delete old file after successful download',
              })}
            </label>
            <div className="redownload-actions">
              <button className="redownload-btn secondary" type="button" onClick={onClose}>
                {t('artist.redownloadModal.cancel', { defaultValue: 'Cancel' })}
              </button>
              <button
                className="redownload-btn primary"
                id="redownload-start-btn"
                type="button"
                disabled={!anySelectable}
                onClick={() => void startDownload()}
              >
                {anySelectable
                  ? t('artist.redownloadModal.downloadSelected', {
                      defaultValue: 'Download Selected',
                    })
                  : streamDone
                    ? t('artist.redownloadModal.noMatch', {
                        defaultValue: 'No match to download',
                      })
                    : t('artist.redownloadModal.waitingForResults', {
                        defaultValue: 'Waiting for results...',
                      })}
              </button>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}

function MetadataColumns({
  metadata,
  choice,
  onChoose,
}: {
  metadata: RedownloadMetadataResponse;
  choice: { source: string; index: number } | null;
  onChoose: (choice: { source: string; index: number }) => void;
}) {
  const { t } = useTranslation();
  const sources = Object.keys(metadata.metadata_results);
  return (
    <div className="redownload-columns">
      {sources.map((source) => {
        const results = metadata.metadata_results[source] || [];
        return (
          <div className="redownload-source-col" key={source}>
            <div className="redownload-col-header">
              <span className="redownload-col-icon">{METADATA_SOURCE_ICONS[source] || '📋'}</span>
              <span className="redownload-col-label">
                {METADATA_SOURCE_LABELS[source] || source}
              </span>
              <span className="redownload-col-count">{results.length}</span>
            </div>
            <div className="redownload-col-results">
              {results.length === 0 ? (
                <div className="redownload-col-empty">
                  {t('artist.redownloadModal.noResults', { defaultValue: 'No results' })}
                </div>
              ) : (
                results.slice(0, 8).map((r, i) => {
                  const pct = Math.round((r.match_score || 0) * 100);
                  const dur = msClock(r.duration_ms);
                  return (
                    <label
                      className="redownload-result"
                      data-source={source}
                      data-index={i}
                      key={i}
                    >
                      <input
                        type="radio"
                        name="metadata-choice"
                        value={`${source}|${i}`}
                        checked={choice?.source === source && choice.index === i}
                        onChange={() => onChoose({ source, index: i })}
                      />
                      <div className="redownload-result-art">
                        {r.image_url ? (
                          <img src={r.image_url} loading="lazy" alt="" />
                        ) : (
                          <div className="redownload-art-empty" />
                        )}
                      </div>
                      <div className="redownload-result-info">
                        <div className="redownload-result-title">
                          {r.name}
                          {r.is_current_match ? (
                            <span className="redownload-current-badge">
                              {' '}
                              {t('artist.redownloadModal.currentBadge', {
                                defaultValue: 'current',
                              })}
                            </span>
                          ) : null}
                        </div>
                        <div className="redownload-result-meta">
                          {r.artist}
                          {r.album ? ` · ${r.album}` : ''}
                        </div>
                      </div>
                      <div className="redownload-result-right">
                        <div className={`redownload-result-score ${scoreClass(pct)}`}>{pct}%</div>
                        {dur ? <div className="redownload-result-dur">{dur}</div> : null}
                      </div>
                    </label>
                  );
                })
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

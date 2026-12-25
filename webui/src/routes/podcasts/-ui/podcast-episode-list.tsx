import { useEffect, useState } from 'react';

import { Spinner } from '@/components/primitives';
import { dateLocale, t as i18nT, useTranslation } from '@/i18n';
import { usePermMode } from '@/platform/shell/my-permissions';

import type { PodcastDownloadItem, PodcastEpisodeItem } from '../-podcasts.types';

import styles from './podcasts-page.module.css';

interface PodcastEpisodeListProps {
  episodes: PodcastEpisodeItem[];
  showArtwork?: string | null;
  activeEpisodeGuid?: string;
  isPlaying?: boolean;
  onPlayEpisode: (ep: PodcastEpisodeItem) => void;
  onDownloadEpisode: (ep: PodcastEpisodeItem) => void;
  onOpenShowNotes?: (ep: PodcastEpisodeItem) => void;
  downloads: Record<string, PodcastDownloadItem>;
}

function formatDuration(seconds?: number | null): string {
  if (!seconds || seconds <= 0) return '';
  const hrs = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  if (hrs > 0) {
    return i18nT('podcasts.time.hm', {
      hours: hrs,
      minutes: mins,
      defaultValue: '{{hours}}h {{minutes}}m',
    });
  }
  return i18nT('podcasts.time.m', { minutes: mins, defaultValue: '{{minutes}}m' });
}

function formatFileSize(bytes?: number | null): string {
  if (!bytes || bytes <= 0) return '';
  const mb = bytes / (1024 * 1024);
  return i18nT('podcasts.bytes.mb', { size: mb.toFixed(1), defaultValue: '{{size}} MB' });
}

const CHUNK_SIZE = 40;

function stripHtml(html?: string | null): string {
  if (!html) return '';
  return html
    .replace(/<[^>]*>?/gm, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

export function PodcastEpisodeList({
  episodes,
  showArtwork,
  activeEpisodeGuid,
  isPlaying,
  onPlayEpisode,
  onDownloadEpisode,
  onOpenShowNotes,
  downloads,
}: PodcastEpisodeListProps) {
  const { t } = useTranslation();
  const [visibleCount, setVisibleCount] = useState(CHUNK_SIZE);
  // Ask first for episodes (#2188): the button asks an admin instead
  const asks = usePermMode('podcasts') === 'ask';

  // Reset pagination when episodes filter/sort changes
  useEffect(() => {
    setVisibleCount(CHUNK_SIZE);
  }, [episodes.length]);

  if (!episodes.length) {
    return (
      <div className={styles.emptyContainer}>
        <p>
          {t('podcasts.episodes.empty', {
            defaultValue: 'No episodes found matching the current filter.',
          })}
        </p>
      </div>
    );
  }

  const visibleEpisodes = episodes.slice(0, visibleCount);
  const hasMore = visibleCount < episodes.length;

  return (
    <div className={styles.episodeListContainer}>
      <div className={styles.episodeList}>
        {visibleEpisodes.map((ep, idx) => {
          const isCurrent = activeEpisodeGuid === ep.guid;
          const isCurrentPlaying = isCurrent && isPlaying;
          const duration = formatDuration(ep.duration_seconds);
          const fileSize = formatFileSize(ep.enclosure_length);
          const epArt = ep.artwork_url || showArtwork;
          const snippet = stripHtml(ep.description || ep.show_notes);

          // Find download status
          const dlRecord = Object.values(downloads).find(
            (d) => d.enclosure_url === ep.enclosure_url,
          );
          // the server says what is on disk (survives a restart); the live
          // download list says what is landing right now
          const isDownloaded = dlRecord?.status === 'completed' || Boolean(ep.downloaded);
          const isDownloading = dlRecord?.status === 'downloading' || dlRecord?.status === 'queued';

          const pubDateStr = ep.pub_date
            ? new Date(ep.pub_date).toLocaleDateString(dateLocale(), {
                month: 'short',
                day: 'numeric',
                year: 'numeric',
              })
            : '';

          return (
            <div
              key={ep.guid || `${ep.title}-${idx}`}
              className={`${styles.episodeRow} ${isCurrent ? styles.episodeRowActive : ''}`}
            >
              {/* Left Column: Artwork Thumbnail & Floating Play */}
              <div className={styles.episodeMediaCol}>
                <div className={styles.episodeThumbWrapper}>
                  {epArt ? (
                    <img src={epArt} alt="" className={styles.episodeThumb} loading="lazy" />
                  ) : (
                    <div className={styles.episodeThumbPlaceholder}>🎙️</div>
                  )}
                  <button
                    type="button"
                    className={`${styles.playToggleBtn} ${isCurrentPlaying ? styles.playToggleBtnPlaying : ''}`}
                    onClick={() => onPlayEpisode(ep)}
                    title={
                      isCurrentPlaying
                        ? t('podcasts.episodes.pauseAria', { defaultValue: 'Pause episode' })
                        : t('podcasts.episodes.playAria', { defaultValue: 'Play episode' })
                    }
                    aria-label={
                      isCurrentPlaying
                        ? t('podcasts.episodes.pauseAria', { defaultValue: 'Pause episode' })
                        : t('podcasts.episodes.playAria', { defaultValue: 'Play episode' })
                    }
                  >
                    {isCurrentPlaying ? (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor">
                        <rect x="6" y="4" width="4" height="16" />
                        <rect x="14" y="4" width="4" height="16" />
                      </svg>
                    ) : (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor">
                        <polygon points="6 4 20 12 6 20 6 4" />
                      </svg>
                    )}
                  </button>
                </div>
              </div>

              {/* Center Content: Kicker, Title, 2-line preview, Action bar */}
              <div className={styles.episodeRowInfo}>
                <div className={styles.episodeMetaKicker}>
                  {pubDateStr && (
                    <span className={styles.kickerDate}>{pubDateStr.toUpperCase()}</span>
                  )}
                  {duration && (
                    <span className={styles.kickerDuration}>• {duration.toUpperCase()}</span>
                  )}
                  {ep.episode_type && ep.episode_type !== 'full' && (
                    <span className={`${styles.episodeTypePill} ${styles.episodeTypeSpecial}`}>
                      {t(`podcasts.episodeType.${ep.episode_type}`, {
                        defaultValue: ep.episode_type,
                      }).toUpperCase()}
                    </span>
                  )}
                  {ep.season != null && ep.season > 0 && (
                    <span className={styles.episodeTypePill}>
                      {ep.episode_number != null
                        ? t('podcasts.episodes.seasonEpisode', {
                            season: ep.season,
                            number: ep.episode_number,
                            defaultValue: 'S{{season}} · E{{number}}',
                          })
                        : t('podcasts.episodes.seasonOnly', {
                            season: ep.season,
                            defaultValue: 'S{{season}}',
                          })}
                    </span>
                  )}
                  {(!ep.season || ep.season <= 0) && ep.episode_number != null && (
                    <span className={styles.episodeTypePill}>
                      {t('podcasts.episodes.epShort', {
                        number: ep.episode_number,
                        defaultValue: 'EP {{number}}',
                      })}
                    </span>
                  )}
                </div>

                <h4
                  className={styles.episodeTitle}
                  title={ep.title}
                  onClick={() => onPlayEpisode(ep)}
                >
                  {ep.title}
                </h4>

                {snippet && (
                  <p className={styles.episodeSnippet} title={snippet}>
                    {snippet}
                  </p>
                )}

                {/* Cohesive Action Toolbar right below content */}
                <div className={styles.episodeActionsBar}>
                  <button
                    type="button"
                    className={`${styles.episodePlayPill} ${isCurrentPlaying ? styles.episodePlayPillActive : ''}`}
                    onClick={() => onPlayEpisode(ep)}
                  >
                    {isCurrentPlaying ? (
                      <>
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor">
                          <rect x="6" y="4" width="4" height="16" />
                          <rect x="14" y="4" width="4" height="16" />
                        </svg>
                        <span>{t('podcasts.common.pause', { defaultValue: 'Pause' })}</span>
                      </>
                    ) : (
                      <>
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor">
                          <polygon points="6 4 20 12 6 20 6 4" />
                        </svg>
                        <span>
                          {duration || t('podcasts.common.play', { defaultValue: 'Play' })}
                        </span>
                      </>
                    )}
                  </button>

                  {onOpenShowNotes && (
                    <button
                      type="button"
                      className={styles.notesDrawerBtn}
                      onClick={() => onOpenShowNotes(ep)}
                      title={t('podcasts.episodes.notesTitle', {
                        defaultValue: 'View full show notes & transcript',
                      })}
                      aria-label={t('podcasts.episodes.notesAria', {
                        defaultValue: 'View full show notes',
                      })}
                    >
                      <svg
                        width="13"
                        height="13"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2.2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      >
                        <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                        <polyline points="14 2 14 8 20 8" />
                        <line x1="16" y1="13" x2="8" y2="13" />
                        <line x1="16" y1="17" x2="8" y2="17" />
                      </svg>
                      <span>{t('podcasts.episodes.notes', { defaultValue: 'Notes' })}</span>
                    </button>
                  )}

                  <button
                    type="button"
                    className={`${styles.downloadBtn} ${isDownloaded ? styles.downloadBtnCompleted : ''} ${isDownloading ? styles.downloadBtnLoading : ''}`}
                    data-podcasts-action=""
                    data-podcasts-asks=""
                    onClick={() => {
                      if (!isDownloaded && !isDownloading && ep.enclosure_url) {
                        onDownloadEpisode(ep);
                      }
                    }}
                    disabled={!ep.enclosure_url || isDownloaded || isDownloading}
                    title={
                      !ep.enclosure_url
                        ? t('podcasts.episodes.noStream', {
                            defaultValue: 'No direct audio stream available to download',
                          })
                        : isDownloaded
                          ? t('podcasts.episodes.downloaded', {
                              defaultValue: 'Already downloaded',
                            })
                          : isDownloading
                            ? t('podcasts.episodes.downloadingPercent', {
                                percent: dlRecord?.percent || 0,
                                defaultValue: 'Downloading ({{percent}}%)',
                              })
                            : asks
                              ? t('podcasts.episodes.ask', { defaultValue: 'Ask for this episode' })
                              : t('podcasts.episodes.download', {
                                  defaultValue: 'Download episode',
                                })
                    }
                  >
                    {isDownloaded ? (
                      <>
                        <span>✓</span>
                        <span>{t('podcasts.episodes.saved', { defaultValue: 'Saved' })}</span>
                      </>
                    ) : isDownloading ? (
                      <>
                        <Spinner size={12} tone="tinted" />
                        <span>
                          {dlRecord?.percent
                            ? `${dlRecord.percent}%`
                            : t('podcasts.episodes.saving', { defaultValue: 'Saving…' })}
                        </span>
                      </>
                    ) : (
                      <>
                        <svg
                          width="13"
                          height="13"
                          viewBox="0 0 24 24"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="2.5"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        >
                          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                          <polyline points="7 10 12 15 17 10" />
                          <line x1="12" y1="15" x2="12" y2="3" />
                        </svg>
                        <span>
                          {asks
                            ? t('podcasts.episodes.request', { defaultValue: 'Request' })
                            : t('common.action.download', { defaultValue: 'Download' })}
                        </span>
                      </>
                    )}
                  </button>

                  {fileSize && <span className={styles.fileSizeBadge}>{fileSize}</span>}
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Pagination Bar for large episode catalogues */}
      {hasMore && (
        <div className={styles.paginationBar}>
          <span className={styles.paginationText}>
            {t('podcasts.episodes.showing', {
              shown: visibleEpisodes.length,
              total: episodes.length,
              defaultValue: 'Showing {{shown}} of {{total}} episodes',
            })}
          </span>
          <div className={styles.paginationActions}>
            <button
              type="button"
              className={styles.loadMoreBtn}
              onClick={() => setVisibleCount((prev) => prev + CHUNK_SIZE)}
            >
              {t('podcasts.episodes.loadNext', {
                count: Math.min(CHUNK_SIZE, episodes.length - visibleEpisodes.length),
                defaultValue: 'Load Next {{count}} Episodes ↓',
              })}
            </button>
            <button
              type="button"
              className={styles.loadAllBtn}
              onClick={() => setVisibleCount(episodes.length)}
            >
              {t('podcasts.episodes.showAll', {
                count: episodes.length,
                defaultValue: 'Show All ({{count}})',
              })}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';
import { removeWithUndo, useRemoved } from '@/platform/undo';

import type { WatchlistPodcast } from '../-watchlist.types';

import { removeWatchlistPodcast, watchlistPodcastsQueryOptions } from '../-watchlist.api';
import { formatRelativeScanTime } from '../-watchlist.helpers';
import { PodcastSettingsModal } from './podcast-settings-modal';
import styles from './watchlist-page.module.css';

const WATCHED_PODCASTS = 'watchlist-podcasts';

interface WatchlistPodcastsTabProps {
  profileId: number;
  searchFilter?: string;
}

export function WatchlistPodcastsTab({ profileId, searchFilter = '' }: WatchlistPodcastsTabProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const navigate = useNavigate();

  const podcastsQuery = useQuery(watchlistPodcastsQueryOptions(profileId));
  const removed = useRemoved(WATCHED_PODCASTS);
  const podcasts = useMemo(
    () => (podcastsQuery.data ?? []).filter((pod) => !removed.has(pod.feed_url)),
    [podcastsQuery.data, removed],
  );

  const [activeMenuPodcastId, setActiveMenuPodcastId] = useState<number | null>(null);
  const [selectedPodcastForSettings, setSelectedPodcastForSettings] =
    useState<WatchlistPodcast | null>(null);

  const menuRef = useRef<HTMLDivElement | null>(null);

  // Close dropdown menu on outside click
  useEffect(() => {
    if (activeMenuPodcastId === null) return;
    const handleDocumentClick = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setActiveMenuPodcastId(null);
      }
    };
    document.addEventListener('mousedown', handleDocumentClick);
    return () => {
      document.removeEventListener('mousedown', handleDocumentClick);
    };
  }, [activeMenuPodcastId]);

  const filteredPodcasts = useMemo(() => {
    const q = searchFilter.trim().toLowerCase();
    if (!q) return podcasts;
    return podcasts.filter(
      (pod) =>
        pod.title?.toLowerCase().includes(q) ||
        pod.author?.toLowerCase().includes(q) ||
        pod.description?.toLowerCase().includes(q),
    );
  }, [podcasts, searchFilter]);

  const handleOpenShow = (podcast: WatchlistPodcast) => {
    const podcastId = podcast.itunes_id
      ? String(podcast.itunes_id)
      : encodeURIComponent(podcast.feed_url);
    void navigate({ to: '/podcasts/$podcastId', params: { podcastId } });
  };

  const handleRemove = (podcast: WatchlistPodcast) => {
    setActiveMenuPodcastId(null);
    setSelectedPodcastForSettings(null);
    removeWithUndo({
      scope: WATCHED_PODCASTS,
      ids: [podcast.feed_url],
      message: t('watchlist.podcastsTab.toast.removed', {
        defaultValue: 'Removed {{title}} from your watchlist',
        title:
          podcast.title || t('watchlist.podcastsTab.thePodcast', { defaultValue: 'the podcast' }),
      }),
      commit: async () => {
        await removeWatchlistPodcast(podcast.feed_url, podcast.itunes_id);
        await queryClient.invalidateQueries({
          queryKey: watchlistPodcastsQueryOptions(profileId).queryKey,
        });
        try {
          window.updateWatchlistButtonCount?.();
        } catch {
          /* non-fatal */
        }
      },
    });
  };

  if (podcasts.length === 0) {
    return (
      <div className="watchlist-page-empty">
        <div className="watchlist-page-empty-icon">
          <svg
            width="64"
            height="64"
            viewBox="0 0 24 24"
            fill="none"
            stroke="rgba(255,255,255,0.15)"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" />
            <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
            <line x1="12" y1="19" x2="12" y2="22" />
          </svg>
        </div>
        <h3>
          {t('watchlist.podcastsTab.emptyTitle', { defaultValue: 'No podcasts in watchlist' })}
        </h3>
        <p>
          {t('watchlist.podcastsTab.emptyHint', {
            defaultValue:
              'Browse or search podcasts, then click "Add to Watchlist" to follow new episodes and manage downloads.',
          })}
        </p>
        <button
          className="btn btn--primary"
          type="button"
          onClick={() => void navigate({ to: '/podcasts' })}
        >
          {t('watchlist.podcastsTab.explore', { defaultValue: 'Explore Podcasts' })}
        </button>
      </div>
    );
  }

  return (
    <div className={styles.podcastsTabContainer}>
      {filteredPodcasts.length === 0 ? (
        <div className="watchlist-page-empty" style={{ padding: '40px 0' }}>
          <p style={{ color: 'var(--text-secondary)' }}>
            {t('watchlist.podcastsTab.noMatch', {
              defaultValue: 'No podcasts match "{{query}}"',
              query: searchFilter,
            })}
          </p>
        </div>
      ) : (
        <div className={styles.podcastsGrid}>
          {filteredPodcasts.map((podcast) => {
            const isMenuOpen = activeMenuPodcastId === podcast.id;

            return (
              <div
                key={podcast.id}
                className={styles.podcastCard}
                onClick={() => handleOpenShow(podcast)}
                role="button"
                aria-label={podcast.title}
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    handleOpenShow(podcast);
                  }
                }}
              >
                {/* Cover Art Wrapper */}
                <div className={styles.podcastArtWrapper}>
                  {podcast.artwork_url ? (
                    <img
                      src={podcast.artwork_url}
                      alt={podcast.title}
                      className={styles.podcastArt}
                      loading="lazy"
                    />
                  ) : (
                    <div className={styles.podcastArtPlaceholder}>🎙️</div>
                  )}

                  {/* Menu Button */}
                  <div
                    className={styles.podcastActions}
                    onClick={(e) => e.stopPropagation()}
                    ref={isMenuOpen ? menuRef : undefined}
                  >
                    <button
                      type="button"
                      className={styles.podcastMenuBtn}
                      title={t('watchlist.podcastsTab.podcastOptions', {
                        defaultValue: 'Podcast options',
                      })}
                      aria-label={t('watchlist.podcastsTab.podcastOptions', {
                        defaultValue: 'Podcast options',
                      })}
                      onClick={() => setActiveMenuPodcastId(isMenuOpen ? null : podcast.id)}
                    >
                      •••
                    </button>

                    {isMenuOpen && (
                      <div className={styles.podcastDropdownMenu}>
                        <button
                          type="button"
                          className={styles.podcastDropdownItem}
                          onClick={() => {
                            setActiveMenuPodcastId(null);
                            setSelectedPodcastForSettings(podcast);
                          }}
                        >
                          <span>⚙️</span>
                          <span>
                            {t('watchlist.podcastsTab.downloadSettings', {
                              defaultValue: 'Download Settings',
                            })}
                          </span>
                        </button>
                        <button
                          type="button"
                          className={`${styles.podcastDropdownItem} ${styles.podcastDropdownItemDanger}`}
                          onClick={() => handleRemove(podcast)}
                        >
                          <span>🗑️</span>
                          <span>
                            {t('watchlist.common.removeFromWatchlist', {
                              defaultValue: 'Remove from Watchlist',
                            })}
                          </span>
                        </button>
                      </div>
                    )}
                  </div>
                </div>

                {/* Show Details */}
                <div className={styles.podcastContent}>
                  <div className={styles.podcastTitle} title={podcast.title}>
                    {podcast.title}
                  </div>
                  <div
                    className={styles.podcastAuthor}
                    title={
                      podcast.author ||
                      t('watchlist.podcastsTab.unknownHost', { defaultValue: 'Unknown Host' })
                    }
                  >
                    {podcast.author ||
                      t('watchlist.podcastsTab.unknownHost', { defaultValue: 'Unknown Host' })}
                  </div>

                  {/* Badges */}
                  <div className={styles.podcastBadgesRow}>
                    {podcast.auto_download ? (
                      <span
                        className={styles.podcastBadgeSuccess}
                        title={t('watchlist.podcastsTab.autoDownloadHint', {
                          defaultValue: 'Automatically downloading new episodes',
                        })}
                      >
                        {t('watchlist.podcastsTab.autoDownloadBadge', {
                          defaultValue: '⚡ Auto-download',
                        })}
                      </span>
                    ) : (
                      <span
                        className={styles.podcastBadgeMuted}
                        title={t('watchlist.podcastsTab.monitoredHint', {
                          defaultValue: 'Monitoring for updates without auto-download',
                        })}
                      >
                        {t('watchlist.podcastsTab.monitoredBadge', {
                          defaultValue: '👁️ Monitored',
                        })}
                      </span>
                    )}

                    <span
                      className={styles.podcastBadgeRetention}
                      title={
                        podcast.retention_days === 0
                          ? t('watchlist.podcastsTab.retentionTitleForever', {
                              defaultValue: 'Episodes kept for indefinitely',
                            })
                          : t('watchlist.podcastsTab.retentionTitleDays', {
                              defaultValue: 'Episodes kept for {{days}} days',
                              days: podcast.retention_days ?? 14,
                            })
                      }
                    >
                      {podcast.retention_days === 0
                        ? t('watchlist.podcastsTab.keepForever', { defaultValue: 'Keep forever' })
                        : t('watchlist.podcastsTab.retentionDaysBadge', {
                            defaultValue: '⏳ {{days}}d',
                            days: podcast.retention_days ?? 14,
                          })}
                    </span>

                    {podcast.episode_count != null && podcast.episode_count > 0 && (
                      <span className={styles.podcastBadgeCount}>
                        {t('watchlist.podcastsTab.episodeCount', {
                          count: podcast.episode_count,
                          defaultValue_one: '{{count}} eps',
                          defaultValue_other: '{{count}} eps',
                        })}
                      </span>
                    )}
                  </div>

                  {/* Scan status footer */}
                  <div className={styles.podcastFooter}>
                    <span className={styles.podcastScanText}>
                      {podcast.last_scan_timestamp
                        ? formatRelativeScanTime(podcast.last_scan_timestamp)
                        : t('watchlist.podcastsTab.notScanned', {
                            defaultValue: 'Not scanned yet',
                          })}
                    </span>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Settings Modal */}
      {selectedPodcastForSettings && (
        <PodcastSettingsModal
          podcast={selectedPodcastForSettings}
          profileId={profileId}
          isOpen={Boolean(selectedPodcastForSettings)}
          onClose={() => setSelectedPodcastForSettings(null)}
          onRemove={() => handleRemove(selectedPodcastForSettings)}
        />
      )}
    </div>
  );
}

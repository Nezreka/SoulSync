import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { WatchlistPodcast } from '../-watchlist.types';

import { updateWatchlistPodcastSettings, watchlistPodcastsQueryOptions } from '../-watchlist.api';
import styles from './watchlist-page.module.css';

interface PodcastSettingsModalProps {
  podcast: WatchlistPodcast;
  profileId: number;
  isOpen: boolean;
  onClose: () => void;
  /** takes the show off the list and closes this, the same as its card menu */
  onRemove: () => void;
}

const RETENTION_PRESETS = [7, 14, 30, 60, 0] as const;

function retentionPresetLabel(days: (typeof RETENTION_PRESETS)[number]): string {
  switch (days) {
    case 7:
      return i18nT('watchlist.podcastSettings.preset7days', { defaultValue: '7 days' });
    case 14:
      return i18nT('watchlist.podcastSettings.preset14days', {
        defaultValue: '14 days (Default)',
      });
    case 30:
      return i18nT('watchlist.podcastSettings.preset30days', { defaultValue: '30 days' });
    case 60:
      return i18nT('watchlist.podcastSettings.preset60days', { defaultValue: '60 days' });
    case 0:
      return i18nT('watchlist.podcastSettings.presetKeepForever', {
        defaultValue: 'Keep forever (0)',
      });
  }
}

export function PodcastSettingsModal({
  podcast,
  profileId,
  isOpen,
  onClose,
  onRemove,
}: PodcastSettingsModalProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();

  const [autoDownload, setAutoDownload] = useState(Boolean(podcast.auto_download));
  const [retentionDays, setRetentionDays] = useState(podcast.retention_days ?? 14);

  useEffect(() => {
    setAutoDownload(Boolean(podcast.auto_download));
    setRetentionDays(podcast.retention_days ?? 14);
  }, [podcast]);

  const saveMutation = useMutation({
    mutationFn: () =>
      updateWatchlistPodcastSettings(podcast.feed_url, podcast.itunes_id, {
        auto_download: autoDownload,
        retention_days: retentionDays,
      }),
    onSuccess: () => {
      window.showToast?.(
        i18nT('watchlist.podcastSettings.settingsUpdated', {
          defaultValue: 'Podcast settings updated',
        }),
        'success',
      );
      void queryClient.invalidateQueries({
        queryKey: watchlistPodcastsQueryOptions(profileId).queryKey,
      });
      onClose();
    },
    onError: (err: Error) => {
      window.showToast?.(
        err.message ||
          i18nT('watchlist.podcastSettings.updateFailed', {
            defaultValue: 'Failed to update settings',
          }),
        'error',
      );
    },
  });

  if (!isOpen) return null;

  return (
    <div
      className="modal-overlay"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={t('watchlist.podcastSettings.dialogAria', { defaultValue: 'Podcast Settings' })}
    >
      <div
        className={`watchlist-artist-config-modal ${styles.podcastModal}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="wl-global-modal-head">
          <div className={styles.modalShowHeader}>
            {podcast.artwork_url ? (
              <img src={podcast.artwork_url} alt={podcast.title} className={styles.modalShowArt} />
            ) : (
              <div className={styles.modalShowArtPlaceholder}>🎙️</div>
            )}
            <div>
              <h2 id="podcast-settings-title" className="wl-global-modal-title">
                {podcast.title ||
                  t('watchlist.podcastSettings.dialogAria', { defaultValue: 'Podcast Settings' })}
              </h2>
              <p className="wl-global-modal-sub">
                {podcast.author ||
                  t('watchlist.podcastSettings.preferencesSubtitle', {
                    defaultValue: 'Download & Retention Preferences',
                  })}
              </p>
            </div>
          </div>
          <button
            className="wl-global-modal-close"
            onClick={onClose}
            aria-label={t('common.action.close', { defaultValue: 'Close' })}
          >
            ✕
          </button>
        </div>

        <div className="watchlist-artist-config-content">
          <div className="watchlist-artist-config-body">
            {/* Auto Download Section */}
            <div className="config-section">
              <h3 className="config-section-title">
                {t('watchlist.podcastSettings.autoDownloadTitle', {
                  defaultValue: 'Auto-Download',
                })}
              </h3>
              <p className="config-section-subtitle">
                {t('watchlist.podcastSettings.autoDownloadSubtitle', {
                  defaultValue: 'Configure automatic downloading for newly published episodes.',
                })}
              </p>
              <label className="config-option">
                <input
                  type="checkbox"
                  checked={autoDownload}
                  onChange={(e) => setAutoDownload(e.target.checked)}
                />
                <div className="config-option-content">
                  <div className="config-option-icon">⚡</div>
                  <div className="config-option-text">
                    <span className="config-option-title">
                      {t('watchlist.podcastSettings.autoDownloadOptionTitle', {
                        defaultValue: 'Auto-download new episodes',
                      })}
                    </span>
                    <span className="config-option-description">
                      {t('watchlist.podcastSettings.autoDownloadOptionDescription', {
                        defaultValue:
                          'Automatically grab fresh episodes when new feed releases are detected.',
                      })}
                    </span>
                  </div>
                </div>
              </label>
            </div>

            {/* Retention Section */}
            <div className="config-section">
              <h3 className="config-section-title">
                {t('watchlist.podcastSettings.retentionTitle', {
                  defaultValue: 'Episode Retention Period',
                })}
              </h3>
              <p className="config-section-subtitle">
                {t('watchlist.podcastSettings.retentionSubtitle', {
                  defaultValue:
                    'Podcasts are episodic and can accumulate quickly. How long should downloaded episodes be kept before automated cleanup?',
                })}
              </p>

              <div className={styles.retentionPresetList}>
                {RETENTION_PRESETS.map((days) => (
                  <button
                    key={days}
                    type="button"
                    className={`${styles.retentionPresetBtn} ${retentionDays === days ? styles.retentionPresetBtnActive : ''}`}
                    onClick={() => setRetentionDays(days)}
                  >
                    {retentionPresetLabel(days)}
                  </button>
                ))}
              </div>

              <div className={styles.retentionInputRow}>
                <label htmlFor="custom-retention-input" className={styles.retentionInputLabel}>
                  {t('watchlist.podcastSettings.customRetentionLabel', {
                    defaultValue: 'Custom retention (days):',
                  })}
                </label>
                <div className={styles.retentionInputWrapper}>
                  <input
                    id="custom-retention-input"
                    type="number"
                    min="0"
                    max="3650"
                    value={retentionDays}
                    onChange={(e) => {
                      const val = parseInt(e.target.value, 10);
                      setRetentionDays(isNaN(val) || val < 0 ? 0 : val);
                    }}
                    className={styles.retentionInput}
                  />
                  <span className={styles.retentionInputSuffix}>
                    {t('watchlist.podcastSettings.daysSuffix', { defaultValue: 'days' })}
                  </span>
                </div>
                <span className={styles.retentionHint}>
                  {retentionDays === 0
                    ? t('watchlist.podcastSettings.retentionHintForever', {
                        defaultValue: 'Episodes will be kept indefinitely (never cleaned up).',
                      })
                    : t('watchlist.podcastSettings.retentionHintDays', {
                        count: retentionDays,
                        defaultValue:
                          'Episodes older than {{count}} days will be eligible for cleanup.',
                      })}
                </span>
              </div>
            </div>

            {/* Unfollow / Remove Option */}
            <div className="config-section">
              <h3 className="config-section-title">
                {t('watchlist.common.dangerZone', { defaultValue: 'Danger Zone' })}
              </h3>
              <div className={styles.dangerZoneRow}>
                <div>
                  <div className={styles.dangerTitle}>
                    {t('watchlist.common.removeFromWatchlist', {
                      defaultValue: 'Remove from Watchlist',
                    })}
                  </div>
                  <div className={styles.dangerSub}>
                    {t('watchlist.podcastSettings.removeDescription', {
                      defaultValue:
                        'Stop monitoring this show for new releases. Existing downloads are untouched.',
                    })}
                  </div>
                </div>
                <button type="button" className="btn btn--danger" onClick={onRemove}>
                  {t('watchlist.common.remove', { defaultValue: 'Remove' })}
                </button>
              </div>
            </div>
          </div>

          <div className="modal-footer">
            <button
              type="button"
              className="btn btn--secondary"
              onClick={onClose}
              disabled={saveMutation.isPending}
            >
              {t('common.action.cancel', { defaultValue: 'Cancel' })}
            </button>
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => saveMutation.mutate()}
              disabled={saveMutation.isPending}
            >
              {saveMutation.isPending
                ? t('watchlist.common.saving', { defaultValue: 'Saving...' })
                : t('watchlist.common.saveChanges', { defaultValue: 'Save Changes' })}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

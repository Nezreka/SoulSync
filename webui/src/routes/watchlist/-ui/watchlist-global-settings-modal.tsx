import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { RELEASE_STATUS_COPY, RELEASE_STATUSES, toggleStatus } from '@/components/release-statuses';
import { t as i18nT, useTranslation } from '@/i18n';

import type { WatchlistGlobalConfig } from '../-watchlist.types';

import {
  resetWatchlistToDefaults,
  saveWatchlistGlobalConfig,
  WATCHLIST_QUERY_KEY,
  watchlistGlobalConfigQueryOptions,
} from '../-watchlist.api';

/**
 * The eight "include" flags, in the order the vanilla modal listed them.
 *
 * Release types come first because they are the three the save validation
 * cares about; the rest are content filters.
 */
const RELEASE_TYPE_KEYS = ['include_albums', 'include_eps', 'include_singles'] as const;

const CONTENT_FILTER_KEYS = [
  'include_live',
  'include_live_tracks',
  'include_remixes',
  'include_acoustic',
  'include_compilations',
  'include_instrumentals',
  'include_other_artists',
] as const;

const ALL_INCLUDE_KEYS = [...RELEASE_TYPE_KEYS, ...CONTENT_FILTER_KEYS] as const;

type IncludeKey = (typeof ALL_INCLUDE_KEYS)[number];

function includeOptionCopy(key: IncludeKey): { icon: string; title: string; description: string } {
  switch (key) {
    case 'include_albums':
      return {
        icon: '💿',
        title: i18nT('watchlist.globalSettings.optionAlbumsTitle', { defaultValue: 'Albums' }),
        description: i18nT('watchlist.globalSettings.optionAlbumsDescription', {
          defaultValue: 'Full-length studio albums',
        }),
      };
    case 'include_eps':
      return {
        icon: '🎵',
        title: i18nT('watchlist.globalSettings.optionEpsTitle', { defaultValue: 'EPs' }),
        description: i18nT('watchlist.globalSettings.optionEpsDescription', {
          defaultValue: 'Extended plays (4-6 tracks)',
        }),
      };
    case 'include_singles':
      return {
        icon: '🎶',
        title: i18nT('watchlist.globalSettings.optionSinglesTitle', { defaultValue: 'Singles' }),
        description: i18nT('watchlist.globalSettings.optionSinglesDescription', {
          defaultValue: 'Single tracks and 2-3 track releases',
        }),
      };
    // #2082: a live album and a live track are two rules
    case 'include_live':
      return {
        icon: '🎤',
        title: i18nT('watchlist.globalSettings.optionLiveAlbumsTitle', {
          defaultValue: 'Include Live Albums',
        }),
        description: i18nT('watchlist.globalSettings.optionLiveAlbumsDescription', {
          defaultValue: 'Concert recordings and unplugged sets',
        }),
      };
    case 'include_live_tracks':
      return {
        icon: '🎙️',
        title: i18nT('watchlist.globalSettings.optionLiveTracksTitle', {
          defaultValue: 'Include Live Tracks',
        }),
        description: i18nT('watchlist.globalSettings.optionLiveTracksDescription', {
          defaultValue: 'Live versions on other releases, like a live bonus track',
        }),
      };
    case 'include_remixes':
      return {
        icon: '🎧',
        title: i18nT('watchlist.globalSettings.optionRemixesTitle', {
          defaultValue: 'Include Remixes',
        }),
        description: i18nT('watchlist.globalSettings.optionRemixesDescription', {
          defaultValue: 'Remix versions and edits',
        }),
      };
    case 'include_acoustic':
      return {
        icon: '🎸',
        title: i18nT('watchlist.globalSettings.optionAcousticTitle', {
          defaultValue: 'Include Acoustic Versions',
        }),
        description: i18nT('watchlist.globalSettings.optionAcousticDescription', {
          defaultValue: 'Acoustic and stripped versions',
        }),
      };
    case 'include_compilations':
      return {
        icon: '📀',
        title: i18nT('watchlist.globalSettings.optionCompilationsTitle', {
          defaultValue: 'Include Compilations',
        }),
        description: i18nT('watchlist.globalSettings.optionCompilationsDescription', {
          defaultValue: 'Greatest hits and collections',
        }),
      };
    case 'include_instrumentals':
      return {
        icon: '🎹',
        title: i18nT('watchlist.globalSettings.optionInstrumentalsTitle', {
          defaultValue: 'Include Instrumentals',
        }),
        description: i18nT('watchlist.globalSettings.optionInstrumentalsDescription', {
          defaultValue: 'Instrumental, karaoke, and backing track versions',
        }),
      };
    case 'include_other_artists':
      return {
        icon: '👥',
        title: i18nT('watchlist.globalSettings.optionOtherArtistsTitle', {
          defaultValue: 'Include Other Artists',
        }),
        description: i18nT('watchlist.globalSettings.optionOtherArtistsDescription', {
          defaultValue: 'Tracks by other artists found on tributes, soundtracks and compilations',
        }),
      };
  }
}

export const EMPTY_GLOBAL_CONFIG: WatchlistGlobalConfig = {
  global_override_enabled: false,
  include_albums: true,
  include_eps: true,
  include_singles: true,
  include_live: false,
  include_live_tracks: false,
  include_remixes: false,
  include_acoustic: false,
  include_compilations: false,
  include_instrumentals: false,
  include_other_artists: false,
  exclude_terms: '',
  global_auto_download: true,
  // #1450: defaults match the server ("all" = today's behaviour, opt-in).
  edition_preference: 'all',
  prefer_explicit_edition: true,
  // #2175: every status until someone picks
  release_statuses: [...RELEASE_STATUSES],
};

/**
 * #1450: the three edition-preference choices as compact toggle pills,
 * reusing the .watchlist-filter-btn pill style the discography modal's
 * Future-releases rows use (NOT another tall checkbox stack).
 */
const EDITION_PILL_VALUES = ['all', 'one_standard', 'one_complete'] as const;

function editionPillLabel(value: (typeof EDITION_PILL_VALUES)[number]): string {
  switch (value) {
    case 'all':
      return i18nT('watchlist.globalSettings.editionAll', { defaultValue: 'All editions' });
    case 'one_standard':
      return i18nT('watchlist.globalSettings.editionOneStandard', {
        defaultValue: 'One per album · Standard',
      });
    case 'one_complete':
      return i18nT('watchlist.globalSettings.editionOneComplete', {
        defaultValue: 'One per album · Most complete',
      });
  }
}

/**
 * Whether the save is allowed to proceed.
 *
 * These are the defaults every following artist uses (#1822), so they always
 * need a release type. The server enforces the same rule; checking here keeps
 * the message specific.
 */
export function globalConfigIsSavable(config: WatchlistGlobalConfig): boolean {
  return RELEASE_TYPE_KEYS.some((key) => config[key]);
}

/** "Include Everything" is ticked exactly when all eight flags are on. */
export function includeEverythingChecked(config: WatchlistGlobalConfig): boolean {
  return ALL_INCLUDE_KEYS.every((key) => config[key]);
}

export function setAllIncludes(
  config: WatchlistGlobalConfig,
  value: boolean,
): WatchlistGlobalConfig {
  const next = { ...config };
  for (const key of ALL_INCLUDE_KEYS) next[key] = value;
  return next;
}

interface Props {
  profileId: number;
  initialConfig: WatchlistGlobalConfig | null;
  onClose: () => void;
}

export function WatchlistGlobalSettingsModal({ profileId, initialConfig, onClose }: Props) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [config, setConfig] = useState<WatchlistGlobalConfig>(
    () => initialConfig ?? EMPTY_GLOBAL_CONFIG,
  );

  // The modal opens from cached config; if the fetch resolves later, adopt it
  // rather than showing stale defaults the user might then save over.
  useEffect(() => {
    if (initialConfig) setConfig(initialConfig);
  }, [initialConfig]);

  const reset = useMutation({
    mutationFn: () => resetWatchlistToDefaults(),
    onSuccess: async (count) => {
      window.showToast?.(
        i18nT('watchlist.globalSettings.resetDone', {
          count,
          defaultValue_one: '{{count}} artist back on the defaults',
          defaultValue_other: '{{count}} artists back on the defaults',
        }),
        'success',
      );
      setConfig((previous) => ({ ...previous, custom_artist_count: 0 }));
      await queryClient.invalidateQueries({ queryKey: WATCHLIST_QUERY_KEY });
    },
    onError: (error: Error) =>
      window.showToast?.(
        i18nT('watchlist.globalSettings.errorToast', {
          defaultValue: 'Error: {{message}}',
          message: error.message,
        }),
        'error',
      ),
  });

  const onReset = async () => {
    const count = config.custom_artist_count ?? 0;
    const confirmed = await window.showConfirmDialog?.({
      title: i18nT('watchlist.globalSettings.resetTitle', { defaultValue: 'Reset to defaults' }),
      message: i18nT('watchlist.globalSettings.resetConfirm', {
        count,
        defaultValue_one: '{{count}} artist has its own rules. Put it back on the defaults?',
        defaultValue_other:
          '{{count}} artists have their own rules. Put them back on the defaults?',
      }),
      confirmText: i18nT('watchlist.globalSettings.resetConfirmButton', {
        defaultValue: 'Reset',
      }),
      destructive: true,
    });
    if (confirmed === false) return;
    reset.mutate();
  };

  const save = useMutation({
    mutationFn: (next: WatchlistGlobalConfig) => saveWatchlistGlobalConfig(next),
    onSuccess: async (saved) => {
      window.showToast?.(
        i18nT('watchlist.globalSettings.saved', { defaultValue: 'Watchlist defaults saved' }),
        'success',
      );
      queryClient.setQueryData(watchlistGlobalConfigQueryOptions(profileId).queryKey, saved);
      // The grid's pills reflect per-artist settings, which the override
      // supersedes, so the whole page is refreshed exactly as before.
      await queryClient.invalidateQueries({ queryKey: WATCHLIST_QUERY_KEY });
      onClose();
    },
    onError: (error: Error) =>
      window.showToast?.(
        i18nT('watchlist.globalSettings.errorToast', {
          defaultValue: 'Error: {{message}}',
          message: error.message,
        }),
        'error',
      ),
  });

  const onSave = () => {
    if (!globalConfigIsSavable(config)) {
      window.showToast?.(
        i18nT('watchlist.globalSettings.needReleaseType', {
          defaultValue: 'Please select at least one release type',
        }),
        'error',
      );
      return;
    }
    // the override is retired (#1822): defaults are what followers use
    save.mutate({
      ...config,
      global_override_enabled: false,
      exclude_terms: config.exclude_terms.trim(),
    });
  };

  const customCount = config.custom_artist_count ?? 0;
  const setFlag = (key: IncludeKey, value: boolean) =>
    setConfig((previous) => ({ ...previous, [key]: value }));

  return (
    // See the artist config modal: these ids drive the style.css z-index rule
    // and helper.js's contextual help, and are free now the vanilla markup is gone.
    <div id="watchlist-global-config-modal-overlay" className="modal-overlay" onClick={onClose}>
      <div
        id="watchlist-global-config-modal"
        className="watchlist-artist-config-modal wl-global-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('watchlist.globalSettings.title', { defaultValue: 'Watchlist defaults' })}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="wl-global-modal-head">
          <div>
            <h2 className="wl-global-modal-title">
              {t('watchlist.globalSettings.title', { defaultValue: 'Watchlist defaults' })}
            </h2>
            <p className="wl-global-modal-sub">
              {t('watchlist.globalSettings.subtitle', {
                defaultValue: 'Every artist uses these unless you give it its own rules.',
              })}
            </p>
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
            {customCount > 0 ? (
              <div className="config-section wl-defaults-custom">
                <span>
                  {t('watchlist.globalSettings.customNotice', {
                    count: customCount,
                    defaultValue_one: "{{count}} artist has its own rules and doesn't use these.",
                    defaultValue_other:
                      "{{count}} artists have their own rules and don't use these.",
                  })}
                </span>
                <button
                  type="button"
                  className="btn btn--secondary"
                  disabled={reset.isPending}
                  onClick={() => void onReset()}
                >
                  {reset.isPending
                    ? t('watchlist.globalSettings.resetting', { defaultValue: 'Resetting…' })
                    : t('watchlist.globalSettings.resetAllButton', {
                        defaultValue: 'Reset all to defaults',
                      })}
                </button>
              </div>
            ) : null}

            <div>
              <div className="config-section">
                <h3 className="config-section-title">
                  {t('watchlist.globalSettings.releaseTypesTitle', {
                    defaultValue: 'Release Types',
                  })}
                </h3>
                <p className="config-section-subtitle">
                  {t('watchlist.globalSettings.releaseTypesSubtitle', {
                    defaultValue: 'Which release types to grab',
                  })}
                </p>
                <div className="config-options">
                  {RELEASE_TYPE_KEYS.map((key) => (
                    <ConfigOption
                      key={key}
                      checked={config[key]}
                      onChange={(value) => setFlag(key, value)}
                      {...includeOptionCopy(key)}
                    />
                  ))}
                </div>
              </div>

              <div className="config-section">
                <h3 className="config-section-title">
                  {t('watchlist.globalSettings.contentFiltersTitle', {
                    defaultValue: 'Content Filters',
                  })}
                </h3>
                <p className="config-section-subtitle">
                  {t('watchlist.globalSettings.contentFiltersSubtitle', {
                    defaultValue:
                      'Check to INCLUDE, leave unchecked to EXCLUDE (default: all excluded)',
                  })}
                </p>
                <div className="config-options">
                  {CONTENT_FILTER_KEYS.map((key) => (
                    <ConfigOption
                      key={key}
                      checked={config[key]}
                      onChange={(value) => setFlag(key, value)}
                      {...includeOptionCopy(key)}
                    />
                  ))}
                </div>
              </div>

              {/* #2175: MusicBrainz statuses. Pills like the edition rows below,
                  not another checkbox stack. The last one on can't be turned
                  off: a filter that lets nothing through is never meant. */}
              <div className="config-section">
                <h3 className="config-section-title">
                  {t('watchlist.globalSettings.releaseStatusTitle', {
                    defaultValue: 'Release Status',
                  })}
                </h3>
                <p className="config-section-subtitle">
                  {t('watchlist.globalSettings.releaseStatusSubtitle', {
                    defaultValue:
                      'Which MusicBrainz statuses to grab. A release from another source, or with no status, always gets through.',
                  })}
                </p>
                <div
                  className="discog-future-pills"
                  role="group"
                  aria-label={t('watchlist.globalSettings.releaseStatusGroup', {
                    defaultValue: 'Release statuses',
                  })}
                >
                  {RELEASE_STATUSES.map((status) => {
                    const on = config.release_statuses.includes(status);
                    const last = on && config.release_statuses.length === 1;
                    return (
                      <button
                        key={status}
                        type="button"
                        aria-pressed={on}
                        disabled={last}
                        title={
                          last
                            ? t('watchlist.globalSettings.keepOneStatus', {
                                defaultValue: 'Keep at least one status',
                              })
                            : RELEASE_STATUS_COPY[status].hint
                        }
                        className={`watchlist-filter-btn${on ? ' active' : ''}`}
                        onClick={() =>
                          setConfig((previous) => ({
                            ...previous,
                            release_statuses: toggleStatus(previous.release_statuses, status, !on),
                          }))
                        }
                      >
                        {RELEASE_STATUS_COPY[status].label}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="config-section">
                <label className="config-option include-everything-option">
                  <input
                    type="checkbox"
                    checked={includeEverythingChecked(config)}
                    onChange={(event) =>
                      setConfig((previous) => setAllIncludes(previous, event.target.checked))
                    }
                  />
                  <div className="config-option-content">
                    <div className="config-option-icon">✅</div>
                    <div className="config-option-text">
                      <span className="config-option-title">
                        {t('watchlist.globalSettings.includeEverythingTitle', {
                          defaultValue: 'Include Everything',
                        })}
                      </span>
                      <span className="config-option-description">
                        {t('watchlist.globalSettings.includeEverythingDescription', {
                          defaultValue:
                            'Enable all release types AND content filters (live, remixes, acoustic, compilations, instrumentals)',
                        })}
                      </span>
                    </div>
                  </div>
                </label>
              </div>
            </div>

            {/* Outside the dimmed block on purpose, and it is NOT a checkbox in
                the list above: this is a DEFAULT, not an override. It decides
                what artists who never chose do, and any artist that did choose
                still wins. Folding it into the override switch would force
                auto-download on for everyone already using that switch for
                release formats. */}
            <div className="config-section">
              <h3 className="config-section-title">
                {t('watchlist.globalSettings.autoDownloadTitle', { defaultValue: 'Auto-Download' })}
              </h3>
              <p className="config-section-subtitle">
                {t('watchlist.globalSettings.autoDownloadSubtitle', {
                  defaultValue:
                    'The default for every artist you have not set individually. Artists you have explicitly switched on or off keep their own setting either way.',
                })}
              </p>
              <label
                className={`config-option global-override-toggle${
                  config.global_auto_download ? ' enabled' : ''
                }`}
              >
                <input
                  type="checkbox"
                  checked={config.global_auto_download}
                  onChange={(event) =>
                    setConfig((previous) => ({
                      ...previous,
                      global_auto_download: event.target.checked,
                    }))
                  }
                />
                <div className="config-option-content">
                  <div className="config-option-icon">⬇️</div>
                  <div className="config-option-text">
                    <span className="config-option-title">
                      {t('watchlist.globalSettings.autoDownloadOptionTitle', {
                        defaultValue: 'Auto-download new releases by default',
                      })}
                    </span>
                    <span className="config-option-description">
                      {t('watchlist.globalSettings.autoDownloadOptionDescription', {
                        defaultValue:
                          'Off = follow only: scans still find new releases, but nothing is downloaded unless you turn it on for that artist',
                      })}
                    </span>
                  </div>
                </div>
              </label>
            </div>

            {/* Outside the dimmed override block like Auto-Download: this is a
                global preference, not a per-artist override. Compact pill
                rows in the .watchlist-filter-btn toggle style, matching the
                discography modal's Future-releases rows. */}
            <div className="config-section">
              <h3 className="config-section-title">
                {t('watchlist.globalSettings.editionPreferenceTitle', {
                  defaultValue: 'Edition Preference',
                })}
              </h3>
              <p className="config-section-subtitle">
                {t('watchlist.globalSettings.editionPreferenceSubtitle', {
                  defaultValue:
                    'When an album exists in several editions, scan for and pre-check one edition per album instead of every edition',
                })}
              </p>
              <div className="discog-future-row">
                <span className="discog-future-label">
                  {t('watchlist.globalSettings.editionsLabel', { defaultValue: 'Editions' })}
                </span>
                <div
                  className="discog-future-pills"
                  role="radiogroup"
                  aria-label={t('watchlist.globalSettings.editionPreferenceAria', {
                    defaultValue: 'Edition preference',
                  })}
                >
                  {EDITION_PILL_VALUES.map((value) => (
                    <button
                      key={value}
                      type="button"
                      role="radio"
                      aria-checked={config.edition_preference === value}
                      className={`watchlist-filter-btn${
                        config.edition_preference === value ? ' active' : ''
                      }`}
                      onClick={() =>
                        setConfig((previous) => ({ ...previous, edition_preference: value }))
                      }
                    >
                      {editionPillLabel(value)}
                    </button>
                  ))}
                </div>
              </div>
              <div className="discog-future-row" style={{ marginTop: 8 }}>
                <span className="discog-future-label">
                  {t('watchlist.globalSettings.tieBreakLabel', { defaultValue: 'Tie-break' })}
                </span>
                <div className="discog-future-pills">
                  <button
                    type="button"
                    aria-pressed={config.prefer_explicit_edition}
                    className={`watchlist-filter-btn${
                      config.prefer_explicit_edition ? ' active' : ''
                    }`}
                    onClick={() =>
                      setConfig((previous) => ({
                        ...previous,
                        prefer_explicit_edition: !previous.prefer_explicit_edition,
                      }))
                    }
                  >
                    {t('watchlist.globalSettings.preferExplicitEdition', {
                      defaultValue: 'Prefer explicit edition',
                    })}
                  </button>
                </div>
              </div>
            </div>

            <div className="config-section">
              <h3 className="config-section-title">
                {t('watchlist.globalSettings.excludeTermsTitle', {
                  defaultValue: 'Custom Exclusion Terms',
                })}
              </h3>{' '}
              <p className="config-section-subtitle">
                {t('watchlist.globalSettings.excludeTermsSubtitle', {
                  defaultValue:
                    'Comma-separated terms — tracks or albums matching any term will be skipped during scans',
                })}
              </p>
              <div className="config-exclude-terms-container">
                <input
                  type="text"
                  className="config-exclude-terms-input"
                  placeholder={t('watchlist.globalSettings.excludeTermsPlaceholder', {
                    defaultValue: 'e.g. commentary, interlude, skit, demo, a cappella',
                  })}
                  aria-label={t('watchlist.globalSettings.excludeTermsAria', {
                    defaultValue: 'Custom exclusion terms',
                  })}
                  value={config.exclude_terms}
                  onChange={(event) =>
                    setConfig((previous) => ({ ...previous, exclude_terms: event.target.value }))
                  }
                />
                <p className="config-exclude-terms-hint">
                  {t('watchlist.globalSettings.excludeTermsHint', {
                    defaultValue:
                      'Applied to every watchlist scan. Case-insensitive substring matching.',
                  })}
                </p>
              </div>
            </div>
          </div>
        </div>

        <div className="watchlist-artist-config-footer">
          <div className="config-modal-actions">
            <button className="btn btn--secondary" type="button" onClick={onClose}>
              {t('common.action.cancel', { defaultValue: 'Cancel' })}
            </button>
            <button
              className="btn btn--primary"
              type="button"
              disabled={save.isPending}
              onClick={onSave}
            >
              {save.isPending
                ? t('watchlist.common.saving', { defaultValue: 'Saving...' })
                : t('watchlist.globalSettings.saveDefaults', { defaultValue: 'Save defaults' })}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function ConfigOption({
  checked,
  onChange,
  icon,
  title,
  description,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  icon: string;
  title: string;
  description: string;
}) {
  return (
    <label className="config-option">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
      <div className="config-option-content">
        <div className="config-option-icon">{icon}</div>
        <div className="config-option-text">
          <span className="config-option-title">{title}</span>
          <span className="config-option-description">{description}</span>
        </div>
      </div>
    </label>
  );
}

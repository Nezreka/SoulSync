/**
 * The Last.fm Radio tab (sync-lastfm.js, whole file), intentionally thin: the
 * radios live in the same listenbrainz_playlists table
 * (playlist_type='lastfm_radio') and import exactly like the LB playlists
 * (a 'Last.fm Radio:' title files the mirror under source 'lastfm'); only the
 * fetch, copy and chrome differ. Generation stays on the Discover page; this
 * tab lists and imports.
 */

import { useCallback, useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';

import { fetchLastfmRadios, unwrapJspfPlaylist } from '../-sync.lb-tabs';
import { LbImportList } from './lb-sync-tab';

export function LastfmSyncTab() {
  const { t } = useTranslation();
  const [playlists, setPlaylists] = useState<unknown[] | null>(null);
  const [placeholder, setPlaceholder] = useState<
    | { kind: 'loading' }
    | { kind: 'serverError'; error: string }
    | { kind: 'error'; message: string }
  >({ kind: 'loading' });
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    setPlaceholder({ kind: 'loading' });
    setPlaylists(null);
    setRefreshing(true);
    try {
      const { playlists: radios, error } = await fetchLastfmRadios();
      if (error) {
        setPlaceholder({ kind: 'serverError', error });
        return;
      }
      setPlaylists(radios);
    } catch (err) {
      const message =
        err instanceof Error
          ? err.message
          : t('sync.tabs.unknownError', { defaultValue: 'unknown error' });
      setPlaceholder({ kind: 'error', message });
      window.showToast?.(
        t('sync.tabs.errorLoadingLastfm', {
          defaultValue: 'Error loading Last.fm radios: {{message}}',
          message,
        }),
        'error',
      );
    } finally {
      setRefreshing(false);
    }
  }, [t]);

  useEffect(() => {
    void load();
  }, [load]);

  const cards = (playlists ?? []).map((entry) =>
    unwrapJspfPlaylist(
      entry,
      {
        title: t('sync.tabs.lastfmRadioFallback', { defaultValue: 'Last.fm Radio' }),
        creator: 'Last.fm',
      },
      { nameFallback: false },
    ),
  );
  const placeholderText =
    placeholder.kind === 'loading'
      ? t('sync.tabs.loadingLastfm', { defaultValue: '🔄 Loading Last.fm Radio playlists...' })
      : placeholder.kind === 'serverError'
        ? t('sync.tabs.errorWithIcon', { defaultValue: '❌ {{error}}', error: placeholder.error })
        : t('sync.tabs.errorLoadingLastfmPlaceholder', {
            defaultValue: '❌ Error loading Last.fm radios: {{message}}',
            message: placeholder.message,
          });

  return (
    <div>
      <div className="playlist-header">
        <h3>
          {t('sync.tabs.yourLastfmPlaylists', { defaultValue: 'Your Last.fm Radio Playlists' })}
        </h3>
        <button
          type="button"
          className="refresh-button lastfm"
          id="lastfm-sync-refresh-btn"
          disabled={refreshing}
          onClick={() => void load()}
        >
          {refreshing
            ? t('sync.tabs.loading', { defaultValue: '🔄 Loading...' })
            : t('sync.tabs.refresh', { defaultValue: '🔄 Refresh' })}
        </button>
      </div>
      <div className="playlist-scroll-container">
        {playlists === null || cards.length === 0 ? (
          <div className="playlist-placeholder">
            {playlists === null
              ? placeholderText
              : t('sync.tabs.noLastfmRadios', {
                  defaultValue:
                    'No Last.fm Radio playlists yet. Generate one from the Discover page by picking a seed track.',
                })}
          </div>
        ) : (
          <LbImportList cards={cards} glyph="📻" idPrefix="lastfm-sync-card" />
        )}
      </div>
    </div>
  );
}

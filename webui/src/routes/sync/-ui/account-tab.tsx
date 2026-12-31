/**
 * The Tidal, Qobuz and YouTube Music account tabs: your playlists on that
 * service, each one ready to import into SoulSync.
 *
 * They used to be a second home for every playlist. Refresh mirrored the
 * whole account in the background (a full track fetch per playlist, which is
 * what made Tidal's refresh crawl for minutes), and each card ran its own
 * identify, sync and download alongside the same playlist on the Mirrored
 * tab. Now a card has one action: import it (or open it, once it's in).
 * Importing fetches that one playlist's tracks, saves it as a mirror, which
 * starts identifying it, and lands you on it under Mirrored.
 */

import { useCallback, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { SourceSkipped } from '../-sync.state';
import type { UrlTabPlaylist } from '../-sync.url-tabs';

import { recallAccountPlaylists, rememberAccountPlaylists } from '../-sync.account-cache';
import { type StaleList, fetchAccountPlaylist, fetchSourcePlaylists } from '../-sync.api';
import { type ImportSpec } from '../-sync.importer';
import { asString, deezerMirrorTracks } from '../-sync.url-tabs';
import { ImportCard, ImportGrid, ImportIntro } from './import-card';
import { playlistArtUrl } from './playlist-art';
import { PlaylistSearch, noMatchText, playlistNameMatches } from './playlist-search';
import { StaleNote } from './stale-note';
import { useImporter } from './use-importer';

interface AccountTabChrome {
  base: 'tidal' | 'qobuz' | 'ytmusic';
  title: string;
  refreshBtnId: string;
  refreshBtnClass: string;
  containerId: string;
  initialPlaceholder: string;
  loadingPlaceholder: string;
  /** 'Tidal' | 'Qobuz' | 'YouTube Music' — the toast/placeholder noun. */
  noun: string;
  cardIdPrefix: string;
}

/** What importing one of these playlists takes. Exported for the tests. */
export function accountImportSpec(base: AccountTabChrome['base'], p: UrlTabPlaylist): ImportSpec {
  return {
    // the mirror's source is the vertical's id, which is the base here
    source: base,
    sourceId: String(p.id),
    name: asString(p.name),
    owner: p.owner as string | undefined,
    imageUrl: p.image_url as string | undefined,
    description: p.description as string | undefined,
    loadTracks: async () => {
      const cached = Array.isArray(p.tracks) ? (p.tracks as unknown[]) : [];
      if (cached.length > 0) {
        return { tracks: cached, sourceSkipped: p.source_skipped as SourceSkipped | null };
      }
      const full = await fetchAccountPlaylist(base, String(p.id));
      if (full.error) throw new Error(asString(full.error));
      return {
        tracks: Array.isArray(full.tracks) ? (full.tracks as unknown[]) : [],
        // tidal says what it couldn't load; the rest never set it (#1613)
        sourceSkipped:
          'source_skipped' in full ? (full.source_skipped as SourceSkipped) : undefined,
      };
    },
    toMirrorTracks: deezerMirrorTracks,
  };
}

function AccountImportTab({ chrome }: { chrome: AccountTabChrome }) {
  const { t } = useTranslation();
  /** null = never loaded (the click-Refresh placeholder). */
  const [playlists, setPlaylists] = useState<UrlTabPlaylist[] | null>(() =>
    recallAccountPlaylists(chrome.base),
  );
  const [loading, setLoading] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);
  const [stale, setStale] = useState<StaleList | null>(null);
  const [query, setQuery] = useState('');
  const importer = useImporter();

  const load = useCallback(async () => {
    setLoading(true);
    setErrorText(null);
    try {
      const list = await fetchSourcePlaylists(chrome.base);
      const rows = list.rows as UrlTabPlaylist[];
      setPlaylists(rows);
      setStale(list.stale);
      rememberAccountPlaylists(chrome.base, rows);
    } catch (error) {
      const message =
        error instanceof Error
          ? error.message
          : t('sync.tabs.unknownError', { defaultValue: 'unknown error' });
      setErrorText(
        t('sync.tabs.errorWithMessage', { defaultValue: '❌ Error: {{message}}', message }),
      );
      window.showToast?.(
        t('sync.tabs.errorLoadingService', {
          defaultValue: 'Error loading {{service}} playlists: {{message}}',
          service: chrome.noun,
          message,
        }),
        'error',
      );
    } finally {
      setLoading(false);
    }
  }, [chrome, t]);

  const shown = (playlists ?? []).filter((p) => playlistNameMatches([p.name], query));
  const remaining = (playlists ?? []).filter(
    (p) => importer.statusOf(chrome.base, String(p.id)) === 'new',
  );

  return (
    <div>
      <div className="playlist-header">
        <h3>{chrome.title}</h3>
        {playlists && playlists.length > 0 && <PlaylistSearch value={query} onChange={setQuery} />}
        <button
          type="button"
          className={`refresh-button ${chrome.refreshBtnClass}`}
          id={chrome.refreshBtnId}
          disabled={loading}
          onClick={() => void load()}
        >
          {loading
            ? t('sync.tabs.loading', { defaultValue: '🔄 Loading...' })
            : t('sync.tabs.refresh', { defaultValue: '🔄 Refresh' })}
        </button>
      </div>
      <div className="playlist-scroll-container" id={chrome.containerId}>
        {errorText ? (
          <div className="playlist-placeholder">{errorText}</div>
        ) : playlists === null ? (
          <div className="playlist-placeholder">
            {loading ? chrome.loadingPlaceholder : chrome.initialPlaceholder}
          </div>
        ) : playlists.length === 0 ? (
          <div className="playlist-placeholder">
            {t('sync.tabs.noServicePlaylists', {
              defaultValue: 'No {{service}} playlists found.',
              service: chrome.noun,
            })}
          </div>
        ) : shown.length === 0 ? (
          <div className="playlist-placeholder">{noMatchText(query)}</div>
        ) : (
          <>
            <StaleNote list={stale} />
            <ImportIntro
              canCopy
              remaining={remaining.length}
              onImportAll={() =>
                void importer.importAll(remaining.map((p) => accountImportSpec(chrome.base, p)))
              }
            />
            <ImportGrid>
              {shown.map((p) => {
                const sourceId = String(p.id);
                const count = (p.track_count as number | undefined) ?? 0;
                const owner = asString(p.owner);
                const tracksText = t('sync.tabs.trackCount', {
                  count,
                  defaultValue_one: '{{count}} track',
                  defaultValue_other: '{{count}} tracks',
                });
                return (
                  <ImportCard
                    key={sourceId}
                    id={`${chrome.cardIdPrefix}-${sourceId}`}
                    name={asString(p.name)}
                    meta={`${tracksText}${owner ? ` · ${owner}` : ''}`}
                    artUrl={playlistArtUrl(p)}
                    status={importer.statusOf(chrome.base, sourceId)}
                    onAction={(to) =>
                      void importer.importOrOpen(accountImportSpec(chrome.base, p), to)
                    }
                    onCopy={importer.copyAsMineFor(accountImportSpec(chrome.base, p))}
                    loadPreview={importer.previewFor(accountImportSpec(chrome.base, p))}
                    copying={importer.copyingOf(chrome.base, sourceId)}
                    onEdit={importer.editorFor(chrome.base, sourceId, asString(p.name))}
                  />
                );
              })}
            </ImportGrid>
          </>
        )}
      </div>
    </div>
  );
}

export function TidalTab() {
  const { t } = useTranslation();
  return (
    <AccountImportTab
      chrome={{
        base: 'tidal',
        title: t('sync.tabs.yourServicePlaylists', {
          defaultValue: 'Your {{service}} Playlists',
          service: 'Tidal',
        }),
        refreshBtnId: 'tidal-refresh-btn',
        refreshBtnClass: 'tidal',
        containerId: 'tidal-playlist-container',
        initialPlaceholder: t('sync.tabs.clickRefreshToLoad', {
          defaultValue: "Click 'Refresh' to load your {{service}} playlists.",
          service: 'Tidal',
        }),
        loadingPlaceholder: t('sync.tabs.loadingServicePlaylists', {
          defaultValue: '🔄 Loading {{service}} playlists...',
          service: 'Tidal',
        }),
        noun: 'Tidal',
        cardIdPrefix: 'tidal-card',
      }}
    />
  );
}

export function QobuzTab() {
  const { t } = useTranslation();
  return (
    <AccountImportTab
      chrome={{
        base: 'qobuz',
        title: t('sync.tabs.yourServicePlaylists', {
          defaultValue: 'Your {{service}} Playlists',
          service: 'Qobuz',
        }),
        refreshBtnId: 'qobuz-refresh-btn',
        refreshBtnClass: 'qobuz',
        containerId: 'qobuz-playlist-container',
        initialPlaceholder: t('sync.tabs.clickRefreshToLoad', {
          defaultValue: "Click 'Refresh' to load your {{service}} playlists.",
          service: 'Qobuz',
        }),
        loadingPlaceholder: t('sync.tabs.loadingServicePlaylists', {
          defaultValue: '🔄 Loading {{service}} playlists...',
          service: 'Qobuz',
        }),
        noun: 'Qobuz',
        cardIdPrefix: 'qobuz-card',
      }}
    />
  );
}

/**
 * The YouTube Music ACCOUNT tab: the signed-in account's own library
 * playlists (+ Liked Music), the auth-based counterpart to the `youtube` tab's
 * paste-a-link flow.
 */
export function YTMusicTab() {
  const { t } = useTranslation();
  return (
    <AccountImportTab
      chrome={{
        base: 'ytmusic',
        title: t('sync.tabs.yourServicePlaylists', {
          defaultValue: 'Your {{service}} Playlists',
          service: 'YouTube Music',
        }),
        refreshBtnId: 'ytmusic-refresh-btn',
        refreshBtnClass: 'ytmusic',
        containerId: 'ytmusic-playlist-container',
        initialPlaceholder: t('sync.tabs.clickRefreshToLoad', {
          defaultValue: "Click 'Refresh' to load your {{service}} playlists.",
          service: 'YouTube Music',
        }),
        loadingPlaceholder: t('sync.tabs.loadingServicePlaylists', {
          defaultValue: '🔄 Loading {{service}} playlists...',
          service: 'YouTube Music',
        }),
        noun: 'YouTube Music',
        cardIdPrefix: 'ytmusic-card',
      }}
    />
  );
}

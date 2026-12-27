import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useState } from 'react';

import {
  describeStatuses,
  normalizeOverride,
  normalizeStatuses,
  RELEASE_STATUS_COPY,
  RELEASE_STATUSES,
  toggleStatus,
} from '@/components/release-statuses';
import { AudiobookRouteToggle } from '@/features/audiobook-routes/audiobook-route-toggle';
import { playTrackByMetadata } from '@/features/playback/play-track';
import { dateLocale, t as i18nT, useTranslation } from '@/i18n';
import { getShellBridge } from '@/platform/shell/bridge';
import { removeWithUndo } from '@/platform/undo';
import { ActionMenu } from '@/routes/artist-detail/-ui/action-menu';

import type {
  WatchlistArtistConfig,
  WatchlistArtistLibrary,
  WatchlistArtistConfigResponse,
  WatchlistMetadataSource,
} from '../-watchlist.types';

import {
  removeWatchlistArtist,
  saveWatchlistArtistConfig,
  WATCHED_ARTISTS,
  WATCHLIST_QUERY_KEY,
  watchlistArtistConfigQueryOptions,
  type WatchlistArtistConfigUpdate,
} from '../-watchlist.api';
import {
  autoDownloadPrefFromSelect,
  autoDownloadSelectValue,
  describeAutoDownload,
  effectiveAutoDownload,
  formatRelativeScanTime,
  formatSince,
} from '../-watchlist.helpers';
import { fetchLibraryV2Album } from '../../library/-library-v2.api';
import { albumQueueRows } from '../../library/-library-v2.play';
import { hideOnError } from './hide-on-error';
import { WatchlistLinkedProviders } from './watchlist-linked-providers';

/**
 * One panel per artist (#1822). It replaces three views that each showed part
 * of the same artist: the inspector drawer, the full-screen detail and the
 * settings modal. Overview is who they are and what they are to you (your
 * plays, what you own), Rules is what the watchlist grabs,
 * Sources is where it looks. Rules and Sources share one draft and one save.
 */

export type ArtistPanelTab = 'overview' | 'rules' | 'sources';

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

type IncludeKey = (typeof RELEASE_TYPE_KEYS)[number] | (typeof CONTENT_FILTER_KEYS)[number];

const OPTION_COPY: Record<IncludeKey, { title: string; description: string }> = {
  include_albums: {
    get title() {
      return i18nT('watchlist.artistPanel.options.albums.title', { defaultValue: 'Albums' });
    },
    get description() {
      return i18nT('watchlist.artistPanel.options.albums.description', {
        defaultValue: 'Full-length studio albums',
      });
    },
  },
  include_eps: {
    get title() {
      return i18nT('watchlist.artistPanel.options.eps.title', { defaultValue: 'EPs' });
    },
    get description() {
      return i18nT('watchlist.artistPanel.options.eps.description', {
        defaultValue: 'Extended plays (4-6 tracks)',
      });
    },
  },
  include_singles: {
    get title() {
      return i18nT('watchlist.artistPanel.options.singles.title', { defaultValue: 'Singles' });
    },
    get description() {
      return i18nT('watchlist.artistPanel.options.singles.description', {
        defaultValue: 'Single tracks and 2-3 track releases',
      });
    },
  },
  include_live: {
    get title() {
      return i18nT('watchlist.artistPanel.options.liveAlbums.title', {
        defaultValue: 'Live albums',
      });
    },
    get description() {
      return i18nT('watchlist.artistPanel.options.liveAlbums.description', {
        defaultValue: 'Concert recordings and unplugged sets',
      });
    },
  },
  include_live_tracks: {
    get title() {
      return i18nT('watchlist.artistPanel.options.liveTracks.title', {
        defaultValue: 'Live tracks',
      });
    },
    get description() {
      return i18nT('watchlist.artistPanel.options.liveTracks.description', {
        defaultValue: 'Live versions on other releases, like a live bonus track',
      });
    },
  },
  include_remixes: {
    get title() {
      return i18nT('watchlist.artistPanel.options.remixes.title', { defaultValue: 'Remixes' });
    },
    get description() {
      return i18nT('watchlist.artistPanel.options.remixes.description', {
        defaultValue: 'Remix versions and edits',
      });
    },
  },
  include_acoustic: {
    get title() {
      return i18nT('watchlist.artistPanel.options.acoustic.title', { defaultValue: 'Acoustic' });
    },
    get description() {
      return i18nT('watchlist.artistPanel.options.acoustic.description', {
        defaultValue: 'Acoustic and stripped versions',
      });
    },
  },
  include_compilations: {
    get title() {
      return i18nT('watchlist.artistPanel.options.compilations.title', {
        defaultValue: 'Compilations',
      });
    },
    get description() {
      return i18nT('watchlist.artistPanel.options.compilations.description', {
        defaultValue: 'Greatest hits and collections',
      });
    },
  },
  include_instrumentals: {
    get title() {
      return i18nT('watchlist.artistPanel.options.instrumentals.title', {
        defaultValue: 'Instrumentals',
      });
    },
    get description() {
      return i18nT('watchlist.artistPanel.options.instrumentals.description', {
        defaultValue: 'Instrumental, karaoke and backing track versions',
      });
    },
  },
  include_other_artists: {
    get title() {
      return i18nT('watchlist.artistPanel.options.otherArtists.title', {
        defaultValue: 'Other artists',
      });
    },
    get description() {
      return i18nT('watchlist.artistPanel.options.otherArtists.description', {
        defaultValue: 'Tracks by other artists on tributes, soundtracks and compilations',
      });
    },
  },
};

/** The fixed lookback options from the vanilla <select>. */
const LOOKBACK_OPTIONS: { value: string; label: string }[] = [
  {
    value: '',
    get label() {
      return i18nT('watchlist.artistPanel.lookback.useGlobalSetting', {
        defaultValue: 'Use Global Setting',
      });
    },
  },
  {
    value: '7',
    get label() {
      return i18nT('watchlist.artistPanel.lookback.last7Days', { defaultValue: 'Last 7 days' });
    },
  },
  {
    value: '30',
    get label() {
      return i18nT('watchlist.artistPanel.lookback.last30Days', { defaultValue: 'Last 30 days' });
    },
  },
  {
    value: '90',
    get label() {
      return i18nT('watchlist.artistPanel.lookback.last90Days', { defaultValue: 'Last 90 days' });
    },
  },
  {
    value: '180',
    get label() {
      return i18nT('watchlist.artistPanel.lookback.last6Months', {
        defaultValue: 'Last 6 months',
      });
    },
  },
  {
    value: '365',
    get label() {
      return i18nT('watchlist.artistPanel.lookback.lastYear', { defaultValue: 'Last year' });
    },
  },
  {
    value: '730',
    get label() {
      return i18nT('watchlist.artistPanel.lookback.last2Years', { defaultValue: 'Last 2 years' });
    },
  },
  {
    value: '1825',
    get label() {
      return i18nT('watchlist.artistPanel.lookback.last5Years', { defaultValue: 'Last 5 years' });
    },
  },
  {
    value: '36500',
    get label() {
      return i18nT('watchlist.artistPanel.lookback.entireDiscography', {
        defaultValue: 'Entire discography',
      });
    },
  },
];

const METADATA_SOURCE_META: Record<
  WatchlistMetadataSource,
  { label: string; idKey: keyof WatchlistArtistConfigResponse }
> = {
  spotify: { label: 'Spotify', idKey: 'spotify_artist_id' },
  deezer: { label: 'Deezer', idKey: 'deezer_artist_id' },
  itunes: { label: 'Apple Music', idKey: 'itunes_artist_id' },
  discogs: { label: 'Discogs', idKey: 'discogs_artist_id' },
  musicbrainz: { label: 'MusicBrainz', idKey: 'musicbrainz_artist_id' },
};

const METADATA_SOURCE_ORDER: WatchlistMetadataSource[] = [
  'spotify',
  'deezer',
  'itunes',
  'discogs',
  'musicbrainz',
];

/** at least one release type must be selected. */
export function artistConfigIsSavable(config: Pick<WatchlistArtistConfig, IncludeKey>): boolean {
  return RELEASE_TYPE_KEYS.some((key) => config[key]);
}

/** "1,234,567" — the vanilla hero used the app's formatNumber for followers. */
export function formatFollowers(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '0';
  return value.toLocaleString('en-US');
}

/**
 * Which provider the "View Discography" link should use.
 *
 * Prefers the id belonging to the ACTIVE music source so the discography page
 * opens against the provider the rest of the app is using, then falls back
 * through the remaining matches. iTunes is the explicit fallback before the
 * generic chain, matching the vanilla ladder exactly.
 *
 * A pinned source is safe in exactly two cases, and the server reports both:
 * its provider is alive (`available_sources`), or its id resolves straight to
 * a LIBRARY artist (`library_resolvable_sources`). Pinning anything else
 * navigates into a guaranteed "provider is unavailable" 503. With no server
 * knowledge at all every source stays eligible.
 */
export function pickDiscographySource(
  payload: Pick<
    WatchlistArtistConfigResponse,
    | 'spotify_artist_id'
    | 'itunes_artist_id'
    | 'deezer_artist_id'
    | 'discogs_artist_id'
    | 'musicbrainz_artist_id'
    | 'global_metadata_source'
    | 'available_sources'
    | 'library_resolvable_sources'
  >,
): { id: string; source: string } | null {
  const active = (payload.global_metadata_source || '').toLowerCase();
  const available = payload.available_sources;
  const resolvable = payload.library_resolvable_sources;
  const serverKnows = available != null || resolvable != null;
  const pick = (source: string, id: string | null | undefined): string | null => {
    if (!id) return null;
    if (!serverKnows) return id;
    return available?.includes(source) || resolvable?.includes(source) ? id : null;
  };

  const spotify = pick('spotify', payload.spotify_artist_id);
  const itunes = pick('itunes', payload.itunes_artist_id);
  const deezer = pick('deezer', payload.deezer_artist_id);
  const discogs = pick('discogs', payload.discogs_artist_id);
  const musicbrainz = pick('musicbrainz', payload.musicbrainz_artist_id);

  if (active.includes('spotify') && spotify) return { id: spotify, source: 'spotify' };
  if (active.includes('discogs') && discogs) return { id: discogs, source: 'discogs' };
  if (active.includes('deezer') && deezer) return { id: deezer, source: 'deezer' };
  if (active.includes('musicbrainz') && musicbrainz)
    return { id: musicbrainz, source: 'musicbrainz' };
  if (itunes) return { id: itunes, source: 'itunes' };

  if (spotify) return { id: spotify, source: 'spotify' };
  if (discogs) return { id: discogs, source: 'discogs' };
  if (deezer) return { id: deezer, source: 'deezer' };
  if (musicbrainz) return { id: musicbrainz, source: 'musicbrainz' };
  return null;
}

/** the fields a save sends, in the server's shape. */
function updateFromDraft(draft: WatchlistArtistConfig): WatchlistArtistConfigUpdate {
  return {
    include_albums: draft.include_albums,
    include_eps: draft.include_eps,
    include_singles: draft.include_singles,
    include_live: draft.include_live,
    include_live_tracks: draft.include_live_tracks ?? draft.include_live,
    include_remixes: draft.include_remixes,
    include_acoustic: draft.include_acoustic,
    include_compilations: draft.include_compilations,
    include_instrumentals: draft.include_instrumentals,
    include_other_artists: draft.include_other_artists,
    // The preference, never the legacy boolean: the server reads
    // `auto_download` as a deliberate choice, so sending it on every save
    // would opt every artist the user ever opened out of the global default.
    auto_download_pref: draft.auto_download_pref ?? null,
    quality_profile_id: draft.quality_profile_id,
    lookback_days: draft.lookback_days,
    preferred_metadata_source: draft.preferred_metadata_source,
    // always said, so the server knows which rules a save means (#1822)
    follow_defaults: Boolean(draft.follow_defaults),
    // #2175: null follows the library-wide statuses
    release_statuses: normalizeOverride(draft.release_statuses),
  };
}

/** #2175: does this artist go by anything but the defaults? Its own release
 *  rules, or its own release statuses. */
export function artistHasOwnRules(
  config: Pick<WatchlistArtistConfig, 'follow_defaults' | 'release_statuses'>,
): boolean {
  return !config.follow_defaults || normalizeOverride(config.release_statuses) !== null;
}

interface Props {
  profileId: number;
  artistId: string;
  initialTab: ArtistPanelTab;
  onClose: () => void;
}

export function WatchlistArtistPanel({ profileId, artistId, initialTab, onClose }: Props) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { t } = useTranslation();
  const configQuery = useQuery(watchlistArtistConfigQueryOptions(profileId, artistId));
  const payload = configQuery.data;

  const [tab, setTab] = useState<ArtistPanelTab>(initialTab);
  useEffect(() => setTab(initialTab), [initialTab, artistId]);
  const [bioOpen, setBioOpen] = useState(false);
  const [heroFailed, setHeroFailed] = useState(false);
  useEffect(() => {
    setBioOpen(false);
    setHeroFailed(false);
  }, [artistId]);

  const [draft, setDraft] = useState<WatchlistArtistConfig | null>(null);
  // Adopt the server config once, and again if a re-link refetches it. Editing
  // starts from what is stored, never from invented defaults.
  useEffect(() => {
    if (payload?.config) setDraft(payload.config);
  }, [payload?.config]);

  const dirty = useMemo(() => {
    if (!draft || !payload?.config) return false;
    return (
      JSON.stringify(updateFromDraft(draft)) !== JSON.stringify(updateFromDraft(payload.config))
    );
  }, [draft, payload?.config]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const save = useMutation({
    mutationFn: (update: WatchlistArtistConfigUpdate) =>
      saveWatchlistArtistConfig(artistId, update),
    onSuccess: async () => {
      window.showToast?.(
        t('watchlist.artistPanel.toast.saved', { defaultValue: 'Artist preferences saved' }),
        'success',
      );
      await queryClient.invalidateQueries({ queryKey: WATCHLIST_QUERY_KEY });
    },
    onError: (error: Error) =>
      window.showToast?.(
        t('watchlist.artistPanel.toast.saveFailed', {
          defaultValue: 'Error saving preferences: {{error}}',
          error: error.message,
        }),
        'error',
      ),
  });

  const artist = payload?.artist;
  const config = payload?.config;
  const name = artist?.name ?? '';

  const onSave = () => {
    if (!draft) return;
    if (!draft.follow_defaults && !artistConfigIsSavable(draft)) {
      window.showToast?.(
        t('watchlist.artistPanel.toast.selectReleaseType', {
          defaultValue: 'Please select at least one release type',
        }),
        'error',
      );
      return;
    }
    save.mutate(updateFromDraft(draft));
  };

  const onRemove = () => {
    removeWithUndo({
      scope: WATCHED_ARTISTS,
      ids: [artistId],
      message: t('watchlist.artistPanel.toast.removed', {
        defaultValue: 'Removed {{name}} from your watchlist',
        name: name || t('watchlist.artistPanel.theArtist', { defaultValue: 'the artist' }),
      }),
      commit: async () => {
        await removeWatchlistArtist(artistId);
        await queryClient.invalidateQueries({ queryKey: WATCHLIST_QUERY_KEY });
        try {
          window.updateWatchlistButtonCount?.();
        } catch {
          /* non-fatal */
        }
      },
    });
    onClose();
  };

  // changing a rule on an artist that follows the defaults gives it its own
  // rules, starting from the defaults it was getting
  const setFlag = (key: IncludeKey, value: boolean) =>
    setDraft((previous) =>
      previous ? { ...previous, follow_defaults: false, [key]: value } : previous,
    );
  const setFollow = (follow: boolean) =>
    setDraft((previous) => {
      if (!previous) return previous;
      if (!follow) return { ...previous, follow_defaults: false };
      // show the rules it will get. its own release statuses go back to the
      // library's too, like Reset all to defaults (#2175)
      const defaults = payload?.config?.defaults ?? {};
      const next = { ...previous, follow_defaults: true, release_statuses: null };
      for (const key of [...RELEASE_TYPE_KEYS, ...CONTENT_FILTER_KEYS]) {
        const value = defaults[key];
        if (typeof value === 'boolean') next[key] = value;
      }
      return next;
    });
  const following = Boolean(draft?.follow_defaults);
  const libraryStatuses = normalizeStatuses(payload?.config?.library_release_statuses);
  const ownStatuses = draft ? normalizeOverride(draft.release_statuses) : null;
  const setOwnStatuses = (statuses: WatchlistArtistConfig['release_statuses']) =>
    setDraft((previous) => (previous ? { ...previous, release_statuses: statuses } : previous));

  const discography = payload ? pickDiscographySource(payload) : null;
  const releases = payload?.recent_releases ?? [];
  const library = payload?.library ?? null;
  const listening = payload?.listening ?? null;
  // the Library v2 album play the library page and the dashboard use: every
  // queued row has a file
  const playLibraryAlbum = async (album: WatchlistArtistLibrary['recent_albums'][number]) => {
    if (!library) return;
    try {
      const tracks = albumQueueRows(await fetchLibraryV2Album(Number(album.id)), name)
        .filter((row) => row.is_library)
        .map((row) => ({
          ...row,
          playback_status: 'ready',
          image_url: row.image_url || album.thumb_url || null,
        }));
      if (!tracks.length) {
        window.showToast?.(
          t('watchlist.artistPanel.toast.noPlayableTracks', {
            defaultValue: 'No playable tracks in {{album}}',
            album: album.title,
          }),
          'info',
        );
        return;
      }
      await window.playTrackList?.(tracks, album.title);
    } catch {
      window.showToast?.(
        t('watchlist.artistPanel.toast.couldNotPlay', {
          defaultValue: 'Could not play {{album}}',
          album: album.title,
        }),
        'error',
      );
    }
  };
  const openLibraryArtist = () => {
    if (!library) return;
    onClose();
    void window.navigateToPage?.('artist-detail', {
      artistId: library.artist_id,
      artistName: name,
    });
  };
  // an artist the library holds opens there (its discovery view for the
  // discography), in the header this profile picked for outside arrivals.
  // no onClose: it rewrites the watchlist url and would win over this
  const openInLibrary = (discography: boolean) => {
    if (!library) return;
    void navigate({
      href: `/library?artist=${library.artist_id}${discography ? '&releases=all' : ''}`,
    });
  };
  const metaTags = [artist?.style, artist?.mood, artist?.label].filter((value): value is string =>
    Boolean(value),
  );
  const globalSource = payload?.global_metadata_source || 'deezer';
  const globalSourceLabel =
    METADATA_SOURCE_META[globalSource as WatchlistMetadataSource]?.label ?? globalSource;
  const scanText = config?.last_scan_timestamp
    ? formatRelativeScanTime(config.last_scan_timestamp)
    : t('watchlist.artistPanel.scan.neverScanned', { defaultValue: 'Never scanned' });
  const addedText = config?.date_added
    ? t('watchlist.artistPanel.added', {
        defaultValue: 'added {{when}}',
        when: new Date(config.date_added).toLocaleDateString(dateLocale()),
      })
    : '';

  const heroImage = !heroFailed && artist?.image_url ? artist.image_url : null;
  const headText = (
    <div className="wap-head-text">
      <h2 className="wap-name" title={name}>
        {library && name ? (
          <button
            type="button"
            className="wap-name-link"
            title={t('watchlist.artistPanel.head.openInLibrary', {
              defaultValue: 'Open {{name}} in the library',
              name,
            })}
            onClick={() => openInLibrary(false)}
          >
            {name}
          </button>
        ) : (
          name || t('watchlist.artistPanel.head.loading', { defaultValue: 'Loading…' })
        )}
      </h2>
      <span className="wap-sub">
        {config ? (
          <span className={`wap-pill${artistHasOwnRules(config) ? ' wap-pill--custom' : ''}`}>
            {artistHasOwnRules(config)
              ? t('watchlist.artistPanel.pill.customRules', { defaultValue: 'Custom rules' })
              : t('watchlist.artistPanel.pill.defaults', { defaultValue: 'Defaults' })}
          </span>
        ) : null}
        {scanText}
        {addedText ? ` · ${addedText}` : ''}
      </span>
    </div>
  );
  const headActions = (
    <>
      <ActionMenu
        className="wap-menu"
        items={[
          {
            key: 'remove',
            label: t('watchlist.artistPanel.menu.removeFromWatchlist', {
              defaultValue: 'Remove from watchlist',
            }),
            danger: true,
            onSelect: () => void onRemove(),
          },
        ]}
        trigger={(props) => (
          <button
            type="button"
            className="watchlist-inspector-close-btn"
            aria-label={t('watchlist.artistPanel.menu.trigger', { defaultValue: 'Artist actions' })}
            {...props}
            ref={props.ref as (el: HTMLButtonElement | null) => void}
          >
            ⋯
          </button>
        )}
      />
      <button
        type="button"
        className="watchlist-inspector-close-btn"
        aria-label={t('common.action.close', { defaultValue: 'Close' })}
        onClick={onClose}
      >
        ✕
      </button>
    </>
  );

  return (
    <div className="watchlist-inspector-backdrop" onClick={onClose}>
      <div
        className="watchlist-inspector-drawer wap"
        role="dialog"
        aria-modal="true"
        aria-label={
          name
            ? t('watchlist.artistPanel.dialog.label', {
                defaultValue: '{{name}} on your watchlist',
                name,
              })
            : t('watchlist.artistPanel.dialog.labelFallback', {
                defaultValue: 'Watchlist artist',
              })
        }
        onClick={(event) => event.stopPropagation()}
      >
        {heroImage ? (
          <div className="wap-hero">
            <img
              className="wap-hero-img"
              src={heroImage}
              alt=""
              onError={() => setHeroFailed(true)}
            />
            <div className="wap-hero-actions">{headActions}</div>
            <div className="wap-hero-text">{headText}</div>
          </div>
        ) : (
          <div className="wap-head">
            <span className="wap-avatar wap-avatar--empty" aria-hidden="true" />
            {headText}
            {headActions}
          </div>
        )}

        <div
          className="wap-tabs"
          role="tablist"
          aria-label={t('watchlist.artistPanel.tabs.aria', { defaultValue: 'Artist panel' })}
        >
          {(['overview', 'rules', 'sources'] as const).map((key) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={tab === key}
              className={`wap-tab${tab === key ? ' is-on' : ''}`}
              onClick={() => setTab(key)}
            >
              {key === 'overview'
                ? t('watchlist.artistPanel.tab.overview', { defaultValue: 'Overview' })
                : key === 'rules'
                  ? t('watchlist.artistPanel.tab.rules', { defaultValue: 'Rules' })
                  : t('watchlist.artistPanel.tab.sources', { defaultValue: 'Sources' })}
            </button>
          ))}
        </div>

        {configQuery.isError ? (
          <p className="wap-note">
            {t('watchlist.artistPanel.errors.load', {
              defaultValue: "Could not load this artist's settings.",
            })}
          </p>
        ) : null}

        {tab === 'overview' ? (
          <div className="wap-body">
            {artist?.followers || artist?.popularity ? (
              <div className="wap-stats">
                {artist.followers ? (
                  <div>
                    <b>{formatFollowers(artist.followers)}</b>
                    <span>
                      {t('watchlist.artistPanel.stats.followers', { defaultValue: 'Followers' })}
                    </span>
                  </div>
                ) : null}
                {artist.popularity ? (
                  <div>
                    <b>{artist.popularity}/100</b>
                    <span>
                      {t('watchlist.artistPanel.stats.popularity', {
                        defaultValue: 'Popularity',
                      })}
                    </span>
                  </div>
                ) : null}
              </div>
            ) : null}
            {artist?.genres && artist.genres.length > 0 ? (
              <div className="wap-tags">
                {artist.genres.map((genre) => (
                  <span key={genre}>{genre}</span>
                ))}
              </div>
            ) : null}
            {metaTags.length > 0 ? (
              <div className="wap-tags wap-tags--quiet">
                {metaTags.map((tag) => (
                  <span key={tag}>{tag}</span>
                ))}
              </div>
            ) : null}
            {listening ? (
              <section className="wap-section">
                <h3>
                  {t('watchlist.artistPanel.listening.title', { defaultValue: 'Your listening' })}
                </h3>
                <div className="wap-listen">
                  <div className="wap-listen-top">
                    <div className="wap-listen-hero">
                      <b>{listening.play_count.toLocaleString()}</b>
                      <span>
                        {t('watchlist.artistPanel.listening.plays', {
                          count: listening.play_count,
                          defaultValue_one: 'play',
                          defaultValue_other: 'plays',
                        })}
                      </span>
                    </div>
                    <PlaysByMonth months={listening.months ?? []} />
                  </div>
                  <p className="wap-listen-meta">
                    {t('watchlist.artistPanel.listening.last30Days', {
                      defaultValue: '{{plays}} in the last 30 days',
                      plays: listening.plays_30d.toLocaleString(),
                    })}
                    {listening.last_played
                      ? ` · ${t('watchlist.artistPanel.listening.lastPlayed', {
                          defaultValue: 'last played {{when}}',
                          when: formatSince(listening.last_played),
                        })}`
                      : ''}
                  </p>
                  {listening.top_tracks.length > 0 ? (
                    <ol className="wap-toptracks">
                      {listening.top_tracks.map((track) => (
                        <li key={track.title}>
                          <button
                            type="button"
                            title={t('watchlist.artistPanel.playTitle', {
                              defaultValue: 'Play {{title}}',
                              title: track.title,
                            })}
                            onClick={() =>
                              void playTrackByMetadata(
                                getShellBridge(),
                                track.title,
                                name,
                                track.album,
                              )
                            }
                          >
                            <span className="wap-toptrack-art" aria-hidden="true">
                              {track.thumb_url ? (
                                <img src={track.thumb_url} alt="" onError={hideOnError} />
                              ) : null}
                            </span>
                            <span className="wap-toptrack-text">
                              <span>{track.title}</span>
                              {/* a single's album is its own title, so it says nothing */}
                              {track.album &&
                              track.album.toLowerCase() !== track.title.toLowerCase() ? (
                                <small>{track.album}</small>
                              ) : null}
                            </span>
                            <span className="wap-toptrack-count">
                              {track.play_count.toLocaleString()}
                              <small>
                                {t('watchlist.artistPanel.listening.plays', {
                                  count: track.play_count,
                                  defaultValue_one: 'play',
                                  defaultValue_other: 'plays',
                                })}
                              </small>
                            </span>
                          </button>
                        </li>
                      ))}
                    </ol>
                  ) : null}
                </div>
              </section>
            ) : null}
            {library ? (
              <section className="wap-section">
                <div className="wap-section-head">
                  <h3>
                    {t('watchlist.artistPanel.library.title', { defaultValue: 'In your library' })}
                  </h3>
                  <button type="button" className="wap-link" onClick={openLibraryArtist}>
                    {t('watchlist.artistPanel.library.open', { defaultValue: 'Open' })}
                  </button>
                </div>
                <span className="wap-hint">
                  {t('watchlist.artistPanel.library.albumCount', {
                    count: library.album_count,
                    defaultValue_one: '{{count}} album',
                    defaultValue_other: '{{count}} albums',
                  })}{' '}
                  ·{' '}
                  {t('watchlist.artistPanel.library.trackCount', {
                    count: library.track_count,
                    defaultValue_one: '{{count}} track',
                    defaultValue_other: '{{count}} tracks',
                  })}
                </span>
                {library.recent_albums.length > 0 ? (
                  <div className="wap-releases">
                    {library.recent_albums.map((album) => (
                      <button
                        key={String(album.id)}
                        type="button"
                        className="wap-release-btn"
                        title={t('watchlist.artistPanel.playTitle', {
                          defaultValue: 'Play {{title}}',
                          title: album.title,
                        })}
                        onClick={() => void playLibraryAlbum(album)}
                      >
                        <span className="wap-release-art">
                          {album.thumb_url ? (
                            <img src={album.thumb_url} alt="" onError={hideOnError} />
                          ) : (
                            <span className="wap-cover-empty" aria-hidden="true" />
                          )}
                          <span className="wap-release-play" aria-hidden="true">
                            ▶
                          </span>
                        </span>
                        <span>{album.title}</span>
                        <small>
                          {formatSince(album.added_at)
                            ? t('watchlist.artistPanel.added', {
                                defaultValue: 'added {{when}}',
                                when: formatSince(album.added_at),
                              })
                            : album.year ||
                              t('watchlist.artistPanel.library.albumTracksFallback', {
                                count: album.track_count,
                                defaultValue: '{{count}} tracks',
                              })}
                        </small>
                      </button>
                    ))}
                  </div>
                ) : null}
              </section>
            ) : null}
            {releases.length > 0 ? (
              <section className="wap-section">
                <h3>
                  {t('watchlist.artistPanel.releases.title', { defaultValue: 'Recent releases' })}
                </h3>
                <div className="wap-releases">
                  {releases.map((release) => (
                    <div key={`${release.album_name}-${release.release_date ?? ''}`}>
                      {release.album_cover_url ? (
                        <img src={release.album_cover_url} alt="" />
                      ) : (
                        <span className="wap-cover-empty" aria-hidden="true" />
                      )}
                      <span>{release.album_name}</span>
                      <small>
                        {release.release_date ||
                          t('watchlist.artistPanel.releases.unknownDate', {
                            defaultValue: 'Unknown date',
                          })}
                        {release.track_count
                          ? t('watchlist.artistPanel.releases.tracks', {
                              count: release.track_count,
                              defaultValue: ' · {{count}} tracks',
                            })
                          : ''}
                      </small>
                    </div>
                  ))}
                </div>
              </section>
            ) : null}
            {artist?.summary ? (
              <section className="wap-section">
                <h3>{t('watchlist.artistPanel.about.title', { defaultValue: 'About' })}</h3>
                <p className={`wap-bio${bioOpen ? '' : ' is-clamped'}`}>{artist.summary}</p>
                <button
                  type="button"
                  className="wap-link wap-link--start"
                  onClick={() => setBioOpen((open) => !open)}
                >
                  {bioOpen
                    ? t('watchlist.artistPanel.about.less', { defaultValue: 'Less' })
                    : t('watchlist.artistPanel.about.more', { defaultValue: 'More' })}
                </button>
              </section>
            ) : null}
            <button
              type="button"
              className="wl-chip wl-chip--cta wap-discog"
              disabled={!discography && !library}
              title={
                payload && !discography && !library
                  ? t('watchlist.artistPanel.button.discographyDisabledTitle', {
                      defaultValue:
                        'This artist is only matched on disabled metadata sources. Match it to your active source under Sources.',
                    })
                  : undefined
              }
              onClick={() => {
                if (library) return openInLibrary(true);
                if (!discography) return;
                onClose();
                void navigate({
                  to: '/artist-detail/$source/$id',
                  params: { source: discography.source, id: discography.id },
                  // the name lets the library find an artist without this id
                  search: { name },
                });
              }}
            >
              {t('watchlist.artistPanel.button.viewDiscography', {
                defaultValue: 'View Discography',
              })}
            </button>
          </div>
        ) : null}

        {tab === 'rules' && draft ? (
          // the id is what helper.js keys its contextual help off
          <div className="wap-body" id="watchlist-artist-config-modal">
            <label className="wap-follow">
              <span>
                <b>
                  {t('watchlist.artistPanel.rules.followDefaults', {
                    defaultValue: 'Follow watchlist defaults',
                  })}
                </b>
                <small className="wap-hint">
                  {following
                    ? t('watchlist.artistPanel.rules.followHintOn', {
                        defaultValue:
                          'Uses the defaults, and changes with them. Change a rule below to give this artist its own.',
                      })
                    : t('watchlist.artistPanel.rules.followHintOff', {
                        defaultValue: 'This artist has its own rules.',
                      })}
                </small>
              </span>
              <input
                type="checkbox"
                role="switch"
                checked={following}
                onChange={(event) => setFollow(event.target.checked)}
              />
            </label>

            <section className="config-section wap-section wap-grab">
              <h3>
                {t('watchlist.artistPanel.rules.whatToGrab', { defaultValue: 'What to grab' })}
              </h3>
              <div className="wap-chips">
                {RELEASE_TYPE_KEYS.map((key) => (
                  <ToggleChip
                    key={key}
                    checked={draft[key]}
                    onChange={(value) => setFlag(key, value)}
                    {...OPTION_COPY[key]}
                  />
                ))}
              </div>
            </section>

            <section className="config-section wap-section wap-include">
              <h3>
                {t('watchlist.artistPanel.rules.alsoInclude', { defaultValue: 'Also include' })}
              </h3>
              <div className="wap-chips">
                {CONTENT_FILTER_KEYS.map((key) => (
                  <ToggleChip
                    key={key}
                    checked={draft[key]}
                    onChange={(value) => setFlag(key, value)}
                    {...OPTION_COPY[key]}
                  />
                ))}
              </div>
            </section>

            {/* #2175: inherit or its own, like auto-download below. The chips
                only show for its own: the default is said in the option. */}
            <section className="config-section wap-section">
              <label className="wap-label" htmlFor="watchlist-config-release-status">
                {t('watchlist.artistPanel.rules.releaseStatus', {
                  defaultValue: 'Release status',
                })}
              </label>
              <select
                id="watchlist-config-release-status"
                className="form-select"
                value={ownStatuses ? 'custom' : 'inherit'}
                onChange={(event) =>
                  setOwnStatuses(event.target.value === 'custom' ? [...libraryStatuses] : null)
                }
              >
                <option value="inherit">
                  {t('watchlist.artistPanel.rules.useDefaultStatuses', {
                    defaultValue: 'Use the default ({{statuses}})',
                    statuses: describeStatuses(libraryStatuses),
                  })}
                </option>
                <option value="custom">
                  {t('watchlist.artistPanel.rules.pickForArtist', {
                    defaultValue: 'Pick for this artist',
                  })}
                </option>
              </select>
              {ownStatuses ? (
                <div
                  className="wap-chips"
                  role="group"
                  aria-label={t('watchlist.artistPanel.rules.statusesAria', {
                    defaultValue: 'Release statuses',
                  })}
                >
                  {RELEASE_STATUSES.map((status) => {
                    const on = ownStatuses.includes(status);
                    return (
                      <ToggleChip
                        key={status}
                        checked={on}
                        disabled={on && ownStatuses.length === 1}
                        onChange={(value) =>
                          setOwnStatuses(toggleStatus(ownStatuses, status, value))
                        }
                        title={RELEASE_STATUS_COPY[status].label}
                        description={RELEASE_STATUS_COPY[status].hint}
                      />
                    );
                  })}
                </div>
              ) : null}
              <small className="wap-hint">
                {t('watchlist.artistPanel.rules.statusesHint', {
                  defaultValue:
                    'Statuses come from MusicBrainz. A release from another source, or with no status, always gets through.',
                })}
              </small>
            </section>

            <section className="config-section wap-section">
              <label className="wap-label" htmlFor="watchlist-config-auto-download">
                {t('watchlist.artistPanel.rules.newReleasesForArtist', {
                  defaultValue: 'New releases from this artist',
                })}
              </label>
              {/* Three states, not a checkbox. "Follow the global" is a real,
                  distinct answer: it is what lets the defaults move every artist
                  the user never had an opinion about. */}
              <select
                id="watchlist-config-auto-download"
                className="form-select"
                value={autoDownloadSelectValue(draft.auto_download_pref)}
                onChange={(event) =>
                  setDraft((previous) =>
                    previous
                      ? {
                          ...previous,
                          auto_download_pref: autoDownloadPrefFromSelect(event.target.value),
                          // Keep the legacy mirror in step so anything still
                          // reading the boolean shows the same answer.
                          auto_download: effectiveAutoDownload(
                            autoDownloadPrefFromSelect(event.target.value),
                            previous.global_auto_download ?? true,
                          ),
                        }
                      : previous,
                  )
                }
              >
                <option value="inherit">
                  {t('watchlist.artistPanel.rules.globalDefaultOption', {
                    defaultValue: 'Use the global default (currently {{state}})',
                    state:
                      draft.global_auto_download === false
                        ? t('watchlist.artistPanel.rules.stateOff', { defaultValue: 'off' })
                        : t('watchlist.artistPanel.rules.stateOn', { defaultValue: 'on' }),
                  })}
                </option>
                <option value="always">
                  {t('watchlist.artistPanel.rules.alwaysDownload', {
                    defaultValue: 'Always download',
                  })}
                </option>
                <option value="never">
                  {t('watchlist.artistPanel.rules.neverDownload', {
                    defaultValue: 'Never download — follow only',
                  })}
                </option>
              </select>
              <small className="wap-hint">
                {describeAutoDownload(draft.auto_download_pref, draft.global_auto_download ?? true)}
              </small>
            </section>

            <details className="wap-advanced">
              <summary>
                {t('watchlist.artistPanel.rules.advanced', { defaultValue: 'Advanced' })}
              </summary>
              <div className="wap-advanced-body">
                <label className="wap-label" htmlFor="watchlist-config-quality-profile">
                  {t('watchlist.artistPanel.rules.qualityProfile', {
                    defaultValue: 'Quality Profile',
                  })}
                </label>
                <select
                  id="watchlist-config-quality-profile"
                  className="form-select"
                  value={draft.quality_profile_id != null ? String(draft.quality_profile_id) : ''}
                  onChange={(event) =>
                    setDraft((previous) =>
                      previous
                        ? {
                            ...previous,
                            quality_profile_id: event.target.value
                              ? Number.parseInt(event.target.value, 10)
                              : null,
                          }
                        : previous,
                    )
                  }
                >
                  {/* Explicit "Use default" so an artist with no saved profile —
                      or one whose profile was since deleted — never silently
                      adopts the first listed profile on save. */}
                  <option value="">
                    {t('watchlist.artistPanel.rules.useDefaultProfile', {
                      defaultValue: 'Use default',
                    })}
                  </option>
                  {(payload?.quality_profiles ?? []).map((profile) => (
                    <option key={profile.id} value={String(profile.id)}>
                      {profile.name ||
                        t('watchlist.artistPanel.rules.profileNameFallback', {
                          defaultValue: 'Profile {{id}}',
                          id: profile.id,
                        })}
                      {profile.is_default
                        ? t('watchlist.artistPanel.rules.profileIsDefault', {
                            defaultValue: ' (Default)',
                          })
                        : ''}
                    </option>
                  ))}
                </select>
                <small className="wap-hint">
                  {t('watchlist.artistPanel.rules.qualityProfileHint', {
                    defaultValue: 'Every release this artist queues uses it.',
                  })}
                </small>

                <label className="wap-label" htmlFor="watchlist-config-lookback">
                  {t('watchlist.artistPanel.rules.scanLookback', {
                    defaultValue: 'Scan lookback',
                  })}
                </label>
                <select
                  id="watchlist-config-lookback"
                  className="form-select"
                  value={draft.lookback_days != null ? String(draft.lookback_days) : ''}
                  onChange={(event) =>
                    setDraft((previous) =>
                      previous
                        ? {
                            ...previous,
                            lookback_days: event.target.value
                              ? Number.parseInt(event.target.value, 10)
                              : null,
                          }
                        : previous,
                    )
                  }
                >
                  {LOOKBACK_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
                <small className="wap-hint">
                  {t('watchlist.artistPanel.rules.scanLookbackHint', {
                    defaultValue: 'How far back the first scan of this artist looks.',
                  })}
                </small>

                {artist?.name ? (
                  <>
                    <span className="wap-label">
                      {t('watchlist.artistPanel.rules.audiobooks', {
                        defaultValue: 'Audiobooks',
                      })}
                    </span>
                    <small className="wap-hint">
                      {t('watchlist.artistPanel.rules.audiobooksHint', {
                        defaultValue:
                          "File this artist's downloads in the audiobook library, for spoken-word releases like children's audio plays. Applies to every download.",
                      })}
                    </small>
                    <AudiobookRouteToggle name={String(artist.name)} />
                  </>
                ) : null}
              </div>
            </details>
          </div>
        ) : null}

        {tab === 'sources' && draft ? (
          <div className="wap-body">
            <section className="wap-section">
              <h3>{t('watchlist.artistPanel.sources.title', { defaultValue: 'Scan source' })}</h3>
              <small className="wap-hint">
                {t('watchlist.artistPanel.sources.hint', {
                  defaultValue: "Which provider is asked for this artist's new releases.",
                })}
              </small>
              <div className="config-metadata-source-selector">
                <button
                  type="button"
                  className={`config-msrc-btn${!draft.preferred_metadata_source ? ' active' : ''}`}
                  title={t('watchlist.artistPanel.sources.useGlobalDefaultTitle', {
                    defaultValue: 'Use global default ({{source}})',
                    source: globalSourceLabel,
                  })}
                  onClick={() =>
                    setDraft((previous) =>
                      previous ? { ...previous, preferred_metadata_source: null } : previous,
                    )
                  }
                >
                  <span className="config-msrc-label">
                    {t('watchlist.artistPanel.sources.defaultLabel', {
                      defaultValue: 'Default ({{source}})',
                      source: globalSourceLabel,
                    })}
                  </span>
                </button>
                {/* Only providers this artist is actually matched on can be
                    chosen as its scan source. */}
                {METADATA_SOURCE_ORDER.filter((key) =>
                  Boolean(payload?.[METADATA_SOURCE_META[key].idKey]),
                ).map((key) => (
                  <button
                    key={key}
                    type="button"
                    className={`config-msrc-btn${draft.preferred_metadata_source === key ? ' active' : ''}`}
                    title={METADATA_SOURCE_META[key].label}
                    onClick={() =>
                      setDraft((previous) =>
                        previous ? { ...previous, preferred_metadata_source: key } : previous,
                      )
                    }
                  >
                    <span className="config-msrc-label">{METADATA_SOURCE_META[key].label}</span>
                  </button>
                ))}
              </div>
            </section>
            {payload ? (
              <WatchlistLinkedProviders
                profileId={profileId}
                artistId={artistId}
                payload={payload}
              />
            ) : null}
          </div>
        ) : null}

        {dirty ? (
          <div className="wap-savebar">
            <span>
              {t('watchlist.artistPanel.savebar.unsaved', { defaultValue: 'Unsaved changes' })}
            </span>
            <button
              type="button"
              className="wl-chip wl-chip--slate"
              onClick={() => payload?.config && setDraft(payload.config)}
            >
              {t('watchlist.artistPanel.savebar.discard', { defaultValue: 'Discard' })}
            </button>
            <button
              type="button"
              className="wl-chip wl-chip--cta"
              disabled={save.isPending}
              onClick={onSave}
            >
              {save.isPending
                ? t('watchlist.artistPanel.savebar.saving', { defaultValue: 'Saving…' })
                : t('watchlist.artistPanel.savebar.save', { defaultValue: 'Save changes' })}
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}

function ToggleChip({
  checked,
  disabled,
  onChange,
  title,
  description,
}: {
  checked: boolean;
  disabled?: boolean;
  onChange: (value: boolean) => void;
  title: string;
  description: string;
}) {
  return (
    <label className={`wap-chip${checked ? ' is-on' : ''}`} title={description}>
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
      />
      {title}
    </label>
  );
}

/**
 * plays per month, the last 12. one series, so no legend: the section names
 * it. a month with no plays keeps a stub so the year still reads as a year.
 */
function PlaysByMonth({ months }: { months: Array<{ month: string; plays: number }> }) {
  const { t } = useTranslation();
  if (months.length === 0) return null;
  const peak = Math.max(1, ...months.map((entry) => entry.plays));
  const label = (key: string, style: 'short' | 'long') => {
    const [year, month] = key.split('-').map(Number);
    return new Date(Date.UTC(year, month - 1, 1)).toLocaleString(dateLocale(), {
      month: style,
      timeZone: 'UTC',
      ...(style === 'long' ? { year: 'numeric' } : {}),
    });
  };
  return (
    <figure
      className="wap-months"
      aria-label={t('watchlist.artistPanel.playsByMonth.aria', {
        defaultValue: 'Plays per month, the last 12 months',
      })}
    >
      <div className="wap-months-bars">
        {months.map((entry) => {
          const tip = t('watchlist.artistPanel.playsByMonth.tip', {
            count: entry.plays,
            plays: entry.plays.toLocaleString(),
            month: label(entry.month, 'long'),
            defaultValue_one: '{{month}}: {{plays}} play',
            defaultValue_other: '{{month}}: {{plays}} plays',
          });
          return (
            <span key={entry.month} className="wap-months-col" data-tip={tip} aria-label={tip}>
              <span
                className={`wap-months-bar${entry.plays ? '' : ' is-empty'}`}
                style={entry.plays ? { height: `${(entry.plays / peak) * 100}%` } : undefined}
              />
            </span>
          );
        })}
      </div>
      <figcaption className="wap-months-axis">
        <span>{label(months[0].month, 'short')}</span>
        <span>{label(months[months.length - 1].month, 'short')}</span>
      </figcaption>
    </figure>
  );
}

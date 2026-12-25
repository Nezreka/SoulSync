/**
 * The dashboard content band: ONE full-width card holding the rails behind a
 * tab switcher — Recently Added | Fresh Releases | SoulSync Charts.
 *
 * One container instead of two (Boulder: "maybe recently added and fresh
 * releases can be one section? … i like it pretty and elegant"). The tabs
 * earn their keep three ways:
 * - half the chrome: one purple card, one strip of covers, no second box
 *   competing for the fold;
 * - each feed keeps its own identity (title, subtitle, click behaviour)
 *   without stacking two scrollbars;
 * - a feed with no rows simply has no tab, and with both empty the band
 *   renders NOTHING — a fresh install sees the ops grid it always saw.
 *
 * Clicks are unchanged: Recently Added plays the newest landed track; Fresh
 * Releases plays when fully owned and opens the standard download-missing
 * modal when not (openFreshRelease). SoulSync Charts (MetaSync's network
 * charts, only once matched) open as your own playlist in Sync, where
 * nothing downloads until you press Sync & download (openSinChart).
 */

import type { ReactNode } from 'react';

import { useCallback, useState } from 'react';

import { fetchSinCharts, openSinChart, type SinChart } from '@/features/metasync/charts';
import { SinChartCard } from '@/features/metasync/sin-chart-card';
import { useTranslation } from '@/i18n';
import { thumb } from '@/platform/artwork-thumb';
import { getShellBridge } from '@/platform/shell/bridge';

import type { FreshRelease, RecentlyAddedAlbum } from '../-dash.content';

import { addRecentAlbumToPlaylist, playRecentAlbum, queueRecentAlbum } from '../-dash.card-actions';
import {
  fetchFreshReleases,
  fetchRecentlyAdded,
  fileBadge,
  openArtistFromRail,
  openFreshRelease,
  relativeAge,
} from '../-dash.content';
import { useLiveRefresh } from '../-dash.live-refresh';
import { RailCardActions } from './rail-card-actions';

interface RailCardProps {
  /** Small corner check — the library already has this (discover's badge). */
  owned?: boolean;
  cover: string;
  /** Second image to try when `cover` fails to load (the artist's art). */
  fallbackCover?: string;
  name: string;
  sub: string;
  /** Top-right pill (time-ago / release date). */
  caption?: string;
  /** Bottom file line ("FLAC · soulseek"). */
  badge?: string;
  titleAttr?: string;
  /** Makes the sub (artist) line its own hit-target — straight to the artist page. */
  onArtistClick?: () => void;
  onOpen: () => void;
  /** the hover buttons over the cover (RailCardActions). */
  actions?: ReactNode;
}

function RailCard({
  owned,
  cover,
  fallbackCover,
  name,
  sub,
  caption,
  badge,
  titleAttr,
  onOpen,
  onArtistClick,
  actions,
}: RailCardProps) {
  const { t } = useTranslation();
  // Fallback ladder, one rung per failure: cover -> the artist's art -> ♫.
  // History thumb URLs can be stale or media-server-authed and die in the
  // browser even when they exist, so the second image matters as much as the
  // server-side backfill.
  const candidates = [cover, fallbackCover].filter((c, i, all) => c && all.indexOf(c) === i);
  const [rung, setRung] = useState(0);
  const src = candidates[rung];
  return (
    <div
      className="ya-card dash-rail-card"
      title={titleAttr ?? `${name} — ${sub}`}
      onClick={onOpen}
    >
      <div className="ya-card-img">
        {src && (
          <img
            key={src}
            src={thumb(src, 'rail')}
            alt=""
            loading="lazy"
            decoding="async"
            onError={() => setRung(rung + 1)}
          />
        )}
        <div className="ya-card-placeholder" style={src ? { display: 'none' } : undefined}>
          ♫
        </div>
      </div>
      <div className="ya-card-gradient" />
      {owned && (
        <div className="ya-card-badges">
          <div
            className="discover-album-badge owned"
            title={t('dashboard.content.owned', { defaultValue: 'In your library' })}
          >
            ✓
          </div>
        </div>
      )}
      {caption && <div className="dash-rail-caption">{caption}</div>}
      {actions}
      <div className="ya-card-info">
        <div className="ya-card-name">{name}</div>
        {onArtistClick ? (
          <button
            type="button"
            className="ya-card-sub ya-card-sub--link"
            title={t('dashboard.rail.openArtistLabel', {
              defaultValue: 'Open {{artist}}',
              artist: sub,
            })}
            onClick={(event) => {
              // The card's own onOpen plays/opens the ALBUM — the artist
              // line must not trigger both.
              event.stopPropagation();
              onArtistClick();
            }}
          >
            {sub}
          </button>
        ) : (
          <div className="ya-card-sub">{sub}</div>
        )}
        {badge && <div className="dash-rail-badge">{badge}</div>}
      </div>
    </div>
  );
}

// Slower than Recently Played: a library gains albums far less often than
// it gains plays, and this rail costs two queries.
const CONTENT_REFRESH_MS = 120_000;

type BandTab = 'recent' | 'fresh' | 'charts';

export function ContentBand() {
  const { t } = useTranslation();
  const [albums, setAlbums] = useState<RecentlyAddedAlbum[]>([]);
  const [releases, setReleases] = useState<FreshRelease[]>([]);
  const [charts, setCharts] = useState<SinChart[]>([]);
  const [openingChart, setOpeningChart] = useState<string | null>(null);
  const [tab, setTab] = useState<BandTab>('recent');

  // Was a one-shot mount load, so a finished download did not show up here
  // until the page was reloaded. Both rails refresh on a timer now and catch
  // up whenever the tab comes back to the front.
  const load = useCallback(async () => {
    const [added, fresh, ready] = await Promise.all([
      fetchRecentlyAdded().catch(() => null),
      fetchFreshReleases().catch(() => null),
      fetchSinCharts().catch(() => null),
    ]);
    // null means that rail's fetch failed; keep what is on screen rather than
    // blanking a populated rail because of one bad poll.
    if (added) setAlbums(added);
    if (fresh) setReleases(fresh);
    if (ready) setCharts(ready);
  }, []);

  useLiveRefresh(load, { intervalMs: CONTENT_REFRESH_MS });

  const hasRecent = albums.length > 0;
  const hasFresh = releases.length > 0;
  const hasCharts = charts.length > 0;
  if (!hasRecent && !hasFresh && !hasCharts) return null;

  // A tab you can't switch to is clutter; a selected tab whose feed is empty
  // silently shows the first one with rows.
  const has: Record<BandTab, boolean> = { recent: hasRecent, fresh: hasFresh, charts: hasCharts };
  const active: BandTab = has[tab]
    ? tab
    : ((['recent', 'fresh', 'charts'] as BandTab[]).find((t) => has[t]) ?? 'recent');
  const fromDiscover = hasFresh && releases[0].fromDiscover;
  const now = Date.now();
  // The section header names the active feed with its count; the switcher
  // is a segmented control. Same tabs, same roles, composed instead of
  // floating beside a small subtitle.
  const feedTitle =
    active === 'recent'
      ? t('dashboard.content.tabRecent', { defaultValue: 'Recently Added' })
      : active === 'fresh'
        ? t('dashboard.content.tabFresh', { defaultValue: 'Fresh Releases' })
        : t('dashboard.content.tabCharts', { defaultValue: 'SoulSync Charts' });
  const feedCount =
    active === 'recent' ? albums.length : active === 'fresh' ? releases.length : charts.length;
  const feedCountLabel =
    active === 'recent'
      ? t('dashboard.content.countNew', {
          count: feedCount,
          defaultValue_one: '{{count}} new',
          defaultValue_other: '{{count}} new',
        })
      : active === 'fresh'
        ? t('dashboard.content.countReleases', {
            count: feedCount,
            defaultValue_one: '{{count}} release',
            defaultValue_other: '{{count}} releases',
          })
        : t('dashboard.content.countCharts', {
            count: feedCount,
            defaultValue_one: '{{count}} chart',
            defaultValue_other: '{{count}} charts',
          });

  return (
    <article className="dash-card dash-card--rail">
      <div className="dash-rail-head">
        <div className="dash-rail-titleblock">
          <h2 className="dash-rail-title">
            {feedTitle}
            <span className="dash-rail-count">{feedCountLabel}</span>
          </h2>
          <span className="dash-rail-subtitle">
            {active === 'recent'
              ? t('dashboard.content.subRecent', {
                  defaultValue: 'the latest albums to land in your library',
                })
              : active === 'charts'
                ? t('dashboard.content.subCharts', {
                    defaultValue:
                      'what the SoulSync network is collecting this week — open one to sync or download',
                  })
                : fromDiscover
                  ? t('dashboard.content.subFreshDiscover', {
                      defaultValue: 'new music picked for you — follow artists to tune this',
                    })
                  : t('dashboard.content.subFresh', {
                      defaultValue: 'new music from artists you watch',
                    })}
          </span>
        </div>
        <div
          className="dash-band-tabs"
          role="tablist"
          aria-label={t('dashboard.content.chooseFeed', { defaultValue: 'Choose feed' })}
        >
          <button
            type="button"
            role="tab"
            aria-selected={active === 'recent'}
            className={`dash-band-tab${active === 'recent' ? ' active' : ''}`}
            style={hasRecent ? undefined : { display: 'none' }}
            onClick={() => setTab('recent')}
          >
            {t('dashboard.content.tabRecent', { defaultValue: 'Recently Added' })}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={active === 'fresh'}
            className={`dash-band-tab${active === 'fresh' ? ' active' : ''}`}
            style={hasFresh ? undefined : { display: 'none' }}
            onClick={() => setTab('fresh')}
          >
            {t('dashboard.content.tabFresh', { defaultValue: 'Fresh Releases' })}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={active === 'charts'}
            className={`dash-band-tab${active === 'charts' ? ' active' : ''}`}
            style={hasCharts ? undefined : { display: 'none' }}
            onClick={() => setTab('charts')}
          >
            {t('dashboard.content.tabCharts', { defaultValue: 'SoulSync Charts' })}
          </button>
        </div>
      </div>

      {active === 'recent' ? (
        <div className="dash-rail">
          {albums.map((album) => (
            <RailCard
              key={`${album.artistName}::${album.albumName}`}
              cover={album.cover}
              fallbackCover={album.artistCover}
              name={album.albumName}
              sub={album.artistName}
              caption={relativeAge(album.addedAt, now)}
              badge={fileBadge(album.quality, album.source)}
              titleAttr={t('dashboard.rail.playTitle', {
                defaultValue: 'Play {{title}} — {{artist}}',
                title: album.albumName,
                artist: album.artistName,
              })}
              onArtistClick={() => void openArtistFromRail({ name: album.artistName })}
              actions={
                <RailCardActions
                  label={album.albumName}
                  onPlay={() => playRecentAlbum(album)}
                  onQueue={() => queueRecentAlbum(album)}
                  onAddToPlaylist={(anchor) => addRecentAlbumToPlaylist(album, anchor)}
                />
              }
              onOpen={() => {
                if (!album.playFilePath) return;
                // id -1 is truthy, so playLibraryTrack canonicalises against
                // the DB (resolve-track) and picks up metadata + artwork.
                getShellBridge()?.playLibraryTrack(
                  { id: -1, title: album.playTitle, file_path: album.playFilePath },
                  album.albumName,
                  album.artistName,
                );
              }}
            />
          ))}
        </div>
      ) : active === 'charts' ? (
        <div className="dash-rail">
          {charts.map((chart) => (
            <SinChartCard
              key={chart.key}
              chart={chart}
              className="dash-rail-card"
              busy={openingChart === chart.key}
              onOpen={(c) => {
                setOpeningChart(c.key);
                void openSinChart(c).finally(() => setOpeningChart(null));
              }}
            />
          ))}
        </div>
      ) : (
        <div className="dash-rail">
          {releases.map((release, i) => (
            <RailCard
              key={`${release.artistName}::${release.albumName}::${i}`}
              owned={release.owned}
              cover={release.cover}
              name={release.albumName}
              sub={release.artistName}
              caption={release.releaseDate}
              badge={
                release.trackCount
                  ? t('dashboard.content.trackCount', {
                      count: release.trackCount,
                      defaultValue_one: '{{count}} track',
                      defaultValue_other: '{{count}} tracks',
                    })
                  : undefined
              }
              onArtistClick={() =>
                void openArtistFromRail({
                  name: release.artistName,
                  spotifyArtistId: release.spotifyArtistId || null,
                })
              }
              onOpen={() => void openFreshRelease(release)}
            />
          ))}
        </div>
      )}
    </article>
  );
}

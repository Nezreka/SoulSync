/**
 * The four cards that are a bit of state plus a button opening a modal that
 * stays vanilla.
 *
 * None of these modals moves with the page: two are backed by markup outside
 * the tools region (#tool-help-modal, #mcache-browse-modal), and two are
 * self-contained files also reached from elsewhere (manual library match from
 * the sync-history rows, discovery pool from the sync page). Reimplementing any of them
 * would fork behaviour that other pages depend on — see globals.d.ts.
 *
 * Copy is transcribed verbatim from index.html so nothing reads differently.
 */

import { useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';

import { fetchBlacklist, fetchDiscoveryPoolStats, fetchMetadataCacheStats } from '../-tools.api';
import { metadataCacheCardCount } from '../-tools.core';
import { ToolCard } from './tool-card';

const EM_DASH = '—';

/**
 * Discovery Pool. The counters start as em dashes and STAY em dashes if the
 * fetch fails — `fetchDiscoveryPoolStats` returns null rather than zero for
 * exactly this reason, because "0 matched" over a failed load reads as a real
 * (and alarming) answer.
 *
 * The Failed counter carries its own red pill styling inline in the vanilla
 * markup rather than a class, so it is reproduced inline here.
 */
export function DiscoveryPoolCard() {
  const { t } = useTranslation();
  const [matched, setMatched] = useState<string>(EM_DASH);
  const [failed, setFailed] = useState<string>(EM_DASH);

  useEffect(() => {
    let cancelled = false;
    void fetchDiscoveryPoolStats().then((stats) => {
      if (cancelled || !stats) return;
      setMatched(String(stats.matched ?? 0));
      setFailed(String(stats.failed ?? 0));
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <ToolCard
      variant="launcher"
      id="discovery-pool-card"
      icon="review"
      title={t('tools.launcher.matchReviewTitle', { defaultValue: 'Match Review' })}
      info={t('tools.launcher.matchReviewInfo', {
        defaultValue:
          'View and fix matched/failed identification results across all mirrored playlists',
      })}
      statsId="discovery-pool-stats"
      stats={[
        {
          label: t('tools.launcher.statMatched', { defaultValue: 'Matched:' }),
          valueId: 'discovery-pool-matched-count',
          value: matched,
        },
        {
          label: t('tools.launcher.statFailed', { defaultValue: 'Failed:' }),
          valueId: 'discovery-pool-failed-count',
          value: failed,
          // red only when there is something failed to look at; it used to be
          // a red pill around a dash
          valueStyle: Number(failed) > 0 ? { color: 'var(--danger-light)' } : undefined,
        },
      ]}
      controls={
        <button type="button" onClick={() => window.openDiscoveryPoolModal?.()}>
          {t('tools.launcher.openMatchReview', { defaultValue: 'Open Match Review' })}
        </button>
      }
    />
  );
}

/**
 * Manual Library Match. Both stat values are static labels in the vanilla, not
 * live counts — they describe what the tool does rather than reporting numbers.
 */
export function ManualLibraryMatchCard() {
  const { t } = useTranslation();
  return (
    <ToolCard
      variant="launcher"
      id="manual-library-match-card"
      icon="link"
      title={t('tools.launcher.manualMatchTitle', { defaultValue: 'Manual Library Match' })}
      info={t('tools.launcher.manualMatchInfo', {
        defaultValue: 'Map wishlist and playlist source tracks to library tracks you already own',
      })}
      statsClassName="tool-card-stats manual-library-match-stats"
      stats={[
        {
          label: t('tools.launcher.statSource', { defaultValue: 'Source:' }),
          value: t('tools.launcher.manualMatchSourceValue', { defaultValue: 'Wishlist / Sync' }),
        },
        {
          label: t('tools.launcher.statResult', { defaultValue: 'Result:' }),
          value: t('tools.launcher.manualMatchResultValue', { defaultValue: 'Found' }),
        },
      ]}
      controls={
        <button type="button" onClick={() => window.openManualLibraryMatchTool?.()}>
          {t('tools.launcher.openLibraryMatch', { defaultValue: 'Open Library Match' })}
        </button>
      }
    />
  );
}

/**
 * Metadata Cache. The four counters sum only the FIRST-PARTY sources — discogs
 * and musicbrainz are deliberately excluded from this card even though the cache
 * holds them (see `metadataCacheCardCount`); the Cache Health modal is where
 * those show up.
 */
export function MetadataCacheCard() {
  const { t } = useTranslation();
  const [counts, setCounts] = useState({ artists: 0, albums: 0, tracks: 0, hits: 0 });

  useEffect(() => {
    let cancelled = false;
    void fetchMetadataCacheStats().then((stats) => {
      if (cancelled || !stats) return;
      setCounts({
        artists: metadataCacheCardCount(stats.artists),
        albums: metadataCacheCardCount(stats.albums),
        tracks: metadataCacheCardCount(stats.tracks),
        hits: stats.total_hits || 0,
      });
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <ToolCard
      variant="launcher"
      id="metadata-cache-card"
      icon="cache"
      title={t('tools.launcher.metadataCacheTitle', { defaultValue: 'Metadata Cache' })}
      helpTool="metadata-cache"
      info={t('tools.launcher.metadataCacheInfo', {
        defaultValue: 'Cached API responses from Spotify & iTunes',
      })}
      stats={[
        {
          label: t('tools.launcher.statArtists', { defaultValue: 'Artists:' }),
          valueId: 'mcache-stat-artists',
          value: counts.artists,
        },
        {
          label: t('tools.launcher.statAlbums', { defaultValue: 'Albums:' }),
          valueId: 'mcache-stat-albums',
          value: counts.albums,
        },
        {
          label: t('tools.launcher.statTracks', { defaultValue: 'Tracks:' }),
          valueId: 'mcache-stat-tracks',
          value: counts.tracks,
        },
        {
          label: t('tools.launcher.statHits', { defaultValue: 'Hits:' }),
          valueId: 'mcache-stat-hits',
          value: counts.hits,
        },
      ]}
      controls={
        <>
          <button
            type="button"
            id="mcache-browse-button"
            onClick={() => window.openMetadataCacheModal?.()}
          >
            {t('tools.launcher.browseCache', { defaultValue: 'Browse Cache' })}
          </button>
          <button
            type="button"
            className="tool-card-btn-secondary"
            onClick={() => window.openCacheHealthModal?.()}
          >
            {t('tools.launcher.cacheHealth', { defaultValue: 'Cache Health' })}
          </button>
        </>
      }
    />
  );
}

/**
 * Download Blacklist. The count uses `entries.length` and ignores the `success`
 * flag, matching `loadBlacklistCount` — the MODAL is the caller that treats
 * `!success` as empty, and that modal stays vanilla.
 */
export function BlacklistCard() {
  const { t } = useTranslation();
  const [count, setCount] = useState(0);

  useEffect(() => {
    let cancelled = false;
    void fetchBlacklist().then(({ entries }) => {
      if (!cancelled) setCount(entries.length);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <ToolCard
      variant="launcher"
      id="blacklist-card"
      icon="block"
      title={t('tools.launcher.blacklistTitle', { defaultValue: 'Download Blacklist' })}
      info={t('tools.launcher.blacklistInfo', {
        defaultValue: "Blocked sources that won't be used for future downloads",
      })}
      stats={[
        {
          label: t('tools.launcher.statBlocked', { defaultValue: 'Blocked:' }),
          valueId: 'blacklist-count',
          value: count,
        },
      ]}
      controls={
        <button type="button" onClick={() => window.openBlacklistModal?.()}>
          {t('tools.launcher.viewBlacklist', { defaultValue: 'View Blacklist' })}
        </button>
      }
    />
  );
}

import { t as i18nT } from '@/i18n';
import { browserSafeImageUrl } from '@/platform/artwork-thumb';

import type { DiscographyRelease } from './-artist-detail.types';

/**
 * Release-card derivations, ported from `createReleaseCard` (library.js:1683).
 *
 * Kept as pure functions so each branch is testable without a DOM — the vanilla
 * built this by hand with createElement and innerHTML.
 */

export type CompletionClass = 'checking' | 'completed' | 'nearly_complete' | 'partial' | 'missing';

export interface CompletionOverlay {
  className: CompletionClass;
  label: string;
  /** Optional tooltip, e.g. why a missing release is excluded by filters. */
  title?: string;
}

/**
 * #1550: human phrases for the watchlist exclusion reasons the backend
 * attaches to "missing" releases the scan deliberately skips. The scan
 * honors the user's own content-type and release-type filters; the artist
 * page used to show those as a bare "Missing", which reads as a broken
 * scanner — naming the exclusion explains why the scan will never pick
 * the release up.
 */
const WATCHLIST_EXCLUSION_PHRASES: Record<string, string> = {
  albums: 'albums',
  eps: 'EPs',
  singles: 'singles',
  compilation: 'compilations',
  live: 'live recordings',
  remix: 'remixes',
  acoustic: 'acoustic versions',
  instrumental: 'instrumentals',
  custom: 'a custom filter term',
};

/** The human name of a skip reason, or undefined for a reason the backend did
 *  not attach (own-property guard: a crafted reason like 'constructor' must
 *  not resolve through the prototype chain into a garbage label). */
function exclusionPhrase(reason: string): string | undefined {
  if (!Object.hasOwn(WATCHLIST_EXCLUSION_PHRASES, reason)) return undefined;
  switch (reason) {
    case 'albums':
      return i18nT('artist.card.excluded.albums', { defaultValue: 'albums' });
    case 'eps':
      return i18nT('artist.card.excluded.eps', { defaultValue: 'EPs' });
    case 'singles':
      return i18nT('artist.card.excluded.singles', { defaultValue: 'singles' });
    case 'compilation':
      return i18nT('artist.card.excluded.compilation', { defaultValue: 'compilations' });
    case 'live':
      return i18nT('artist.card.excluded.live', { defaultValue: 'live recordings' });
    case 'remix':
      return i18nT('artist.card.excluded.remix', { defaultValue: 'remixes' });
    case 'acoustic':
      return i18nT('artist.card.excluded.acoustic', { defaultValue: 'acoustic versions' });
    case 'instrumental':
      return i18nT('artist.card.excluded.instrumental', { defaultValue: 'instrumentals' });
    case 'custom':
      return i18nT('artist.card.excluded.custom', { defaultValue: 'a custom filter term' });
    default:
      return undefined;
  }
}

/** `release-card album-card` plus a state suffix. Both classes matter:
 *  `.release-card` keeps the existing filter/state CSS and JS queries working,
 *  `.album-card` carries the big-photo visual treatment. */
export function releaseCardClassName(release: DiscographyRelease): string {
  if (release.owned === null) return 'release-card album-card checking';
  if (release.owned === false) return 'release-card album-card missing';
  return 'release-card album-card';
}

/**
 * The top-right completion badge.
 *
 * Returns null for a SOURCE artist — the vanilla omitted the overlay entirely
 * there (`document.body.dataset.artistSource === 'source'`), because there is
 * no library to be complete against; the card is just artwork + title.
 *
 * `track_completion` arrives in two shapes, and both are handled:
 *   - an OBJECT {owned_tracks,total_tracks,missing_tracks} -> "3/12" style
 *   - a NUMBER percentage -> "75%" style
 * The 75% threshold splits 'nearly_complete' from 'partial' in both.
 */
export function completionOverlay(
  release: DiscographyRelease,
  isSourceArtist: boolean,
): CompletionOverlay | null {
  if (isSourceArtist) return null;

  const completion = release.track_completion;

  if (release.owned === null || completion === 'checking') {
    return {
      className: 'checking',
      label: i18nT('artist.card.checking', { defaultValue: 'Checking...' }),
    };
  }

  if (!release.owned) {
    // #1550: the watchlist scan deliberately skips releases the user's own
    // filters exclude. Name the exclusion instead of a bare "Missing".
    const reason = typeof release.watchlist_excluded === 'string' ? release.watchlist_excluded : '';
    const phrase = exclusionPhrase(reason);
    if (phrase) {
      return {
        className: 'missing',
        label: i18nT('artist.card.missingExcluded', {
          defaultValue: 'Missing · excluded: {{what}}',
          what: phrase,
        }),
        title: i18nT('artist.card.excludedTitle', {
          defaultValue:
            'Your watchlist filters exclude {{what}}, so the watchlist scan skips this release. You can still download it manually.',
          what: phrase,
        }),
      };
    }
    return {
      className: 'missing',
      label: i18nT('artist.card.missing', { defaultValue: 'Missing' }),
    };
  }

  if (completion && typeof completion === 'object') {
    const tc = completion as {
      owned_tracks?: number;
      total_tracks?: number;
      missing_tracks?: number;
    };
    const ownedTracks = tc.owned_tracks || 0;
    const totalTracks = tc.total_tracks || 0;
    const missingTracks = tc.missing_tracks || 0;
    if (missingTracks === 0)
      return {
        className: 'completed',
        label: i18nT('artist.card.owned', { defaultValue: '✓ Owned' }),
      };
    const pct = totalTracks > 0 ? Math.round((ownedTracks / totalTracks) * 100) : 0;
    return {
      className: pct >= 75 ? 'nearly_complete' : 'partial',
      label: `${ownedTracks}/${totalTracks}`,
    };
  }

  // Percentage form. `|| 100` is deliberate: a missing/zero completion on an
  // owned release is treated as fully owned, matching the vanilla.
  const pct = (completion as number) || 100;
  if (pct === 100)
    return {
      className: 'completed',
      label: i18nT('artist.card.owned', { defaultValue: '✓ Owned' }),
    };
  return { className: pct >= 75 ? 'nearly_complete' : 'partial', label: `${pct}%` };
}

/**
 * Display year.
 *
 * Prefers a leading 4-digit year in `release_date`, else parses the date, else
 * falls back to `release.year`. Both parsed paths are sanity-bounded to
 * 1900 < year <= currentYear + 1 — a nonsense date renders no year rather than
 * a wrong one. The +1 allows announced-but-unreleased records.
 */
export function releaseYearText(release: DiscographyRelease, now: Date = new Date()): string {
  const limit = now.getFullYear() + 1;
  const inRange = (y: number) => Boolean(y) && !Number.isNaN(y) && y > 1900 && y <= limit;

  const raw = release.release_date;
  if (typeof raw === 'string' && raw) {
    const match = /^(\d{4})/.exec(raw);
    if (match) {
      const year = parseInt(match[1], 10);
      if (inRange(year)) return String(year);
    } else {
      const year = new Date(raw).getFullYear();
      if (inRange(year)) return String(year);
    }
  }

  return release.year ? String(release.year) : '';
}

/** Lazy background: the vanilla set data-bg-src and let an IntersectionObserver
 *  swap it in. Empty/whitespace urls are skipped so no observer work is queued. */
export function releaseBackgroundSrc(release: DiscographyRelease): string | null {
  const url = release.image_url;
  return typeof url === 'string' && url.trim() !== '' ? browserSafeImageUrl(url) : null;
}

/** Only `true` shows the badge — not any truthy value. */
export function isExplicit(release: DiscographyRelease): boolean {
  return release.explicit === true;
}

export function musicbrainzReleaseUrl(release: DiscographyRelease): string | null {
  const id = release.musicbrainz_release_id;
  if (typeof id !== 'string' && typeof id !== 'number') return null;
  return id ? `https://musicbrainz.org/release/${id}` : null;
}

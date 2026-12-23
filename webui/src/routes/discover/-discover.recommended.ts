/**
 * The two recommendation carousels and their shared card.
 *
 * Transcribed from `_renderRecommendedMini` (965),
 * `_enrichRecommendedCarouselCards` (1009), `loadRecommendedArtistsSection`
 * (1037), `loadListeningRecommendations` (1080), `filterRecommendedArtists`
 * (1124), `toggleRecommendedWatchlist` (1133) and
 * `checkRecommendedWatchlistStatuses` (1173) — read end to end.
 *
 * ── Two sections, one card ──────────────────────────────────────────────────
 *
 * "Recommended Artists" and "Based On Your Listening" (#913) render the SAME
 * card through different reason functions, injected as `reasonFn`/`titleFn`.
 * They are the dial's two targets, which is why they sit directly under it in
 * the layout — the user should see both react.
 */

import { t as i18nT } from '@/i18n';

import type { FeedbackEntity } from './-discover.api';

import {
  type Explanation,
  explanationLine,
  explanationParts,
  explanationTitle,
} from './-discover.explanation';
import { whyIcon } from './-discover.helpers';

/** `items.slice(0, 18)` in both sections (1052, 1092). */
export const RECOMMENDED_CARD_LIMIT = 18;

/** `artist.why.slice(0, 2)` (978) — at most two explainability chips. */
export const WHY_CHIP_LIMIT = 2;

export interface RecommendedArtist {
  artist_id?: string;
  artist_name?: string;
  image_url?: string;
  source?: string;
  why?: { type?: string; label?: string }[];
  /** Why it is recommended, written by the server (`-discover.explanation.ts`). */
  explanation?: Explanation;
  spotify_artist_id?: string;
  deezer_artist_id?: string;
  itunes_artist_id?: string;
  [key: string]: unknown;
}

export interface RecommendedSectionDef {
  id: string;
  sectionEl: string;
  contentEl: string;
  fetchUrl: string;
  loadingMessage: string;
  emptyMessage: string;
  errorMessage: string;
  /** Both sections vanish entirely when they have nothing (1046, 1089). */
  hideWhenEmpty: true;
}

/**
 * The two section configs, verbatim (1039-1071, 1082-1114).
 *
 * Both hide when empty rather than showing an empty state — a user who has not
 * run a scan should not see a titled box explaining that they have nothing.
 */
export const RECOMMENDED_SECTIONS: Record<
  'recommended' | 'listening' | 'further',
  RecommendedSectionDef
> = {
  recommended: {
    id: 'recommended-artists',
    sectionEl: '#recommended-artists-section',
    contentEl: '#recommended-artists-carousel',
    fetchUrl: '/api/discover/similar-artists',
    get loadingMessage() {
      return i18nT('discover.recommended.loadingRecommendations', {
        defaultValue: 'Finding recommendations...',
      });
    },
    get emptyMessage() {
      return i18nT('discover.recommended.emptyRecommendations', {
        defaultValue: 'No recommendations yet — let the Similar Artists worker run',
      });
    },
    get errorMessage() {
      return i18nT('discover.recommended.errorRecommendations', {
        defaultValue: 'Failed to load recommendations',
      });
    },
    hideWhenEmpty: true,
  },
  listening: {
    id: 'listening-recs',
    sectionEl: '#listening-recs-section',
    contentEl: '#listening-recs-carousel',
    fetchUrl: '/api/discover/listening-recommendations',
    get loadingMessage() {
      return i18nT('discover.recommended.loadingListening', {
        defaultValue: 'Reading your listening...',
      });
    },
    get emptyMessage() {
      return i18nT('discover.recommended.emptyListening', {
        defaultValue:
          'Play more music and run a watchlist scan to see picks based on your listening',
      });
    },
    get errorMessage() {
      return i18nT('discover.recommended.errorListening', {
        defaultValue: 'Failed to load listening recommendations',
      });
    },
    hideWhenEmpty: true,
  },
  further: {
    id: 'further-out',
    sectionEl: '#further-out',
    contentEl: '#further-out-carousel',
    fetchUrl: '/api/discover/further-out',
    get loadingMessage() {
      return i18nT('discover.recommended.loadingFurtherOut', {
        defaultValue: 'Looking a step further out...',
      });
    },
    get emptyMessage() {
      return i18nT('discover.recommended.emptyFurtherOut', {
        defaultValue: 'Nothing further out yet: it builds from your recommendations',
      });
    },
    get errorMessage() {
      return i18nT('discover.recommended.errorFurtherOut', {
        defaultValue: 'Failed to load further out',
      });
    },
    hideWhenEmpty: true,
  },
};

/** The reason pair each section injects (966-967, 1094-1095). */
/** `data.source || 'spotify'` (1048, 1091) — the fallback source. */
export const DEFAULT_REC_SOURCE = 'spotify';

export function recSource(data: { source?: string } | null | undefined): string {
  return data?.source || DEFAULT_REC_SOURCE;
}

export interface WhyChip {
  type: string;
  label: string;
  icon: string;
}

export interface RecommendedCard {
  artistId: string;
  /** Which service watchId belongs to — '' when artistId is the active source's. */
  watchSource: string;
  /** The id the watchlist button SENDS: active-source id, else any other. */
  watchId: string;
  artistName: string;
  /** LOWERCASED — the search filter matches against this, not the display name. */
  filterName: string;
  source: string;
  image: string | null;
  chips: WhyChip[];
  reason: string;
  reasonTitle: string;
  showChips: boolean;
  /**
   * the reason line shows whenever it NAMES your artists ("because you have
   * Tool & Deftones"), chips or not. a count like "27 of your artists" is not
   * the same reason said more clearly, it's the same reason with the names
   * taken out. with no names to give, the chips stand in for it as before.
   */
  showReason: boolean;
  /** What the ⋯ menu answers about, and the explanation it was shown with. */
  feedbackEntity: FeedbackEntity;
  explanation?: Explanation;
}

/** Every provider id the card carries, for the feedback and block records. */
export function recommendedIds(artist: RecommendedArtist): Record<string, string> {
  const ids: Record<string, string> = {};
  for (const [source, key] of [
    ['spotify', 'spotify_artist_id'],
    ['deezer', 'deezer_artist_id'],
    ['itunes', 'itunes_artist_id'],
  ] as const) {
    const value = artist[key];
    if (typeof value === 'string' && value) ids[source] = value;
  }
  return ids;
}

/**
 * The shared card (965-1003).
 *
 * `artist.source` wins over the section's source, so a mixed-source response
 * still links each card to the right provider.
 */
export function recommendedCard(artist: RecommendedArtist, sectionSource: string): RecommendedCard {
  const chips = (artist.why ?? []).slice(0, WHY_CHIP_LIMIT).map((w) => ({
    type: w.type ?? '',
    label: w.label ?? '',
    icon: whyIcon(w.type ?? ''),
  }));
  // The active source's id first, then ANY id the payload carries — a
  // listening-rec artist often lacks the ACTIVE source's id, and an empty
  // artist_id 400s at /api/watchlist/add (Boulder's report). The source
  // travels with the fallback id because numeric Deezer/iTunes ids are
  // ambiguous server-side without it (P1-05).
  const watch = artist.artist_id
    ? { id: String(artist.artist_id), source: '' }
    : artist.spotify_artist_id
      ? { id: String(artist.spotify_artist_id), source: 'spotify' }
      : artist.deezer_artist_id
        ? { id: String(artist.deezer_artist_id), source: 'deezer' }
        : artist.itunes_artist_id
          ? { id: String(artist.itunes_artist_id), source: 'itunes' }
          : { id: '', source: '' };
  return {
    artistId: artist.artist_id ?? '',
    watchId: watch.id,
    watchSource: watch.source,
    artistName: artist.artist_name ?? '',
    filterName: (artist.artist_name ?? '').toLowerCase(),
    source: artist.source || sectionSource || '',
    image: artist.image_url ?? null,
    chips,
    reason: explanationLine(artist.explanation),
    reasonTitle: explanationTitle(artist.explanation),
    feedbackEntity: {
      type: 'artist',
      name: artist.artist_name ?? '',
      ids: recommendedIds(artist),
    },
    explanation: artist.explanation,
    showChips: chips.length > 0,
    showReason: explanationParts(artist.explanation) !== null || chips.length === 0,
  };
}

/** `items.slice(0, RECOMMENDED_CARD_LIMIT)`. */
export function recommendedVisible(items: RecommendedArtist[]): RecommendedArtist[] {
  return items.slice(0, RECOMMENDED_CARD_LIMIT);
}

// ── Progressive image enrichment ────────────────────────────────────────────

export const ENRICH_ENDPOINT = '/api/discover/similar-artists/enrich';

/**
 * Which id field carries the artist for a given source (1010-1012).
 *
 * NOTE the fallthrough: anything that is not spotify or deezer is treated as
 * itunes. That is the vanilla's behaviour — there is no separate branch for an
 * unknown source, so it asks the itunes field and simply finds nothing.
 */
export function enrichIdKey(source: string): keyof RecommendedArtist {
  if (source === 'spotify') return 'spotify_artist_id';
  if (source === 'deezer') return 'deezer_artist_id';
  return 'itunes_artist_id';
}

/**
 * Which artists need an image fetched (1013).
 *
 * Only the ones with NO `image_url` — the list endpoint returns cached images
 * only, and re-requesting the ones it already answered would be the bulk of the
 * batch.
 */
export function enrichIds(items: RecommendedArtist[], source: string): string[] {
  const key = enrichIdKey(source);
  return items
    .filter((a) => !a.image_url)
    .map((a) => a[key])
    .filter(Boolean) as string[];
}

/** No ids → no request at all (1014). */
export function shouldEnrich(ids: string[]): boolean {
  return ids.length > 0;
}

/**
 * Which enriched entries actually update a card (1025-1026).
 *
 * An entry without an `image_url` is SKIPPED rather than blanking the card —
 * the fallback glyph already rendered and is better than an empty box.
 */
export function enrichUpdates(
  data: { success?: boolean; artists?: Record<string, { image_url?: string }> } | null | undefined,
): { artistId: string; imageUrl: string }[] {
  if (!data?.success || !data.artists) return [];
  return Object.entries(data.artists)
    .filter(([, info]) => Boolean(info?.image_url))
    .map(([artistId, info]) => ({ artistId, imageUrl: info.image_url as string }));
}

// ── Search filter ───────────────────────────────────────────────────────────

/**
 * The modal's live filter (1124-1131).
 *
 * Case-insensitive SUBSTRING, not prefix — and it matches against the
 * lowercased `data-artist-name`, which is why the card carries a separate
 * filter name. An empty query matches everything, so clearing the box restores
 * the full list without a re-fetch.
 */
export function recommendedMatches(filterName: string, query: string): boolean {
  return filterName.includes(query.toLowerCase());
}

// ── Watchlist toggle ────────────────────────────────────────────────────────

export const REC_WATCH_ADD_LABEL = 'Add to Watchlist';
export const REC_WATCH_ON_LABEL = 'Watching';

/**
 * Add sends id + name but NO source (1157).
 *
 * The Your Artists toggle DOES send a source. Different callers, different
 * bodies — transcribed rather than unified, because the endpoint treats a
 * missing source as "resolve it yourself" and adding one here would change
 * which provider the watchlist row points at.
 */
export function recWatchlistRequest(
  wasWatching: boolean,
  artistId: string,
  artistName: string,
): { url: string; body: Record<string, unknown> } {
  return wasWatching
    ? { url: '/api/watchlist/remove', body: { artist_id: artistId } }
    : { url: '/api/watchlist/add', body: { artist_id: artistId, artist_name: artistName } };
}

/** Both id AND name are required; otherwise the click is ignored (1136). */
export function recWatchlistClickable(artistId: string, artistName: string): boolean {
  return Boolean(artistId && artistName);
}

/**
 * The UI only flips on `data.success` (1149, 1160).
 *
 * A failed request leaves the button as it was — no optimistic flip to undo,
 * and no silent lie about what the watchlist contains.
 */
export function recWatchlistNextState(
  wasWatching: boolean,
  data: { success?: boolean } | null | undefined,
): { watching: boolean; label: string } | null {
  if (!data?.success) return null;
  const watching = !wasWatching;
  return {
    watching,
    label: watching
      ? i18nT('discover.recommended.watchOn', { defaultValue: 'Watching' })
      : i18nT('discover.recommended.watchAdd', { defaultValue: 'Add to Watchlist' }),
  };
}

/**
 * The batch status check only ever marks buttons AS watching (1186).
 *
 * It never un-marks. A card rendered fresh starts as "Add to Watchlist", so
 * there is nothing to clear — and clearing on a partial response would drop the
 * state of an artist the batch did not cover.
 */
export function watchingIdsFrom(
  data: { success?: boolean; results?: Record<string, unknown> } | null | undefined,
): string[] {
  if (!data?.success || !data.results) return [];
  return Object.entries(data.results)
    .filter(([, isWatching]) => Boolean(isWatching))
    .map(([artistId]) => artistId);
}

export function watchlistCheckIds(artists: RecommendedArtist[]): string[] {
  return artists.map((a) => a.artist_id).filter(Boolean) as string[];
}

// ── The "View All" modal (811) ─────────────────────────────────────────────

/**
 * `renderRecommendedArtistsModal` (811), found missing by the coverage audit.
 *
 * The grid inside reuses the same `.recommended-artist-card` shape as the
 * carousel — same data hooks, same watchlist button — so `recommendedCard`
 * covers a row. What is modal-specific is the header count, the search box and
 * the Add All action.
 */
export const REC_MODAL_TITLE = 'Recommended Artists';
export const REC_MODAL_SEARCH_PLACEHOLDER = 'Search recommended artists...';
export const REC_MODAL_ADD_ALL = 'Add All to Watchlist';

/** `${n} artist${n !== 1 ? 's' : ''}` (818) — plural at zero, like the batch footer. */
export function recModalCountLabel(count: number): string {
  return i18nT('discover.recommended.modalCount', {
    count,
    defaultValue: '{{count}} artists',
    defaultValue_one: '{{count}} artist',
  });
}

/** At most three genre tags per card (840). */
export const REC_MODAL_MAX_GENRES = 3;

export function recModalGenres(artist: RecommendedArtist): string[] {
  const genres = (artist as { genres?: unknown }).genres;
  return Array.isArray(genres) ? (genres as string[]).slice(0, REC_MODAL_MAX_GENRES) : [];
}

/**
 * The modal's source fallback is THREE deep (844), one more than the carousel's.
 *
 * `artist.source || source || _recommendedArtistsSource` — the module-level
 * cache is the last resort, because the modal can be opened from the primed
 * cache without a fresh response to read a source off.
 */
export function recModalSource(
  artist: RecommendedArtist,
  modalSource: string | null,
  cachedSource: string | null,
): string {
  return artist.source || modalSource || cachedSource || '';
}

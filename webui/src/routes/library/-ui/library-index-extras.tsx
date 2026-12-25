import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query';
import { getRouteApi, useNavigate } from '@tanstack/react-router';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT, useTranslation } from '@/i18n';
import { useProfile } from '@/platform/shell/route-controllers';

import type { LibrarySearch as SongsSearch } from '../-library-v2.songs';
import type {
  LibraryV2AlbumListItem,
  LibraryV2ArtistSummary,
  LibraryV2CompletionFilter,
} from '../-library-v2.types';

import { LIBRARY_V2_QUERY_KEY, libraryV2AlbumQueryOptions } from '../-library-v2.api';
import { albumQueueRows, queueableRows } from '../-library-v2.play';
import { getServiceUrl } from '../-library-v2.service-links';
import { filterJiosaavnEntries } from '../../artist-detail/-artist-detail.enrichment';
import { loadTopTracks, trackArtistLabel } from '../../artist-detail/-artist-detail.top-tracks';
import extras from './library-index-extras.module.css';
import { songsStripQueryOptions } from './library-songs';
import styles from './library-v2-page.module.css';
import { LineIcon } from './line-icon';

/**
 * The old library page's index tools, put back on the Library v2 page: the
 * alphabet bar, the filters (has/no provider, "could be better"), the search
 * box's Escape and clear, Radio and Export in the header, the play buttons,
 * provider badges and upgradable count on the cards, the song matches above
 * a search, and "Search online" when a search finds nothing.
 */

// the route module imports the page, which imports this file
const Route = getRouteApi('/library');

export const ALPHABET = ['all', ...'abcdefghijklmnopqrstuvwxyz'.split(''), '#'] as const;

/** The artist list's provider filter, the old page's order. */
const ARTIST_SOURCES = [
  'spotify',
  'musicbrainz',
  'deezer',
  'discogs',
  'audiodb',
  'itunes',
  'lastfm',
  'genius',
  'tidal',
  'qobuz',
] as const;

/** Albums: Genius is artist-only, JioSaavn and Bandcamp album-only. */
const ALBUM_SOURCES = [
  'spotify',
  'musicbrainz',
  'deezer',
  'discogs',
  'audiodb',
  'itunes',
  'lastfm',
  'tidal',
  'qobuz',
  'jiosaavn',
  'bandcamp',
] as const;

const SOURCE_LABELS: Record<string, string> = {
  spotify: 'Spotify',
  musicbrainz: 'MusicBrainz',
  deezer: 'Deezer',
  discogs: 'Discogs',
  audiodb: 'AudioDB',
  itunes: 'iTunes',
  lastfm: 'Last.fm',
  genius: 'Genius',
  tidal: 'Tidal',
  qobuz: 'Qobuz',
  jiosaavn: 'JioSaavn',
  bandcamp: 'Bandcamp',
};

/** The provider logos the old cards used (core.js's constants). */
const BRAND_LOGOS: Record<string, string> = {
  musicbrainz: '/static/img/brands/musicbrainz.png',
  deezer: '/static/img/brands/deezer.png',
  spotify: '/static/img/brands/spotify.png',
  itunes: '/static/img/brands/itunes.png',
  lastfm: '/static/img/brands/lastfm.png',
  genius: '/static/img/brands/genius.png',
  tidal: '/static/img/brands/tidal.svg',
  qobuz: '/static/img/brands/qobuz.svg',
  discogs: '/static/img/brands/discogs.svg',
  jiosaavn: '/static/img/brands/jiosaavn.webp',
  bandcamp: '/static/img/brands/bandcamp.svg',
};

const BADGE_ABBR: Record<string, string> = {
  spotify: 'SP',
  musicbrainz: 'MB',
  deezer: 'Dz',
  audiodb: 'ADB',
  itunes: 'IT',
  lastfm: 'LFM',
  genius: 'GEN',
  tidal: 'TD',
  qobuz: 'Qz',
  discogs: 'DC',
  jiosaavn: 'JS',
  bandcamp: 'BC',
};

// --- search box --------------------------------------------------------------

/** The library's filter box: Escape clears it, and so does the ×. */
export function LibrarySearchInput({
  id,
  label,
  placeholder,
  value,
  onChange,
}: {
  id?: string;
  label: string;
  placeholder: string;
  value: string;
  onChange: (next: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <span className={extras.searchWrap}>
      <input
        aria-label={label}
        id={id}
        className={styles.searchInput}
        type="text"
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && value) {
            e.preventDefault();
            onChange('');
          }
        }}
      />
      {value ? (
        <button
          type="button"
          className={extras.searchClear}
          aria-label={t('library.index.clearSearch', { defaultValue: 'Clear search' })}
          title={t('library.index.clear', { defaultValue: 'Clear' })}
          onClick={() => onChange('')}
        >
          ×
        </button>
      ) : null}
    </span>
  );
}

// --- alphabet bar, source filter, could be better ----------------------------

/** All, A-Z and #: the first letter of the name (or title). */
export function LibraryAlphabetBar() {
  const { t } = useTranslation();
  const search = Route.useSearch();
  const navigate = Route.useNavigate();
  return (
    <div
      className={extras.alphabet}
      id="alphabet-selector"
      role="group"
      aria-label={t('library.index.firstLetterAria', { defaultValue: 'First letter' })}
    >
      {ALPHABET.map((letter) => (
        <button
          key={letter}
          type="button"
          className={search.letter === letter ? extras.letterActive : undefined}
          aria-pressed={search.letter === letter}
          data-letter={letter}
          onClick={() =>
            void navigate({ search: (prev) => ({ ...prev, letter, page: 1 }), replace: true })
          }
        >
          {letter === 'all'
            ? t('library.index.all', { defaultValue: 'All' })
            : letter === '#'
              ? '#'
              : letter.toUpperCase()}
        </button>
      ))}
    </div>
  );
}

/** Has / No provider id. A key the list has no column for is left out. */
type LibraryFilterSearch = {
  monitored: 'all' | 'monitored' | 'unmonitored';
  source: string;
  quality: '' | 'upgradable';
  review: '' | 'reviewed' | 'unreviewed';
  holiday: '' | 'only' | 'hide';
  completion: LibraryV2CompletionFilter;
  missingMin: number | undefined;
  missingMax: number | undefined;
  pctMin: number | undefined;
  pctMax: number | undefined;
  credit: '' | 'featured' | 'all';
  page: number;
};

/** #2107: the collection filter's choices, in the menu and on the chips */
function completionLabel(value: LibraryV2CompletionFilter): string {
  switch (value) {
    case 'complete':
      return i18nT('library.index.completionComplete', { defaultValue: 'Complete' });
    case 'incomplete':
      return i18nT('library.index.completionIncomplete', { defaultValue: 'Missing tracks' });
    case 'none_owned':
      return i18nT('library.index.completionNoneOwned', { defaultValue: 'Nothing owned' });
    case 'unchecked':
      return i18nT('library.index.completionUnchecked', { defaultValue: 'Not checked' });
    default:
      return i18nT('library.index.all', { defaultValue: 'All' });
  }
}

function creditLabel(value: string): string {
  if (value === 'featured')
    return i18nT('library.index.creditFeatured', { defaultValue: 'Featured only' });
  if (value === 'all') return i18nT('library.index.creditAll', { defaultValue: 'Both' });
  return i18nT('library.index.creditReleaseArtists', { defaultValue: 'Release artists' });
}

function rangeLabel(min: number | undefined, max: number | undefined, unit = ''): string {
  if (min !== undefined && max !== undefined)
    return i18nT('library.index.rangeTo', {
      min: `${min}${unit}`,
      max: `${max}${unit}`,
      defaultValue: '{{min}} to {{max}}',
    });
  if (min !== undefined)
    return i18nT('library.index.rangeOrMore', {
      min: `${min}${unit}`,
      defaultValue: '{{min}} or more',
    });
  return i18nT('library.index.rangeOrFewer', {
    max: `${max}${unit}`,
    defaultValue: '{{max}} or fewer',
  });
}

/** a from / to pair of number boxes, applied a moment after typing stops */
function RangeRow({
  label,
  min,
  max,
  limit,
  onChange,
}: {
  label: string;
  min: number | undefined;
  max: number | undefined;
  limit?: number;
  onChange: (min: number | undefined, max: number | undefined) => void;
}) {
  const { t } = useTranslation();
  const [low, setLow] = useState(min === undefined ? '' : String(min));
  const [high, setHigh] = useState(max === undefined ? '' : String(max));
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const parse = (raw: string) => {
    if (raw.trim() === '') return undefined;
    const value = Math.max(0, Math.floor(Number(raw)));
    if (!Number.isFinite(value)) return undefined;
    return limit === undefined ? value : Math.min(limit, value);
  };
  const apply = (nextLow: string, nextHigh: string) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => onChange(parse(nextLow), parse(nextHigh)), 450);
  };
  return (
    <div className={extras.range} role="group" aria-label={label}>
      <span>{label}</span>
      <input
        type="number"
        inputMode="numeric"
        min={0}
        max={limit}
        placeholder="0"
        aria-label={t('library.index.rangeFromAria', {
          label,
          defaultValue: '{{label}} from',
        })}
        value={low}
        onChange={(e) => {
          setLow(e.target.value);
          apply(e.target.value, high);
        }}
      />
      <span aria-hidden="true">{t('library.index.rangeToWord', { defaultValue: 'to' })}</span>
      <input
        type="number"
        inputMode="numeric"
        min={0}
        max={limit}
        placeholder={
          limit === undefined ? t('library.index.rangeAny', { defaultValue: 'any' }) : String(limit)
        }
        aria-label={t('library.index.rangeToAria', {
          label,
          defaultValue: '{{label}} to',
        })}
        value={high}
        onChange={(e) => {
          setHigh(e.target.value);
          apply(low, e.target.value);
        }}
      />
    </div>
  );
}

/** dev's lists: the artist list filters by the Watchlist, the album list by
 *  the Wishlist (Library v2 called both "monitoring") */
function listLabels(albums: boolean) {
  if (albums) {
    return {
      heading: i18nT('library.index.listWishlist', { defaultValue: 'Wishlist' }),
      labels: {
        all: i18nT('library.index.all', { defaultValue: 'All' }),
        monitored: i18nT('library.index.onWishlist', { defaultValue: 'On Wishlist' }),
        unmonitored: i18nT('library.index.notOnWishlist', { defaultValue: 'Not on Wishlist' }),
      },
    } as const;
  }
  return {
    heading: i18nT('library.index.listWatchlist', { defaultValue: 'Watchlist' }),
    labels: {
      all: i18nT('library.index.all', { defaultValue: 'All' }),
      monitored: i18nT('library.index.onWatchlist', { defaultValue: 'On Watchlist' }),
      unmonitored: i18nT('library.index.notOnWatchlist', { defaultValue: 'Not on Watchlist' }),
    },
  } as const;
}
type MonitoringValue = 'all' | 'monitored' | 'unmonitored';

/** #2046 / #2223: one filter, the padlock. an artist is reviewed when every
 *  album is locked; an album is just locked or not */
function reviewLabels(albums: boolean) {
  return albums
    ? ({
        heading: i18nT('library.index.reviewLocked', { defaultValue: 'Locked' }),
        group: i18nT('library.index.filterByLock', { defaultValue: 'Filter by lock' }),
        unreviewed: i18nT('library.index.reviewUnlocked', { defaultValue: 'Unlocked' }),
        reviewed: i18nT('library.index.reviewLocked', { defaultValue: 'Locked' }),
      } as const)
    : ({
        heading: i18nT('library.index.reviewHeading', { defaultValue: 'Reviewed' }),
        group: i18nT('library.index.filterByReview', { defaultValue: 'Filter by review' }),
        unreviewed: i18nT('library.index.reviewNotReviewed', { defaultValue: 'Not reviewed' }),
        reviewed: i18nT('library.index.reviewReviewed', { defaultValue: 'Reviewed' }),
      } as const);
}

function sourceFilterLabel(value: string): string {
  const missing = value.startsWith('!');
  const label = SOURCE_LABELS[value.replace(/^!/, '')] ?? value.replace(/^!/, '');
  return missing
    ? i18nT('library.index.noSourceMatch', { source: label, defaultValue: 'No {{source}} match' })
    : i18nT('library.index.hasSourceMatch', { source: label, defaultValue: 'Has {{source}}' });
}

/**
 * The list's filters behind one button: monitoring, "could be better" and the
 * metadata match. they were three bare selects and a toggle in the toolbar,
 * one of them just reading "All". what's on shows as chips under the toolbar.
 */
export function LibraryFilterMenu({ albums = false }: { albums?: boolean }) {
  const { t } = useTranslation();
  const search = Route.useSearch();
  const navigate = Route.useNavigate();
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const sources: readonly string[] = albums
    ? filterJiosaavnEntries(
        ALBUM_SOURCES.map((id) => ({ id })),
        'id',
      ).map((entry) => entry.id)
    : ARTIST_SOURCES;
  const active =
    (search.monitored !== 'all' ? 1 : 0) +
    (search.source ? 1 : 0) +
    (!albums && search.quality === 'upgradable' ? 1 : 0) +
    (search.review ? 1 : 0) +
    (albums && search.holiday ? 1 : 0) +
    (!albums && search.completion ? 1 : 0) +
    (!albums && (search.missingMin !== undefined || search.missingMax !== undefined) ? 1 : 0) +
    (!albums && (search.pctMin !== undefined || search.pctMax !== undefined) ? 1 : 0) +
    (!albums && search.credit ? 1 : 0);

  useEffect(() => {
    if (!open) return undefined;
    const onPointer = (event: PointerEvent) => {
      if (!wrapRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('pointerdown', onPointer);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onPointer);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const set = (patch: Partial<LibraryFilterSearch>) =>
    void navigate({ search: (prev) => ({ ...prev, ...patch, page: 1 }) });

  return (
    <div className={extras.filterWrap} ref={wrapRef}>
      <button
        type="button"
        className={`${styles.btnGhost} ${extras.filterButton}${active ? ` ${extras.filterOn}` : ''}`}
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen((value) => !value)}
      >
        <LineIcon name="filter" /> {t('library.index.filters', { defaultValue: 'Filters' })}
        {active ? <span className={extras.filterCount}>{active}</span> : null}
      </button>
      {open ? (
        <div
          className={extras.filterPanel}
          role="dialog"
          aria-label={t('library.index.filters', { defaultValue: 'Filters' })}
        >
          <section>
            <h4>{listLabels(albums).heading}</h4>
            <div
              className={extras.segmented}
              role="group"
              aria-label={t('library.index.filterByAria', {
                what: listLabels(albums).heading,
                defaultValue: 'Filter by {{what}}',
              })}
            >
              {(['all', 'monitored', 'unmonitored'] as MonitoringValue[]).map((value) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={search.monitored === value}
                  onClick={() => set({ monitored: value })}
                >
                  {listLabels(albums).labels[value]}
                </button>
              ))}
            </div>
          </section>
          {albums ? null : (
            <section>
              <h4>{t('library.index.collectionHeading', { defaultValue: 'Collection' })}</h4>
              <div
                className={extras.segmented}
                role="group"
                aria-label={t('library.index.filterByCollection', {
                  defaultValue: 'Filter by collection',
                })}
              >
                {(['', 'complete', 'incomplete', 'none_owned', 'unchecked'] as const).map(
                  (value) => (
                    <button
                      key={value || 'all'}
                      type="button"
                      aria-pressed={search.completion === value}
                      onClick={() => set({ completion: value })}
                    >
                      {completionLabel(value)}
                    </button>
                  ),
                )}
              </div>
              <RangeRow
                label={t('library.index.rangeMissing', { defaultValue: 'Missing tracks' })}
                min={search.missingMin}
                max={search.missingMax}
                onChange={(min, max) => set({ missingMin: min, missingMax: max })}
              />
              <RangeRow
                label={t('library.index.rangeCompletePct', { defaultValue: 'Complete %' })}
                min={search.pctMin}
                max={search.pctMax}
                limit={100}
                onChange={(min, max) => set({ pctMin: min, pctMax: max })}
              />
            </section>
          )}
          {albums ? null : (
            <section>
              <h4>{t('library.index.artistsHeading', { defaultValue: 'Artists' })}</h4>
              <div
                className={extras.segmented}
                role="group"
                aria-label={t('library.index.whichArtists', { defaultValue: 'Which artists' })}
              >
                {(['', 'featured', 'all'] as const).map((value) => (
                  <button
                    key={value || 'release'}
                    type="button"
                    aria-pressed={search.credit === value}
                    title={
                      value === 'featured'
                        ? t('library.index.creditFeaturedTitle', {
                            defaultValue: 'Artists only credited on other people’s tracks',
                          })
                        : value === ''
                          ? t('library.index.creditReleaseTitle', {
                              defaultValue: 'Artists with releases of their own (the usual list)',
                            })
                          : undefined
                    }
                    onClick={() => set({ credit: value })}
                  >
                    {creditLabel(value)}
                  </button>
                ))}
              </div>
            </section>
          )}
          {albums ? null : (
            <section>
              <button
                type="button"
                role="switch"
                aria-checked={search.quality === 'upgradable'}
                className={extras.switchRow}
                onClick={() =>
                  set({ quality: search.quality === 'upgradable' ? '' : 'upgradable' })
                }
              >
                <span>
                  <strong>
                    {t('library.index.couldBeBetter', { defaultValue: 'Could be better' })}
                  </strong>
                  <small>
                    {t('library.index.couldBeBetterHint', {
                      defaultValue: 'Only artists with tracks below their quality profile',
                    })}
                  </small>
                </span>
                <span className={extras.switch} aria-hidden="true" />
              </button>
            </section>
          )}
          <section>
            <h4>{reviewLabels(albums).heading}</h4>
            <div className={extras.segmented} role="group" aria-label={reviewLabels(albums).group}>
              {(
                [
                  ['', t('library.index.all', { defaultValue: 'All' })],
                  ['unreviewed', reviewLabels(albums).unreviewed],
                  ['reviewed', reviewLabels(albums).reviewed],
                ] as const
              ).map(([value, label]) => (
                <button
                  key={value || 'all'}
                  type="button"
                  aria-pressed={search.review === value}
                  onClick={() => set({ review: value })}
                >
                  {label}
                </button>
              ))}
            </div>
          </section>
          {albums && (
            <section>
              <h4>{t('library.index.holidayMusic', { defaultValue: 'Holiday music' })}</h4>
              <div
                className={extras.segmented}
                role="group"
                aria-label={t('library.index.holidayMusic', { defaultValue: 'Holiday music' })}
              >
                {(
                  [
                    ['', t('library.index.all', { defaultValue: 'All' })],
                    ['hide', t('library.index.hideHoliday', { defaultValue: 'Hide holiday' })],
                    ['only', t('library.index.onlyHoliday', { defaultValue: 'Only holiday' })],
                  ] as const
                ).map(([value, label]) => (
                  <button
                    key={value || 'all'}
                    type="button"
                    aria-pressed={search.holiday === value}
                    onClick={() => set({ holiday: value })}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </section>
          )}
          <section>
            <h4>{t('library.index.metadataMatch', { defaultValue: 'Metadata match' })}</h4>
            <select
              aria-label={t('library.index.filterByMetadataSource', {
                defaultValue: 'Filter by metadata source',
              })}
              className={`${styles.select} ${extras.filterSelect}`}
              value={search.source}
              onChange={(e) => set({ source: e.target.value })}
            >
              <option value="">{t('library.index.any', { defaultValue: 'Any' })}</option>
              <optgroup
                label={t('library.index.missingAMatch', { defaultValue: 'Missing a match' })}
              >
                {sources.map((s) => (
                  <option key={`!${s}`} value={`!${s}`}>
                    {t('library.index.noSource', {
                      source: SOURCE_LABELS[s],
                      defaultValue: 'No {{source}}',
                    })}
                  </option>
                ))}
              </optgroup>
              <optgroup label={t('library.index.matchedTo', { defaultValue: 'Matched to' })}>
                {sources.map((s) => (
                  <option key={s} value={s}>
                    {t('library.index.hasSource', {
                      source: SOURCE_LABELS[s],
                      defaultValue: 'Has {{source}}',
                    })}
                  </option>
                ))}
              </optgroup>
            </select>
          </section>
        </div>
      ) : null}
    </div>
  );
}

/** What's filtered, each one a chip that takes it off. */
export function LibraryActiveFilters({
  albums = false,
  count,
}: {
  albums?: boolean;
  count?: number;
}) {
  const { t } = useTranslation();
  const search = Route.useSearch();
  const navigate = Route.useNavigate();
  const set = (patch: Partial<LibraryFilterSearch>) =>
    void navigate({ search: (prev) => ({ ...prev, ...patch, page: 1 }) });
  const chips: { key: string; label: string; clear: Partial<LibraryFilterSearch> }[] = [];
  if (search.monitored !== 'all') {
    chips.push({
      key: 'monitored',
      label: listLabels(albums).labels[search.monitored],
      clear: { monitored: 'all' },
    });
  }
  if (!albums && search.quality === 'upgradable') {
    chips.push({
      key: 'quality',
      label: t('library.index.couldBeBetter', { defaultValue: 'Could be better' }),
      clear: { quality: '' },
    });
  }
  if (search.source) {
    chips.push({ key: 'source', label: sourceFilterLabel(search.source), clear: { source: '' } });
  }
  if (search.review) {
    chips.push({
      key: 'review',
      label: reviewLabels(albums)[search.review],
      clear: { review: '' },
    });
  }
  if (albums && search.holiday) {
    chips.push({
      key: 'holiday',
      label:
        search.holiday === 'only'
          ? t('library.index.onlyHolidayMusic', { defaultValue: 'Only holiday music' })
          : t('library.index.noHolidayMusic', { defaultValue: 'No holiday music' }),
      clear: { holiday: '' },
    });
  }
  if (!albums && search.completion) {
    chips.push({
      key: 'completion',
      label: completionLabel(search.completion),
      clear: { completion: '' },
    });
  }
  if (!albums && (search.missingMin !== undefined || search.missingMax !== undefined)) {
    chips.push({
      key: 'missing',
      label: t('library.index.missingChip', {
        range: rangeLabel(search.missingMin, search.missingMax),
        defaultValue: 'Missing {{range}}',
      }),
      clear: { missingMin: undefined, missingMax: undefined },
    });
  }
  if (!albums && (search.pctMin !== undefined || search.pctMax !== undefined)) {
    chips.push({
      key: 'pct',
      label: t('library.index.completeChip', {
        range: rangeLabel(search.pctMin, search.pctMax, '%'),
        defaultValue: 'Complete {{range}}',
      }),
      clear: { pctMin: undefined, pctMax: undefined },
    });
  }
  if (!albums && search.credit) {
    chips.push({
      key: 'credit',
      label: creditLabel(search.credit),
      clear: { credit: '' },
    });
  }
  if (chips.length === 0) return null;
  return (
    <div className={extras.chips}>
      {count !== undefined ? (
        <span className={extras.chipsCount}>
          {albums
            ? t('library.index.albumCount', {
                count,
                formatted: count.toLocaleString(),
                defaultValue_one: '{{formatted}} album',
                defaultValue_other: '{{formatted}} albums',
              })
            : t('library.index.artistCount', {
                count,
                formatted: count.toLocaleString(),
                defaultValue_one: '{{formatted}} artist',
                defaultValue_other: '{{formatted}} artists',
              })}
        </span>
      ) : null}
      {chips.map((chip) => (
        <button
          key={chip.key}
          type="button"
          className={extras.chip}
          aria-label={t('library.index.removeFilterAria', {
            label: chip.label,
            defaultValue: 'Remove filter: {{label}}',
          })}
          onClick={() => set(chip.clear)}
        >
          {chip.label}
          <span aria-hidden="true">×</span>
        </button>
      ))}
      {chips.length > 1 ? (
        <button
          type="button"
          className={extras.chipsClear}
          onClick={() =>
            set({
              monitored: 'all',
              source: '',
              quality: '',
              review: '',
              completion: '',
              missingMin: undefined,
              missingMax: undefined,
              pctMin: undefined,
              pctMax: undefined,
              credit: '',
            })
          }
        >
          {t('library.index.clearAll', { defaultValue: 'Clear all' })}
        </button>
      ) : null}
    </div>
  );
}

// --- header buttons ----------------------------------------------------------

/** Library Radio: the whole library shuffled, similar tracks keep coming. */
export function LibraryRadioButton() {
  const { t } = useTranslation();
  return (
    <button
      type="button"
      className={styles.btnGhost}
      title={t('library.index.radioTitle', {
        defaultValue: 'Library Radio: shuffle your whole library, similar tracks keep auto-queuing',
      })}
      onClick={() => void window.startLibraryRadio?.()}
    >
      <LineIcon name="radio" /> {t('library.index.radio', { defaultValue: 'Radio' })}
    </button>
  );
}

/** #2128: the recycle bin was three clicks deep in Downloads. this goes
 *  straight to it (Downloads, Review, Deleted). */
export function LibraryRecycleBinButton({ media = 'music' }: { media?: 'music' | 'video' }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const label = t('library.index.recycleBinTitle', {
    defaultValue: 'Recycle bin: deleted files you can still restore',
  });
  return (
    <button
      type="button"
      className={`${styles.btnGhost} ${extras.iconButton}`}
      title={label}
      aria-label={t('library.index.recycleBin', { defaultValue: 'Recycle bin' })}
      onClick={() => void navigate({ to: '/active-downloads', search: { media, open: 'recycle' } })}
    >
      <LineIcon name="trash" />
    </button>
  );
}

// --- search results ----------------------------------------------------------

/** The songs search a library search makes, for the strip above the grid. */
export function useSongsSearchFromRoute(): SongsSearch {
  const search = Route.useSearch();
  return {
    q: search.q,
    letter: search.letter,
    page: search.page,
    sort: search.songSort === 'title' ? '' : search.songSort,
    dupes: search.dupes,
    quality: search.quality,
  };
}

/** A search that found no artists or albums: the songs above did, or look
 *  it up online. Nothing without a search. */
export function LibrarySearchFallback({ noun: _noun }: { noun: string }) {
  const { t } = useTranslation();
  const { profileId } = useProfile();
  const songsSearch = useSongsSearchFromRoute();
  const q = songsSearch.q.trim();
  const strip = useQuery({
    ...songsStripQueryOptions(profileId, songsSearch),
    enabled: q.length >= 2,
  });
  // when songs match, the page's own note says so; this is the way out
  // when nothing in the library does
  if (!q || (strip.data?.songs?.length ?? 0) > 0) return null;
  return (
    <button
      type="button"
      className={extras.searchOnline}
      onClick={() => window._handoffLibrarySearchToEnhancedSearch?.(q)}
    >
      {t('library.index.searchOnline', { defaultValue: '🔍 Search online for' })}{' '}
      <span>&quot;{q}&quot;</span> →
    </button>
  );
}

// --- cards -------------------------------------------------------------------

/** A provider's logo, or its short name when there is none or it won't load. */
function BadgeMark({ service }: { service: string }) {
  const [failed, setFailed] = useState(false);
  const logo = BRAND_LOGOS[service];
  if (!logo || failed) return <>{BADGE_ABBR[service]}</>;
  return <img src={logo} alt={BADGE_ABBR[service]} onError={() => setFailed(true)} />;
}

/** Provider badges, linking out where the provider has a page. */
export function ProviderBadges({
  ids,
  entity,
}: {
  ids: Record<string, string> | undefined;
  entity: 'artist' | 'album';
}) {
  const { t } = useTranslation();
  if (!ids) return null;
  const keys = filterJiosaavnEntries(
    Object.keys(BADGE_ABBR)
      .filter((key) => ids[key])
      .map((key) => ({ key })),
    'key',
  ).map((entry) => entry.key);
  if (!keys.length) return null;
  return (
    <span className={extras.badges}>
      {keys.map((key) => {
        const url = getServiceUrl(key, entity, ids[key]);
        const label = SOURCE_LABELS[key] ?? key;
        const body: ReactNode = <BadgeMark service={key} />;
        return url ? (
          <a
            key={key}
            className={extras.badge}
            href={url}
            target="_blank"
            rel="noreferrer"
            title={t('library.index.openOn', { source: label, defaultValue: 'Open on {{source}}' })}
            onClick={(e) => e.stopPropagation()}
          >
            {body}
          </a>
        ) : (
          <span key={key} className={extras.badge} title={label}>
            {body}
          </span>
        );
      })}
    </span>
  );
}

/** most badges one column holds before the rest move to a second, as on dev */
const BADGES_PER_COLUMN = 6;

/** One provider badge in the classic card's badge column. */
function ClassicBadge({
  service,
  entity,
  id,
}: {
  service: string;
  entity: 'artist' | 'album';
  id: string;
}) {
  const { t } = useTranslation();
  const [failed, setFailed] = useState(false);
  const url = getServiceUrl(service, entity, id);
  const label = SOURCE_LABELS[service] ?? service;
  const logo = BRAND_LOGOS[service];
  const mark =
    logo && !failed ? (
      <img
        src={logo}
        style={{ width: 16, height: 'auto', display: 'block' }}
        alt=""
        onError={() => setFailed(true)}
      />
    ) : (
      <span style={{ fontSize: 9, fontWeight: 700 }}>{BADGE_ABBR[service]}</span>
    );
  // a real link where the provider has a page, so middle-click works too
  return url ? (
    <a
      className="source-card-icon"
      href={url}
      target="_blank"
      rel="noreferrer"
      title={t('library.index.openOn', { source: label, defaultValue: 'Open on {{source}}' })}
      onClick={(e) => e.stopPropagation()}
    >
      {mark}
    </a>
  ) : (
    <div className="source-card-icon" title={label}>
      {mark}
    </div>
  );
}

/** The provider badges in dev's card column markup, so its css places them:
 *  past six, an overflow column comes first and the rest stay in the primary. */
export function ClassicCardBadges({
  ids,
  entity,
}: {
  ids: Record<string, string> | undefined;
  entity: 'artist' | 'album';
}) {
  if (!ids) return null;
  const keys = filterJiosaavnEntries(
    Object.keys(BADGE_ABBR)
      .filter((key) => ids[key])
      .map((key) => ({ key })),
    'key',
  ).map((entry) => entry.key);
  if (!keys.length) return null;
  const badge = (key: string) => (
    <ClassicBadge key={key} service={key} entity={entity} id={ids[key]} />
  );
  if (keys.length <= BADGES_PER_COLUMN) {
    return <div className="card-badge-container">{keys.map(badge)}</div>;
  }
  return (
    <div className="card-badge-container">
      <div className="badge-overflow-column">{keys.slice(BADGES_PER_COLUMN).map(badge)}</div>
      <div className="badge-primary-column">{keys.slice(0, BADGES_PER_COLUMN).map(badge)}</div>
    </div>
  );
}

/** ▶ on an artist card: their top tracks, through the acquisition-aware
 *  player (owned files first, misses go to the normal download flow). */
export function ArtistCardPlayButton({
  artist,
  className = extras.cardPlay,
}: {
  artist: LibraryV2ArtistSummary;
  className?: string;
}) {
  const { t } = useTranslation();
  const [pending, setPending] = useState(false);
  const play = async () => {
    if (pending) return;
    setPending(true);
    try {
      const state = await loadTopTracks(artist.id, artist.name);
      if (!state.tracks.length) {
        window.showToast?.(
          t('library.index.noTopTracks', {
            name: artist.name,
            defaultValue: 'No top tracks found for {{name}}',
          }),
          'info',
        );
        return;
      }
      const tracks = state.tracks.map((track) => {
        const artistName = trackArtistLabel(track, artist.name);
        return {
          ...track,
          title:
            track.title ||
            track.name ||
            t('library.index.unknownTrack', { defaultValue: 'Unknown Track' }),
          name:
            track.name ||
            track.title ||
            t('library.index.unknownTrack', { defaultValue: 'Unknown Track' }),
          artist: artistName,
          artists: track.artists?.length ? track.artists : [{ name: artistName }],
        };
      });
      await window.playTrackList?.(
        tracks,
        t('library.index.topTracksPlaylist', {
          name: artist.name,
          defaultValue: '{{name}}: Top Tracks',
        }),
      );
    } catch {
      window.showToast?.(
        t('library.index.topTracksPlayFailed', {
          name: artist.name,
          defaultValue: "Could not play {{name}}'s top tracks",
        }),
        'error',
      );
    } finally {
      setPending(false);
    }
  };
  return (
    <button
      type="button"
      className={className}
      aria-label={t('library.index.playTopTracksAria', {
        name: artist.name,
        defaultValue: "Play {{name}}'s top tracks",
      })}
      title={t('library.index.playTopTracks', { defaultValue: 'Play top tracks' })}
      disabled={pending}
      onClick={(e) => {
        e.stopPropagation();
        void play();
      }}
    >
      {pending ? '…' : '▶'}
    </button>
  );
}

/** ▶ on an album card: queue the tracks you own. */
export function AlbumCardPlayButton({
  album,
  className = extras.cardPlay,
}: {
  album: LibraryV2AlbumListItem;
  className?: string;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState(false);
  const canPlay = album.tracks_present > 0;
  const play = async () => {
    if (pending || !canPlay) return;
    setPending(true);
    try {
      const detail = await queryClient.fetchQuery(libraryV2AlbumQueryOptions(album.id));
      const rows = queueableRows(albumQueueRows(detail, album.artist_name ?? ''));
      if (!rows.length) {
        window.showToast?.(
          t('library.index.noPlayableTracks', {
            title: album.title,
            defaultValue: 'No playable tracks in {{title}}',
          }),
          'info',
        );
        return;
      }
      await window.playTrackList?.(
        rows,
        album.title || t('library.index.album', { defaultValue: 'Album' }),
      );
    } catch {
      window.showToast?.(
        t('library.index.playAlbumFailed', {
          title: album.title,
          defaultValue: 'Could not play {{title}}',
        }),
        'error',
      );
    } finally {
      setPending(false);
    }
  };
  return (
    <button
      type="button"
      className={className}
      aria-label={t('library.index.playAlbumAria', {
        title: album.title,
        defaultValue: 'Play {{title}}',
      })}
      title={
        canPlay
          ? t('library.index.play', { defaultValue: 'Play' })
          : t('library.index.noFilesForRelease', {
              defaultValue: 'No files in the library for this release',
            })
      }
      disabled={pending || !canPlay}
      onClick={(e) => {
        e.stopPropagation();
        void play();
      }}
    >
      {pending ? '…' : '▶'}
    </button>
  );
}

/** What an artist card adds below its monitor toggle. */
export function ArtistCardExtras({
  artist,
  upgradable,
}: {
  artist: LibraryV2ArtistSummary;
  upgradable?: number;
}) {
  const { t } = useTranslation();
  return (
    <span className={extras.cardExtras}>
      <ArtistCardPlayButton artist={artist} />
      <ProviderBadges ids={artist.provider_ids} entity="artist" />
      {upgradable ? (
        <span
          className={extras.upgradable}
          title={t('library.index.upgradableTitle', {
            defaultValue: 'Tracks below their quality profile, which an upgrade could replace',
          })}
        >
          {t('library.index.upgradableCount', {
            upgradable,
            defaultValue: '{{upgradable}} could be better',
          })}
        </span>
      ) : null}
    </span>
  );
}

/** What an album card adds below its monitor toggle. */
export function AlbumCardExtras({ album }: { album: LibraryV2AlbumListItem }) {
  return (
    <span className={extras.cardExtras}>
      <AlbumCardPlayButton album={album} />
      <ProviderBadges ids={album.provider_ids} entity="album" />
    </span>
  );
}

// --- upgradable counts -------------------------------------------------------

function upgradableCountsQueryOptions(ids: number[]) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'artist-upgradable-counts', ids.join(',')] as const,
    queryFn: async () => {
      const payload = await readJson<{ success?: boolean; counts?: Record<string, number> }>(
        apiClient.get('library/v2/artists/upgradable-counts', {
          searchParams: { ids: ids.join(',') },
        }),
      );
      return payload.counts ?? {};
    },
    enabled: ids.length > 0,
    staleTime: 60_000,
  });
}

/** Each card's "could be better" count, fetched after the cards draw. */
export function useUpgradableCounts(artists: LibraryV2ArtistSummary[]): Map<number, number> {
  const ids = artists.map((a) => a.id);
  const query = useQuery(upgradableCountsQueryOptions(ids));
  const counts = new Map<number, number>();
  for (const [id, n] of Object.entries(query.data ?? {})) counts.set(Number(id), n);
  return counts;
}

/**
 * What Settings > People says, worked out from the API's payloads: the
 * table's cells, the hero sentence, the impact line, the policy's locks on a
 * template's rows, and the plain words for every value. Pure functions, so
 * each screen's words are tested on their own.
 */

import { dateLocale, t as i18nT } from '@/i18n';
import { parseUtc } from '@/lib/server-time';

import type {
  AuditEntry,
  Catalogue,
  CatalogueRow,
  Count,
  Impact,
  Invite,
  Mode,
  PermMap,
  PermValue,
  Person,
  PersonPerms,
  QualityOption,
  QualityOptions,
} from './types';

/** a scalar value as text, anything else as JSON */
export const str = (v: PermValue | undefined): string =>
  typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean'
    ? String(v)
    : JSON.stringify(v ?? null);

export const MODES: Mode[] = ['download', 'ask', 'none'];
const MODE_RANK: Record<string, number> = { none: 0, ask: 1, download: 2 };
export const RATINGS = ['any', 'R', 'PG-13', 'PG', 'G'];
const RATING_RANK: Record<string, number> = { G: 0, PG: 1, 'PG-13': 2, R: 3, any: 4 };
const TV_RATING: Record<string, string> = {
  G: 'TV-Y7',
  PG: 'TV-PG',
  'PG-13': 'TV-14',
  R: 'TV-MA',
  get any() {
    return i18nT('settings.people.model.ratingAny', { defaultValue: 'Any' });
  },
};
const GAME_RATING: Record<string, string> = {
  G: 'E',
  PG: 'E10+',
  'PG-13': 'T',
  R: 'M',
  get any() {
    return i18nT('settings.people.model.ratingAny', { defaultValue: 'Any' });
  },
};

const WORDS: Array<() => string> = [
  () => i18nT('settings.people.model.wordNo', { defaultValue: 'no' }),
  () => i18nT('settings.people.model.wordOne', { defaultValue: 'one' }),
  () => i18nT('settings.people.model.wordTwo', { defaultValue: 'two' }),
  () => i18nT('settings.people.model.wordThree', { defaultValue: 'three' }),
  () => i18nT('settings.people.model.wordFour', { defaultValue: 'four' }),
  () => i18nT('settings.people.model.wordFive', { defaultValue: 'five' }),
  () => i18nT('settings.people.model.wordSix', { defaultValue: 'six' }),
  () => i18nT('settings.people.model.wordSeven', { defaultValue: 'seven' }),
  () => i18nT('settings.people.model.wordEight', { defaultValue: 'eight' }),
  () => i18nT('settings.people.model.wordNine', { defaultValue: 'nine' }),
  () => i18nT('settings.people.model.wordTen', { defaultValue: 'ten' }),
  () => i18nT('settings.people.model.wordEleven', { defaultValue: 'eleven' }),
  () => i18nT('settings.people.model.wordTwelve', { defaultValue: 'twelve' }),
];

/** "seven", "Seven", "14" */
export function numberWord(n: number, capital = false): string {
  const word = n >= 0 && n < WORDS.length ? WORDS[n]() : String(n);
  return capital ? word.charAt(0).toUpperCase() + word.slice(1) : word;
}

export const plural = (n: number, one: string, many: string) => (n === 1 ? one : many);

export function listWords(items: string[]): string {
  if (items.length <= 1) return items.join('');
  const head = items.slice(0, -1).join(', ');
  const last = items[items.length - 1];
  return i18nT('settings.people.model.listAnd', {
    head,
    last,
    defaultValue: '{{head}} and {{last}}',
  });
}

export const isCount = (v: PermValue): v is Count =>
  !!v && typeof v === 'object' && !Array.isArray(v) && 'n' in v;

export function periodWords(days: number): string {
  if (days === 1) return i18nT('settings.people.model.periodDay', { defaultValue: 'a day' });
  if (days === 7) return i18nT('settings.people.model.periodWeek', { defaultValue: 'a week' });
  if (days === 30) return i18nT('settings.people.model.periodMonth', { defaultValue: 'a month' });
  return i18nT('settings.people.model.periodEveryDays', {
    count: days,
    defaultValue: 'every {{count}} days',
  });
}

export function countText(v: PermValue): string {
  if (!isCount(v) || !v.n)
    return i18nT('settings.people.model.countNoLimit', { defaultValue: 'No limit' });
  const period = periodWords(v.days);
  return i18nT('settings.people.model.countAsks', {
    count: v.n,
    period,
    defaultValue_one: '{{count}} ask {{period}}',
    defaultValue_other: '{{count}} asks {{period}}',
  });
}

// ── catalogue ──

export function rowById(catalogue: Catalogue): Record<string, CatalogueRow> {
  return Object.fromEntries(catalogue.rows.map((row) => [row.id, row]));
}

/** the rows a layer edits in one category, in catalogue order. the shared
 *  video pages sit in Movies and show under TV shows too (`also_in`) */
export function rowsFor(catalogue: Catalogue, category: string, layer: 'P' | 'T'): CatalogueRow[] {
  return catalogue.rows.filter(
    (row) =>
      (row.category === category || row.also_in.includes(category)) &&
      (row.scope.includes(layer) || row.kind === 'fixed') &&
      !row.presentation,
  );
}

/** the categories a layer has anything in. the policy has no Sidebar & look */
export function categoriesFor(catalogue: Catalogue, layer: 'P' | 'T') {
  return catalogue.categories.filter((c) =>
    c.id === 'look' ? layer === 'T' : rowsFor(catalogue, c.id, layer).length > 0,
  );
}

/** the catalogue sends the Anime category only while the anime rows count */
export const animeLive = (catalogue: Catalogue | null | undefined) =>
  !!catalogue?.categories.some((c) => c.id === 'anime');

/** shows and anime use TV's rating words */
export const showRated = (row: CatalogueRow) =>
  row.id.startsWith('tv.') || row.id.startsWith('anime.');

export function qualityFor(row: CatalogueRow, quality: QualityOptions | null): QualityOption[] {
  if (!quality || !row.media) return [];
  if (row.media === 'music') return quality.music;
  if (row.media === 'movie') return quality.movies;
  if (row.media === 'anime') return quality.anime ?? quality.tv;
  return quality.tv;
}

// ── values in words ──

/** one word for each mode, the same in the policy, templates and people
 *  (#2192); a podcast's none is Follow only, from its own value labels */
const MODE_WORDS: Record<string, string> = {
  get download() {
    return i18nT('settings.people.model.modeDownload', { defaultValue: 'Auto-approve' });
  },
  get ask() {
    return i18nT('settings.people.model.modeAsk', { defaultValue: 'Require approval' });
  },
  get none() {
    return i18nT('settings.people.model.modeNone', { defaultValue: 'Requests off' });
  },
};

export function modeLabel(row: CatalogueRow | undefined, mode: string, _layer: 'P' | 'T' = 'T') {
  return row?.value_labels?.[mode] || MODE_WORDS[mode] || mode;
}

export function ratingLabel(value: PermValue, tv: boolean | 'games' = false): string {
  if (value === 'follow')
    return i18nT('settings.people.model.ratingSameAsMovies', { defaultValue: 'Same as movies' });
  if (value === 'any' || value == null)
    return i18nT('settings.people.model.ratingAny', { defaultValue: 'Any' });
  if (tv === 'games') return GAME_RATING[str(value)] || str(value);
  return tv ? TV_RATING[str(value)] || str(value) : str(value);
}

function idsText(value: PermValue, options: QualityOption[]): string {
  if (value === '*') return i18nT('settings.people.model.idsAll', { defaultValue: 'All' });
  if (!Array.isArray(value) || value.length === 0)
    return i18nT('settings.people.model.idsNone', { defaultValue: 'None' });
  const names = value.map((id) =>
    id === '4k' ? '4K' : options.find((o) => o.id === id)?.name || `#${id}`,
  );
  return listWords(names);
}

/** any value, as the rows and the impact line say it */
export function valueText(
  row: CatalogueRow | undefined,
  value: PermValue,
  quality: QualityOptions | null,
  layer: 'P' | 'T' = 'T',
): string {
  if (!row) return str(value);
  switch (row.kind) {
    case 'bool':
      return value
        ? i18nT('settings.people.model.valueOn', { defaultValue: 'On' })
        : layer === 'P'
          ? i18nT('settings.people.model.valueAdminsOnly', { defaultValue: 'Admins only' })
          : i18nT('settings.people.model.valueOff', { defaultValue: 'Off' });
    case 'restrict':
      return value
        ? i18nT('settings.people.model.valueOn', { defaultValue: 'On' })
        : i18nT('settings.people.model.valueOff', { defaultValue: 'Off' });
    case 'mode':
      return modeLabel(row, str(value), layer);
    case 'rating':
      return ratingLabel(value, row.id.startsWith('games.') ? 'games' : showRated(row));
    case 'count':
      return countText(value);
    case 'set':
    case 'set_flag':
      return idsText(value, qualityFor(row, quality));
    case 'choice':
      return value == null
        ? i18nT('settings.people.model.valueServerDefault', { defaultValue: 'Server default' })
        : qualityFor(row, quality).find((o) => o.id === value)?.name || `#${str(value)}`;
    default:
      return str(value);
  }
}

// ── the policy over a template ──

const rate = (c: Count) => (c.n ? c.n / Math.max(1, c.days) : Infinity);

/** whether a value goes past the policy's ceiling for its row */
export function aboveCeiling(row: CatalogueRow, value: PermValue, ceiling: PermValue): boolean {
  if (ceiling === undefined) return false;
  switch (row.kind) {
    case 'bool':
      return value === true && ceiling === false;
    case 'restrict':
      return ceiling === true && value !== true;
    case 'mode':
      return (MODE_RANK[str(value)] ?? 0) > (MODE_RANK[str(ceiling)] ?? 2);
    case 'rating': {
      if (value === 'follow') return false;
      return (RATING_RANK[str(value)] ?? 4) > (RATING_RANK[str(ceiling)] ?? 4);
    }
    case 'count':
      return isCount(ceiling) && isCount(value) && rate(value) > rate(ceiling);
    default:
      return false;
  }
}

/** what the policy lets a value be: the value, or the ceiling it's held at
 *  (core.permissions.clamp for the kinds a row shows). the control shows
 *  this, the value the server enforces, never the stored one (#2189) */
export function heldAt(
  row: CatalogueRow,
  value: PermValue,
  ceiling: PermValue | undefined,
): PermValue {
  if (ceiling === undefined || !aboveCeiling(row, value, ceiling)) return value;
  switch (row.kind) {
    case 'bool':
      return false;
    case 'mode':
    case 'rating':
    case 'count':
      return ceiling;
    default:
      return value;
  }
}

/** a quality id the policy doesn't allow */
export function idOutside(ceiling: PermValue, id: number): boolean {
  return ceiling !== '*' && Array.isArray(ceiling) && !ceiling.includes(id);
}

/** the lock line under a template row the policy holds down. ``stored``
 *  is what the template itself says: when the policy holds it lower, the
 *  line says so in its own sentence, apart from the value in force (#2189) */
export function capLine(
  row: CatalogueRow,
  ceiling: PermValue,
  quality: QualityOptions | null,
  stored?: PermValue,
) {
  if (row.kind === 'bool')
    return i18nT('settings.people.model.capBool', {
      defaultValue: 'Global policy: admins only. Change it there.',
    });
  if (row.kind === 'restrict')
    return i18nT('settings.people.model.capRestrict', {
      defaultValue: 'Global policy keeps this on for everyone.',
    });
  const ceilingText = valueText(row, ceiling, quality, 'T');
  const held = i18nT('settings.people.model.capHeld', {
    value: ceilingText,
    defaultValue: 'Global policy keeps this at {{value}}.',
  });
  let kept = '';
  if (stored !== undefined && aboveCeiling(row, stored, ceiling)) {
    const storedText = valueText(row, stored, quality, 'T');
    kept = i18nT('settings.people.model.capKept', {
      value: storedText,
      defaultValue: ' The template is set to {{value}}, which comes back if the policy allows it.',
    });
  }
  const change = i18nT('settings.people.model.capChange', { defaultValue: ' Change it there.' });
  return `${held}${kept}${change}`;
}

// ── dependent rows ──

/** "Turn on Movies first." when a row needs another that's off */
export function needsLine(
  row: CatalogueRow,
  values: PermMap,
  rows: Record<string, CatalogueRow>,
): string | null {
  if (!row.needs.length) return null;
  if (row.needs.some((id) => values[id] === true)) return null;
  const names = row.needs.map((id) => rows[id]?.label || id);
  const orWord = i18nT('settings.people.model.needOr', { defaultValue: ' or ' });
  return i18nT('settings.people.model.needsLine', {
    names: names.join(orWord),
    defaultValue: 'Turn on {{names}} first.',
  });
}

// ── the people table ──

export type Tone = 'dl' | 'ask' | 'off' | 'plain';
export interface Cell {
  tone: Tone;
  text: string;
  sub?: string;
}

function modeCell(mode: PermValue, noneText: string): Pick<Cell, 'tone' | 'text'> {
  if (mode === 'download')
    return {
      tone: 'dl',
      text: i18nT('settings.people.model.cellDownloads', { defaultValue: 'Downloads' }),
    };
  if (mode === 'ask')
    return {
      tone: 'ask',
      text: i18nT('settings.people.model.cellAsksFirst', { defaultValue: 'Asks first' }),
    };
  return { tone: 'off', text: noneText };
}

function qualityNames(value: PermValue, options: QualityOption[]): string | null {
  if (value === '*' || !Array.isArray(value)) return null;
  if (!value.length)
    return i18nT('settings.people.model.cellNoQuality', { defaultValue: 'No quality' });
  return value
    .map((id) => options.find((o) => o.id === id)?.name)
    .filter(Boolean)
    .join(', ');
}

export interface PersonCells {
  music: Cell;
  movies: Cell;
  tv: Cell;
  /** only while the anime rows count */
  anime?: Cell;
  books: Cell;
  requests: Cell;
}

/** music, movies, TV and anime each have their own request limit */
export type LimitKind = 'music' | 'movies' | 'tv' | 'anime';
const LIMIT_LABEL: Record<LimitKind, string> = {
  get music() {
    return i18nT('settings.people.model.limitLabelMusic', { defaultValue: 'Music' });
  },
  get movies() {
    return i18nT('settings.people.model.limitLabelMovies', { defaultValue: 'Movies' });
  },
  get tv() {
    return i18nT('settings.people.model.limitLabelTv', { defaultValue: 'TV' });
  },
  get anime() {
    return i18nT('settings.people.model.limitLabelAnime', { defaultValue: 'Anime' });
  },
};
const LIMIT_NOUN: Record<LimitKind, string> = {
  get music() {
    return i18nT('settings.people.model.limitNounMusic', { defaultValue: 'music' });
  },
  get movies() {
    return i18nT('settings.people.model.limitNounMovies', { defaultValue: 'movie' });
  },
  get tv() {
    return i18nT('settings.people.model.limitNounTv', { defaultValue: 'TV' });
  },
  get anime() {
    return i18nT('settings.people.model.limitNounAnime', { defaultValue: 'anime' });
  },
};

/** a kind's limit from a map; an older map's one requests.limit reads for every kind */
export function limitOf(eff: PermMap, kind: LimitKind): { n: number; days: number } | null {
  const v = eff[`${kind}.request_limit`] ?? eff['requests.limit'];
  return isCount(v) && v.n ? { n: v.n, days: v.days } : null;
}

export type AsksByKind = Partial<Record<LimitKind, { used: number; limit: number }>>;

export function personCells(
  eff: PermMap,
  quality: QualityOptions | null,
  asks: AsksByKind | null = null,
  /** there is an anime library and its rows count (animeLive) */
  anime = false,
): PersonCells {
  const q = quality ?? { music: [], movies: [], tv: [] };
  const sub = (...bits: Array<string | null | false | undefined>) =>
    bits.filter(Boolean).join(' · ') || undefined;
  const off: Cell = {
    tone: 'off',
    text: i18nT('settings.people.model.valueOff', { defaultValue: 'Off' }),
  };
  const listens = i18nT('settings.people.model.cellListens', { defaultValue: 'Listens' });
  const watches = i18nT('settings.people.model.cellWatches', { defaultValue: 'Watches' });
  const clean =
    eff['music.hide_explicit'] === true
      ? i18nT('settings.people.model.cellClean', { defaultValue: 'Clean' })
      : false;

  const music: Cell = eff['music.access']
    ? {
        ...modeCell(eff['music.get'], listens),
        sub: sub(clean, qualityNames(eff['music.quality'], q.music)),
      }
    : off;
  const movieRating = eff['movies.max_rating'];
  const movies: Cell = eff['movies.access']
    ? {
        ...modeCell(eff['movies.get'], watches),
        sub: sub(
          qualityNames(eff['movies.quality'], q.movies),
          typeof movieRating === 'string' && movieRating !== 'any' && movieRating,
        ),
      }
    : off;
  const tvRating = eff['tv.max_rating'] === 'follow' ? movieRating : eff['tv.max_rating'];
  const tv: Cell = eff['tv.access']
    ? {
        ...modeCell(eff['tv.get'], watches),
        sub: sub(
          qualityNames(eff['tv.quality'], q.tv),
          typeof tvRating === 'string' && tvRating !== 'any' && ratingLabel(tvRating, true),
        ),
      }
    : off;
  const animeRating = eff['anime.max_rating'] === 'follow' ? movieRating : eff['anime.max_rating'];
  const animeCell: Cell | undefined = !anime
    ? undefined
    : eff['anime.access']
      ? {
          ...modeCell(eff['anime.get'], watches),
          sub: sub(
            qualityNames(eff['anime.quality'], q.anime ?? q.tv),
            typeof animeRating === 'string' &&
              animeRating !== 'any' &&
              ratingLabel(animeRating, true),
          ),
        }
      : off;
  const books: Cell = eff['books.access']
    ? modeCell(eff['books.get'], listens)
    : eff['podcasts.access']
      ? {
          tone: 'off',
          text: i18nT('settings.people.model.cellPodcastsOnly', { defaultValue: 'Podcasts only' }),
        }
      : off;
  // each kind that asks first, on its own: "2 of 5 used" once the server
  // counted them (downloads right away are never capped)
  const on: Record<LimitKind, boolean> = {
    music: !!eff['music.access'] && eff['music.get'] === 'ask',
    movies: !!eff['movies.access'] && eff['movies.get'] === 'ask',
    tv: !!eff['tv.access'] && eff['tv.get'] === 'ask',
    anime: anime && !!eff['anime.access'] && eff['anime.get'] === 'ask',
  };
  const limits = (['music', 'movies', 'tv', 'anime'] as const)
    .filter((k) => on[k])
    .map((k) => ({ kind: k, limit: limitOf(eff, k) }))
    .filter((x): x is { kind: LimitKind; limit: { n: number; days: number } } => !!x.limit);
  const usedText = (kind: LimitKind, n: number) => {
    const a = asks?.[kind];
    return a && a.limit === n
      ? i18nT('settings.people.model.usedText', {
          used: Math.min(a.used, n),
          limit: n,
          defaultValue: '{{used}} of {{limit}} used',
        })
      : null;
  };
  let requests: Cell;
  if (!limits.length)
    requests = {
      tone: 'plain',
      text: i18nT('settings.people.model.countNoLimit', { defaultValue: 'No limit' }),
    };
  else if (limits.length === 1) {
    const { kind, limit } = limits[0];
    const used = usedText(kind, limit.n);
    const period = periodWords(limit.days);
    const noun = LIMIT_NOUN[kind];
    requests = used
      ? {
          tone: 'plain',
          text: used,
          sub: i18nT('settings.people.model.limitSub', {
            noun,
            period,
            defaultValue: '{{noun}} asks {{period}}',
          }),
        }
      : {
          tone: 'plain',
          text: i18nT('settings.people.model.limitAsks', {
            count: limit.n,
            noun,
            defaultValue_one: '{{count}} {{noun}} ask',
            defaultValue_other: '{{count}} {{noun}} asks',
          }),
          sub: period,
        };
  } else {
    const sameDays = limits.every((x) => x.limit.days === limits[0].limit.days);
    requests = {
      tone: 'plain',
      text: limits
        .map(({ kind, limit }) => {
          const a = asks?.[kind];
          const count =
            a && a.limit === limit.n ? `${Math.min(a.used, limit.n)}/${limit.n}` : `${limit.n}`;
          const label = LIMIT_LABEL[kind];
          if (sameDays)
            return i18nT('settings.people.model.limitPiece', {
              label,
              amount: count,
              defaultValue: '{{label}} {{amount}}',
            });
          const period = periodWords(limit.days);
          return i18nT('settings.people.model.limitPiecePeriod', {
            label,
            amount: count,
            period,
            defaultValue: '{{label}} {{amount}} {{period}}',
          });
        })
        .join(' · '),
      sub: sameDays
        ? i18nT('settings.people.model.asksPeriod', {
            period: periodWords(limits[0].limit.days),
            defaultValue: 'asks {{period}}',
          })
        : undefined,
    };
  }
  return animeCell
    ? { music, movies, tv, anime: animeCell, books, requests }
    : { music, movies, tv, books, requests };
}

export interface PersonRow {
  person: Person;
  perms: PersonPerms | null;
  /** the permissions read failed: the row says so instead of guessing */
  failed: boolean;
  /** asks spent per limited kind in its window (/api/permissions/asks-used) */
  asks?: Partial<
    Record<LimitKind, { used: number; limit: number; days: number; remaining: number }>
  > | null;
}

export const isAdmin = (r: PersonRow) => r.person.is_admin || r.person.id === 1;
export const changeCount = (r: PersonRow) =>
  r.perms?.mode === 'template' ? Object.keys(r.perms.overrides || {}).length : 0;
export const needsLook = (r: PersonRow) => !isAdmin(r) && !!r.perms && r.perms.mode === 'legacy';

export type Filter = 'everyone' | 'admins' | 'changes' | 'off' | 'look';

export function filterPeople(rows: PersonRow[], filter: Filter, query: string): PersonRow[] {
  const q = query.trim().toLowerCase();
  return rows.filter((r) => {
    if (q && !r.person.name.toLowerCase().includes(q)) return false;
    if (filter === 'admins') return isAdmin(r);
    if (filter === 'changes') return changeCount(r) > 0;
    if (filter === 'off') return !!r.person.disabled;
    if (filter === 'look') return needsLook(r);
    return true;
  });
}

export interface Counts {
  people: number;
  members: number;
  admins: number;
  following: number;
  changed: number;
  look: number;
  off: number;
}

export function countPeople(rows: PersonRow[]): Counts {
  const admins = rows.filter(isAdmin).length;
  const members = rows.filter((r) => !isAdmin(r));
  return {
    people: rows.length,
    members: members.length,
    admins,
    following: members.filter((r) => r.perms?.mode === 'template').length,
    changed: members.filter((r) => changeCount(r) > 0).length,
    look: members.filter(needsLook).length,
    off: rows.filter((r) => r.person.disabled).length,
  };
}

export interface HeroPart {
  text: string;
  em?: boolean;
}

/** "Seven people use SoulSync here. Five follow a template and two have
 *  changes of their own. Three requests are waiting for you." as parts, so
 *  the counts can stand out */
export function heroParts(c: Counts, waiting: number | null): HeroPart[] {
  const parts: HeroPart[] = [];
  if (c.people === 1) {
    parts.push(
      {
        text: i18nT('settings.people.model.heroJustYou', { defaultValue: 'Just you' }),
        em: true,
      },
      {
        text: i18nT('settings.people.model.heroSoleSuffix', {
          defaultValue: ' use SoulSync here so far.',
        }),
      },
    );
  } else {
    const word = numberWord(c.people, true);
    parts.push(
      {
        text: i18nT('settings.people.model.heroPeople', {
          count: c.people,
          word,
          defaultValue: '{{word}} people',
        }),
        em: true,
      },
      {
        text: i18nT('settings.people.model.heroSuffix', {
          defaultValue: ' use SoulSync here.',
        }),
      },
    );
  }
  if (c.members) {
    if (c.following === c.members && !c.changed) {
      parts.push({
        text:
          c.members === 1
            ? i18nT('settings.people.model.heroOneMemberTemplate', {
                defaultValue: ' The one member follows a template.',
              })
            : i18nT('settings.people.model.heroEveryMemberTemplate', {
                defaultValue: ' Every member follows a template.',
              }),
      });
    } else {
      const followWord = numberWord(c.following, true);
      parts.push({
        text: i18nT('settings.people.model.heroFollows', {
          count: c.following,
          word: followWord,
          defaultValue_one: ' {{word}} follows a template',
          defaultValue_other: ' {{word}} follow a template',
        }),
      });
      if (c.changed) {
        const changeWord = numberWord(c.changed);
        parts.push(
          {
            text: i18nT('settings.people.model.heroAnd', { defaultValue: ' and ' }),
          },
          {
            text: i18nT('settings.people.model.heroChangesOwn', {
              count: c.changed,
              word: changeWord,
              defaultValue_one: '{{word}} has changes of their own',
              defaultValue_other: '{{word}} have changes of their own',
            }),
            em: true,
          },
        );
      }
      parts.push({ text: '.' });
    }
  }
  if (c.look) {
    const lookWord = numberWord(c.look, true);
    parts.push({
      text: i18nT('settings.people.model.heroNeedLook', {
        count: c.look,
        word: lookWord,
        defaultValue_one: ' {{word}} needs a look.',
        defaultValue_other: ' {{word}} need a look.',
      }),
      em: true,
    });
  }
  if (waiting != null) {
    if (waiting) {
      const waitWord = numberWord(waiting, true);
      parts.push({
        text: i18nT('settings.people.model.heroWaiting', {
          count: waiting,
          word: waitWord,
          defaultValue_one: ' {{word}} request is waiting for you.',
          defaultValue_other: ' {{word}} requests are waiting for you.',
        }),
      });
    } else {
      parts.push({
        text: i18nT('settings.people.model.heroNoWaiting', {
          defaultValue: ' No requests are waiting for you.',
        }),
      });
    }
  }
  return parts;
}

/** the line under a name */
export function metaLine(p: Person, meId: number | null): string {
  const bits: string[] = [];
  if (p.id === 1) bits.push(i18nT('settings.people.model.metaOwner', { defaultValue: 'Owner' }));
  else
    bits.push(
      p.is_admin
        ? i18nT('settings.people.model.metaAdmin', { defaultValue: 'Admin' })
        : i18nT('settings.people.model.metaMember', { defaultValue: 'Member' }),
    );
  if (p.has_password)
    bits.push(i18nT('settings.people.model.metaPassword', { defaultValue: 'password' }));
  else if (p.has_pin) bits.push(i18nT('settings.people.model.metaPin', { defaultValue: 'PIN' }));
  if (meId != null && p.id === meId)
    bits.push(i18nT('settings.people.model.metaYou', { defaultValue: 'you' }));
  return bits.join(' · ');
}

// ── needs a look ──

/** the migration's reasons, said plainly. it kept these people on their old
 *  settings because no template plus changes says exactly the same thing */
export function lookReasons(reasons: string[]): string[] {
  const out: string[] = [];
  const PAGE_NAMES: Record<string, string> = { hydrabase: 'Hydrabase' };
  for (const raw of reasons) {
    const r = String(raw);
    let m: RegExpExecArray | null;
    let text: string | null = null;
    if ((m = /max_rating '([^']*)'/.exec(r)))
      text = i18nT('settings.people.model.lookRatingLimit', {
        rating: m[1],
        defaultValue: "A rating limit of {{rating}}, which SoulSync can't match to a rating here.",
      });
    else if ((m = /request limit (\d+) above/.exec(r)))
      text = i18nT('settings.people.model.lookRequestLimit', {
        limit: m[1],
        defaultValue: 'A request limit of {{limit}}, more than a template can hold.',
      });
    else if ((m = /request window (\d+) days above/.exec(r)))
      text = i18nT('settings.people.model.lookRequestWindow', {
        days: m[1],
        defaultValue: 'A request window of {{days}} days, longer than a template can hold.',
      });
    else if (/request limit unreadable/.test(r))
      text = i18nT('settings.people.model.lookRequestUnreadable', {
        defaultValue: "A request limit that couldn't be read.",
      });
    else if ((m = /page '([^']*)' isn't in the catalogue/.exec(r)))
      text = i18nT('settings.people.model.lookPageMissing', {
        page: PAGE_NAMES[m[1]] ?? m[1],
        defaultValue: "A page called {{page}} that a template can't give.",
      });
    else if (/only some pages of/.test(r))
      text = i18nT('settings.people.model.lookPagesPartial', {
        defaultValue: 'Only some pages of one part, which a template gives all or none of.',
      });
    else if (/allowed_pages isn't a list/.test(r))
      text = i18nT('settings.people.model.lookPageListUnreadable', {
        defaultValue: "A page list that couldn't be read.",
      });
    else if (/effective differs/.test(r)) text = null;
    else text = r.replace(/_/g, ' ');
    if (text && !out.includes(text)) out.push(text);
  }
  if (!out.length)
    out.push(
      i18nT('settings.people.model.lookFallback', {
        defaultValue: 'Their old settings say something no template can say exactly.',
      }),
    );
  return out;
}

// ── impact of a save ──

export interface ImpactLine {
  lead: string;
  people: Array<{ name: string; text: string }>;
  more: number;
  tail: string | null;
}

const SUBJECT: Partial<Record<string, string>> = {
  get rating() {
    return i18nT('settings.people.model.subjectRating', { defaultValue: 'rating' });
  },
  get set() {
    return i18nT('settings.people.model.subjectSet', { defaultValue: 'quality' });
  },
  get choice() {
    return i18nT('settings.people.model.subjectChoice', { defaultValue: 'starting quality' });
  },
  get set_flag() {
    return i18nT('settings.people.model.subjectSetFlag', {
      defaultValue: 'quality that needs your OK',
    });
  },
};

/** what a row is about, on its own: "Up to" is "Movies rating" */
function subject(row: CatalogueRow | undefined, catalogue: Catalogue): string {
  if (!row) return '';
  const what = SUBJECT[row.kind];
  if (!what) return row.label;
  const cat = catalogue.categories.find((c) => c.id === row.category)?.label ?? '';
  if (!cat) return what;
  return i18nT('settings.people.model.subjectWithCategory', {
    category: cat,
    what,
    defaultValue: '{{category}} {{what}}',
  });
}

/** "Saving reaches all 5 members now." then who changes and how */
export function impactLine(
  impact: Impact,
  catalogue: Catalogue,
  quality: QualityOptions | null,
  scope: 'policy' | 'template',
): ImpactLine {
  const rows = rowById(catalogue);
  const n = impact.reaches;
  let lead: string;
  if (scope === 'policy') {
    lead =
      n === 0
        ? i18nT('settings.people.model.impactNobodyPolicy', {
            defaultValue: 'Nobody follows a template yet, so this reaches nobody now.',
          })
        : n === 1
          ? i18nT('settings.people.model.impactReachOnePolicy', {
              defaultValue: 'Saving reaches the one member now.',
            })
          : i18nT('settings.people.model.impactReachAllPolicy', {
              count: n,
              defaultValue: 'Saving reaches all {{count}} members now.',
            });
  } else {
    lead =
      n === 0
        ? i18nT('settings.people.model.impactNobodyTemplate', {
            defaultValue: 'Nobody follows this template yet.',
          })
        : i18nT('settings.people.model.impactReachTemplate', {
            count: n,
            defaultValue_one: 'Saving reaches one person now.',
            defaultValue_other: 'Saving reaches {{count}} people now.',
          });
  }
  const people = impact.changes.slice(0, 2).map((change) => {
    const bits = change.rows.slice(0, 2).map((row) => {
      const def = rows[row.id];
      const label = subject(def, catalogue) || row.id;
      const before = valueText(def, row.before, quality);
      const after = valueText(def, row.after, quality);
      return i18nT('settings.people.model.impactRowChange', {
        label,
        before,
        after,
        defaultValue: '{{label}} goes from {{before}} to {{after}}',
      });
    });
    if (change.rows.length > 2)
      bits.push(
        i18nT('settings.people.model.impactMoreRows', {
          count: change.rows.length - 2,
          defaultValue: '{{count}} more',
        }),
      );
    return {
      name: change.name || i18nT('settings.people.model.someone', { defaultValue: 'Someone' }),
      text: listWords(bits),
    };
  });
  if (n > 0 && !impact.changes.length)
    lead += i18nT('settings.people.model.impactNoAccessChanges', {
      defaultValue: " Nobody's access changes.",
    });
  const others = impact.not_following.map((p) => p.name);
  const tail = others.length
    ? i18nT('settings.people.model.impactTail', {
        count: others.length,
        names: listWords(others),
        defaultValue_one:
          "{{names}} runs on old settings. The policy holds them too, but those settings aren't rewritten.",
        defaultValue_other:
          "{{names}} run on old settings. The policy holds them too, but those settings aren't rewritten.",
      })
    : null;
  return { lead, people, more: Math.max(0, impact.changes.length - 2), tail };
}

// ── drafts ──

const canon = (v: PermValue) =>
  JSON.stringify(Array.isArray(v) ? [...v].map(String).sort() : (v ?? null));

export const sameValue = (a: PermValue, b: PermValue) => canon(a) === canon(b);

/** only the rows a draft moved */
export function changedRows(saved: PermMap, draft: PermMap): PermMap {
  const out: PermMap = {};
  for (const key of Object.keys(draft)) {
    if (!sameValue(saved[key], draft[key])) out[key] = draft[key];
  }
  return out;
}

// ── invites and activity ──

export function presetLine(preset: Record<string, unknown> | null): string {
  const pr = preset || {};
  const bits: string[] = [];
  if (typeof pr.template_name === 'string') bits.push(pr.template_name);
  const sides =
    pr.allowed_sides === 'both'
      ? i18nT('settings.people.model.presetBoth', { defaultValue: 'Music & movies' })
      : pr.allowed_sides === 'video'
        ? i18nT('settings.people.model.presetVideo', { defaultValue: 'Movies & TV' })
        : i18nT('settings.people.model.presetMusic', { defaultValue: 'Music' });
  bits.push(sides);
  bits.push(
    pr.can_download === false
      ? i18nT('settings.people.model.presetAsksFirst', { defaultValue: 'asks first' })
      : i18nT('settings.people.model.presetDownloads', { defaultValue: 'downloads' }),
  );
  if (pr.hide_explicit)
    bits.push(i18nT('settings.people.model.presetClean', { defaultValue: 'clean' }));
  if (typeof pr.max_rating === 'string' && pr.max_rating)
    bits.push(
      i18nT('settings.people.model.presetUpTo', {
        rating: pr.max_rating,
        defaultValue: 'up to {{rating}}',
      }),
    );
  if (Array.isArray(pr.allowed_pages))
    bits.push(
      i18nT('settings.people.model.presetPages', {
        count: pr.allowed_pages.length,
        defaultValue: '{{count}} pages',
      }),
    );
  const n = Number(pr.request_limit || 0);
  if (n > 0) {
    const period = periodWords(Number(pr.request_limit_days || 7));
    bits.push(
      i18nT('settings.people.model.countAsks', {
        count: n,
        period,
        defaultValue_one: '{{count}} ask {{period}}',
        defaultValue_other: '{{count}} asks {{period}}',
      }),
    );
  }
  return bits.join(' · ');
}

export function ago(value: string | null | undefined, now = Date.now()): string {
  const d = parseUtc(value);
  if (!d) return '';
  const s = Math.max(0, Math.round((now - d.getTime()) / 1000));
  if (s < 60) return i18nT('settings.people.model.agoJustNow', { defaultValue: 'just now' });
  const m = Math.round(s / 60);
  if (m < 60)
    return i18nT('settings.people.model.agoMinutes', {
      count: m,
      defaultValue: '{{count}} min ago',
    });
  const h = Math.round(m / 60);
  if (h < 24)
    return i18nT('settings.people.model.agoHours', {
      count: h,
      defaultValue_one: '{{count}} hour ago',
      defaultValue_other: '{{count}} hours ago',
    });
  const days = Math.round(h / 24);
  if (days < 30) {
    if (days === 1)
      return i18nT('settings.people.model.agoYesterday', { defaultValue: 'yesterday' });
    return i18nT('settings.people.model.agoDays', {
      count: days,
      defaultValue: '{{count}} days ago',
    });
  }
  return d.toLocaleDateString(dateLocale(), { month: 'short', day: 'numeric', year: 'numeric' });
}

export function until(value: string | null | undefined, now = Date.now()): string {
  const d = parseUtc(value);
  if (!d) return '';
  const h = Math.round((d.getTime() - now) / 3600000);
  if (h <= 0) return i18nT('settings.people.model.untilSoon', { defaultValue: 'soon' });
  if (h < 24)
    return i18nT('settings.people.model.untilHours', {
      count: h,
      defaultValue_one: 'in {{count}} hour',
      defaultValue_other: 'in {{count}} hours',
    });
  const days = Math.round(h / 24);
  return i18nT('settings.people.model.untilDays', {
    count: days,
    defaultValue_one: 'in {{count}} day',
    defaultValue_other: 'in {{count}} days',
  });
}

function detailLabels(detail: string | null, catalogue: Catalogue | null): string {
  if (!detail || !catalogue) return '';
  try {
    const parsed = JSON.parse(detail) as {
      set?: Record<string, unknown>;
      perms?: Record<string, unknown>;
    };
    const ids = Object.keys(parsed.set || parsed.perms || {});
    const rows = rowById(catalogue);
    const labels = [...new Set(ids.map((id) => rows[id]?.label).filter(Boolean) as string[])];
    if (!labels.length) return '';
    return labels.length > 3
      ? i18nT('settings.people.model.detailMore', {
          count: labels.length - 3,
          names: labels.slice(0, 3).join(', '),
          defaultValue: '{{names}} and {{count}} more',
        })
      : listWords(labels);
  } catch {
    return '';
  }
}

/** "Boulder changed Maya's access: Getting music" */
export function auditSentence(e: AuditEntry, catalogue: Catalogue | null = null): string {
  const actor = e.actor_name || i18nT('settings.people.model.someone', { defaultValue: 'Someone' });
  const self = e.target_id != null && e.target_id === e.actor_id;
  const target =
    e.target_name || i18nT('settings.people.model.aProfile', { defaultValue: 'a profile' });
  const what = detailLabels(e.detail, catalogue);
  const withWhat = (s: string) => (what ? `${s}: ${what}` : s);
  switch (e.action) {
    case 'permissions_policy':
      return withWhat(
        i18nT('settings.people.model.auditPolicy', {
          actor,
          defaultValue: '{{actor}} changed the global policy',
        }),
      );
    case 'permissions_template': {
      const name = e.target_name || '';
      return withWhat(
        name
          ? i18nT('settings.people.model.auditTemplateNamed', {
              actor,
              name,
              defaultValue: '{{actor}} changed the {{name}} template',
            })
          : i18nT('settings.people.model.auditTemplate', {
              actor,
              defaultValue: '{{actor}} changed the template',
            }),
      );
    }
    case 'permissions_template_create':
      return i18nT('settings.people.model.auditTemplateCreate', {
        actor,
        target,
        defaultValue: '{{actor}} made the {{target}} template',
      });
    case 'permissions_template_delete':
      return i18nT('settings.people.model.auditTemplateDelete', {
        actor,
        defaultValue: '{{actor}} deleted a template',
      });
    case 'permissions_profile':
      return withWhat(
        self
          ? i18nT('settings.people.model.auditProfileSelf', {
              actor,
              defaultValue: '{{actor}} changed their access',
            })
          : i18nT('settings.people.model.auditProfileOther', {
              actor,
              target,
              defaultValue: "{{actor}} changed {{target}}'s access",
            }),
      );
    case 'profile_created':
      return i18nT('settings.people.model.auditProfileCreated', {
        actor,
        target,
        defaultValue: '{{actor}} added {{target}}',
      });
    case 'plex_imported':
      return i18nT('settings.people.model.auditPlexImported', {
        actor,
        target,
        defaultValue: '{{actor}} imported {{target}} from Plex',
      });
    case 'plex_linked':
      return i18nT('settings.people.model.auditPlexLinked', {
        actor,
        target,
        defaultValue: '{{actor}} linked {{target}} to their Plex account',
      });
    case 'profile_updated':
      return self
        ? i18nT('settings.people.model.auditProfileUpdatedSelf', {
            actor,
            defaultValue: '{{actor}} changed their profile',
          })
        : i18nT('settings.people.model.auditProfileUpdatedOther', {
            actor,
            target,
            defaultValue: "{{actor}} changed {{target}}'s profile",
          });
    case 'profile_deleted':
      return i18nT('settings.people.model.auditProfileDeleted', {
        actor,
        target,
        defaultValue: '{{actor}} deleted {{target}}',
      });
    case 'pin_reset':
      return self
        ? i18nT('settings.people.model.auditPinChangedSelf', {
            actor,
            defaultValue: '{{actor}} changed their PIN',
          })
        : i18nT('settings.people.model.auditPinResetOther', {
            actor,
            target,
            defaultValue: "{{actor}} reset {{target}}'s PIN",
          });
    case 'pin_removed':
      return self
        ? i18nT('settings.people.model.auditPinRemovedSelf', {
            actor,
            defaultValue: '{{actor}} removed their PIN',
          })
        : i18nT('settings.people.model.auditPinRemovedOther', {
            actor,
            target,
            defaultValue: "{{actor}} removed {{target}}'s PIN",
          });
    case 'password_set':
      return self
        ? i18nT('settings.people.model.auditPasswordSetSelf', {
            actor,
            defaultValue: '{{actor}} set their login password',
          })
        : i18nT('settings.people.model.auditPasswordSetOther', {
            actor,
            target,
            defaultValue: "{{actor}} set {{target}}'s login password",
          });
    case 'admin_granted':
      return i18nT('settings.people.model.auditAdminGranted', {
        actor,
        target,
        defaultValue: '{{actor}} made {{target}} an admin',
      });
    case 'admin_revoked':
      return i18nT('settings.people.model.auditAdminRevoked', {
        actor,
        target,
        defaultValue: '{{actor}} took admin away from {{target}}',
      });
    case 'signed_out_everywhere':
      return self
        ? i18nT('settings.people.model.auditSignedOutSelf', {
            actor,
            defaultValue: '{{actor}} signed out their other devices',
          })
        : i18nT('settings.people.model.auditSignedOutOther', {
            actor,
            target,
            defaultValue: '{{actor}} signed {{target}} out everywhere',
          });
    case 'invite_created':
      return i18nT('settings.people.model.auditInviteCreated', {
        actor,
        defaultValue: '{{actor}} made an invite link',
      });
    case 'invite_revoked':
      return i18nT('settings.people.model.auditInviteRevoked', {
        actor,
        defaultValue: '{{actor}} revoked an invite link',
      });
    case 'invite_used':
      return i18nT('settings.people.model.auditInviteUsed', {
        name: e.target_name || actor,
        defaultValue: '{{name}} joined with an invite link',
      });
    case 'avatar_changed':
      return self
        ? i18nT('settings.people.model.auditAvatarSelf', {
            actor,
            defaultValue: '{{actor}} changed their picture',
          })
        : i18nT('settings.people.model.auditAvatarOther', {
            actor,
            target,
            defaultValue: "{{actor}} changed {{target}}'s picture",
          });
    case 'profile_disabled':
      return self
        ? i18nT('settings.people.model.auditProfileOffSelf', {
            actor,
            defaultValue: '{{actor}} turned their profile off',
          })
        : i18nT('settings.people.model.auditProfileOffOther', {
            actor,
            target,
            defaultValue: "{{actor}} turned {{target}}'s profile off",
          });
    case 'profile_enabled':
      return self
        ? i18nT('settings.people.model.auditProfileOnSelf', {
            actor,
            defaultValue: '{{actor}} turned their profile back on',
          })
        : i18nT('settings.people.model.auditProfileOnOther', {
            actor,
            target,
            defaultValue: "{{actor}} turned {{target}}'s profile back on",
          });
    case 'features_changed':
      return i18nT('settings.people.model.auditFeatures', {
        actor,
        target,
        defaultValue: '{{actor}} changed what {{target}} sees',
      });
    case 'feature_defaults_changed':
      return i18nT('settings.people.model.auditFeatureDefaults', {
        actor,
        defaultValue: '{{actor}} changed what new profiles see',
      });
    case 'side_turned_off':
      return i18nT('settings.people.model.auditSideOff', {
        actor,
        name: e.target_name,
        defaultValue: '{{actor}} turned {{name}} off for everyone',
      });
    case 'side_turned_on':
      return i18nT('settings.people.model.auditSideOn', {
        actor,
        name: e.target_name,
        defaultValue: '{{actor}} turned {{name}} back on',
      });
    case 'device_signed_out':
      return self
        ? i18nT('settings.people.model.auditDeviceSelf', {
            actor,
            defaultValue: '{{actor}} signed out one of their devices',
          })
        : i18nT('settings.people.model.auditDeviceOther', {
            actor,
            target,
            defaultValue: '{{actor}} signed {{target}} out on one device',
          });
    default:
      return `${actor}: ${String(e.action || '').replace(/_/g, ' ')}`;
  }
}

export const isAccessEntry = (e: AuditEntry) =>
  e.action.startsWith('permissions_') ||
  [
    'admin_granted',
    'admin_revoked',
    'features_changed',
    'feature_defaults_changed',
    'side_turned_off',
    'side_turned_on',
  ].includes(e.action);

/** invites still open */
export const openInvites = (invites: Invite[]) => invites.filter((i) => i.state === 'open').length;

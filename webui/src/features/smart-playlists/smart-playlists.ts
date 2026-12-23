/**
 * smart playlists: rules over your library that keep a playlist filled
 * (core/playlists/smart.py). on the server they are mirrored playlists with
 * source 'soulsync_smart', so rename, delete, sync, covers and the rest go
 * through the mirrored routes. this file is the rules: their shape, what the
 * editor starts from, and saying them in words.
 */

import { t as i18nT } from '@/i18n';

export const SMART_SOURCE = 'soulsync_smart';

export type FieldKind =
  | 'text'
  | 'names'
  | 'genre'
  | 'choice'
  | 'number'
  | 'date'
  | 'played'
  | 'flag'
  | 'playlist';

export type RuleValue = string | number | boolean | null | (string | number)[];

export interface SmartRule {
  field: string;
  op: string;
  value: RuleValue;
}

export interface SmartGroup {
  match: 'all' | 'any';
  rules: SmartRule[];
}

/** what the server stores and runs */
export interface SmartSpec {
  match: 'all' | 'any';
  rules: (SmartRule | SmartGroup)[];
  sounds_like: number[];
  sort: string;
  reverse: boolean;
  flow: boolean;
  limit: number;
  per_artist: number | null;
  per_album: number | null;
  seed: number;
}

export interface SmartField {
  id: string;
  label: string;
  kind: FieldKind;
  unit: string;
  ops: string[];
}

export interface Counted {
  name: string;
  songs?: number;
}

export interface SmartOptions {
  fields: SmartField[];
  sorts: { id: string; label: string }[];
  limits: { rules: number; seeds: number; songs: number; default: number };
  playlists: { id: number; name: string }[];
  /** the library has been read; until then `progress` says how far it is */
  ready: boolean;
  progress: number;
  songs?: number | null;
  with_bpm?: number | null;
  years?: [number | null, number | null];
  genres?: Counted[];
  decades?: { year: number; songs?: number }[];
  formats?: Counted[];
}

export interface SmartSong {
  lib2_track_id: number;
  track_name: string;
  artist_name: string;
  album_name: string;
  duration_ms: number;
  image_url: string | null;
}

export interface SmartPreview {
  tracks: SmartSong[];
  /** how many songs fit in all; null when there are too many to count for you */
  total: number | null;
  total_ms: number | null;
  /** how far the first reading of the library is, while that runs */
  waiting?: number;
}

export interface SavedSmartPlaylist {
  id: number;
  name: string;
  track_count: number;
  rules: SmartSpec;
  live: boolean;
  checked_at: number | null;
  changed_at: number | null;
  problem: string | null;
  sounds_like: { id: number; title: string; artist: string }[];
}

export interface SmartSaved {
  playlist_id: number;
  changed: boolean;
  count: number;
  added?: number;
  removed?: number;
  waiting?: number;
  problem?: string;
}

async function send<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  let data: (T & { error?: string }) | null = null;
  try {
    data = (await response.json()) as T & { error?: string };
  } catch {
    data = null;
  }
  if (!response.ok || !data)
    throw new Error(
      data?.error ||
        i18nT('sync.smart.tryAgainError', { defaultValue: "That didn't work. Try again" }),
    );
  return data;
}

const body = (method: string, payload: unknown, signal?: AbortSignal): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(payload),
  signal,
});

export const fetchSmartOptions = () => send<SmartOptions>('/api/smart-playlists/options');

export const previewSmart = (spec: SmartSpec, signal?: AbortSignal) =>
  send<SmartPreview>('/api/smart-playlists/preview', body('POST', spec, signal));

export const fetchSmart = (id: number) => send<SavedSmartPlaylist>(`/api/smart-playlists/${id}`);

export const createSmart = (name: string, rules: SmartSpec, live: boolean) =>
  send<SmartSaved>('/api/smart-playlists', body('POST', { name, rules, live }));

export const updateSmart = (
  id: number,
  change: { name?: string; rules?: SmartSpec; live?: boolean },
) => send<SmartSaved>(`/api/smart-playlists/${id}`, body('PUT', change));

export const refreshSmart = (id: number) =>
  send<SmartSaved>(`/api/smart-playlists/${id}/refresh`, { method: 'POST' });

export function isSmartPlaylist(row: { source?: string | null } | null | undefined): boolean {
  return row?.source === SMART_SOURCE;
}

/** a mix of yours kept as a playlist (core/personalized/recipe_playlist.py) */
export const isMixPlaylist = (row: { source?: string | null } | null | undefined) =>
  row?.source === 'soulsync_mix';

/** it goes on renewing with its mix; the others are the songs of one day */
export const renewsWithMix = (
  row: { source?: string | null; source_playlist_id?: string | null } | null | undefined,
) => isMixPlaylist(row) && /^recipe-\d+$/.test(row?.source_playlist_id ?? '');

/** made here out of your own rules or mix: yours, with nothing upstream to follow */
export const isMadeHere = (row: { source?: string | null } | null | undefined) =>
  isSmartPlaylist(row) || isMixPlaylist(row);

export const isGroup = (r: SmartRule | SmartGroup): r is SmartGroup => 'rules' in r;

export const newSeed = () => Math.floor(Math.random() * 100000);

export const emptySpec = (limit = 100): SmartSpec => ({
  match: 'all',
  rules: [],
  sounds_like: [],
  sort: 'random',
  reverse: false,
  flow: false,
  limit,
  per_artist: null,
  per_album: null,
  seed: newSeed(),
});

/** what a field starts as when you pick it, ready to be filled in */
export function freshRule(field: SmartField): SmartRule {
  const op = field.ops[0];
  switch (field.kind) {
    case 'number':
      if (field.id === 'year') return { field: field.id, op: 'between', value: [1990, 1999] };
      if (field.id === 'bpm') return { field: field.id, op: 'between', value: [120, 130] };
      return { field: field.id, op, value: field.id === 'rating' ? 4 : 1 };
    case 'date':
      return { field: field.id, op: 'within', value: 30 };
    case 'played':
      return { field: field.id, op: 'not_within', value: 180 };
    case 'flag':
      return { field: field.id, op, value: true };
    default:
      return { field: field.id, op, value: [] };
  }
}

/** the value a rule keeps when the way it's asked changes */
export function changeOp(rule: SmartRule, op: string): SmartRule {
  const { value } = rule;
  const dated = op === 'after' || op === 'before';
  if (op === 'never') return { ...rule, op, value: null };
  if (op === 'between') {
    const n = Array.isArray(value) ? value : [Number(value) || 0, Number(value) || 0];
    return { ...rule, op, value: n };
  }
  if (Array.isArray(value) && typeof value[0] === 'number' && rule.op === 'between')
    return { ...rule, op, value: value[0] };
  if (dated)
    return { ...rule, op, value: typeof value === 'string' && value.includes('-') ? value : '' };
  if (op === 'within' || op === 'not_within')
    return { ...rule, op, value: typeof value === 'number' ? value : 30 };
  return { ...rule, op };
}

/** nothing to ask yet: a rule still being filled in stays out of the preview */
export function isBlank(rule: SmartRule): boolean {
  if (rule.op === 'never') return false;
  const { value } = rule;
  if (value === null || value === '') return true;
  if (Array.isArray(value)) return !value.length || value.some((v) => v === '');
  return typeof value === 'number' && Number.isNaN(value);
}

/** the spec without the rules nobody has filled in yet */
export function askable(spec: SmartSpec): SmartSpec {
  const rules = spec.rules
    .map((r) => (isGroup(r) ? { ...r, rules: r.rules.filter((x) => !isBlank(x)) } : r))
    .filter((r) => (isGroup(r) ? r.rules.length > 0 : !isBlank(r)));
  return { ...spec, rules };
}

export const isEmptySpec = (spec: SmartSpec) => !spec.rules.length && !spec.sounds_like.length;

// ── in words ──

const OP_WORDS: Record<string, () => string> = {
  has: () => i18nT('sync.smart.opContains', { defaultValue: 'contains' }),
  has_not: () => i18nT('sync.smart.opDoesntContain', { defaultValue: "doesn't contain" }),
  is: () => i18nT('sync.smart.opIs', { defaultValue: 'is' }),
  is_not: () => i18nT('sync.smart.opIsNot', { defaultValue: 'is not' }),
  starts: () => i18nT('sync.smart.opStartsWith', { defaultValue: 'starts with' }),
  at_least: () => i18nT('sync.smart.opIsAtLeast', { defaultValue: 'is at least' }),
  at_most: () => i18nT('sync.smart.opIsAtMost', { defaultValue: 'is at most' }),
  between: () => i18nT('sync.smart.opIsBetween', { defaultValue: 'is between' }),
  within: () => i18nT('sync.smart.opInTheLast', { defaultValue: 'in the last' }),
  not_within: () => i18nT('sync.smart.opNotInTheLast', { defaultValue: 'not in the last' }),
  never: () => i18nT('sync.smart.opNever', { defaultValue: 'never' }),
  after: () => i18nT('sync.smart.opAfter', { defaultValue: 'after' }),
  before: () => i18nT('sync.smart.opBefore', { defaultValue: 'before' }),
  in: () => i18nT('sync.smart.opIsIn', { defaultValue: 'is in' }),
  not_in: () => i18nT('sync.smart.opIsNotIn', { defaultValue: 'is not in' }),
};

/** how a choice reads in the menu next to its field */
export function opLabel(field: Pick<SmartField, 'kind' | 'id'>, op: string): string {
  if (field.kind === 'number' && op === 'is')
    return i18nT('sync.smart.opIsExactly', { defaultValue: 'is exactly' });
  if (field.kind === 'names' && op === 'has')
    return i18nT('sync.smart.opNameContains', { defaultValue: 'name contains' });
  if (field.kind === 'names' && op === 'has_not')
    return i18nT('sync.smart.opNameDoesntContain', { defaultValue: "name doesn't contain" });
  return OP_WORDS[op]?.() ?? op;
}

const listed = (words: string[], join: string) =>
  words.length < 2
    ? (words[0] ?? '')
    : `${words.slice(0, -1).join(', ')} ${join} ${words[words.length - 1]}`;

/** 180 -> "6 months", 45 -> "45 days" */
export function daysInWords(days: number): string {
  const { count, unit } = splitDays(days);
  if (unit === 'weeks')
    return i18nT('sync.smart.weeksCount', {
      count,
      defaultValue_one: '{{count}} week',
      defaultValue_other: '{{count}} weeks',
    });
  if (unit === 'months')
    return i18nT('sync.smart.monthsCount', {
      count,
      defaultValue_one: '{{count}} month',
      defaultValue_other: '{{count}} months',
    });
  if (unit === 'years')
    return i18nT('sync.smart.yearsCount', {
      count,
      defaultValue_one: '{{count}} year',
      defaultValue_other: '{{count}} years',
    });
  return i18nT('sync.smart.daysCount', {
    count,
    defaultValue_one: '{{count}} day',
    defaultValue_other: '{{count}} days',
  });
}

export const DAY_UNITS = { days: 1, weeks: 7, months: 30, years: 365 } as const;
export type DayUnit = keyof typeof DAY_UNITS;

/** the biggest unit a number of days is a whole number of */
export function splitDays(days: number): { count: number; unit: DayUnit } {
  for (const unit of ['years', 'months', 'weeks'] as const)
    if (days >= DAY_UNITS[unit] && days % DAY_UNITS[unit] === 0)
      return { count: days / DAY_UNITS[unit], unit };
  return { count: days, unit: 'days' };
}

function ruleInWords(rule: SmartRule, options: SmartOptions | undefined): string {
  const field = options?.fields.find((f) => f.id === rule.field);
  const label = field?.label ?? rule.field;
  const { op, value } = rule;
  if (field?.kind === 'flag') {
    const words: Record<string, [() => string, () => string]> = {
      liked: [
        () => i18nT('sync.smart.flagLiked', { defaultValue: 'liked' }),
        () => i18nT('sync.smart.flagNotLiked', { defaultValue: 'not liked' }),
      ],
      lossless: [
        () => i18nT('sync.smart.flagLossless', { defaultValue: 'lossless' }),
        () => i18nT('sync.smart.flagNotLossless', { defaultValue: 'not lossless' }),
      ],
      explicit: [
        () => i18nT('sync.smart.flagExplicit', { defaultValue: 'explicit' }),
        () => i18nT('sync.smart.flagNotExplicit', { defaultValue: 'not explicit' }),
      ],
    };
    const pair: [() => string, () => string] = words[rule.field] ?? [
      () => label,
      () => i18nT('sync.smart.notLabel', { defaultValue: 'not {{label}}', label }),
    ];
    return pair[value ? 0 : 1]();
  }
  if (op === 'never') return i18nT('sync.smart.neverPlayed', { defaultValue: 'never played' });
  if (rule.field === 'last_played' && typeof value === 'number') {
    const when = daysInWords(value);
    return op === 'within'
      ? i18nT('sync.smart.playedInLast', {
          when,
          defaultValue: 'played in the last {{when}}',
        })
      : i18nT('sync.smart.notPlayedInLast', {
          when,
          defaultValue: 'not played in the last {{when}}',
        });
  }
  if (rule.field === 'added' && typeof value === 'number') {
    const when = daysInWords(value);
    return op === 'within'
      ? i18nT('sync.smart.addedInLast', {
          when,
          defaultValue: 'added in the last {{when}}',
        })
      : i18nT('sync.smart.addedLongerAgo', {
          when,
          defaultValue: 'added longer ago than {{when}}',
        });
  }
  const plain = Array.isArray(value) ? '' : String(value ?? '');
  if (rule.field === 'last_played')
    return i18nT('sync.smart.lastPlayedOp', {
      op: opLabel(field ?? { id: rule.field, kind: 'text' }, op),
      value: plain,
      defaultValue: 'last played {{op}} {{value}}',
    });
  if (rule.field === 'added')
    return op === 'before'
      ? i18nT('sync.smart.addedBefore', {
          value: plain,
          defaultValue: 'added before {{value}}',
        })
      : i18nT('sync.smart.addedSince', {
          value: plain,
          defaultValue: 'added since {{value}}',
        });
  if (rule.field === 'year' && Array.isArray(value)) {
    const [from, to] = value as number[];
    return from % 10 === 0 && to === from + 9
      ? i18nT('sync.smart.fromDecade', {
          year: from,
          defaultValue: 'from the {{year}}s',
        })
      : i18nT('sync.smart.fromTo', {
          from,
          to,
          defaultValue: 'from {{from}} to {{to}}',
        });
  }
  if (rule.field === 'plays' && op === 'at_least')
    return value === 1
      ? i18nT('sync.smart.playedOnce', { defaultValue: 'played at least once' })
      : i18nT('sync.smart.playedTimesOrMore', {
          count: Number(value),
          defaultValue: 'played {{count}} times or more',
        });
  if (rule.field === 'plays' && op === 'at_most')
    return value === 0
      ? i18nT('sync.smart.neverPlayed', { defaultValue: 'never played' })
      : i18nT('sync.smart.playedTimesOrFewer', {
          count: Number(value),
          defaultValue: 'played {{count}} times or fewer',
        });
  if (rule.field === 'playlist') {
    const names = (Array.isArray(value) ? value : [value]).map(
      (id) =>
        options?.playlists.find((p) => p.id === Number(id))?.name ??
        i18nT('sync.smart.somePlaylist', { defaultValue: 'a playlist' }),
    );
    const said = listed(names, i18nT('sync.smart.or', { defaultValue: 'or' }));
    return op === 'not_in'
      ? i18nT('sync.smart.notInPlaylists', {
          names: said,
          defaultValue: 'not in {{names}}',
        })
      : i18nT('sync.smart.inPlaylists', {
          names: said,
          defaultValue: 'in {{names}}',
        });
  }
  const unit =
    field?.unit && !['plays', 'bpm'].includes(field.unit) ? ` ${smartUnitLabel(field.unit)}` : '';
  if (Array.isArray(value) && op === 'between')
    return i18nT('sync.smart.betweenRange', {
      label,
      from: value[0],
      to: value[1],
      unit,
      defaultValue: '{{label}} {{from}} to {{to}}{{unit}}',
    });
  const said = Array.isArray(value)
    ? listed(value.map(String), i18nT('sync.smart.or', { defaultValue: 'or' }))
    : String(value);
  if (op === 'is' && (rule.field === 'genre' || rule.field === 'artist')) return said;
  if (op === 'is_not' && (rule.field === 'genre' || rule.field === 'artist'))
    return i18nT('sync.smart.notValue', { value: said, defaultValue: 'not {{value}}' });
  if (op === 'at_least')
    return i18nT('sync.smart.atLeastValue', {
      label,
      value: said,
      unit,
      defaultValue: '{{label}} {{value}}{{unit}} or more',
    });
  if (op === 'at_most')
    return i18nT('sync.smart.atMostValue', {
      label,
      value: said,
      unit,
      defaultValue: '{{label}} {{value}}{{unit}} or less',
    });
  return i18nT('sync.smart.rulePhrase', {
    label,
    op: opLabel(field ?? { id: rule.field, kind: 'text' }, op),
    value: said,
    unit,
    defaultValue: '{{label}} {{op}} {{value}}{{unit}}',
  });
}

/** the suffix shown beside a numeric rule value, in the reader's language */
export function smartUnitLabel(unit: string | undefined): string {
  switch (unit) {
    case 'plays':
      return i18nT('sync.smart.unitPlays', { defaultValue: 'plays' });
    case 'stars':
      return i18nT('sync.smart.unitStars', { defaultValue: 'stars' });
    case 'minutes':
      return i18nT('sync.smart.unitMinutes', { defaultValue: 'minutes' });
    case 'kbps':
      return i18nT('sync.smart.unitKbps', { defaultValue: 'kbps' });
    case 'bpm':
      return i18nT('sync.smart.unitBpm', { defaultValue: 'bpm' });
    default:
      return unit || '';
  }
}

/** "Rock or Metal, from the 1990s, not played in the last 6 months" */
export function specInWords(spec: SmartSpec, options?: SmartOptions): string {
  const or = i18nT('sync.smart.or', { defaultValue: 'or' });
  const and = i18nT('sync.smart.and', { defaultValue: 'and' });
  const parts = spec.rules.map((r) =>
    isGroup(r)
      ? r.rules.map((x) => ruleInWords(x, options)).join(r.match === 'any' ? ` ${or} ` : ` ${and} `)
      : ruleInWords(r, options),
  );
  const n = spec.sounds_like.length;
  if (n)
    parts.push(
      i18nT('sync.smart.soundsLikePicked', {
        count: n,
        defaultValue_one: 'sounds like a song you picked',
        defaultValue_other: 'sounds like {{count}} songs you picked',
      }),
    );
  const said = parts.join(
    spec.match === 'any' ? i18nT('sync.smart.commaOr', { defaultValue: ', or ' }) : ', ',
  );
  return said.charAt(0).toUpperCase() + said.slice(1);
}

/** a name for one nobody has named yet */
export function suggestedName(spec: SmartSpec, options?: SmartOptions): string {
  return specInWords({ ...spec, rules: spec.rules.slice(0, 2) }, options).slice(0, 60);
}

/** "27 hours", "48 min" */
export function howLong(ms: number | null | undefined): string {
  const min = Math.round((ms ?? 0) / 60000);
  if (min < 60)
    return i18nT('sync.smart.minutesShort', { count: min, defaultValue: '{{count}} min' });
  const h = Math.round(min / 60);
  return i18nT('sync.smart.hoursLong', {
    count: h,
    formatted: h.toLocaleString(),
    defaultValue_one: '{{formatted}} hour',
    defaultValue_other: '{{formatted}} hours',
  });
}

/** ones to start from. each is only rules, to change however you like */
export interface SmartStarter {
  name: string;
  line: string;
  spec: Partial<SmartSpec>;
}

const rule = (field: string, op: string, value: RuleValue): SmartRule => ({ field, op, value });

export const STARTERS: readonly SmartStarter[] = [
  {
    get name() {
      return i18nT('sync.smart.starterForgotten', { defaultValue: 'Forgotten favourites' });
    },
    get line() {
      return i18nT('sync.smart.starterForgottenLine', { defaultValue: 'Played a lot, not lately' });
    },
    spec: {
      rules: [rule('plays', 'at_least', 5), rule('last_played', 'not_within', 180)],
      per_artist: 3,
    },
  },
  {
    get name() {
      return i18nT('sync.smart.starterNeverPlayed', { defaultValue: 'Never played' });
    },
    get line() {
      return i18nT('sync.smart.starterNeverPlayedLine', {
        defaultValue: 'In your library, never heard',
      });
    },
    spec: { rules: [rule('last_played', 'never', null)], per_artist: 2 },
  },
  {
    get name() {
      return i18nT('sync.smart.starterOnRepeat', { defaultValue: 'On repeat' });
    },
    get line() {
      return i18nT('sync.smart.starterOnRepeatLine', {
        defaultValue: 'Heard this month, most played first',
      });
    },
    spec: { rules: [rule('last_played', 'within', 30)], sort: 'plays', limit: 50 },
  },
  {
    get name() {
      return i18nT('sync.smart.starterFreshIn', { defaultValue: 'Fresh in' });
    },
    get line() {
      return i18nT('sync.smart.starterFreshInLine', { defaultValue: 'Added in the last month' });
    },
    spec: { rules: [rule('added', 'within', 30)], sort: 'added' },
  },
  {
    get name() {
      return i18nT('sync.smart.starterFourStars', { defaultValue: 'Four stars and up' });
    },
    get line() {
      return i18nT('sync.smart.starterFourStarsLine', {
        defaultValue: 'The songs you rated highest',
      });
    },
    spec: { rules: [rule('rating', 'at_least', 4)], sort: 'rating' },
  },
  {
    get name() {
      return i18nT('sync.smart.starterRunningPace', { defaultValue: 'Running pace' });
    },
    get line() {
      return i18nT('sync.smart.starterRunningPaceLine', {
        defaultValue: '155 to 175 beats a minute',
      });
    },
    spec: { rules: [rule('bpm', 'between', [155, 175])], per_artist: 2, flow: true },
  },
];

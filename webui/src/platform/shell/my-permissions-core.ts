/**
 * what this profile may do, in plain data (#2166, piece F).
 *
 * the server's answer is GET /api/profiles/me/permissions: the member's
 * effective map and a plain-words summary. this file holds only pure
 * functions over that answer, so the shell bundle (which keeps the one live
 * copy, src/shell/my-permissions.ts) and the react bundle (which reads it
 * through window, ./my-permissions.ts) agree without sharing state.
 *
 * before the server answers, or when it can't, the answer is built from the
 * profile's old columns (canDownload in init.js). that's what the server
 * itself falls back to, so nothing flips when the real map lands.
 */

import { t as i18nT } from '@/i18n';

export type PermMode = 'none' | 'ask' | 'download';
export type PermMedia = 'music' | 'movies' | 'tv' | 'books' | 'podcasts' | 'games';
/** a side a mode or an access switch can be read for: the media above, and
 *  anime once there is an anime side (MyPermissions.anime) */
export type SideMedia = PermMedia | 'anime';

export interface PermSummaryLine {
  category: string;
  text: string;
}

export interface PermSummary {
  sentence: string;
  lines: PermSummaryLine[];
  never: string[];
}

export interface RequestLimit {
  /** asks per window; 0 = no limit */
  n: number;
  days: number;
}

/** music, movies, TV and anime each have their own request limit */
export type LimitKind = 'music' | 'movies' | 'tv' | 'anime';
export const LIMIT_KINDS: readonly LimitKind[] = ['music', 'movies', 'tv', 'anime'];

/** "music asks", "movie asks", "TV asks", "anime asks" */
const LIMIT_NOUN: Record<LimitKind, string> = {
  get music() {
    return i18nT('shellWindows.permissions.limitNoun.music', { defaultValue: 'music' });
  },
  get movies() {
    return i18nT('shellWindows.permissions.limitNoun.movies', { defaultValue: 'movie' });
  },
  get tv() {
    return i18nT('shellWindows.permissions.limitNoun.tv', { defaultValue: 'TV' });
  },
  get anime() {
    return i18nT('shellWindows.permissions.limitNoun.anime', { defaultValue: 'anime' });
  },
};

export function askNoun(n: number, kind?: LimitKind | null): string {
  if (kind) {
    return i18nT('shellWindows.permissions.askNoun.kind', {
      count: n,
      kind: LIMIT_NOUN[kind],
      defaultValue_one: '{{kind}} ask',
      defaultValue_other: '{{kind}} asks',
    });
  }
  return i18nT('shellWindows.permissions.askNoun.plain', {
    count: n,
    defaultValue_one: 'ask',
    defaultValue_other: 'asks',
  });
}

/** "5 asks a week", "1 ask a day", "3 asks every 10 days" */
export function limitRate(limit: RequestLimit, kind?: LimitKind | null): string {
  const span =
    limit.days === 1
      ? i18nT('shellWindows.permissions.span.day', { defaultValue: 'a day' })
      : limit.days === 7
        ? i18nT('shellWindows.permissions.span.week', { defaultValue: 'a week' })
        : limit.days === 30
          ? i18nT('shellWindows.permissions.span.month', { defaultValue: 'a month' })
          : i18nT('shellWindows.permissions.span.everyDays', {
              defaultValue: 'every {{days}} days',
              days: limit.days,
            });
  return i18nT('shellWindows.permissions.limitRate', {
    defaultValue: '{{n}} {{asks}} {{span}}',
    n: limit.n,
    asks: askNoun(limit.n, kind),
    span,
  });
}

export interface MyPermissions {
  profileId: number | null;
  isAdmin: boolean;
  /** admin | template | legacy, or "columns" while built from the old columns */
  source: string;
  effective: Record<string, unknown>;
  summary: PermSummary | null;
  /** true once the server's map is in. false = read from the profile columns */
  live: boolean;
  /** the anime rows count: there is an anime side and they have started out
   *  as tv's (the server's anime_rows_live). until then the map's anime rows
   *  only repeat tv's, and nothing here names anime */
  anime?: boolean;
}

export interface MePermissionsResponse {
  success?: boolean;
  profile_id?: number;
  is_admin?: boolean;
  source?: string;
  anime?: boolean;
  effective?: Record<string, unknown>;
  summary?: Partial<PermSummary> | null;
  error?: string;
}

const ACCESS_ROW: Record<SideMedia, string> = {
  music: 'music.access',
  movies: 'movies.access',
  tv: 'tv.access',
  anime: 'anime.access',
  books: 'books.access',
  podcasts: 'podcasts.access',
  games: 'games.access',
};

const MODES: PermMode[] = ['none', 'ask', 'download'];

function asMode(value: unknown): PermMode | null {
  return typeof value === 'string' && (MODES as string[]).includes(value)
    ? (value as PermMode)
    : null;
}

/** what the old columns say, for the moments before the server answers. books
 *  and podcasts follow the one can_download column today, and they have no
 *  Ask first, so a profile without downloads can't get them at all. */
export function fallbackPermissions(opts: {
  profileId: number | null;
  isAdmin: boolean;
  canDownload: boolean;
}): MyPermissions {
  const get: PermMode = opts.isAdmin || opts.canDownload ? 'download' : 'ask';
  const gets: PermMode = opts.isAdmin || opts.canDownload ? 'download' : 'none';
  return {
    profileId: opts.profileId,
    isAdmin: opts.isAdmin,
    source: opts.isAdmin ? 'admin' : 'columns',
    effective: {
      'music.access': true,
      'movies.access': true,
      'tv.access': true,
      'books.access': true,
      'podcasts.access': true,
      'games.access': true,
      'music.get': get,
      'movies.get': get,
      'tv.get': get,
      'books.get': gets,
      'podcasts.get': gets,
      'games.get': gets,
      'account.connect': true,
      'requests.see_all': opts.isAdmin,
      'requests.moderate': opts.isAdmin,
    },
    summary: null,
    live: false,
  };
}

/** the server's answer, or null when it isn't one we can trust */
export function fromResponse(body: MePermissionsResponse | null): MyPermissions | null {
  if (!body || body.success !== true || !body.effective || typeof body.effective !== 'object') {
    return null;
  }
  const summary = body.summary
    ? {
        sentence: String(body.summary.sentence || ''),
        lines: Array.isArray(body.summary.lines) ? body.summary.lines : [],
        never: Array.isArray(body.summary.never) ? body.summary.never.map(String) : [],
      }
    : null;
  return {
    profileId: typeof body.profile_id === 'number' ? body.profile_id : null,
    isAdmin: body.is_admin === true,
    source: String(body.source || ''),
    effective: body.effective,
    summary,
    live: true,
    anime: body.anime === true,
  };
}

/** download, ask or none for one kind of media. a side that's off is none,
 *  whatever its mode says. admins always download. */
export function modeFor(perms: MyPermissions | null | undefined, media: SideMedia): PermMode {
  if (!perms) return 'download';
  if (perms.isAdmin) return 'download';
  const eff = perms.effective;
  if (eff[ACCESS_ROW[media]] === false) return 'none';
  // books and podcasts ask first too now (#2188): an ask there files a
  // request on the Requests page, like music
  return asMode(eff[`${media}.get`]) ?? 'none';
}

/** one yes/no row. admins have everything; an unknown row is a no. */
export function isOn(perms: MyPermissions | null | undefined, id: string): boolean {
  if (!perms) return false;
  if (perms.isAdmin) return true;
  return perms.effective[id] === true;
}

/** a row the server hasn't turned off: true until the answer says false.
 *  for hiding a control a member can't use without hiding it for everyone
 *  in the moment before the map arrives (the fallback has no page rows). */
export function notOff(perms: MyPermissions | null | undefined, id: string): boolean {
  if (!perms || perms.isAdmin) return true;
  return perms.effective[id] !== false;
}

/** music videos for this profile: the Videos part on, and explicit music not
 *  hidden (videos carry no explicit flag, so the server refuses them to a
 *  hide-explicit profile). admins and the moment before the map: yes. */
export function musicVideosAllowed(perms: MyPermissions | null | undefined): boolean {
  if (!perms || perms.isAdmin) return true;
  return (
    perms.effective['music.videos'] !== false && perms.effective['music.hide_explicit'] !== true
  );
}

export function hasAccess(perms: MyPermissions | null | undefined, media: SideMedia): boolean {
  if (!perms || perms.isAdmin) return true;
  return perms.effective[ACCESS_ROW[media]] !== false;
}

/** one kind's ask limit, or null when there is none (or it's an admin).
 * an older map with the one shared requests.limit row reads that */
export function requestLimit(
  perms: MyPermissions | null | undefined,
  kind: LimitKind = 'music',
): RequestLimit | null {
  if (!perms || perms.isAdmin) return null;
  const eff = perms.effective;
  const raw = (eff[`${kind}.request_limit`] ?? eff['requests.limit']) as
    | Partial<RequestLimit>
    | undefined;
  const n = Number(raw?.n) || 0;
  if (n <= 0) return null;
  return { n, days: Number(raw?.days) || 7 };
}

/** the kind an ask counts toward: a youtube video rides with TV, or with
 * movies for a profile that has no TV (the server's ask_limit_kind) */
export function limitKindFor(
  perms: MyPermissions | null | undefined,
  kind: string | null | undefined,
): LimitKind {
  const k = String(kind || '').toLowerCase();
  if (k === 'movie' || k === 'movies') return 'movies';
  if (k === 'youtube')
    return hasAccess(perms, 'tv') || !hasAccess(perms, 'movies') ? 'tv' : 'movies';
  if (['show', 'tv', 'season', 'episode', 'series'].includes(k)) return 'tv';
  return 'music';
}

/** a moderator answers other people's requests (never their own) */
export function isModerator(perms: MyPermissions | null | undefined): boolean {
  return isOn(perms, 'requests.moderate');
}

export function seesAllRequests(perms: MyPermissions | null | undefined): boolean {
  return isOn(perms, 'requests.see_all') || isModerator(perms);
}

/** "this week", "today", "in 30 days" */
export function limitSpan(days: number): string {
  if (days === 1)
    return i18nT('shellWindows.permissions.limitSpan.today', { defaultValue: 'today' });
  if (days === 7)
    return i18nT('shellWindows.permissions.limitSpan.week', { defaultValue: 'this week' });
  if (days === 30)
    return i18nT('shellWindows.permissions.limitSpan.month', { defaultValue: 'this month' });
  return i18nT('shellWindows.permissions.limitSpan.lastDays', {
    defaultValue: 'in the last {{days}} days',
    days,
  });
}

/** "3 of 5 movie asks left this week", "No music asks left this week", or ''.
 * the kind comes from the argument or the server's quota.kind */
export function asksLeftLine(
  quota:
    | { limit: number; remaining: number; days: number; kind?: string | null }
    | null
    | undefined,
  kind?: LimitKind | null,
): string {
  if (!quota || !(quota.limit > 0)) return '';
  const k =
    kind ?? (LIMIT_KINDS.includes(quota.kind as LimitKind) ? (quota.kind as LimitKind) : null);
  const span = limitSpan(quota.days);
  if (quota.remaining <= 0)
    return i18nT('shellWindows.permissions.asksLeft.none', {
      defaultValue: 'No {{asks}} left {{span}}',
      asks: askNoun(2, k),
      span,
    });
  return i18nT('shellWindows.permissions.asksLeft.some', {
    defaultValue: '{{remaining}} of {{limit}} {{asks}} left {{span}}',
    remaining: quota.remaining,
    limit: quota.limit,
    asks: askNoun(quota.limit, k),
    span,
  });
}

/** the server said no anyway (a race with an admin's change): its own words,
 *  or null when the body isn't a permission refusal */
export function refusalMessage(body: unknown): string | null {
  if (!body || typeof body !== 'object') return null;
  const b = body as { error?: unknown; message?: unknown };
  if (b.error !== 'not_allowed') return null;
  return typeof b.message === 'string' && b.message
    ? b.message
    : i18nT('shellWindows.permissions.refusal', {
        defaultValue: "That isn't part of your profile. Ask an admin if you'd like it.",
      });
}

/** the calm line when a whole kind of thing is off: "Audiobooks aren't part of
 *  your profile" */
export const OFF_TITLES: Record<PermMedia, string> = {
  get music() {
    return i18nT('shellWindows.permissions.offTitle.music', {
      defaultValue: 'Getting music isn’t part of your profile',
    });
  },
  get movies() {
    return i18nT('shellWindows.permissions.offTitle.movies', {
      defaultValue: 'Movies aren’t part of your profile',
    });
  },
  get tv() {
    return i18nT('shellWindows.permissions.offTitle.tv', {
      defaultValue: 'TV shows aren’t part of your profile',
    });
  },
  get books() {
    return i18nT('shellWindows.permissions.offTitle.books', {
      defaultValue: 'Audiobooks aren’t part of your profile',
    });
  },
  get podcasts() {
    return i18nT('shellWindows.permissions.offTitle.podcasts', {
      defaultValue: 'Podcasts aren’t part of your profile',
    });
  },
  get games() {
    return i18nT('shellWindows.permissions.offTitle.games', {
      defaultValue: 'Games aren’t part of your profile',
    });
  },
};

/** the same when the side is there but getting things from it isn't */
export const GET_OFF_TITLES: Record<PermMedia, string> = {
  get music() {
    return i18nT('shellWindows.permissions.getOffTitle.music', {
      defaultValue: 'Getting music isn’t part of your profile',
    });
  },
  get movies() {
    return i18nT('shellWindows.permissions.getOffTitle.movies', {
      defaultValue: 'Getting movies isn’t part of your profile',
    });
  },
  get tv() {
    return i18nT('shellWindows.permissions.getOffTitle.tv', {
      defaultValue: 'Getting shows isn’t part of your profile',
    });
  },
  get books() {
    return i18nT('shellWindows.permissions.getOffTitle.books', {
      defaultValue: 'Getting books isn’t part of your profile',
    });
  },
  get podcasts() {
    return i18nT('shellWindows.permissions.getOffTitle.podcasts', {
      defaultValue: 'Downloading episodes isn’t part of your profile',
    });
  },
  get games() {
    return i18nT('shellWindows.permissions.getOffTitle.games', {
      defaultValue: 'Getting games isn’t part of your profile',
    });
  },
};

/** the right calm title for what's off: the whole side, or only getting */
export function offTitle(perms: MyPermissions | null | undefined, media: PermMedia): string {
  return hasAccess(perms, media) ? GET_OFF_TITLES[media] : OFF_TITLES[media];
}

/** a stable fingerprint, so a poll that brings the same map changes nothing */
export function fingerprint(perms: MyPermissions | null): string {
  if (!perms) return '';
  return JSON.stringify([
    perms.profileId,
    perms.isAdmin,
    perms.live,
    perms.anime === true,
    perms.effective,
  ]);
}

const SIDE_NAMES_LIST: PermMedia[] = ['music', 'movies', 'tv', 'books', 'podcasts', 'games'];

const SIDE_NAME_KEYS: Record<PermMedia, [string, string]> = {
  music: ['shellWindows.permissions.sideName.music', 'Music'],
  movies: ['shellWindows.permissions.sideName.movies', 'movies'],
  tv: ['shellWindows.permissions.sideName.tv', 'TV shows'],
  books: ['shellWindows.permissions.sideName.books', 'audiobooks'],
  podcasts: ['shellWindows.permissions.sideName.podcasts', 'podcasts'],
  games: ['shellWindows.permissions.sideName.games', 'games'],
};

function sideName(media: PermMedia): string {
  const [key, fallback] = SIDE_NAME_KEYS[media];
  return i18nT(key, { defaultValue: fallback });
}

/** "Music and movies are all still yours." for the sides still on, leaving
 *  out the one that's off. '' when nothing else is on (or for an admin). */
export function stillYours(perms: MyPermissions | null | undefined, except: PermMedia): string {
  if (!perms || perms.isAdmin) return '';
  const on = SIDE_NAMES_LIST.filter((m) => {
    if (m === except) return false;
    if (m === 'games') return perms.effective['games.access'] === true;
    return hasAccess(perms, m);
  }).map(sideName);
  if (!on.length) return '';
  const first = on[0].charAt(0).toUpperCase() + on[0].slice(1);
  const names = [first, ...on.slice(1)];
  if (names.length === 1)
    return i18nT('shellWindows.permissions.stillYours.one', {
      defaultValue: '{{name}} is still yours.',
      name: names[0],
    });
  return i18nT('shellWindows.permissions.stillYours.many', {
    defaultValue: '{{names}} are all still yours.',
    names: joinWords(names),
  });
}

// ── "What you can do" (Profile & account) ─────────────────────────────────

export type CanDoId = 'music' | 'movies' | 'tv' | 'anime' | 'books' | 'requests';

export interface CanDoRow {
  id: CanDoId;
  label: string;
  /** the headline: "Downloads right away", "Asks first", "Not part of your profile" */
  lead: string;
  /** the small print after it: "explicit shown", "up to PG-13" */
  detail: string[];
  /** the lead is the good news (green), not the limit */
  strong: boolean;
  off: boolean;
}

export interface CanDo {
  sentence: string;
  rows: CanDoRow[];
  never: string[];
  /** something is switched off for them: the card says who to ask */
  anyOff: boolean;
}

const TV_LABELS: Record<string, string> = {
  G: 'TV-Y7',
  PG: 'TV-PG',
  'PG-13': 'TV-14',
  R: 'TV-MA',
};

function partLabels(): [string, string][] {
  return [
    [
      'music.discover',
      i18nT('shellWindows.permissions.part.discover', { defaultValue: 'Discover' }),
    ],
    [
      'music.playlist_sync',
      i18nT('shellWindows.permissions.part.playlistSync', { defaultValue: 'Playlist sync' }),
    ],
    [
      'music.explorer',
      i18nT('shellWindows.permissions.part.explorer', { defaultValue: 'Playlist Explorer' }),
    ],
    ['music.import', i18nT('shellWindows.permissions.part.import', { defaultValue: 'Import' })],
    [
      'music.stats',
      i18nT('shellWindows.permissions.part.stats', { defaultValue: 'Listening stats' }),
    ],
    [
      'music.watchlist',
      i18nT('shellWindows.permissions.part.watchlist', { defaultValue: 'the music watchlist' }),
    ],
    [
      'music.videos',
      i18nT('shellWindows.permissions.part.videos', { defaultValue: 'Music videos' }),
    ],
    [
      'music.sample_studio',
      i18nT('shellWindows.permissions.part.sampleStudio', { defaultValue: 'Sample Studio' }),
    ],
    ['music.apps', i18nT('shellWindows.permissions.part.apps', { defaultValue: 'music apps' })],
    [
      'music.social',
      i18nT('shellWindows.permissions.part.social', {
        defaultValue: 'friends on other servers',
      }),
    ],
    ['music.plugins', i18nT('shellWindows.permissions.part.plugins', { defaultValue: 'plugins' })],
  ];
}

function videoPartLabels(): [string, string][] {
  return [
    [
      'video.discover',
      i18nT('shellWindows.permissions.videoPart.discover', {
        defaultValue: 'movie and TV discover',
      }),
    ],
    [
      'video.calendar',
      i18nT('shellWindows.permissions.videoPart.calendar', { defaultValue: 'the calendar' }),
    ],
    [
      'video.youtube',
      i18nT('shellWindows.permissions.videoPart.youtube', { defaultValue: 'YouTube channels' }),
    ],
  ];
}

function otherLabels(): [string, string][] {
  return [
    ['chat.use', i18nT('shellWindows.permissions.other.chat', { defaultValue: 'Chat & Arcade' })],
    [
      'account.connect',
      i18nT('shellWindows.permissions.other.accountConnect', {
        defaultValue: 'connecting your own accounts',
      }),
    ],
    [
      'automations.personal',
      i18nT('shellWindows.permissions.other.automations', {
        defaultValue: 'your own automations',
      }),
    ],
  ];
}

function joinWords(words: string[]): string {
  if (words.length <= 1) return words.join('');
  return i18nT('shellWindows.permissions.joinAnd', {
    defaultValue: '{{list}} and {{last}}',
    list: words.slice(0, -1).join(', '),
    last: words[words.length - 1],
  });
}

function ratingWords(perms: MyPermissions, media: 'movies' | 'tv' | 'anime'): string {
  const eff = perms.effective;
  const movies = typeof eff['movies.max_rating'] === 'string' ? eff['movies.max_rating'] : 'any';
  if (media === 'movies')
    return movies && movies !== 'any'
      ? i18nT('shellWindows.permissions.rating.upTo', {
          defaultValue: 'up to {{rating}}',
          rating: movies,
        })
      : '';
  // tv and anime each follow the movie rating unless set, in tv words
  const key = `${media}.max_rating`;
  let own = typeof eff[key] === 'string' ? eff[key] : 'follow';
  if (own === 'follow') own = movies;
  return own && own !== 'any'
    ? i18nT('shellWindows.permissions.rating.upTo', {
        defaultValue: 'up to {{rating}}',
        rating: TV_LABELS[own as string] ?? own,
      })
    : '';
}

/**
 * the member's own "what can I do", in their words, from the map itself so
 * it is the truth. read-only: Profile & account shows it, nothing edits it.
 */
export function describePermissions(
  perms: MyPermissions,
  opts: {
    used?: Partial<Record<LimitKind, number | null>> | null;
    /**
     * written for the member reading their own account (#2303): what they
     * can do, in everyday words, without the things they can't (a list of
     * switched-off features and "settings and people" read like a policy
     * dump). the admin's editor keeps the full account, limits and all.
     */
    forMember?: boolean;
  } = {},
): CanDo {
  const me = opts.forMember === true;
  if (perms.isAdmin) {
    return {
      sentence: i18nT('shellWindows.permissions.sentence.admin', {
        defaultValue: 'You’re an admin: everything here is yours, including settings and people.',
      }),
      rows: [],
      never: [],
      anyOff: false,
    };
  }
  const eff = perms.effective;
  const rows: CanDoRow[] = [];
  const gets: string[] = [];
  const asks: string[] = [];
  const offRow = (id: CanDoId, label: string): CanDoRow => ({
    id,
    label,
    lead: i18nT('shellWindows.permissions.lead.notPart', {
      defaultValue: 'Not part of your profile',
    }),
    detail: [],
    strong: false,
    off: true,
  });
  const modeLead = (mode: PermMode, none: string) =>
    me
      ? mode === 'download'
        ? i18nT('shellWindows.permissions.lead.memberAdd', {
            defaultValue: 'Add anything you like',
          })
        : mode === 'ask'
          ? i18nT('shellWindows.permissions.lead.memberAsk', {
              defaultValue: 'Ask for it and an admin approves',
            })
          : none
      : mode === 'download'
        ? i18nT('shellWindows.permissions.lead.download', { defaultValue: 'Downloads right away' })
        : mode === 'ask'
          ? i18nT('shellWindows.permissions.lead.ask', { defaultValue: 'Asks first' })
          : none;
  // each kind's own limit, on its own row: "5 asks a week, 2 used"
  const limits: { kind: LimitKind; limit: RequestLimit }[] = [];
  const limitDetail = (kind: LimitKind, mode: PermMode): string[] => {
    const limit = mode === 'ask' ? requestLimit(perms, kind) : null;
    if (!limit) return [];
    limits.push({ kind, limit });
    const used = opts.used?.[kind];
    return [
      limitRate(limit) +
        (used != null
          ? i18nT('shellWindows.permissions.usedSuffix', {
              defaultValue: ', {{used}} used',
              used: Math.max(0, used),
            })
          : ''),
    ];
  };

  // music
  if (hasAccess(perms, 'music')) {
    const mode = modeFor(perms, 'music');
    const clean = eff['music.hide_explicit'] === true;
    const detail = [
      // a member is told a limit, not the absence of one
      ...(clean
        ? [
            i18nT('shellWindows.permissions.detail.cleanOnly', {
              defaultValue: 'clean versions only',
            }),
          ]
        : me
          ? []
          : [
              i18nT('shellWindows.permissions.detail.explicitShown', {
                defaultValue: 'explicit shown',
              }),
            ]),
      ...limitDetail('music', mode),
    ];
    rows.push({
      id: 'music',
      label: i18nT('shellWindows.permissions.label.music', { defaultValue: 'Music' }),
      lead: modeLead(
        mode,
        i18nT('shellWindows.permissions.lead.listenOnly', { defaultValue: 'Listen only' }),
      ),
      detail,
      strong: mode === 'download',
      off: false,
    });
    if (mode === 'download')
      gets.push(i18nT('shellWindows.permissions.noun.music', { defaultValue: 'music' }));
    else if (mode === 'ask')
      asks.push(i18nT('shellWindows.permissions.noun.music', { defaultValue: 'music' }));
  } else if (!me)
    rows.push(
      offRow('music', i18nT('shellWindows.permissions.label.music', { defaultValue: 'Music' })),
    );

  // movies, tv, and anime once the anime rows count (before that they only
  // repeat tv's)
  const video: ['movies' | 'tv' | 'anime', string, string][] = [
    [
      'movies',
      i18nT('shellWindows.permissions.label.movies', { defaultValue: 'Movies' }),
      i18nT('shellWindows.permissions.noun.movies', { defaultValue: 'movies' }),
    ],
    [
      'tv',
      i18nT('shellWindows.permissions.label.tv', { defaultValue: 'TV shows' }),
      i18nT('shellWindows.permissions.noun.shows', { defaultValue: 'shows' }),
    ],
  ];
  if (perms.anime === true)
    video.push([
      'anime',
      i18nT('shellWindows.permissions.label.anime', { defaultValue: 'Anime' }),
      i18nT('shellWindows.permissions.noun.anime', { defaultValue: 'anime' }),
    ]);
  for (const [media, label, noun] of video) {
    if (!hasAccess(perms, media)) {
      if (!me) rows.push(offRow(media, label));
      continue;
    }
    const mode = modeFor(perms, media);
    const rating = ratingWords(perms, media);
    rows.push({
      id: media,
      label,
      lead: modeLead(
        mode,
        i18nT('shellWindows.permissions.lead.watchOnly', { defaultValue: 'Watch only' }),
      ),
      detail: [...(rating ? [rating] : []), ...limitDetail(media, mode)],
      strong: mode === 'download',
      off: false,
    });
    if (mode === 'download') gets.push(noun);
    else if (mode === 'ask') asks.push(noun);
  }

  // books and podcasts share a row, like the editor's rail
  const books = hasAccess(perms, 'books');
  const pods = hasAccess(perms, 'podcasts');
  if (!books && !pods) {
    if (!me)
      rows.push(
        offRow(
          'books',
          i18nT('shellWindows.permissions.label.booksPods', { defaultValue: 'Books & podcasts' }),
        ),
      );
  } else {
    const bits: string[] = [];
    let strongBooks = false;
    let strongPods = false;
    if (books) {
      const m = modeFor(perms, 'books');
      bits.push(
        me
          ? m === 'download'
            ? i18nT('shellWindows.permissions.books.memberAdd', {
                defaultValue: 'add any audiobook',
              })
            : m === 'ask'
              ? i18nT('shellWindows.permissions.books.memberAsk', {
                  defaultValue: 'ask for audiobooks',
                })
              : i18nT('shellWindows.permissions.books.memberBrowse', {
                  defaultValue: 'browse audiobooks',
                })
          : m === 'download'
            ? i18nT('shellWindows.permissions.books.download', {
                defaultValue: 'audiobooks right away',
              })
            : m === 'ask'
              ? i18nT('shellWindows.permissions.books.ask', {
                  defaultValue: 'audiobooks on request',
                })
              : i18nT('shellWindows.permissions.books.browse', {
                  defaultValue: 'audiobooks to browse',
                }),
      );
      strongBooks = m === 'download';
      if (m === 'download')
        gets.push(
          i18nT('shellWindows.permissions.noun.audiobooks', { defaultValue: 'audiobooks' }),
        );
      else if (m === 'ask')
        asks.push(
          i18nT('shellWindows.permissions.noun.audiobooks', { defaultValue: 'audiobooks' }),
        );
    }
    if (pods) {
      const m = modeFor(perms, 'podcasts');
      bits.push(
        me
          ? m === 'download'
            ? i18nT('shellWindows.permissions.podcasts.memberDownload', {
                defaultValue: 'follow podcasts and keep episodes',
              })
            : m === 'ask'
              ? i18nT('shellWindows.permissions.podcasts.memberAsk', {
                  defaultValue: 'ask for podcast episodes',
                })
              : i18nT('shellWindows.permissions.podcasts.memberPlay', {
                  defaultValue: 'follow and play podcasts',
                })
          : m === 'download'
            ? i18nT('shellWindows.permissions.podcasts.download', {
                defaultValue: 'podcasts download',
              })
            : m === 'ask'
              ? i18nT('shellWindows.permissions.podcasts.ask', {
                  defaultValue: 'podcast episodes on request',
                })
              : i18nT('shellWindows.permissions.podcasts.play', {
                  defaultValue: 'podcasts to follow and play',
                }),
      );
      strongPods = m === 'download';
      if (m === 'download')
        gets.push(
          i18nT('shellWindows.permissions.noun.podcastEpisodes', {
            defaultValue: 'podcast episodes',
          }),
        );
      else if (m === 'ask')
        asks.push(
          i18nT('shellWindows.permissions.noun.podcastEpisodes', {
            defaultValue: 'podcast episodes',
          }),
        );
    }
    const detail: string[] = [];
    if (!me) {
      if (!books)
        detail.push(
          i18nT('shellWindows.permissions.detail.noAudiobooks', {
            defaultValue: 'no audiobooks',
          }),
        );
      if (!pods)
        detail.push(
          i18nT('shellWindows.permissions.detail.noPodcasts', { defaultValue: 'no podcasts' }),
        );
    }
    const lead = bits.join(', ');
    rows.push({
      id: 'books',
      label: me
        ? books && pods
          ? i18nT('shellWindows.permissions.label.booksPods', { defaultValue: 'Books & podcasts' })
          : books
            ? i18nT('shellWindows.permissions.label.audiobooks', { defaultValue: 'Audiobooks' })
            : i18nT('shellWindows.permissions.label.podcasts', { defaultValue: 'Podcasts' })
        : i18nT('shellWindows.permissions.label.booksPods', { defaultValue: 'Books & podcasts' }),
      lead: lead.charAt(0).toUpperCase() + lead.slice(1),
      detail,
      strong: strongBooks || strongPods,
      off: false,
    });
  }

  // requests: each kind's limit is on its own row above; this one names them
  // one limit for every kind that asks reads once: "5 asks a week each"
  const same =
    limits.length > 1 &&
    limits.length === asks.length &&
    limits.every((l) => l.limit.n === limits[0].limit.n && l.limit.days === limits[0].limit.days);
  const limitWords = same
    ? i18nT('shellWindows.permissions.limitEach', {
        defaultValue: '{{rate}} each',
        rate: limitRate(limits[0].limit),
      })
    : joinWords(limits.map((l) => limitRate(l.limit, l.kind)));
  const moderator = isModerator(perms);
  const seeAll = seesAllRequests(perms);
  const reqDetail: string[] = [];
  if (moderator)
    reqDetail.push(
      i18nT('shellWindows.permissions.reqDetail.moderator', {
        defaultValue: 'you answer everyone’s asks but your own',
      }),
    );
  else if (seeAll)
    reqDetail.push(
      i18nT('shellWindows.permissions.reqDetail.seeAll', { defaultValue: 'you see everyone’s' }),
    );
  else if (asks.length && !me)
    reqDetail.push(
      i18nT('shellWindows.permissions.reqDetail.own', { defaultValue: 'you see only your own' }),
    );
  rows.push({
    id: 'requests',
    label: moderator
      ? i18nT('shellWindows.permissions.label.requestsModerator', {
          defaultValue: 'Requests · moderator',
        })
      : i18nT('shellWindows.permissions.label.requests', { defaultValue: 'Requests' }),
    lead: asks.length
      ? limitWords ||
        (me
          ? i18nT('shellWindows.permissions.lead.requestsAny', {
              defaultValue: 'Ask for as much as you like',
            })
          : i18nT('shellWindows.permissions.lead.noLimitOnAsks', {
              defaultValue: 'No limit on asks',
            }))
      : gets.length
        ? me
          ? i18nT('shellWindows.permissions.lead.nothingToWait', {
              defaultValue: 'Nothing to wait for: what you add comes right away',
            })
          : i18nT('shellWindows.permissions.lead.nothingToAsk', {
              defaultValue: 'Nothing to ask: it comes right away',
            })
        : i18nT('shellWindows.permissions.lead.nothingToAskFor', {
            defaultValue: 'Nothing to ask for',
          }),
    detail: reqDetail,
    strong: false,
    off: false,
  });

  // the sentence
  const parts: string[] = [];
  if (gets.length) {
    parts.push(
      me
        ? i18nT('shellWindows.permissions.sentence.memberGets', {
            defaultValue: 'Add {{list}} whenever you like.',
            list: joinWords(gets),
          })
        : i18nT('shellWindows.permissions.sentence.gets', {
            defaultValue: 'You get {{list}} right away.',
            list: joinWords(gets),
          }),
    );
  }
  if (asks.length) {
    const list = joinWords(asks);
    if (me) {
      parts.push(
        limitWords
          ? i18nT('shellWindows.permissions.sentence.memberAsksWithLimit', {
              defaultValue: 'You can ask for {{list}}, {{limits}}, and an admin approves it.',
              list,
              limits: limitWords,
            })
          : i18nT('shellWindows.permissions.sentence.memberAsks', {
              defaultValue: 'You can ask for {{list}}, and an admin approves it.',
              list,
            }),
      );
    } else {
      parts.push(
        limitWords
          ? i18nT('shellWindows.permissions.sentence.asksWithLimit', {
              defaultValue: 'You ask first for {{list}}, {{limits}}.',
              list,
              limits: limitWords,
            })
          : i18nT('shellWindows.permissions.sentence.asks', {
              defaultValue: 'You ask first for {{list}}.',
              list,
            }),
      );
    }
  }
  if (!parts.length)
    parts.push(
      i18nT('shellWindows.permissions.sentence.browse', {
        defaultValue: 'You can browse and play what’s here.',
      }),
    );

  // never: what's off that they might look for
  const never: string[] = [];
  if (hasAccess(perms, 'music')) {
    for (const [id, label] of partLabels()) if (eff[id] === false) never.push(label);
  }
  if (
    hasAccess(perms, 'movies') ||
    hasAccess(perms, 'tv') ||
    (perms.anime === true && hasAccess(perms, 'anime'))
  ) {
    for (const [id, label] of videoPartLabels()) if (eff[id] === false) never.push(label);
  }
  for (const [id, label] of otherLabels()) if (eff[id] === false) never.push(label);
  const anyOff = never.length > 0 || rows.some((r) => r.off);
  // for the member, ``never`` is what they could ask for: the admin's own
  // places are no part of that
  if (!me)
    never.push(
      i18nT('shellWindows.permissions.never.settingsAndPeople', {
        defaultValue: 'settings and people',
      }),
    );

  return { sentence: parts.join(' '), rows, never, anyOff };
}

let adminNamePromise: Promise<string> | null = null;

/** the admin's name for "Ask Boulder", once per page. '' when we can't tell,
 *  and the copy says "your admin" */
export function loadAdminName(): Promise<string> {
  if (!adminNamePromise) {
    adminNamePromise = fetch('/api/profiles', { headers: { Accept: 'application/json' } })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { profiles?: { id?: number; name?: string; is_admin?: boolean }[] } | null) => {
        const profiles = d?.profiles ?? [];
        const admin = profiles.find((p) => p.id === 1) ?? profiles.find((p) => p.is_admin);
        return String(admin?.name ?? '');
      })
      .catch(() => '');
  }
  return adminNamePromise;
}

/** tests only */
export function _resetAdminName(): void {
  adminNamePromise = null;
}

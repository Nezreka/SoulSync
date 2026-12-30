/**
 * "What Maya can do", built from the draft's effective map so it is the
 * truth of the form, not a restatement of it. Same rules as
 * core.permissions.summarize, in the editor's longer words.
 */

import { t as i18nT } from '@/i18n';

import type { Count, IdList, PermMap, QualityOption } from './types';

import { ALL, type Model, animeLive, daysWord, ratingWord, softLabel, str } from './model';

export type SummaryIcon = 'music' | 'movies' | 'tv' | 'anime' | 'books' | 'games' | 'requests';

type VideoKind = 'movies' | 'tv' | 'anime';
type LimitKind = 'music' | VideoKind;

/** a run of words; strong ones are bold, good ones bold and green */
export type Bit = { text: string; strong?: boolean; good?: boolean };

export interface SummaryLine {
  icon: SummaryIcon;
  title: string;
  bits: Bit[];
}

export interface EditorSummary {
  sentence: Bit[];
  lines: SummaryLine[];
  never: string[];
}

const MODE_SHORT: Record<string, string> = {
  get download() {
    return i18nT('settings.people.editor.summary.modeDownloads', { defaultValue: 'Downloads' });
  },
  get ask() {
    return i18nT('settings.people.editor.summary.modeAsksFirst', { defaultValue: 'Asks first' });
  },
  get none() {
    return i18nT('settings.people.editor.summary.modeRequestsOff', {
      defaultValue: 'Requests off',
    });
  },
};

function qualityWords(opts: QualityOption[], allowed: unknown): string {
  if (allowed === ALL)
    return opts.length > 1
      ? i18nT('settings.people.editor.summary.anyQuality', { defaultValue: 'any quality' })
      : '';
  const ids = (allowed as IdList) ?? [];
  const named = opts.filter((o) => ids.includes(o.id));
  if (!named.length)
    return i18nT('settings.people.editor.summary.noQuality', {
      defaultValue: 'no quality allowed',
    });
  if (named.length === 1)
    return i18nT('settings.people.editor.summary.alwaysQuality', {
      name: named[0].name,
      defaultValue: 'always {{name}}',
    });
  return i18nT('settings.people.editor.summary.qualities', {
    count: named.length,
    defaultValue: '{{count}} qualities',
  });
}

function videoRating(model: Model, eff: PermMap, kind: VideoKind) {
  const id = `${kind}.max_rating`;
  const row = model.rowsById.get(id);
  const v = eff[id];
  if (!row || v == null || v === 'any')
    return i18nT('settings.people.editor.summary.anyRating', { defaultValue: 'any rating' });
  return i18nT('settings.people.editor.summary.upToRating', {
    rating: ratingWord(row, v),
    defaultValue: 'up to {{rating}}',
  });
}

export function buildSummary(model: Model, eff: PermMap, isAdmin: boolean): EditorSummary {
  if (isAdmin) {
    return {
      sentence: [
        { text: i18nT('settings.people.editor.summary.canUse', { defaultValue: 'Can use ' }) },
        {
          text: i18nT('settings.people.editor.summary.everything', { defaultValue: 'everything' }),
          strong: true,
        },
        {
          text: i18nT('settings.people.editor.summary.includingSettings', {
            defaultValue: ', including settings and people.',
          }),
        },
      ],
      lines: [],
      never: [],
    };
  }
  const sentence: Bit[] = [];
  const lines: SummaryLine[] = [];
  const musicOn = !!eff['music.access'];
  const moviesOn = !!eff['movies.access'];
  const tvOn = !!eff['tv.access'];
  // the anime rows mean something only while the catalogue sends them
  const animeRows = animeLive(model);
  const animeOn = animeRows && !!eff['anime.access'];
  // music, movies, TV and anime each have their own request limit; a kind's
  // limit is shown while that kind asks first (downloads are never capped)
  const limitOf = (kind: LimitKind): Count | null => {
    const on = { music: musicOn, movies: moviesOn, tv: tvOn, anime: animeOn }[kind];
    if (!on || eff[`${kind}.get`] !== 'ask') return null;
    const c = (eff[`${kind}.request_limit`] ?? eff['requests.limit']) as Count | undefined;
    return c?.n ? c : null;
  };
  const limitNoun = (kind: LimitKind) => {
    if (kind === 'music')
      return i18nT('settings.people.editor.summary.nounMusic', { defaultValue: 'music' });
    if (kind === 'movies')
      return i18nT('settings.people.editor.summary.nounMovies', { defaultValue: 'movie' });
    if (kind === 'tv')
      return i18nT('settings.people.editor.summary.nounTv', { defaultValue: 'TV' });
    return i18nT('settings.people.editor.summary.nounAnime', { defaultValue: 'anime' });
  };
  const limitText = (kind: LimitKind, c: Count) => {
    const period = [1, 7, 30, 365].includes(c.days)
      ? i18nT('settings.people.editor.summary.aPeriod', {
          period: daysWord(c.days),
          defaultValue: 'a {{period}}',
        })
      : i18nT('settings.people.editor.summary.everyNDays', {
          count: c.days,
          defaultValue: 'every {{count}} days',
        });
    return i18nT('settings.people.editor.summary.limit', {
      count: c.n,
      noun: limitNoun(kind),
      period,
      defaultValue_one: '{{count}} {{noun}} ask {{period}}',
      defaultValue_other: '{{count}} {{noun}} asks {{period}}',
    });
  };
  const limited = (['music', 'movies', 'tv', 'anime'] as const)
    .map((k) => ({ kind: k, c: limitOf(k) }))
    .filter((x): x is { kind: LimitKind; c: Count } => !!x.c);

  // the sentence: one clause per side
  if (musicOn) {
    const m = eff['music.get'];
    if (m === 'download')
      sentence.push(
        {
          text: i18nT('settings.people.editor.summary.listensAnd', {
            defaultValue: 'Listens and ',
          }),
        },
        {
          text: i18nT('settings.people.editor.summary.downloadsMusic', {
            defaultValue: 'downloads music',
          }),
          strong: true,
        },
        {
          text: i18nT('settings.people.editor.summary.rightAwayStop', {
            defaultValue: ' right away. ',
          }),
        },
      );
    else if (m === 'ask')
      sentence.push(
        {
          text: i18nT('settings.people.editor.summary.listensToMusicAnd', {
            defaultValue: 'Listens to music and ',
          }),
        },
        {
          text: i18nT('settings.people.editor.summary.asksYouLower', { defaultValue: 'asks you' }),
          strong: true,
        },
        {
          text: i18nT('settings.people.editor.summary.forMore', { defaultValue: ' for more. ' }),
        },
      );
    else
      sentence.push({
        text: i18nT('settings.people.editor.summary.listensToMusic', {
          defaultValue: 'Listens to music. ',
        }),
      });
  }
  const sides = (
    [
      [
        'movies',
        moviesOn,
        i18nT('settings.people.editor.summary.wordsMovies', { defaultValue: 'movies' }),
      ],
      ['tv', tvOn, i18nT('settings.people.editor.summary.wordsShows', { defaultValue: 'shows' })],
      [
        'anime',
        animeOn,
        i18nT('settings.people.editor.summary.wordsAnime', { defaultValue: 'anime' }),
      ],
    ] as const
  ).filter(([, on]) => on);
  const names = sides.map(([, , word]) => word);
  const andWord = i18nT('settings.people.editor.summary.listAnd', { defaultValue: ' and ' });
  const what =
    names.length > 1
      ? `${names.slice(0, -1).join(', ')}${andWord}${names[names.length - 1]}`
      : (names[0] ?? '');
  if (what) {
    const modes = sides.map(([kind]) => eff[`${kind}.get`]);
    const one = modes.every((m) => m === modes[0]) ? modes[0] : null;
    const rating = videoRating(model, eff, sides[0][0]);
    const anyRating = i18nT('settings.people.editor.summary.anyRating', {
      defaultValue: 'any rating',
    });
    const tail = rating === anyRating ? '' : `, ${rating}`;
    if (one === 'download')
      sentence.push(
        { text: i18nT('settings.people.editor.summary.gets', { defaultValue: 'Gets ' }) },
        { text: what, strong: true },
        {
          text: i18nT('settings.people.editor.summary.rightAway', {
            tail,
            defaultValue: ' right away{{tail}}',
          }),
        },
      );
    else if (one === 'ask')
      sentence.push(
        {
          text: i18nT('settings.people.editor.summary.asksYou', { defaultValue: 'Asks you' }),
          strong: true,
        },
        {
          text: i18nT('settings.people.editor.summary.forWhatTail', {
            what,
            tail,
            defaultValue: ' for {{what}}{{tail}}',
          }),
        },
      );
    else if (one === 'none')
      sentence.push({
        text: i18nT('settings.people.editor.summary.watchesWhat', {
          what,
          tail,
          defaultValue: 'Watches {{what}}{{tail}}',
        }),
      });
    else {
      sides.forEach(([kind, , word], i) => {
        const label = i ? `, ${word}: ` : `${word.charAt(0).toUpperCase()}${word.slice(1)}: `;
        sentence.push(
          { text: label },
          { text: MODE_SHORT[str(eff[`${kind}.get`])].toLowerCase(), strong: true },
        );
      });
      sentence.push({ text: tail });
    }
    sentence.push({ text: '. ' });
  }
  if (limited.length) {
    sentence.push({
      text: i18nT('settings.people.editor.summary.upTo', { defaultValue: 'Up to ' }),
    });
    limited.forEach(({ kind, c }, i) => {
      if (i) sentence.push({ text: i === limited.length - 1 ? andWord : ', ' });
      sentence.push({ text: limitText(kind, c), strong: true });
    });
    sentence.push({ text: '.' });
  }
  if (!musicOn && !what)
    sentence.push({
      text: i18nT('settings.people.editor.summary.nothingYet', {
        defaultValue: 'Nothing to use yet: every side is off.',
      }),
    });

  // music
  const anyQuality = i18nT('settings.people.editor.summary.anyQuality', {
    defaultValue: 'any quality',
  });
  if (musicOn) {
    const parts = model.stored.filter((r) => r.category === 'music' && r.group);
    const on = parts.filter((r) => !!eff[r.id]);
    const bits: Bit[] = [
      { text: MODE_SHORT[str(eff['music.get'])], good: eff['music.get'] === 'download' },
      {
        text: eff['music.hide_explicit']
          ? i18nT('settings.people.editor.summary.explicitHidden', {
              defaultValue: 'explicit hidden',
            })
          : i18nT('settings.people.editor.summary.explicitShown', {
              defaultValue: 'explicit shown',
            }),
      },
      {
        text:
          on.length === parts.length
            ? i18nT('settings.people.editor.summary.everyPart', { defaultValue: 'every part' })
            : i18nT('settings.people.editor.summary.partsOf', {
                on: on.length,
                total: parts.length,
                defaultValue: '{{on}} of {{total}} parts',
              }),
      },
    ];
    const q = qualityWords(model.quality.music, eff['music.quality']);
    if (q && q !== anyQuality) bits.push({ text: q });
    const ml = limitOf('music');
    if (ml) bits.push({ text: limitText('music', ml) });
    lines.push({
      icon: 'music',
      title: i18nT('settings.people.editor.summary.musicTitle', { defaultValue: 'Music' }),
      bits,
    });
  } else
    lines.push({
      icon: 'music',
      title: i18nT('settings.people.editor.summary.musicTitle', { defaultValue: 'Music' }),
      bits: [{ text: i18nT('settings.people.editor.summary.off', { defaultValue: 'Off' }) }],
    });

  const videoLines: [VideoKind, string, SummaryIcon][] = [
    [
      'movies',
      i18nT('settings.people.editor.summary.moviesTitle', { defaultValue: 'Movies' }),
      'movies',
    ],
    ['tv', i18nT('settings.people.editor.summary.tvTitle', { defaultValue: 'TV shows' }), 'tv'],
    [
      'anime',
      i18nT('settings.people.editor.summary.animeTitle', { defaultValue: 'Anime' }),
      'anime',
    ],
  ];
  const qualityOf = (kind: VideoKind) =>
    kind === 'movies'
      ? model.quality.movies
      : kind === 'anime'
        ? (model.quality.anime ?? model.quality.tv)
        : model.quality.tv;
  for (const [key, title, icon] of videoLines) {
    if (key === 'anime' && !animeRows) continue;
    if (!eff[`${key}.access`]) {
      lines.push({
        icon,
        title,
        bits: [{ text: i18nT('settings.people.editor.summary.off', { defaultValue: 'Off' }) }],
      });
      continue;
    }
    const mode = str(eff[`${key}.get`]);
    const bits: Bit[] = [
      { text: MODE_SHORT[mode], good: mode === 'download' },
      { text: videoRating(model, eff, key) },
    ];
    const q = qualityWords(qualityOf(key), eff[`${key}.quality`]);
    if (q && mode !== 'none') bits.push({ text: q });
    const vl = limitOf(key);
    if (vl) bits.push({ text: limitText(key, vl) });
    lines.push({ icon, title, bits });
  }

  const books: Bit[] = [];
  if (eff['books.access'])
    books.push({
      text:
        eff['books.get'] === 'download'
          ? i18nT('settings.people.editor.summary.audiobooksDownloads', {
              defaultValue: 'audiobooks, downloads',
            })
          : i18nT('settings.people.editor.summary.audiobooksCantRequest', {
              defaultValue: "audiobooks, can't request",
            }),
      good: eff['books.get'] === 'download',
    });
  if (eff['podcasts.access'])
    books.push({
      text:
        eff['podcasts.get'] === 'download'
          ? i18nT('settings.people.editor.summary.podcastsDownloads', {
              defaultValue: 'podcasts, downloads',
            })
          : i18nT('settings.people.editor.summary.podcastsFollowsOnly', {
              defaultValue: 'podcasts, follows only',
            }),
      good: eff['podcasts.get'] === 'download',
    });
  if (books.length)
    books[0] = {
      ...books[0],
      text: books[0].text.charAt(0).toUpperCase() + books[0].text.slice(1),
    };
  lines.push({
    icon: 'books',
    title: i18nT('settings.people.editor.summary.booksTitle', { defaultValue: 'Books & podcasts' }),
    bits: books.length
      ? books
      : [{ text: i18nT('settings.people.editor.summary.off', { defaultValue: 'Off' }) }],
  });

  if (model.rowsById.has('games.access')) {
    if (eff['games.access']) {
      const gbits: Bit[] = [
        {
          text:
            eff['games.play'] && eff['games.watch']
              ? i18nT('settings.people.editor.summary.playWatch', { defaultValue: 'Play & watch' })
              : eff['games.play']
                ? i18nT('settings.people.editor.summary.play', { defaultValue: 'Play' })
                : eff['games.watch']
                  ? i18nT('settings.people.editor.summary.watchOnly', {
                      defaultValue: 'Watch only',
                    })
                  : i18nT('settings.people.editor.summary.browseOnly', {
                      defaultValue: 'Browse only',
                    }),
          good: !!eff['games.play'],
        },
      ];
      // how a game they want arrives, as music's and video's lines say it
      if (model.rowsById.has('games.get') && MODE_SHORT[str(eff['games.get'])])
        gbits.push({
          text: MODE_SHORT[str(eff['games.get'])]!,
          good: eff['games.get'] === 'download',
        });
      if (eff['games.play'] && eff['games.coop'])
        gbits.push({
          text: i18nT('settings.people.editor.summary.coop', { defaultValue: 'co-op' }),
        });
      if (eff['games.play'] && eff['games.handoff'])
        gbits.push({
          text: i18nT('settings.people.editor.summary.handoff', { defaultValue: 'handoff' }),
        });
      const gmRow = model.rowsById.get('games.max_rating');
      const gmVal = eff['games.max_rating'];
      if (gmRow && gmVal && gmVal !== 'any')
        gbits.push({
          text: i18nT('settings.people.editor.summary.upToRating', {
            rating: ratingWord(gmRow, gmVal),
            defaultValue: 'up to {{rating}}',
          }),
        });
      lines.push({
        icon: 'games',
        title: i18nT('settings.people.editor.summary.gamesTitle', { defaultValue: 'Games' }),
        bits: gbits,
      });
    } else {
      // watching live games doesn't need Games (Watching now, any device)
      lines.push({
        icon: 'games',
        title: i18nT('settings.people.editor.summary.gamesTitle', { defaultValue: 'Games' }),
        bits: eff['games.watch']
          ? [
              { text: i18nT('settings.people.editor.summary.off', { defaultValue: 'Off' }) },
              {
                text: i18nT('settings.people.editor.summary.canWatchLive', {
                  defaultValue: 'can watch live games',
                }),
              },
            ]
          : [{ text: i18nT('settings.people.editor.summary.off', { defaultValue: 'Off' }) }],
      });
    }
  }

  const req: Bit[] = [
    {
      text: limited.length
        ? limited.map(({ kind, c }) => limitText(kind, c)).join(', ')
        : i18nT('settings.people.editor.summary.noLimit', { defaultValue: 'No limit' }),
    },
  ];
  req.push({
    text: eff['requests.see_all']
      ? i18nT('settings.people.editor.summary.seesEveryones', { defaultValue: "sees everyone's" })
      : i18nT('settings.people.editor.summary.seesOwn', { defaultValue: 'sees only their own' }),
  });
  if (eff['requests.moderate'])
    req.push({
      text: i18nT('settings.people.editor.summary.moderator', { defaultValue: 'moderator' }),
      good: true,
    });
  lines.push({
    icon: 'requests',
    title: i18nT('settings.people.editor.summary.requestsTitle', { defaultValue: 'Requests' }),
    bits: req,
  });

  // never: what's off, then what only admins get
  const never: string[] = [];
  for (const kind of ['movies', 'tv', 'anime'] as const) {
    if (kind === 'anime' && !animeRows) continue;
    const opts = qualityOf(kind);
    const allowed = eff[`${kind}.quality`];
    const has4k = opts.some((o) => o.tags?.includes('4k'));
    const allowed4k =
      allowed === ALL ||
      opts.some((o) => o.tags?.includes('4k') && (allowed as IdList)?.includes(o.id));
    if (eff[`${kind}.access`] && has4k && !allowed4k && !never.includes('4K')) never.push('4K');
  }
  const sideOff = (r: { category: string; needs: string[] }) =>
    r.needs?.length > 0 && !r.needs.some((id) => !!eff[id]);
  for (const r of model.stored) {
    if (r.kind !== 'bool' || eff[r.id]) continue;
    if (r.id === 'requests.see_all' || r.id === 'requests.moderate') continue;
    if (sideOff(r)) continue; // the side being off already says it
    if (!never.includes(softLabel(r.label))) never.push(softLabel(r.label));
  }
  never.push(
    i18nT('settings.people.editor.summary.neverSettings', { defaultValue: 'settings' }),
    i18nT('settings.people.editor.summary.neverPeople', { defaultValue: 'people' }),
    i18nT('settings.people.editor.summary.neverToolsJobs', { defaultValue: 'tools jobs' }),
  );
  if (!eff['requests.see_all'])
    never.push(
      i18nT('settings.people.editor.summary.neverOthersRequests', {
        defaultValue: "other people's requests",
      }),
    );
  return { sentence, lines, never };
}

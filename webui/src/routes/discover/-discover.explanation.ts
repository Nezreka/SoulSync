/**
 * Why a recommendation is here, as one line.
 *
 * The server writes one shape wherever it makes a recommendation
 * (core/discovery/explain.py): `{ kind, seeds: [{ name, id, source }],
 * confidence }` under `explanation`. The screen only words it. It used to
 * rebuild the reason itself, differently per shelf, from whatever list of
 * names that shelf happened to carry.
 */

import { t as i18nT } from '@/i18n';

export type ExplanationKind =
  | 'similar_to'
  | 'listened'
  | 'genre'
  | 'new_release'
  | 'trending'
  | 'picked'
  | 'via';

export interface ExplanationSeed {
  name: string;
  id?: string | null;
  source?: string | null;
}

export interface Explanation {
  /** An ExplanationKind; typed wide because it arrives as JSON, and an unknown
   * kind renders nothing rather than guessing. */
  kind: string;
  seeds?: ExplanationSeed[];
  confidence?: number | null;
  /** Per-seed shares of the score (name → 0..1), when the server sends them. */
  components?: Record<string, number>;
  /** Where the tracks came from (source → share), when the server sends it. */
  source_mix?: Record<string, number>;
}

const LEAD: Record<ExplanationKind, string> = {
  get similar_to() {
    return i18nT('discover.explanation.leadSimilarTo', {
      defaultValue: 'Because you have',
    });
  },
  get listened() {
    return i18nT('discover.explanation.leadListened', {
      defaultValue: 'Because you listen to',
    });
  },
  get genre() {
    return i18nT('discover.explanation.leadGenre', { defaultValue: 'Because you like' });
  },
  get new_release() {
    return i18nT('discover.explanation.leadNewRelease', { defaultValue: 'New from' });
  },
  get trending() {
    return i18nT('discover.explanation.leadTrending', { defaultValue: 'Trending from' });
  },
  get picked() {
    return i18nT('discover.explanation.leadPicked', { defaultValue: 'Because you picked' });
  },
  get via() {
    return i18nT('discover.explanation.leadVia', { defaultValue: 'Via' });
  },
};

/** When no seed could be named, say only what the kind truthfully is. */
const NO_SEEDS: Record<ExplanationKind, string> = {
  get similar_to() {
    return i18nT('discover.explanation.noSeedsSimilarTo', {
      defaultValue: 'Similar to your library',
    });
  },
  get listened() {
    return i18nT('discover.explanation.noSeedsListened', {
      defaultValue: 'From artists you play often',
    });
  },
  get genre() {
    return i18nT('discover.explanation.noSeedsGenre', { defaultValue: 'From your genres' });
  },
  get new_release() {
    return i18nT('discover.explanation.noSeedsNewRelease', { defaultValue: 'A new release' });
  },
  get trending() {
    return i18nT('discover.explanation.noSeedsTrending', { defaultValue: 'Trending now' });
  },
  get picked() {
    return i18nT('discover.explanation.noSeedsPicked', {
      defaultValue: 'From artists you picked',
    });
  },
  get via() {
    return i18nT('discover.explanation.noSeedsVia', { defaultValue: 'A step further out' });
  },
};

const TITLE_LEAD: Record<ExplanationKind, string> = {
  get similar_to() {
    return i18nT('discover.explanation.titleLeadSimilarTo', {
      defaultValue: 'In your library',
    });
  },
  get listened() {
    return i18nT('discover.explanation.titleLeadListened', { defaultValue: 'You listen to' });
  },
  get genre() {
    return i18nT('discover.explanation.titleLeadGenre', { defaultValue: 'Your genres' });
  },
  get new_release() {
    return i18nT('discover.explanation.titleLeadNewRelease', { defaultValue: 'New from' });
  },
  get trending() {
    return i18nT('discover.explanation.titleLeadTrending', { defaultValue: 'Trending from' });
  },
  get picked() {
    return i18nT('discover.explanation.titleLeadPicked', { defaultValue: 'You picked' });
  },
  get via() {
    return i18nT('discover.explanation.titleLeadVia', {
      defaultValue: 'Recommended to you',
    });
  },
};

function known(kind: string): kind is ExplanationKind {
  return Object.prototype.hasOwnProperty.call(LEAD, kind);
}

function seedNames(explanation: Explanation): string[] {
  return (explanation.seeds ?? []).map((s) => s?.name ?? '').filter((n) => n !== '');
}

/** `A`, `A & B`, `A, B +2 more` - the visible line stays short. */
export function nameList(names: string[]): string {
  if (names.length <= 1) return names[0] ?? '';
  if (names.length === 2) return `${names[0]} & ${names[1]}`;
  const more = i18nT('discover.explanation.moreCount', {
    count: names.length - 2,
    defaultValue: '+{{count}} more',
  });
  return `${names.slice(0, 2).join(', ')} ${more}`;
}

/** The one line. Empty when there is nothing to explain. */
export function explanationLine(explanation: Explanation | null | undefined): string {
  if (!explanation || !known(explanation.kind)) return '';
  const names = seedNames(explanation);
  if (names.length === 0) return NO_SEEDS[explanation.kind];
  return `${LEAD[explanation.kind]} ${nameList(names)}`;
}

/**
 * the one line in pieces, so the names can be set apart from the lead
 * ("Because you have **A**, **B** +2 more"). joined, it reads exactly like
 * explanationLine. null when there are no names to set apart.
 */
export interface ExplanationParts {
  lead: string;
  names: string[];
  more: number;
}

export function explanationParts(
  explanation: Explanation | null | undefined,
): ExplanationParts | null {
  if (!explanation || !known(explanation.kind)) return null;
  const names = seedNames(explanation);
  if (names.length === 0) return null;
  return {
    lead: LEAD[explanation.kind],
    names: names.slice(0, 2),
    more: Math.max(0, names.length - 2),
  };
}

/** Every seed, for the tooltip the truncated line hides — with each seed's
 * share of the score when the server sent components. */
export function explanationTitle(explanation: Explanation | null | undefined): string {
  if (!explanation || !known(explanation.kind)) return '';
  const names = seedNames(explanation);
  if (!names.length) return '';
  const shares = explanation.components;
  const shown = names.map((n) => {
    const share = shares?.[n];
    return typeof share === 'number' && Number.isFinite(share)
      ? `${n} (${Math.round(share * 100)}%)`
      : n;
  });
  return i18nT('discover.explanation.titleLine', {
    lead: TITLE_LEAD[explanation.kind],
    names: shown.join(', '),
    defaultValue: '{{lead}}: {{names}}',
  });
}

const SOURCE_LABEL: Record<string, string> = {
  get library() {
    return i18nT('discover.explanation.sourceLibrary', { defaultValue: 'your library' });
  },
  get discovery() {
    return i18nT('discover.explanation.sourceDiscovery', { defaultValue: 'discovery' });
  },
  get trending() {
    return i18nT('discover.explanation.sourceTrending', { defaultValue: "what's trending" });
  },
  get direct() {
    return i18nT('discover.explanation.sourceDirect', { defaultValue: 'similar artists' });
  },
  get genre() {
    return i18nT('discover.explanation.sourceGenre', { defaultValue: 'the genre' });
  },
  get owned() {
    return i18nT('discover.explanation.sourceOwned', { defaultValue: 'artists you own' });
  },
};

/** Where most of it came from, when the server says: 'More from your library'. */
export function sourceMixLine(explanation: Explanation | null | undefined): string {
  const mix = explanation?.source_mix;
  if (!mix) return '';
  let top = '';
  let share = 0;
  for (const [source, value] of Object.entries(mix)) {
    if (typeof value === 'number' && Number.isFinite(value) && value > share) {
      top = source;
      share = value;
    }
  }
  if (!top) return '';
  const label = SOURCE_LABEL[top] ?? top;
  return share >= 0.5
    ? i18nT('discover.explanation.moreFrom', {
        source: label,
        defaultValue: 'More from {{source}}',
      })
    : i18nT('discover.explanation.someFrom', {
        source: label,
        defaultValue: 'Some from {{source}}',
      });
}

// ── one song of a mix ───────────────────────────────────────────────────────

/** what put a song in the mix */
export interface SongWhy {
  kind:
    | 'seed'
    | 'similar'
    | 'further'
    | 'sound'
    | 'library'
    | 'discovery'
    | 'trending'
    | 'new_releases'
    | 'recent'
    | 'charts';
  /** the artist of yours it goes back to */
  to?: string;
}

/** why a song is in the mix, in a few words */
export function whyLine(why: SongWhy | undefined): string {
  switch (why?.kind) {
    case 'seed':
      return 'you picked them';
    case 'similar':
      return `like ${why.to}`;
    case 'further':
      return `around ${why.to}`;
    case 'sound':
      return 'sounds like your songs';
    case 'trending':
      return 'popular now';
    case 'new_releases':
      return 'just out';
    case 'recent':
      return 'you play them lately';
    case 'charts':
      return 'in the charts';
    default:
      return '';
  }
}

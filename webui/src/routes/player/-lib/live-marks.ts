/**
 * What the live tv guide draws from a guide feed's facts, kept in one place
 * so the grid, the preview and the details agree.
 *
 * - badges (#2693): LIVE, NEW, REPEAT, PREMIERE and HD / 4K, only from the
 *   feed's own marks. "On now" is the schedule's progress, never LIVE; a
 *   missing NEW never means REPEAT; an unknown mark draws nothing.
 * - category tones (#2694): a colour family from the feed's categories, the
 *   first category (in the feed's order) that names one, so several
 *   categories always land the same way.
 * - a station's text when it has no logo (#2691).
 * - the guide's filters over groups, genres and marks (#2695).
 */

import type { Channel } from './channels';
import type { GuideProgram, LiveFacts } from './schedule';

export type LiveBadge = 'live' | 'new' | 'repeat' | 'premiere' | 'hd' | 'uhd';

export const BADGE_LABEL: Record<LiveBadge, string> = {
  live: 'LIVE',
  new: 'NEW',
  repeat: 'REPEAT',
  premiere: 'PREMIERE',
  hd: 'HD',
  uhd: '4K',
};

/** what each badge means, for a screen reader and a hover */
export const BADGE_WORDS: Record<LiveBadge, string> = {
  live: 'Live broadcast',
  new: 'New episode',
  repeat: 'Repeat',
  premiere: 'Premiere',
  hd: 'High definition',
  uhd: '4K',
};

/** the feed's marks as badges, in a fixed order. a mark the title already
 *  says ("NFL Football (LIVE)") is left off so it isn't said twice */
export function liveBadges(facts: LiveFacts | undefined, title = ''): LiveBadge[] {
  if (!facts || facts.placeholder) return [];
  const out: LiveBadge[] = [];
  if (facts.live) out.push('live');
  if (facts.premiere) out.push('premiere');
  if (facts.isNew && !facts.premiere) out.push('new');
  if (facts.repeat && !facts.isNew && !facts.live) out.push('repeat');
  if (facts.quality === 'UHD') out.push('uhd');
  else if (facts.quality === 'HD') out.push('hd');
  const said = title.toUpperCase();
  return out.filter((b) => !new RegExp(`[([]\\s*${BADGE_LABEL[b]}\\s*[)\\]]`).test(said));
}

export type CategoryTone = 'sports' | 'movie' | 'kids' | 'news' | 'other';

export const TONE_LABEL: Record<CategoryTone, string> = {
  sports: 'Sports',
  movie: 'Movies',
  kids: 'Kids',
  news: 'News',
  other: 'Other',
};

const TONE_WORDS: [CategoryTone, RegExp][] = [
  [
    'sports',
    /\b(sports?|football|soccer|baseball|basketball|hockey|golf|tennis|racing|motorsports?|boxing|mma|wrestling|olympics?|nfl|nba|mlb|nhl|ncaa|cricket|rugby)\b/i,
  ],
  ['kids', /\b(kids?|children'?s?|family|animation|animated|cartoons?|preschool|educational)\b/i],
  ['news', /\b(news|newsmagazine|public affairs|politics|weather|business|talk)\b/i],
  ['movie', /\b(movies?|film|feature film|cinema)\b/i],
];

/** the colour family of an airing: the first of its categories, in the
 *  feed's order, that names one; 'other' when none does */
export function categoryTone(categories: readonly string[] | undefined): CategoryTone {
  for (const cat of categories ?? []) {
    for (const [tone, words] of TONE_WORDS) if (words.test(cat)) return tone;
  }
  return 'other';
}

/** a station with no logo: its call sign or a short name, readable */
export function stationText(name: string): string {
  const clean = name.replace(/\b(east|west|hd|sd|us)\b/gi, '').trim() || name;
  const first = clean.split(/\s+/)[0] ?? clean;
  return (first.length <= 6 ? first : clean.slice(0, 5)).toUpperCase();
}

/** the guide's filters on top of All / Favorites / ... (#2695) */
export interface LiveFilters {
  /** lineup groups: a channel in any of them (none: no group filter) */
  groups: string[];
  /** a feed category, any case (empty: any) */
  genre: string;
  /** marks every matching airing must have */
  marks: LiveBadge[];
}

export const NO_LIVE_FILTERS: LiveFilters = { groups: [], genre: '', marks: [] };

export function liveFiltersActive(f: LiveFilters): boolean {
  return f.groups.length > 0 || !!f.genre.trim() || f.marks.length > 0;
}

/** an airing matches the genre and mark filters */
export function airingMatches(p: GuideProgram, f: LiveFilters): boolean {
  const facts = p.live;
  if (!facts) return false;
  const genre = f.genre.trim().toLowerCase();
  if (genre && !facts.categories.some((c) => c.toLowerCase().includes(genre))) return false;
  if (f.marks.length) {
    const have = new Set(liveBadges(facts));
    // HD asked: 4K is HD too
    if (have.has('uhd')) have.add('hd');
    if (!f.marks.every((m) => have.has(m))) return false;
  }
  return true;
}

/**
 * a channel stays when it is in one of the picked groups (any) and, when a
 * genre or marks are asked for, something on it in the window matches them.
 * the group filter is the live lineup's: SoulSync's own channels have no
 * groups and drop out while one is set, as they do for genre and marks
 */
export function channelPassesLive(
  channel: Channel,
  programs: readonly GuideProgram[],
  f: LiveFilters,
): boolean {
  if (!liveFiltersActive(f)) return true;
  if (!channel.liveChannelId) return false;
  if (f.groups.length) {
    const mine = new Set((channel.groups ?? []).map((g) => g.toLowerCase()));
    if (!f.groups.some((g) => mine.has(g.toLowerCase()))) return false;
  }
  if (f.genre.trim() || f.marks.length) return programs.some((p) => airingMatches(p, f));
  return true;
}

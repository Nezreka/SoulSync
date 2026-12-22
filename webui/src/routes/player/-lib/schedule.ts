/**
 * the guide's schedules: what a channel is airing at any moment.
 *
 * a channel is a pool of real items with real runtimes. each day the pool is
 * shuffled with a seed made of the channel id and the date, then laid end to
 * end from local midnight. the same channel on the same day always airs the
 * same thing at the same minute, on every screen, with nothing stored.
 *
 * the day's run continues past midnight into the next day's grid only as far
 * as the last program ends; the next day starts its own run at its midnight.
 */

export interface GuideItem {
  /** stable id within the item type, e.g. a movie id or an episode id */
  key: string;
  title: string;
  subtitle?: string;
  seconds: number;
  /** for linking the program to its detail page */
  href?: string;
  /** artwork, if the item has any */
  art?: string | null;
  /**
   * its landscape picture, for a wide card (the home's live rows): an
   * episode's still, else its show's backdrop; a film's backdrop (#2819)
   */
  wide?: string | null;
  /** what it is: movie, episode, youtube, track */
  kind?: string;
  /** a live tv airing: what its guide feed says about it (#2692 #2693 #2694) */
  live?: LiveFacts;
}

/** what a live tv guide feed says about one airing */
export interface LiveFacts {
  description?: string | null;
  /** the feed's episode number, as it writes it (S2 E5, 2.5) */
  episode?: string | null;
  categories: string[];
  /** marked live by the feed (a live broadcast, not just "on now") */
  live: boolean;
  isNew: boolean;
  repeat: boolean;
  premiere: boolean;
  quality?: 'SD' | 'HD' | 'UHD' | null;
  rating?: string | null;
  /** no guide data for the channel: a stand-in block */
  placeholder?: boolean;
}

export interface GuideProgram extends GuideItem {
  /** epoch ms */
  start: number;
  end: number;
  /** a new episode or film airing in its premiere slot */
  premiere?: boolean;
}

/** something new, set to air at a fixed time (its premiere) */
export interface Premiere {
  item: GuideItem;
  /** epoch ms */
  at: number;
}

/** keeps a program long enough to see, and drops broken runtimes */
export const MIN_SECONDS = 60;
export const MAX_SECONDS = 6 * 60 * 60;

/** a small, fast, seedable hash (FNV-1a 32 bit) */
export function hashSeed(text: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

/** mulberry32: a deterministic 0..1 generator from a 32 bit seed */
export function seededRandom(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** fisher-yates with a seeded generator; never mutates the input */
export function seededShuffle<T>(items: readonly T[], seed: number): T[] {
  const out = items.slice();
  const rand = seededRandom(seed);
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(rand() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

// ── the guide's clock ───────────────────────────────────────────────────
//
// a channel's day starts at midnight and is seeded by the date. each device
// used its OWN midnight and its own date, so a phone in another timezone (or
// a server whose TZ isn't the house's) laid out a different guide from the
// tv in the living room. the server hands its clock out with the day's pool
// (core/player/guide_day.py clock()) and every day here is counted on it.
// what a device SHOWS is still its own local time for those instants.

export interface GuideClock {
  /** the server's zone by name ("America/Los_Angeles"), when it knows it */
  tz?: string | null;
  /** its offset from utc right now, in minutes: used when there is no name */
  offset_minutes?: number | null;
}

type Zone = { fmt: Intl.DateTimeFormat } | { offset: number } | null;
let guideZone: Zone = null;
let guideZoneKey = '';

/** the clock every day is counted on; null or nothing goes back to the device's */
export function setGuideClock(clock?: GuideClock | null): void {
  let next: Zone = null;
  let key = '';
  const tz = clock?.tz ? String(clock.tz) : '';
  if (tz) {
    try {
      next = {
        fmt: new Intl.DateTimeFormat('en-US', {
          timeZone: tz,
          hourCycle: 'h23',
          year: 'numeric',
          month: '2-digit',
          day: '2-digit',
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
        }),
      };
      key = tz;
    } catch {
      next = null; // a name this browser doesn't know: the offset below
    }
  }
  if (!next && typeof clock?.offset_minutes === 'number' && Number.isFinite(clock.offset_minutes)) {
    next = { offset: clock.offset_minutes };
    key = `utc${clock.offset_minutes}`;
  }
  guideZone = next;
  guideZoneKey = key;
}

interface Wall {
  y: number;
  m: number;
  d: number;
  h: number;
  mi: number;
  s: number;
}

/** the date and time on the guide's clock at an instant */
function wall(ms: number): Wall {
  const zone = guideZone;
  if (!zone) {
    const d = new Date(ms);
    return {
      y: d.getFullYear(),
      m: d.getMonth() + 1,
      d: d.getDate(),
      h: d.getHours(),
      mi: d.getMinutes(),
      s: d.getSeconds(),
    };
  }
  if ('offset' in zone) {
    const d = new Date(ms + zone.offset * 60_000);
    return {
      y: d.getUTCFullYear(),
      m: d.getUTCMonth() + 1,
      d: d.getUTCDate(),
      h: d.getUTCHours(),
      mi: d.getUTCMinutes(),
      s: d.getUTCSeconds(),
    };
  }
  const part: Record<string, number> = {};
  for (const p of zone.fmt.formatToParts(new Date(ms)))
    if (p.type !== 'literal') part[p.type] = Number(p.value);
  return {
    y: part.year,
    m: part.month,
    d: part.day,
    h: part.hour % 24,
    mi: part.minute,
    s: part.second,
  };
}

/** how far the guide's clock is ahead of utc at an instant, in ms */
function offsetAt(ms: number): number {
  const w = wall(ms);
  return Date.UTC(w.y, w.m - 1, w.d, w.h, w.mi, w.s) - Math.floor(ms / 1000) * 1000;
}

/** yyyy-mm-dd on the guide's clock: the day part of the seed */
export function dayKey(date: Date): string {
  const w = wall(date.getTime());
  return `${w.y}-${String(w.m).padStart(2, '0')}-${String(w.d).padStart(2, '0')}`;
}

/** midnight on the guide's clock, at or before an instant */
export function startOfLocalDay(ms: number): number {
  if (!guideZone) {
    const d = new Date(ms);
    d.setHours(0, 0, 0, 0);
    return d.getTime();
  }
  const w = wall(ms);
  const midnight = Date.UTC(w.y, w.m - 1, w.d);
  // the offset at midnight can differ from the one now (a clock change in
  // between): take the guess's own offset and settle on it
  const guess = midnight - offsetAt(ms);
  return midnight - offsetAt(guess);
}

/**
 * a seeded random order drawn lazily: forward fisher-yates over a virtual
 * array (only the swapped slots are stored), so taking the 30 movies a day
 * needs costs 30 steps, not a shuffle of all 9,000.
 */
export function* seededOrder<T>(items: readonly T[], seed: number): Generator<T> {
  const n = items.length;
  const rand = seededRandom(seed);
  const swapped = new Map<number, number>();
  for (let i = 0; i < n; i++) {
    const j = i + Math.floor(rand() * (n - i));
    const atJ = swapped.get(j) ?? j;
    swapped.set(j, swapped.get(i) ?? i);
    yield items[atJ];
  }
}

const airableCache = new WeakMap<readonly GuideItem[], GuideItem[]>();

export function airable(items: readonly GuideItem[]): GuideItem[] {
  const hit = airableCache.get(items);
  if (hit) return hit;
  const out = airableUncached(items);
  airableCache.set(items, out);
  return out;
}

function airableUncached(items: readonly GuideItem[]): GuideItem[] {
  return items
    .filter((item) => Number.isFinite(item.seconds) && item.seconds >= MIN_SECONDS)
    .map((item) => (item.seconds > MAX_SECONDS ? { ...item, seconds: MAX_SECONDS } : item));
}

export interface CommercialSpot {
  id: string;
  title: string;
  era: string;
  year?: number | null;
  duration_seconds: number;
}

export interface CommercialScheduleConfig {
  enabled: boolean;
  era: string;
  mode: string;
  clips: readonly CommercialSpot[];
  /** stable cache key (e.g. "1:auto:cable:18:arc-...") */
  key: string;
}

export interface ScheduleOptions {
  /**
   * keep the pool's own order instead of shuffling (a show channel airs its
   * episodes in order, picking up where yesterday left off).
   */
  ordered?: boolean;
  /**
   * what this profile has seen (item keys, "movie:12"): the unseen air
   * first each time round, and an in-order channel starts today at the
   * first one not seen. seenKey names that set, so a day is redone only
   * when it changes
   */
  seen?: ReadonlySet<string>;
  seenKey?: string;
  /**
   * a channel of movies and tv keeps to the clock: episodes by day, films
   * in the evening (6pm to 2am), the way a channel is programmed
   */
  daypart?: boolean;
  /** today's local midnight: where an in-order channel's "next unseen" starts from */
  today?: number;
  /**
   * episodes of a show air in blocks this long, in order (2: two back to
   * back), the way a channel runs a show, instead of one episode of
   * something, then one of something else
   */
  blocks?: number;
  /**
   * cable/satellite-style show rotation: every show on the channel gets an
   * equal turn in each round (instead of long-running shows dominating by
   * episode count) and the same show never airs back-to-back when >= 2 shows
   * are in the pool.
   */
  rotateShows?: boolean;
  /** what's new on this channel and when it airs; premiereKey names them */
  premieres?: readonly Premiere[];
  premiereKey?: string;
  /** server-wide shared deterministic retro commercial breaks */
  commercials?: CommercialScheduleConfig;
  /**
   * a made channel with picks: how often each group airs (rotationGroup:
   * its show, the films together, its YouTube channel). 3 more, 2 normal,
   * 1 less; a group not named is normal. replaces the plain show rotation
   */
  weights?: Readonly<Record<string, number>>;
}

/**
 * a round's turns with no group twice running (and not the round's first
 * after the last one's): a clash moves to the first place whose neighbours
 * are both something else; kept where it is when there is none
 */
export function spreadTurns(order: readonly string[], last: string | null): string[] {
  const out = [...order];
  let i = 0;
  let guard = out.length * out.length + 1;
  while (i < out.length && guard > 0) {
    guard -= 1;
    const prev = i > 0 ? out[i - 1] : last;
    if (out[i] !== prev) {
      i += 1;
      continue;
    }
    const [x] = out.splice(i, 1);
    let spot = -1;
    for (let k = 0; k <= out.length; k++) {
      const before = k > 0 ? out[k - 1] : last;
      const after = k < out.length ? out[k] : null;
      if (before !== x && after !== x) {
        spot = k;
        break;
      }
    }
    if (spot < 0) {
      out.splice(i, 0, x);
      i += 1;
    } else {
      out.splice(spot, 0, x);
      i = 0;
    }
  }
  return out;
}

/** the group an item takes turns as on a channel with picks */
export function rotationGroup(item: GuideItem): string {
  if (item.kind === 'episode') return item.href || item.title || '';
  if (item.kind === 'movie') return '__movies__';
  if (item.kind === 'youtube') return 'yt:' + (item.href ?? '').split('?')[0];
  return '__other__';
}

/** evening, film time: 6pm to 2am */
export function filmHour(at: number): boolean {
  const h = wall(at).h;
  return h >= 18 || h < 2;
}

/**
 * one day of a channel, from local midnight until the pool runs past the
 * end of the day. an ordered pool continues from a day-based offset so an
 * episodic channel moves forward through the run day by day.
 */
const dayCache = new WeakMap<readonly GuideItem[], Map<string, GuideProgram[]>>();

/** a channel's day, computed once per pool: browsing or the half hour ticking reuses it */
export function scheduleDay(
  channelId: string,
  pool: readonly GuideItem[],
  day: Date,
  options: ScheduleOptions = {},
): GuideProgram[] {
  const key = `${guideZoneKey}|${channelId}|${startOfLocalDay(day.getTime())}|${options.ordered ? 1 : 0}|${
    options.daypart ? 1 : 0
  }|${options.seenKey ?? ''}|${options.today ?? ''}|${options.blocks ?? 1}|${
    options.rotateShows ? 1 : 0
  }|${options.premiereKey ?? ''}|${options.commercials?.key ?? ''}|${
    options.weights ? JSON.stringify(options.weights) : ''
  }`;
  let days = dayCache.get(pool);
  if (!days) {
    days = new Map();
    dayCache.set(pool, days);
  }
  const hit = days.get(key);
  if (hit) return hit;
  const out = scheduleDayUncached(channelId, pool, day, options);
  if (days.size > 64) days.clear();
  days.set(key, out);
  return out;
}

function scheduleDayUncached(
  channelId: string,
  pool: readonly GuideItem[],
  day: Date,
  options: ScheduleOptions,
): GuideProgram[] {
  const items = airable(pool);
  if (!items.length) return [];
  const dayStart = startOfLocalDay(day.getTime());
  // the next local midnight, not +24h: a fall-back day is 25 hours, a spring one 23
  const dayEnd = startOfLocalDay(dayStart + 36 * 60 * 60 * 1000);
  const dayStamp = dayKey(new Date(dayStart));
  const seed = hashSeed(`${channelId}|${dayStamp}`);

  const comm = options.commercials;
  const commClips = comm?.enabled && comm.clips.length ? comm.clips : null;
  let contentSinceBreakSec = 0;
  let lastBreakIds = new Set<string>();

  const inferChannelEra = (cid: string): string => {
    const low = cid.toLowerCase();
    if (low.includes('1970') || low.includes('70s')) return '70s';
    if (low.includes('1980') || low.includes('80s')) return '80s';
    if (low.includes('1990') || low.includes('90s')) return '90s';
    if (low.includes('2000') || low.includes('00s')) return '2000s';
    if (low.includes('kid') || low.includes('animat') || low.includes('family')) return 'kids';
    if (low.includes('horror') || low.includes('late') || low.includes('thriller')) return 'horror';
    return 'mix';
  };
  const eraForYear = (y: number | null): string | null => {
    if (y == null) return null;
    if (y >= 1970 && y <= 1979) return '70s';
    if (y >= 1980 && y <= 1989) return '80s';
    if (y >= 1990 && y <= 1999) return '90s';
    if (y >= 2000 && y <= 2011) return '2000s';
    return null;
  };
  const placeCommercialBreak = (afterItem: GuideItem) => {
    if (!commClips || !comm || cursor >= dayEnd) return;
    const ym = /\b(19[5-9]\d|20[0-2]\d)\b/.exec(`${afterItem.subtitle ?? ''} ${afterItem.title}`);
    const itemYear = ym ? Number(ym[1]) : null;
    const yearEra = comm.era === 'auto' ? eraForYear(itemYear) : null;
    const targetEra = yearEra ?? (comm.era === 'auto' ? inferChannelEra(channelId) : comm.era);
    const brkSeed = hashSeed(`${channelId}|${dayStamp}|brk|${cursor}`);

    const closeYear =
      comm.era === 'auto' && itemYear != null && yearEra != null
        ? commClips.filter((c) => c.year != null && Math.abs(c.year - itemYear) <= 4)
        : [];
    const exactEra = commClips.filter((c) => c.era === targetEra);

    const tiers = [closeYear, exactEra, commClips];
    const ordered: CommercialSpot[] = [];
    const seenIds = new Set<string>();
    for (let ti = 0; ti < tiers.length; ti++) {
      const shuf = seededShuffle(tiers[ti], (brkSeed + ti * 7919) >>> 0);
      for (const c of shuf) {
        if (!seenIds.has(c.id)) {
          seenIds.add(c.id);
          ordered.push(c);
        }
      }
    }
    const freshFirst = [
      ...ordered.filter((c) => !lastBreakIds.has(c.id)),
      ...ordered.filter((c) => lastBreakIds.has(c.id)),
    ];
    const targetCount = comm.mode === 'short' ? 2 : 3;
    const budget = comm.mode === 'short' ? 65 : 120;
    const chosen: CommercialSpot[] = [];
    let usedSec = 0;
    for (const c of freshFirst) {
      if (chosen.length >= targetCount) break;
      const dur = Math.max(10, Math.min(95, c.duration_seconds || 30));
      if (chosen.length > 0 && usedSec + dur > budget) continue;
      chosen.push(c);
      usedSec += dur;
    }
    if (!chosen.length) return;
    lastBreakIds = new Set(chosen.map((c) => c.id));
    for (const c of chosen) {
      if (cursor >= dayEnd) break;
      const dur = Math.max(10, Math.min(95, c.duration_seconds || 30));
      const cEnd = cursor + dur * 1000;
      out.push({
        key: `commercial:${c.id}`,
        kind: 'commercial',
        title: c.title,
        subtitle: 'Commercial Break',
        seconds: dur,
        start: cursor,
        end: cEnd,
      });
      cursor = cEnd;
    }
  };

  const out: GuideProgram[] = [];
  let cursor = dayStart;
  // premieres hold their slot: what's on before one is cut at it, and two
  // at the same time air back to back
  const premieres = (options.premieres ?? [])
    .filter((p) => p.at >= dayStart && p.at < dayEnd && p.item.seconds >= MIN_SECONDS)
    .sort((a, b) => a.at - b.at);
  let nextPremiere = 0;
  const premiereNow = () => {
    while (nextPremiere < premieres.length && premieres[nextPremiere].at <= cursor) {
      const p = premieres[nextPremiere++];
      const seconds = Math.min(p.item.seconds, MAX_SECONDS);
      out.push({ ...p.item, seconds, start: cursor, end: cursor + seconds * 1000, premiere: true });
      cursor += seconds * 1000;
    }
  };
  const place = (item: GuideItem) => {
    premiereNow();
    if (cursor >= dayEnd) return;
    let end = cursor + item.seconds * 1000;
    const due = premieres[nextPremiere];
    if (due && due.at < end) end = due.at; // cut at the premiere
    if (end - cursor >= MIN_SECONDS * 1000) out.push({ ...item, start: cursor, end });
    const airedSec = Math.max(0, Math.round((end - cursor) / 1000));
    cursor = Math.max(cursor, end);
    if (commClips && airedSec > 0) {
      contentSinceBreakSec += airedSec;
      if (contentSinceBreakSec >= 300) {
        placeCommercialBreak(item);
        contentSinceBreakSec = 0;
      }
    }
    premiereNow();
  };
  // episodes run in blocks of this many, in order (the pool keeps each show's sample in airing order)
  const block = Math.max(1, Math.floor(options.blocks ?? 1));
  // blocks: a drawn episode stands for its show; the show's next episodes
  // not yet aired this time round go on, in order (the unseen first), so a
  // show runs in proper back to back blocks. nothing airs twice in a round.
  const aired = new Set<string>();
  const distinct = new Set(items.map((x) => x.key)).size;
  const episodesOf = new Map<string, GuideItem[]>();
  if (block > 1 && !options.ordered)
    for (const item of items)
      if (item.kind === 'episode' && item.href) {
        const list = episodesOf.get(item.href);
        if (list) list.push(item);
        else episodesOf.set(item.href, [item]);
      }
  const nextOf = (href: string): GuideItem | null => {
    const list = episodesOf.get(href) ?? [];
    const open = list.filter((x) => !aired.has(x.key));
    return open.find((x) => !options.seen?.has(x.key)) ?? open[0] ?? null;
  };
  const push = (item: GuideItem) => {
    if (block <= 1) {
      place(item);
      return;
    }
    // every push airs something: the caller loops until the day is full, so
    // a push that placed nothing would spin forever (it froze the tab)
    if (aired.size >= distinct) aired.clear();
    const show = item.kind === 'episode' && item.href ? item.href : null;
    let first: GuideItem =
      (show ? nextOf(show) : aired.has(item.key) ? null : item) ??
      // that show has had its turn this round: whatever hasn't, so nothing repeats early
      items.find((x) => !aired.has(x.key)) ??
      item;
    place(first);
    aired.add(first.key);
    for (let i = 1; i < block && show && cursor < dayEnd; i++) {
      const list = episodesOf.get(show)!;
      const after = list[list.indexOf(first) + 1];
      if (!after || aired.has(after.key)) break;
      place(after);
      aired.add(after.key);
      first = after;
    }
  };

  const seen = options.seen;
  if (options.ordered) {
    // days since the epoch in local time, so tomorrow starts further along
    const dayIndex = Math.round(dayStart / 86400000);
    let index = (hashSeed(channelId) + dayIndex * 7) % items.length;
    // knowing what you've seen: today starts at the first one you haven't,
    // and each day after carries on from where the day before ran out
    const firstUnseen =
      seen && options.today != null ? items.findIndex((x) => !seen.has(x.key)) : -1;
    if (firstUnseen >= 0) {
      const avg = items.reduce((n, x) => n + x.seconds, 0) / items.length;
      const perDay = Math.max(1, Math.round(86400 / avg));
      const todayIndex = Math.round(options.today! / 86400000);
      index =
        (((firstUnseen + (dayIndex - todayIndex) * perDay) % items.length) + items.length) %
        items.length;
    }
    while (cursor < dayEnd) {
      push(items[index]);
      index = (index + 1) % items.length;
    }
    return out;
  }

  // a draw: the unseen first, then what you've seen; each lap a fresh order
  // so repeats don't line up
  const lapOrder = (pool: readonly GuideItem[], lapSeed: number) => {
    if (!seen) return seededOrder(pool, lapSeed);
    const fresh = pool.filter((x) => !seen.has(x.key));
    const old = pool.filter((x) => seen.has(x.key));
    return (function* () {
      yield* seededOrder(fresh, lapSeed);
      yield* seededOrder(old, lapSeed + 7919);
    })();
  };
  const draw = (pool: readonly GuideItem[], salt: number) => {
    let lap = 0;
    let order = lapOrder(pool, seed + salt);
    return () => {
      for (let tries = 0; tries < 2; tries++) {
        const next = order.next();
        if (!next.done) return next.value;
        lap += 1;
        order = lapOrder(pool, seed + salt + lap);
      }
      return null;
    };
  };

  // Cable/satellite-style show rotation: group episodes by show so a 200-episode
  // show doesn't drown out a 10-episode show, and never repeat the same show
  // back-to-back when >= 2 shows are on the channel.
  const drawRotatedShows = (pool: readonly GuideItem[], salt: number) => {
    const byShow = new Map<string, GuideItem[]>();
    const nonEpisodes: GuideItem[] = [];
    for (const item of pool) {
      const showKey = item.kind === 'episode' ? item.href || item.title : null;
      if (showKey) {
        const list = byShow.get(showKey);
        if (list) list.push(item);
        else byShow.set(showKey, [item]);
      } else {
        nonEpisodes.push(item);
      }
    }
    const showKeys = [...byShow.keys()];
    if (showKeys.length < 2) return draw(pool, salt);

    // Order each show's episodes: unseen first, then seen, starting from a daily offset
    const queues = new Map<string, { list: GuideItem[]; idx: number }>();
    for (const sk of showKeys) {
      const eps = byShow.get(sk)!;
      const ordered = seen
        ? [...eps.filter((x) => !seen.has(x.key)), ...eps.filter((x) => seen.has(x.key))]
        : eps;
      const startOffset = seen
        ? 0
        : hashSeed(`${channelId}|${sk}|${dayKey(new Date(dayStart))}`) % ordered.length;
      queues.set(sk, { list: ordered, idx: startOffset });
    }
    // Mix any non-episode items (e.g. YouTube) in as their own bucket if present
    if (nonEpisodes.length) {
      const shuffled = seededShuffle(nonEpisodes, seed + salt + 31337);
      queues.set('__other__', { list: shuffled, idx: 0 });
      showKeys.push('__other__');
    }

    let round = 0;
    let roundOrder = seededShuffle(showKeys, seed + salt);
    let pos = 0;
    let lastShow: string | null = null;
    return () => {
      if (pos >= roundOrder.length) {
        round += 1;
        roundOrder = seededShuffle(showKeys, seed + salt + round * 997);
        // Prevent back-to-back repeat across round boundary
        if (roundOrder.length > 1 && roundOrder[0] === lastShow) {
          [roundOrder[0], roundOrder[1]] = [roundOrder[1], roundOrder[0]];
        }
        pos = 0;
      }
      const sk = roundOrder[pos++];
      lastShow = sk;
      const q = queues.get(sk)!;
      const item = q.list[q.idx % q.list.length];
      q.idx = (q.idx + 1) % q.list.length;
      return item;
    };
  };

  // a made channel with picks: every show, the films together and each
  // YouTube channel take turns; how often is turns a round (more four,
  // normal two, less one), never the same group twice running where it can
  const drawWeighted = (
    pool: readonly GuideItem[],
    salt: number,
    weights: Readonly<Record<string, number>>,
  ) => {
    const groups = new Map<string, GuideItem[]>();
    for (const item of pool) {
      const gk = rotationGroup(item);
      const list = groups.get(gk);
      if (list) list.push(item);
      else groups.set(gk, [item]);
    }
    const keys = [...groups.keys()];
    if (keys.length < 2) return draw(pool, salt);
    const queues = new Map<string, { list: GuideItem[]; idx: number }>();
    for (const gk of keys) {
      const members = groups.get(gk)!;
      let ordered: GuideItem[];
      let start = 0;
      if (members[0].kind === 'episode') {
        ordered = seen
          ? [...members.filter((x) => !seen.has(x.key)), ...members.filter((x) => seen.has(x.key))]
          : members;
        start = seen
          ? 0
          : hashSeed(`${channelId}|${gk}|${dayKey(new Date(dayStart))}`) % ordered.length;
      } else {
        const mixed = seededShuffle(members, seed + salt + 31337 + (hashSeed(gk) % 1000));
        ordered = seen
          ? [...mixed.filter((x) => !seen.has(x.key)), ...mixed.filter((x) => seen.has(x.key))]
          : mixed;
      }
      queues.set(gk, { list: ordered, idx: start });
    }
    const turns = (gk: string) => {
      const w = weights[gk] ?? 2;
      return w >= 3 ? 4 : w === 2 ? 2 : 1;
    };
    const slots = keys.flatMap((gk) => Array<string>(turns(gk)).fill(gk));
    const roundOrder = (rnd: number, last: string | null) => {
      return spreadTurns(seededShuffle(slots, seed + salt + rnd * 997), last);
    };
    let round = 0;
    let order = roundOrder(0, null);
    let pos = 0;
    let last: string | null = null;
    return () => {
      if (pos >= order.length) {
        round += 1;
        order = roundOrder(round, last);
        pos = 0;
      }
      const gk = order[pos++];
      last = gk;
      const q = queues.get(gk)!;
      const item = q.list[q.idx % q.list.length];
      q.idx = (q.idx + 1) % q.list.length;
      return item;
    };
  };
  const weights = options.weights;
  const rotate = (pool: readonly GuideItem[], salt: number) =>
    weights
      ? drawWeighted(pool, salt, weights)
      : options.rotateShows
        ? drawRotatedShows(pool, salt)
        : draw(pool, salt);

  const films = options.daypart ? items.filter((x) => x.kind === 'movie') : [];
  const shows = options.daypart ? items.filter((x) => x.kind !== 'movie') : [];
  if (films.length && shows.length) {
    // a mixed channel keeps to the clock: films in the evening, episodes by day
    const film = draw(films, 1);
    const show = rotate(shows, 2);
    while (cursor < dayEnd) {
      const next = filmHour(cursor) ? film() : show();
      if (!next) break;
      push(next);
    }
    return out;
  }

  const next = rotate(items, 0);
  while (cursor < dayEnd) {
    const item = next();
    if (!item) break;
    push(item);
  }
  return out;
}

/**
 * the programs overlapping [from, to): yesterday's run can still be airing
 * after midnight, so the window looks at the day before too.
 */
export function programsInWindow(
  channelId: string,
  pool: readonly GuideItem[],
  from: number,
  to: number,
  options: ScheduleOptions = {},
): GuideProgram[] {
  if (to <= from) return [];
  const out: GuideProgram[] = [];
  let dayStart = startOfLocalDay(from) - 24 * 60 * 60 * 1000;
  while (dayStart < to) {
    const programs = scheduleDay(channelId, pool, new Date(dayStart), options);
    const nextDay = startOfLocalDay(dayStart + 36 * 60 * 60 * 1000);
    for (const program of programs) {
      // a run that spills past midnight is cut where the next day's run starts
      const end = Math.min(program.end, nextDay);
      if (program.start >= nextDay) break;
      if (end > from && program.start < to) out.push({ ...program, end });
    }
    dayStart = nextDay;
  }
  return out;
}

/** what is on right now, and how far into it */
export function nowAiring(
  channelId: string,
  pool: readonly GuideItem[],
  now: number,
  options: ScheduleOptions = {},
): { program: GuideProgram; offsetSeconds: number } | null {
  const programs = programsInWindow(channelId, pool, now, now + 1, options);
  const program = programs.find((p) => p.start <= now && p.end > now);
  if (!program) return null;
  return { program, offsetSeconds: Math.floor((now - program.start) / 1000) };
}

export interface GuideBlock {
  start: number;
  end: number;
  items: GuideProgram[];
}

/**
 * songs are three minutes; a grid cell that small says nothing. music
 * channels air in blocks: consecutive songs gathered until the block is at
 * least ``minSeconds`` long, so a row reads like radio (a half-hour set) and
 * a block opens into its track list.
 */
export function mergeIntoBlocks(
  programs: readonly GuideProgram[],
  minSeconds = 1800,
): GuideBlock[] {
  const out: GuideBlock[] = [];
  let current: GuideBlock | null = null;
  for (const p of programs) {
    if (!current || current.end !== p.start || current.end - current.start >= minSeconds * 1000) {
      current = { start: p.start, end: p.end, items: [p] };
      out.push(current);
    } else {
      current.items.push(p);
      current.end = p.end;
    }
  }
  return out;
}

/** "Drake, SZA and 9 more" for a block's cell */
export function blockArtists(block: GuideBlock, show = 2): string {
  const names: string[] = [];
  for (const item of block.items) {
    const n = item.subtitle?.trim();
    if (n && !names.includes(n)) names.push(n);
  }
  if (names.length <= show) return names.join(', ');
  return `${names.slice(0, show).join(', ')} and ${names.length - show} more`;
}

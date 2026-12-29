/**
 * the room jukebox (chat.js renderJukebox / _jbxWatchdog / _jbxAutoQueue),
 * the parts with no page in them. the queue, votes and what's playing are
 * chat-protocol.js's reduceJukebox, a fold every client runs over the same
 * bus; these are the rules around it: how long a track has played on OUR
 * clock, when the room's DJ moves it on, and what auto-DJ searches from.
 */

import { t as i18nT } from '@/i18n';

export interface JbxTrack {
  id: string;
  ti: string;
  /** seconds, when known (a pasted link's oEmbed has none) */
  d: number | null;
  by: string;
  /** publisher's wall clock, unix seconds, when it started */
  at?: number | null;
  /** queued by the auto-DJ, and why ("similar to X") */
  auto?: boolean;
  why?: string;
  votes?: number;
}

export interface JbxState {
  queue: JbxTrack[];
  now: JbxTrack | null;
  tally: { counts: Record<string, number>; winner: string | null; total: number };
  skips: number;
  history: JbxTrack[];
  radio: boolean;
}

export const EMPTY_JBX: JbxState = {
  queue: [],
  now: null,
  tally: { counts: {}, winner: null, total: 0 },
  skips: 0,
  history: [],
  radio: false,
};

/**
 * when WE saw a track start. the DJ's `at` is its wall clock, and a client
 * whose clock ran minutes fast read every track as long over (and, as DJ,
 * raced the queue), so `at` is only trusted for a track already playing
 * when we arrived.
 */
export interface NowSeen {
  id: string;
  localStart: number;
  base: number;
}

export function noteNow(seen: NowSeen | null, now: JbxTrack | null, nowMs: number): NowSeen | null {
  if (!now) return null;
  if (seen && seen.id === now.id) return seen;
  let base = 0;
  if (!seen && typeof now.at === 'number') {
    const d = Math.floor(nowMs / 1000 - now.at);
    if (d > 0 && d < 86400) base = d;
  }
  return { id: now.id, localStart: nowMs, base };
}

/** seconds into the track, or null when we can't say */
export function elapsedOf(
  now: JbxTrack | null,
  seen: NowSeen | null,
  nowMs: number,
): number | null {
  if (!now) return null;
  if (seen && seen.id === now.id) return seen.base + Math.floor((nowMs - seen.localStart) / 1000);
  if (typeof now.at !== 'number') return null;
  const d = Math.floor(nowMs / 1000 - now.at);
  return d >= 0 && d < 86400 ? d : null;
}

/** a majority of who's tuned in; one when nobody is */
export function skipNeeded(tuned: number): number {
  return Math.max(1, Math.ceil(tuned / 2));
}

/**
 * one watchdog tick (every client in the room runs it): should we ask
 * auto-DJ for a track, and should we move the room to the next one? the DJ
 * moves it at once; anyone else only after the queue has waited 45s with
 * nobody moving it (the DJ left). a double move converges: latest wins.
 */
export function watchdogStep(o: {
  st: JbxState;
  elapsed: number | null;
  effDuration: number | null;
  playerEnded: boolean;
  needed: number;
  isDj: boolean;
  hasListeners: boolean;
  starvedAt: number;
  nowMs: number;
}): { autoQueue: boolean; advance: boolean; starvedAt: number } {
  const { st, elapsed, effDuration: effD } = o;
  const skipped = !!st.now && st.skips >= o.needed;
  const stale =
    !st.now ||
    o.playerEnded ||
    skipped ||
    (!!effD && elapsed !== null && elapsed > effD + 8) ||
    // nobody tuned in and no length known: a 15 minute cap
    (!effD && elapsed !== null && elapsed > 900);
  // auto-DJ only refills for an audience: an unwatched room never spins up music
  const autoQueue = !st.queue.length && st.radio && o.isDj && o.hasListeners;
  if (!st.queue.length || !stale) return { autoQueue, advance: false, starvedAt: 0 };
  if (o.isDj) return { autoQueue, advance: true, starvedAt: 0 };
  if (!o.starvedAt) return { autoQueue, advance: false, starvedAt: o.nowMs };
  if (o.nowMs - o.starvedAt > 45_000) return { autoQueue, advance: true, starvedAt: 0 };
  return { autoQueue, advance: false, starvedAt: o.starvedAt };
}

/** what auto-DJ steers away from: ids just heard, and their titles and artists */
export function radioAvoid(st: JbxState): { ids: Set<string>; text: string[] } {
  const ids = new Set<string>();
  const titles: string[] = [];
  for (const t of [st.now, ...st.history]) {
    if (!t) continue;
    ids.add(t.id);
    if (t.ti) titles.push(t.ti);
  }
  const artists = titles.map((t) => {
    const i = t.indexOf(' - ');
    return i > 0 ? t.slice(0, i) : '';
  });
  return { ids, text: [...titles, ...artists].filter(Boolean).slice(0, 80) };
}

/** a title without its (Official Video) noise, to search for neighbours */
export function fallbackQuery(title: string): string {
  return title
    .replace(/[([][^)\]]*[)\]]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 150);
}

/** what the panel says with nothing playing */
export function idleMessage(st: JbxState): string {
  if (st.queue.length) {
    return i18nT('chat.jukebox.idleWaiting', { defaultValue: 'Waiting for the next track…' });
  }
  if (st.radio && !st.history.length) {
    return i18nT('chat.jukebox.idleRadio', {
      defaultValue:
        'Auto-DJ is on, but it needs a starting point: add one song and it takes over from there.',
    });
  }
  return i18nT('chat.jukebox.idleEmpty', {
    defaultValue: 'Nothing playing. Add a song above and get the room voting.',
  });
}

export function fmtSecs(s: number | null): string {
  if (s === null || Number.isNaN(s)) return '';
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${r < 10 ? '0' : ''}${r}`;
}

export function fmtViews(n: number | undefined): string {
  const v = Number(n) || 0;
  if (v >= 1e9) return `${(v / 1e9).toFixed(1)}B`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return v ? String(v) : '';
}

/** ids are [A-Za-z0-9_-] by the fold's own check, so the url is safe by shape */
export function jbxThumb(id: string): string {
  return `https://i.ytimg.com/vi/${id}/mqdefault.jpg`;
}

export interface JbxResult {
  id: string;
  title?: string;
  channel?: string;
  duration?: number;
  views?: number;
}

/** a pick as the jbx.sub event (title capped like the fold caps it) */
export function subEvent(r: JbxResult, auto?: { why?: string }): Record<string, unknown> {
  const p: Record<string, unknown> = {
    k: 'jbx.sub',
    id: r.id,
    ti: String(r.title ?? '').slice(0, 120),
  };
  if (r.duration) p.d = r.duration;
  if (auto) {
    p.a = 1;
    if (auto.why) p.w = auto.why.slice(0, 60);
  }
  return p;
}

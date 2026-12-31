/**
 * Watch Together (chat.js renderWatch / _watchSync / _watchNominate), the
 * parts with no page in them. the ballot and the party clock are
 * chat-protocol.js's reduceWatch, one fold every client runs; ownership is
 * the one personal part: each SoulSync asks its OWN video library whether it
 * has the title, and plays its own copy, steered to the room's position.
 */
import { t as i18nT } from '@/i18n';

export interface WatchEntry {
  key: string;
  id: string;
  kd: 'm' | 't';
  s?: number;
  e?: number;
  ti: string;
  y: string;
  /** a TMDB poster off the bus: hostile, shown only when https */
  po: string;
  by: string;
  votes?: number;
}

export interface WatchNow extends WatchEntry {
  at: number;
  paused: boolean;
  basisAt: number;
  offsetMs: number;
}

export interface WatchState {
  noms: WatchEntry[];
  now: WatchNow | null;
  tally: { total: number; counts?: Record<string, number> };
  history: { key: string; ti: string; by: string }[];
}

export const EMPTY_WATCH: WatchState = { noms: [], now: null, tally: { total: 0 }, history: [] };

/** what a showing is called: title, year, SxE for an episode */
export function watchLabel(e: Pick<WatchEntry, 'ti' | 'id' | 'y' | 'kd' | 's' | 'e'>): {
  title: string;
  year: string;
  episode: string;
} {
  return {
    title: e.ti || `#${e.id}`,
    year: e.y || '',
    episode: e.kd === 't' ? `S${e.s}E${e.e}` : '',
  };
}

/**
 * a poster: OUR library's art first (the bus never carries a library row's
 * artwork, which can be a tokened Plex or Jellyfin url), then an https TMDB
 * one off the bus, never a path from the wire
 */
export function posterSrc(
  e: Pick<WatchEntry, 'key' | 'po'>,
  art: Readonly<Record<string, string>>,
): string | null {
  const mine = art[e.key];
  if (mine) return mine;
  return e.po && /^https:\/\//.test(e.po) ? e.po : null;
}

function where(e: Pick<WatchEntry, 'kd' | 'id' | 's' | 'e'>): URLSearchParams {
  const p = new URLSearchParams({ kd: e.kd, id: e.id });
  if (e.kd === 't') {
    p.set('s', String(e.s));
    p.set('e', String(e.e));
  }
  return p;
}

/** our own copy, relayed by our server */
export function streamUrl(e: Pick<WatchEntry, 'kd' | 'id' | 's' | 'e'>): string {
  return `/api/video/watch/stream?${where(e).toString()}`;
}

export function playableQuery(e: Pick<WatchEntry, 'kd' | 'id' | 's' | 'e'>): URLSearchParams {
  return where(e);
}

/** the titles our library hasn't answered for yet */
export function ownedNeeded(
  st: WatchState,
  owned: Readonly<Record<string, boolean>>,
): WatchEntry[] {
  return [...st.noms, ...(st.now ? [st.now] : [])].filter((e) => !(e.key in owned));
}

export function ownedItems(need: readonly WatchEntry[]): Record<string, unknown>[] {
  return need.map((e) =>
    e.kd === 't' ? { kd: 't', id: e.id, s: e.s, e: e.e } : { kd: 'm', id: e.id },
  );
}

export interface LibraryResult {
  kind: 'movie' | 'show';
  tmdb_id: number | string;
  title: string;
  year?: number | string | null;
  rating?: number | null;
  art?: string | null;
  /** a TMDB CDN poster the server vetted: the only art that may ride the bus */
  po?: string | null;
  owned_count?: number | null;
  episode_count?: number | null;
}

/**
 * a library pick as watch.nom, and the key the fold will file it under (only
 * to know what to wait for: the fold's own key is the truth)
 */
export function nominateEvent(
  r: LibraryResult,
  ep?: { s: number; e: number },
): { p: Record<string, unknown>; key: string } {
  const id = String(r.tmdb_id);
  const p: Record<string, unknown> = {
    k: 'watch.nom',
    id,
    kd: ep ? 't' : 'm',
    ti: String(r.title ?? '').slice(0, 120),
  };
  if (r.year) p.y = String(r.year).slice(0, 4);
  // never a library url: those can carry a server token into a public room
  if (r.po && /^https:\/\/image\.tmdb\.org\//.test(r.po)) p.po = r.po.slice(0, 200);
  if (ep) {
    p.s = ep.s;
    p.e = ep.e;
  }
  return { p, key: ep ? `t:${id}:${ep.s}x${ep.e}` : `m:${id}` };
}

/** a season or episode number someone typed, or null */
export function episodeNumber(raw: string, max: number): number | null {
  const n = Number.parseInt(raw, 10);
  return Number.isInteger(n) && n >= 0 && n <= max ? n : null;
}

/** the party's position in ms at stream time nowMs (chat-protocol.js watchPosition) */
export function watchPosition(now: WatchNow | null, nowMs: number): number | null {
  if (!now) return null;
  if (now.paused) return now.offsetMs;
  return now.offsetMs + Math.max(0, nowMs - now.basisAt);
}

/**
 * steer our player to the room: play or pause with the party, and seek only
 * past 2s of drift (seeking every tick stutters; nobody notices a second).
 * nothing about our player is ever sent: scrubbing our copy moves only us.
 */
export function driftFix(o: {
  wantMs: number;
  paused: boolean;
  videoPaused: boolean;
  currentTime: number;
  duration: number;
}): { play: boolean; pause: boolean; seekTo: number | null } {
  const want = o.wantMs / 1000;
  const seekTo =
    Number.isFinite(o.duration) && Math.abs(o.currentTime - want) > 2
      ? Math.min(want, Math.max(0, o.duration - 0.5))
      : null;
  return { play: !o.paused && o.videoPaused, pause: o.paused && !o.videoPaused, seekTo };
}

/** the card's head line */
export function watchHeadline(st: WatchState): string {
  if (st.now) return i18nT('chat.watch.showingNow', { defaultValue: 'showing now' });
  const v = st.tally.total;
  const nominated = i18nT('chat.watch.nominated', {
    count: st.noms.length,
    defaultValue_one: '{{count}} nominated',
    defaultValue_other: '{{count}} nominated',
  });
  const votes = i18nT('chat.watch.votes', {
    count: v,
    defaultValue_one: '{{count}} vote',
    defaultValue_other: '{{count}} votes',
  });
  return `${nominated} · ${votes}`;
}

export interface PlayVerdict {
  verdict?: 'yes' | 'maybe' | 'no';
  reasons?: string[];
}

/** what the screen says under the video, or '' */
export function stageWarning(
  play: PlayVerdict | null,
  err: string,
): { text: string; hard: boolean } {
  if (err) {
    return {
      text: i18nT('chat.watch.stageRefused', {
        defaultValue: 'Your browser refused this file. {{error}}',
        error: err,
      }),
      hard: false,
    };
  }
  if (play && (play.verdict === 'no' || play.verdict === 'maybe') && play.reasons?.length) {
    return {
      text: `${play.verdict === 'no' ? '⚠ ' : ''}${play.reasons.join(' · ')}`,
      hard: play.verdict === 'no',
    };
  }
  return { text: '', hard: false };
}

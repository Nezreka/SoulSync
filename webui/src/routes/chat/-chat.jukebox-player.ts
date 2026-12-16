/**
 * the room jukebox's one YouTube player, for the whole app. chat.js kept its
 * player in its page, and a hidden page kept playing: you could tune in, go
 * read your library and still hear the room. the React page unmounts when
 * you leave it, so the player can't live in it. it lives here instead, in a
 * host on the body that the page's panel borrows while it's up (moving an
 * iframe reloads it, so the host stays put and is laid over the panel's slot).
 *
 * off the page it still follows the room: a new track (jbx.now) arrives as a
 * socket push and the player moves to it, and when a track ends and we're the
 * room's DJ the queue moves on. leaving the room or tuning out stops it.
 */
import type { ChatProtocolEvent } from './-chat.types';

import {
  loadYouTubeIframeApi,
  type YouTubePlayer,
} from '../artist-detail/-artist-detail.youtube-api';
import { elapsedOf, noteNow, type JbxTrack, type NowSeen } from './-chat.jukebox';
import { chatProtocol } from './-chat.protocol';

const YT_ENDED = 0;
const YT_LIVE = new Set([1, 2, 3]); // playing, paused, buffering

export interface PlayerDeps {
  /** a bus event into a room */
  protocol: (room: string, p: { k: string; [key: string]: unknown }) => Promise<unknown>;
  /** the room as /api/chat/room has it (its users and bus) */
  room: (room: string) => Promise<{ users?: unknown[]; protocol?: ChatProtocolEvent[] }>;
  self: string;
}

interface Session {
  room: string;
  deps: PlayerDeps;
  player: YouTubePlayer | null;
  alive: boolean;
  playingId: string | null;
  playingNow: JbxTrack | null;
  /** the room's latest track: one that changes while the iframe boots is
   * caught up in onReady */
  latest: JbxTrack | null;
  seen: NowSeen | null;
}

let session: Session | null = null;
let host: HTMLDivElement | null = null;
let slot: HTMLElement | null = null;
let frame = 0;
let vol = 100;
let audioOnly = false;
/** the page's own handler while it's up: it knows the queue and the DJ */
let pageEnded: (() => void) | null = null;
const subs = new Set<() => void>();

function changed(): void {
  for (const fn of subs) fn();
}

/** the page re-renders when the player starts or stops */
export function onPlayerChange(fn: () => void): () => void {
  subs.add(fn);
  return () => {
    subs.delete(fn);
  };
}

function ensureHost(): HTMLDivElement {
  if (host && host.isConnected) return host;
  host = document.createElement('div');
  host.id = 'chat-jbx-host';
  host.className = 'chat-jbx-player';
  host.style.position = 'fixed';
  host.style.zIndex = '30';
  host.style.display = 'none';
  document.body.append(host);
  return host;
}

/** the part of the slot its scrolling card shows: the host lives on the
 * body, so it clips itself to what the panel would have clipped */
function visibleRect(el: HTMLElement, r: DOMRect) {
  let top = r.top;
  let left = r.left;
  let bottom = r.bottom;
  let right = r.right;
  for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
    const cs = getComputedStyle(p);
    if (`${cs.overflow}${cs.overflowX}${cs.overflowY}`.replace(/visible/g, '') === '') continue;
    const c = p.getBoundingClientRect();
    top = Math.max(top, c.top);
    left = Math.max(left, c.left);
    bottom = Math.min(bottom, c.bottom);
    right = Math.min(right, c.right);
  }
  return { top, left, bottom, right };
}

/** lay the host over the panel's slot while the page shows it; hide it otherwise */
function place(): void {
  frame = 0;
  const h = host;
  if (!h) return;
  h.classList.toggle('chat-jbx-player--audio', audioOnly);
  const at = slot && slot.isConnected && !slot.closest('[hidden]') ? slot : null;
  const r = at ? at.getBoundingClientRect() : null;
  if (!session || !at || !r || !r.width) {
    // off the page, or the panel is closed: out of sight, still playing
    h.style.display = 'none';
  } else {
    h.style.display = '';
    h.style.left = `${r.left}px`;
    h.style.top = `${r.top}px`;
    h.style.width = `${r.width}px`;
    h.style.height = audioOnly ? '0px' : `${r.height || 158}px`;
    // scrolled out of its card: clip to what shows (hidden, still playing)
    const v = visibleRect(at, r);
    const shown = v.bottom > v.top && v.right > v.left;
    h.style.visibility = shown ? '' : 'hidden';
    h.style.clipPath = shown
      ? `inset(${v.top - r.top}px ${r.right - v.right}px ${r.bottom - v.bottom}px ${v.left - r.left}px)`
      : '';
  }
  // follows the slot only while there's a player to place (a panel with
  // nobody tuned in costs nothing): syncPlayer starts it again
  if (slot && session) frame = requestAnimationFrame(place);
}

/** the panel hands over its slot (or null when it goes away) */
export function attachSlot(el: HTMLElement | null): void {
  slot = el;
  if (frame) cancelAnimationFrame(frame);
  frame = 0;
  place();
}

export function setAudioOnly(on: boolean): void {
  audioOnly = on;
  place();
}

/** the room we're tuned in to, or null */
export function tunedRoom(): string | null {
  return session?.room ?? null;
}

export function playingNow(): JbxTrack | null {
  return session?.playingNow ?? null;
}

export function playerAlive(): boolean {
  return !!session?.alive && !!session.player;
}

export function playerState(): number {
  try {
    return session?.player?.getPlayerState?.() ?? -1;
  } catch {
    return -1;
  }
}

/** the track's real length when the bus didn't say (a pasted link) */
export function playerDuration(id: string): number | null {
  if (!session?.alive || !session.player || session.playingId !== id) return null;
  try {
    const d = session.player.getDuration?.() ?? 0;
    return d > 0 ? Math.floor(d) : null;
  } catch {
    return null;
  }
}

export function playerLive(): boolean {
  return playerAlive() && YT_LIVE.has(playerState());
}

export function setVolume(v: number): void {
  vol = v;
  if (session?.alive) {
    try {
      session.player?.setVolume?.(v);
    } catch {
      /* gone */
    }
  }
}

export function setPageEnded(fn: (() => void) | null): void {
  pageEnded = fn;
}

/** tune in to a room: the gesture that lets the browser play sound */
export async function startPlayer(
  room: string,
  deps: PlayerDeps,
  now: JbxTrack | null,
): Promise<boolean> {
  if (session && session.room !== room) stopPlayer();
  if (!session) {
    session = {
      room,
      deps,
      player: null,
      alive: false,
      playingId: null,
      playingNow: null,
      latest: null,
      seen: null,
    };
    void deps.protocol(room, { k: 'jbx.tune', on: 1 }).catch(() => undefined);
    changed();
  }
  session.deps = deps;
  const yt = await loadYouTubeIframeApi();
  if (!yt) {
    stopPlayer();
    return false;
  }
  if (session) syncPlayer(now);
  return true;
}

/** off: say so to the room we were in, and the player goes */
export function stopPlayer(): void {
  const s = session;
  if (!s) return;
  session = null;
  void s.deps.protocol(s.room, { k: 'jbx.tune', on: 0 }).catch(() => undefined);
  try {
    s.player?.destroy();
  } catch {
    /* already gone */
  }
  if (host) {
    host.replaceChildren();
    host.style.display = 'none';
  }
  changed();
}

/** point the player at the room's track, at the live position */
export function syncPlayer(now: JbxTrack | null): void {
  const s = session;
  const Player = window.YT?.Player;
  // between tracks there's no "now": keep the player rather than tear it down
  if (!s || !now || !Player) return;
  s.latest = now;
  s.seen = noteNow(s.seen, now, Date.now());
  const offset = Math.max(0, elapsedOf(now, s.seen, Date.now()) ?? 0);
  if (!s.player) {
    const el = document.createElement('div');
    ensureHost().replaceChildren(el);
    s.playingId = now.id;
    s.playingNow = now;
    s.player = new Player(el, {
      width: '100%',
      height: '158',
      videoId: now.id,
      playerVars: { autoplay: 1, start: offset, rel: 0, playsinline: 1 },
      events: {
        onReady: () => {
          if (session !== s) return;
          s.alive = true;
          try {
            s.player?.setVolume?.(vol);
          } catch {
            /* gone */
          }
          // the room moved on while the iframe booted: catch up
          if (s.latest && s.latest.id !== s.playingId) syncPlayer(s.latest);
          changed();
        },
        onStateChange: (e) => {
          if (session !== s || e.data !== YT_ENDED) return;
          // the track ran out: the page's DJ moves on, or we do it from here
          s.playingNow = null;
          if (pageEnded) pageEnded();
          else void advanceOffPage(s);
          changed();
        },
      },
    });
    place();
  } else if (s.playingId !== now.id && s.alive) {
    s.playingId = now.id;
    s.playingNow = now;
    try {
      s.player.loadVideoById({ videoId: now.id, startSeconds: offset });
    } catch {
      stopPlayer();
    }
  }
}

const lastAdvance = { at: 0 };

/** off the page, a finished track: if we're the room's DJ, the queue moves on */
async function advanceOffPage(s: Session): Promise<void> {
  const cp = chatProtocol();
  if (!cp?.reduceJukebox || !cp.nextTrack || !cp.electCoordinator) return;
  // outlast a slow slskd round trip: one move per 15s, as the page's DJ
  if (Date.now() - lastAdvance.at < 15_000) return;
  let body: { users?: unknown[]; protocol?: ChatProtocolEvent[] };
  try {
    body = await s.deps.room(s.room);
  } catch {
    return;
  }
  if (session !== s) return;
  const events = body.protocol ?? [];
  const users = (body.users ?? [])
    .map((u) => String((u as { username?: string })?.username ?? u ?? ''))
    .filter(Boolean);
  const speakers = new Set(events.map((e) => e.username));
  const pool = users.filter((n) => speakers.has(n));
  if (!pool.includes(s.deps.self)) pool.push(s.deps.self);
  if (cp.electCoordinator(pool) !== s.deps.self) return;
  const next = cp.nextTrack(cp.reduceJukebox([...events]));
  if (!next) return;
  lastAdvance.at = Date.now();
  const p: { k: string; [key: string]: unknown } = {
    k: 'jbx.now',
    id: next.id,
    ti: next.ti,
    at: Math.floor(Date.now() / 1000),
  };
  if (next.d) p.d = next.d;
  void s.deps.protocol(s.room, p).catch(() => undefined);
}

// off the page the room still moves: its next track arrives as a push
function onProtocolPush(e: Event): void {
  const s = session;
  // the page follows its room while it shows it (pageEnded is only set then);
  // on a DM or off the page, the push moves the player
  if (!s || pageEnded) return;
  const d = (e as CustomEvent<{ room?: string; events?: ChatProtocolEvent[] }>).detail;
  if (!d || d.room !== s.room) return;
  for (const ev of d.events ?? []) {
    const p = ev?.p as { k?: string; id?: unknown; ti?: unknown; at?: unknown; d?: unknown };
    if (p?.k !== 'jbx.now' || typeof p.id !== 'string') continue;
    syncPlayer({
      id: p.id,
      ti: String(p.ti ?? ''),
      at: typeof p.at === 'number' ? p.at : null,
      d: typeof p.d === 'number' ? p.d : null,
      by: String(ev.username ?? ''),
    } as JbxTrack);
  }
}

if (typeof window !== 'undefined') window.addEventListener('ss:chat-room-protocol', onProtocolPush);

/** for tests: no player, no host */
export function resetJukeboxPlayer(): void {
  if (session) {
    try {
      session.player?.destroy();
    } catch {
      /* gone */
    }
  }
  session = null;
  slot = null;
  pageEnded = null;
  if (frame) cancelAnimationFrame(frame);
  frame = 0;
  host?.remove();
  host = null;
  lastAdvance.at = 0;
}

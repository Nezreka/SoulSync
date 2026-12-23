// the room's hidden message bus. chat-protocol.js (loaded before chat.js on
// every page) holds the pure folds every SoulSync client runs over the same
// stream: who's a moderator, which messages are hidden, the pin board, the
// topic. the React page folds with the very same functions, so it can never
// disagree with a chat.js reader in the same room.

import type { ChatProtocolEvent } from './-chat.types';

export interface ChatPin {
  key: string;
  u: string;
  ts: string;
  x: string;
  by: string;
}

/** the room poll as chat-protocol.js folds it (one at a time, latest start wins) */
export interface ChatPoll {
  q: string;
  options: string[];
  by: string;
  at?: string;
  closed: boolean;
  /** ms epoch the poll closes itself (0: no limit) */
  endsAt: number;
  /** show who voted */
  sv: boolean;
  tally: {
    total: number;
    counts: Record<string, number>;
    voters?: Record<string, string[]>;
    winner?: string | null;
  };
}

export interface ChatProtocolModule {
  reducePoll?: (events: ChatProtocolEvent[]) => ChatPoll | null;
  reduceJukebox?: (events: ChatProtocolEvent[]) => import('./-chat.jukebox').JbxState;
  nextTrack?: (st: import('./-chat.jukebox').JbxState) => import('./-chat.jukebox').JbxTrack | null;
  reduceTuned?: (events: ChatProtocolEvent[]) => Record<string, 1>;
  electCoordinator?: (names: string[]) => string | null;
  reduceWatch?: (events: ChatProtocolEvent[]) => import('./-chat.watch').WatchState;
  parseProtocol: (env: { p: unknown }) => { k: string; [key: string]: unknown } | null;
  isModerator: (name: string) => boolean;
  reduceHidden: (events: ChatProtocolEvent[]) => Record<string, true>;
  reducePins: (events: ChatProtocolEvent[]) => ChatPin[];
  reduceTopic: (events: ChatProtocolEvent[]) => { t: string; by: string } | null;
}

export function chatProtocol(): ChatProtocolModule | null {
  const cp = (globalThis as { ChatProtocol?: Partial<ChatProtocolModule> }).ChatProtocol;
  return cp && typeof cp.reduceHidden === 'function' && typeof cp.isModerator === 'function'
    ? (cp as ChatProtocolModule)
    : null;
}

/** the key a hide names: author|timestamp */
export function hideKey(u: string | undefined, ts: string | undefined): string {
  return `${u ?? ''}|${ts ?? ''}`;
}

/** game carriers are kept longer than the rest, as chat.js does */
export const PROTOCOL_KEEP = 300;
export const PROTOCOL_KEEP_GAMES = 1200;

function eventKey(e: ChatProtocolEvent): string {
  return `${e.username}|${e.timestamp ?? ''}|${e.p?.k ?? ''}`;
}

/**
 * fold newly seen events into the log: hostile or malformed ones dropped
 * (parseProtocol when chat-protocol.js is loaded), repeats dropped, oldest
 * let go past the caps. returns the log and what was new.
 */
export function mergeProtocol(
  log: readonly ChatProtocolEvent[],
  incoming: readonly ChatProtocolEvent[] | null | undefined,
  cp: Pick<ChatProtocolModule, 'parseProtocol'> | null = chatProtocol(),
): { log: ChatProtocolEvent[]; fresh: ChatProtocolEvent[] } {
  const seen = new Set(log.map(eventKey));
  const fresh: ChatProtocolEvent[] = [];
  for (const ev of incoming ?? []) {
    if (!ev || typeof ev !== 'object' || !ev.p || typeof ev.p.k !== 'string') continue;
    const p = cp ? cp.parseProtocol({ p: ev.p }) : ev.p;
    if (!p) continue;
    const entry: ChatProtocolEvent = {
      username: String(ev.username ?? ''),
      timestamp: ev.timestamp,
      p,
    };
    const k = eventKey(entry);
    if (seen.has(k)) continue;
    seen.add(k);
    fresh.push(entry);
  }
  if (!fresh.length) return { log: log as ChatProtocolEvent[], fresh };
  let next = [...log, ...fresh];
  if (next.length > PROTOCOL_KEEP) {
    let games = 0;
    let other = 0;
    const kept: ChatProtocolEvent[] = [];
    for (let i = next.length - 1; i >= 0; i--) {
      const isGame = next[i]!.p.k.startsWith('gm.');
      if (isGame ? games++ < PROTOCOL_KEEP_GAMES : other++ < PROTOCOL_KEEP) kept.push(next[i]!);
    }
    next = kept.reverse();
  }
  return { log: next, fresh };
}

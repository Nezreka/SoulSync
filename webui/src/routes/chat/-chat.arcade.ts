/**
 * the Arcade (chat.js's games view), the parts with no page in them. every
 * board is chat-games.js's fold of the room's gm.* carriers, the same fold on
 * every client, with no server anywhere; chess positions come from
 * chess-engine.js. both load on every page. these are chat.js's rules around
 * the fold: whose seat, whose move, what the lobby shows, wagers, keeping in
 * step.
 */
import { t as i18nT } from '@/i18n';

export interface ArcGame {
  id: string;
  variant: string;
  white?: string;
  black?: string;
  status: 'open' | 'live' | 'over';
  result?: string;
  reason?: string;
  winner?: string;
  ply: number;
  fen: string;
  startFen?: string;
  moves: string[];
  roomSeat?: 'w' | 'b' | '';
  votes?: Record<string, number>;
  voteK?: number;
  drawOffer?: string;
  stale?: boolean;
  desync?: boolean;
  partial?: boolean;
  isPrivate?: boolean;
  invited?: string;
  createdBy?: string;
  wager?: number;
  expired?: boolean;
  lastAt: number;
  ack: Record<string, number>;
  answers?: Record<string, { by: Record<string, unknown> }>;
}

export interface ArcState {
  games: Record<string, ArcGame>;
  order: string[];
}

export interface ChatGamesModule {
  reduceGames: (events: unknown[], nowMs: number) => ArcState;
  previewMove: (g: ArcGame, uci: string, seat?: string) => { fen: string } | null;
  isRoomTurn: (g: ArcGame) => boolean;
  ratings: (
    st: ArcState,
  ) => { name: string; wins: number; losses: number; draws: number; rating: number }[];
  toMove: (g: ArcGame) => string | null | undefined;
  STATE_QUORUM: number;
  C4_COLS: number;
  C4_ROWS: number;
  OTH_SIZE: number;
  GMK_SIZE: number;
  othelloLegal: (fen: string, turn: string) => number[];
  othelloScore: (fen: string) => { w: number; b: number };
}

export function chatGames(): ChatGamesModule | null {
  const g = (globalThis as { ChatGames?: ChatGamesModule }).ChatGames;
  return g && typeof g.reduceGames === 'function' ? g : null;
}

export const EMPTY_ARC: ArcState = { games: {}, order: [] };

export const VARIANT_NAME: Record<string, string> = {
  get chess() {
    return i18nT('chat.arcade.variantChess', { defaultValue: 'Chess' });
  },
  get connect4() {
    return i18nT('chat.arcade.variantConnect4', { defaultValue: 'Connect 4' });
  },
  get battleship() {
    return i18nT('chat.arcade.variantBattleship', { defaultValue: 'Battleship' });
  },
  get othello() {
    return i18nT('chat.arcade.variantOthello', { defaultValue: 'Othello' });
  },
  get gomoku() {
    return i18nT('chat.arcade.variantGomoku', { defaultValue: 'Gomoku' });
  },
};

/** a moderator's game-kill erases the game from the fold, everywhere */
export function withoutKilled(st: ArcState, kills: Readonly<Record<string, unknown>>): ArcState {
  if (!st.order.some((id) => kills[id])) return st;
  const order = st.order.filter((id) => !kills[id]);
  const games: Record<string, ArcGame> = {};
  for (const id of order) games[id] = st.games[id]!;
  return { games, order };
}

export function seatOf(g: ArcGame | null | undefined, self: string): 'w' | 'b' | '' {
  if (!g || !self) return '';
  if (g.white === self) return 'w';
  if (g.black === self) return 'b';
  return '';
}

export function isMyMove(
  cg: ChatGamesModule,
  g: ArcGame | null | undefined,
  self: string,
): boolean {
  const who = g ? cg.toMove(g) : null;
  return !!who && who === self;
}

/** the room's move is everyone's to pick except the opponent's: they play against it */
export function canVote(
  cg: ChatGamesModule,
  g: ArcGame | null | undefined,
  self: string,
  canSend: boolean,
): boolean {
  return !!g && canSend && cg.isRoomTurn(g) && !seatOf(g, self);
}

/** a table nothing happened at: an open one, or a room game nobody voted in */
export function canWithdraw(
  g: ArcGame | null | undefined,
  self: string,
  canSend: boolean,
): boolean {
  if (!g || !canSend || g.createdBy !== self) return false;
  if (g.status === 'open') return true;
  return !!(g.roomSeat && g.status === 'live' && g.ply === 0);
}

export function canJoin(g: ArcGame, self: string, canSend: boolean): boolean {
  return g.status === 'open' && !seatOf(g, self) && canSend && (!g.isPrivate || g.invited === self);
}

export function myTurnCount(cg: ChatGamesModule, st: ArcState, self: string): number {
  return st.order.filter((id) => isMyMove(cg, st.games[id], self)).length;
}

/** games worth a sidebar row: not finished, 12 at most */
export function sidebarGames(st: ArcState): ArcGame[] {
  return st.order
    .map((id) => st.games[id]!)
    .filter((g) => g.status !== 'over')
    .slice(0, 12);
}

/** the lobby's sections (withdrawn and expired-never-joined tables never show) */
export function lobbyBuckets(st: ArcState, self: string) {
  const mine: ArcGame[] = [];
  const open: ArcGame[] = [];
  const live: ArcGame[] = [];
  const done: ArcGame[] = [];
  const cold: ArcGame[] = [];
  for (const id of st.order) {
    const g = st.games[id]!;
    if (g.reason === 'cancelled' || g.reason === 'expired') continue;
    if (g.status === 'over') done.push(g);
    else if (seatOf(g, self)) mine.push(g);
    else if (g.status === 'open') (g.expired ? cold : open).push(g);
    else live.push(g);
  }
  return { mine, open, live, done, cold };
}

/** the one-line state a lobby card wears */
export function cardBadge(
  cg: ChatGamesModule,
  g: ArcGame,
  self: string,
): { text: string; kind: string } | null {
  if (g.status === 'over') {
    const reason = g.reason || i18nT('chat.arcade.badgeFinished', { defaultValue: 'finished' });
    return { text: `${g.result ? `${g.result} · ` : ''}${reason}`, kind: 'done' };
  }
  if (g.status === 'open') {
    return g.expired
      ? {
          text: i18nT('chat.arcade.badgeCold', {
            defaultValue: 'nobody joined: this table has gone cold',
          }),
          kind: 'stale',
        }
      : {
          text: i18nT('chat.arcade.badgeOpen', { defaultValue: 'waiting for an opponent' }),
          kind: 'open',
        };
  }
  if (isMyMove(cg, g, self))
    return { text: i18nT('chat.arcade.badgeYourMove', { defaultValue: 'your move' }), kind: 'you' };
  if (g.stale)
    return {
      text: i18nT('chat.arcade.badgeIdle', { defaultValue: 'idle 24h · seat claimable' }),
      kind: 'stale',
    };
  if (g.desync)
    return {
      text: i18nT('chat.arcade.badgeDesync', { defaultValue: 'positions disagreed' }),
      kind: 'bad',
    };
  return null;
}

const GID_ABC = 'abcdefghijklmnopqrstuvwxyz0123456789';
/** 8 of [a-z0-9]: a collision only means the second gm.new is ignored */
export function newGid(rand: () => number = Math.random): string {
  let s = '';
  for (let i = 0; i < 8; i++) s += GID_ABC[Math.floor(rand() * GID_ABC.length)];
  return s;
}

export const STAKES = [0, 5, 25, 100, 500] as const;

/** a new table as gm.new: the stake only rides a two-human game */
export function newGameEvent(o: {
  gid: string;
  color: 'w' | 'b';
  variant?: string | null;
  opponent?: string;
  vsRoom?: boolean;
  stake?: number;
}): Record<string, unknown> {
  const known = new Set(['connect4', 'battleship', 'othello', 'gomoku']);
  const f: Record<string, unknown> = {
    k: 'gm.new',
    g: o.gid,
    v: o.variant && known.has(o.variant) ? o.variant : 'chess',
    c: o.color === 'b' ? 'b' : 'w',
  };
  if (o.vsRoom) f.r = 1;
  if (o.opponent) f.o = o.opponent.slice(0, 64);
  if (o.stake && o.stake > 0 && !o.vsRoom) f.w = o.stake;
  return f;
}

/**
 * wagers: each client books only its OWN result against its OWN bank (play
 * money: nobody to cheat but yourself). what to book for games just
 * finished, once per game id ever
 */
export function wagersDue(
  st: ArcState,
  self: string,
  settled: Readonly<Record<string, unknown>>,
): { gid: string; delta: number }[] {
  if (!self) return [];
  const out: { gid: string; delta: number }[] = [];
  for (const gid of st.order) {
    const g = st.games[gid]!;
    if (!g.wager || g.status !== 'over' || !g.result || settled[gid]) continue;
    if (g.reason === 'expired' || g.reason === 'cancelled') continue;
    if (!seatOf(g, self)) continue; // spectators hold no stake
    const delta = g.result === '1/2-1/2' ? 0 : g.winner === self ? g.wager : -g.wager;
    out.push({ gid, delta });
  }
  return out;
}

// keeping in step: a quiet game we're seated in asks the room where it is
export const SYNC_QUIET_MS = 5 * 60_000;
export const SYNC_EVERY_MS = 10 * 60_000;
export const ANSWER_SPREAD_MS = 6000;

/** our own games gone quiet on THEIR turn, that we haven't asked about lately */
export function syncAsks(
  cg: ChatGamesModule,
  st: ArcState,
  self: string,
  asked: Readonly<Record<string, number>>,
  nowMs: number,
): ArcGame[] {
  return st.order
    .map((id) => st.games[id]!)
    .filter(
      (g) =>
        g.status === 'live' &&
        !g.desync &&
        !!seatOf(g, self) &&
        !isMyMove(cg, g, self) &&
        nowMs - g.lastAt >= SYNC_QUIET_MS &&
        nowMs - (asked[g.id] ?? 0) >= SYNC_EVERY_MS,
    );
}

/** a stable per-name delay, so clients answer a sync at different moments */
export function answerDelay(self: string): number {
  let h = 0;
  for (let i = 0; i < self.length; i++) h = ((h << 5) - h + self.charCodeAt(i)) | 0;
  return Math.abs(h) % ANSWER_SPREAD_MS;
}

/** should we answer this gm.sync with the position? (re-checked after the delay) */
export function syncNeedsAnswer(
  cg: ChatGamesModule,
  g: ArcGame | undefined,
  p: { n?: unknown; r?: unknown },
): boolean {
  if (!g || g.status !== 'live' || typeof p.n !== 'number') return false;
  if (!(g.ply > p.n) && !p.r) return false; // they aren't behind
  const slot = g.answers?.[g.fen];
  return (slot ? Object.keys(slot.by).length : 0) < cg.STATE_QUORUM;
}

/** "have they seen my move?", free from the carriers they already send */
export function ackLine(
  cg: ChatGamesModule,
  g: ArcGame,
  self: string,
  nowMs: number,
): { seen: boolean; text: string } | null {
  if (g.status !== 'live' || g.desync || g.roomSeat) return null;
  const mine = seatOf(g, self);
  if (!mine) return null;
  const opp = mine === 'w' ? g.black : g.white;
  if (!opp || isMyMove(cg, g, self)) return null;
  const myPly = g.ply - 1;
  if (myPly < 0) return null;
  if ((g.ack[opp] ?? -1) >= myPly)
    return {
      seen: true,
      text: i18nT('chat.arcade.ackSeen', {
        defaultValue: '✓ {{name}} has seen your move',
        name: opp,
      }),
    };
  const mins = Math.floor((nowMs - g.lastAt) / 60_000);
  const ago = mins >= 120 ? `${Math.floor(mins / 60)}h` : `${mins}m`;
  return {
    seen: false,
    text:
      mins >= 5
        ? i18nT('chat.arcade.ackWaitingAsking', {
            defaultValue: '◌ not acknowledged yet · {{ago}}: asking the room where the game is',
            ago,
          })
        : i18nT('chat.arcade.ackWaiting', { defaultValue: '◌ not acknowledged yet' }),
  };
}

/** the room ballot for this ply, most picked first (ties by name) */
export function ballot(g: ArcGame): { uci: string; n: number; pct: number }[] {
  const votes = g.votes ?? {};
  const k = g.voteK || 1;
  return Object.keys(votes)
    .sort((a, b) => votes[b]! - votes[a]! || (a < b ? -1 : 1))
    .map((uci) => ({
      uci,
      n: votes[uci]!,
      pct: Math.min(100, Math.round((votes[uci]! / k) * 100)),
    }));
}

/** every gm.* carrier of a game in this room: what "no server" folds from */
export function carriersOf(
  events: readonly { username?: string; p?: { k?: unknown; g?: unknown } }[],
  gid: string,
) {
  return events.filter(
    (e) => typeof e?.p?.k === 'string' && e.p.k.startsWith('gm.') && e.p.g === gid,
  );
}

/** the line printed after "Elo from" in the room ladder */
export function eloNote(): string {
  return i18nT('chat.arcade.eloNote', {
    defaultValue:
      'finished games in this room, folded the same way on every client: everyone starts at 1200. Games this client joined mid-way are not rated: their seats were deduced, not observed.',
  });
}

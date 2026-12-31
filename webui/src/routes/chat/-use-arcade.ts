/**
 * the Arcade on the React page (chat.js's games view, same bus, same fold).
 * nothing is applied optimistically: our own carrier comes back through the
 * room like everyone's and the fold picks it up, so what we see is what the
 * room saw. this hook holds the view (which board, the selection), sends the
 * carriers, books wagers to our own bank, and keeps games in step.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { t as i18nT } from '@/i18n';

import type { ChatApi } from './-chat.api';
import type { ChatProtocolEvent } from './-chat.types';

import {
  EMPTY_ARC,
  VARIANT_NAME,
  answerDelay,
  canVote,
  chatGames,
  isMyMove,
  newGameEvent,
  newGid,
  seatOf,
  syncAsks,
  syncNeedsAnswer,
  wagersDue,
  withoutKilled,
  type ArcGame,
  type ArcState,
} from './-chat.arcade';
import { answerFor, readFen, revealOwed, secretKey, type BsSecret } from './-chat.battleship';
import { chatProtocol } from './-chat.protocol';
import { store } from './-use-chat';

/** chess-engine.js, the parts the board uses */
export interface ChessEngineModule {
  fromFEN: (fen: string) => ChessPos | null;
  newGame: () => ChessPos;
  START_FEN: string;
  legalMoves: (pos: ChessPos) => { from: number; to: number; promo?: string }[];
  fromAlg: (s: string) => number;
  toAlg: (sq: number) => string;
  inCheck: (pos: ChessPos, side: string) => boolean;
  onBoard: (sq: number) => boolean;
  sqOf: (file: number, rank: number) => number;
  colorOf: (piece: string) => 'w' | 'b';
  uciToMove: (pos: ChessPos, uci: string) => unknown;
  toSAN: (pos: ChessPos, mv: unknown) => string;
  makeMove: (pos: ChessPos, mv: unknown) => ChessPos;
  toPGN: (moves: string[], tags: Record<string, string>, startFen?: string) => string;
}
export interface ChessPos {
  board: (string | null | undefined)[];
  turn: 'w' | 'b';
  fullmove: number;
}

export function chessEngine(): ChessEngineModule | null {
  const e = (globalThis as { ChessEngine?: ChessEngineModule }).ChessEngine;
  return e && typeof e.fromFEN === 'function' ? e : null;
}

export interface ArcView {
  game: string | null;
  sel: number;
  promo: { from: number; to: number } | null;
  flip: boolean;
  slots: boolean;
  reveal: boolean;
}

const SETTLED_KEY = 'chatWagerSettled';

/** our fleet for a game, as committed (it never leaves this browser until the reveal) */
export function readSecret(gid: string): BsSecret | null {
  try {
    const raw = store.get(secretKey(gid));
    return raw ? (JSON.parse(raw) as BsSecret) : null;
  } catch {
    return null;
  }
}

export function useArcade(o: {
  room: string | null;
  /** the arcade lives in the SoulSync room's channel list only */
  available: boolean;
  events: readonly ChatProtocolEvent[];
  selfName: string;
  canSend: boolean;
  isMod: boolean;
  api: Pick<ChatApi, 'protocol' | 'arcadeBank' | 'arcadeBankDelta'>;
  toast: (m: string, t?: 'success' | 'error' | 'info') => void;
  onSent?: () => void;
  onFresh: (fn: (room: string, fresh: ChatProtocolEvent[], live: boolean) => void) => () => void;
}) {
  const { room, available, events, selfName, canSend, isMod, api, toast, onFresh } = o;
  const cg = chatGames();
  const cp = chatProtocol();
  const ready = !!cg && !!chessEngine();
  const onSentRef = useRef(o.onSent);
  onSentRef.current = o.onSent;

  const [view, setView] = useState<ArcView | null>(null);
  const [stake, setStake] = useState(0);
  const [showCold, setShowCold] = useState(false);
  const [bank, setBank] = useState<{ balance: number; allowance?: number } | null>(null);

  const st: ArcState = useMemo(() => {
    if (!cg) return EMPTY_ARC;
    const out = cg.reduceGames([...events], Date.now());
    const kills =
      (
        cp as { reduceGameKills?: (e: unknown[]) => Record<string, unknown> } | null
      )?.reduceGameKills?.([...events]) ?? {};
    return withoutKilled(out, kills);
  }, [cg, cp, events]);
  const stRef = useRef(st);
  stRef.current = st;

  const send = useCallback(
    async (p: Record<string, unknown>): Promise<boolean> => {
      if (!room || !canSend) return false;
      try {
        await api.protocol(room, p as { k: string });
        onSentRef.current?.();
        return true;
      } catch {
        toast(
          i18nT('chat.arcade.sendFailed', { defaultValue: 'Could not reach the room' }),
          'error',
        );
        return false;
      }
    },
    [api, room, canSend, toast],
  );

  // ── the bank (play money on this machine) ─────────────────────────────
  const bankTried = useRef(0);
  const loadBank = useCallback(() => {
    // rendering asks for it: never more than once per 15s, even failing
    if (Date.now() - bankTried.current < 15_000) return;
    bankTried.current = Date.now();
    api
      .arcadeBank()
      .then((b) => {
        if (typeof b.balance === 'number') {
          setBank(b);
          bankTried.current = 0;
        }
      })
      .catch(() => undefined);
  }, [api]);

  // wagers: our own result against our own bank, once per game ever,
  // marked before the request so a slow one can't book twice
  useEffect(() => {
    const settled = (() => {
      try {
        return JSON.parse(store.get(SETTLED_KEY) ?? '{}') as Record<string, 1>;
      } catch {
        return {};
      }
    })();
    const due = wagersDue(st, selfName, settled);
    if (!due.length) return;
    for (const d of due) settled[d.gid] = 1;
    const keys = Object.keys(settled);
    for (const k of keys.slice(0, Math.max(0, keys.length - 300))) delete settled[k];
    store.set(SETTLED_KEY, JSON.stringify(settled));
    for (const d of due) {
      if (!d.delta) continue;
      api
        .arcadeBankDelta(d.delta)
        .then((b) => {
          if (typeof b.balance === 'number') setBank(b);
          toast(
            d.delta > 0
              ? i18nT('chat.arcade.wagerWon', {
                  defaultValue: '🪙 +{{delta}}: you won the stake',
                  delta: d.delta,
                })
              : i18nT('chat.arcade.wagerLost', {
                  defaultValue: '🪙 {{delta}}: stake paid out',
                  delta: d.delta,
                }),
            d.delta > 0 ? 'success' : 'info',
          );
        })
        .catch(() => undefined); // the bank floors at zero: an uncollectable stake is fine
    }
  }, [st, selfName, api, toast]);

  // ── keeping in step ────────────────────────────────────────────────────
  const asked = useRef<Record<string, number>>({});
  const answered = useRef<Record<string, 1>>({});
  const challenged = useRef<Record<string, 1>>({});

  const sync = useCallback(
    (gid: string, accept: boolean) => {
      const g = stRef.current.games[gid];
      if (!g) return;
      asked.current[gid] = Date.now();
      const f: Record<string, unknown> = { k: 'gm.sync', g: gid, n: g.ply };
      if (accept) f.r = 1;
      void send(f);
    },
    [send],
  );

  // ask, when a game of ours has gone quiet on their turn for too long
  useEffect(() => {
    if (!cg || !canSend || !selfName || !available) return;
    const check = () => {
      for (const g of syncAsks(cg, stRef.current, selfName, asked.current, Date.now()))
        sync(g.id, false);
    };
    check();
    const t = setInterval(check, 60_000);
    return () => clearInterval(t);
  }, [cg, canSend, selfName, available, sync, st]);

  // answer somebody's sync (each client at its own moment, quiet once the
  // room has agreed), and say so when a challenge names us
  useEffect(() => {
    if (!cg) return;
    return onFresh((r, fresh, live) => {
      // the archive replayed on opening the room is history, not news: no
      // answering old asks, no re-announcing every stale challenge
      if (r !== room || !live) return;
      for (const e of fresh) {
        const p = e.p as { k: string; g?: unknown; n?: unknown; r?: unknown; o?: unknown };
        if (p.k === 'gm.sync' && canSend && selfName && e.username !== selfName) {
          const g0 = stRef.current.games[String(p.g)];
          if (!syncNeedsAnswer(cg, g0, p)) continue;
          const key = `${g0!.id}|${e.username}|${String(p.n)}`;
          if (answered.current[key]) continue;
          answered.current[key] = 1;
          setTimeout(() => {
            const g = stRef.current.games[String(p.g)];
            if (g && syncNeedsAnswer(cg, g, p))
              void send({ k: 'gm.state', g: g.id, n: g.ply, f: g.fen });
          }, answerDelay(selfName));
        } else if (p.k === 'gm.new' && p.o === selfName && e.username !== selfName) {
          const gid = String(p.g ?? '');
          if (!gid || challenged.current[gid]) continue;
          challenged.current[gid] = 1;
          // the fold may not have it yet: name the variant off the carrier
          const v = String((p as { v?: unknown }).v ?? 'chess');
          toast(
            i18nT('chat.arcade.challengeToast', {
              defaultValue: "⚔ {{name}} challenged you to {{game}}: it's waiting in the Arcade",
              name: e.username,
              game: VARIANT_NAME[v] ?? VARIANT_NAME.chess,
            }),
            'info',
          );
        }
      }
    });
  }, [cg, onFresh, room, canSend, selfName, send, toast]);

  // ── moving ─────────────────────────────────────────────────────────────
  // eats a double-click, keyed on the exact action (a flat floor also ate
  // battleship's real shot right after its automatic answer)
  const lastMove = useRef({ key: '', at: 0 });
  const move = useCallback(
    (gid: string, uci: string): boolean => {
      const g = stRef.current.games[gid];
      if (!g || !cg) return false;
      const key = `${gid}|${uci}`;
      if (key === lastMove.current.key && Date.now() - lastMove.current.at < 600) return false;
      lastMove.current = { key, at: Date.now() };
      // the fold says what a move produces; an illegal one never goes out
      const next = cg.previewMove(g, uci, seatOf(g, selfName));
      if (!next) return false;
      setView((v) => (v ? { ...v, sel: -1, promo: null } : v));
      void send({ k: 'gm.move', g: gid, v: g.variant, n: g.ply, m: uci, f: next.fen });
      return true;
    },
    [cg, selfName, send],
  );

  // battleship: answer shots at our fleet, truthfully, from the board only we
  // hold, and reveal it once it's down. on every fold, board open or not
  const bsAnswered = useRef<Record<string, 1>>({});
  useEffect(() => {
    if (!canSend || !selfName) return;
    for (const id of st.order) {
      const g = st.games[id]!;
      if (g.variant !== 'battleship' || g.status !== 'live') continue;
      const seat = seatOf(g, selfName);
      const bs = seat ? readFen(g.fen) : null;
      if (!seat || !bs) continue;
      const secret = readSecret(g.id);
      if (!secret?.board) continue;
      const ans = answerFor(bs, seat, secret.board);
      const key = ans ? `${g.id}|${ans.key}` : '';
      // marked only when it went out: a dropped send retries on the next fold
      if (ans && !bsAnswered.current[key] && move(g.id, `r:${ans.res}`))
        bsAnswered.current[key] = 1;
      if (revealOwed(bs, seat) && secret.salt) move(g.id, `v:${secret.salt}:${secret.board}`);
    }
  }, [st, canSend, selfName, move]);

  /** a ballot for the room's move: the fold commits it once enough agree */
  const vote = useCallback(
    (gid: string, uci: string) => {
      const g = stRef.current.games[gid];
      if (!g || !cg || !cg.previewMove(g, uci, g.roomSeat || undefined)) return;
      setView((v) => (v ? { ...v, sel: -1, promo: null } : v));
      void send({ k: 'gm.vote', g: gid, n: g.ply, m: uci });
    },
    [cg, send],
  );

  /** a move or a vote, whichever this seat makes */
  const play = useCallback(
    (g: ArcGame, uci: string) => {
      if (cg && canVote(cg, g, selfName, canSend)) vote(g.id, uci);
      else move(g.id, uci);
    },
    [cg, selfName, canSend, vote, move],
  );

  const confirm = async (opts: {
    title: string;
    message: string;
    confirmText: string;
    destructive?: boolean;
  }) =>
    (await (window.showConfirmDialog?.(opts) ?? Promise.resolve(window.confirm(opts.message)))) !==
    false;

  const open = useCallback(
    (gid: string | null) => {
      const g = gid ? stRef.current.games[gid] : null;
      // black sees the board from black's side, like every chess site
      setView({
        game: gid,
        sel: -1,
        promo: null,
        flip: !!g && seatOf(g, selfName) === 'b',
        slots: false,
        reveal: false,
      });
    },
    [selfName],
  );

  const newGame = useCallback(
    async (color: 'w' | 'b', variant?: string | null, vsRoom?: boolean, opponent?: string) => {
      const gid = newGid();
      if (await send(newGameEvent({ gid, color, variant, vsRoom, opponent, stake }))) open(gid);
    },
    [send, stake, open],
  );

  return {
    ready,
    st,
    view,
    game: view?.game ? (st.games[view.game] ?? null) : null,
    stake,
    setStake,
    showCold,
    toggleCold: () => setShowCold((v) => !v),
    bank,
    loadBank,
    setBank,
    open,
    openSlots: () =>
      setView({ game: null, sel: -1, promo: null, flip: false, slots: true, reveal: false }),
    close: () => setView(null),
    setView,
    newGame,
    join: (gid: string) => void send({ k: 'gm.join', g: gid }).then((ok) => ok && open(gid)),
    claim: (gid: string) => void send({ k: 'gm.claim', g: gid }),
    cancel: (gid: string) => void send({ k: 'gm.cancel', g: gid }),
    draw: (gid: string) => void send({ k: 'gm.draw', g: gid }),
    resign: async (gid: string) => {
      if (
        await confirm({
          title: i18nT('chat.arcade.resignDialogTitle', { defaultValue: 'Resign this game?' }),
          message: i18nT('chat.arcade.resignDialogMessage', {
            defaultValue: 'Your opponent takes the win. This cannot be undone.',
          }),
          confirmText: i18nT('chat.arcade.resignDialogConfirm', { defaultValue: 'Resign' }),
          destructive: true,
        })
      )
        void send({ k: 'gm.res', g: gid });
    },
    sync,
    accept: async (gid: string) => {
      if (
        await confirm({
          title: i18nT('chat.arcade.acceptDialogTitle', {
            defaultValue: 'Accept their position?',
          }),
          message: i18nT('chat.arcade.acceptDialogMessage', {
            defaultValue:
              "This board and your opponent's disagreed, so the game was frozen rather than guessing which was right. Accepting takes their position and continues from there.",
          }),
          confirmText: i18nT('chat.arcade.acceptDialogConfirm', {
            defaultValue: 'Accept and continue',
          }),
        })
      )
        sync(gid, true);
    },
    kill: async (gid: string) => {
      if (!isMod) return;
      if (
        await confirm({
          title: i18nT('chat.arcade.killDialogTitle', { defaultValue: 'End Game' }),
          message: i18nT('chat.arcade.killDialogMessage', {
            defaultValue:
              'End this game for everyone in the room? The board disappears for all players.',
          }),
          confirmText: i18nT('chat.arcade.killDialogConfirm', { defaultValue: 'End game' }),
          destructive: true,
        })
      ) {
        void send({ k: 'mod.gamekill', id: gid });
        toast(
          i18nT('chat.arcade.killToast', { defaultValue: '🛑 Game ended for the room' }),
          'info',
        );
      }
    },
    move,
    vote,
    play,
    send,
    myMove: (g: ArcGame | null) => !!cg && isMyMove(cg, g, selfName),
  };
}

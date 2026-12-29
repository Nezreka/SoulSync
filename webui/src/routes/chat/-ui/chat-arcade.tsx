/**
 * the Arcade (chat.js's games view, same classes): a view beside the
 * channels, never a channel (every channel must stay readable, and a board
 * isn't). the sidebar's Games block, the lobby (purse, stakes, new tables,
 * the games in this room, the ladder) and the boards. every board is the
 * fold's, computed here from chat messages, as it is on every client.
 */
import { useState, type ReactNode } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { ArcGame } from '../-chat.arcade';

import {
  STAKES,
  VARIANT_NAME,
  ackLine,
  ballot,
  canJoin,
  canVote,
  canWithdraw,
  cardBadge,
  carriersOf,
  chatGames,
  eloNote,
  lobbyBuckets,
  myTurnCount,
  seatOf,
  sidebarGames,
} from '../-chat.arcade';
import { chessEngine, useArcade, type ChessEngineModule } from '../-use-arcade';
import styles from './chat-page.module.css';

type Arcade = ReturnType<typeof useArcade>;

const GLYPH: Record<string, string> = {
  K: '♔',
  Q: '♕',
  R: '♖',
  B: '♗',
  N: '♘',
  P: '♙',
  k: '♚',
  q: '♛',
  r: '♜',
  b: '♝',
  n: '♞',
  p: '♟',
};
const PROMO: [string, string][] = [
  ['q', '♕'],
  ['r', '♖'],
  ['b', '♗'],
  ['n', '♘'],
];

export interface ArcCtx {
  arc: Arcade;
  self: string;
  canSend: boolean;
  isMod: boolean;
  room: string;
  events: readonly { username?: string; p?: { k?: unknown; g?: unknown } }[];
  toast: (m: string, t?: 'success' | 'error' | 'info') => void;
  /** open "ask the room" (trivia lives on the room's own card) */
  onTrivia: () => void;
}

// ── the sidebar ───────────────────────────────────────────────────────────

export function ArcadeSidebar({
  c,
  closed,
  onToggle,
}: {
  c: ArcCtx;
  closed: boolean;
  onToggle: () => void;
}) {
  const { t } = useTranslation();
  const cg = chatGames();
  if (!c.arc.ready || !cg) return null;
  const on = !!c.arc.view;
  const turns = myTurnCount(cg, c.arc.st, c.self);
  return (
    <div className={styles.arcSide}>
      <button
        type="button"
        className={`chat-cat${closed ? ' chat-cat--closed' : ''}`}
        aria-expanded={!closed}
        onClick={onToggle}
      >
        <span className="chat-cat-caret">⌄</span>
        {t('chat.arcade.games', { defaultValue: 'Games' })}
      </button>
      {closed ? null : (
        <>
          <button
            type="button"
            className={`chat-chan${on && !c.arc.view?.game && !c.arc.view?.slots ? ' chat-chan--on' : ''}${turns ? ' chat-chan--unread' : ''}`}
            aria-current={on && !c.arc.view?.game ? 'page' : undefined}
            onClick={() => c.arc.open(null)}
          >
            <span className="chat-chan-hash">🎲</span>
            <span className="chat-chan-name">
              {t('chat.arcade.tabName', { defaultValue: 'arcade' })}
            </span>
            {turns ? (
              <span
                className="chat-chan-unread"
                aria-label={t('chat.arcade.turnWaiting', {
                  count: turns,
                  defaultValue_one: '{{count}} waiting on you',
                  defaultValue_other: '{{count}} waiting on you',
                })}
              >
                {turns}
              </span>
            ) : null}
          </button>
          {on
            ? sidebarGames(c.arc.st).map((g) => {
                const mine = c.arc.myMove(g);
                const label = `${g.white || '?'} ${t('chat.arcade.vs', { defaultValue: 'vs' })} ${g.black || t('chat.arcade.seatOpenShort', { defaultValue: 'open' })}`;
                return (
                  <button
                    key={g.id}
                    type="button"
                    className={`chat-thread ${styles.arcSideGame}${c.arc.view?.game === g.id ? ' chat-thread--on' : ''}${mine ? ' chat-thread--turn' : ''}`}
                    title={label}
                    onClick={() => c.arc.open(g.id)}
                  >
                    <span className="chat-thread-branch" />
                    <span className="chat-thread-name">{label}</span>
                    {mine ? <span className="chat-chan-unread">!</span> : null}
                  </button>
                );
              })
            : null}
        </>
      )}
    </div>
  );
}

/** the head while the arcade owns the column: the room controls act on messages, and there are none here */
export function ArcadeHead({ c }: { c: ArcCtx }) {
  const { t } = useTranslation();
  const v = c.arc.view;
  const inside = !!(v?.game || v?.slots);
  const back = t('chat.arcade.backToArcade', { defaultValue: 'Back to the Arcade' });
  return (
    <>
      {inside ? (
        <button
          type="button"
          className="chat-thread-back"
          title={back}
          aria-label={back}
          onClick={() => c.arc.open(null)}
        >
          ←
        </button>
      ) : null}
      <span className="chat-head-title">
        {v?.slots
          ? t('chat.arcade.headSlots', { defaultValue: '🎰 slots' })
          : v?.game
            ? t('chat.arcade.headGame', { defaultValue: '🎲 game' })
            : t('chat.arcade.headArcade', { defaultValue: '🎲 arcade' })}
      </span>
      <span className="chat-head-sub">
        {t('chat.arcade.headSub', {
          defaultValue: 'no server: every board here is folded out of this room’s messages',
        })}
      </span>
    </>
  );
}

// ── shared pieces ─────────────────────────────────────────────────────────

export function Who({
  name,
  glyph,
  turn,
  roomSeat,
}: {
  name?: string;
  glyph: string;
  turn: boolean;
  roomSeat?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <span className={`chat-arc-who${turn ? ' chat-arc-who--turn' : ''}`}>
      <span className="chat-arc-who-dot">{glyph}</span>
      {roomSeat
        ? t('chat.arcade.whoRoom', { defaultValue: '🗳 the room' })
        : name || t('chat.arcade.openSeat', { defaultValue: 'open seat' })}
    </span>
  );
}

/** the trick, made visible: the actual chat messages this board was computed from */
export function Reveal({ c, game }: { c: ArcCtx; game: ArcGame }) {
  const { t } = useTranslation();
  const carriers = carriersOf(c.events, game.id);
  const open = !!c.arc.view?.reveal;
  return (
    <div className={`chat-arc-reveal${open ? ' chat-arc-reveal--open' : ''}`}>
      <button
        type="button"
        className="chat-arc-reveal-btn"
        aria-expanded={open}
        onClick={() => c.arc.setView((v) => (v ? { ...v, reveal: !v.reveal } : v))}
      >
        {t('chat.arcade.foldedFrom', {
          count: carriers.length,
          defaultValue_one: '⚡ no server · this board folded from {{count}} room message',
          defaultValue_other: '⚡ no server · this board folded from {{count}} room messages',
        })}
        <span className="chat-arc-reveal-caret">{open ? '⌃' : '⌄'}</span>
      </button>
      {open ? (
        <>
          <div className="chat-arc-rawnote">
            {t('chat.arcade.revealNote', {
              defaultValue:
                'These are real messages in the Soulseek room. Every SoulSync client folds them into the same position; a plain Soulseek client just sees them as text it ignores.',
            })}
          </div>
          <div className="chat-arc-raw">
            {carriers.length ? (
              carriers.slice(-40).map((e, i) => (
                <div className="chat-arc-rawrow" key={i}>
                  <span className="chat-arc-rawwho">{e.username || '?'}</span>
                  <code>{JSON.stringify(e.p)}</code>
                </div>
              ))
            ) : (
              <div className="chat-arc-rawrow">
                {t('chat.arcade.revealEmpty', { defaultValue: "nothing in this client's log" })}
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}

export function Ack({ c, game }: { c: ArcCtx; game: ArcGame }) {
  const cg = chatGames();
  const a = cg ? ackLine(cg, game, c.self, Date.now()) : null;
  if (!a) return null;
  return <div className={`chat-arc-ack${a.seen ? ' chat-arc-ack--seen' : ''}`}>{a.text}</div>;
}

/** every variant's way out and back in step */
export function SyncActions({ c, game }: { c: ArcCtx; game: ArcGame }) {
  const { t } = useTranslation();
  if (!c.canSend || !seatOf(game, c.self)) return null;
  if (game.desync) {
    return (
      <button
        type="button"
        className="chat-arc-btn chat-arc-btn--go"
        title={t('chat.arcade.acceptHint', {
          defaultValue:
            "Take your opponent's position and carry on: the only thing that unfreezes a disagreement",
        })}
        onClick={() => void c.arc.accept(game.id)}
      >
        {t('chat.arcade.acceptButton', { defaultValue: 'Accept their position' })}
      </button>
    );
  }
  if (game.status !== 'live') return null;
  return (
    <button
      type="button"
      className="chat-arc-btn chat-arc-btn--slim"
      title={t('chat.arcade.syncHint', {
        defaultValue: 'Ask the room where this game actually is',
      })}
      onClick={() => c.arc.sync(game.id, false)}
    >
      {t('chat.arcade.syncButton', { defaultValue: '⟳ Sync' })}
    </button>
  );
}

/** what a seat or a watcher can do at this table */
export function TableActions({
  c,
  game,
  draw = true,
}: {
  c: ArcCtx;
  game: ArcGame;
  draw?: boolean;
}) {
  const { t } = useTranslation();
  const seat = seatOf(game, c.self);
  const out: ReactNode[] = [];
  if (c.canSend && seat && game.status === 'live') {
    if (draw)
      out.push(
        <button
          key="draw"
          type="button"
          className="chat-arc-btn"
          onClick={() => c.arc.draw(game.id)}
        >
          {game.drawOffer && game.drawOffer !== c.self
            ? t('chat.arcade.acceptDraw', { defaultValue: 'Accept draw' })
            : t('chat.arcade.offerDraw', { defaultValue: 'Offer draw' })}
        </button>,
      );
    out.push(
      <button
        key="res"
        type="button"
        className="chat-arc-btn chat-arc-btn--bad"
        onClick={() => void c.arc.resign(game.id)}
      >
        {t('chat.arcade.resign', { defaultValue: 'Resign' })}
      </button>,
    );
  }
  if (canJoin(game, c.self, c.canSend))
    out.push(
      <button
        key="join"
        type="button"
        className="chat-arc-btn chat-arc-btn--go"
        onClick={() => c.arc.join(game.id)}
      >
        {t('chat.arcade.joinThisGame', { defaultValue: 'Join this game' })}
      </button>,
    );
  if (c.canSend && !seat && game.status === 'live' && game.stale)
    out.push(
      <button
        key="claim"
        type="button"
        className="chat-arc-btn"
        onClick={() => c.arc.claim(game.id)}
      >
        {t('chat.arcade.takeIdleSeat', { defaultValue: 'Take the idle seat' })}
      </button>,
    );
  if (canWithdraw(game, c.self, c.canSend))
    out.push(
      <button
        key="cancel"
        type="button"
        className="chat-arc-btn"
        onClick={() => c.arc.cancel(game.id)}
      >
        {t('chat.arcade.withdraw', { defaultValue: 'Withdraw' })}
      </button>,
    );
  const sync = <SyncActions key="sync" c={c} game={game} />;
  return out.length || seatOf(game, c.self) ? (
    <div className="chat-arc-actions">
      {out}
      {sync}
    </div>
  ) : null;
}

export function Ballot({ game, label }: { game: ArcGame; label: (uci: string) => string }) {
  const { t } = useTranslation();
  const cg = chatGames();
  if (!cg?.isRoomTurn(game)) return null;
  const rows = ballot(game);
  if (!rows.length)
    return (
      <div className="chat-arc-note">
        {t('chat.arcade.ballotNone', {
          count: game.voteK,
          defaultValue_one: 'No votes yet. {{count}} people picking the same move commits it.',
          defaultValue_other: 'No votes yet. {{count}} people picking the same move commits it.',
        })}
      </div>
    );
  return (
    <div className="chat-arc-ballot">
      <div className="chat-arc-ballot-head">
        {t('chat.arcade.ballotHead', {
          defaultValue: 'Room ballot · {{count}} to carry',
          count: game.voteK,
        })}
      </div>
      {rows.map((r) => (
        <div className="chat-arc-ballotrow" key={r.uci}>
          <span className="chat-arc-ballotmv">{label(r.uci)}</span>
          <span className="chat-arc-ballotbar">
            <i style={{ width: `${r.pct}%` }} />
          </span>
          <span className="chat-arc-ballotn">
            {r.n}/{game.voteK}
          </span>
        </div>
      ))}
    </div>
  );
}

/** the status line every board ends its top half with */
export function statusText(
  c: ArcCtx,
  game: ArcGame,
  yourMove: string,
  theirs: (who: string) => string,
): string {
  const cg = chatGames()!;
  if (game.status === 'over')
    return game.winner
      ? i18nT('chat.arcade.statusWinner', {
          defaultValue: '{{name}} wins by {{reason}}',
          name: game.winner,
          reason: game.reason,
        })
      : i18nT('chat.arcade.statusDraw', {
          defaultValue: 'Draw: {{reason}}',
          reason: game.reason,
        });
  if (game.desync)
    return i18nT('chat.arcade.statusFrozen', {
      defaultValue:
        'Frozen: a move arrived with a position that disagreed with this one, and neither can be proven right.',
    });
  if (game.status === 'open')
    return i18nT('chat.arcade.statusOpen', { defaultValue: 'Waiting for an opponent to join.' });
  if (c.arc.myMove(game)) return yourMove;
  if (cg.isRoomTurn(game))
    return canVote(cg, game, c.self, c.canSend)
      ? i18nT('chat.arcade.statusRoomChoosingVote', {
          defaultValue: 'The room is choosing: pick a move to vote for it.',
        })
      : i18nT('chat.arcade.statusRoomChoosingPlaying', {
          defaultValue: 'The room is choosing. You are playing against them, so no ballot for you.',
        });
  return theirs(String(cg.toMove(game) ?? i18nT('chat.arcade.them', { defaultValue: 'them' })));
}

// ── the lobby ─────────────────────────────────────────────────────────────

export function ArcadeLobby({ c }: { c: ArcCtx }) {
  const { t } = useTranslation();
  const cg = chatGames()!;
  const { arc } = c;
  const b = lobbyBuckets(arc.st, c.self);
  const yours = myTurnCount(cg, arc.st, c.self);
  if (!arc.bank) arc.loadBank();
  const empty = !b.mine.length && !b.open.length && !b.live.length && !b.done.length;

  const card = (g: ArcGame) => {
    const toMove = cg.toMove(g);
    const badge = cardBadge(cg, g, c.self);
    const actions: ReactNode[] = [];
    if (canJoin(g, c.self, c.canSend))
      actions.push(
        <button
          key="j"
          type="button"
          className="chat-arc-btn chat-arc-btn--go"
          onClick={() => c.arc.join(g.id)}
        >
          {t('chat.arcade.join', { defaultValue: 'Join' })}
        </button>,
      );
    if (g.status === 'live' && !seatOf(g, c.self) && g.stale && c.canSend)
      actions.push(
        <button
          key="c"
          type="button"
          className="chat-arc-btn"
          title={t('chat.arcade.claimHint', {
            defaultValue: 'This seat has been idle for 24 hours: take it over',
          })}
          onClick={() => c.arc.claim(g.id)}
        >
          {t('chat.arcade.takeSeat', { defaultValue: 'Take the seat' })}
        </button>,
      );
    if (canWithdraw(g, c.self, c.canSend))
      actions.push(
        <button
          key="w"
          type="button"
          className="chat-arc-btn"
          title={t('chat.arcade.withdrawHint', {
            defaultValue: 'Take the table away: nobody joined, so nobody wins',
          })}
          onClick={() => c.arc.cancel(g.id)}
        >
          {t('chat.arcade.withdraw', { defaultValue: 'Withdraw' })}
        </button>,
      );
    if (c.isMod)
      actions.unshift(
        <button
          key="k"
          type="button"
          className="chat-line-reply"
          title={t('chat.arcade.killHint', {
            defaultValue: 'End this game for everyone (moderator)',
          })}
          aria-label={t('chat.arcade.killAria', {
            defaultValue: 'End this game for everyone',
          })}
          onClick={() => void c.arc.kill(g.id)}
        >
          🛑
        </button>,
      );
    const label = `${g.white || t('chat.arcade.openSeat', { defaultValue: 'open seat' })} ${t('chat.arcade.vs', { defaultValue: 'vs' })} ${g.black || t('chat.arcade.openSeat', { defaultValue: 'open seat' })}`;
    return (
      // the card opens the board; its own buttons sit beside, not inside, the open button
      <div key={g.id} className={`chat-arc-card${seatOf(g, c.self) ? ' chat-arc-card--mine' : ''}`}>
        <button
          type="button"
          className={styles.arcCardOpen}
          aria-label={t('chat.arcade.openTableAria', {
            defaultValue: 'Open {{variant}}: {{label}}',
            variant: VARIANT_NAME[g.variant] ?? g.variant,
            label,
          })}
          onClick={() => c.arc.open(g.id)}
        >
          <span className="chat-arc-card-top">
            <Who name={g.white} glyph="♔" turn={!!toMove && toMove === g.white} />
            <span className="chat-arc-vs">{t('chat.arcade.vs', { defaultValue: 'vs' })}</span>
            <Who name={g.black} glyph="♚" turn={!!toMove && toMove === g.black} />
          </span>
          <span className="chat-arc-card-sub">
            {g.variant}
            {t('chat.arcade.cardMove', {
              defaultValue: ' · move {{move}}',
              move: Math.floor(g.ply / 2) + 1,
            })}
            {g.wager
              ? t('chat.arcade.cardStake', {
                  defaultValue: ' · 🪙{{amount}} stake',
                  amount: g.wager,
                })
              : ''}
            {g.isPrivate ? t('chat.arcade.cardPrivate', { defaultValue: ' · private' }) : ''}
            {g.partial ? t('chat.arcade.cardPartial', { defaultValue: ' · joined mid-game' }) : ''}
          </span>
          {badge ? (
            <span className={`chat-arc-badge chat-arc-badge--${badge.kind}`}>{badge.text}</span>
          ) : null}
        </button>
        {actions.length ? <span className="chat-arc-card-actions">{actions}</span> : null}
      </div>
    );
  };
  const section = (title: string, list: ArcGame[]) =>
    list.length ? (
      <>
        <div className="chat-arc-sectitle">
          {title}
          <span className="chat-arc-count">{list.length}</span>
        </div>
        {list.map(card)}
      </>
    ) : null;
  const tile = (key: string, icon: string, name: string, blurb: string, go: () => void) => (
    <button key={key} type="button" className="chat-arc-tile" onClick={go}>
      <span className="chat-arc-tile-icon">{icon}</span>
      <span className="chat-arc-tile-name">{name}</span>
      <span className="chat-arc-tile-blurb">{blurb}</span>
    </button>
  );
  const ladder = cg.ratings(arc.st);

  return (
    <div className="chat-arc-lobby">
      <div className="chat-arc-hero">
        <div className={`chat-arc-hero-top ${styles.arcHeroTop}`}>
          <div>
            <div className="chat-arc-hero-title">
              {t('chat.arcade.heroTitle', { defaultValue: 'The Arcade' })}
            </div>
            <div className="chat-arc-hero-sub">
              {t('chat.arcade.heroSub', {
                defaultValue:
                  "No server anywhere. Every board here is folded out of chat messages in this Soulseek room: your client and your opponent's each work it out independently.",
              })}
            </div>
          </div>
          <div
            className="chat-arc-purse"
            title={t('chat.arcade.purseHint', {
              defaultValue:
                'Play money, kept on this machine. Topped back up to the daily allowance at midnight if you are below it; anything you win above it, you keep.',
            })}
          >
            <span className="chat-arc-purse-coin">🪙</span>
            <span className="chat-arc-purse-amt">
              {arc.bank ? arc.bank.balance.toLocaleString() : '·····'}
            </span>
            <span className="chat-arc-purse-sub">
              {t('chat.arcade.playMoney', { defaultValue: 'play money' })}
            </span>
          </div>
        </div>
        {yours ? (
          <div className="chat-arc-hero-turn">
            {t('chat.arcade.gamesWaiting', {
              count: yours,
              defaultValue_one: '{{count}} game waiting on you',
              defaultValue_other: '{{count}} games waiting on you',
            })}
          </div>
        ) : null}
      </div>
      {c.canSend ? (
        <>
          <div className="chat-arc-stakes">
            <span className="chat-arc-stakes-lab">
              {t('chat.arcade.tableStake', { defaultValue: 'table stake' })}
            </span>
            {STAKES.map((s) => (
              <button
                key={s}
                type="button"
                className={`chat-arc-btn${s === arc.stake ? ' chat-arc-btn--go' : ''}`}
                aria-pressed={s === arc.stake}
                onClick={() => arc.setStake(s)}
              >
                {s ? `🪙${s}` : t('chat.arcade.stakeNone', { defaultValue: 'none' })}
              </button>
            ))}
            <span className="chat-arc-stakes-note">
              {t('chat.arcade.stakesNote', {
                defaultValue: "winner takes it from the loser's bank",
              })}
            </span>
          </div>
          <div className="chat-arc-tiles">
            {tile(
              'chess',
              '♟',
              VARIANT_NAME.chess,
              t('chat.arcade.blurbChess', { defaultValue: 'turn by turn, no clock' }),
              () => void arc.newGame('w'),
            )}
            {tile(
              'c4',
              '🔴',
              VARIANT_NAME.connect4,
              t('chat.arcade.blurbConnect4', { defaultValue: 'four in a row, quick' }),
              () => void arc.newGame('w', 'connect4'),
            )}
            {tile(
              'bs',
              '🚢',
              VARIANT_NAME.battleship,
              t('chat.arcade.blurbBattleship', {
                defaultValue: 'hidden fleets, checked at the end',
              }),
              () => void arc.newGame('w', 'battleship'),
            )}
            {tile(
              'oth',
              '⚫',
              VARIANT_NAME.othello,
              t('chat.arcade.blurbOthello', { defaultValue: 'flank and flip: corners are king' }),
              () => void arc.newGame('w', 'othello'),
            )}
            {tile(
              'gmk',
              '⚪',
              VARIANT_NAME.gomoku,
              t('chat.arcade.blurbGomoku', { defaultValue: 'five stones in a row wins' }),
              () => void arc.newGame('w', 'gomoku'),
            )}
            {tile(
              'room',
              '🗳',
              t('chat.arcade.tileRoom', { defaultValue: 'You vs the room' }),
              t('chat.arcade.blurbRoom', { defaultValue: 'everyone else votes their move' }),
              () => void arc.newGame('w', null, true),
            )}
            {tile(
              'triv',
              '🎓',
              t('chat.arcade.tileTrivia', { defaultValue: 'Trivia' }),
              t('chat.arcade.blurbTrivia', { defaultValue: 'first right answer takes the pot' }),
              c.onTrivia,
            )}
            {tile(
              'slots',
              '🎰',
              t('chat.arcade.tileSlots', { defaultValue: 'Slots' }),
              t('chat.arcade.blurbSlots', { defaultValue: 'solo, against your own luck' }),
              arc.openSlots,
            )}
          </div>
          <div className="chat-arc-tilefoot">
            {t('chat.arcade.tilefootBefore', { defaultValue: 'Chess starts you as white:' })}{' '}
            <button type="button" className="chat-arc-inline" onClick={() => void arc.newGame('b')}>
              {t('chat.arcade.tilefootOpenBlack', { defaultValue: 'open one as black' })}
            </button>{' '}
            {t('chat.arcade.tilefootAfter', { defaultValue: 'instead.' })}
          </div>
        </>
      ) : (
        <div className="chat-arc-note">
          {t('chat.arcade.adminOnly', {
            defaultValue:
              'Sending is admin-only on this server, so you can watch every game here but not play.',
          })}
        </div>
      )}
      {empty ? (
        <div className="chat-arc-blank">
          {t('chat.arcade.emptyLobby', {
            defaultValue:
              'Nothing on the tables yet. Start something and it shows up for everyone in the room.',
          })}
        </div>
      ) : (
        <>
          {section(t('chat.arcade.sectionMine', { defaultValue: 'Your games' }), b.mine)}
          {section(
            t('chat.arcade.sectionOpen', { defaultValue: 'Looking for an opponent' }),
            b.open,
          )}
          {section(t('chat.arcade.sectionLive', { defaultValue: 'In progress' }), b.live)}
          {section(t('chat.arcade.sectionDone', { defaultValue: 'Finished' }), b.done.slice(0, 10))}
          {b.cold.length ? (
            arc.showCold ? (
              section(
                t('chat.arcade.sectionCold', { defaultValue: 'Gone cold: nobody joined' }),
                b.cold,
              )
            ) : (
              <button type="button" className="chat-arc-cold-line" onClick={arc.toggleCold}>
                {t('chat.arcade.coldHidden', {
                  count: b.cold.length,
                  defaultValue_one: '🧊 {{count}} cold table hidden: nobody joined · show',
                  defaultValue_other: '🧊 {{count}} cold tables hidden: nobody joined · show',
                })}
              </button>
            )
          ) : null}
        </>
      )}
      {ladder.length ? (
        <>
          <div className="chat-arc-sectitle">
            {t('chat.arcade.ladderTitle', { defaultValue: 'Room ladder' })}
            <span className="chat-arc-count">{ladder.length}</span>
          </div>
          <div className="chat-arc-ladder">
            {ladder.slice(0, 15).map((r, i) => (
              <div
                key={r.name}
                className={`chat-arc-ladrow${r.name === c.self ? ' chat-arc-ladrow--me' : ''}`}
              >
                <span className="chat-arc-ladno">{i + 1}</span>
                <span className="chat-arc-ladname">{r.name}</span>
                <span className="chat-arc-ladwl">
                  {t('chat.arcade.ladderRecord', {
                    defaultValue: '{{wins}}W {{losses}}L {{draws}}D',
                    wins: r.wins,
                    losses: r.losses,
                    draws: r.draws,
                  })}
                </span>
                <span className="chat-arc-ladelo">{r.rating}</span>
              </div>
            ))}
            <div className="chat-arc-ladnote">
              {t('chat.arcade.ladderNote', {
                defaultValue: 'Elo from {{note}}',
                note: eloNote(),
              })}
            </div>
          </div>
        </>
      ) : null}
    </div>
  );
}

// ── chess ─────────────────────────────────────────────────────────────────

/** move list in real algebraic notation, from the game's OWN start (adopted mid-stream games number from the real move) */
function sanRows(E: ChessEngineModule, game: ArcGame): { no: number; w: string; b: string }[] {
  let walk = E.fromFEN(game.startFen || E.START_FEN) || E.newGame();
  const rows: { no: number; w: string; b: string }[] = [];
  let pending: { no: number; w: string; b: string } | null = null;
  for (const uci of game.moves) {
    const mv = E.uciToMove(walk, uci);
    if (!mv) continue;
    const san = E.toSAN(walk, mv);
    const no = walk.fullmove;
    if (walk.turn === 'w') {
      pending = { no, w: san, b: '' };
      rows.push(pending);
    } else if (pending && pending.no === no) {
      pending.b = san;
    } else {
      pending = { no, w: '…', b: san }; // resumed on black's move
      rows.push(pending);
    }
    walk = E.makeMove(walk, mv);
  }
  return rows;
}

function pgnOf(E: ChessEngineModule, game: ArcGame, room: string): string {
  return E.toPGN(
    game.moves,
    {
      White: game.white || '?',
      Black: game.black || '?',
      Result: game.result || '*',
      Site: `Soulseek/${room || 'SoulSync'}`,
    },
    game.startFen,
  );
}

export function ChessBoard({ c, game }: { c: ArcCtx; game: ArcGame }) {
  const { t } = useTranslation();
  const E = chessEngine()!;
  const cg = chatGames()!;
  const { arc } = c;
  const v = arc.view!;
  const [dragFrom, setDragFrom] = useState(-1);
  const pos = E.fromFEN(game.fen);
  if (!pos)
    return (
      <div className="chat-empty">
        {t('chat.arcade.boardUnreadable', { defaultValue: 'This board could not be read.' })}
      </div>
    );
  const mySeat = seatOf(game, c.self);
  const voting = canVote(cg, game, c.self, c.canSend);
  const myMove = arc.myMove(game);
  const active = myMove || voting;
  // voting, the side you pick for is the room's, not yours
  const actSide = voting ? game.roomSeat : mySeat;
  const legal = active ? E.legalMoves(pos) : [];
  const dests = new Set(v.sel >= 0 ? legal.filter((m) => m.from === v.sel).map((m) => m.to) : []);
  const last = game.moves.at(-1);
  const lastMove = last
    ? { from: E.fromAlg(last.slice(0, 2)), to: E.fromAlg(last.slice(2, 4)) }
    : null;
  let checkSq = -1;
  if (E.inCheck(pos, pos.turn)) {
    const king = pos.turn === 'w' ? 'K' : 'k';
    for (let s = 0; s < 128; s++) {
      if (!E.onBoard(s)) {
        s += 7;
        continue;
      }
      if (pos.board[s] === king) {
        checkSq = s;
        break;
      }
    }
  }

  /** a move from a to b: asks for the piece when a pawn promotes (under-promotion is sometimes the only win) */
  const tryMove = (from: number, to: number): boolean => {
    if (legal.some((m) => m.from === from && m.to === to && m.promo)) {
      arc.setView((x) => (x ? { ...x, promo: { from, to } } : x));
      return true;
    }
    const uci = E.toAlg(from) + E.toAlg(to);
    if (!E.uciToMove(pos, uci)) return false;
    arc.play(game, uci);
    return true;
  };
  const click = (sq: number) => {
    if (game.status !== 'live' || !active || !c.canSend) return; // spectators just look
    if (v.sel >= 0 && tryMove(v.sel, sq)) return;
    const piece = pos.board[sq];
    arc.setView((x) =>
      x ? { ...x, sel: piece && E.colorOf(piece) === actSide ? (x.sel === sq ? -1 : sq) : -1 } : x,
    );
  };

  const ranks = v.flip ? [0, 1, 2, 3, 4, 5, 6, 7] : [7, 6, 5, 4, 3, 2, 1, 0];
  const files = v.flip ? [7, 6, 5, 4, 3, 2, 1, 0] : [0, 1, 2, 3, 4, 5, 6, 7];
  const toMove = cg.toMove(game);
  const top = v.flip ? { n: game.white, g: '♔', seat: 'w' } : { n: game.black, g: '♚', seat: 'b' };
  const bottom = v.flip
    ? { n: game.black, g: '♚', seat: 'b' }
    : { n: game.white, g: '♔', seat: 'w' };
  const rows = sanRows(E, game);
  const inCheck = E.inCheck(pos, pos.turn);
  const status = statusText(
    c,
    game,
    inCheck
      ? t('chat.arcade.statusYourMoveCheck', { defaultValue: 'Your move. You are in check.' })
      : t('chat.arcade.statusYourMove', { defaultValue: 'Your move.' }),
    (who) =>
      inCheck
        ? t('chat.arcade.statusWaitingCheck', {
            defaultValue: 'Waiting on {{who}}. They are in check.',
            who,
          })
        : t('chat.arcade.statusWaiting', { defaultValue: 'Waiting on {{who}}.', who }),
  );
  const label = (uci: string) => {
    const mv = E.uciToMove(pos, uci);
    return mv ? E.toSAN(pos, mv) : uci;
  };

  return (
    <div className="chat-arc-board-wrap">
      <div className="chat-arc-players">
        <Who
          name={top.n}
          glyph={top.g}
          turn={toMove === top.n}
          roomSeat={game.roomSeat === top.seat}
        />
      </div>
      <div
        className={`chat-arc-board${game.status === 'over' ? ' chat-arc-board--over' : ''}`}
        role="grid"
        aria-label={t('chat.arcade.chessBoardAria', { defaultValue: 'Chess board' })}
      >
        {ranks.flatMap((r) =>
          files.map((f) => {
            const sq = E.sqOf(f, r);
            const piece = pos.board[sq];
            let cls = `chat-arc-sq chat-arc-sq--${(f + r) % 2 === 1 ? 'light' : 'dark'}`;
            if (sq === v.sel) cls += ' chat-arc-sq--sel';
            if (dests.has(sq)) cls += piece ? ' chat-arc-sq--take' : ' chat-arc-sq--dest';
            if (lastMove && (sq === lastMove.from || sq === lastMove.to))
              cls += ' chat-arc-sq--last';
            if (sq === checkSq) cls += ' chat-arc-sq--check';
            const draggable =
              !!piece && active && E.colorOf(piece) === actSide && game.status === 'live';
            return (
              <div
                key={sq}
                className={cls}
                role="gridcell"
                title={E.toAlg(sq)}
                aria-label={`${E.toAlg(sq)}${piece ? ` ${piece}` : ''}`}
                draggable={draggable}
                onClick={() => click(sq)}
                // drag is an extra way in; click-to-move is the one a phone has
                onDragStart={(e) => {
                  setDragFrom(sq);
                  arc.setView((x) => (x ? { ...x, sel: sq } : x));
                  try {
                    e.dataTransfer.setData('text/plain', String(sq));
                  } catch {
                    /* fine */
                  }
                }}
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault();
                  if (game.status === 'live' && dragFrom >= 0 && c.canSend && active)
                    tryMove(dragFrom, sq);
                  setDragFrom(-1);
                }}
              >
                {piece ? (
                  <span
                    className={`chat-arc-pc chat-arc-pc--${E.colorOf(piece) === 'w' ? 'w' : 'b'}`}
                  >
                    {GLYPH[piece]}
                  </span>
                ) : null}
              </div>
            );
          }),
        )}
      </div>
      <div className="chat-arc-players">
        <Who
          name={bottom.n}
          glyph={bottom.g}
          turn={toMove === bottom.n}
          roomSeat={game.roomSeat === bottom.seat}
        />
        <button
          type="button"
          className="chat-arc-btn chat-arc-btn--slim"
          title={t('chat.arcade.flipBoard', { defaultValue: 'Flip the board' })}
          aria-label={t('chat.arcade.flipBoard', { defaultValue: 'Flip the board' })}
          onClick={() => arc.setView((x) => (x ? { ...x, flip: !x.flip } : x))}
        >
          ⇅
        </button>
      </div>
      {v.promo ? (
        <div className="chat-arc-promo">
          <span>{t('chat.arcade.promoteTo', { defaultValue: 'Promote to' })}</span>
          {PROMO.map(([p, glyph]) => (
            <button
              key={p}
              type="button"
              className="chat-arc-promobtn"
              aria-label={t('chat.arcade.promoteAria', {
                defaultValue: 'Promote to {{piece}}',
                piece: p,
              })}
              onClick={() => {
                const pr = v.promo!;
                arc.setView((x) => (x ? { ...x, promo: null, sel: -1 } : x));
                arc.play(game, E.toAlg(pr.from) + E.toAlg(pr.to) + p);
              }}
            >
              {glyph}
            </button>
          ))}
          <button
            type="button"
            className="chat-arc-btn"
            onClick={() => arc.setView((x) => (x ? { ...x, promo: null, sel: -1 } : x))}
          >
            {t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>
        </div>
      ) : null}
      {game.drawOffer && game.status === 'live' ? (
        <div className="chat-arc-note">
          {t('chat.arcade.drawOffered', {
            defaultValue: '{{name}} offered a draw.',
            name: game.drawOffer,
          })}
        </div>
      ) : null}
      {game.partial ? (
        <div className="chat-arc-note">
          {t('chat.arcade.partialNoteChess', {
            defaultValue:
              'Picked up mid-game: the room archive had already rolled past the opening, so the move list starts where this client joined (numbered from the real move, not from 1).',
          })}
        </div>
      ) : null}
      <Ballot game={game} label={label} />
      <div className="chat-arc-status" role="status">
        {status}
      </div>
      <Ack c={c} game={game} />
      <TableActions c={c} game={game} />
      <div className="chat-arc-moves">
        {rows.length ? (
          rows.map((r, i) => (
            <div className="chat-arc-moverow" key={i}>
              <span className="chat-arc-moveno">{r.no}.</span>
              <span>{r.w}</span>
              <span>{r.b}</span>
            </div>
          ))
        ) : (
          <div className="chat-arc-moverow chat-arc-moverow--none">
            {t('chat.arcade.noMoves', { defaultValue: 'no moves yet' })}
          </div>
        )}
      </div>
      <div className="chat-arc-exports">
        <button
          type="button"
          className="chat-arc-btn chat-arc-btn--slim"
          title={t('chat.arcade.pgnDownloadHint', {
            defaultValue: 'Download a .pgn: it opens in Lichess like any other game',
          })}
          onClick={() => {
            try {
              const url = URL.createObjectURL(
                new Blob([pgnOf(E, game, c.room)], { type: 'application/x-chess-pgn' }),
              );
              const a = document.createElement('a');
              a.href = url;
              a.download = `soulsync-${game.id}.pgn`;
              document.body.appendChild(a);
              a.click();
              a.remove();
              setTimeout(() => URL.revokeObjectURL(url), 1000);
            } catch {
              c.toast(
                t('chat.arcade.pgnError', { defaultValue: 'Could not build the PGN' }),
                'error',
              );
            }
          }}
        >
          {t('chat.arcade.pgnButton', { defaultValue: '⤓ PGN' })}
        </button>
        <button
          type="button"
          className="chat-arc-btn chat-arc-btn--slim"
          onClick={() => {
            if (!navigator.clipboard?.writeText) {
              c.toast(
                t('chat.arcade.clipboardError', {
                  defaultValue: 'Clipboard unavailable in this browser',
                }),
                'error',
              );
              return;
            }
            void navigator.clipboard.writeText(pgnOf(E, game, c.room)).then(
              () => c.toast(t('chat.arcade.pgnCopied', { defaultValue: 'PGN copied' }), 'success'),
              () =>
                c.toast(t('chat.arcade.copyError', { defaultValue: 'Could not copy' }), 'error'),
            );
          }}
        >
          {t('chat.arcade.copyPgn', { defaultValue: 'Copy PGN' })}
        </button>
      </div>
      <Reveal c={c} game={game} />
    </div>
  );
}

export type BoardFor = (p: { c: ArcCtx; game: ArcGame }) => ReactNode;

/** the column while the arcade is open: the lobby, a board, or the slots */
export function ArcadeView({
  c,
  boards,
  slots,
}: {
  c: ArcCtx;
  boards: Record<string, BoardFor>;
  slots?: ReactNode;
}) {
  const { t } = useTranslation();
  const v = c.arc.view;
  if (!v) return null;
  if (v.slots) return <div className="chat-scroll">{slots ?? null}</div>;
  // a table we just opened isn't folded until its echo lands: the lobby meanwhile, as chat.js
  const game = c.arc.game;
  if (!game)
    return (
      <div className="chat-scroll">
        <ArcadeLobby c={c} />
      </div>
    );
  const Board = boards[game.variant];
  return (
    <div className="chat-scroll">
      {Board ? (
        <Board c={c} game={game} />
      ) : (
        <div className="chat-empty">
          {t('chat.arcade.boardMissing', {
            defaultValue: "This client can't draw a {{variant}} board.",
            variant: game.variant,
          })}
        </div>
      )}
    </div>
  );
}

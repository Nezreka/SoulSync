/**
 * Battleship (chat.js's board, same classes): lay out your fleet, commit
 * its fingerprint, then fire at their waters while your client answers
 * their shots on its own. the layout stays in this browser until the end.
 */
import { useState, type KeyboardEvent } from 'react';

import { useTranslation } from '@/i18n';

import type { ArcGame } from '../-chat.arcade';

import { chatGames, seatOf } from '../-chat.arcade';
import {
  BS_FLEET,
  BS_H,
  BS_W,
  EMPTY_BOARD,
  NEW_DRAFT,
  cellName,
  placeAt,
  placedCount,
  randomBoard,
  readFen,
  secretKey,
  type Draft,
} from '../-chat.battleship';
import { readSecret } from '../-use-arcade';
import { store } from '../-use-chat';
import { Reveal, TableActions, type ArcCtx } from './chat-arcade';

function keyed(go: () => void) {
  return (e: KeyboardEvent) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      go();
    }
  };
}

type ChatHash = { salt: () => string; commit: (salt: string, payload: string) => string };

export function BattleshipBoard({ c, game }: { c: ArcCtx; game: ArcGame }) {
  // a fresh draft per game: switching tables never carries a layout across
  return <Battleship key={game.id} c={c} game={game} />;
}

function Battleship({ c, game }: { c: ArcCtx; game: ArcGame }) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<Draft>(NEW_DRAFT);
  const st = readFen(game.fen);
  if (!st)
    return (
      <div className="chat-empty">
        {t('chat.arcade.boardUnreadable', { defaultValue: 'This board could not be read.' })}
      </div>
    );
  const seat = seatOf(game, c.self);
  const foe = seat === 'w' ? 'b' : 'w';
  const secret = readSecret(game.id);
  const committed = seat ? !!st.commits[seat] : false;

  // ── laying out the fleet ──
  if (seat && !committed) {
    const placed = placedCount(draft.board);
    const nextShip = BS_FLEET[draft.next];
    const place = (i: number) => {
      const r = placeAt(draft, i);
      if (r.error) c.toast(r.error, 'error');
      setDraft(r.draft);
    };
    const commit = () => {
      const H = (globalThis as { ChatHash?: ChatHash }).ChatHash;
      if (placedCount(draft.board) !== BS_FLEET.length || !H) return;
      const salt = H.salt();
      // saved BEFORE the send: a crash between must never lose the fleet the
      // room now holds a fingerprint of. the draft goes only if it went out
      store.set(secretKey(game.id), JSON.stringify({ salt, board: draft.board }));
      if (c.arc.move(game.id, `c:${H.commit(salt, draft.board)}`)) setDraft(NEW_DRAFT);
    };
    return (
      <div className="chat-arc-board-wrap">
        <div className="chat-bs-title">
          {t('chat.arcade.bsLayTitle', { defaultValue: 'Lay out your fleet' })}
        </div>
        <div
          className="chat-bs-grid chat-bs-grid--own"
          role="grid"
          aria-label={t('chat.arcade.bsLayAria', { defaultValue: 'Your fleet, being laid out' })}
        >
          {Array.from({ length: BS_W * BS_H }, (_, i) => (
            <div
              key={i}
              className={`chat-bs-cell${draft.board[i] !== '.' ? ' chat-bs-cell--ship' : ''}`}
              role="button"
              tabIndex={0}
              title={cellName(i)}
              aria-label={
                draft.board[i] !== '.'
                  ? t('chat.arcade.bsCellShipAria', {
                      defaultValue: '{{cell}}, ship: pick it up',
                      cell: cellName(i),
                    })
                  : cellName(i)
              }
              onClick={() => place(i)}
              onKeyDown={keyed(() => place(i))}
            />
          ))}
        </div>
        <div className="chat-bs-fleetbar">
          {BS_FLEET.map((sh, n) => {
            const set = draft.board.includes(sh.id);
            return (
              <span
                key={sh.id}
                className={`chat-bs-ship${set ? ' chat-bs-ship--set' : ''}${n === draft.next && !set ? ' chat-bs-ship--next' : ''}`}
              >
                {sh.name} <b>{sh.len}</b>
              </span>
            );
          })}
        </div>
        <div className="chat-arc-actions">
          <button
            type="button"
            className="chat-arc-btn"
            onClick={() => setDraft({ ...draft, board: randomBoard(), next: BS_FLEET.length })}
          >
            {t('chat.arcade.bsRandom', { defaultValue: '🎲 Random' })}
          </button>
          <button
            type="button"
            className="chat-arc-btn"
            title={t('chat.arcade.bsRotateHint', { defaultValue: 'Which way the next ship lies' })}
            onClick={() => setDraft({ ...draft, horiz: !draft.horiz })}
          >
            {draft.horiz
              ? t('chat.arcade.bsRotateAcross', { defaultValue: '↻ Rotate: laying ↔ across' })
              : t('chat.arcade.bsRotateDown', { defaultValue: '↻ Rotate: laying ↕ down' })}
          </button>
          <button
            type="button"
            className="chat-arc-btn"
            onClick={() => setDraft({ ...draft, board: EMPTY_BOARD, next: 0 })}
          >
            {t('chat.arcade.bsClear', { defaultValue: 'Clear' })}
          </button>
          {placed === BS_FLEET.length ? (
            <button type="button" className="chat-arc-btn chat-arc-btn--go" onClick={commit}>
              {t('chat.arcade.bsCommit', { defaultValue: 'Commit fleet' })}
            </button>
          ) : null}
        </div>
        <TableActions c={c} game={game} draw={false} />
        <div className="chat-arc-note">
          {t('chat.arcade.bsLayoutNote', {
            defaultValue:
              'Your layout stays on this machine. Only a fingerprint of it goes to the room now: the fleet itself is revealed at the end, and every answer you gave is checked against it.',
          })}
        </div>
        <div className="chat-arc-status" role="status">
          {nextShip && placed < BS_FLEET.length
            ? draft.horiz
              ? t('chat.arcade.bsPlacePromptAcross', {
                  defaultValue:
                    'Place your {{ship}} ({{len}} cells, lying across): click where it starts. Click a placed ship to pick it up again.',
                  ship: nextShip.name,
                  len: nextShip.len,
                })
              : t('chat.arcade.bsPlacePromptDown', {
                  defaultValue:
                    'Place your {{ship}} ({{len}} cells, lying down): click where it starts. Click a placed ship to pick it up again.',
                  ship: nextShip.name,
                  len: nextShip.len,
                })
            : t('chat.arcade.bsFleetReady', { defaultValue: 'Fleet ready: commit when you are.' })}
        </div>
        <Reveal c={c} game={game} />
      </div>
    );
  }

  // ── the battle ──
  const bothIn = !!(st.commits.w && st.commits.b);
  const myShots = (seat ? st.shots[seat] : st.shots.w) ?? [];
  const myResults = (seat ? st.results[seat] : st.results.w) ?? [];
  const theirShots = (seat ? st.shots[foe] : st.shots.b) ?? [];
  const ourBoard = secret?.board ?? EMPTY_BOARD;
  const canFire =
    bothIn &&
    !!seat &&
    !st.pending &&
    !st.sunkAll &&
    st.turn === seat &&
    game.status === 'live' &&
    c.canSend;

  let status: string;
  if (game.status === 'over') {
    status =
      game.reason === 'cheating'
        ? t('chat.arcade.bsWinCheat', {
            defaultValue: '{{name}} wins: the other fleet did not match what was committed',
            name: game.winner,
          })
        : t('chat.arcade.bsWinSunk', {
            defaultValue: '{{name}} wins: fleet sunk',
            name: game.winner,
          });
  } else if (!bothIn)
    status = t('chat.arcade.bsWaitingLayout', {
      defaultValue: 'Waiting for the other fleet to be laid out.',
    });
  else if (st.sunkAll)
    status = t('chat.arcade.bsAllDown', {
      defaultValue: 'All ships down. Both fleets are being revealed and checked.',
    });
  else if (st.pending)
    status =
      st.pending === seat
        ? t('chat.arcade.bsAnswering', { defaultValue: 'Answering…' })
        : t('chat.arcade.bsWaitingAnswer', { defaultValue: 'Waiting for their answer.' });
  else if (seat && st.turn === seat)
    status = t('chat.arcade.bsYourShot', {
      defaultValue: 'Your shot: pick a square in their waters.',
    });
  else
    status = t('chat.arcade.statusWaiting', {
      defaultValue: 'Waiting on {{who}}.',
      who: chatGames()?.toMove(game) || t('chat.arcade.them', { defaultValue: 'them' }),
    });
  const markLabel = (mark: string) =>
    mark === 'miss'
      ? t('chat.arcade.bsMarkMiss', { defaultValue: 'miss' })
      : mark === 'hit'
        ? t('chat.arcade.bsMarkHit', { defaultValue: 'hit' })
        : mark === 'sunk'
          ? t('chat.arcade.bsMarkSunk', { defaultValue: 'sunk' })
          : mark;

  return (
    <div className="chat-arc-board-wrap">
      <div className="chat-bs-title">
        {t('chat.arcade.bsTheirWaters', { defaultValue: 'Their waters' })}
      </div>
      <div
        className="chat-bs-grid chat-bs-grid--foe"
        role="grid"
        aria-label={t('chat.arcade.bsTheirWaters', { defaultValue: 'Their waters' })}
      >
        {Array.from({ length: BS_W * BS_H }, (_, sq) => {
          const at = myShots.indexOf(sq);
          const mark = at >= 0 ? (myResults[at] ?? '') : '';
          const live = canFire && at < 0;
          const fire = () => c.arc.move(game.id, `s:${cellName(sq)}`);
          return (
            <div
              key={sq}
              className={`chat-bs-cell${mark === 'miss' ? ' chat-bs-cell--miss' : mark === 'hit' || mark === 'sunk' ? ' chat-bs-cell--hit' : ''}${live ? ' chat-bs-cell--fire' : ''}`}
              title={cellName(sq)}
              {...(live
                ? {
                    role: 'button',
                    tabIndex: 0,
                    'aria-label': t('chat.arcade.bsFireAt', {
                      defaultValue: 'Fire at {{cell}}',
                      cell: cellName(sq),
                    }),
                    onClick: fire,
                    onKeyDown: keyed(fire),
                  }
                : {
                    'aria-label': mark ? `${cellName(sq)}: ${markLabel(mark)}` : cellName(sq),
                  })}
            />
          );
        })}
      </div>
      <div className="chat-bs-title">
        {t('chat.arcade.bsYourFleet', { defaultValue: 'Your fleet' })}
        {secret ? null : (
          <span className="chat-bs-lost">
            {' '}
            {t('chat.arcade.bsLostLayout', {
              defaultValue: '(this browser no longer has your layout: it was stored locally)',
            })}
          </span>
        )}
      </div>
      <div
        className="chat-bs-grid chat-bs-grid--own"
        role="grid"
        aria-label={t('chat.arcade.bsYourFleet', { defaultValue: 'Your fleet' })}
      >
        {Array.from({ length: BS_W * BS_H }, (_, o) => {
          const ship = ourBoard[o] !== '.';
          const shot = theirShots.includes(o);
          return (
            <div
              key={o}
              className={`chat-bs-cell${ship ? ' chat-bs-cell--ship' : ''}${shot ? (ship ? ' chat-bs-cell--hit' : ' chat-bs-cell--miss') : ''}`}
              title={cellName(o)}
            />
          );
        })}
      </div>
      <div className="chat-arc-status" role="status">
        {status}
      </div>
      <TableActions c={c} game={game} draw={false} />
      <Reveal c={c} game={game} />
    </div>
  );
}

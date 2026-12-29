/**
 * the arcade's grid games (chat.js's Connect 4, Othello and Gomoku boards,
 * same classes), on the shell chess uses: players, board, ballot, status,
 * "have they seen it", actions, reveal. a playable cell is a keyboard
 * button; the fold says what a drop or a stone produces.
 */
import type { KeyboardEvent } from 'react';

import { useTranslation } from '@/i18n';

import type { ArcGame } from '../-chat.arcade';

import { canVote, chatGames } from '../-chat.arcade';
import { Ack, Ballot, Reveal, statusText, TableActions, Who, type ArcCtx } from './chat-arcade';

/** a cell you can play: click, or Enter / Space */
function playProps(label: string, go: () => void) {
  return {
    role: 'button',
    tabIndex: 0,
    'aria-label': label,
    onClick: go,
    onKeyDown: (e: KeyboardEvent) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        go();
      }
    },
  } as const;
}

function canAct(c: ArcCtx, game: ArcGame): boolean {
  const cg = chatGames()!;
  return (
    game.status === 'live' &&
    c.canSend &&
    (c.arc.myMove(game) || canVote(cg, game, c.self, c.canSend))
  );
}

function Shell({
  c,
  game,
  top,
  bottom,
  board,
  verb,
  extra,
  score,
}: {
  c: ArcCtx;
  game: ArcGame;
  top: { glyph: string };
  bottom: { glyph: string };
  board: React.ReactNode;
  verb: string;
  extra?: React.ReactNode;
  score?: React.ReactNode;
}) {
  const { t } = useTranslation();
  const toMove = chatGames()!.toMove(game);
  return (
    <div className="chat-arc-board-wrap">
      <div className="chat-arc-players">
        <Who
          name={game.black}
          glyph={top.glyph}
          turn={toMove === game.black}
          roomSeat={game.roomSeat === 'b'}
        />
        {score}
      </div>
      {board}
      <div className="chat-arc-players">
        <Who
          name={game.white}
          glyph={bottom.glyph}
          turn={toMove === game.white}
          roomSeat={game.roomSeat === 'w'}
        />
      </div>
      {game.partial ? (
        <div className="chat-arc-note">
          {t('chat.arcade.partialNoteGrids', {
            defaultValue: 'Picked up mid-game: the room archive had already rolled past the start.',
          })}
        </div>
      ) : null}
      <Ballot
        game={game}
        label={(uci) =>
          game.variant === 'connect4'
            ? t('chat.arcade.ballotColumn', {
                defaultValue: 'column {{n}}',
                n: Number.parseInt(uci, 10) + 1,
              })
            : uci === 'p'
              ? t('chat.arcade.ballotPass', { defaultValue: 'pass' })
              : t('chat.arcade.ballotSquare', { defaultValue: 'square {{n}}', n: uci })
        }
      />
      <div className="chat-arc-status" role="status">
        {statusText(
          c,
          game,
          t('chat.arcade.statusYourMoveVerb', { defaultValue: 'Your move: {{verb}}.', verb }),
          (who) => t('chat.arcade.statusWaiting', { defaultValue: 'Waiting on {{who}}.', who }),
        )}
      </div>
      <Ack c={c} game={game} />
      {extra}
      <TableActions c={c} game={game} draw={false} />
      <Reveal c={c} game={game} />
    </div>
  );
}

export function Connect4Board({ c, game }: { c: ArcCtx; game: ArcGame }) {
  const { t } = useTranslation();
  const cg = chatGames()!;
  const cols = cg.C4_COLS;
  const rows = cg.C4_ROWS;
  const body = String(game.fen || '').split(' ')[0] || '';
  const acting = canAct(c, game);
  const cells = [];
  // the top row first, so the grid reads the way the board stands
  for (let r = rows - 1; r >= 0; r--) {
    for (let col = 0; col < cols; col++) {
      const who = body[r * cols + col] || '.';
      const full = (body[(rows - 1) * cols + col] || '.') !== '.';
      // the whole column is the target: you drop into it, you don't aim at a cell
      const live = acting && !full;
      cells.push(
        <div
          key={`${r}:${col}`}
          className={`chat-arc-c4cell${live ? ' chat-arc-c4cell--live' : ''}`}
          {...(live
            ? playProps(
                t('chat.arcade.dropInColumn', {
                  defaultValue: 'Drop in column {{n}}',
                  n: col + 1,
                }),
                () => c.arc.play(game, String(col)),
              )
            : {})}
        >
          <span
            className={`chat-arc-disc${who === 'w' ? ' chat-arc-disc--w' : who === 'b' ? ' chat-arc-disc--b' : ''}`}
          />
        </div>,
      );
    }
  }
  return (
    <Shell
      c={c}
      game={game}
      top={{ glyph: '🟡' }}
      bottom={{ glyph: '🔴' }}
      verb={t('chat.arcade.verbPickColumn', { defaultValue: 'pick a column' })}
      board={
        <div
          className={`chat-arc-c4board${game.status === 'over' ? ' chat-arc-board--over' : ''}`}
          role="grid"
          aria-label={t('chat.arcade.connect4BoardAria', { defaultValue: 'Connect 4 board' })}
        >
          {cells}
        </div>
      }
    />
  );
}

export function OthelloBoard({ c, game }: { c: ArcCtx; game: ArcGame }) {
  const { t } = useTranslation();
  const cg = chatGames()!;
  const body = String(game.fen || '').split(' ')[0] || '';
  const turn = String(game.fen || '').split(' ')[1] || 'w';
  const acting = canAct(c, game);
  const legal = new Set(acting ? cg.othelloLegal(game.fen, turn) : []);
  // nothing legal anywhere: the turn passes, and saying so is a move
  const stuck = acting && !legal.size;
  const score = cg.othelloScore(game.fen);
  const cells = [];
  for (let i = 0; i < 64; i++) {
    const who = body[i] || '.';
    const live = legal.has(i);
    // seat 'w' opens, and plays the dark discs (Othello's first mover)
    cells.push(
      <div
        key={i}
        className={`chat-arc-othcell${live ? ' chat-arc-othcell--live' : ''}`}
        {...(live
          ? playProps(
              t('chat.arcade.playSquare', { defaultValue: 'Play square {{n}}', n: i + 1 }),
              () => c.arc.play(game, String(i)),
            )
          : {})}
      >
        {who === 'w' ? (
          <span className="chat-arc-othdisc chat-arc-othdisc--dark" />
        ) : who === 'b' ? (
          <span className="chat-arc-othdisc chat-arc-othdisc--light" />
        ) : live ? (
          <span className="chat-arc-othdot" />
        ) : null}
      </div>,
    );
  }
  return (
    <Shell
      c={c}
      game={game}
      top={{ glyph: '⚪' }}
      bottom={{ glyph: '⚫' }}
      verb={t('chat.arcade.verbPickSquare', { defaultValue: 'pick a glowing square' })}
      score={
        <span className="chat-arc-othscore">
          ⚫ {score.w} · {score.b} ⚪
        </span>
      }
      extra={
        stuck ? (
          <div className="chat-arc-actions">
            <button
              type="button"
              className="chat-arc-btn chat-arc-btn--go"
              title={t('chat.arcade.othelloPassHint', {
                defaultValue: 'No legal move anywhere: the turn passes',
              })}
              onClick={() => c.arc.play(game, 'p')}
            >
              {t('chat.arcade.othelloPassButton', { defaultValue: 'No moves: pass' })}
            </button>
          </div>
        ) : null
      }
      board={
        <div
          className={`chat-arc-othboard${game.status === 'over' ? ' chat-arc-board--over' : ''}`}
          role="grid"
          aria-label={t('chat.arcade.othelloBoardAria', { defaultValue: 'Othello board' })}
        >
          {cells}
        </div>
      }
    />
  );
}

export function GomokuBoard({ c, game }: { c: ArcCtx; game: ArcGame }) {
  const { t } = useTranslation();
  const body = String(game.fen || '').split(' ')[0] || '';
  const acting = canAct(c, game);
  // the newest stone wears a ring, so the board reads at a glance
  const lastRaw = game.moves.at(-1) as unknown;
  const lastStr = String((lastRaw as { m?: unknown })?.m ?? lastRaw ?? '');
  const last = /^\d{1,3}$/.test(lastStr) ? Number.parseInt(lastStr, 10) : -1;
  const cells = [];
  for (let i = 0; i < 225; i++) {
    const who = body[i] || '.';
    const live = acting && who === '.';
    cells.push(
      <div
        key={i}
        className={`chat-arc-gmkcell${live ? ' chat-arc-gmkcell--live' : ''}`}
        {...(live
          ? playProps(
              t('chat.arcade.gomokuPlaceAria', {
                defaultValue: 'Place a stone, row {{row}} column {{col}}',
                row: Math.floor(i / 15) + 1,
                col: (i % 15) + 1,
              }),
              () => c.arc.play(game, String(i)),
            )
          : {})}
      >
        {who !== '.' ? (
          <span
            className={`chat-arc-stone chat-arc-stone--${who === 'w' ? 'dark' : 'light'}${i === last ? ' chat-arc-stone--last' : ''}`}
          />
        ) : null}
      </div>,
    );
  }
  return (
    <Shell
      c={c}
      game={game}
      top={{ glyph: '⚪' }}
      bottom={{ glyph: '⚫' }}
      verb={t('chat.arcade.verbPlaceStone', { defaultValue: 'place a stone' })}
      board={
        <div
          className={`chat-arc-gmkboard${game.status === 'over' ? ' chat-arc-board--over' : ''}`}
          role="grid"
          aria-label={t('chat.arcade.gomokuBoardAria', { defaultValue: 'Gomoku board' })}
        >
          {cells}
        </div>
      }
    />
  );
}

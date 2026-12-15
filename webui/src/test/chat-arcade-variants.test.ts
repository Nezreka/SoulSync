import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * the lobby's Othello and Gomoku tiles (and a challenge to either) opened
 * CHESS tables: arcNewGame only knew connect4 and battleship, and anything
 * else fell back to chess. every variant chat-games.js folds must go out
 * as itself.
 */
const JS = readFileSync(resolve(process.cwd(), 'static/chat.js'), 'utf8');
const GAMES = readFileSync(resolve(process.cwd(), 'static/chat-games.js'), 'utf8');

function newGameSender() {
  const sent: Record<string, unknown>[] = [];
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const arcNewGame = new Function(
    'sent',
    `var state = { arcade: null };
     function _newGid() { return 'abcd1234'; }
     function _arcAfterSend() { return function () {}; }
     function sendProtocol(k, f) { sent.push(Object.assign({ k: k }, f)); return { then: function () {} }; }
     ${extractFunction('arcNewGame', JS)}; return arcNewGame;`,
  )(sent) as (color: string, opp: string, variant: string | null, room: string | null) => void;
  return { arcNewGame, sent };
}

describe('starting an arcade game', () => {
  it.each(['connect4', 'battleship', 'othello', 'gomoku'])('a %s tile opens a %s table', (v) => {
    const { arcNewGame, sent } = newGameSender();
    arcNewGame('w', '', v, null);
    expect(sent[0]).toMatchObject({ k: 'gm.new', v });
  });

  it('anything unknown is chess', () => {
    const { arcNewGame, sent } = newGameSender();
    arcNewGame('b', '', 'tiddlywinks', null);
    expect(sent[0]).toMatchObject({ v: 'chess', c: 'b' });
  });

  it('covers every variant the fold knows', () => {
    const m = /var VARIANTS = \{([^}]*)\}/.exec(GAMES);
    const variants = m![1]!
      .split(',')
      .map((x) => x.split(':')[0]!.trim())
      .filter((v) => v && v !== 'chess');
    for (const v of variants) {
      const { arcNewGame, sent } = newGameSender();
      arcNewGame('w', '', v, null);
      expect(sent[0]!.v).toBe(v);
    }
  });
});

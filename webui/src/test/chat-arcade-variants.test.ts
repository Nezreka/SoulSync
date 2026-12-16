import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { newGameEvent } from '@/routes/chat/-chat.arcade';

/**
 * the lobby's Othello and Gomoku tiles (and a challenge to either) opened
 * CHESS tables: arcNewGame only knew connect4 and battleship, and anything
 * else fell back to chess. every variant chat-games.js folds must go out
 * as itself. the React page starts games now (chat.js's arcNewGame left
 * with its page code), so this holds its newGameEvent to the same rule.
 */
const GAMES = readFileSync(resolve(process.cwd(), 'static/chat-games.js'), 'utf8');

const start = (variant: string | null, color: 'w' | 'b' = 'w') =>
  newGameEvent({ gid: 'abcd1234', color, variant });

describe('starting an arcade game', () => {
  it.each(['connect4', 'battleship', 'othello', 'gomoku'])('a %s tile opens a %s table', (v) => {
    expect(start(v)).toMatchObject({ k: 'gm.new', v });
  });

  it('anything unknown is chess', () => {
    expect(start('tiddlywinks', 'b')).toMatchObject({ v: 'chess', c: 'b' });
  });

  it('covers every variant the fold knows', () => {
    const m = /var VARIANTS = \{([^}]*)\}/.exec(GAMES);
    const variants = m![1]!
      .split(',')
      .map((x) => x.split(':')[0]!.trim())
      .filter((v) => v && v !== 'chess');
    expect(variants.length).toBeGreaterThan(3);
    for (const v of variants) expect(start(v).v).toBe(v);
  });
});

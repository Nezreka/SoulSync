/**
 * Battleship's local half (chat.js _bs*). your fleet never goes on the wire
 * until the reveal: only a fingerprint (chat-hash.js commit) does, and the
 * layout lives in this browser keyed by game. answers to shots are
 * automatic and truthful, from the board only you hold; the reveal at the
 * end checks every answer against the fingerprint.
 */
import { t as i18nT } from '@/i18n';

export const BS_W = 10;
export const BS_H = 10;
export const BS_FLEET = [
  {
    id: '1',
    get name() {
      return i18nT('chat.arcade.shipCarrier', { defaultValue: 'Carrier' });
    },
    len: 5,
  },
  {
    id: '2',
    get name() {
      return i18nT('chat.arcade.shipBattleship', { defaultValue: 'Battleship' });
    },
    len: 4,
  },
  {
    id: '3',
    get name() {
      return i18nT('chat.arcade.shipCruiser', { defaultValue: 'Cruiser' });
    },
    len: 3,
  },
  {
    id: '4',
    get name() {
      return i18nT('chat.arcade.shipSubmarine', { defaultValue: 'Submarine' });
    },
    len: 3,
  },
  {
    id: '5',
    get name() {
      return i18nT('chat.arcade.shipDestroyer', { defaultValue: 'Destroyer' });
    },
    len: 2,
  },
] as const;

export const EMPTY_BOARD = '.'.repeat(BS_W * BS_H);

export function cellName(i: number): string {
  return `${'abcdefghij'[i % BS_W]}${Math.floor(i / BS_W) + 1}`;
}

/** can `len` cells from `idx`, across or down, sit on this board? */
export function fits(cells: readonly string[], idx: number, horiz: boolean, len: number): boolean {
  const col = idx % BS_W;
  const row = Math.floor(idx / BS_W);
  if (horiz && col + len > BS_W) return false;
  if (!horiz && row + len > BS_H) return false;
  for (let i = 0; i < len; i++) if (cells[idx + (horiz ? i : i * BS_W)] !== '.') return false;
  return true;
}

export function randomBoard(rand: () => number = Math.random): string {
  const cells: string[] = Array.from({ length: BS_W * BS_H }, () => '.');
  for (const ship of BS_FLEET) {
    for (let tries = 0; tries < 500; tries++) {
      const horiz = rand() < 0.5;
      const idx = Math.floor(rand() * BS_W * BS_H);
      if (!fits(cells, idx, horiz, ship.len)) continue;
      for (let i = 0; i < ship.len; i++) cells[idx + (horiz ? i : i * BS_W)] = ship.id;
      break;
    }
  }
  return cells.join('');
}

export function placedCount(board: string): number {
  return BS_FLEET.filter((s) => board.includes(s.id)).length;
}

export interface Draft {
  board: string;
  next: number;
  horiz: boolean;
}

/** an empty sea: starting full left nothing to place, and rotate looked broken */
export const NEW_DRAFT: Draft = { board: EMPTY_BOARD, next: 0, horiz: true };

/**
 * a click on the draft: on a ship, it's picked back up (a misplacement is
 * one click); on water, the next unplaced ship goes there if it fits
 */
export function placeAt(d: Draft, idx: number): { draft: Draft; error?: string } {
  if (!(idx >= 0 && idx < BS_W * BS_H)) return { draft: d };
  const occupant = d.board[idx]!;
  if (occupant !== '.') {
    const next = BS_FLEET.findIndex((s) => s.id === occupant);
    return {
      draft: { ...d, board: d.board.replaceAll(occupant, '.'), next: next >= 0 ? next : d.next },
    };
  }
  const i = BS_FLEET.findIndex((s) => !d.board.includes(s.id));
  if (i < 0) return { draft: d };
  const ship = BS_FLEET[i]!;
  const cells = d.board.split('');
  if (!fits(cells, idx, d.horiz, ship.len))
    return {
      draft: { ...d, next: i },
      error: i18nT('chat.arcade.bsNoFit', { defaultValue: 'It does not fit there' }),
    };
  for (let j = 0; j < ship.len; j++) cells[idx + (d.horiz ? j : j * BS_W)] = ship.id;
  const board = cells.join('');
  // the next ship still to place (chat.js kept pointing at the one just
  // placed, so the prompt said "place your Carrier" over a placed carrier)
  const next = BS_FLEET.findIndex((s) => !board.includes(s.id));
  return { draft: { ...d, board, next: next < 0 ? BS_FLEET.length : next } };
}

export interface BsSecret {
  salt: string;
  board: string;
}

export function secretKey(gid: string): string {
  return `chat_bs_${gid}`;
}

/** the fold's battleship state, as its fen carries it */
export interface BsFen {
  commits: Record<string, string | undefined>;
  shots: Record<string, number[] | undefined>;
  results: Record<string, string[] | undefined>;
  reveal: Record<string, unknown>;
  pending?: string;
  turn?: string;
  sunkAll?: boolean;
}

export function readFen(fen: string): BsFen | null {
  try {
    const st = JSON.parse(fen) as BsFen;
    return st && typeof st === 'object' ? st : null;
  } catch {
    return null;
  }
}

/** our truthful answer to the shot just fired at us, or null when none is owed */
export function answerFor(
  st: BsFen,
  seat: 'w' | 'b',
  board: string,
): { key: number; res: 'miss' | 'hit' | 'sunk' } | null {
  if (st.pending !== seat) return null;
  const foe = seat === 'w' ? 'b' : 'w';
  const shots = st.shots[foe] ?? [];
  const idx = shots.at(-1);
  if (idx === undefined) return null;
  let res: 'miss' | 'hit' | 'sunk' = 'miss';
  const ship = board[idx];
  if (ship && ship !== '.') {
    let hit = 0;
    let len = 0;
    for (let i = 0; i < board.length; i++) {
      if (board[i] !== ship) continue;
      len++;
      if (shots.includes(i)) hit++;
    }
    res = hit >= len ? 'sunk' : 'hit';
  }
  return { key: shots.length, res };
}

/** once our fleet is down we owe the reveal */
export function revealOwed(st: BsFen, seat: 'w' | 'b'): boolean {
  return !!st.sunkAll && !st.reveal[seat];
}

/**
 * the slot machine (chat.js SLOT_*): solo, against your own luck, on the
 * play-money bank. not on the bus: a solo pull is nobody else's business.
 * the strip is weighted by repetition (what you want most appears least),
 * so the odds are the visible payout list, not a hidden table.
 */

export const SLOT_REEL = [
  '🍒',
  '🍒',
  '🍒',
  '🍒',
  '🍒',
  '🍒',
  '🍋',
  '🍋',
  '🍋',
  '🍋',
  '🍋',
  '🔔',
  '🔔',
  '🔔',
  '🔔',
  '💿',
  '💿',
  '💿',
  '🎧',
  '🎧',
  '💎',
] as const;

export const SLOT_PAYS: Readonly<Record<string, { three: number; two: number }>> = {
  '💎': { three: 200, two: 12 },
  '🎧': { three: 60, two: 6 },
  '💿': { three: 25, two: 3 },
  '🔔': { three: 12, two: 2 },
  '🍋': { three: 6, two: 1 },
  '🍒': { three: 4, two: 1 },
};

export const SLOT_STAKES = [5, 25, 100, 500] as const;

/** three of a kind, or two on the first two reels (the usual rule, and the maths stays obvious) */
export function slotPayout(reels: readonly string[], stake: number): number {
  const [a, b, c] = reels;
  const pay = a ? SLOT_PAYS[a] : undefined;
  if (!pay) return 0;
  if (a === b && b === c) return stake * pay.three;
  if (a === b) return stake * pay.two;
  return 0;
}

export function slotSpin(rand: () => number = Math.random): string[] {
  return [0, 1, 2].map(() => SLOT_REEL[Math.floor(rand() * SLOT_REEL.length)]!);
}

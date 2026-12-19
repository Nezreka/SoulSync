import { describe, expect, it } from 'vitest';

import { SLOT_REEL, slotPayout, slotSpin } from './-chat.slots';

describe('the slot machine', () => {
  it('three of a kind pays the three, two on the first reels pay the two', () => {
    expect(slotPayout(['💎', '💎', '💎'], 25)).toBe(5000);
    expect(slotPayout(['💎', '💎', '🍒'], 25)).toBe(300);
    // two of a kind only counts on the first two reels
    expect(slotPayout(['🍒', '💎', '💎'], 25)).toBe(0);
    expect(slotPayout(['🍋', '🔔', '🍒'], 25)).toBe(0);
  });

  it('the rarest symbol is the diamond, once on the strip', () => {
    expect(SLOT_REEL.filter((s) => s === '💎')).toHaveLength(1);
    expect(slotSpin(() => 0.9999)).toEqual(['💎', '💎', '💎']);
  });
});

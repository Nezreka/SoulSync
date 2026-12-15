import { describe, expect, it } from 'vitest';

import type { GamesSaveStateRecord } from '../../games/-games.types';

import { newestSlotState, slotLoadReason } from './-games-slots';

const st = (
  id: number,
  slot: number,
  at: string,
  extra: Partial<GamesSaveStateRecord> = {},
): GamesSaveStateRecord => ({
  id,
  profile_id: 1,
  game_id: 9,
  session_id: null,
  kind: 'manual',
  slot,
  core_id: 'snes9x',
  core_version_hash: 'v1',
  size: 10,
  label: null,
  compatible: true,
  created_at: at,
  ...extra,
});

describe('quick-save slots', () => {
  it("loads a slot's newest manual state, never another slot's or an auto one", () => {
    const states = [
      st(1, 0, '2026-12-14T10:00:00'),
      st(2, 0, '2026-12-15T10:00:00'),
      st(3, 1, '2026-12-16T10:00:00'),
      st(4, 0, '2026-12-17T10:00:00', { kind: 'instant_resume' }),
    ];
    expect(newestSlotState(states, 0)?.id).toBe(2);
    expect(newestSlotState(states, 1)?.id).toBe(3);
    expect(newestSlotState(states, 2)).toBeUndefined();
  });

  it('says why a slot will not load', () => {
    expect(slotLoadReason(undefined)).toMatch(/Nothing saved/);
    expect(slotLoadReason(st(1, 0, '2026-12-14T10:00:00', { compatible: false }))).toMatch(
      /another version/,
    );
    expect(slotLoadReason(st(1, 0, '2026-12-14T10:00:00'))).toMatch(/^Saved /);
  });
});

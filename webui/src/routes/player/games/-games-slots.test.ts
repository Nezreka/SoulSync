import { afterEach, describe, expect, it } from 'vitest';

import type { GamesSaveStateRecord } from '../../games/-games.types';

import { stateName } from '../../games/-games.format';
import { keptStates, newestSlotState, slotLoadReason } from './-games-slots';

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

  it('offers what a restored save set aside, by its name', () => {
    const states = [
      st(1, 0, '2026-12-14T10:00:00', { label: 'Slot 0' }),
      st(2, 0, '2026-12-15T10:00:00', { kind: 'instant_resume', label: 'Instant Resume' }),
      st(3, 0, '2026-12-15T11:00:00', { kind: 'insurance', label: 'Before handoff' }),
      st(4, 100, '2026-12-16T10:00:00', { label: 'Before the restore' }),
    ];
    expect(keptStates(states).map((s) => s.id)).toEqual([4]);
    expect(states.map(stateName)).toEqual([
      'Slot 1',
      'Instant Resume',
      'Before handoff',
      'Before the restore',
    ]);
  });

  it('says why a slot will not load', () => {
    expect(slotLoadReason(undefined)).toMatch(/Nothing saved/);
    expect(slotLoadReason(st(1, 0, '2026-12-14T10:00:00', { compatible: false }))).toMatch(
      /another version/,
    );
    expect(slotLoadReason(st(1, 0, '2026-12-14T10:00:00'))).toMatch(/^Saved /);
  });

  const zone = process.env.TZ;
  afterEach(() => {
    process.env.TZ = zone;
  });

  it("says when in the player's own time, not the server's", () => {
    process.env.TZ = 'America/Los_Angeles';
    expect(slotLoadReason(st(1, 0, '2026-12-14 20:05:00'))).toMatch(/^Saved .*Dec 14.* 12:05/);
  });
});

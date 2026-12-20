import { describe, expect, it } from 'vitest';

import type { PlayerProfile } from '../-player.types';

import { gateNeeded } from './profiles';

const people = Array.from({ length: 50 }, (_, i) => ({
  id: i + 1,
  name: `p${i + 1}`,
})) as PlayerProfile[];

function store(): Storage {
  const m = new Map<string, string>();
  return {
    getItem: (k) => m.get(k) ?? null,
    setItem: (k, v) => void m.set(k, v),
    removeItem: (k) => void m.delete(k),
    clear: () => m.clear(),
    key: () => null,
    length: 0,
  };
}

describe("who's watching (#2846)", () => {
  it('asks in a household (login off) with more than one profile', () => {
    expect(gateNeeded(people, 1, Date.now(), store(), store(), false)).toBe(true);
  });
  it('never asks in login mode, even an admin who can list all 50', () => {
    expect(gateNeeded(people, 1, Date.now(), store(), store(), true)).toBe(false);
  });
});

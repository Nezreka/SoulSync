import { describe, expect, it } from 'vitest';

import type { GamesSession } from './-games.types';

import { playsAsGuest, seatNames, stillSeated } from './-games.seats';

const KIDS = 3;
const DAD = 1;
const names = new Map([
  [KIDS, 'Kids'],
  [DAD, 'Dad'],
]);
const seat = (profile_id: number, here?: boolean): GamesSession['slots'][string] => ({
  profile_id,
  client_kind: 'android_tv',
  local: false,
  connected_at: '2026-12-23T20:00:00Z',
  ...(here === undefined ? {} : { here }),
});

describe('several kids on one profile', () => {
  it('are told apart by name', () => {
    expect(
      seatNames({ 1: seat(KIDS), 2: seat(KIDS), 3: seat(KIDS), 4: seat(KIDS) }, names),
    ).toEqual({ 1: 'Kids', 2: 'Kids 2', 3: 'Kids 3', 4: 'Kids 4' });
    // whoever else plays doesn't count towards them
    expect(seatNames({ 4: seat(KIDS), 2: seat(DAD), 1: seat(KIDS) }, names)).toEqual({
      1: 'Kids',
      2: 'Dad',
      4: 'Kids 2',
    });
  });

  it('without a name are the player they are in the game', () => {
    expect(seatNames({ 1: seat(8), 2: seat(8) }, names)).toEqual({ 1: 'Player 1', 2: 'Player 2' });
    expect(seatNames(undefined, names)).toEqual({});
  });

  it("are guests in the first one's game", () => {
    const session = { host_profile_id: KIDS };
    // ending it from the second TV ended it for both
    expect(playsAsGuest(2, session, KIDS)).toBe(true);
    expect(playsAsGuest(undefined, session, KIDS)).toBe(false);
    // the controller lent to someone, and the host's own page
    expect(playsAsGuest(1, session, DAD)).toBe(true);
    expect(playsAsGuest(1, session, KIDS)).toBe(false);
  });

  it('leave when the seat is no longer theirs', () => {
    const at = (slots: GamesSession['slots']) =>
      stillSeated(2, { driver_profile_id: KIDS, slots }, KIDS);
    expect(at({ 2: seat(KIDS, true) })).toBe(true);
    expect(at({ 2: seat(KIDS) })).toBe(true); // a server that doesn't say
    expect(at({ 2: seat(KIDS, false) })).toBe(false); // another kid has it now
    expect(at({ 2: seat(DAD, false) })).toBe(false);
    expect(at({})).toBe(false);
  });

  it('keep a lent controller until it is taken back', () => {
    expect(stillSeated(1, { driver_profile_id: DAD, slots: {} }, DAD)).toBe(true);
    expect(stillSeated(1, { driver_profile_id: KIDS, slots: {} }, DAD)).toBe(false);
  });
});

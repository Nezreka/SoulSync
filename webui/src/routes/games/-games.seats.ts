/**
 * Who sits at which controller. A profile can play on several devices at once
 * (every kid on "Kids"), so a player is a profile on a device: the server marks
 * the seat of the one asking with `here`.
 */

import type { GamesSession } from './-games.types';

/** "Kids" for a profile's first seat, then "Kids 2", "Kids 3" and "Kids 4" */
export function seatNames(
  seats: GamesSession['slots'] | undefined,
  profiles: ReadonlyMap<number, string>,
): Record<string, string> {
  const count = new Map<number, number>();
  const names: Record<string, string> = {};
  const inOrder = Object.entries(seats ?? {}).sort(([a], [b]) => Number(a) - Number(b));
  for (const [seat, { profile_id: id }] of inOrder) {
    const nth = (count.get(id) ?? 0) + 1;
    count.set(id, nth);
    const name = profiles.get(id);
    if (name) names[seat] = nth > 1 ? `${name} ${nth}` : name;
    else names[seat] = `Player ${seat}`;
  }
  return names;
}

/** In someone's game, not hosting it: it isn't theirs to pause, save or end. */
export function playsAsGuest(
  seat: number | undefined,
  session: Pick<GamesSession, 'host_profile_id'> | null | undefined,
  me: number | undefined,
): boolean {
  if (!seat) return false;
  return seat > 1 || session?.host_profile_id !== me;
}

/** False once a guest was removed, or the controller they were lent was taken back. */
export function stillSeated(
  seat: number,
  session: Pick<GamesSession, 'driver_profile_id' | 'slots'>,
  me: number,
): boolean {
  if (seat === 1) return session.driver_profile_id === me;
  const taken = session.slots[String(seat)];
  return taken?.profile_id === me && taken.here !== false;
}

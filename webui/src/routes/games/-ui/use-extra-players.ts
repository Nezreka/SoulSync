import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';

import type { GamesSession } from '../-games.types';

import { isRemoteGameSession, joinGameCoop, leaveGameCoop } from '../-games.api';

/**
 * the seats for more controllers on this screen (extra-pads.ts): a PC takes
 * four controllers itself, an emulated game has a seat for each player it's made
 * for, and a PlayStation or somebody else's game has none
 */
export function useExtraPlayers({
  sessionId,
  session,
  guest = false,
  say,
}: {
  sessionId: string;
  session: Pick<GamesSession, 'slots' | 'coop_available' | 'system_code'> | null | undefined;
  guest?: boolean;
  say: (message: string) => void;
}) {
  const queryClient = useQueryClient();
  const now = useRef({ session, guest, say });
  useEffect(() => {
    now.current = { session, guest, say };
  });
  const refresh = () =>
    void queryClient.invalidateQueries({ queryKey: ['games', 'session', sessionId] });

  const takeSeat = async (taken: number[]): Promise<number | null> => {
    const { session: sess, guest: isGuest, say: tell } = now.current;
    if (!sess || isGuest) return null;
    let slot: number | null = null;
    if (isRemoteGameSession(sessionId)) {
      if (sess.system_code !== 'pc') return null;
      slot = [2, 3, 4].find((n) => !taken.includes(n)) ?? null;
    } else if (sess.coop_available) {
      // one this screen has already (the page was reloaded), else a new one
      const spare = Object.entries(sess.slots).find(
        ([n, who]) => Number(n) > 1 && who.local && !taken.includes(Number(n)),
      );
      slot = spare ? Number(spare[0]) : (await joinGameCoop(sessionId, undefined, true)).slot;
      refresh();
    }
    if (slot !== null) tell(`That controller is player ${slot}.`);
    return slot;
  };

  const freeSeat = (slot: number) => {
    if (isRemoteGameSession(sessionId)) return;
    void leaveGameCoop(sessionId, slot)
      .then(refresh)
      .catch(() => {});
  };

  return { takeSeat, freeSeat };
}

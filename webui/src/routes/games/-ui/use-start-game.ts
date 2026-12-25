/**
 * Play, on every page that lists games. A big one takes minutes to start:
 * whoever went somewhere else meanwhile isn't pulled back to it, and it's put
 * away again. Not one that was running before, that's on another screen.
 */

import { useMutation } from '@tanstack/react-query';
import { useRouter } from '@tanstack/react-router';
import { useState } from 'react';

import { parkGameSession, startGameSession } from '../-games.api';

export function useStartGame({ again = false } = {}) {
  const router = useRouter();
  const here = () => router.state.location.pathname;
  const [serverAway, setServerAway] = useState(false);
  const start = useMutation({
    mutationFn: (gameId: number) =>
      startGameSession(
        { game_id: gameId, client_kind: 'desktop', instant_resume: true },
        { again, onAway: setServerAway },
      ),
    onMutate: here,
    onSuccess: (res, _gameId, from) => {
      if (here() !== from) {
        // the server does it too, after three minutes
        if (res.resumed_from !== 'running') {
          parkGameSession(res.session.id, { leftEarly: true }).catch(() => undefined);
        }
        return;
      }
      if (res.toast) window.showToast?.(res.toast, 'info');
      void router.navigate({
        to: '/games/play/$sessionId',
        params: { sessionId: res.session.id },
        replace: again,
      });
    },
    onError: (err) =>
      window.showToast?.(
        err instanceof Error ? err.message : "The game couldn't be started.",
        'error',
      ),
  });
  return {
    play: start.mutate,
    starting: start.isPending,
    /** what a game's button says: its own only, a list has many */
    label: (idle: string, gameId = start.variables) =>
      !start.isPending || start.variables !== gameId
        ? idle
        : serverAway
          ? 'Waiting for SoulSync…'
          : 'Starting…',
  };
}

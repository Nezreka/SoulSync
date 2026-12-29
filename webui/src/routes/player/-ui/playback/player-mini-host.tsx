/** the player's mini player in the manager, once the player has played something */

import { useRouterState } from '@tanstack/react-router';
import { Suspense, lazy, useEffect } from 'react';

import { useLastSide } from '@/features/playback/one-at-a-time';

import { useWayBack } from '../manager-link';

const bring = () => import('./player-mini');
const PlayerMini = lazy(() => bring().then((m) => ({ default: m.PlayerMini })));

export function PlayerMiniHost() {
  useWayBack();
  const last = useLastSide();
  const inPlayer = useRouterState({
    select: (r) => /^\/player(\/|$)/.test(r.location.pathname),
  });
  // while you're still in the player, so it's there the moment you leave it
  useEffect(() => {
    if (last === 'player') void bring().catch(() => {});
  }, [last]);
  return last === 'player' && !inPlayer ? (
    <Suspense fallback={null}>
      <PlayerMini />
    </Suspense>
  ) : null;
}

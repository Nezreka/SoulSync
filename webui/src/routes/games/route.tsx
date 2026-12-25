/**
 * The games section's frame: the page guard, left-sidebar active sync, and
 * the finish-setup gate — until the required setup exists, every games path
 * renders the checklist pointing to SoulSync's shared /settings page. A PC
 * or PS5 being played is the one thing that doesn't wait for it.
 */

import { useQuery } from '@tanstack/react-query';
import { createFileRoute, Outlet, useRouterState } from '@tanstack/react-router';
import { useEffect, useState } from 'react';

import { refusalText } from '@/app/api-client';
import { SideTurnedOff } from '@/components/not-part-of-profile/side-turned-off';
import { PageFrame } from '@/components/page-header';
import { Skeleton } from '@/components/primitives';
import { useSideOff } from '@/platform/features';
import { guardPageAccess } from '@/platform/shell/route-guard';

import { fetchGamesSetup, isRemoteGameSession } from './-games.api';
import { GamesSetupScreen } from './-ui/games-setup-screen';
import styles from './-ui/games.module.css';

export const Route = createFileRoute('/games')({
  beforeLoad: ({ context }) => {
    guardPageAccess(context.shell.bridge, 'games');
  },
  component: GamesRouteComponent,
});

function GamesRouteComponent() {
  // off for the whole server (#2783): a calm page, and nothing asked of it
  const sideOff = useSideOff('games');
  const setup = useQuery({
    queryKey: ['games', 'setup'],
    queryFn: fetchGamesSetup,
    refetchOnMount: 'always',
    enabled: !sideOff,
  });
  const href = useRouterState({ select: (s) => s.location.href });
  // the server says why setup failed (an unwritable games db, #2708)
  const [failure, setFailure] = useState<string | null>(null);
  useEffect(() => {
    if (!setup.error) {
      setFailure(null);
      return;
    }
    let live = true;
    void refusalText(setup.error, '').then((words) => {
      if (live) setFailure(words || null);
    });
    return () => {
      live = false;
    };
  }, [setup.error]);

  useEffect(() => {
    const w = window as Window & { _syncGamesNav?: (path?: string) => void };
    w._syncGamesNav?.(href);
  }, [href]);

  if (sideOff) {
    return (
      <PageFrame>
        <SideTurnedOff side="games" />
      </PageFrame>
    );
  }

  // a PC or PS5 needs none of the accounts and games the rest waits for
  if (isRemoteGameSession(href.match(/^\/games\/play\/([^/?#]+)/)?.[1] ?? '')) return <Outlet />;

  if (setup.isPending) {
    return (
      <PageFrame>
        <Skeleton style={{ height: 240, borderRadius: 14 }} />
      </PageFrame>
    );
  }

  if (!setup.data || !setup.data.ready) {
    return setup.data ? (
      <GamesSetupScreen setup={setup.data} />
    ) : (
      <PageFrame>
        <p className={styles.empty}>{failure ?? 'The games setup could not be loaded.'}</p>
      </PageFrame>
    );
  }

  return <Outlet />;
}

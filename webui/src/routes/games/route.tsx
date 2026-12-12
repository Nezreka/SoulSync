/**
 * The games section's frame: the page guard, the section nav, and
 * the finish-setup gate — until the required setup exists, every
 * games path renders the setup screen instead of the section.
 */

import { useQuery } from '@tanstack/react-query';
import { createFileRoute, Outlet } from '@tanstack/react-router';

import { PageFrame } from '@/components/page-header';
import { Skeleton } from '@/components/primitives';
import { guardPageAccess } from '@/platform/shell/route-guard';

import { fetchGamesSetup } from './-games.api';
import { GamesNav } from './-ui/games-nav';
import { GamesSetupScreen } from './-ui/games-setup-screen';
import styles from './-ui/games.module.css';

export const Route = createFileRoute('/games')({
  beforeLoad: ({ context }) => {
    guardPageAccess(context.shell.bridge, 'games');
  },
  component: GamesRouteComponent,
});

function GamesRouteComponent() {
  const setup = useQuery({ queryKey: ['games', 'setup'], queryFn: fetchGamesSetup });

  if (setup.isPending) {
    return (
      <PageFrame>
        <Skeleton style={{ height: 240, borderRadius: 14 }} />
      </PageFrame>
    );
  }

  if (!setup.data || !setup.data.ready) {
    // a failed setup read reads as not-ready: the setup screen is the
    // safe surface either way
    return setup.data ? (
      <GamesSetupScreen setup={setup.data} />
    ) : (
      <PageFrame>
        <p className={styles.empty}>The games setup could not be loaded.</p>
      </PageFrame>
    );
  }

  return (
    <>
      <GamesNav />
      <Outlet />
    </>
  );
}

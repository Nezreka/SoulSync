/**
 * Games settings: the same form the finish-setup screen carries, as
 * its own page inside the section (the manager's Settings page has no
 * per-pillar tab; each side keeps its service keys with its section).
 */

import { useQuery } from '@tanstack/react-query';
import { createFileRoute } from '@tanstack/react-router';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Skeleton } from '@/components/primitives';

import { fetchGamesSetup } from './-games.api';
import { GamesCoresAndBiosPanels } from './-ui/cores-bios-panels';
import { GamesSettingsForm } from './-ui/games-settings-form';
import styles from './-ui/games.module.css';

export const Route = createFileRoute('/games/settings')({
  component: GamesSettingsPage,
});

function GamesSettingsPage() {
  const setup = useQuery({ queryKey: ['games', 'setup'], queryFn: fetchGamesSetup });
  return (
    <PageFrame>
      <PageHeader
        title="Games settings"
        subtitle="Credentials are stored on the server and never shown back — a saved value reads as Configured."
      />
      {setup.isPending || !setup.data ? (
        <Skeleton style={{ height: 320, borderRadius: 14 }} />
      ) : (
        <div className={styles.page}>
          <GamesSettingsForm setup={setup.data} />
          <GamesCoresAndBiosPanels />
        </div>
      )}
    </PageFrame>
  );
}

/**
 * The finish-setup state: until the required pieces exist (IGDB
 * credentials + a ScreenScraper account), the whole Games section is
 * this screen — a checklist of what's missing with the form to fix it
 * right underneath. DAT catalogs ship with SoulSync, so they always
 * read as done.
 */

import { PageFrame, PageHeader } from '@/components/page-header';

import type { GamesSetup } from '../-games.types';

import { GamesSettingsForm } from './games-settings-form';
import styles from './games.module.css';

function CheckRow({ done, label, sub }: { done: boolean; label: string; sub: string }) {
  return (
    <li className={styles.checkRow}>
      <span
        className={`${styles.checkMark} ${done ? styles.checkDone : styles.checkTodo}`}
        aria-hidden="true"
      >
        {done ? '✓' : '!'}
      </span>
      <span>
        <span className={styles.checkLabel}>{label}</span>{' '}
        <span className={styles.checkSub}>{sub}</span>
      </span>
    </li>
  );
}

export function GamesSetupScreen({ setup }: { setup: GamesSetup }) {
  const datGames = setup.dat.systems.reduce((sum, system) => sum + system.games, 0);
  return (
    <PageFrame>
      <PageHeader
        title="Finish setting up Games"
        subtitle="Games needs two free accounts before the library can fill in. Everything else is already here."
      />
      <ul className={styles.checklist}>
        <CheckRow
          done={setup.configured.igdb}
          label="IGDB credentials"
          sub={
            setup.configured.igdb
              ? 'Metadata source connected.'
              : 'Add a Twitch developer app’s client ID and secret below.'
          }
        />
        <CheckRow
          done={setup.configured.screenscraper}
          label="ScreenScraper account"
          sub={
            setup.configured.screenscraper
              ? 'Art source connected.'
              : 'Add your ScreenScraper username and password below.'
          }
        />
        <CheckRow
          done={setup.dat.available}
          label="DAT catalogs"
          sub={
            setup.dat.available
              ? `Included with SoulSync — ${datGames.toLocaleString()} games across ${setup.dat.systems.length} system${setup.dat.systems.length === 1 ? '' : 's'}. Nothing to set up.`
              : 'No catalogs loaded yet.'
          }
        />
        <CheckRow
          done={Boolean(setup.folders.library_folder)}
          label="Games library folder"
          sub={
            setup.folders.library_folder
              ? setup.folders.library_folder
              : 'Set it below before importing — verified roms are filed there.'
          }
        />
      </ul>
      <GamesSettingsForm setup={setup} />
    </PageFrame>
  );
}

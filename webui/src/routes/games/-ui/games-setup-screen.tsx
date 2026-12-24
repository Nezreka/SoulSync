/**
 * The finish-setup state: until the required pieces exist (IGDB
 * credentials + a ScreenScraper account), every Games page renders this
 * checklist and points straight to SoulSync's shared Settings page
 * (/settings?media=games&tab=connections&view=games) — never a separate
 * duplicate settings page. DAT catalogs ship with SoulSync, so they always
 * read as done.
 */

import { Link } from '@tanstack/react-router';

import { PageFrame, PageHeader } from '@/components/page-header';

import type { GamesSetup } from '../-games.types';

import styles from './games.module.css';
import { RemotePlayShelf } from './remote-play-shelf';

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
        subtitle="Games needs two free accounts in Settings before the library can fill in. Everything else is already here."
        actions={
          <div className={styles.actionRow}>
            <Link
              className={styles.button}
              to="/settings"
              search={{ media: 'games', tab: 'connections', view: 'games' }}
            >
              Open Games Settings
            </Link>
            <Link
              className={styles.buttonPlain}
              to="/settings"
              search={{ media: 'games', tab: 'library', view: 'folders', kind: 'games' }}
            >
              Configure folders &amp; cores
            </Link>
          </div>
        }
      />
      <ul className={styles.checklist}>
        <CheckRow
          done={setup.configured.igdb}
          label="IGDB credentials"
          sub={
            setup.configured.igdb
              ? 'Metadata source connected.'
              : 'Add your Twitch developer app client ID and secret in Settings → Connections → Games.'
          }
        />
        <CheckRow
          done={setup.configured.screenscraper}
          label="ScreenScraper account"
          sub={
            setup.configured.screenscraper
              ? 'Art source connected.'
              : 'Add your ScreenScraper username and password in Settings → Connections → Games.'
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
              : 'Set it in Settings → Library → Folders → Games before importing verified ROMs.'
          }
        />
      </ul>
      {/* a paired PC or PS5 can be played before any of this is done */}
      <RemotePlayShelf />
    </PageFrame>
  );
}

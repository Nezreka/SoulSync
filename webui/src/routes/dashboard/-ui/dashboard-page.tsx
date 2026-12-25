/**
 * The Dashboard page: a hero (greeting, library size and controls, the worker
 * orbs on their own stage), then two columns. Music on the left, what you
 * came to play and what's new. The system on the right, calm and compact:
 * playlist sync health, what the engine runs next, watchlist and wishlist.
 * Boulder's quick switches sit in a quiet footer.
 *
 * The `page` class is NOT here (the label-detail trap: the shell styles
 * `.page { display:none }` and only vanilla pages get `.active`). The
 * `#dashboard-page` id IS kept: worker-orbs.js anchors
 * `#dashboard-page .orb-stage`, the CSS overrides are descendant selectors,
 * and the tour targets live ids.
 *
 * The page owns the header hook once: its watchlist/wishlist counts feed the
 * rail tiles as well as the hero, and a second hook would double every fetch
 * and socket subscription behind it.
 *
 * The mount effect re-pings worker-orbs: the shell bridge calls
 * setPage('dashboard') BEFORE React paints, so the orb layer's lazy re-anchor
 * needs one call at a moment the stage actually exists. (setPage is
 * idempotent — re-anchoring only runs when its anchor is missing or
 * unmounted.)
 */

import { useEffect } from 'react';

import { FinishSetupCard } from '@/features/onboarding/checklist-card';
import { useTranslation } from '@/i18n';
import { useFeatureOn } from '@/platform/features';
import { usePermNotOff } from '@/platform/shell/my-permissions';

import { useDashboardHeader } from '../-dash.header';
import { ActiveDownloadsShell } from './active-downloads-shell';
import { AlertsBand } from './alerts-band';
import { AttentionBand } from './attention-band';
import { AutomationsCard, DashboardFooter } from './automations-card';
import { ContentBand } from './content-rails';
import { DashboardHeaderView, QuickNavTiles } from './dashboard-header';
import { FirstMusicCard } from './first-music-card';
import { LibraryCard } from './library-card';
import { ListenBand } from './listen-band';
import { ListeningHistoryBand } from './listening-history-band';
import { SyncRail } from './sync-band';
import { WeeklyDigest } from './weekly-digest';
import { YearReadyBanner } from './year-ready-banner';

/** `isAdmin` decides the worker orbs, their sheet and Manage Workers: server
 *  maintenance, the admins' (#2196). */
export function DashboardPage({ isAdmin }: { isAdmin: boolean }) {
  const { t } = useTranslation();
  const header = useDashboardHeader({ workers: isAdmin });
  // cards for parts this profile switched off stay off the dashboard (#1909)
  const statsOn = useFeatureOn('stats');
  // playlist sync off for this profile: no sync rail, its auto-sync runs
  // aren't theirs (#2166)
  const playlistSync = usePermNotOff('music.playlist_sync');
  const playlistsOn = useFeatureOn('playlists') && playlistSync;
  const automationsOn = useFeatureOn('automations');

  useEffect(() => {
    if (isAdmin) window.workerOrbs?.setPage('dashboard');
  }, [isAdmin]);

  return (
    <div className="page-shell dashboard-container dash-room" id="dashboard-page">
      <DashboardHeaderView
        header={header}
        library={<LibraryCard admin={isAdmin} />}
        workers={isAdmin}
      />
      {/* The exception surface: renders NOTHING while every core connection
          is healthy — the one place that shouts when a human is needed.
          That human is the admin: a down server or a spotify ban, with a
          jump to Settings, is nothing a member can act on (#2208). */}
      {isAdmin ? <AlertsBand /> : null}
      {/* What waits on you: requests (#2821), downloads to review, stuck
          imports, reported problems. Counts only what this profile can act
          on, so it's nothing for everyone else. */}
      <AttentionBand />
      <div className="room-top">
        {/* "Your <year> is ready", Dec 1 to Jan 15, until this profile
            hides it. Renders nothing the rest of the year. */}
        {statsOn ? <YearReadyBanner /> : null}
        {/* No song yet: the ways to start. Renders nothing once there is one. */}
        <FirstMusicCard />
        {/* What setup left for later. Renders nothing once it's all done,
            dismissed, or for anyone who isn't an admin. */}
        <FinishSetupCard />
        {/* Only while something is downloading. The download cards are
            painted by vanilla into this shell. */}
        <ActiveDownloadsShell />
        {/* What you came to play: Library Radio and the mixes, first thing
            under the hero. */}
        <ListenBand />
      </div>
      {/* The music comes first: the mixes, then what just arrived, the full
          width of the page. Renders nothing until a feed has rows. */}
      <div className="room-shelves">
        <ContentBand />
      </div>
      {/* The system as a board: your week, what you watch and wish for,
          playlist sync, what runs next. Two by two, and all four in one row
          once the page is wide enough to give each its own column (the
          wrap is what the board measures itself against). Each card renders
          nothing when its part is off or empty, and the grid closes up. */}
      <div className="room-board-wrap">
        <section
          className="room-board"
          aria-label={t('dashboard.page.systemRegion', { defaultValue: 'Your system' })}
        >
          {statsOn ? <WeeklyDigest /> : null}
          <QuickNavTiles header={header} />
          {playlistsOn ? <SyncRail /> : null}
          {automationsOn ? <AutomationsCard compact timeline /> : null}
        </section>
      </div>
      {/* What you've been playing, last on the page: it is a look back, not
          something to act on. Renders nothing until history exists. */}
      <div className="room-shelves room-shelves--last">
        <ListeningHistoryBand />
      </div>
      <DashboardFooter isAdmin={isAdmin} />
    </div>
  );
}

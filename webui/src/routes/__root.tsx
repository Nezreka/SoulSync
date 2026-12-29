import { Outlet, createRootRouteWithContext, useRouterState } from '@tanstack/react-router';
import { useLayoutEffect } from 'react';

import type { AppRouterContext } from '@/app/router';

import { SideTurnedOff } from '@/components/not-part-of-profile/side-turned-off';
import { PageFrame } from '@/components/page-header';
import { MUSIC_PAGES, useSideOff } from '@/platform/features';
import { earlyShellContext, waitForShellContext, type ShellPageId } from '@/platform/shell/bridge';
import { useShellBridge } from '@/platform/shell/route-controllers';
import { resolveShellPageFromPath } from '@/platform/shell/route-manifest';

import { VideoDownloadsBadgePoller } from './active-downloads/-vdl.use-downloads';
import { IssueDomainHost } from './issues/-ui/issue-domain-host';
import { PlayerMiniHost } from './player/-ui/playback/player-mini-host';
import { AutoSyncHost } from './sync/-ui/autosync-host';

/** the music page an address opens, or null. /dashboard?media=video is the
 *  video side's */
export function musicPageOf(pathname: string, search: Record<string, unknown>): ShellPageId | null {
  const page = resolveShellPageFromPath(pathname);
  if (!page || !MUSIC_PAGES.has(page)) return null;
  return search.media === 'video' || search.media === 'games' ? null : page;
}

function Page() {
  const musicOff = useSideOff('music');
  const page = useRouterState({
    select: (s) => musicPageOf(s.location.pathname, s.location.search as Record<string, unknown>),
  });
  return musicOff && page ? <MusicSideOff page={page} /> : <Outlet />;
}

// a link into music while it's off for the server (#3051): the page says so
// and asks for nothing
function MusicSideOff({ page }: { page: ShellPageId }) {
  const bridge = useShellBridge();
  useLayoutEffect(() => {
    bridge?.setActivePageChrome(page);
    bridge?.showReactHost(page);
  }, [bridge, page]);
  return (
    <PageFrame>
      <SideTurnedOff side="music" />
    </PageFrame>
  );
}

export const Route = createRootRouteWithContext<AppRouterContext>()({
  // nothing here may ask the server: every page change waits for it. /status
  // did, and it asks the media server first (useShellStatus reads it now)
  beforeLoad: async ({ location }) => ({
    shell: earlyShellContext(location.pathname) ?? (await waitForShellContext()),
  }),
  component: () => (
    <>
      <Page />
      <IssueDomainHost />
      {/* the dashboard opens auto-sync through a window global, this makes
          it the same react manager the playlists page uses */}
      <AutoSyncHost />
      {/* keeps the video sidebar's downloads badge live while the unified
          page's video view isn't mounted (its own poll owns the badge then) */}
      <VideoDownloadsBadgePoller />
      <PlayerMiniHost />
    </>
  ),
});

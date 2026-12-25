import { Outlet, createRootRouteWithContext } from '@tanstack/react-router';

import type { AppRouterContext } from '@/app/router';

import { waitForShellContext } from '@/platform/shell/bridge';

import { VideoDownloadsBadgePoller } from './active-downloads/-vdl.use-downloads';
import { IssueDomainHost } from './issues/-ui/issue-domain-host';
import { AutoSyncHost } from './sync/-ui/autosync-host';

export const Route = createRootRouteWithContext<AppRouterContext>()({
  // nothing here may ask the server: every page change waits for it. /status
  // did, and it asks the media server first (useShellStatus reads it now)
  beforeLoad: async () => ({ shell: await waitForShellContext() }),
  component: () => (
    <>
      <Outlet />
      <IssueDomainHost />
      {/* the dashboard opens auto-sync through a window global, this makes
          it the same react manager the playlists page uses */}
      <AutoSyncHost />
      {/* keeps the video sidebar's downloads badge live while the unified
          page's video view isn't mounted (its own poll owns the badge then) */}
      <VideoDownloadsBadgePoller />
    </>
  ),
});

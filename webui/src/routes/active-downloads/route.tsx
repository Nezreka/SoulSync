import { createFileRoute } from '@tanstack/react-router';

import { guardPageAccess } from '@/platform/shell/route-guard';

import { UnifiedDownloadsPage } from './-ui/unified-downloads-page';

const DOWNLOADS_OPEN = ['recycle', 'review', 'quarantine'] as const;
export type DownloadsOpen = (typeof DOWNLOADS_OPEN)[number];

/**
 * The unified Downloads page — music + video behind a Music | Video
 * switcher (?media=music|video). The old /video-downloads route redirects
 * here with media=video.
 *
 * No loader: everything here is live and polled, so anything fetched before
 * render would be stale by the time it painted. The controllers fetch on mount.
 */
export const Route = createFileRoute('/active-downloads')({
  validateSearch: (
    search: Record<string, unknown>,
  ): { media: 'music' | 'video' | 'games'; open?: DownloadsOpen } => ({
    media: search.media === 'video' ? 'video' : search.media === 'games' ? 'games' : 'music',
    // #2128: the Library's recycle bin button lands straight on the bin; the
    // dashboard's "to review" row on the list it counted
    ...(DOWNLOADS_OPEN.includes(search.open as DownloadsOpen)
      ? { open: search.open as DownloadsOpen }
      : {}),
  }),
  beforeLoad: ({ context }) => {
    guardPageAccess(context.shell.bridge, 'active-downloads');
  },
  component: UnifiedDownloadsPage,
});

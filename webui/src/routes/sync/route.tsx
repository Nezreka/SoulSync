import { createFileRoute } from '@tanstack/react-router';
import { useCallback } from 'react';

import { guardPageAccess } from '@/platform/shell/route-guard';

import { SyncPage } from './-ui/sync-page';

/**
 * No loader. Every panel fetches on mount, and only the tab you open mounts at
 * all — which is what the vanilla's one-shot per-tab load flags amounted to.
 * Warming anything here would gate the whole page on a backend the vanilla was
 * happy to render around.
 */
const id = (raw: unknown): number | undefined => {
  const n = Number(raw);
  return Number.isInteger(n) && n > 0 ? n : undefined;
};

export const Route = createFileRoute('/sync')({
  // the Social page opens a playlist here: a mirrored one, or one of your own
  validateSearch: (raw: Record<string, unknown>): { playlist?: number; mine?: number } => {
    const [playlist, mine] = [id(raw.playlist), id(raw.mine)];
    return playlist ? { playlist } : mine ? { mine } : {};
  },
  beforeLoad: ({ context }) => {
    guardPageAccess(context.shell.bridge, 'sync');
  },
  component: SyncRoute,
});

function SyncRoute() {
  const { playlist, mine } = Route.useSearch();
  const navigate = Route.useNavigate();
  // it's opened once: closing the window and reloading doesn't bring it back
  const taken = useCallback(() => void navigate({ search: {}, replace: true }), [navigate]);
  return <SyncPage openMirrored={playlist} openMine={mine} onOpened={taken} />;
}

import { createFileRoute } from '@tanstack/react-router';

import { useReactPageShell } from '@/platform/shell/route-controllers';
import { guardPageAccess } from '@/platform/shell/route-guard';

import { ShowsPage } from './-ui/shows-page';

/** /shows: concerts in your area by artists you care about (core/discovery/nearby_shows.py) */
export const Route = createFileRoute('/shows')({
  beforeLoad: ({ context }) => {
    guardPageAccess(context.shell.bridge, 'shows');
  },
  component: ShowsRoute,
});

function ShowsRoute() {
  useReactPageShell('shows');
  return <ShowsPage />;
}

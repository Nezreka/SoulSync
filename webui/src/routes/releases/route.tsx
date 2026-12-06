import { createFileRoute } from '@tanstack/react-router';

import { useProfile, useReactPageShell } from '@/platform/shell/route-controllers';
import { guardPageAccess } from '@/platform/shell/route-guard';

import type { CalendarView } from '../calendar/-calendar.types';

import { ReleasesPage, type ReleasesSearch } from './-ui/releases-page';

const VIEWS: CalendarView[] = ['week', 'agenda', 'month'];

export function parseReleasesSearch(search: Record<string, unknown>): ReleasesSearch {
  const out: ReleasesSearch = {};
  if (typeof search.view === 'string' && (VIEWS as string[]).includes(search.view))
    out.view = search.view as CalendarView;
  if (typeof search.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(search.date))
    out.date = search.date;
  return out;
}

/** /releases: the music release calendar (your artists' releases around today). */
export const Route = createFileRoute('/releases')({
  validateSearch: parseReleasesSearch,
  beforeLoad: ({ context }) => {
    guardPageAccess(context.shell.bridge, 'releases');
  },
  component: ReleasesRoute,
});

function ReleasesRoute() {
  const search = Route.useSearch();
  const navigate = Route.useNavigate();
  const profile = useProfile();
  useReactPageShell('releases');
  return (
    <ReleasesPage
      profileId={profile.profileId}
      search={search}
      onSearch={(next) =>
        void navigate({ search: (prev) => ({ ...prev, ...next }), replace: true })
      }
    />
  );
}

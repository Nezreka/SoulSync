import { createFileRoute } from '@tanstack/react-router';

import { DiscoverSwitcher } from '@/components/discover-switcher';
import { useReactPageShell } from '@/platform/shell/route-controllers';
import { guardPageAccess } from '@/platform/shell/route-guard';

import { ChartsPage } from './-ui/charts-page';

/** /charts: a country's most played songs and albums (core/discovery/charts.py) */
export const Route = createFileRoute('/charts')({
  beforeLoad: ({ context }) => {
    guardPageAccess(context.shell.bridge, 'charts');
  },
  component: ChartsRoute,
});

function ChartsRoute() {
  useReactPageShell('charts');
  return (
    <>
      <DiscoverSwitcher current="charts" />
      <ChartsPage />
    </>
  );
}

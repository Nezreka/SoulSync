/**
 * Discover's "Top in <country>": the first ten of the country's song chart,
 * with how each moved and whether you own it, and the way to the full chart.
 */

import { useQuery } from '@tanstack/react-query';

import { appURL } from '@/platform/url-base';

import { chartQuery } from '../-charts.api';
import { DiscoverSection } from '../../discover/-ui/discover-section';
import { playChart } from './chart-play';
import { ChartRowView } from './chart-row';
import s from './charts.module.css';

export const SHELF_ROWS = 10;

export function TopChartsShelf() {
  const q = useQuery(chartQuery('songs'));
  const data = q.data;
  const rows = (data?.rows ?? []).slice(0, SHELF_ROWS);
  const missing = (data?.rows ?? []).filter((r) => r.owned === false).length;
  return (
    <DiscoverSection
      id="top-charts"
      title={data?.country ? `Top in ${data.country}` : 'Top charts'}
      subtitle={
        data?.rows?.length
          ? `The country's most played songs today${missing ? `, ${missing} of the top 100 not in your library` : ''}`
          : 'The most played songs in your country, today'
      }
      count={rows.length}
      loaded={!q.isPending}
      emptyMessage={
        q.isError
          ? "Couldn't load the chart"
          : data?.refreshing
            ? 'Fetching today’s chart…'
            : 'No chart for this country yet'
      }
      actions={
        <a className="discover-build-mix-btn" href={appURL('/charts')} data-full-chart="">
          Full chart
        </a>
      }
    >
      <ol className={s.list} aria-label={data?.country ? `Top in ${data.country}` : 'Top charts'}>
        {rows.map((r) => (
          <ChartRowView
            key={`${r.rank}:${r.title}`}
            row={r}
            kind="songs"
            onPlay={() =>
              void playChart(
                data?.rows ?? [],
                (data?.rows ?? []).indexOf(r),
                `Top in ${data?.country}`,
              )
            }
          />
        ))}
      </ol>
    </DiscoverSection>
  );
}

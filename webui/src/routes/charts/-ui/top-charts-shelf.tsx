/**
 * Discover's "Top in <country>": the first ten of the country's song chart,
 * with how each moved and whether you own it, and the way to the full chart.
 */

import { useQuery } from '@tanstack/react-query';

import { useTranslation } from '@/i18n';
import { appURL } from '@/platform/url-base';

import { chartQuery, countryName, WORLD } from '../-charts.api';
import { DiscoverSection } from '../../discover/-ui/discover-section';
import { playChart } from './chart-play';
import { ChartRowView } from './chart-row';
import s from './charts.module.css';

export const SHELF_ROWS = 10;

export function TopChartsShelf() {
  const { t } = useTranslation();
  const q = useQuery(chartQuery('songs'));
  const data = q.data;
  const rows = (data?.rows ?? []).slice(0, SHELF_ROWS);
  const missing = (data?.rows ?? []).filter((r) => r.owned === false).length;
  const title = data?.country
    ? t('charts.shelf.topIn', {
        country: countryName(data.region, data.country),
        defaultValue: 'Top in {{country}}',
      })
    : t('charts.shelf.topCharts', { defaultValue: 'Top charts' });
  const subtitle = data?.rows?.length
    ? `${
        data.region === WORLD
          ? t('charts.shelf.subtitleWorld', { defaultValue: 'The most played songs today' })
          : t('charts.shelf.subtitleWithChart', {
              defaultValue: "The country's most played songs today",
            })
      }${
        missing
          ? t('charts.shelf.subtitleMissing', {
              count: missing,
              defaultValue: ', {{count}} of the top 100 not in your library',
            })
          : ''
      }`
    : t('charts.shelf.subtitleEmpty', {
        defaultValue: 'The most played songs in your country, today',
      });
  return (
    <DiscoverSection
      id="top-charts"
      title={title}
      subtitle={subtitle}
      count={rows.length}
      loaded={!q.isPending}
      emptyMessage={
        q.isError
          ? t('charts.shelf.loadFailed', { defaultValue: "Couldn't load the chart" })
          : data?.refreshing
            ? t('charts.shelf.fetching', { defaultValue: 'Fetching today’s chart…' })
            : t('charts.shelf.empty', { defaultValue: 'No chart for this country yet' })
      }
      actions={
        <a className="discover-build-mix-btn" href={appURL('/charts')} data-full-chart="">
          {t('charts.shelf.fullChart', { defaultValue: 'Full chart' })}
        </a>
      }
    >
      <ol className={s.list} aria-label={title}>
        {rows.map((r) => (
          <ChartRowView
            key={`${r.rank}:${r.title}`}
            row={r}
            kind="songs"
            onPlay={() =>
              void playChart(
                data?.rows ?? [],
                (data?.rows ?? []).indexOf(r),
                t('charts.shelf.topIn', {
                  country: countryName(data?.region, data?.country ?? ''),
                  defaultValue: 'Top in {{country}}',
                }),
              )
            }
          />
        ))}
      </ol>
    </DiscoverSection>
  );
}

/**
 * /charts: a country's most played songs (Deezer's own country charts) and
 * albums (Apple), with how each moved since yesterday, days at #1 and peak,
 * and whether you own it. The country is the profile's own.
 *
 * Keep as playlist mirrors the song chart (kept up to date like any Deezer
 * mirror); Get the missing ones keeps it and opens it, where its download
 * flow takes only what you don't have.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import {
  CHARTS_KEY,
  type ChartKind,
  chartQuery,
  keepChart,
  regionsQuery,
  setChartRegion,
} from '../-charts.api';
import { ChartRowView } from './chart-row';
import s from './charts.module.css';

function ago(ts: number | null | undefined): string {
  if (!ts) return '';
  const mins = Math.round((Date.now() / 1000 - ts) / 60);
  if (mins < 2) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const h = Math.round(mins / 60);
  return h < 24 ? `${h} h ago` : `${Math.round(h / 24)} days ago`;
}

export function ChartsPage() {
  const qc = useQueryClient();
  const [kind, setKind] = useState<ChartKind>('songs');
  const regions = useQuery(regionsQuery());
  const chart = useQuery(chartQuery(kind));
  const data = chart.data;
  const rows = data?.rows ?? [];
  const top = rows[0];
  const missing = rows.filter((r) => r.owned === false).length;

  const region = useMutation({
    mutationFn: setChartRegion,
    onSuccess: () => qc.invalidateQueries({ queryKey: CHARTS_KEY }),
    onError: () => window.showToast?.("Couldn't change the country", 'error'),
  });
  const keep = useMutation({
    mutationFn: async (open: boolean) => {
      const res = await keepChart(data?.region ?? '');
      if (!res.success || !res.playlist_id) throw new Error(res.error || 'failed');
      return { id: res.playlist_id, open };
    },
    onSuccess: ({ id, open }) => {
      if (open) window.openMirroredPlaylistModal?.(id);
      else window.showToast?.(`Kept as a playlist: Top ${data?.country}`, 'success');
    },
    onError: () => window.showToast?.("Couldn't keep it as a playlist", 'error'),
  });

  return (
    <div className={s.page} data-testid="charts-page">
      <header className={s.head}>
        <div>
          <div className={s.eyebrow}>Charts</div>
          <h1 className={s.h1}>{data?.country ? `Top in ${data.country}` : 'Charts'}</h1>
          <div className={s.meta}>
            {data?.refreshing
              ? 'Fetching today’s chart…'
              : data?.fetched_at
                ? `${data.source === 'deezer' ? 'Deezer' : 'Apple Music'} · updated ${ago(data.fetched_at)}`
                : ''}
            {data?.error && !data.refreshing ? ' · the last update didn’t come through' : ''}
          </div>
        </div>
        <div className={s.tools}>
          <div className={s.seg} role="group" aria-label="Chart">
            {(['songs', 'albums'] as const).map((k) => (
              <button key={k} type="button" aria-pressed={kind === k} onClick={() => setKind(k)}>
                {k === 'songs' ? 'Songs' : 'Albums'}
              </button>
            ))}
          </div>
          <select
            className={s.select}
            aria-label="Country"
            value={regions.data?.region ?? data?.region ?? ''}
            onChange={(e) => region.mutate(e.target.value)}
          >
            {(regions.data?.regions ?? []).map((r) => (
              <option key={r.code} value={r.code}>
                {r.name}
              </option>
            ))}
          </select>
          {data?.can_save ? (
            <>
              <button
                type="button"
                className={s.btn}
                disabled={keep.isPending}
                onClick={() => keep.mutate(false)}
              >
                Keep as playlist
              </button>
              {missing ? (
                <button
                  type="button"
                  className={s.btnPrimary}
                  disabled={keep.isPending}
                  onClick={() => keep.mutate(true)}
                  title="Keeps the chart as a playlist and opens it, where you can get only what you don't have"
                >
                  Get the {missing} missing
                </button>
              ) : null}
            </>
          ) : null}
        </div>
      </header>

      {chart.isError && !data ? (
        <div className={s.empty}>Couldn’t load the chart. It tries again on its own.</div>
      ) : !data ? (
        <div className={s.empty} aria-busy="true">
          Loading the chart…
        </div>
      ) : !rows.length ? (
        <div className={s.empty}>
          {data.refreshing ? 'Fetching today’s chart…' : 'No chart for this country yet.'}
        </div>
      ) : (
        <>
          {top ? (
            <section className={s.spotlight} aria-label="Number one">
              {top.image ? (
                <img className={s.spotlightCover} src={top.image} alt="" />
              ) : (
                <span className={s.spotlightCover} />
              )}
              <div>
                <div className={s.eyebrow}>Number one</div>
                <div className={s.spotlightTitle}>{top.title}</div>
                <div className={s.sub}>{top.artist}</div>
                <div className={s.note}>
                  {top.days_at_1 > 1
                    ? `#1 for ${top.days_at_1} of the last 14 days`
                    : top.move === 'new'
                      ? 'New at #1 today'
                      : 'At #1 today'}
                  {top.owned === true
                    ? ' · in your library'
                    : top.owned === false
                      ? ' · not in your library'
                      : ''}
                </div>
              </div>
            </section>
          ) : null}
          <ol className={s.list} aria-label={`Top ${kind} in ${data.country}`}>
            {rows.map((r) => (
              <ChartRowView key={`${r.rank}:${r.title}`} row={r} kind={kind} />
            ))}
          </ol>
          <p className={s.note}>
            {kind === 'songs' && data.source === 'deezer'
              ? 'Songs from Deezer’s chart for the country. '
              : 'From Apple Music’s most played for the country. '}
            Movement is since the day before; days at #1 count the last two weeks.
          </p>
        </>
      )}
    </div>
  );
}

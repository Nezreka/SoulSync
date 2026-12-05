/**
 * /charts: a country's most played songs (Deezer's own country charts) and
 * albums (Apple), with how each moved since yesterday, days at #1 and peak,
 * and whether you own it. The country is the profile's own.
 *
 * the top ten up front (the #1 large, 2 to 10 as cards), then the rest as a
 * compact numbered list, two columns on a wide screen, 20 at first.
 *
 * Add as playlist mirrors the song chart (kept up to date like any Deezer
 * mirror) and opens it, where its download flow takes only what you don't
 * have. the button says so, so the modal isn't a surprise.
 *
 * never an endless spinner: a cold chart shows a skeleton while the server
 * fetches it (it holds the first ask a few seconds, then the page polls every
 * 2 s), a failed one says so with Try again, and one still empty after 45 s
 * is treated as failed.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import {
  CHARTS_KEY,
  type ChartKind,
  type ChartRow,
  chartQuery,
  fetchChart,
  keepChart,
  regionsQuery,
  setChartRegion,
} from '../-charts.api';
import { playChart } from './chart-play';
import { ChartRowView } from './chart-row';
import { ChartCards, ChartHero } from './chart-top';
import s from './charts.module.css';

/** rows past the top ten shown before Show all */
export const REST_PREVIEW = 20;
/** a cold chart still empty after this long gets the retry state */
export const GIVE_UP_MS = 45_000;

function ago(ts: number | null | undefined): string {
  if (!ts) return '';
  const mins = Math.round((Date.now() / 1000 - ts) / 60);
  if (mins < 2) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const h = Math.round(mins / 60);
  return h < 24 ? `${h} h ago` : `${Math.round(h / 24)} days ago`;
}

function ChartSkeleton({ note }: { note: string }) {
  return (
    <div className={s.skeleton} aria-busy="true" data-testid="chart-skeleton">
      <div className={s.skelHero}>
        <span className={s.skelArtBig} />
        <span className={s.skelLines}>
          <span className={s.skelLine} data-w="s" />
          <span className={s.skelLine} data-w="l" />
          <span className={s.skelLine} data-w="m" />
        </span>
      </div>
      <div className={s.skelCards}>
        {Array.from({ length: 9 }, (_, i) => (
          <span key={i} className={s.skelCard}>
            <span className={s.skelArt} />
            <span className={s.skelLines}>
              <span className={s.skelLine} data-w="l" />
              <span className={s.skelLine} data-w="m" />
            </span>
          </span>
        ))}
      </div>
      <p className={s.note}>{note}</p>
    </div>
  );
}

export function ChartsPage() {
  const qc = useQueryClient();
  const [kind, setKind] = useState<ChartKind>('songs');
  // the country picked on this page; until then, the profile's own
  const [picked, setPicked] = useState<string | undefined>();
  const [showAll, setShowAll] = useState(false);
  const regions = useQuery(regionsQuery());
  const chart = useQuery(chartQuery(kind, picked));
  const data = chart.data;
  const rows = data?.rows ?? [];
  const missing = rows.filter((r) => r.owned === false).length;
  const country = data?.country ?? regions.data?.regions.find((r) => r.code === picked)?.name;

  // a chart that stays empty while "refreshing" doesn't get to spin forever
  const waitingKey = data && !rows.length && data.refreshing ? `${kind}:${picked ?? ''}` : null;
  const [gaveUp, setGaveUp] = useState<string | null>(null);
  useEffect(() => {
    if (!waitingKey) return undefined;
    const t = setTimeout(() => setGaveUp(waitingKey), GIVE_UP_MS);
    return () => clearTimeout(t);
  }, [waitingKey]);
  const tooSlow = waitingKey !== null && gaveUp === waitingKey;

  const saveRegion = useMutation({
    mutationFn: setChartRegion,
    // the discover shelf and the region list follow the profile's country
    onSuccess: () => qc.invalidateQueries({ queryKey: CHARTS_KEY }),
    onError: () => window.showToast?.("Couldn't save the country", 'error'),
  });
  const retry = useMutation({
    mutationFn: () => fetchChart(kind, picked, true),
    onMutate: () => setGaveUp(null),
    onSuccess: (res) => qc.setQueryData(chartQuery(kind, picked).queryKey, res),
    onError: () => window.showToast?.("Couldn't reach the chart", 'error'),
  });
  const keep = useMutation({
    mutationFn: async (open: boolean) => {
      const res = await keepChart(data?.region ?? '');
      if (!res.success || !res.playlist_id) throw new Error(res.error || 'failed');
      return { id: res.playlist_id, open };
    },
    onSuccess: ({ id, open }) => {
      if (open) void window.openMirroredPlaylistModal?.(id);
      else window.showToast?.(`Added as a playlist: Top ${data?.country}`, 'success');
    },
    onError: () => window.showToast?.("Couldn't add it as a playlist", 'error'),
  });

  const label = `Top in ${country ?? 'your country'}`;
  const play =
    kind === 'songs'
      ? (row: ChartRow) => void playChart(rows, rows.indexOf(row), label)
      : undefined;
  const canPlay = kind === 'songs' && rows.some((r) => r.file_path);
  const rest = rows.slice(10);
  const shown = showAll ? rest : rest.slice(0, REST_PREVIEW);
  const failed = (chart.isError && !data) || tooSlow || (data && !rows.length && !data.refreshing);

  return (
    <div className={s.page} data-testid="charts-page">
      <header className={s.head}>
        <div className={s.headText}>
          <div className={s.eyebrow}>Charts</div>
          <h1 className={s.h1}>{country ? `Top in ${country}` : 'Charts'}</h1>
          <div className={s.meta}>
            {data?.refreshing && rows.length
              ? 'Updating…'
              : data?.fetched_at && rows.length
                ? `${data.source === 'deezer' ? 'Deezer' : 'Apple Music'} · updated ${ago(data.fetched_at)}`
                : ''}
            {data?.error && rows.length && !data.refreshing
              ? ' · the last update didn’t come through'
              : ''}
          </div>
        </div>
        <div className={s.tools}>
          <div className={s.seg} role="group" aria-label="Chart">
            {(['songs', 'albums'] as const).map((k) => (
              <button
                key={k}
                type="button"
                aria-pressed={kind === k}
                onClick={() => {
                  setKind(k);
                  setShowAll(false);
                }}
              >
                {k === 'songs' ? 'Songs' : 'Albums'}
              </button>
            ))}
          </div>
          <select
            className={s.select}
            aria-label="Country"
            value={picked ?? regions.data?.region ?? data?.region ?? ''}
            onChange={(e) => {
              setPicked(e.target.value);
              setShowAll(false);
              saveRegion.mutate(e.target.value);
            }}
          >
            {(regions.data?.regions ?? []).map((r) => (
              <option key={r.code} value={r.code}>
                {r.name}
              </option>
            ))}
          </select>
        </div>
      </header>

      {rows.length && (canPlay || data?.can_save) ? (
        <div className={s.actions}>
          {canPlay ? (
            <button
              type="button"
              className={s.btn}
              onClick={() => play?.(rows.find((r) => r.file_path) ?? rows[0])}
              title="Plays the chart from the top, the songs you have"
            >
              <svg viewBox="0 0 16 16" aria-hidden="true" className={s.btnIcon}>
                <path d="M5 3.5v9l7.5-4.5z" />
              </svg>
              Play
            </button>
          ) : null}
          {data?.can_save ? (
            <button
              type="button"
              className={s.btnPrimary}
              disabled={keep.isPending}
              onClick={() => keep.mutate(missing > 0)}
              title={
                missing
                  ? 'Adds the chart as a playlist that stays up to date, then opens it so you can get the songs you don’t have'
                  : 'Adds the chart as a playlist that stays up to date'
              }
            >
              {missing ? `Add as playlist · get ${missing} missing` : 'Add as playlist'}
            </button>
          ) : null}
        </div>
      ) : null}

      {failed ? (
        <div className={s.state} role="alert">
          <div className={s.stateTitle}>
            {tooSlow
              ? 'This chart is taking too long'
              : `Couldn’t get the ${kind === 'songs' ? 'song' : 'album'} chart${country ? ` for ${country}` : ''}`}
          </div>
          <div className={s.note}>
            {tooSlow
              ? 'Deezer or Apple didn’t answer in time.'
              : 'The source didn’t answer. It usually works on a second try.'}
          </div>
          <button
            type="button"
            className={s.btnPrimary}
            disabled={retry.isPending}
            onClick={() => retry.mutate()}
          >
            {retry.isPending ? 'Trying…' : 'Try again'}
          </button>
        </div>
      ) : !rows.length ? (
        <ChartSkeleton
          note={data?.refreshing ? `Getting today’s chart${country ? ` for ${country}` : ''}…` : ''}
        />
      ) : (
        <>
          <ChartHero row={rows[0]} kind={kind} onPlay={play ? () => play(rows[0]) : undefined} />
          <ChartCards rows={rows.slice(1, 10)} kind={kind} onPlay={play} />
          {rest.length ? (
            <section className={s.restSection} aria-label={`${rest[0].rank} to ${rows.length}`}>
              <h2 className={s.sectionTitle}>
                {rest[0].rank} to {rows.length}
              </h2>
              <ol
                className={s.rest}
                style={{ '--rest-rows': Math.ceil(shown.length / 2) } as React.CSSProperties}
                aria-label={`Top ${kind} in ${data?.country}`}
              >
                {shown.map((r) => (
                  <ChartRowView
                    key={`${r.rank}:${r.title}`}
                    row={r}
                    kind={kind}
                    onPlay={play ? () => play(r) : undefined}
                  />
                ))}
              </ol>
              {rest.length > REST_PREVIEW ? (
                <button
                  type="button"
                  className={s.more}
                  aria-expanded={showAll}
                  onClick={() => setShowAll((v) => !v)}
                >
                  {showAll ? 'Show fewer' : `Show all ${rows.length}`}
                </button>
              ) : null}
            </section>
          ) : null}
          <p className={s.note}>
            {kind === 'songs' && data?.source === 'deezer'
              ? 'Songs from Deezer’s chart for the country. '
              : 'From Apple Music’s most played for the country. '}
            Movement is since the day before; days at #1 count the last two weeks.
          </p>
        </>
      )}
    </div>
  );
}

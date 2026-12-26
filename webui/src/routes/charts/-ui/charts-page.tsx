/**
 * /charts: a country's most played songs (Deezer's own country charts) and
 * albums (Apple), or the world's, all styles or one (#3044), with how each moved since yesterday, days at #1 and peak,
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

import { t as i18nT, useTranslation } from '@/i18n';

import {
  CHARTS_KEY,
  type ChartKind,
  type ChartRow,
  chartQuery,
  countryName,
  fetchChart,
  keepChart,
  regionsQuery,
  setChartRegion,
  WORLD,
} from '../-charts.api';
import { playChart } from './chart-play';
import { ChartRowView } from './chart-row';
import { ChartCards, ChartHero } from './chart-top';
import s from './charts.module.css';

/** rows past the top ten shown before Show all */
export const REST_PREVIEW = 20;
/** a cold chart still empty after this long gets the retry state */
export const GIVE_UP_MS = 45_000;

const SOURCES = { deezer: 'Deezer', apple: 'Apple Music', itunes: 'iTunes' };

function ago(ts: number | null | undefined): string {
  if (!ts) return '';
  const mins = Math.round((Date.now() / 1000 - ts) / 60);
  if (mins < 2) return i18nT('charts.time.justNow', { defaultValue: 'just now' });
  if (mins < 60)
    return i18nT('charts.time.minutesAgo', {
      count: mins,
      defaultValue: '{{count}} min ago',
    });
  const h = Math.round(mins / 60);
  return h < 24
    ? i18nT('charts.time.hoursAgo', { count: h, defaultValue: '{{count}} h ago' })
    : i18nT('charts.time.daysAgo', {
        count: Math.round(h / 24),
        defaultValue: '{{count}} days ago',
      });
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
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [kind, setKind] = useState<ChartKind>('songs');
  // the country picked on this page; until then, the profile's own
  const [picked, setPicked] = useState<string | undefined>();
  const [style, setStyle] = useState<string | undefined>();
  const [showAll, setShowAll] = useState(false);
  const regions = useQuery(regionsQuery());
  const chart = useQuery(chartQuery(kind, picked, style));
  const data = chart.data;
  const rows = data?.rows ?? [];
  const missing = rows.filter((r) => r.owned === false).length;
  const rawCountry = data?.country ?? regions.data?.regions.find((r) => r.code === picked)?.name;
  const regionCode = data?.region ?? picked ?? regions.data?.region;
  const country = rawCountry ? countryName(regionCode, rawCountry) : undefined;
  const styles = regions.data?.styles ?? [];
  const styleName = (id: string | undefined) =>
    id
      ? t(`charts.style.${id}`, { defaultValue: styles.find((x) => x.id === id)?.name ?? id })
      : undefined;

  // a chart that stays empty while "refreshing" doesn't get to spin forever
  const waitingKey =
    data && !rows.length && data.refreshing ? `${kind}:${picked ?? ''}:${style ?? ''}` : null;
  const [gaveUp, setGaveUp] = useState<string | null>(null);
  useEffect(() => {
    if (!waitingKey) return undefined;
    const timer = setTimeout(() => setGaveUp(waitingKey), GIVE_UP_MS);
    return () => clearTimeout(timer);
  }, [waitingKey]);
  const tooSlow = waitingKey !== null && gaveUp === waitingKey;

  const saveRegion = useMutation({
    mutationFn: setChartRegion,
    // the discover shelf and the region list follow the profile's country
    onSuccess: () => qc.invalidateQueries({ queryKey: CHARTS_KEY }),
    onError: () =>
      window.showToast?.(
        t('charts.page.saveRegionError', { defaultValue: "Couldn't save the country" }),
        'error',
      ),
  });
  const retry = useMutation({
    mutationFn: () => fetchChart(kind, picked, style, true),
    onMutate: () => setGaveUp(null),
    onSuccess: (res) => qc.setQueryData(chartQuery(kind, picked, style).queryKey, res),
    onError: () =>
      window.showToast?.(
        t('charts.page.retryError', { defaultValue: "Couldn't reach the chart" }),
        'error',
      ),
  });
  const keep = useMutation({
    mutationFn: async (open: boolean) => {
      const res = await keepChart(data?.region ?? '');
      if (!res.success || !res.playlist_id) throw new Error(res.error || 'failed');
      return { id: res.playlist_id, open };
    },
    onSuccess: ({ id, open }) => {
      if (open) void window.openMirroredPlaylistModal?.(id);
      else
        window.showToast?.(
          t('charts.page.addedToast', {
            // the playlist's own name, which the server gives it
            country: regionCode === WORLD ? data?.country : country,
            defaultValue: 'Added as a playlist: Top {{country}}',
          }),
          'success',
        );
    },
    onError: () =>
      window.showToast?.(
        t('charts.page.keepError', { defaultValue: "Couldn't add it as a playlist" }),
        'error',
      ),
  });

  const topIn = (where: string) =>
    style
      ? t('charts.page.topStyleIn', {
          style: styleName(style),
          country: where,
          defaultValue: 'Top {{style}} in {{country}}',
        })
      : t('charts.page.topIn', { country: where, defaultValue: 'Top in {{country}}' });
  const label = topIn(country ?? t('charts.page.yourCountry', { defaultValue: 'your country' }));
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
          <div className={s.eyebrow}>{t('charts.page.title', { defaultValue: 'Charts' })}</div>
          <h1 className={s.h1}>
            {country ? topIn(country) : t('charts.page.title', { defaultValue: 'Charts' })}
          </h1>
          <div className={s.meta}>
            {data?.refreshing && rows.length
              ? t('charts.page.updating', { defaultValue: 'Updating…' })
              : data?.fetched_at && rows.length
                ? `${SOURCES[data.source ?? 'apple']} · ${t('charts.page.updated', {
                    ago: ago(data.fetched_at),
                    defaultValue: 'updated {{ago}}',
                  })}`
                : ''}
            {data?.error && rows.length && !data.refreshing
              ? t('charts.page.lastUpdateFailed', {
                  defaultValue: ' · the last update didn’t come through',
                })
              : ''}
          </div>
        </div>
        <div className={s.tools}>
          <div
            className={s.seg}
            role="group"
            aria-label={t('charts.page.chartGroupLabel', { defaultValue: 'Chart' })}
          >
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
                {k === 'songs'
                  ? t('charts.page.tabSongs', { defaultValue: 'Songs' })
                  : t('charts.page.tabAlbums', { defaultValue: 'Albums' })}
              </button>
            ))}
          </div>
          <select
            className={s.select}
            aria-label={t('charts.page.countryLabel', { defaultValue: 'Country' })}
            value={picked ?? regions.data?.region ?? data?.region ?? ''}
            onChange={(e) => {
              setPicked(e.target.value);
              setShowAll(false);
              saveRegion.mutate(e.target.value);
            }}
          >
            {(regions.data?.regions ?? []).map((r) => (
              <option key={r.code} value={r.code}>
                {r.code === WORLD
                  ? t('charts.page.worldwide', { defaultValue: 'Worldwide' })
                  : countryName(r.code, r.name)}
              </option>
            ))}
          </select>
          {styles.length ? (
            <select
              className={s.select}
              aria-label={t('charts.page.styleLabel', { defaultValue: 'Style' })}
              value={style ?? ''}
              onChange={(e) => {
                setStyle(e.target.value || undefined);
                setShowAll(false);
              }}
            >
              <option value="">{t('charts.page.allStyles', { defaultValue: 'All styles' })}</option>
              {styles.map((x) => (
                <option key={x.id} value={x.id}>
                  {styleName(x.id)}
                </option>
              ))}
            </select>
          ) : null}
        </div>
      </header>

      {rows.length && (canPlay || data?.can_save) ? (
        <div className={s.actions}>
          {canPlay ? (
            <button
              type="button"
              className={s.btn}
              onClick={() => play?.(rows.find((r) => r.file_path) ?? rows[0])}
              title={t('charts.page.playTitle', {
                defaultValue: 'Plays the chart from the top, the songs you have',
              })}
            >
              <svg viewBox="0 0 16 16" aria-hidden="true" className={s.btnIcon}>
                <path d="M5 3.5v9l7.5-4.5z" />
              </svg>
              {t('charts.page.play', { defaultValue: 'Play' })}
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
                  ? t('charts.page.keepTitleMissing', {
                      defaultValue:
                        'Adds the chart as a playlist that stays up to date, then opens it so you can get the songs you don’t have',
                    })
                  : t('charts.page.keepTitle', {
                      defaultValue: 'Adds the chart as a playlist that stays up to date',
                    })
              }
            >
              {missing
                ? t('charts.page.addPlaylistMissing', {
                    count: missing,
                    defaultValue: 'Add as playlist · get {{count}} missing',
                  })
                : t('charts.page.addPlaylist', { defaultValue: 'Add as playlist' })}
            </button>
          ) : null}
        </div>
      ) : null}

      {failed ? (
        <div className={s.state} role="alert">
          <div className={s.stateTitle}>
            {tooSlow
              ? t('charts.page.tooSlow', { defaultValue: 'This chart is taking too long' })
              : country
                ? kind === 'songs'
                  ? t('charts.page.loadFailedSongCountry', {
                      country,
                      defaultValue: 'Couldn’t get the song chart for {{country}}',
                    })
                  : t('charts.page.loadFailedAlbumCountry', {
                      country,
                      defaultValue: 'Couldn’t get the album chart for {{country}}',
                    })
                : kind === 'songs'
                  ? t('charts.page.loadFailedSong', {
                      defaultValue: 'Couldn’t get the song chart',
                    })
                  : t('charts.page.loadFailedAlbum', {
                      defaultValue: 'Couldn’t get the album chart',
                    })}
          </div>
          <div className={s.note}>
            {tooSlow
              ? t('charts.page.tooSlowNote', {
                  defaultValue: 'Deezer or Apple didn’t answer in time.',
                })
              : t('charts.page.loadFailedNote', {
                  defaultValue: 'The source didn’t answer. It usually works on a second try.',
                })}
          </div>
          <button
            type="button"
            className={s.btnPrimary}
            disabled={retry.isPending}
            onClick={() => retry.mutate()}
          >
            {retry.isPending
              ? t('charts.page.trying', { defaultValue: 'Trying…' })
              : t('charts.page.tryAgain', { defaultValue: 'Try again' })}
          </button>
        </div>
      ) : !rows.length ? (
        <ChartSkeleton
          note={
            data?.refreshing
              ? country
                ? t('charts.page.gettingChartCountry', {
                    country,
                    defaultValue: 'Getting today’s chart for {{country}}…',
                  })
                : t('charts.page.gettingChart', { defaultValue: 'Getting today’s chart…' })
              : ''
          }
        />
      ) : (
        <>
          <ChartHero row={rows[0]} kind={kind} onPlay={play ? () => play(rows[0]) : undefined} />
          <ChartCards rows={rows.slice(1, 10)} kind={kind} onPlay={play} />
          {rest.length ? (
            <section
              className={s.restSection}
              aria-label={t('charts.page.range', {
                from: rest[0].rank,
                to: rows.length,
                defaultValue: '{{from}} to {{to}}',
              })}
            >
              <h2 className={s.sectionTitle}>
                {t('charts.page.range', {
                  from: rest[0].rank,
                  to: rows.length,
                  defaultValue: '{{from}} to {{to}}',
                })}
              </h2>
              <ol
                className={s.rest}
                style={{ '--rest-rows': Math.ceil(shown.length / 2) } as React.CSSProperties}
                aria-label={t('charts.page.topKindInCountry', {
                  kind:
                    kind === 'songs'
                      ? t('charts.page.kindSongs', { defaultValue: 'songs' })
                      : t('charts.page.kindAlbums', { defaultValue: 'albums' }),
                  country: country ?? '',
                  defaultValue: 'Top {{kind}} in {{country}}',
                })}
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
                  {showAll
                    ? t('charts.page.showFewer', { defaultValue: 'Show fewer' })
                    : t('charts.page.showAll', {
                        count: rows.length,
                        defaultValue: 'Show all {{count}}',
                      })}
                </button>
              ) : null}
            </section>
          ) : null}
          <p className={s.note}>
            {data?.source === 'itunes'
              ? t('charts.page.sourceItunes', {
                  defaultValue: 'What sells most on iTunes there, in this style. ',
                })
              : data?.source !== 'deezer'
                ? t('charts.page.sourceApple', {
                    defaultValue: 'From Apple Music’s most played for the country. ',
                  })
                : regionCode === WORLD
                  ? t('charts.page.sourceDeezerWorld', {
                      defaultValue: 'From Deezer’s worldwide chart. ',
                    })
                  : t('charts.page.sourceDeezer', {
                      defaultValue: 'Songs from Deezer’s chart for the country. ',
                    })}
            {t('charts.page.movementLegend', {
              defaultValue:
                'Movement is since the day before; days at #1 count the last two weeks.',
            })}
          </p>
        </>
      )}
    </div>
  );
}

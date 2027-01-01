/**
 * Stats: a sentence first, then the numbers that answer "is my server doing
 * fine and who uses it" (the approved mockup, frame 3). Charts are drawn by
 * hand in svg and css; no chart library.
 */

import type { KeyboardEvent, ReactNode } from 'react';

import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { PlayMethod, ShelfItem, StatsPayload } from '@/shell/server-activity-types';

import { t as i18nT } from '@/i18n';

import { getStats } from './api';
import { load, peek } from './cache';
import {
  METHOD_LABEL,
  RANGE_WORDS,
  WEEKDAYS_MON,
  ago,
  awayPhrase,
  browserZone,
  dateTime,
  dayLabel,
  dayLabelLong,
  episodesCount,
  heatmapNote,
  heroSentence,
  hourTick,
  hoursNumber,
  mbps,
  numberText,
  peopleCount,
  playsCount,
  rangeText,
  tracksCount,
} from './format';
import { ChartIcon } from './icons';
import { openLink } from './links';
import st from './stats.module.css';
import { Avatar, Button, EmptyState, ErrorState, Poster, Skel, cx } from './ui';

export const RANGES = [
  {
    value: 7,
    get label() {
      return RANGE_WORDS[7];
    },
  },
  {
    value: 30,
    get label() {
      return RANGE_WORDS[30];
    },
  },
  {
    value: 90,
    get label() {
      return RANGE_WORDS[90];
    },
  },
  {
    value: 365,
    get label() {
      return i18nT('serverActivity.stats.range.year', { defaultValue: 'Year' });
    },
  },
];

/** a cached sheet younger than this is shown without asking again */
const FRESH_MS = 30000;
const statsKey = (days: number, tz: string | undefined) => `stats|${days}|${tz ?? ''}`;

/** the sheet Stats will open on, read ahead when the drawer opens */
export function prefetchStats(days: number, tz: string | undefined): void {
  const key = statsKey(days, tz);
  const hit = peek<StatsPayload>(key);
  if (hit && Date.now() - hit.at < FRESH_MS) return;
  void load(key, () => getStats(days, tz)).catch(() => {
    // a nicety; the tab asks again when it opens
  });
}

function useStats(days: number) {
  const tz = useMemo(() => browserZone(), []);
  const key = statsKey(days, tz);
  const [data, setData] = useState<StatsPayload | null>(
    () => peek<StatsPayload>(key)?.data ?? null,
  );
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(!peek(key));
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let live = true;
    const hit = peek<StatsPayload>(key);
    // a range seen before paints at once; the server is asked behind it
    if (hit) {
      setData(hit.data);
      setError(null);
      if (Date.now() - hit.at < FRESH_MS && nonce === 0) {
        setLoading(false);
        return;
      }
    }
    setLoading(true);
    if (!hit) setError(null);
    load(key, () => getStats(days, tz))
      .then((result) => {
        if (!live) return;
        setLoading(false);
        if (!result.ok || !result.data.ok) {
          setError(
            result.ok
              ? i18nT('serverActivity.stats.errors.playLog', {
                  defaultValue: 'The play log could not be read.',
                })
              : result.error,
          );
          return;
        }
        setError(null);
        setData(result.data);
      })
      .catch(() => {
        // a newer range took over
      });
    return () => {
      live = false;
    };
  }, [key, days, tz, nonce]);

  return { data, error, loading, retry: () => setNonce((x) => x + 1) };
}

/** a round axis top: 20, 50, 100, 2.5 */
export function niceMax(value: number): number {
  if (value <= 0) return 1;
  const exp = Math.pow(10, Math.floor(Math.log10(value)));
  for (const step of [1, 2, 2.5, 5, 10]) if (step * exp >= value) return step * exp;
  return 10 * exp;
}

/** a year is 52 weekly bars, not 365 slivers */
export function chartDays(stats: StatsPayload) {
  const days = stats.per_day;
  if (days.length <= 100) {
    return {
      unit: 'day' as const,
      bars: days.map((d) => ({
        key: d.date,
        label: dayLabelLong(d.date),
        tick: dayLabel(d.date),
        hours: d.hours,
        plays: d.plays,
        bright: d.weekend,
      })),
    };
  }
  const bars: {
    key: string;
    label: string;
    tick: string;
    hours: number;
    plays: number;
    bright: boolean;
  }[] = [];
  for (let i = 0; i < days.length; i += 7) {
    const week = days.slice(i, i + 7);
    bars.push({
      key: week[0].date,
      label: i18nT('serverActivity.stats.chart.weekOf', {
        defaultValue: 'Week of {{day}}',
        day: dayLabelLong(week[0].date),
      }),
      tick: dayLabel(week[0].date),
      hours: week.reduce((sum, d) => sum + d.hours, 0),
      plays: week.reduce((sum, d) => sum + d.plays, 0),
      bright: false,
    });
  }
  return { unit: 'week' as const, bars };
}

function hoursShort(hours: number): string {
  if (hours <= 0) return i18nT('serverActivity.stats.hoursShort.zero', { defaultValue: '0h' });
  if (hours < 1) {
    return i18nT('serverActivity.stats.hoursShort.minutes', {
      count: Math.max(1, Math.round(hours * 60)),
      defaultValue: '{{count}}m',
    });
  }
  return i18nT('serverActivity.stats.hoursShort.hours', {
    defaultValue: '{{hours}}h',
    hours: hours < 10 ? Math.round(hours * 10) / 10 : Math.round(hours),
  });
}

// ── the parts ──

function Hero({ stats }: { stats: StatsPayload }) {
  return (
    <p className={st.hero}>
      {heroSentence(stats).map((seg, i) =>
        seg.strong ? <b key={i}>{seg.text}</b> : <span key={i}>{seg.text}</span>,
      )}
    </p>
  );
}

function Tile({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className={st.tile}>
      <div className={st.tileKey}>{label}</div>
      <div className={st.tileValue}>{value}</div>
      <div className={st.tileSub}>{sub ?? ' '}</div>
    </div>
  );
}

function gbText(gb: number): string {
  if (gb >= 100) return `${Math.round(gb)} GB`;
  if (gb >= 1) return `${Math.round(gb * 10) / 10} GB`;
  return `${Math.max(gb > 0 ? 1 : 0, Math.round(gb * 1000))} MB`;
}

/** the hours tile names a kind the way the rest of the sheet does */
function kindName(kind: string): string {
  switch (kind) {
    case 'tv':
      return i18nT('serverActivity.stats.kind.tv', { defaultValue: 'TV' });
    case 'anime':
      return i18nT('serverActivity.stats.kind.anime', { defaultValue: 'anime' });
    case 'films':
      return i18nT('serverActivity.stats.kind.films', { defaultValue: 'films' });
    case 'music':
      return i18nT('serverActivity.stats.kind.music', { defaultValue: 'music' });
    case 'books':
      return i18nT('serverActivity.stats.kind.books', { defaultValue: 'books' });
    case 'other':
      return i18nT('serverActivity.stats.kind.other', { defaultValue: 'other' });
    default:
      return kind;
  }
}

function Tiles({ stats }: { stats: StatsPayload }) {
  const { t } = useTranslation();
  const tiles = stats.tiles;
  const range = rangeText(stats.days);
  const change = tiles.plays.change_pct;
  const kinds = Object.entries(tiles.hours.by_kind)
    .filter(([, h]) => h >= 0.5)
    .sort((a, b) => b[1] - a[1])
    .map(([k, h]) => `${kindName(k)} ${hoursNumber(h)}`);
  return (
    <div className={st.tiles}>
      <Tile
        label={t('serverActivity.stats.tiles.plays.label', { defaultValue: 'Plays' })}
        value={numberText(tiles.plays.value)}
        sub={
          change != null ? (
            <>
              <span data-trend={change > 0 ? 'up' : change < 0 ? 'down' : undefined}>
                {change > 0 ? '+' : ''}
                {change}%
              </span>{' '}
              {t('serverActivity.stats.tiles.plays.onTheBefore', {
                defaultValue: 'on the {{range}} before',
                range,
              })}
            </>
          ) : tiles.plays.prev === 0 ? (
            t('serverActivity.stats.tiles.plays.nothingBefore', {
              defaultValue: 'nothing the {{range}} before',
              range,
            })
          ) : null
        }
      />
      <Tile
        label={t('serverActivity.stats.tiles.hours.label', { defaultValue: 'Hours played' })}
        value={hoursNumber(tiles.hours.value)}
        sub={
          kinds.length
            ? kinds.join(' · ') +
              (tiles.hours.estimated_hours >= 0.5
                ? ' · ' +
                  t('serverActivity.stats.tiles.hours.estimated', {
                    defaultValue: '{{hours}} estimated',
                    hours: hoursNumber(tiles.hours.estimated_hours),
                  })
                : '')
            : tiles.hours.value > 0
              ? t('serverActivity.stats.tiles.hours.underAnHour', {
                  defaultValue: 'under an hour of each kind',
                })
              : t('serverActivity.stats.tiles.hours.nothingYet', { defaultValue: 'nothing yet' })
        }
      />
      <Tile
        label={t('serverActivity.stats.tiles.mostAtOnce.label', { defaultValue: 'Most at once' })}
        value={tiles.most_at_once?.value ?? 0}
        sub={
          tiles.most_at_once?.at
            ? dateTime(tiles.most_at_once.at)
            : t('serverActivity.stats.tiles.mostAtOnce.nothingTogether', {
                defaultValue: 'nothing played together',
              })
        }
      />
      <Tile
        label={t('serverActivity.stats.tiles.asIs.label', { defaultValue: 'Played as is' })}
        value={
          tiles.played_as_is.pct != null
            ? `${tiles.played_as_is.pct}%`
            : t('serverActivity.stats.na', { defaultValue: 'n/a' })
        }
        sub={
          tiles.played_as_is.known < tiles.plays.value
            ? t('serverActivity.stats.tiles.asIs.ofKnown', {
                count: tiles.played_as_is.known,
                defaultValue: 'of the {{count}} plays with a known method',
              })
            : t('serverActivity.stats.tiles.asIs.methods', {
                defaultValue: 'Direct Play or Direct Stream',
              })
        }
      />
      <Tile
        label={t('serverActivity.stats.tiles.remote.label', { defaultValue: 'Sent remotely' })}
        value={gbText(tiles.sent_remotely.gb)}
        sub={
          tiles.sent_remotely.peak_kbps
            ? t('serverActivity.stats.tiles.remote.peak', {
                defaultValue: 'peak {{rate}} upload',
                rate: mbps(tiles.sent_remotely.peak_kbps),
              })
            : t('serverActivity.stats.tiles.remote.nothingLeft', {
                defaultValue: 'nothing left home',
              })
        }
      />
    </div>
  );
}

const CW = 620;
const CH = 170;
const PAD_L = 30;
const PAD_B = 20;
const PAD_T = 8;

function DayChart({ stats }: { stats: StatsPayload }) {
  const { t } = useTranslation();
  const { unit, bars } = chartDays(stats);
  const unitWord =
    unit === 'week'
      ? t('serverActivity.stats.chart.unitWeek', { defaultValue: 'week' })
      : t('serverActivity.stats.chart.unitDay', { defaultValue: 'day' });
  const [active, setActive] = useState<number | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const top = niceMax(Math.max(...bars.map((b) => b.hours), 0.5));
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => top * f);
  const n = bars.length || 1;
  const gap = n > 40 ? 2 : 3;
  const bw = (CW - PAD_L - (n - 1) * gap) / n;
  const plotH = CH - PAD_B - PAD_T;
  const every = n <= 8 ? 1 : n <= 31 ? 7 : n <= 60 ? 7 : 14;
  const r = Math.min(3, bw / 2);
  const x = (i: number) => PAD_L + i * (bw + gap);

  const onMove = (event: React.PointerEvent) => {
    const rect = box.current?.getBoundingClientRect();
    if (!rect || !rect.width) return;
    const px = ((event.clientX - rect.left) / rect.width) * CW;
    const i = Math.floor((px - PAD_L) / (bw + gap));
    setActive(i >= 0 && i < n ? i : null);
  };
  const onKey = (event: KeyboardEvent) => {
    if (
      event.key !== 'ArrowLeft' &&
      event.key !== 'ArrowRight' &&
      event.key !== 'Home' &&
      event.key !== 'End'
    )
      return;
    event.preventDefault();
    setActive((a) => {
      if (event.key === 'Home') return 0;
      if (event.key === 'End') return n - 1;
      const from = a ?? n - 1;
      return Math.max(0, Math.min(n - 1, from + (event.key === 'ArrowRight' ? 1 : -1)));
    });
  };
  const bar = active != null ? bars[active] : null;
  const busiest = bars.reduce((best, b, i) => (b.hours > bars[best].hours ? i : best), 0);

  return (
    <div className={st.chart}>
      <div
        ref={box}
        className={st.chartBox}
        tabIndex={0}
        role="group"
        aria-label={t('serverActivity.stats.chart.aria', {
          defaultValue: 'Hours played per {{unit}}. Use the arrow keys to read each {{unit}}.',
          unit: unitWord,
        })}
        onPointerMove={onMove}
        onPointerLeave={() => setActive(null)}
        onKeyDown={onKey}
        onBlur={() => setActive(null)}
      >
        <svg viewBox={`0 0 ${CW} ${CH}`} aria-hidden="true">
          {ticks.map((v) => {
            const y = PAD_T + plotH * (1 - v / top);
            return (
              <g key={v}>
                <line className={st.gridLine} x1={PAD_L} x2={CW} y1={y} y2={y} />
                <text className={st.axis} x={PAD_L - 6} y={y + 3} textAnchor="end">
                  {hoursShort(v)}
                </text>
              </g>
            );
          })}
          {bars.map((b, i) => {
            const h = b.hours > 0 ? Math.max(2, (plotH * b.hours) / top) : 0;
            const y = CH - PAD_B - h;
            const bx = x(i);
            const rr = Math.min(r, h);
            const d = h
              ? `M${bx} ${CH - PAD_B} V${y + rr} q0 ${-rr} ${rr} ${-rr} h${bw - 2 * rr} q${rr} 0 ${rr} ${rr} V${CH - PAD_B} Z`
              : '';
            return (
              <g key={b.key}>
                {d ? (
                  <path
                    className={st.colBar}
                    data-bright={b.bright || undefined}
                    data-active={active === i || undefined}
                    data-dim={active != null && active !== i ? true : undefined}
                    d={d}
                    style={{ animationDelay: `${Math.min(i, 40) * 12}ms` }}
                  />
                ) : (
                  <rect className={st.zeroBar} x={bx} y={CH - PAD_B - 1} width={bw} height={1} />
                )}
                {i % every === 0 ? (
                  <text className={st.axis} x={bx + bw / 2} y={CH - 5} textAnchor="middle">
                    {n <= 8 ? WEEKDAYS_MON[(stats.per_day[i]?.weekday ?? 0) % 7] : b.tick}
                  </text>
                ) : null}
              </g>
            );
          })}
        </svg>
        {bar && active != null ? (
          <div
            className={st.tip}
            style={{ left: `${((x(active) + bw / 2) / CW) * 100}%` }}
            role="status"
          >
            <b>{bar.label}</b>
            <span>
              {hoursShort(bar.hours)} · {playsCount(bar.plays)}
            </span>
          </div>
        ) : null}
      </div>
      <div className={st.chartFoot}>
        {bars[busiest]?.hours > 0
          ? t('serverActivity.stats.chart.busiest', {
              defaultValue: 'Busiest {{unit}}: {{label}}, {{hours}}',
              unit: unitWord,
              label: bars[busiest].label,
              hours: hoursShort(bars[busiest].hours),
            })
          : t('serverActivity.stats.chart.none', { defaultValue: 'No plays in this range yet' })}
      </div>
    </div>
  );
}

const METHOD_ORDER: PlayMethod[] = ['direct_play', 'direct_stream', 'transcode'];

function HowItPlayed({ stats }: { stats: StatsPayload }) {
  const { t } = useTranslation();
  const total = METHOD_ORDER.reduce((sum, m) => sum + stats.methods[m].plays, 0);
  const topReason = Math.max(1, ...stats.reasons.map((r) => r.plays));
  return (
    <>
      <div
        className={st.stack}
        role="img"
        aria-label={METHOD_ORDER.map((m) =>
          t('serverActivity.stats.howItPlayed.ariaItem', {
            defaultValue: '{{method}} {{pct}}%',
            method: METHOD_LABEL[m],
            pct: stats.methods[m].pct ?? 0,
          }),
        ).join(', ')}
      >
        {METHOD_ORDER.map((m) =>
          stats.methods[m].plays ? (
            <i key={m} data-method={m} style={{ flexGrow: stats.methods[m].plays }} />
          ) : null,
        )}
        {!total ? <i data-empty style={{ flexGrow: 1 }} /> : null}
      </div>
      <div className={st.legend}>
        {METHOD_ORDER.map((m) => (
          <span key={m}>
            <i data-method={m} />
            {METHOD_LABEL[m]} <em>{stats.methods[m].pct ?? 0}%</em>
          </span>
        ))}
      </div>
      <div className={st.rlist}>
        <div className={st.rlistHead}>
          {t('serverActivity.stats.howItPlayed.reasonsTitle', {
            defaultValue: 'Why plays were converted',
          })}
        </div>
        {stats.reasons.length ? (
          stats.reasons.slice(0, 6).map((r) => (
            <div key={r.code} className={st.rrow}>
              <span className={st.rname}>{r.label}</span>
              <span className={st.rbar} data-tone="reason">
                <i style={{ transform: `scaleX(${r.plays / topReason})` }} />
              </span>
              <span className={st.rnum}>{r.plays}</span>
            </div>
          ))
        ) : (
          <div className={st.rquiet}>
            {t('serverActivity.stats.howItPlayed.nothingConverted', {
              defaultValue: 'Nothing had to be converted.',
            })}
          </div>
        )}
        {stats.hardware.total ? (
          <div className={cx(st.rrow, st.rrowQuiet)}>
            <span className={st.rname}>
              {t('serverActivity.stats.howItPlayed.hardware', {
                defaultValue: 'Converted in hardware',
              })}
            </span>
            <span />
            <span className={st.rnum}>
              {t('serverActivity.stats.howItPlayed.hardwareOf', {
                defaultValue: '{{hw}} of {{total}}',
                hw: stats.hardware.hw,
                total: stats.hardware.total,
              })}
            </span>
          </div>
        ) : null}
        {stats.unknown_method_plays ? (
          <div className={st.rquiet}>
            {t('serverActivity.stats.howItPlayed.unknownMethod', {
              defaultValue: '{{plays}} from Plex history have no method.',
              plays: playsCount(stats.unknown_method_plays),
            })}
          </div>
        ) : null}
      </div>
    </>
  );
}

function Heatmap({ stats }: { stats: StatsPayload }) {
  const { t } = useTranslation();
  const hm = stats.heatmap;
  const max = hm.max || 1;
  const note = heatmapNote(stats);
  return (
    <>
      <div
        className={st.heat}
        role="img"
        aria-label={
          note || t('serverActivity.stats.heatmap.aria', { defaultValue: 'No plays to map yet' })
        }
      >
        <span />
        {Array.from({ length: 24 }, (_, hour) => (
          <span key={`h${hour}`} className={st.heatX}>
            {hour % 6 === 0 ? hourTick(hour) : ''}
          </span>
        ))}
        {hm.cells.map((row, day) => [
          <span key={`d${day}`} className={st.heatY}>
            {WEEKDAYS_MON[day]}
          </span>,
          ...row.map((hours, hour) => {
            const v = Math.min(1, hours / max);
            return (
              <i
                key={`${day}-${hour}`}
                className={st.heatCell}
                title={t('serverActivity.stats.heatmap.cellTitle', {
                  defaultValue: '{{day}} {{hour}}: {{hours}}',
                  day: WEEKDAYS_MON[day],
                  hour: hourTick(hour),
                  hours: hoursShort(hours),
                })}
                style={{
                  background:
                    hours > 0
                      ? `rgba(var(--accent-rgb), ${(0.08 + v * 0.84).toFixed(2)})`
                      : undefined,
                }}
              />
            );
          }),
        ])}
      </div>
      <div className={st.heatFoot}>
        <span>
          {note ||
            t('serverActivity.stats.heatmap.nothing', {
              defaultValue: 'Nothing played in this range yet.',
            })}
        </span>
        <span className={st.ramp} aria-hidden="true">
          {t('serverActivity.stats.heatmap.less', { defaultValue: 'less' })} <i />{' '}
          {t('serverActivity.stats.heatmap.more', { defaultValue: 'more' })}
        </span>
      </div>
    </>
  );
}

function RankList({
  rows,
}: {
  rows: { key: string; name: string; value: number; hint?: string; home?: boolean }[];
}) {
  const { t } = useTranslation();
  const top = Math.max(1, ...rows.map((r) => r.value));
  if (!rows.length) {
    return (
      <div className={st.rquiet}>
        {t('serverActivity.stats.nothingYet', { defaultValue: 'Nothing yet.' })}
      </div>
    );
  }
  return (
    <>
      {rows.map((r) => (
        <div key={r.key} className={st.rrow} title={r.hint}>
          <span className={st.rname}>{r.name}</span>
          <span className={st.rbar} data-tone={r.home ? 'home' : undefined}>
            <i style={{ transform: `scaleX(${r.value / top})` }} />
          </span>
          <span className={st.rnum}>{numberText(r.value)}</span>
        </div>
      ))}
    </>
  );
}

function People({ stats }: { stats: StatsPayload }) {
  const { t } = useTranslation();
  if (!stats.people.length) {
    return (
      <div className={st.rquiet}>
        {t('serverActivity.stats.people.nobody', {
          defaultValue: 'Nobody has played anything yet.',
        })}
      </div>
    );
  }
  return (
    <div className={st.people}>
      {stats.people.map((p) => {
        const top = Math.max(...p.spark, 0.001);
        const second =
          p.lossless_pct != null && p.mostly?.kind === 'track'
            ? t('serverActivity.stats.people.lossless', {
                defaultValue: '{{pct}}% lossless',
                pct: p.lossless_pct,
              })
            : p.top_location && p.away_pct
              ? p.top_location
              : awayPhrase(p.away_pct);
        return (
          <div key={p.user} className={st.person}>
            <div className={st.personHead}>
              <Avatar name={p.user} url={p.avatar} size={30} />
              <div className={st.personText}>
                <div className={st.personName}>
                  {p.user}
                  {p.live ? (
                    <i
                      className={st.liveDot}
                      title={t('serverActivity.stats.people.playingNow', {
                        defaultValue: 'Playing now',
                      })}
                    />
                  ) : null}
                </div>
                <div className={st.personMeta}>
                  {hoursShort(p.hours)} · {playsCount(p.plays)}
                </div>
              </div>
            </div>
            <div className={st.mini} aria-hidden="true">
              {p.spark.map((h, i) => (
                <i
                  key={i}
                  style={{ transform: `scaleY(${Math.max(h > 0 ? 0.08 : 0.03, h / top)})` }}
                />
              ))}
            </div>
            <div className={st.personFacts}>
              {p.mostly ? (
                <>
                  {t('serverActivity.stats.people.mostly', { defaultValue: 'Mostly' })}{' '}
                  <b>{p.mostly.title}</b>
                </>
              ) : null}
              {p.devices.length ? ` · ${p.devices.slice(0, 2).join(', ')}` : ''}
              <br />
              {[
                second,
                p.live
                  ? t('serverActivity.stats.people.seenNow', { defaultValue: 'seen now' })
                  : ago(p.last_seen),
              ]
                .filter(Boolean)
                .join(' · ')}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function shelfSub(kind: keyof StatsPayload['top'], item: ShelfItem): string {
  const hrs = hoursShort(item.hours);
  if (kind === 'films') return `${peopleCount(item.people)} · ${hrs}`;
  if (kind === 'shows' || kind === 'anime') {
    return `${episodesCount(item.episodes ?? item.plays)} · ${hrs}`;
  }
  if (kind === 'artists') return `${tracksCount(item.tracks ?? item.plays)} · ${hrs}`;
  if (item.kind === 'podcast') {
    return i18nT('serverActivity.stats.shelf.podcast', {
      defaultValue: 'podcast · {{episodes}}',
      episodes: episodesCount(item.episodes ?? item.plays),
    });
  }
  const how = item.finished
    ? i18nT('serverActivity.stats.shelf.finished', { defaultValue: 'finished' })
    : item.percent != null
      ? i18nT('serverActivity.stats.shelf.percentThrough', {
          defaultValue: '{{percent}}% through',
          percent: item.percent,
        })
      : hrs;
  return item.user ? `${item.user} · ${how}` : how;
}

const SHELVES: {
  key: keyof StatsPayload['top'];
  title: string;
  kind: 'movie' | 'episode' | 'track' | 'audiobook';
}[] = [
  {
    key: 'films',
    get title() {
      return i18nT('serverActivity.stats.shelf.films', { defaultValue: 'Films' });
    },
    kind: 'movie',
  },
  {
    key: 'shows',
    get title() {
      return i18nT('serverActivity.stats.shelf.shows', { defaultValue: 'Shows' });
    },
    kind: 'episode',
  },
  {
    key: 'anime',
    get title() {
      return i18nT('serverActivity.stats.shelf.anime', { defaultValue: 'Anime' });
    },
    kind: 'episode',
  },
  {
    key: 'artists',
    get title() {
      return i18nT('serverActivity.stats.shelf.artists', { defaultValue: 'Artists' });
    },
    kind: 'track',
  },
  {
    key: 'books',
    get title() {
      return i18nT('serverActivity.stats.shelf.books', { defaultValue: 'Books & podcasts' });
    },
    kind: 'audiobook',
  },
];

function Shelves({ stats, onNavigate }: { stats: StatsPayload; onNavigate: () => void }) {
  const { t } = useTranslation();
  return (
    <div className={st.grid4}>
      {SHELVES.filter((shelf) => stats.top[shelf.key]).map((shelf) => {
        // the Anime shelf is there only while an anime library is usable
        const items = (stats.top[shelf.key] ?? []).slice(0, 5);
        return (
          <section key={shelf.key} className={st.panel} aria-label={shelf.title}>
            <div className={st.panelHead}>
              <b>{shelf.title}</b>
              <span>{t('serverActivity.stats.shelf.hoursColumn', { defaultValue: 'hours' })}</span>
            </div>
            {items.length ? (
              <ol className={st.shelf}>
                {items.map((item, i) => {
                  const inner = (
                    <>
                      <span className={st.rank}>{i + 1}</span>
                      <Poster
                        thumb={item.thumb}
                        image={item.image}
                        kind={
                          shelf.key === 'books' && item.kind === 'podcast' ? 'podcast' : shelf.kind
                        }
                        size="shelf"
                      />
                      <span className={st.shelfText}>
                        <span className={st.shelfTitle}>{item.title}</span>
                        <span className={st.shelfSub}>{shelfSub(shelf.key, item)}</span>
                      </span>
                    </>
                  );
                  return (
                    <li key={`${item.title}-${i}`}>
                      {item.link ? (
                        <button
                          type="button"
                          className={st.shelfItem}
                          onClick={() => {
                            onNavigate();
                            void openLink(item.link!, item.title);
                          }}
                        >
                          {inner}
                        </button>
                      ) : (
                        <div className={st.shelfItem}>{inner}</div>
                      )}
                    </li>
                  );
                })}
              </ol>
            ) : (
              <div className={st.rquiet}>
                {t('serverActivity.stats.nothingYet', { defaultValue: 'Nothing yet.' })}
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
}

function Panel({
  title,
  hint,
  children,
  className,
}: {
  title: string;
  hint?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={cx(st.panel, className)} aria-label={title}>
      <div className={st.panelHead}>
        <b>{title}</b>
        {hint ? <span>{hint}</span> : null}
      </div>
      {children}
    </section>
  );
}

function StatsSkeleton() {
  const { t } = useTranslation();
  return (
    <div
      aria-busy="true"
      aria-label={t('serverActivity.stats.loading', { defaultValue: 'Loading stats' })}
    >
      <div className={st.hero}>
        <Skel w="86%" h={20} />
        <Skel w="58%" h={20} className={st.skelGap} />
      </div>
      <div className={st.tiles}>
        {[0, 1, 2, 3, 4].map((i) => (
          <div key={i} className={st.tile}>
            <Skel w={70} h={10} />
            <Skel w={64} h={26} className={st.skelGap} />
            <Skel w="80%" h={10} className={st.skelGap} />
          </div>
        ))}
      </div>
      <div className={st.grid2}>
        <div className={st.panel}>
          <Skel w={150} h={12} />
          <Skel w="100%" h={150} className={st.skelGap} />
        </div>
        <div className={st.panel}>
          <Skel w={110} h={12} />
          <Skel w="100%" h={12} className={st.skelGap} />
          {[0, 1, 2, 3].map((i) => (
            <Skel key={i} w="100%" h={12} className={st.skelGap} />
          ))}
        </div>
      </div>
    </div>
  );
}

export function Stats({ days, onNavigate }: { days: number; onNavigate: () => void }) {
  const { t } = useTranslation();
  const { data, error, loading, retry } = useStats(days);

  if (!data) {
    if (loading) return <StatsSkeleton />;
    return (
      <ErrorState
        message={
          error ||
          t('serverActivity.stats.errors.load', { defaultValue: "Couldn't load the stats." })
        }
        onRetry={retry}
      />
    );
  }
  const range = rangeText(data.days);
  if (!data.tiles.plays.value) {
    return (
      <EmptyState
        icon={<ChartIcon size={22} />}
        title={t('serverActivity.stats.empty.title', {
          defaultValue: 'Nothing played in the last {{range}}',
          range,
        })}
        action={
          data.days < 365 ? (
            <Button tone="ghost" onClick={retry}>
              {t('serverActivity.stats.empty.checkAgain', { defaultValue: 'Check again' })}
            </Button>
          ) : undefined
        }
      >
        {t('serverActivity.stats.empty.body', {
          defaultValue:
            "Stats come from SoulSync's own play log: every play on Plex and Jellyfin, how long, how well and from where. They fill in as people watch and listen.",
        })}
      </EmptyState>
    );
  }

  return (
    <div className={st.view} data-stale={(loading && data.days !== days) || undefined}>
      <Hero stats={data} />
      <Tiles stats={data} />
      <div className={st.grid2}>
        <Panel
          title={t('serverActivity.stats.chart.panelTitle', {
            defaultValue: 'Hours played per {{unit}}',
            unit:
              data.days > 100
                ? t('serverActivity.stats.chart.unitWeek', { defaultValue: 'week' })
                : t('serverActivity.stats.chart.unitDay', { defaultValue: 'day' }),
          })}
          hint={
            data.days > 100
              ? t('serverActivity.stats.chart.hoverWeek', { defaultValue: 'hover a week' })
              : t('serverActivity.stats.chart.hoverDay', {
                  defaultValue: 'weekends brighter · hover a day',
                })
          }
        >
          <DayChart stats={data} />
        </Panel>
        <Panel
          title={t('serverActivity.stats.howItPlayed.title', { defaultValue: 'How it played' })}
          hint={playsCount(data.tiles.plays.value)}
        >
          <HowItPlayed stats={data} />
        </Panel>
      </div>
      <div className={st.grid2}>
        <Panel
          title={t('serverActivity.stats.heatmap.title', { defaultValue: 'When people play' })}
          hint={t('serverActivity.stats.heatmap.hint', {
            defaultValue: 'brighter means more hours',
          })}
        >
          <Heatmap stats={data} />
        </Panel>
        <div className={st.stackCol}>
          <Panel
            title={t('serverActivity.stats.players.title', { defaultValue: 'Players' })}
            hint={t('serverActivity.stats.rank.hintPlays', { defaultValue: 'plays' })}
          >
            <RankList
              rows={data.players.slice(0, 6).map((p) => ({
                key: p.product,
                name: p.product,
                value: p.plays,
                hint: t('serverActivity.stats.rank.hintPlayed', {
                  defaultValue: '{{hours}} played',
                  hours: hoursShort(p.hours),
                }),
              }))}
            />
          </Panel>
          <Panel
            title={t('serverActivity.stats.whereFrom.title', { defaultValue: 'Where from' })}
            hint={t('serverActivity.stats.rank.hintPlays', { defaultValue: 'plays' })}
          >
            <RankList
              rows={data.locations.slice(0, 6).map((l) => ({
                key: l.label,
                name: l.label,
                value: l.plays,
                hint: t('serverActivity.stats.rank.hintPlayed', {
                  defaultValue: '{{hours}} played',
                  hours: hoursShort(l.hours),
                }),
                home: l.home,
              }))}
            />
          </Panel>
        </div>
      </div>
      <Panel
        title={t('serverActivity.stats.people.title', { defaultValue: 'People' })}
        hint={t('serverActivity.stats.people.hint', { defaultValue: 'by hours played' })}
        className={st.spaced}
      >
        <People stats={data} />
      </Panel>
      <Shelves stats={data} onNavigate={onNavigate} />
    </div>
  );
}

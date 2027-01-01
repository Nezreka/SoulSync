import type { CSSProperties, MouseEvent } from 'react';

import clsx from 'clsx';
import { useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { AcqState, CalendarEpisode, CalendarMovie, CalendarRelease } from '../-calendar.types';

import { movieHref, openMovieDetail, showHref, stillOf } from '../-calendar.art';
import {
  BANDS,
  STATE_ORDER,
  airMins,
  bandOf,
  byAirTime,
  countStates,
  daysOf,
  episodeCode,
  fmtMins,
  formatMonthDay,
  formatWeekdayMonthDay,
  groupDrops,
  monthShortName,
  orderedCounts,
  parseISO,
  showHue,
  stateLabel,
  stateShort,
  weekdayLongName,
  weekdayShortName,
  weekdayShortNames,
  whyLine,
  type EpisodeGroup,
} from '../-calendar.model';
import { Art } from './art';
import styles from './calendar.module.css';
import { StatePill } from './state-pill';

type Open = (ep: CalendarEpisode) => void;

const MOVIE_TYPE: Record<CalendarMovie['type'], string> = {
  cinema: 'In cinemas',
  available: 'Home release',
};

/** A plain click opens the modal; cmd/ctrl/middle click keeps the real link. */
function clickOpen(e: MouseEvent, fn: () => void) {
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  fn();
}

export function releaseTypeLabel(type: string): string {
  if (type === 'album') return i18nT('releases.type.album', { defaultValue: 'Album' });
  if (type === 'ep') return i18nT('releases.type.ep', { defaultValue: 'EP' });
  if (type === 'single') return i18nT('releases.type.single', { defaultValue: 'Single' });
  return i18nT('releases.type.release', { defaultValue: 'Release' });
}
export const RELEASE_WHY: Record<CalendarRelease['state'], string> = {
  get owned() {
    return i18nT('releases.why.owned', { defaultValue: 'In your library' });
  },
  get wanted() {
    return i18nT('releases.why.wanted', { defaultValue: 'Wanted: the wishlist gets it' });
  },
  get upcoming() {
    return i18nT('releases.why.upcoming', { defaultValue: 'Coming out' });
  },
  get missing() {
    return i18nT('releases.why.missing', { defaultValue: "Out, and you don't have it" });
  },
};

function byDay<T>(items: T[], day: (t: T) => string): Map<string, T[]> {
  const m = new Map<string, T[]>();
  for (const it of items) {
    const k = day(it);
    const list = m.get(k);
    if (list) list.push(it);
    else m.set(k, [it]);
  }
  return m;
}

/** A thin bar of the day's states, in reading order. */
function StateBar({ items }: { items: { acq: AcqState }[] }) {
  const c = countStates(items);
  const n = items.length || 1;
  return (
    <div className={styles.bar} aria-hidden>
      {STATE_ORDER.filter((s) => c.get(s)).map((s) => (
        <i key={s} data-state={s} style={{ width: `${((c.get(s) ?? 0) / n) * 100}%` }} />
      ))}
    </div>
  );
}

function daySummary(items: { acq: AcqState }[], stateText?: (state: AcqState) => string): string {
  return orderedCounts(items)
    .map(([s, n]) =>
      stateText
        ? i18nT('calendar.daySummary.item', {
            count: n,
            state: stateText(s).toLowerCase(),
            defaultValue: '{{count}} {{state}}',
          })
        : `${n} ${stateLabel(s).toLowerCase()}`,
    )
    .join(' · ');
}

function groupLabel(g: EpisodeGroup, autoOn: boolean): string {
  if (g.eps.length > 1 && g.mixed) return `${g.ownedCount}/${g.eps.length}`;
  return stateShort({ acq: g.acq, progress: g.lead.progress }, { autoOn });
}

// ── week ───────────────────────────────────────────────────────────────────

export function WeekView({
  start,
  today,
  episodes,
  movies,
  releases = [],
  autoOn,
  onOpen,
  onOpenMovie,
  onOpenRelease,
  playerLinks = false,
  stateText,
}: {
  start: string;
  today: string;
  now: number;
  episodes: CalendarEpisode[];
  movies: CalendarMovie[];
  releases?: CalendarRelease[];
  autoOn: boolean;
  onOpen: Open;
  onOpenMovie?: (m: CalendarMovie) => void;
  onOpenRelease?: (r: CalendarRelease) => void;
  playerLinks?: boolean;
  /** the words for the release states; English unless the page translates them */
  stateText?: (state: AcqState) => string;
}) {
  const { t } = useTranslation();
  const days = daysOf(start, 7);
  const eps = byDay(episodes, (e) => e.air_date);
  const mvs = byDay(movies, (m) => m.date);
  const rls = byDay(releases, (r) => r.date);
  return (
    <div className={styles.week}>
      {days.map((day) => {
        const list = (eps.get(day) ?? []).slice().sort(byAirTime);
        const dayMovies = mvs.get(day) ?? [];
        const dayReleases = rls.get(day) ?? [];
        const d = parseISO(day);
        let lastBand: string | null = null;
        return (
          <section
            key={day}
            className={clsx(
              styles.col,
              day === today && styles.colToday,
              day < today && styles.colPast,
            )}
            aria-label={t('calendar.day.weekAria', {
              defaultValue: '{{weekday}} {{month}} {{day}}',
              weekday: weekdayLongName(d),
              month: monthShortName(d),
              day: d.getDate(),
            })}
          >
            <header className={styles.dh}>
              <div className={styles.dhRow}>
                <span className={styles.dhWd}>
                  {day === today
                    ? t('calendar.controls.today', { defaultValue: 'Today' })
                    : weekdayShortName(d)}
                </span>
                {list.length + dayMovies.length + dayReleases.length > 0 && (
                  <span className={styles.dhN}>
                    {list.length + dayMovies.length + dayReleases.length}
                  </span>
                )}
              </div>
              <div className={styles.dhDate}>{formatMonthDay(d)}</div>
              <StateBar items={[...list, ...dayMovies, ...dayReleases]} />
            </header>
            <div className={styles.list}>
              {dayReleases.map((r) => (
                <button
                  key={`r${r.id}`}
                  type="button"
                  className={clsx(styles.tile, styles.tileMovie)}
                  data-state={r.acq}
                  data-release={r.id}
                  onClick={() => onOpenRelease?.(r)}
                  title={`${r.artist_name} · ${r.title} · ${releaseTypeLabel(r.type)}`}
                >
                  <span className={styles.tileShow}>💿 {r.title}</span>
                  <span className={styles.tileRow}>
                    <span className={styles.tileMeta}>
                      {r.artist_name} · {releaseTypeLabel(r.type)}
                    </span>
                    <StatePill state={r.acq} label={stateText?.(r.acq)} />
                  </span>
                </button>
              ))}
              {dayMovies.map((m) => (
                <a
                  key={`m${m.tmdb_id}${m.type}`}
                  href={playerLinks ? undefined : movieHref(m)}
                  role={playerLinks ? 'button' : undefined}
                  tabIndex={playerLinks ? 0 : undefined}
                  style={playerLinks ? { cursor: 'pointer' } : undefined}
                  className={clsx(styles.tile, styles.tileMovie)}
                  data-state={m.acq}
                  onClick={(e) => {
                    if (playerLinks) {
                      e.preventDefault();
                      e.stopPropagation();
                      onOpenMovie?.(m);
                    } else {
                      clickOpen(e, () => (onOpenMovie ? onOpenMovie(m) : openMovieDetail(m)));
                    }
                  }}
                  title={`${m.title}${m.year ? ` (${m.year})` : ''} · ${MOVIE_TYPE[m.type]}`}
                >
                  <span className={styles.tileShow}>🎬 {m.title}</span>
                  <span className={styles.tileRow}>
                    <span className={styles.tileMeta}>{MOVIE_TYPE[m.type]}</span>
                    <StatePill
                      state={m.acq}
                      label={m.acq === 'downloading' ? `${m.progress ?? 0}%` : undefined}
                    />
                  </span>
                </a>
              ))}
              {groupDrops(list).map((g) => {
                const band = bandOf(airMins(g.lead.airs_time));
                const label = band !== lastBand ? BANDS.find((b) => b.key === band)?.label : null;
                lastBand = band;
                const time = fmtMins(airMins(g.lead.airs_time));
                return (
                  <div key={g.key} className={styles.tileWrap}>
                    {label && <div className={styles.band}>{label}</div>}
                    <a
                      href={playerLinks ? undefined : showHref(g.lead)}
                      role={playerLinks ? 'button' : undefined}
                      tabIndex={playerLinks ? 0 : undefined}
                      className={styles.tile}
                      data-state={g.acq}
                      style={
                        {
                          '--vcal-h': showHue(g.lead.show_title),
                          ...(playerLinks ? { cursor: 'pointer' } : {}),
                        } as CSSProperties
                      }
                      onClick={(e) => {
                        if (playerLinks) {
                          e.preventDefault();
                          e.stopPropagation();
                          onOpen(g.lead);
                        } else {
                          clickOpen(e, () => onOpen(g.lead));
                        }
                      }}
                      title={`${g.lead.show_title} · ${episodeCode(g)}${g.lead.title && g.eps.length === 1 ? ` · ${g.lead.title}` : ''} · ${whyLine(g.lead, { autoOn })}`}
                      data-cal-ep={String(g.lead.id)}
                    >
                      <span className={styles.tileShow}>{g.lead.show_title}</span>
                      <span className={styles.tileRow}>
                        <span className={styles.tileMeta}>
                          {episodeCode(g)}
                          {time ? ` · ${time}` : ''}
                          {g.eps.length > 1 ? ` · ${g.eps.length} eps` : ''}
                        </span>
                        <StatePill state={g.acq} label={groupLabel(g, autoOn)} />
                      </span>
                      {g.acq === 'downloading' && (
                        <span
                          className={styles.tileProg}
                          style={{ width: `${g.lead.progress ?? 0}%` }}
                        />
                      )}
                    </a>
                  </div>
                );
              })}
              {list.length + dayMovies.length + dayReleases.length === 0 && (
                <span className={styles.quiet}>
                  {t('calendar.week.nothingAirs', { defaultValue: 'Nothing airs' })}
                </span>
              )}
            </div>
          </section>
        );
      })}
    </div>
  );
}

// ── agenda ─────────────────────────────────────────────────────────────────

export function AgendaView({
  start,
  days,
  today,
  episodes,
  movies,
  releases = [],
  autoOn,
  onOpen,
  onOpenMovie,
  onOpenRelease,
  playerLinks = false,
  stateText,
}: {
  start: string;
  days: number;
  today: string;
  episodes: CalendarEpisode[];
  movies: CalendarMovie[];
  releases?: CalendarRelease[];
  autoOn: boolean;
  onOpen: Open;
  onOpenMovie?: (m: CalendarMovie) => void;
  onOpenRelease?: (r: CalendarRelease) => void;
  playerLinks?: boolean;
  /** the words for the release states; English unless the page translates them */
  stateText?: (state: AcqState) => string;
}) {
  const { t } = useTranslation();
  const eps = byDay(episodes, (e) => e.air_date);
  const mvs = byDay(movies, (m) => m.date);
  const rls = byDay(releases, (r) => r.date);
  const on = (d: string) =>
    (eps.get(d)?.length ?? 0) + (mvs.get(d)?.length ?? 0) + (rls.get(d)?.length ?? 0);
  const [showEarlier, setShowEarlier] = useState(false);
  const windowDays = daysOf(start, days);
  // on the week you're in, what's coming leads; the days already gone fold away
  const inWindow = windowDays.includes(today);
  const earlier = inWindow ? windowDays.filter((d) => d < today && on(d) > 0) : [];
  const earlierCount = earlier.reduce((n, d) => n + on(d), 0);
  const shown = inWindow && !showEarlier ? windowDays.filter((d) => d >= today) : windowDays;
  return (
    <div className={styles.agenda}>
      {earlier.length > 0 && (
        <button type="button" className={styles.earlier} onClick={() => setShowEarlier((v) => !v)}>
          {showEarlier
            ? t('calendar.agenda.hideEarlier', { defaultValue: 'Hide earlier this week' })
            : t('calendar.agenda.earlier', {
                count: earlierCount,
                defaultValue_one: 'Earlier this week · {{count}} item',
                defaultValue_other: 'Earlier this week · {{count}} items',
              })}
        </button>
      )}
      {shown.map((day) => {
        const list = (eps.get(day) ?? []).slice().sort(byAirTime);
        const dayMovies = mvs.get(day) ?? [];
        const dayReleases = rls.get(day) ?? [];
        if (!list.length && !dayMovies.length && !dayReleases.length) return null;
        const d = parseISO(day);
        const all = [...list, ...dayMovies, ...dayReleases];
        return (
          <section
            key={day}
            className={clsx(styles.agDay, day < today && styles.agDayPast)}
            data-day={day}
          >
            <header className={styles.agHead}>
              <h3>
                {formatWeekdayMonthDay(d)}
                {day === today && (
                  <span className={styles.agToday}>
                    {t('calendar.agenda.todayBadge', { defaultValue: 'TODAY' })}
                  </span>
                )}
              </h3>
              <span className={styles.agSum}>
                {t('calendar.agenda.itemCount', {
                  count: all.length,
                  defaultValue_one: '{{count}} item',
                  defaultValue_other: '{{count}} items',
                })}
                {' · '}
                {daySummary(all, stateText)}
              </span>
              <StateBar items={all} />
            </header>
            {dayReleases.map((r) => (
              <button
                key={`r${r.id}`}
                type="button"
                className={styles.row}
                data-release={r.id}
                onClick={() => onOpenRelease?.(r)}
              >
                <span className={clsx(styles.rowTime, styles.rowTimeNone)}>
                  {releaseTypeLabel(r.type)}
                </span>
                <span className={clsx(styles.thumb, styles.thumbPoster)}>
                  {r.image_url && <Art src={r.image_url} />}
                </span>
                <span className={styles.rowMain}>
                  <span className={styles.rowTitle}>{r.title}</span>
                  <span className={styles.rowSub}>
                    {r.artist_name}
                    {r.on_watchlist
                      ? ` · ${t('releases.card.onWatchlist', { defaultValue: 'on your watchlist' })}`
                      : ''}
                  </span>
                </span>
                <span className={styles.rowState}>
                  <StatePill state={r.acq} large label={stateText?.(r.acq)} />
                  <span className={styles.why}>{RELEASE_WHY[r.state]}</span>
                </span>
              </button>
            ))}
            {dayMovies.map((m) => (
              <a
                key={`m${m.tmdb_id}${m.type}`}
                href={playerLinks ? undefined : movieHref(m)}
                role={playerLinks ? 'button' : undefined}
                tabIndex={playerLinks ? 0 : undefined}
                style={playerLinks ? { cursor: 'pointer' } : undefined}
                className={styles.row}
                onClick={(e) => {
                  if (playerLinks) {
                    e.preventDefault();
                    e.stopPropagation();
                    onOpenMovie?.(m);
                  } else {
                    clickOpen(e, () => (onOpenMovie ? onOpenMovie(m) : openMovieDetail(m)));
                  }
                }}
              >
                <span className={clsx(styles.rowTime, styles.rowTimeNone)}>All day</span>
                <span className={clsx(styles.thumb, styles.thumbPoster)}>
                  {m.poster_url && <Art src={m.poster_url} />}
                </span>
                <span className={styles.rowMain}>
                  <span className={styles.rowTitle}>🎬 {m.title}</span>
                  <span className={styles.rowSub}>
                    {MOVIE_TYPE[m.type]}
                    {m.year ? ` · ${m.year}` : ''}
                  </span>
                </span>
                <span className={styles.rowState}>
                  <StatePill
                    state={m.acq}
                    label={
                      m.acq === 'downloading' ? `Downloading · ${m.progress ?? 0}%` : undefined
                    }
                    large
                  />
                  <span className={styles.why}>
                    {m.acq === 'owned' ? 'In your library' : 'On your wishlist'}
                  </span>
                </span>
              </a>
            ))}
            {groupDrops(list).map((g) => {
              const ep = g.lead;
              const time = fmtMins(airMins(ep.airs_time));
              const art = stillOf(ep, 400);
              return (
                <a
                  key={g.key}
                  href={playerLinks ? undefined : showHref(ep)}
                  role={playerLinks ? 'button' : undefined}
                  tabIndex={playerLinks ? 0 : undefined}
                  style={playerLinks ? { cursor: 'pointer' } : undefined}
                  className={styles.row}
                  onClick={(e) => {
                    if (playerLinks) {
                      e.preventDefault();
                      e.stopPropagation();
                      onOpen(ep);
                    } else {
                      clickOpen(e, () => onOpen(ep));
                    }
                  }}
                  data-cal-ep={String(ep.id)}
                >
                  <span className={clsx(styles.rowTime, !time && styles.rowTimeNone)}>
                    {time || 'Anytime'}
                  </span>
                  <span
                    className={styles.thumb}
                    style={{ '--vcal-h': showHue(ep.show_title) } as CSSProperties}
                  >
                    {art && <Art src={art} />}
                  </span>
                  <span className={styles.rowMain}>
                    <span className={styles.rowTitle}>{ep.show_title}</span>
                    <span className={styles.rowSub}>
                      {episodeCode(g)}
                      {g.eps.length > 1
                        ? ` · ${g.eps.length} episodes`
                        : ep.title
                          ? ` · ${ep.title}`
                          : ''}
                    </span>
                    <span className={styles.rowSub2}>
                      {[ep.network, ep.not_in_library ? 'Not in your library' : null]
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </span>
                  <span className={styles.rowState}>
                    <StatePill
                      state={g.acq}
                      large
                      label={
                        g.eps.length > 1 && g.mixed
                          ? `${g.ownedCount} of ${g.eps.length} in library`
                          : g.acq === 'downloading'
                            ? `Downloading · ${ep.progress ?? 0}%`
                            : g.acq === 'unaired' && autoOn
                              ? 'Upcoming · auto'
                              : undefined
                      }
                    />
                    {g.acq === 'downloading' && (
                      <span className={styles.progress}>
                        <i style={{ width: `${ep.progress ?? 0}%` }} />
                      </span>
                    )}
                    <span className={styles.why}>{whyLine(ep, { autoOn })}</span>
                  </span>
                </a>
              );
            })}
          </section>
        );
      })}
    </div>
  );
}

// ── month ──────────────────────────────────────────────────────────────────

/** One line per show per day ("Natural High ×3"), the state of its first episode. */
function byShow(list: CalendarEpisode[]): { title: string; acq: AcqState; n: number }[] {
  const out: { title: string; acq: AcqState; n: number }[] = [];
  const seen = new Map<string, { title: string; acq: AcqState; n: number }>();
  for (const e of list) {
    const k = String(e.show_tmdb_id ?? e.show_title);
    const hit = seen.get(k);
    if (hit) {
      hit.n += 1;
      // the line shows the state that most wants attention
      if (
        STATE_ORDER.indexOf(e.acq) > STATE_ORDER.indexOf(hit.acq) &&
        (e.acq === 'missing' || e.acq === 'failed')
      )
        hit.acq = e.acq;
      continue;
    }
    const row = { title: e.show_title, acq: e.acq, n: 1 };
    seen.set(k, row);
    out.push(row);
  }
  return out;
}

const MONTH_LINES = 4;

export function MonthView({
  start,
  anchor,
  today,
  episodes,
  movies,
  releases = [],
  onPickDay,
}: {
  start: string;
  anchor: string;
  today: string;
  episodes: CalendarEpisode[];
  movies: CalendarMovie[];
  releases?: CalendarRelease[];
  onPickDay: (day: string) => void;
}) {
  const { t } = useTranslation();
  const month = parseISO(anchor).getMonth();
  const eps = byDay(episodes, (e) => e.air_date);
  const mvs = byDay(movies, (m) => m.date);
  const rls = byDay(releases, (r) => r.date);
  return (
    <div className={styles.month} role="grid">
      {weekdayShortNames().map((w) => (
        <div key={w} className={styles.mwd} role="columnheader">
          {w}
        </div>
      ))}
      {daysOf(start, 42).map((day) => {
        const d = parseISO(day);
        const list = (eps.get(day) ?? []).slice().sort(byAirTime);
        const dayMovies = mvs.get(day) ?? [];
        const dayReleases = rls.get(day) ?? [];
        const lines = [
          ...dayReleases.map((r) => ({
            title: `💿 ${r.artist_name}: ${r.title}`,
            acq: r.acq,
            n: 1,
          })),
          ...dayMovies.map((m) => ({ title: `🎬 ${m.title}`, acq: m.acq, n: 1 })),
          ...byShow(list),
        ];
        const total = list.length + dayMovies.length + dayReleases.length;
        const dateText = t('calendar.day.weekAria', {
          defaultValue: '{{weekday}} {{month}} {{day}}',
          weekday: weekdayLongName(d),
          month: monthShortName(d),
          day: d.getDate(),
        });
        return (
          <button
            key={day}
            type="button"
            role="gridcell"
            className={clsx(
              styles.mc,
              d.getMonth() !== month && styles.mcOut,
              day === today && styles.mcToday,
            )}
            onClick={() => onPickDay(day)}
            aria-label={t('calendar.month.dayAria', {
              count: total,
              date: dateText,
              defaultValue_one: '{{date}}, {{count}} item',
              defaultValue_other: '{{date}}, {{count}} items',
            })}
          >
            <span className={styles.mn}>
              <span>{d.getDate()}</span>
              {total > 0 && <small>{total}</small>}
            </span>
            {total > 0 && <StateBar items={[...list, ...dayMovies, ...dayReleases]} />}
            {lines.slice(0, MONTH_LINES).map((l, i) => (
              <span key={i} className={styles.ml} data-state={l.acq}>
                <span className={styles.dot} aria-hidden />
                <span className={styles.mlText}>
                  {l.title}
                  {l.n > 1 && <em> ×{l.n}</em>}
                </span>
              </span>
            ))}
            {lines.length > MONTH_LINES && (
              <span className={styles.more}>
                {t('calendar.month.more', {
                  count: lines.length - MONTH_LINES,
                  defaultValue: '+{{count}} more',
                })}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

/**
 * History: SoulSync's own play log, newest first, grouped into binge runs
 * ("Andor · 3 episodes"). Filters in one row, a summary line, a heading per
 * day with its totals, and a row that opens to its timeline and facts. Pages
 * of 50 load as you reach the end.
 */

import type { ReactNode } from 'react';

import { memo, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';

import type {
  HistoryGroup,
  HistoryGroupDetail,
  HistoryPayload,
  PlayRow,
  TimelineBand,
} from '@/shell/server-activity-types';

import { t as i18nT, useTranslation } from '@/i18n';

import { type HistoryQuery, getHistory, getHistoryGroup, historyParams } from './api';
import { load, peek, put } from './cache';
import {
  METHOD_LABEL,
  browserZone,
  dayHeading,
  deviceLabel,
  duration,
  episodesCount,
  isoDay,
  mbps,
  numberText,
  partsCount,
  pausedPhrase,
  pausedValue,
  playedLine,
  playsCount,
  shortDate,
  stretchesCount,
  timeOfDay,
  tracksCount,
  whereLabel,
  serverWord,
} from './format';
import h from './history.module.css';
import { ChevronDown, ClockIcon, OpenIcon, SearchIcon } from './icons';
import { linkLabel, openLink } from './links';
import {
  Avatar,
  Button,
  EmptyState,
  ErrorState,
  Fact,
  MenuSelect,
  type MenuOption,
  MethodBadge,
  Poster,
  Segmented,
  Skel,
  TextBadge,
  cx,
  useDrawn,
} from './ui';

export interface HistoryFilters {
  kind: string;
  user: string;
  method: string;
  server: string;
  days: string;
  q: string;
}

export const NO_FILTERS: HistoryFilters = {
  kind: '',
  user: '',
  method: '',
  server: '',
  days: '7',
  q: '',
};

const KINDS = [
  {
    value: '',
    get label() {
      return i18nT('serverActivity.kindFilter.all', { defaultValue: 'All' });
    },
  },
  {
    value: 'movies',
    get label() {
      return i18nT('serverActivity.kindFilter.movies', { defaultValue: 'Movies' });
    },
  },
  {
    value: 'tv',
    get label() {
      return i18nT('serverActivity.kindFilter.tv', { defaultValue: 'TV' });
    },
  },
  {
    value: 'music',
    get label() {
      return i18nT('serverActivity.kindFilter.music', { defaultValue: 'Music' });
    },
  },
  {
    value: 'audiobooks',
    get label() {
      return i18nT('serverActivity.kindFilter.audiobooks', { defaultValue: 'Audiobooks' });
    },
  },
];

const METHODS: MenuOption[] = [
  {
    value: '',
    get label() {
      return i18nT('serverActivity.method.anyPlayback', { defaultValue: 'Any playback' });
    },
  },
  {
    value: 'direct_play',
    get label() {
      return i18nT('serverActivity.method.directPlay', { defaultValue: 'Direct Play' });
    },
  },
  {
    value: 'direct_stream',
    get label() {
      return i18nT('serverActivity.method.directStream', { defaultValue: 'Direct Stream' });
    },
  },
  {
    value: 'transcode',
    get label() {
      return i18nT('serverActivity.method.transcode', { defaultValue: 'Transcode' });
    },
  },
];

const RANGES: MenuOption[] = [
  {
    value: '1',
    get label() {
      return i18nT('serverActivity.historyRange.today', { defaultValue: 'Today' });
    },
  },
  {
    value: '7',
    get label() {
      return i18nT('serverActivity.historyRange.days7', { defaultValue: 'Last 7 days' });
    },
  },
  {
    value: '30',
    get label() {
      return i18nT('serverActivity.historyRange.days30', { defaultValue: 'Last 30 days' });
    },
  },
  {
    value: '90',
    get label() {
      return i18nT('serverActivity.historyRange.days90', { defaultValue: 'Last 90 days' });
    },
  },
  {
    value: '365',
    get label() {
      return i18nT('serverActivity.historyRange.year', { defaultValue: 'Last year' });
    },
  },
  {
    value: '',
    get label() {
      return i18nT('serverActivity.historyRange.allTime', { defaultValue: 'All time' });
    },
  },
];

export const PER_PAGE = 50;

export function toQuery(f: HistoryFilters, page: number, tz?: string): HistoryQuery {
  return {
    kind: f.kind || null,
    user: f.user || null,
    method: f.method || null,
    server: f.server || null,
    days: f.days ? Number(f.days) : null,
    q: f.q.trim() || null,
    page,
    per_page: PER_PAGE,
    tz,
  };
}

/** the groups of a page split under their day headings, in order */
export function byDay(groups: HistoryGroup[], tz?: string) {
  const out: { date: string; groups: HistoryGroup[] }[] = [];
  for (const g of groups) {
    const date = isoDay(g.started_at, tz);
    const last = out[out.length - 1];
    if (last && last.date === date) last.groups.push(g);
    else out.push({ date, groups: [g] });
  }
  return out;
}

interface Loaded {
  groups: HistoryGroup[];
  days: Map<string, { plays: number; played_ms: number }>;
  page: number;
  hasMore: boolean;
  summary: HistoryPayload['summary'];
  logStartedAt: number | null;
}

/** a cached answer younger than this is shown without asking again */
export const FRESH_MS = 15000;

export const historyKey = (filters: HistoryFilters, tz: string | undefined) =>
  `history${historyParams(toQuery(filters, 0, tz))}`;

function firstPage(d: HistoryPayload): Loaded {
  return {
    groups: d.groups,
    days: new Map(d.days.map((x) => [x.date, x])),
    page: 0,
    hasMore: d.has_more,
    summary: d.summary,
    logStartedAt: d.log_started_at,
  };
}

// the filters outlive a tab switch, so History comes back as it was left
const FILTERS_KEY = 'history:filters';
const remembered = () => peek<HistoryFilters>(FILTERS_KEY)?.data ?? NO_FILTERS;

/** the first page for the filters History will open with, read ahead */
export function prefetchHistory(tz: string | undefined): void {
  const filters = remembered();
  const key = historyKey(filters, tz);
  const hit = peek<HistoryPayload>(key);
  if (hit && Date.now() - hit.at < FRESH_MS) return;
  void load(key, () => getHistory(toQuery(filters, 0, tz))).catch(() => {
    // a nicety; the tab asks again when it opens
  });
}

function useHistory(filters: HistoryFilters, tz: string | undefined) {
  const key = historyKey(filters, tz);
  const initial = peek<HistoryPayload>(key)?.data;
  const [loaded, setLoaded] = useState<Loaded | null>(() => (initial ? firstPage(initial) : null));
  // the filters the rows on screen belong to: other filters dim them until the answer lands
  const [shownKey, setShownKey] = useState<string | null>(initial ? key : null);
  const [facets, setFacets] = useState<HistoryPayload['facets']>(() => initial?.facets ?? null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(!initial);
  const [more, setMore] = useState(false);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let live = true;
    const hit = peek<HistoryPayload>(key);
    // what is already known paints at once; the server is asked behind it
    if (hit) {
      setLoaded(firstPage(hit.data));
      setShownKey(key);
      if (hit.data.facets) setFacets(hit.data.facets);
      setError(null);
      if (Date.now() - hit.at < FRESH_MS && nonce === 0) {
        setLoading(false);
        return;
      }
    }
    setLoading(true);
    if (!hit) setError(null);
    load(key, () => getHistory(toQuery(filters, 0, tz)))
      .then((result) => {
        if (!live) return;
        setLoading(false);
        if (!result.ok || !result.data.ok) {
          setError(
            result.ok
              ? i18nT('serverActivity.errors.playLog', {
                  defaultValue: 'The play log could not be read.',
                })
              : result.error,
          );
          return;
        }
        const d = result.data;
        setError(null);
        if (d.facets) setFacets(d.facets);
        setLoaded(firstPage(d));
        setShownKey(key);
      })
      .catch(() => {
        // a newer filter took over
      });
    return () => {
      live = false;
    };
    // key stands for filters
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, nonce]);

  const loadMore = useCallback(async () => {
    if (!loaded || !loaded.hasMore || more) return;
    setMore(true);
    const next = loaded.page + 1;
    try {
      const result = await getHistory(toQuery(filters, next, tz));
      if (result.ok && result.data.ok) {
        const d = result.data;
        setLoaded((prev) => {
          if (!prev) return prev;
          const days = new Map(prev.days);
          for (const day of d.days) if (!days.has(day.date)) days.set(day.date, day);
          const seen = new Set(prev.groups.map((g) => g.group_key));
          return {
            ...prev,
            groups: [...prev.groups, ...d.groups.filter((g) => !seen.has(g.group_key))],
            days,
            page: next,
            hasMore: d.has_more,
          };
        });
      }
    } finally {
      setMore(false);
    }
  }, [loaded, more, filters, tz]);

  return {
    loaded,
    facets,
    error,
    loading,
    stale: loading && shownKey !== key,
    loadingMore: more,
    loadMore,
    retry: () => setNonce((x) => x + 1),
  };
}

// ── filters ──

function FilterBar({
  filters,
  setFilters,
  facets,
}: {
  filters: HistoryFilters;
  setFilters: (f: HistoryFilters) => void;
  facets: HistoryPayload['facets'];
}) {
  const { t } = useTranslation();
  const [text, setText] = useState(filters.q);
  const searchId = useId();
  const latest = useRef(filters);
  latest.current = filters;
  useEffect(() => setText(filters.q), [filters.q]);
  useEffect(() => {
    if (text === latest.current.q) return;
    const timer = setTimeout(() => setFilters({ ...latest.current, q: text }), 300);
    return () => clearTimeout(timer);
  }, [text, setFilters]);

  const people: MenuOption[] = [
    {
      value: '',
      label: t('serverActivity.filter.everyone', { defaultValue: 'Everyone' }),
    },
    ...(facets?.users ?? []).map((u) => ({
      value: u.user,
      label: u.user,
      hint: playsCount(u.plays),
      avatar: { name: u.user, url: u.avatar },
    })),
  ];
  const servers: MenuOption[] = [
    {
      value: '',
      label:
        (facets?.servers.length ?? 0) > 2
          ? t('serverActivity.filter.everyServer', { defaultValue: 'Every server' })
          : t('serverActivity.filter.bothServers', { defaultValue: 'Both servers' }),
    },
    ...(facets?.servers ?? []).map((server) => ({ value: server, label: serverWord(server) })),
  ];

  return (
    <div className={h.filters} role="search">
      <label className={h.search} htmlFor={searchId}>
        <SearchIcon size={14} />
        <input
          id={searchId}
          type="search"
          value={text}
          placeholder={t('serverActivity.filter.searchPlaceholder', {
            defaultValue: 'Search titles, people, players',
          })}
          aria-label={t('serverActivity.filter.searchLabel', {
            defaultValue: 'Search history',
          })}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Escape' && text) {
              event.stopPropagation();
              setText('');
            }
          }}
        />
      </label>
      <div className={h.kinds}>
        <Segmented
          label={t('serverActivity.filter.kind', { defaultValue: 'Kind' })}
          options={KINDS}
          value={filters.kind}
          onChange={(kind) => setFilters({ ...filters, kind })}
        />
      </div>
      <MenuSelect
        label={t('serverActivity.filter.person', { defaultValue: 'Person' })}
        value={filters.user}
        options={people}
        onChange={(user) => setFilters({ ...filters, user })}
      />
      <MenuSelect
        label={t('serverActivity.filter.playback', { defaultValue: 'Playback' })}
        value={filters.method}
        options={METHODS}
        onChange={(method) => setFilters({ ...filters, method })}
      />
      {(facets?.servers.length ?? 0) > 1 ? (
        <MenuSelect
          label={t('serverActivity.filter.server', { defaultValue: 'Server' })}
          value={filters.server}
          options={servers}
          onChange={(server) => setFilters({ ...filters, server })}
        />
      ) : null}
      <span className={h.rangeSlot}>
        <MenuSelect
          label={t('serverActivity.filter.dates', { defaultValue: 'Dates' })}
          value={filters.days}
          options={RANGES}
          align="end"
          onChange={(days) => setFilters({ ...filters, days })}
        />
      </span>
    </div>
  );
}

function SummaryLine({ summary }: { summary: HistoryPayload['summary'] }) {
  const { t } = useTranslation();
  const cells: [ReactNode, string][] = [
    [
      numberText(summary.plays),
      t('serverActivity.summary.plays', {
        count: summary.plays,
        defaultValue_one: 'play',
        defaultValue_other: 'plays',
      }),
    ],
    [duration(summary.played_ms), t('serverActivity.summary.played', { defaultValue: 'played' })],
    [
      summary.people,
      t('serverActivity.summary.people', {
        count: summary.people,
        defaultValue_one: 'person',
        defaultValue_other: 'people',
      }),
    ],
    [
      summary.converted_pct != null
        ? `${summary.converted_pct}%`
        : t('serverActivity.na', { defaultValue: 'n/a' }),
      t('serverActivity.summary.converted', { defaultValue: 'converted' }),
    ],
    [
      summary.away_places,
      t('serverActivity.summary.placeAway', {
        count: summary.away_places,
        defaultValue_one: 'place away from home',
        defaultValue_other: 'places away from home',
      }),
    ],
  ];
  return (
    <dl className={h.sumline}>
      {cells.map(([value, label]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

// ── a row ──

function placeOf(g: HistoryGroup): string {
  return whereLabel(g.connection.remote, g.connection.location);
}

function Played({ g }: { g: HistoryGroup }) {
  const { t } = useTranslation();
  const pct = g.book_percent ?? g.percent;
  const done = g.count > 0 && g.finished >= g.count;
  if (g.live) {
    return (
      <div className={h.played} data-live>
        <span className={h.liveTag}>
          <i aria-hidden="true" />
          {t('serverActivity.playingNow', { defaultValue: 'Playing now' })}
        </span>
        <span className={h.playedNum}>{playedLine(g)}</span>
      </div>
    );
  }
  return (
    <div className={h.played} data-done={done || undefined}>
      <span className={h.playedNum}>{playedLine(g)}</span>
      {g.source !== 'plex_history' && pct != null ? (
        <span className={h.miniBar} aria-hidden="true">
          <i style={{ transform: `scaleX(${Math.min(100, pct) / 100})` }} />
        </span>
      ) : null}
    </div>
  );
}

function Playback({ g }: { g: HistoryGroup }) {
  const { t } = useTranslation();
  if (!g.method) {
    return (
      <span className={h.muted}>{t('serverActivity.notKnown', { defaultValue: 'Not known' })}</span>
    );
  }
  const extra = g.change || g.quality;
  return (
    <div className={h.ql}>
      <MethodBadge method={g.method} label={g.method_label} />
      {extra ? <TextBadge>{extra}</TextBadge> : null}
    </div>
  );
}

const HistoryRow = memo(function HistoryRow({
  g,
  open,
  onToggle,
  onNavigate,
}: {
  g: HistoryGroup;
  open: boolean;
  onToggle: (key: string) => void;
  onNavigate: () => void;
}) {
  const { t } = useTranslation();
  const detailId = useId();
  const drawn = useDrawn(open);
  const device =
    deviceLabel(g.player) ||
    g.player.product ||
    t('serverActivity.unknownPlayer', { defaultValue: 'Unknown player' });
  return (
    <div className={h.row} data-open={open || undefined}>
      <button
        type="button"
        className={cx(h.grid, h.rowButton)}
        aria-expanded={open}
        aria-controls={detailId}
        onClick={() => onToggle(g.group_key)}
      >
        <span className={h.when}>{timeOfDay(g.started_at)}</span>
        <span className={h.titleCell}>
          <span className={h.posterSlot}>
            <Poster thumb={g.thumb} image={g.image} kind={g.kind} size="row" />
          </span>
          <span className={h.tt}>
            <span className={h.ttMain}>
              <span className={h.ttText}>{g.title}</span>
              {g.count > 1 && g.count_label ? (
                <span className={h.groupCount}>{g.count_label}</span>
              ) : null}
            </span>
            <span className={h.ttSub}>{g.subtitle}</span>
          </span>
        </span>
        <span className={h.person}>
          <Avatar name={g.user} url={g.user_avatar} />
          <span className={h.personName}>{g.user}</span>
        </span>
        <span className={h.where}>
          <b>{device}</b> · {placeOf(g)}
        </span>
        <span className={h.meta} aria-hidden="true">
          <Avatar name={g.user} url={g.user_avatar} size={18} />
          <b>{g.user}</b>
          <span>
            · {timeOfDay(g.started_at)} · {device} · {placeOf(g)}
          </span>
        </span>
        <Played g={g} />
        <Playback g={g} />
        <span className={h.chevron} aria-hidden="true">
          <ChevronDown size={13} />
        </span>
      </button>
      <div className={h.detailWrap} id={detailId} data-open={open || undefined} inert={!open}>
        <div className={h.detailClip}>
          {drawn ? <GroupDetail g={g} onNavigate={onNavigate} /> : null}
        </div>
      </div>
    </div>
  );
});

// ── the opened row ──

const detailCache = new Map<string, HistoryGroupDetail>();

/** the bands as fractions of the whole run */
export function timelineBands(bands: TimelineBand[]) {
  if (!bands.length)
    return { start: 0, end: 0, bands: [] as (TimelineBand & { left: number; width: number })[] };
  const start = Math.min(...bands.map((b) => b.start));
  const end = Math.max(...bands.map((b) => b.end));
  const span = Math.max(1, end - start);
  return {
    start,
    end,
    bands: bands.map((b) => ({
      ...b,
      left: ((b.start - start) / span) * 100,
      width: Math.max(0.4, ((b.end - b.start) / span) * 100),
    })),
  };
}

function playsFact(d: HistoryGroupDetail): { label: string; value: string; sub: string } {
  const plays = d.plays;
  const allDone = d.count > 0 && d.finished >= d.count;
  if (d.kind === 'episode' && plays.length > 1) {
    const eps = plays
      .map((p) => (p.episode != null ? `E${p.episode}` : null))
      .filter(Boolean)
      .reverse();
    return {
      label: i18nT('serverActivity.detail.episodes', { defaultValue: 'Episodes' }),
      value: eps.join(', ') || episodesCount(plays.length),
      sub: allDone
        ? i18nT('serverActivity.detail.eachToEnd', { defaultValue: 'each played to the end' })
        : i18nT('serverActivity.detail.finishedOf', {
            defaultValue: '{{finished}} of {{count}} played to the end',
            finished: d.finished,
            count: d.count,
          }),
    };
  }
  if ((d.kind === 'audiobook' || d.kind === 'podcast') && plays.some((p) => p.chapter)) {
    const chapters = plays.map((p) => p.chapter?.index).filter((x): x is number => x != null);
    const lo = Math.min(...chapters);
    const hi = Math.max(...chapters);
    return {
      label: i18nT('serverActivity.detail.chapters', { defaultValue: 'Chapters' }),
      value:
        lo === hi
          ? i18nT('serverActivity.chapter.one', {
              defaultValue: 'Chapter {{number}}',
              number: lo,
            })
          : i18nT('serverActivity.chapter.range', {
              defaultValue: 'Chapters {{from}} to {{to}}',
              from: lo,
              to: hi,
            }),
      sub:
        d.book_percent != null
          ? i18nT('serverActivity.detail.bookThrough', {
              defaultValue: 'book {{percent}}% through',
              percent: d.book_percent,
            })
          : partsCount(plays.length),
    };
  }
  if (plays.length > 1) {
    return {
      label:
        d.kind === 'track'
          ? i18nT('serverActivity.detail.tracks', { defaultValue: 'Tracks' })
          : i18nT('serverActivity.detail.plays', { defaultValue: 'Plays' }),
      value: d.kind === 'track' ? tracksCount(plays.length) : playsCount(plays.length),
      sub: allDone
        ? i18nT('serverActivity.detail.eachToEnd', { defaultValue: 'each played to the end' })
        : i18nT('serverActivity.detail.finishedToEnd', {
            defaultValue: '{{finished}} played to the end',
            finished: d.finished,
          }),
    };
  }
  const p = plays[0];
  return {
    label: i18nT('serverActivity.detail.played', { defaultValue: 'Played' }),
    value:
      p?.duration_ms != null
        ? i18nT('serverActivity.detail.playedOf', {
            defaultValue: '{{played}} of {{total}}',
            played: duration(d.played_ms),
            total: duration(p.duration_ms),
          })
        : duration(d.played_ms),
    sub:
      d.percent != null
        ? `${d.percent}% · ${
            d.live
              ? i18nT('serverActivity.detail.stillPlaying', { defaultValue: 'still playing' })
              : allDone
                ? i18nT('serverActivity.detail.toTheEnd', { defaultValue: 'to the end' })
                : i18nT('serverActivity.detail.stoppedPartWay', {
                    defaultValue: 'stopped part way',
                  })
          }`
        : '',
  };
}

function qualityFact(d: HistoryGroupDetail): { value: string; sub: string } {
  const qd = d.quality_detail;
  const video = qd?.video?.[0];
  const audio = qd?.audio?.[0];
  const value =
    [video, !video ? audio : null].filter(Boolean).join(' · ') ||
    d.quality ||
    i18nT('serverActivity.notKnown', { defaultValue: 'Not known' });
  let sub = '';
  if (d.method_changes.length) {
    const first = d.method_changes[0];
    sub = i18nT('serverActivity.detail.methodChanged', {
      defaultValue: '{{from}}, then {{to}} at {{time}}',
      from: METHOD_LABEL[first.from],
      to: METHOD_LABEL[first.to],
      time: timeOfDay(first.at),
    });
  } else if (d.method) {
    sub = i18nT('serverActivity.detail.methodWhole', {
      defaultValue: '{{method}} the whole time',
      method: METHOD_LABEL[d.method],
    });
  }
  if (d.hw_engine) sub += ` · ${d.hw_engine}`;
  return { value, sub };
}

function playTitle(p: PlayRow): string {
  if (p.kind === 'episode' && p.episode != null) {
    return `${p.season != null ? `S${p.season} ` : ''}E${p.episode} · ${p.title}`;
  }
  if (p.chapter)
    return `${i18nT('serverActivity.chapter.one', {
      defaultValue: 'Chapter {{number}}',
      number: p.chapter.index,
    })}${p.chapter.title ? ` · ${p.chapter.title}` : ''}`;
  if (p.kind === 'track' && p.track != null) return `${p.track}. ${p.title}`;
  return p.title;
}

function GroupDetail({ g, onNavigate }: { g: HistoryGroup; onNavigate: () => void }) {
  const { t } = useTranslation();
  const [detail, setDetail] = useState<HistoryGroupDetail | null>(
    () => (!g.live && detailCache.get(g.group_key)) || null,
  );
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    if (detail && !g.live && nonce === 0) return;
    const ctrl = new AbortController();
    setError(null);
    getHistoryGroup(g.group_key, ctrl.signal)
      .then((result) => {
        if (ctrl.signal.aborted) return;
        if (!result.ok || !result.data.ok) {
          setError(
            result.ok || result.status === 404
              ? i18nT('serverActivity.errors.playGone', {
                  defaultValue: 'This play is no longer in the log.',
                })
              : result.error,
          );
          return;
        }
        if (!result.data.live) detailCache.set(g.group_key, result.data);
        setDetail(result.data);
      })
      .catch(() => {
        // closed before it answered
      });
    return () => ctrl.abort();
    // detail is the cache, not a trigger
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [g.group_key, g.live, nonce]);

  if (error) {
    return (
      <div className={h.detail}>
        <div className={h.detailError} role="alert">
          {error}{' '}
          <Button tone="quiet" onClick={() => setNonce((x) => x + 1)}>
            {t('serverActivity.tryAgain', { defaultValue: 'Try again' })}
          </Button>
        </div>
      </div>
    );
  }
  if (!detail) {
    return (
      <div className={h.detail} aria-busy="true">
        <div className={h.tlHead}>
          <Skel w={50} h={10} />
          <Skel w={90} h={10} />
          <Skel w={50} h={10} />
        </div>
        <Skel w="100%" h={22} />
        <div className={h.facts}>
          {[0, 1, 2, 3].map((i) => (
            <Skel key={i} w="100%" h={62} />
          ))}
        </div>
      </div>
    );
  }

  const tl = timelineBands(detail.timeline);
  const plays = playsFact(detail);
  const quality = qualityFact(detail);
  const server = serverWord(detail.server);
  const serverName =
    detail.server_name && detail.server_name.toLowerCase() !== detail.server
      ? `${server} · ${detail.server_name}`
      : server;
  const bufferingNote = detail.buffering_ms
    ? t('serverActivity.history.bufferedFor', {
        defaultValue: 'buffered for {{duration}}',
        duration: duration(detail.buffering_ms),
      })
    : t('serverActivity.history.noBuffering', { defaultValue: 'no buffering' });
  const fromPlex = detail.source === 'plex_history';

  return (
    <div className={h.detail}>
      {fromPlex ? (
        <p className={h.plexNote}>
          {t('serverActivity.history.plexNote', {
            defaultValue:
              "This play came from Plex's own history, from before SoulSync kept its log. Plex records when and who, not how long or how well.",
          })}
        </p>
      ) : tl.bands.length ? (
        <>
          <div className={h.tlHead}>
            <span>{timeOfDay(tl.start)}</span>
            <span>
              {t('serverActivity.history.playbackTimeline', { defaultValue: 'Playback timeline' })}
            </span>
            <span>
              {detail.live
                ? t('serverActivity.history.now', { defaultValue: 'now' })
                : timeOfDay(tl.end)}
            </span>
          </div>
          <div className={h.timeline} role="img" aria-label={timelineWords(detail, tl.bands)}>
            {tl.bands.map((band, i) => (
              <i
                key={i}
                data-state={band.state}
                style={{ left: `${band.left}%`, width: `${band.width}%` }}
                title={t('serverActivity.history.bandTitle', {
                  defaultValue: '{{band}} {{from}} to {{to}}',
                  band: bandWord(band.state),
                  from: timeOfDay(band.start),
                  to: timeOfDay(band.end),
                })}
              />
            ))}
          </div>
          <div className={h.legend}>
            <span>
              <i data-state="playing" />
              {bandWord('playing')}
            </span>
            <span>
              <i data-state="paused" />
              {bandWord('paused')}
              {detail.pause_count
                ? t('serverActivity.history.legendFor', {
                    defaultValue: ' ({{duration}})',
                    duration: duration(detail.paused_ms),
                  })
                : t('serverActivity.history.legendNever', { defaultValue: ' (never)' })}
            </span>
            <span>
              <i data-state="buffering" />
              {bandWord('buffering')}
              {detail.buffering_ms
                ? t('serverActivity.history.legendFor', {
                    defaultValue: ' ({{duration}})',
                    duration: duration(detail.buffering_ms),
                  })
                : t('serverActivity.history.legendNone', { defaultValue: ' (none)' })}
            </span>
            {tl.bands.some((b) => b.state === 'between') ? (
              <span>
                <i data-state="between" />
                {bandWord('between')}
              </span>
            ) : null}
          </div>
        </>
      ) : null}

      <div className={h.facts}>
        <Fact label={plays.label} value={plays.value} sub={plays.sub} />
        <Fact
          label={t('serverActivity.history.factPaused', { defaultValue: 'Paused' })}
          value={
            pausedValue(detail.pause_count, detail.paused_ms) ??
            t('serverActivity.history.neverPaused', { defaultValue: 'Never paused' })
          }
          sub={bufferingNote}
        />
        <Fact
          label={t('serverActivity.history.factQuality', { defaultValue: 'Quality' })}
          value={quality.value}
          sub={quality.sub}
        />
        <Fact
          label={t('serverActivity.history.factServer', { defaultValue: 'Server' })}
          value={serverName}
          sub={[detail.connection.ip, placeOf(detail)].filter(Boolean).join(' · ')}
        />
      </div>

      {detail.reasons.length ? (
        <div className={h.reasons}>
          <span className={h.reasonsKey}>
            {t('serverActivity.history.whyConverted', { defaultValue: 'Why it converted' })}
          </span>
          {detail.reasons.map((r) => (
            <TextBadge key={r.code}>{r.label}</TextBadge>
          ))}
          {detail.reasons_inferred ? (
            <span className={h.inferred}>
              {t('serverActivity.history.reasonsInferred', {
                defaultValue: 'worked out by SoulSync from the stream details',
              })}
            </span>
          ) : null}
        </div>
      ) : null}

      {detail.plays.length > 1 ? (
        <ol
          className={h.plays}
          aria-label={t('serverActivity.history.eachPlay', { defaultValue: 'Each play' })}
        >
          {detail.plays.map((p) => (
            <li key={p.play_key} className={h.play}>
              <span className={h.playWhen}>{timeOfDay(p.started_at)}</span>
              <span className={h.playTitle}>{playTitle(p)}</span>
              <span className={h.playLen}>
                {duration(p.played_ms)}
                {p.percent != null ? ` · ${p.percent}%` : ''}
              </span>
              <span className={h.miniBar} aria-hidden="true">
                <i style={{ transform: `scaleX(${Math.min(100, p.percent ?? 0) / 100})` }} />
              </span>
            </li>
          ))}
        </ol>
      ) : null}

      <div className={h.detailFoot}>
        <span>
          {[
            detail.sent_kb
              ? t('serverActivity.history.sent', {
                  defaultValue: 'Sent {{size}}',
                  size: formatKb(detail.sent_kb),
                })
              : null,
            detail.peak_kbps
              ? t('serverActivity.history.peak', {
                  defaultValue: 'peak {{speed}}',
                  speed: mbps(detail.peak_kbps),
                })
              : null,
            detail.gaps
              ? t('serverActivity.history.missedStretches', {
                  defaultValue:
                    'SoulSync missed {{stretches}} (a restart or the server away), not counted as played',
                  stretches: stretchesCount(detail.gaps),
                })
              : null,
          ]
            .filter(Boolean)
            .join(' · ')}
        </span>
        {detail.link ? (
          <Button
            tone="link"
            onClick={() => {
              onNavigate();
              void openLink(detail.link!, detail.title);
            }}
          >
            {linkLabel(detail.link)}
            <OpenIcon size={13} />
          </Button>
        ) : null}
      </div>
    </div>
  );
}

const BAND_WORDS: Record<TimelineBand['state'], string> = {
  get playing() {
    return i18nT('serverActivity.history.bandPlaying', { defaultValue: 'Playing' });
  },
  get paused() {
    return i18nT('serverActivity.history.bandPaused', { defaultValue: 'Paused' });
  },
  get buffering() {
    return i18nT('serverActivity.history.bandBuffering', { defaultValue: 'Buffering' });
  },
  get waiting() {
    return i18nT('serverActivity.history.bandWaiting', { defaultValue: 'Waiting' });
  },
  get between() {
    return i18nT('serverActivity.history.bandBetween', { defaultValue: 'Between plays' });
  },
};

function bandWord(state: TimelineBand['state']): string {
  return BAND_WORDS[state];
}

function timelineWords(d: HistoryGroupDetail, bands: TimelineBand[]): string {
  const played = bands.filter((b) => b.state === 'playing').length;
  return i18nT('serverActivity.history.timelineWords', {
    defaultValue: 'Played in {{stretches}}, {{paused}}',
    stretches: stretchesCount(played),
    paused:
      pausedPhrase(d.pause_count, d.paused_ms)?.toLowerCase() ??
      i18nT('serverActivity.history.neverPausedLower', { defaultValue: 'never paused' }),
  });
}

export function formatKb(kb: number): string {
  const gb = kb / 1e6;
  if (gb >= 1) return `${gb >= 10 ? Math.round(gb) : gb.toFixed(1)} GB`;
  return `${Math.max(1, Math.round(kb / 1000))} MB`;
}

// ── the view ──

function HistorySkeleton() {
  const { t } = useTranslation();
  return (
    <div
      aria-busy="true"
      aria-label={t('serverActivity.history.loadingHistory', { defaultValue: 'Loading history' })}
    >
      <div className={h.sumline}>
        {[0, 1, 2, 3, 4].map((i) => (
          <div key={i}>
            <Skel w={54} h={20} />
            <Skel w={44} h={10} className={h.skelGap} />
          </div>
        ))}
      </div>
      <div className={h.day}>
        <Skel w={70} h={10} />
      </div>
      {[0, 1, 2, 3, 4, 5].map((i) => (
        <div key={i} className={h.row}>
          <div className={cx(h.grid, h.rowButton)} data-skeleton>
            <Skel w={46} h={11} />
            <span className={h.titleCell}>
              <Skel w={32} h={48} />
              <span className={h.tt}>
                <Skel w="70%" h={12} />
                <Skel w="45%" h={10} className={h.skelGap} />
              </span>
            </span>
            <span className={h.person}>
              <Skel w={20} h={20} round />
              <Skel w={40} h={11} />
            </span>
            <Skel w="70%" h={11} className={h.skelHideNarrow} />
            <Skel w="60%" h={11} className={h.skelHideNarrow} />
            <Skel w={90} h={20} className={h.skelHideNarrow} />
            <span />
          </div>
        </div>
      ))}
    </div>
  );
}

export function History({ onNavigate }: { onNavigate: () => void }) {
  const { t } = useTranslation();
  const tz = useMemo(() => browserZone(), []);
  const [filters, setFiltersState] = useState<HistoryFilters>(remembered);
  const setFilters = useCallback((next: HistoryFilters) => {
    put(FILTERS_KEY, next);
    setFiltersState(next);
  }, []);
  const { loaded, facets, error, loading, stale, loadingMore, loadMore, retry } = useHistory(
    filters,
    tz,
  );
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const sentinel = useRef<HTMLDivElement>(null);

  const toggle = useCallback(
    (key: string) =>
      setOpen((current) => {
        const next = new Set(current);
        if (next.has(key)) next.delete(key);
        else next.add(key);
        return next;
      }),
    [],
  );

  // reaching the end loads the next page
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !loaded?.hasMore || typeof IntersectionObserver === 'undefined') return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) void loadMore();
      },
      { rootMargin: '400px 0px' },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [loaded?.hasMore, loadMore]);

  const filtered =
    filters.kind || filters.user || filters.method || filters.server || filters.q.trim();
  const days = useMemo(() => (loaded ? byDay(loaded.groups, tz) : []), [loaded, tz]);

  let body: ReactNode;
  if (loading && !loaded) body = <HistorySkeleton />;
  else if (error && !loaded) body = <ErrorState message={error} onRetry={retry} />;
  else if (loaded && !loaded.groups.length) {
    body = filtered ? (
      <EmptyState
        icon={<SearchIcon size={22} />}
        title={t('serverActivity.history.nothingMatches', { defaultValue: 'Nothing matches' })}
        action={
          <Button tone="ghost" onClick={() => setFilters({ ...NO_FILTERS, days: filters.days })}>
            {t('serverActivity.history.clearFilters', { defaultValue: 'Clear filters' })}
          </Button>
        }
      >
        {t('serverActivity.history.nothingMatchesBody', {
          defaultValue:
            'No plays in this range fit those filters. Try a wider date range or fewer filters.',
        })}
      </EmptyState>
    ) : (
      <EmptyState
        icon={<ClockIcon size={22} />}
        title={
          filters.days
            ? t('serverActivity.history.noPlaysInRange', { defaultValue: 'No plays in this range' })
            : t('serverActivity.history.noPlaysYet', { defaultValue: 'No plays yet' })
        }
        action={
          filters.days ? (
            <Button tone="ghost" onClick={() => setFilters({ ...filters, days: '' })}>
              {t('serverActivity.history.showAllTime', { defaultValue: 'Show all time' })}
            </Button>
          ) : undefined
        }
      >
        {t('serverActivity.history.emptyBody', {
          defaultValue:
            'SoulSync writes down every play it sees on Plex and Jellyfin: who, what, how long, how well and from where. Plays show up here as soon as someone presses play.',
        })}
      </EmptyState>
    );
  } else if (loaded) {
    body = (
      <div className={h.results} data-stale={stale || undefined}>
        <SummaryLine summary={loaded.summary} />
        <div className={cx(h.grid, h.colHead)} aria-hidden="true">
          <span>{t('serverActivity.history.colWhen', { defaultValue: 'When' })}</span>
          <span>{t('serverActivity.history.colTitle', { defaultValue: 'Title' })}</span>
          <span>{t('serverActivity.history.colWho', { defaultValue: 'Who' })}</span>
          <span>{t('serverActivity.history.colWhere', { defaultValue: 'Player · where' })}</span>
          <span>{t('serverActivity.history.colPlayed', { defaultValue: 'Played' })}</span>
          <span>{t('serverActivity.history.colPlayback', { defaultValue: 'Playback' })}</span>
          <span />
        </div>
        {days.map((day) => {
          const totals = loaded.days.get(day.date);
          return (
            <section key={day.date} className={h.daySection} aria-label={dayHeading(day.date)}>
              <h3 className={h.day}>
                {dayHeading(day.date)}
                {totals ? (
                  <span>
                    {playsCount(totals.plays)} · {duration(totals.played_ms)}
                  </span>
                ) : null}
              </h3>
              {day.groups.map((g) => (
                <HistoryRow
                  key={g.group_key}
                  g={g}
                  open={open.has(g.group_key)}
                  onToggle={toggle}
                  onNavigate={onNavigate}
                />
              ))}
            </section>
          );
        })}
        <div ref={sentinel} className={h.more}>
          {loaded.hasMore ? (
            <Button
              tone="ghost"
              onClick={() => void loadMore()}
              busy={loadingMore}
              disabled={loadingMore}
            >
              {loadingMore
                ? t('serverActivity.history.loadingMore', { defaultValue: 'Loading…' })
                : t('serverActivity.history.showMore', { defaultValue: 'Show more' })}
            </Button>
          ) : loaded.logStartedAt ? (
            <span className={h.logNote}>
              {t('serverActivity.history.logNote', {
                defaultValue:
                  "SoulSync's own log started {{date}}. Anything older came from Plex's history.",
                date: shortDate(loaded.logStartedAt),
              })}
            </span>
          ) : null}
        </div>
      </div>
    );
  }

  return (
    <div className={h.view}>
      <FilterBar filters={filters} setFilters={setFilters} facets={facets} />
      {body}
    </div>
  );
}

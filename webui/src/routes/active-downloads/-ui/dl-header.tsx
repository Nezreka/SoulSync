/**
 * The downloads page header, one for both sides, drawn in the page frame
 * (components/page-header): the page name with one line that says where
 * things stand, and the Music | Video switch with the actions beside it;
 * then the views as pills with the filter chips at the end of the row; then
 * a live strip while anything moves.
 */

import type { TFunction } from 'i18next';

import { createContext, useContext, useEffect, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { useFeatureOn, useSidesOff } from '@/platform/features';

import type { ActionMenuItem } from '../../artist-detail/-ui/action-menu';

import { DlMore } from './dl-parts';

// ── the side switch ───────────────────────────────────────────────────────

export type DownloadsMedia = 'music' | 'video' | 'games';

export interface DownloadsMediaState {
  media: DownloadsMedia;
  setMedia: (media: DownloadsMedia) => void;
  /** live counts per side. null until that side has said anything. */
  active: Record<DownloadsMedia, number | null>;
  /** each side reports its own count as it polls. */
  reportActive: (media: DownloadsMedia, count: number) => void;
}

/** Provided by the unified page. Absent (a side rendered alone, in a test) means no switch. */
export const DownloadsMediaContext = createContext<DownloadsMediaState | null>(null);

/** a side tells the switch how many of its downloads are moving. */
export function useReportActive(media: DownloadsMedia, count: number): void {
  const ctx = useContext(DownloadsMediaContext);
  const report = ctx?.reportActive;
  useEffect(() => {
    report?.(media, count);
  }, [report, media, count]);
}

const MusicIcon = (
  <svg
    width="15"
    height="15"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    aria-hidden="true"
  >
    <path d="M9 18V5l12-2v13" />
    <circle cx="6" cy="18" r="3" />
    <circle cx="18" cy="16" r="3" />
  </svg>
);
const VideoIcon = (
  <svg
    width="15"
    height="15"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    aria-hidden="true"
  >
    <rect x="2" y="4" width="20" height="16" rx="2" />
    <path d="M7 4v16M17 4v16M2 12h20" />
  </svg>
);
const GamesIcon = (
  <svg
    width="15"
    height="15"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <rect x="2" y="6" width="20" height="12" rx="4" />
    <path d="M6 12h4M8 10v4M15 11h.01M18 13h.01" />
  </svg>
);

const SIDES = (t: TFunction): { media: DownloadsMedia; label: string; icon: React.ReactNode }[] => [
  {
    media: 'music',
    label: t('downloads.switcher.music', { defaultValue: 'Music' }),
    icon: MusicIcon,
  },
  {
    media: 'video',
    label: t('downloads.switcher.video', { defaultValue: 'Video' }),
    icon: VideoIcon,
  },
  {
    media: 'games',
    label: t('downloads.switcher.games', { defaultValue: 'Games' }),
    icon: GamesIcon,
  },
];

/** a side that is off for the whole server (#2783) has no downloads to go to,
 *  and one this profile hid is gone from the menu too. the open one stays, so
 *  an old link still shows where you are */
function MediaSwitch({ ctx }: { ctx: DownloadsMediaState }) {
  const { t } = useTranslation();
  const off = useSidesOff();
  // podcasts and audiobooks download on music's list: without music it's
  // theirs, and gone when they are too (#3051)
  const listen = [useFeatureOn('podcasts'), useFeatureOn('audiobooks')].some(Boolean);
  const musicOff = off.includes('music');
  const on = {
    music: !musicOff || listen,
    video: useFeatureOn('video') && !off.includes('video'),
    games: useFeatureOn('games') && !off.includes('games'),
  };
  const shown = SIDES(t)
    .filter((s) => s.media === ctx.media || on[s.media])
    .map((s) =>
      s.media === 'music' && musicOff
        ? { ...s, label: t('downloads.switcher.audio', { defaultValue: 'Audio' }) }
        : s,
    );
  if (shown.length < 2) return null;
  const side = (media: DownloadsMedia, label: string, icon: React.ReactNode) => {
    const n = ctx.active[media];
    return (
      <button
        key={media}
        type="button"
        role="tab"
        aria-selected={ctx.media === media}
        // the live count is decoration on the button; its name stays the side
        aria-label={label}
        className={`dlh-side${ctx.media === media ? ' dlh-side-on' : ''}`}
        onClick={() => ctx.setMedia(media)}
      >
        {icon}
        {label}
        {n ? (
          <span
            className="dlh-side-live"
            title={t('downloads.switcher.downloadingCount', {
              defaultValue: '{{n}} downloading',
              n,
            })}
          >
            {n}
          </span>
        ) : n === 0 ? (
          <span className="dlh-side-idle">
            {t('downloads.switcher.idle', { defaultValue: 'idle' })}
          </span>
        ) : null}
      </button>
    );
  };
  return (
    <div
      className="dlh-switch"
      role="tablist"
      aria-label={t('downloads.switcher.ariaLabel', { defaultValue: 'Downloads media' })}
    >
      {shown.map((s) => side(s.media, s.label, s.icon))}
    </div>
  );
}

// ── the speed graph ───────────────────────────────────────────────────────

/** How many 2s samples the graph keeps: one minute. */
export const SPEED_SAMPLES = 30;

/**
 * The last minute of combined speed, sampled every 2s from whatever the page
 * last polled. browser-only on purpose: it starts empty when the page opens
 * and fills as you watch, nothing is stored server-side.
 */
export function useSpeedSamples(speed: number, live: boolean, everyMs = 2000): number[] {
  const latest = useRef(speed);
  latest.current = speed;
  const [samples, setSamples] = useState<number[]>([]);
  useEffect(() => {
    if (!live) return undefined;
    const tick = () => setSamples((prev) => [...prev, latest.current || 0].slice(-SPEED_SAMPLES));
    tick();
    const timer = setInterval(tick, everyMs);
    return () => clearInterval(timer);
  }, [live, everyMs]);
  return samples;
}

/** area + line, scaled to the busiest sample. nothing drawn under two points. */
export function Sparkline({ samples }: { samples: number[] }) {
  const { t } = useTranslation();
  if (samples.length < 2) return <div className="dlh-spark dlh-spark-empty" aria-hidden="true" />;
  const w = 180;
  const h = 44;
  const max = Math.max(...samples, 1);
  const step = w / (SPEED_SAMPLES - 1);
  const x0 = w - step * (samples.length - 1);
  const pts = samples.map((v, i) => [x0 + i * step, h - 3 - (v / max) * (h - 8)] as const);
  const line = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join(' ');
  const area = `${line} L${w} ${h} L${x0.toFixed(1)} ${h} Z`;
  return (
    <svg
      className="dlh-spark"
      viewBox={`0 0 ${w} ${h}`}
      preserveAspectRatio="none"
      role="img"
      aria-label={t('downloads.header.speedAria', {
        defaultValue: 'Download speed over the last minute',
      })}
    >
      <defs>
        <linearGradient id="dlh-spark-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="rgb(var(--accent-rgb))" stopOpacity="0.4" />
          <stop offset="1" stopColor="rgb(var(--accent-rgb))" stopOpacity="0" />
        </linearGradient>
      </defs>
      <path className="dlh-spark-area" d={area} fill="url(#dlh-spark-fill)" />
      <path className="dlh-spark-line" d={line} />
    </svg>
  );
}

// ── the header ────────────────────────────────────────────────────────────

export interface DlHeaderTab {
  value: string;
  label: string;
  title?: string;
  badge?: number | null;
  /** the old automation selector, kept on the tab. */
  dataFilter?: string;
}

export interface DlHeaderChip {
  value: string;
  label: string;
  count: number;
  bad?: boolean;
}

export interface DlLive {
  speedText: string;
  speedBps: number;
  downloading: number;
  done: number;
  active: number;
  queued: number;
  failed: number;
  /** the first thing moving: "Saudade" + "MARCØS". */
  nowTitle?: string;
  nowSub?: string;
  /** how many others are moving beside it. */
  nowMore?: number;
  etaText?: string;
}

export interface DlHeaderProps {
  tabs: DlHeaderTab[];
  view: string;
  onView: (value: string) => void;
  chips: DlHeaderChip[] | null;
  filter: string;
  onFilter: (value: string) => void;
  historyCount: number | null;
  onOpenHistory: (() => void) | null;
  menu: ActionMenuItem[];
  live: DlLive | null;
  /** the one line shown when nothing moves. */
  quiet: string;
}

function LiveStrip({ live }: { live: DlLive }) {
  const { t } = useTranslation();
  const samples = useSpeedSamples(live.speedBps, true);
  const total = Math.max(1, live.done + live.active + live.queued + live.failed);
  const pct = (n: number) => `${(n / total) * 100}%`;
  return (
    <div className="dlh-strip" id="adl-count">
      <div className="dlh-speed">
        <strong>{live.speedText || '·'}</strong>
        <span>
          {t('downloads.header.downloadingCount', {
            defaultValue: '{{n}} downloading',
            n: live.downloading,
          })}
        </span>
      </div>
      <div className="dlh-now">
        {live.nowTitle ? (
          <div className="dlh-now-line">
            {t('downloads.header.now', { defaultValue: 'Now:' })} <b>{live.nowTitle}</b>
            {live.nowSub ? ` · ${live.nowSub}` : ''}
            {live.nowMore
              ? t('downloads.header.andMore', { defaultValue: ', and {{n}} more', n: live.nowMore })
              : ''}
            {live.etaText ? (
              <>
                {' · '}
                <b>{live.etaText}</b>
              </>
            ) : null}
          </div>
        ) : (
          <div className="dlh-now-line">
            {live.etaText || t('downloads.header.workingOnIt', { defaultValue: 'Working on it' })}
          </div>
        )}
        <div className="dlh-bar" aria-hidden="true">
          <i className="dlh-bar-done" style={{ width: pct(live.done) }} />
          <i className="dlh-bar-fail" style={{ width: pct(live.failed) }} />
          <i className="dlh-bar-active" style={{ width: pct(live.active) }} />
        </div>
        <div className="dlh-legend">
          <span className="dlh-l-done">
            <em>{live.done}</em> {t('downloads.header.legendDone', { defaultValue: 'done' })}
          </span>
          <span className="dlh-l-active">
            <em>{live.active}</em> {t('downloads.header.legendActive', { defaultValue: 'active' })}
          </span>
          {live.queued ? (
            <span className="dlh-l-queued">
              <em>{live.queued}</em>{' '}
              {t('downloads.header.legendQueued', { defaultValue: 'queued' })}
            </span>
          ) : null}
          {live.failed ? (
            <span className="dlh-l-failed">
              <em>{live.failed}</em>{' '}
              {t('downloads.header.legendFailed', { defaultValue: 'failed' })}
            </span>
          ) : null}
        </div>
      </div>
      <Sparkline samples={samples} />
    </div>
  );
}

const HistoryIcon = (
  <svg
    width="15"
    height="15"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <path d="M3 3v5h5" />
    <path d="M3.05 13A9 9 0 1 0 6 5.3L3 8" />
    <path d="M12 7v5l4 2" />
  </svg>
);

export function DlHeader({
  tabs,
  view,
  onView,
  chips,
  filter,
  onFilter,
  historyCount,
  onOpenHistory,
  menu,
  live,
  quiet,
}: DlHeaderProps) {
  const { t } = useTranslation();
  const ctx = useContext(DownloadsMediaContext);
  return (
    <div className="dlh" data-tour="downloads.header">
      <header className="pgf-head">
        <div className="pgf-head-main">
          <h1 className="pgf-title">
            {t('downloads.header.title', { defaultValue: 'Downloads' })}
          </h1>
          {live ? (
            <p className="pgf-status">
              <b>{live.downloading}</b>{' '}
              {t('downloads.header.statusDownloading', { defaultValue: 'downloading' })}
              {live.speedText ? (
                <>
                  {' '}
                  {t('downloads.header.statusAt', { defaultValue: 'at' })} <b>{live.speedText}</b>
                </>
              ) : null}
              {live.queued ? (
                <>
                  {', '}
                  <b>{live.queued}</b>{' '}
                  {t('downloads.header.statusQueued', { defaultValue: 'queued' })}
                </>
              ) : null}
              {live.failed ? (
                <>
                  {', '}
                  <b>{live.failed}</b>{' '}
                  {t('downloads.header.statusFailed', { defaultValue: 'failed' })}
                </>
              ) : null}
            </p>
          ) : quiet ? (
            // the quiet line is the status when nothing moves
            <p className="pgf-status dlh-quiet" id="adl-count">
              {quiet}
            </p>
          ) : null}
        </div>
        <div className="pgf-actions dlh-actions" id="adl-actions">
          {ctx ? <MediaSwitch ctx={ctx} /> : null}
          {onOpenHistory ? (
            <button
              type="button"
              className="pgf-btn dlh-history"
              title={t('downloads.header.historyTitle', { defaultValue: 'Download history' })}
              onClick={onOpenHistory}
            >
              {HistoryIcon}
              {t('downloads.header.history', { defaultValue: 'History' })}
              {historyCount ? (
                <span className="dlh-history-n" data-vdh-count>
                  {historyCount.toLocaleString()}
                </span>
              ) : null}
            </button>
          ) : null}
          <span className="dlh-more">
            <DlMore
              items={menu}
              label={t('downloads.header.actionsLabel', { defaultValue: 'Download actions' })}
            />
          </span>
        </div>
      </header>

      <div className="pgf-bar dlh-nav">
        <div className="pgf-pills dlh-tabs" id="adl-view-tabs" role="tablist">
          {tabs.map((tab) => (
            <button
              key={tab.value}
              type="button"
              role="tab"
              aria-selected={view === tab.value}
              className={`pgf-pill dlh-tab${view === tab.value ? ' dlh-tab-on' : ''}`}
              data-filter={tab.dataFilter}
              title={tab.title}
              onClick={() => onView(tab.value)}
            >
              {tab.label}
              {/* how much is waiting, so a full queue doesn't look like an empty one */}
              {tab.badge ? <span className="pgf-pill-count dlh-badge">{tab.badge}</span> : null}
            </button>
          ))}
        </div>
        {chips ? (
          <div className="pgf-bar-end dlh-chips" id="adl-filter-pills">
            {chips.map((chip) => (
              <button
                key={chip.value}
                type="button"
                data-own-size=""
                className={`dlh-chip${filter === chip.value ? ' dlh-chip-on' : ''}${chip.count ? '' : ' dlh-chip-zero'}${chip.bad && chip.count ? ' dlh-chip-bad' : ''}`}
                data-filter={chip.value}
                aria-pressed={filter === chip.value}
                onClick={() => onFilter(chip.value)}
              >
                {chip.label}
                {chip.count ? <b>{chip.count}</b> : null}
              </button>
            ))}
          </div>
        ) : null}
      </div>

      {chips && live ? <LiveStrip live={live} /> : null}
    </div>
  );
}

/** "Nothing downloading. 3 finished today, last at 9:41 PM." */
export function quietLine(finishedToday: number, lastAt: string): string {
  if (!finishedToday)
    return i18nT('downloads.header.quietNone', { defaultValue: 'Nothing downloading.' });
  return lastAt
    ? i18nT('downloads.header.quietFinishedLast', {
        count: finishedToday,
        defaultValue_one: 'Nothing downloading. {{count}} finished today, last at {{time}}.',
        defaultValue_other: 'Nothing downloading. {{count}} finished today, last at {{time}}.',
        time: lastAt,
      })
    : i18nT('downloads.header.quietFinished', {
        count: finishedToday,
        defaultValue_one: 'Nothing downloading. {{count}} finished today.',
        defaultValue_other: 'Nothing downloading. {{count}} finished today.',
      });
}

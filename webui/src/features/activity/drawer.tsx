/**
 * The Activity drawer (#2769): the jobs running now, from every job system,
 * and what finished lately. It reads the jobs by their ids from the systems
 * that run them, so a refresh, another page or another tab finds the same
 * job; nothing here ever starts one. Controls show only where the job can
 * take them and the viewer may (the server checks both again).
 *
 * The frame is the Server Activity drawer's (same layer, same slide).
 */

import type { KeyboardEvent } from 'react';

import { useCallback, useEffect, useId, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { ActivityJob, JobAction } from './api';
import type { Tab } from './tabs';

import d from '../server-activity/drawer.module.css';
import { CloseIcon, OpenIcon, RetryIcon } from '../server-activity/icons';
import { Button, EmptyState, ErrorState, Segmented, Skel } from '../server-activity/ui';
import { controlJob, retryLibraryUpgrade } from './api';
import {
  ACTION_LABEL,
  STATE_LABEL,
  clockText,
  elapsedNow,
  formatDuration,
  fraction,
  isLive,
  progressText,
  upgradeFailed,
  whenText,
} from './format';
import j from './jobs.module.css';
import { useActivity, useClock } from './live';
import { TAB_LABEL } from './tabs';

const EXIT_MS = 420;
const WAITING = new Set(['paused', 'interrupted']);

/** a cancel is asked about first, in the SoulSync confirm modal */
async function sureToCancel(job: ActivityJob): Promise<boolean> {
  const options = {
    title: i18nT('activity.cancel.title', { defaultValue: 'Cancel this job?' }),
    message: i18nT('activity.cancel.message', {
      defaultValue: '{{job}} stops after the step it is on. What it finished so far stays done.',
      job: job.title || job.type,
    }),
    confirmText: i18nT('activity.cancel.confirm', { defaultValue: 'Cancel job' }),
    cancelText: i18nT('activity.cancel.keep', { defaultValue: 'Keep it' }),
    destructive: true,
  };
  if (typeof window.showConfirmDialog === 'function') return window.showConfirmDialog(options);
  return window.confirm(options.message);
}
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

export interface DrawerProps {
  open: boolean;
  tab: Tab;
  onTab: (tab: Tab) => void;
  onClose: () => void;
}

async function openLink(href: string): Promise<void> {
  const router = window.SoulSyncWebRouter;
  if (router?.navigateToHref && (await router.navigateToHref(href))) return;
  window.location.assign(href);
}

function JobRow({
  job,
  receivedAt,
  now,
  isAdmin,
  busy,
  onControl,
  onOpen,
}: {
  job: ActivityJob;
  receivedAt: number;
  now: number;
  isAdmin: boolean;
  busy: JobAction | null;
  onControl: (job: ActivityJob, action: JobAction) => void;
  onOpen: (href: string) => void;
}) {
  const { t } = useTranslation();
  const share = fraction(job);
  const failedUpgrade = upgradeFailed(job);
  const state = failedUpgrade ? 'failed' : job.state;
  const live = isLive(job.state);
  const elapsed = elapsedNow(job, receivedAt, now);
  const finished = !live && job.finished_at;
  const facts = [
    job.started_at
      ? t('activity.row.started', {
          defaultValue: 'Started {{when}}',
          when: whenText(job.started_at, now),
        })
      : '',
    elapsed != null
      ? finished
        ? t('activity.row.took', {
            defaultValue: 'took {{duration}}',
            duration: formatDuration(elapsed),
          })
        : live
          ? t('activity.row.live', {
              defaultValue: 'running {{duration}}',
              duration: formatDuration(elapsed),
            })
          : t('activity.row.ran', {
              defaultValue: 'ran {{duration}}',
              duration: formatDuration(elapsed),
            })
      : '',
    progressText(job),
  ].filter(Boolean);
  return (
    <li className={j.row} data-state={state} aria-busy={busy ? true : undefined}>
      <div className={j.head}>
        <span className={j.type}>{job.type}</span>
        <span className={j.state} data-state={state}>
          <i aria-hidden="true" />
          {STATE_LABEL[state] ?? state}
        </span>
      </div>
      <div className={j.title}>
        {job.title}
        {job.scope && job.scope !== job.title ? (
          <span className={j.scope}> · {job.scope}</span>
        ) : null}
      </div>
      {job.phase ? <div className={j.phase}>{job.phase}</div> : null}
      {live || job.state === 'paused' || job.state === 'interrupted' ? (
        <div
          className={j.bar}
          data-indeterminate={share == null && live ? true : undefined}
          role="progressbar"
          aria-label={t('activity.row.progressLabel', {
            defaultValue: '{{title}} progress',
            title: job.title,
          })}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={share == null ? undefined : Math.round(share * 100)}
        >
          <span style={share == null ? undefined : { width: `${Math.round(share * 100)}%` }} />
        </div>
      ) : null}
      <div className={j.facts} title={clockText(job.started_at)}>
        {facts.join(' · ')}
        {finished ? (
          <>
            {' · '}
            {t('activity.row.finished', {
              defaultValue: 'finished {{when}}',
              when: whenText(job.finished_at, now),
            })}
          </>
        ) : null}
      </div>
      {job.error ? (
        <div className={j.error} role="note">
          {job.error}
        </div>
      ) : job.summary ? (
        <div className={j.summary}>{job.summary}</div>
      ) : null}
      {job.controls.length || job.link ? (
        <div className={j.actions}>
          {failedUpgrade && isAdmin ? (
            <Button
              busy={busy === 'resume'}
              disabled={busy !== null}
              onClick={() => onControl(job, 'resume')}
            >
              {busy === 'resume'
                ? t('activity.row.retrying', { defaultValue: 'Retrying…' })
                : t('activity.row.retryNow', { defaultValue: 'Retry now' })}
            </Button>
          ) : null}
          {job.controls.map((action) => (
            <Button
              key={action}
              tone={action === 'cancel' ? 'stop' : undefined}
              busy={busy === action}
              disabled={busy !== null}
              onClick={() => onControl(job, action)}
            >
              {busy === action ? `${ACTION_LABEL[action]}…` : ACTION_LABEL[action]}
            </Button>
          ))}
          {job.link ? (
            <Button tone="link" onClick={() => onOpen(job.link!.href)}>
              <OpenIcon size={14} />
              {job.link.label}
            </Button>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

function Loading() {
  return (
    <ul className={j.list} aria-hidden="true">
      {[0, 1].map((i) => (
        <li key={i} className={j.row}>
          <Skel w="30%" h={10} />
          <Skel w="70%" h={14} />
          <Skel w="100%" h={6} />
        </li>
      ))}
    </ul>
  );
}

export function Drawer({ open, tab, onTab, onClose }: DrawerProps) {
  const { t } = useTranslation();
  const [mounted, setMounted] = useState(open);
  const [shown, setShown] = useState(false);
  const [source, setSource] = useState('all');
  const [system, setSystem] = useState(false);
  const [busy, setBusy] = useState<Record<string, JobAction>>({});
  const [said, setSaid] = useState<string | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const panelId = useId();
  const tabId = (t: Tab) => `${panelId}-tab-${t}`;

  const live = useActivity(open, tab === 'recent', system);
  const now = useClock(open);

  useEffect(() => {
    if (open) {
      setMounted(true);
      const frame = requestAnimationFrame(() => requestAnimationFrame(() => setShown(true)));
      return () => cancelAnimationFrame(frame);
    }
    setShown(false);
    const timer = setTimeout(() => setMounted(false), EXIT_MS);
    return () => clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (!open || !mounted) return;
    const before = document.activeElement as HTMLElement | null;
    const frame = requestAnimationFrame(() => panel.current?.focus({ preventScroll: true }));
    return () => {
      cancelAnimationFrame(frame);
      const back =
        before && before !== document.body ? before : document.getElementById('notif-bell-btn');
      back?.focus?.({ preventScroll: true });
    };
  }, [open, mounted]);

  useEffect(() => {
    if (body.current) body.current.scrollTop = 0;
  }, [tab]);

  const onKeyDown = useCallback(
    (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onClose();
        return;
      }
      if (event.key !== 'Tab' || !panel.current) return;
      const items = Array.from(panel.current.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    },
    [onClose],
  );

  const onControl = useCallback(
    async (job: ActivityJob, action: JobAction) => {
      if (action === 'cancel' && !(await sureToCancel(job))) return;
      setBusy((b) => ({ ...b, [job.key]: action }));
      setSaid(null);
      const result = upgradeFailed(job)
        ? await retryLibraryUpgrade()
        : await controlJob(job, action);
      setBusy((b) => {
        const next = { ...b };
        delete next[job.key];
        return next;
      });
      if (!result.ok) setSaid(result.error);
      await live.refresh();
    },
    [live],
  );

  const onOpen = useCallback(
    (href: string) => {
      onClose();
      void openLink(href);
    },
    [onClose],
  );

  if (!mounted) return null;

  const data = live.data;
  const active = data?.active ?? [];
  // what goes on by itself, and what waits for someone (paused, cut off by a restart)
  const running = active.filter((x) => !WAITING.has(x.state));
  const waiting = active.filter((x) => WAITING.has(x.state));
  const sources = data?.sources ?? [];
  const history = (data?.history ?? []).filter((h) => source === 'all' || h.source === source);
  // every source reads its own window (server side), so a busy one never
  // crowds the others out of these chips
  const shownSources = sources.filter((s) => (data?.history ?? []).some((h) => h.source === s.key));
  const rows = tab === 'running' ? active : history;
  const row = (job: ActivityJob) => (
    <JobRow
      key={job.key}
      job={job}
      receivedAt={live.receivedAt}
      now={now}
      isAdmin={data?.is_admin === true}
      busy={busy[job.key] ?? null}
      onControl={(x, a) => void onControl(x, a)}
      onOpen={onOpen}
    />
  );

  return (
    <div className={d.root} data-jobs-activity data-shown={shown || undefined}>
      <div className={d.scrim} onClick={onClose} aria-hidden="true" />
      <div
        ref={panel}
        className={d.drawer}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={onKeyDown}
      >
        <header className={d.head}>
          <h2 id={titleId} className={d.title}>
            <span
              className={d.liveDot}
              data-live={(data?.running ?? running.length) > 0 || undefined}
              aria-hidden="true"
            />
            {t('activity.title', { defaultValue: 'Activity' })}
          </h2>
          <button
            type="button"
            className={d.close}
            aria-label={t('activity.close', { defaultValue: 'Close' })}
            onClick={onClose}
          >
            <CloseIcon size={18} />
          </button>
        </header>

        <div className={d.bar}>
          <Segmented<Tab>
            role="tablist"
            label={t('activity.tabs.label', { defaultValue: 'Activity views' })}
            value={tab}
            onChange={onTab}
            idFor={tabId}
            controls={panelId}
            options={[
              { value: 'running', label: TAB_LABEL.running, count: data ? active.length : null },
              { value: 'recent', label: TAB_LABEL.recent },
            ]}
          />
          <span className={d.barEnd}>
            <button
              type="button"
              className={d.widthToggle}
              onClick={() => void live.refresh()}
              title={t('activity.refresh.title', { defaultValue: 'Check again' })}
            >
              <RetryIcon size={14} />
              {t('activity.refresh.label', { defaultValue: 'Refresh' })}
            </button>
          </span>
        </div>

        <div
          ref={body}
          className={d.body}
          role="tabpanel"
          id={panelId}
          aria-labelledby={tabId(tab)}
          tabIndex={-1}
        >
          {said ? (
            <div className={j.notice} role="alert">
              {said}
            </div>
          ) : null}
          {tab === 'recent' && (shownSources.length > 1 || data?.is_admin) ? (
            <div
              className={j.filters}
              role="group"
              aria-label={t('activity.filters.label', { defaultValue: 'Show jobs from' })}
            >
              {shownSources.length > 1
                ? [
                    {
                      key: 'all',
                      label: t('activity.filters.all', { defaultValue: 'Everything' }),
                    },
                    ...shownSources,
                  ].map((s) => (
                    <button
                      key={s.key}
                      type="button"
                      className={j.chip}
                      aria-pressed={source === s.key}
                      onClick={() => setSource(s.key)}
                    >
                      {s.label}
                    </button>
                  ))
                : null}
              {data?.is_admin ? (
                <button
                  type="button"
                  className={j.chip}
                  aria-pressed={system}
                  title={t('activity.filters.systemTitle', {
                    defaultValue:
                      "The server's own scheduled automations, like Clean Completed Downloads",
                  })}
                  onClick={() => setSystem((on) => !on)}
                >
                  {t('activity.filters.system', { defaultValue: 'Show system' })}
                </button>
              ) : null}
            </div>
          ) : null}
          {live.error && !data ? (
            <ErrorState message={live.error} onRetry={() => void live.refresh()} />
          ) : !data || (tab === 'recent' && !data.history) ? (
            <Loading />
          ) : rows.length && tab === 'running' ? (
            <>
              {running.length ? (
                <ul
                  className={j.list}
                  aria-label={t('activity.lists.running', { defaultValue: 'Running jobs' })}
                >
                  {running.map(row)}
                </ul>
              ) : null}
              {waiting.length ? (
                <section
                  className={j.waiting}
                  aria-label={t('activity.lists.needsYou', { defaultValue: 'Needs you' })}
                >
                  <h3 className={j.section}>
                    {t('activity.lists.needsYou', { defaultValue: 'Needs you' })}
                  </h3>
                  <ul
                    className={j.list}
                    aria-label={t('activity.lists.waiting', {
                      defaultValue: 'Jobs waiting for you',
                    })}
                  >
                    {waiting.map(row)}
                  </ul>
                </section>
              ) : null}
            </>
          ) : rows.length ? (
            <ul
              className={j.list}
              aria-label={t('activity.lists.recent', { defaultValue: 'Recent jobs' })}
            >
              {rows.map(row)}
            </ul>
          ) : tab === 'running' ? (
            <EmptyState
              icon={<RetryIcon size={22} />}
              title={t('activity.empty.runningTitle', { defaultValue: 'Nothing running' })}
            >
              {t('activity.empty.runningBody', {
                defaultValue:
                  'Long jobs (indexing a games collection, syncing catalogs, automations, library maintenance, downloads) show here while they run, from any page.',
              })}
            </EmptyState>
          ) : (
            <EmptyState
              icon={<RetryIcon size={22} />}
              title={t('activity.empty.recentTitle', { defaultValue: 'Nothing finished lately' })}
            >
              {t('activity.empty.recentBody', {
                defaultValue:
                  'Jobs that finished, failed or were cancelled in the last {{days}} days show here.',
                days: data.days,
              })}
            </EmptyState>
          )}
        </div>
      </div>
    </div>
  );
}

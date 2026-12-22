/**
 * The Automations card (dash-card data-card="automations") — the live and
 * upcoming view of the engine, beside the Sync band. Its rows are everything
 * /api/automations runs EXCEPT the playlist pipelines (those are the Sync
 * band; showing them twice would recreate the duplication the band merge
 * removed): watchlist scans, wishlist processing, backups, notifications.
 *
 * Each row: name, its trigger in words, last-run outcome (red with the error
 * text on failure), the next-fire countdown, and a hover Run button —
 * /api/automations/<id>/run is the CORRECT run path here (these are real
 * automations, not pipelines; the Sync band's Run deliberately bypasses it).
 *
 * The footer is Boulder's quick-settings strip: the two performance switches
 * (Reduce effects / Max performance) wired to init.js's own appliers — the
 * exact functions the Settings checkboxes call, so body classes, canvas
 * loops, and localStorage all behave identically. Max performance overrides
 * Reduce effects, so the latter locks while the former is on (mirroring
 * _syncMaxPerfDependentToggles).
 *
 * Same fetch discipline as the band: mount + focus + after a Run + minute
 * tick for countdowns; no steady-state poller.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { useRequestRights } from '@/platform/shell/my-permissions';
import {
  CORE_THEME_OPTIONS,
  EXTRA_THEME_OPTIONS,
  type ThemePreference,
  useThemePreference,
} from '@/platform/theme';

import type {
  AutomationApiRow,
  AutomationCardRow,
  AutomationProgressState,
} from '../-dash.automations';

import { automationCardRows, groupUpNextMarks, justRan, upNextMarks } from '../-dash.automations';
import { Glyph, automationGlyph } from '../../automations/-ui/automation-art';

function useAutomationsCard(side: 'music' | 'video') {
  const [rows, setRows] = useState<AutomationApiRow[] | null>(null);
  const [progress, setProgress] = useState<Record<string, AutomationProgressState>>({});
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [busyId, setBusyId] = useState<number | string | null>(null);
  const mountedRef = useRef(true);

  const load = useCallback(async () => {
    if (document.body.classList.contains('app-locked')) return;
    try {
      const [listRes, progressRes] = await Promise.all([
        fetch('/api/automations'),
        fetch('/api/automations/progress'),
      ]);
      if (!mountedRef.current) return;
      if (listRes.ok) {
        const data = (await listRes.json()) as AutomationApiRow[];
        if (Array.isArray(data)) setRows(data);
      }
      if (progressRes.ok) {
        const live = (await progressRes.json()) as Record<string, AutomationProgressState>;
        if (live && typeof live === 'object') setProgress(live);
      }
      setNowMs(Date.now());
    } catch {
      // keep the previous rows
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    void load();
    const onFocus = () => void load();
    window.addEventListener('focus', onFocus);
    const tick = window.setInterval(() => {
      if (mountedRef.current) setNowMs(Date.now());
    }, 60_000);
    return () => {
      mountedRef.current = false;
      window.removeEventListener('focus', onFocus);
      window.clearInterval(tick);
    };
  }, [load]);

  const view = useMemo(
    () => automationCardRows(rows ?? [], nowMs, progress, side),
    [rows, nowMs, progress, side],
  );

  // While an automation runs its phase/progress must move — a short loop
  // that exists ONLY while a running row is present (the band's idiom).
  const anyRunning = view.some((r) => r.running);
  useEffect(() => {
    if (!anyRunning) return;
    const h = window.setInterval(() => void load(), 4000);
    return () => window.clearInterval(h);
  }, [anyRunning, load]);

  const runNow = useCallback(
    async (row: AutomationCardRow) => {
      setBusyId(row.id);
      try {
        const res = await fetch(`/api/automations/${row.id}/run`, { method: 'POST' });
        const data = (await res.json().catch(() => ({}))) as { error?: string };
        if (!res.ok)
          window.showToast?.(
            data.error ||
              i18nT('dashboard.automations.couldNotRun', {
                defaultValue: 'Could not run {{name}}',
                name: row.name,
              }),
            'error',
          );
        else
          window.showToast?.(
            i18nT('dashboard.automations.runStarted', {
              defaultValue: '{{name}} started',
              name: row.name,
            }),
            'success',
          );
      } catch {
        window.showToast?.(
          i18nT('dashboard.automations.couldNotRun', {
            defaultValue: 'Could not run {{name}}',
            name: row.name,
          }),
          'error',
        );
      } finally {
        if (mountedRef.current) setBusyId(null);
        setTimeout(() => {
          if (mountedRef.current) void load();
        }, 1500);
      }
    },
    [load],
  );

  /** Pause/resume — the page's own toggle route; the engine reschedules on
   *  enable and cancels timers on disable server-side. */
  const toggle = useCallback(
    async (row: AutomationCardRow) => {
      setBusyId(row.id);
      try {
        const res = await fetch(`/api/automations/${row.id}/toggle`, { method: 'POST' });
        const data = (await res.json().catch(() => ({}))) as { error?: string };
        if (!res.ok || data.error) {
          window.showToast?.(
            data.error ||
              i18nT('dashboard.automations.couldNotToggle', {
                defaultValue: 'Could not toggle {{name}}',
                name: row.name,
              }),
            'error',
          );
        } else {
          window.showToast?.(
            row.enabled
              ? i18nT('dashboard.automations.pausedToast', {
                  defaultValue: '{{name}} paused',
                  name: row.name,
                })
              : i18nT('dashboard.automations.resumedToast', {
                  defaultValue: '{{name}} resumed',
                  name: row.name,
                }),
            'success',
          );
        }
      } catch {
        window.showToast?.(
          i18nT('dashboard.automations.couldNotToggle', {
            defaultValue: 'Could not toggle {{name}}',
            name: row.name,
          }),
          'error',
        );
      } finally {
        if (mountedRef.current) setBusyId(null);
        void load();
      }
    },
    [load],
  );

  return { loaded: rows !== null, view, busyId, runNow, toggle };
}

/** The Settings page's exact preset palette (index.html #accent-preset). */
const ACCENT_PRESETS: Array<{ hex: string; name: string }> = [
  { hex: '#1db954', name: 'Spotify Green' },
  { hex: '#1d8ab9', name: 'Ocean Blue' },
  { hex: '#a78bfa', name: 'Purple' },
  { hex: '#8b5cf6', name: 'Boulder Purple' },
  { hex: '#f59e0b', name: 'Sunset Orange' },
  { hex: '#f43f5e', name: 'Rose' },
  { hex: '#14b8a6', name: 'Teal' },
];

/** how the app looks, at the bottom of a dashboard, for whoever can't open
 *  Settings. an admin has all of it in Settings > Appearance, so here it would
 *  be a second place for the same switches. */
export function DashboardFooter({ isAdmin }: { isAdmin: boolean }) {
  if (isAdmin) return null;
  return (
    <footer className="dash-footer">
      <QuickSettings />
    </footer>
  );
}

/** Boulder's quick switches (effects, performance, particles, orbs, accent),
 *  their own quiet footer at the bottom of the dashboard now. */
export function QuickSettings() {
  const { t } = useTranslation();
  const [reduce, setReduce] = useState(
    () => localStorage.getItem('soulsync-reduce-effects') === '1',
  );
  const [maxPerf, setMaxPerf] = useState(
    () => localStorage.getItem('soulsync-max-performance') === '1',
  );
  const [accent, setAccent] = useState(() => localStorage.getItem('soulsync-accent') || '#1db954');
  const [theme, setTheme] = useThemePreference();

  /** Apply instantly via init.js's own applier, then persist to the server
   *  config (partial POST — the handler merges key-by-key). Without the
   *  server write, bootstrapServerAppearanceSettings would revert the color
   *  on the next load. Persist failures (e.g. a non-admin profile — the
   *  endpoint is admin-only) stay quiet: the color still applies for the
   *  session, which is honest feedback on its own. */
  const pickAccent = (hex: string, isCustom: boolean) => {
    setAccent(hex);
    window.applyAccentColor?.(hex);
    void fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ui_appearance: isCustom
          ? { accent_preset: 'custom', accent_color: hex }
          : { accent_preset: hex },
      }),
    }).catch(() => undefined);
  };

  const [particles, setParticles] = useState(
    () => localStorage.getItem('soulsync-particles') !== 'false',
  );
  const [orbs, setOrbs] = useState(() => localStorage.getItem('soulsync-worker-orbs') !== 'false');

  const toggleReduce = () => {
    const next = !reduce;
    setReduce(next);
    window.applyReduceEffects?.(next);
  };
  const toggleMaxPerf = () => {
    const next = !maxPerf;
    setMaxPerf(next);
    window.applyMaxPerformance?.(next);
  };
  const toggleParticles = () => {
    const next = !particles;
    setParticles(next);
    window.applyParticlesSetting?.(next);
  };
  const toggleOrbs = () => {
    const next = !orbs;
    setOrbs(next);
    window.applyWorkerOrbsSetting?.(next);
  };

  const accentNames: Record<string, string> = {
    'Spotify Green': t('dashboard.automations.accentSpotifyGreen', {
      defaultValue: 'Spotify Green',
    }),
    'Ocean Blue': t('dashboard.automations.accentOceanBlue', { defaultValue: 'Ocean Blue' }),
    Purple: t('dashboard.automations.accentPurple', { defaultValue: 'Purple' }),
    'Boulder Purple': t('dashboard.automations.accentBoulderPurple', {
      defaultValue: 'Boulder Purple',
    }),
    'Sunset Orange': t('dashboard.automations.accentSunsetOrange', {
      defaultValue: 'Sunset Orange',
    }),
    Rose: t('dashboard.automations.accentRose', { defaultValue: 'Rose' }),
    Teal: t('dashboard.automations.accentTeal', { defaultValue: 'Teal' }),
  };

  return (
    <div className="dash-quick-settings">
      <span className="dash-quick-settings-label">
        {t('dashboard.automations.quickSettings', { defaultValue: 'Quick settings' })}
      </span>
      <button
        type="button"
        className={reduce && !maxPerf ? 'dash-qs-toggle dash-qs-toggle--on' : 'dash-qs-toggle'}
        disabled={maxPerf}
        title={t('dashboard.automations.reduceEffectsHint', {
          defaultValue: 'Calms the ambient effects (glows, particles, worker orbs) on this device',
        })}
        onClick={toggleReduce}
      >
        <span className="dash-qs-knob"></span>
        {t('dashboard.automations.reduceEffects', { defaultValue: 'Reduce effects' })}
      </button>
      <button
        type="button"
        className={maxPerf ? 'dash-qs-toggle dash-qs-toggle--on' : 'dash-qs-toggle'}
        title={t('dashboard.automations.maxPerformanceHint', {
          defaultValue:
            'The low-power switch for no-GPU setups — kills every animation and canvas loop on this device',
        })}
        onClick={toggleMaxPerf}
      >
        <span className="dash-qs-knob"></span>
        {t('dashboard.automations.maxPerformance', { defaultValue: 'Max performance' })}
      </button>
      <button
        type="button"
        className={particles && !maxPerf ? 'dash-qs-toggle dash-qs-toggle--on' : 'dash-qs-toggle'}
        disabled={maxPerf}
        title={t('dashboard.automations.particlesHint', {
          defaultValue: 'The ambient page particles on this device',
        })}
        onClick={toggleParticles}
      >
        <span className="dash-qs-knob"></span>
        {t('dashboard.automations.particles', { defaultValue: 'Particles' })}
      </button>
      <button
        type="button"
        className={orbs && !maxPerf ? 'dash-qs-toggle dash-qs-toggle--on' : 'dash-qs-toggle'}
        disabled={maxPerf}
        title={t('dashboard.automations.workerOrbsHint', {
          defaultValue: "The header's enrichment worker orbs on this device",
        })}
        onClick={toggleOrbs}
      >
        <span className="dash-qs-knob"></span>
        {t('dashboard.automations.workerOrbs', { defaultValue: 'Worker orbs' })}
      </button>
      <span className="dash-qs-accent">
        {ACCENT_PRESETS.map((preset) => (
          <button
            key={preset.hex}
            type="button"
            className={
              accent.toLowerCase() === preset.hex
                ? 'dash-qs-swatch dash-qs-swatch--active'
                : 'dash-qs-swatch'
            }
            style={{ background: preset.hex }}
            title={accentNames[preset.name] ?? preset.name}
            onClick={() => pickAccent(preset.hex, false)}
          />
        ))}
        {/* Native color input styled as the eighth swatch — live-applies
            while dragging (input), persists on commit (change). */}
        <input
          type="color"
          className={
            ACCENT_PRESETS.some((p) => p.hex === accent.toLowerCase())
              ? 'dash-qs-swatch dash-qs-swatch--custom'
              : 'dash-qs-swatch dash-qs-swatch--custom dash-qs-swatch--active'
          }
          value={accent}
          title={t('dashboard.automations.customColor', { defaultValue: 'Custom color' })}
          onInput={(event) => {
            const hex = (event.target as HTMLInputElement).value;
            setAccent(hex);
            window.applyAccentColor?.(hex);
          }}
          onChange={(event) => pickAccent((event.target as HTMLInputElement).value, true)}
        />
      </span>
      <span
        className="dash-qs-theme"
        role="radiogroup"
        aria-label={t('dashboard.automations.theme', { defaultValue: 'Theme' })}
      >
        {CORE_THEME_OPTIONS.map((option) => (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={theme === option.value}
            className={
              theme === option.value
                ? 'dash-qs-theme-btn dash-qs-theme-btn--active'
                : 'dash-qs-theme-btn'
            }
            title={option.hint}
            onClick={() => void setTheme(option.value)}
          >
            {option.label}
          </button>
        ))}
        <select
          aria-label={t('dashboard.automations.specialThemes', { defaultValue: 'Special themes' })}
          title={t('dashboard.automations.specialThemes', { defaultValue: 'Special themes' })}
          className={
            EXTRA_THEME_OPTIONS.some((o) => o.value === theme)
              ? 'dash-qs-theme-more dash-qs-theme-more--active'
              : 'dash-qs-theme-more'
          }
          value={EXTRA_THEME_OPTIONS.some((o) => o.value === theme) ? theme : ''}
          onChange={(event) => {
            const next = event.target.value as ThemePreference | '';
            if (next) void setTheme(next);
          }}
        >
          <option value="" disabled>
            {t('dashboard.automations.moreThemes', { defaultValue: 'More...' })}
          </option>
          <optgroup label={t('dashboard.automations.themeClassics', { defaultValue: 'Classics' })}>
            {EXTRA_THEME_OPTIONS.filter((o) => o.group === 'classics').map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </optgroup>
          <optgroup label={t('dashboard.automations.themeDaylight', { defaultValue: 'Daylight' })}>
            {EXTRA_THEME_OPTIONS.filter((o) => o.group === 'daylight').map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </optgroup>
          <optgroup
            label={t('dashboard.automations.themeRetroWild', { defaultValue: 'Retro & Wild' })}
          >
            {EXTRA_THEME_OPTIONS.filter((o) => o.group === 'vibes').map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </optgroup>
        </select>
      </span>
    </div>
  );
}

/** The engine's next moves. `compact` is the dashboard rail's "Up next": the
 *  next three with a "See all" for the rest, no quick-settings footer (that
 *  lives at the page bottom). */
/** the automations page for a side: the video shell hands its own off to
 *  /automations?media=video and keeps the sidebar on the video side */
function openAutomations(side: 'music' | 'video') {
  if (side === 'video')
    document.dispatchEvent(
      new CustomEvent('soulsync:video-navigate', { detail: { page: 'video-automations' } }),
    );
  else void window.navigateToPage?.('automations');
}

function openHistory(row: AutomationCardRow) {
  window.showAutomationHistory?.(Number(row.id), row.name, row.actionType);
}

/** "14:30" for a run's next fire, in the viewer's own clock. */
function clockTime(ms: number): string {
  return new Date(ms).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

/**
 * What a point on the Up next line stands for, shown on hover or focus: each
 * run with when it fires, how often, what its last run did and how many times
 * it has run. A point that stands for several runs lists them all. Each run
 * opens its history.
 */
function MarkCard({ stops }: { stops: readonly AutomationCardRow[] }) {
  const { t } = useTranslation();
  if (stops.length === 0) return null;
  return (
    <span
      className="dash-autom-pop"
      role="group"
      aria-label={t('dashboard.automations.runDetails', { defaultValue: 'Run details' })}
    >
      {stops.length > 1 ? (
        <span className="dash-autom-pop-title">
          {t('dashboard.automations.runsCloseTogether', {
            defaultValue: '{{count}} runs close together',
            count: stops.length,
          })}
        </span>
      ) : null}
      {stops.map((row) => (
        <button
          key={row.id}
          type="button"
          className="dash-autom-pop-run"
          title={t('dashboard.automations.runHistory', { defaultValue: 'Run history' })}
          onClick={() => openHistory(row)}
        >
          <span className="dash-autom-pop-head">
            <span className="dash-autom-glyph" aria-hidden="true">
              <Glyph
                name={automationGlyph({
                  action_type: row.actionType,
                  trigger_type: 'schedule',
                  owned_by: null,
                })}
              />
            </span>
            <span className="dash-autom-pop-name">{row.name}</span>
            <span
              className={
                row.running
                  ? 'dash-autom-pop-when dash-autom-pop-when--live'
                  : 'dash-autom-pop-when'
              }
            >
              {row.running
                ? row.running.progress > 0
                  ? `${row.running.progress}%`
                  : t('dashboard.automations.running', { defaultValue: 'running' })
                : row.nextRun}
            </span>
          </span>
          <span className="dash-autom-pop-facts">
            {row.running ? (
              <span className="dash-autom-pop-fact">
                <i>{t('dashboard.automations.now', { defaultValue: 'Now' })}</i>
                <b>{row.running.phase}</b>
              </span>
            ) : row.nextRunAt !== null ? (
              <span className="dash-autom-pop-fact">
                <i>
                  {row.nextRunAt < Date.now()
                    ? t('dashboard.automations.wasDue', { defaultValue: 'Was due' })
                    : t('dashboard.automations.runsAt', { defaultValue: 'Runs at' })}
                </i>
                <b>{clockTime(row.nextRunAt)}</b>
              </span>
            ) : null}
            <span className="dash-autom-pop-fact">
              <i>{t('dashboard.automations.schedule', { defaultValue: 'Schedule' })}</i>
              <b>{row.trigger}</b>
            </span>
            <span className="dash-autom-pop-fact">
              <i>{t('dashboard.automations.lastRun', { defaultValue: 'Last run' })}</i>
              <b>
                {row.lastRun
                  ? row.lastRun.ago
                  : t('dashboard.automations.notYet', { defaultValue: 'Not yet' })}
              </b>
            </span>
            <span className="dash-autom-pop-fact">
              <i>{t('dashboard.automations.runsSoFar', { defaultValue: 'Runs so far' })}</i>
              <b>{row.runCount.toLocaleString()}</b>
            </span>
          </span>
          {row.lastRun ? (
            <span
              className={
                row.lastRun.ok
                  ? 'dash-autom-pop-said'
                  : 'dash-autom-pop-said dash-autom-pop-said--bad'
              }
            >
              {row.lastRun.said}
            </span>
          ) : null}
        </button>
      ))}
    </span>
  );
}

export function AutomationsCard({
  compact = false,
  side = 'music',
  timeline = false,
}: {
  compact?: boolean;
  side?: 'music' | 'video';
  /** the music dashboard's Up next: a line of the next hour over the list,
   *  and five rows where the narrow rail had room for three */
  timeline?: boolean;
} = {}) {
  const { t } = useTranslation();
  const { loaded, view: allRows, busyId, runNow, toggle } = useAutomationsCard(side);
  // running or pausing the install's own automations is an admin's (S4): a
  // member's system rows have no controls, the server refuses them anyway
  const { isAdmin } = useRequestRights();
  const [showAll, setShowAll] = useState(false);
  const shownCompact = timeline ? 5 : 3;
  const view = compact && !showAll ? allRows.slice(0, shownCompact) : allRows;
  const marks = timeline ? groupUpNextMarks(upNextMarks(allRows, Date.now())) : [];
  // the first mark is named on the line: the one thing the line is asked
  const lead = marks.find((mark) => !mark.running) ?? null;
  const leadRow = lead ? allRows.find((row) => row.id === lead.id) : undefined;
  const ran = timeline && !showAll ? justRan(allRows) : [];
  const dueSoon = marks.reduce((n, mark) => n + mark.count, 0);
  const rowsById = new Map(allRows.map((row) => [row.id, row]));

  return (
    <article className={compact ? 'dash-card dash-side-card' : 'dash-card'} data-card="automations">
      <header className={compact ? 'dash-side-head' : 'dash-card__head'}>
        <h3 className={compact ? 'dash-side-title' : 'dash-card__title'}>
          {compact
            ? t('dashboard.automations.upNext', { defaultValue: 'Up next' })
            : t('dashboard.automations.title', { defaultValue: 'Automations' })}
        </h3>
        {timeline && loaded && dueSoon > 0 ? (
          <span className="dash-autom-count">
            {t('dashboard.automations.dueSoon', {
              count: dueSoon,
              defaultValue_one: '{{count}} run in the next hour',
              defaultValue_other: '{{count}} runs in the next hour',
            })}
          </span>
        ) : null}
        {compact ? null : (
          <p className="dash-card__sub">
            {t('dashboard.automations.sub', { defaultValue: 'What the engine runs next.' })}
          </p>
        )}
        <button
          type="button"
          className={compact ? 'dash-side-link' : 'autosync-manage-btn'}
          onClick={() => openAutomations(side)}
        >
          {compact
            ? t('dashboard.automations.title', { defaultValue: 'Automations' })
            : t('dashboard.automations.all', { defaultValue: 'All →' })}
        </button>
      </header>
      <div className="dash-card__body">
        {timeline && loaded && allRows.length > 0 ? (
          <div
            className="dash-autom-lane"
            aria-label={t('dashboard.automations.laneLabel', {
              defaultValue: 'Automations due in the next hour',
            })}
          >
            {lead && leadRow?.nextRun ? (
              <span
                className={
                  lead.at > 55 ? 'dash-autom-flag dash-autom-flag--left' : 'dash-autom-flag'
                }
                style={{ left: `${lead.at}%` }}
              >
                <b>{lead.name}</b> {leadRow.nextRun}
              </span>
            ) : null}
            {marks.map((mark) => {
              const stops = mark.ids
                .map((id) => rowsById.get(id))
                .filter((row): row is AutomationCardRow => row !== undefined);
              const only = stops.length === 1 ? stops[0] : null;
              return (
                <span
                  key={mark.id}
                  className="dash-autom-stop"
                  style={{ left: `${mark.at}%`, ['--at' as string]: mark.at }}
                >
                  <button
                    type="button"
                    className={[
                      'dash-autom-mark',
                      mark.running ? 'dash-autom-mark--live' : '',
                      mark.count > 1 ? 'dash-autom-mark--many' : '',
                      mark === lead ? 'dash-autom-mark--lead' : '',
                    ]
                      .filter(Boolean)
                      .join(' ')}
                    aria-label={
                      only
                        ? t('dashboard.automations.markDetails', {
                            defaultValue: '{{name}}, details',
                            name: only.name,
                          })
                        : t('dashboard.automations.markManyDetails', {
                            defaultValue: '{{count}} runs close together, details',
                            count: mark.count,
                          })
                    }
                    onClick={() => (only ? openHistory(only) : undefined)}
                  >
                    {mark.count > 1 ? mark.count : null}
                  </button>
                  <MarkCard stops={stops} />
                </span>
              );
            })}
            <span className="dash-autom-tick dash-autom-tick--start">
              {t('dashboard.automations.tickNow', { defaultValue: 'now' })}
            </span>
            <span className="dash-autom-tick dash-autom-tick--mid">
              {t('dashboard.automations.tick30m', { defaultValue: '30m' })}
            </span>
            <span className="dash-autom-tick dash-autom-tick--end">
              {t('dashboard.automations.tick1h', { defaultValue: '1h' })}
            </span>
          </div>
        ) : null}
        <div className={ran.length ? 'dash-autom-cols' : undefined}>
          <div className="dash-autom-col">
            {ran.length ? (
              <p className="dash-autom-col-title">
                {t('dashboard.automations.comingUp', { defaultValue: 'Coming up' })}
              </p>
            ) : null}
            <div className="dash-autom-rows">
              {!loaded ? null : view.length === 0 ? (
                <div className="autosync-empty">
                  <strong>
                    {t('dashboard.automations.emptyTitle', { defaultValue: 'No automations yet' })}
                  </strong>
                  <span>
                    {side === 'video'
                      ? t('dashboard.automations.emptyVideo', {
                          defaultValue:
                            'Automations keep the video side moving on their own: airing episodes onto the wishlist, scans, upgrades.',
                        })
                      : t('dashboard.automations.emptyMusic', {
                          defaultValue:
                            'Automations run the machinery on triggers you set — scans, wishlist processing, backups, notifications.',
                        })}
                  </span>
                  <button
                    type="button"
                    className="autosync-empty-cta"
                    onClick={() => openAutomations(side)}
                  >
                    {t('dashboard.automations.emptyCta', { defaultValue: 'Create one' })}
                  </button>
                </div>
              ) : (
                view.map((row) => (
                  <div
                    key={row.id}
                    className={[
                      'dash-autom-row',
                      row.enabled ? '' : 'dash-autom-row--off',
                      row.running ? 'dash-autom-row--live' : '',
                    ]
                      .filter(Boolean)
                      .join(' ')}
                    role="button"
                    title={t('dashboard.automations.runHistory', { defaultValue: 'Run history' })}
                    onClick={() =>
                      window.showAutomationHistory?.(Number(row.id), row.name, row.actionType)
                    }
                  >
                    {timeline ? (
                      <span className="dash-autom-glyph" aria-hidden="true">
                        <Glyph
                          name={automationGlyph({
                            action_type: row.actionType,
                            trigger_type: 'schedule',
                            owned_by: null,
                          })}
                        />
                      </span>
                    ) : null}
                    <span
                      className={
                        row.running
                          ? 'dash-autom-dot dash-autom-dot--live'
                          : !row.lastRun
                            ? 'dash-autom-dot'
                            : row.lastRun.ok
                              ? 'dash-autom-dot dash-autom-dot--ok'
                              : 'dash-autom-dot dash-autom-dot--err'
                      }
                      title={
                        row.running
                          ? row.running.phase
                          : !row.lastRun
                            ? t('dashboard.automations.noRunsYet', { defaultValue: 'No runs yet' })
                            : row.lastRun.ok
                              ? t('dashboard.automations.lastRunSummary', {
                                  defaultValue: 'Last run {{ago}} · {{count}} runs',
                                  ago: row.lastRun.ago,
                                  count: row.runCount,
                                })
                              : t('dashboard.automations.lastRunFailed', {
                                  defaultValue: 'Last run failed: {{error}}',
                                  error: row.lastRun.error ?? '',
                                })
                      }
                    ></span>
                    <span className="dash-autom-main">
                      <span className="dash-autom-name" title={row.name}>
                        {row.name}
                      </span>
                      {row.running ? (
                        <span
                          className="dash-autom-meta dash-autom-phase"
                          title={row.running.phase}
                        >
                          {row.running.phase}
                        </span>
                      ) : (
                        <span className="dash-autom-meta">
                          <span>{row.trigger}</span>
                          {row.lastRun ? (
                            <span
                              className={
                                row.lastRun.ok
                                  ? 'dash-autom-last'
                                  : 'dash-autom-last dash-autom-last--bad'
                              }
                            >
                              {row.lastRun.ok
                                ? compact
                                  ? `${t('dashboard.automations.ranPrefix', { defaultValue: 'ran' })} ${row.lastRun.ago}`
                                  : row.lastRun.ago
                                : `⚠ ${row.lastRun.ago}`}
                            </span>
                          ) : null}
                        </span>
                      )}
                    </span>
                    <span className="dash-autom-when">
                      {row.running ? (
                        <span className="dash-autom-live-pill">
                          {row.running.progress > 0
                            ? `${row.running.progress}%`
                            : t('dashboard.automations.running', { defaultValue: 'running' })}
                        </span>
                      ) : row.enabled ? (
                        row.nextRun ? (
                          <span className="dash-autom-next">{row.nextRun}</span>
                        ) : null
                      ) : (
                        <span className="dash-autom-paused">
                          {t('dashboard.automations.paused', { defaultValue: 'paused' })}
                        </span>
                      )}
                    </span>
                    <span className="dash-autom-actions" onClick={(e) => e.stopPropagation()}>
                      {!row.running && (isAdmin || !row.system) ? (
                        <>
                          <button
                            type="button"
                            className="dash-autom-run"
                            disabled={busyId !== null}
                            title={
                              row.enabled
                                ? t('dashboard.automations.pauseAutomation', {
                                    defaultValue: 'Pause this automation',
                                  })
                                : t('dashboard.automations.resumeAutomation', {
                                    defaultValue: 'Resume this automation',
                                  })
                            }
                            onClick={() => void toggle(row)}
                          >
                            {busyId === row.id ? '…' : row.enabled ? '⏸' : '▶'}
                          </button>
                          {row.enabled ? (
                            <button
                              type="button"
                              className="dash-autom-run"
                              disabled={busyId !== null}
                              title={t('dashboard.automations.runNowTitle', {
                                defaultValue: 'Run this automation now',
                              })}
                              onClick={() => void runNow(row)}
                            >
                              {busyId === row.id
                                ? '…'
                                : t('dashboard.automations.run', { defaultValue: 'Run' })}
                            </button>
                          ) : null}
                        </>
                      ) : null}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
          {ran.length ? (
            <div
              className="dash-autom-ran"
              aria-label={t('dashboard.automations.justRan', { defaultValue: 'Just ran' })}
            >
              <p className="dash-autom-col-title">
                {t('dashboard.automations.justRan', { defaultValue: 'Just ran' })}
              </p>
              {ran.map((row) => (
                <div
                  key={row.id}
                  className="dash-autom-ran-row"
                  role="button"
                  title={t('dashboard.automations.runHistory', { defaultValue: 'Run history' })}
                  onClick={() =>
                    window.showAutomationHistory?.(Number(row.id), row.name, row.actionType)
                  }
                >
                  <span
                    className={
                      row.lastRun?.ok
                        ? 'dash-autom-ran-when'
                        : 'dash-autom-ran-when dash-autom-ran-when--bad'
                    }
                  >
                    {row.lastRun?.ago}
                  </span>
                  <span className="dash-autom-glyph" aria-hidden="true">
                    <Glyph
                      name={automationGlyph({
                        action_type: row.actionType,
                        trigger_type: 'schedule',
                        owned_by: null,
                      })}
                    />
                  </span>
                  <span className="dash-autom-main">
                    <span className="dash-autom-name" title={row.name}>
                      {row.name}
                    </span>
                    <span
                      className={
                        row.lastRun?.ok ? 'dash-autom-meta' : 'dash-autom-meta dash-autom-last--bad'
                      }
                      title={row.lastRun?.said}
                    >
                      {row.lastRun?.said}
                    </span>
                  </span>
                </div>
              ))}
            </div>
          ) : null}
        </div>
        {compact && allRows.length > shownCompact ? (
          <button type="button" className="dash-side-more" onClick={() => setShowAll((v) => !v)}>
            {showAll
              ? t('dashboard.automations.showLess', { defaultValue: 'Show less' })
              : t('dashboard.automations.seeAll', {
                  defaultValue: 'See all {{count}} automations',
                  count: allRows.length,
                })}
          </button>
        ) : null}
        {compact ? null : <QuickSettings />}
      </div>
    </article>
  );
}

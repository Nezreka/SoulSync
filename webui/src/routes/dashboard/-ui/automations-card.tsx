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
        if (!res.ok) window.showToast?.(data.error || `Could not run ${row.name}`, 'error');
        else window.showToast?.(`${row.name} started`, 'success');
      } catch {
        window.showToast?.(`Could not run ${row.name}`, 'error');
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
          window.showToast?.(data.error || `Could not toggle ${row.name}`, 'error');
        } else {
          window.showToast?.(row.enabled ? `${row.name} paused` : `${row.name} resumed`, 'success');
        }
      } catch {
        window.showToast?.(`Could not toggle ${row.name}`, 'error');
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

  return (
    <div className="dash-quick-settings">
      <span className="dash-quick-settings-label">Quick settings</span>
      <button
        type="button"
        className={reduce && !maxPerf ? 'dash-qs-toggle dash-qs-toggle--on' : 'dash-qs-toggle'}
        disabled={maxPerf}
        title="Calms the ambient effects (glows, particles, worker orbs) on this device"
        onClick={toggleReduce}
      >
        <span className="dash-qs-knob"></span>
        Reduce effects
      </button>
      <button
        type="button"
        className={maxPerf ? 'dash-qs-toggle dash-qs-toggle--on' : 'dash-qs-toggle'}
        title="The low-power switch for no-GPU setups — kills every animation and canvas loop on this device"
        onClick={toggleMaxPerf}
      >
        <span className="dash-qs-knob"></span>
        Max performance
      </button>
      <button
        type="button"
        className={particles && !maxPerf ? 'dash-qs-toggle dash-qs-toggle--on' : 'dash-qs-toggle'}
        disabled={maxPerf}
        title="The ambient page particles on this device"
        onClick={toggleParticles}
      >
        <span className="dash-qs-knob"></span>
        Particles
      </button>
      <button
        type="button"
        className={orbs && !maxPerf ? 'dash-qs-toggle dash-qs-toggle--on' : 'dash-qs-toggle'}
        disabled={maxPerf}
        title="The header's enrichment worker orbs on this device"
        onClick={toggleOrbs}
      >
        <span className="dash-qs-knob"></span>
        Worker orbs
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
            title={preset.name}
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
          title="Custom color"
          onInput={(event) => {
            const hex = (event.target as HTMLInputElement).value;
            setAccent(hex);
            window.applyAccentColor?.(hex);
          }}
          onChange={(event) => pickAccent((event.target as HTMLInputElement).value, true)}
        />
      </span>
      <span className="dash-qs-theme" role="radiogroup" aria-label="Theme">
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
          aria-label="Special themes"
          title="Special themes"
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
            More...
          </option>
          <optgroup label="Classics">
            {EXTRA_THEME_OPTIONS.filter((o) => o.group === 'classics').map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </optgroup>
          <optgroup label="Daylight">
            {EXTRA_THEME_OPTIONS.filter((o) => o.group === 'daylight').map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </optgroup>
          <optgroup label="Retro & Wild">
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
  if (stops.length === 0) return null;
  return (
    <span className="dash-autom-pop" role="group" aria-label="Run details">
      {stops.length > 1 ? (
        <span className="dash-autom-pop-title">{stops.length} runs close together</span>
      ) : null}
      {stops.map((row) => (
        <button
          key={row.id}
          type="button"
          className="dash-autom-pop-run"
          title="Run history"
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
                  : 'running'
                : row.nextRun}
            </span>
          </span>
          <span className="dash-autom-pop-facts">
            {row.running ? (
              <span className="dash-autom-pop-fact">
                <i>Now</i>
                <b>{row.running.phase}</b>
              </span>
            ) : row.nextRunAt !== null ? (
              <span className="dash-autom-pop-fact">
                <i>{row.nextRunAt < Date.now() ? 'Was due' : 'Runs at'}</i>
                <b>{clockTime(row.nextRunAt)}</b>
              </span>
            ) : null}
            <span className="dash-autom-pop-fact">
              <i>Schedule</i>
              <b>{row.trigger}</b>
            </span>
            <span className="dash-autom-pop-fact">
              <i>Last run</i>
              <b>{row.lastRun ? row.lastRun.ago : 'Not yet'}</b>
            </span>
            <span className="dash-autom-pop-fact">
              <i>Runs so far</i>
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
          {compact ? 'Up next' : 'Automations'}
        </h3>
        {timeline && loaded && dueSoon > 0 ? (
          <span className="dash-autom-count">
            {dueSoon} {dueSoon === 1 ? 'run' : 'runs'} in the next hour
          </span>
        ) : null}
        {compact ? null : <p className="dash-card__sub">What the engine runs next.</p>}
        <button
          type="button"
          className={compact ? 'dash-side-link' : 'autosync-manage-btn'}
          onClick={() => openAutomations(side)}
        >
          {compact ? 'Automations' : 'All →'}
        </button>
      </header>
      <div className="dash-card__body">
        {timeline && loaded && allRows.length > 0 ? (
          <div className="dash-autom-lane" aria-label="Automations due in the next hour">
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
                      only ? `${only.name}, details` : `${mark.count} runs close together, details`
                    }
                    onClick={() => (only ? openHistory(only) : undefined)}
                  >
                    {mark.count > 1 ? mark.count : null}
                  </button>
                  <MarkCard stops={stops} />
                </span>
              );
            })}
            <span className="dash-autom-tick dash-autom-tick--start">now</span>
            <span className="dash-autom-tick dash-autom-tick--mid">30m</span>
            <span className="dash-autom-tick dash-autom-tick--end">1h</span>
          </div>
        ) : null}
        <div className={ran.length ? 'dash-autom-cols' : undefined}>
          <div className="dash-autom-col">
            {ran.length ? <p className="dash-autom-col-title">Coming up</p> : null}
            <div className="dash-autom-rows">
              {!loaded ? null : view.length === 0 ? (
                <div className="autosync-empty">
                  <strong>No automations yet</strong>
                  <span>
                    {side === 'video'
                      ? 'Automations keep the video side moving on their own: airing episodes onto the wishlist, scans, upgrades.'
                      : 'Automations run the machinery on triggers you set — scans, wishlist processing, backups, notifications.'}
                  </span>
                  <button
                    type="button"
                    className="autosync-empty-cta"
                    onClick={() => openAutomations(side)}
                  >
                    Create one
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
                    title="Run history"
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
                            ? 'No runs yet'
                            : row.lastRun.ok
                              ? `Last run ${row.lastRun.ago} · ${row.runCount} runs`
                              : `Last run failed: ${row.lastRun.error}`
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
                              {row.lastRun.ok ? row.lastRun.ago : `⚠ ${row.lastRun.ago}`}
                            </span>
                          ) : null}
                        </span>
                      )}
                    </span>
                    <span className="dash-autom-when">
                      {row.running ? (
                        <span className="dash-autom-live-pill">
                          {row.running.progress > 0 ? `${row.running.progress}%` : 'running'}
                        </span>
                      ) : row.enabled ? (
                        row.nextRun ? (
                          <span className="dash-autom-next">{row.nextRun}</span>
                        ) : null
                      ) : (
                        <span className="dash-autom-paused">paused</span>
                      )}
                    </span>
                    <span className="dash-autom-actions" onClick={(e) => e.stopPropagation()}>
                      {!row.running && (isAdmin || !row.system) ? (
                        <>
                          <button
                            type="button"
                            className="dash-autom-run"
                            disabled={busyId !== null}
                            title={row.enabled ? 'Pause this automation' : 'Resume this automation'}
                            onClick={() => void toggle(row)}
                          >
                            {busyId === row.id ? '…' : row.enabled ? '⏸' : '▶'}
                          </button>
                          {row.enabled ? (
                            <button
                              type="button"
                              className="dash-autom-run"
                              disabled={busyId !== null}
                              title="Run this automation now"
                              onClick={() => void runNow(row)}
                            >
                              {busyId === row.id ? '…' : 'Run'}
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
            <div className="dash-autom-ran" aria-label="Just ran">
              <p className="dash-autom-col-title">Just ran</p>
              {ran.map((row) => (
                <div
                  key={row.id}
                  className="dash-autom-ran-row"
                  role="button"
                  title="Run history"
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
            {showAll ? 'Show less' : `See all ${allRows.length} automations`}
          </button>
        ) : null}
        {compact ? null : <QuickSettings />}
      </div>
    </article>
  );
}

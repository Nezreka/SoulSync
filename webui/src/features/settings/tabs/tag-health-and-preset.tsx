/**
 * Phase 8 (Tag Health + Make it perfect) and Phase 13 (Managed library onboarding preset)
 * cards for Settings > Library > Tags and artwork (Music).
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { Btn, Card, SectionLabel } from '../ui';
import css from './tag-health-and-preset.module.css';

export interface TagHealthPayload {
  success: boolean;
  score: number;
  grade: string;
  badge: string;
  total_albums: number;
  total_tracks: number;
  open_issue_count: number;
  summary: string;
  active_run?: MakePerfectRunStatus | null;
  categories: Array<{
    key: string;
    job_id: string;
    label: string;
    count: number;
    fix_action: string;
  }>;
}

export interface MakePerfectPreviewPayload {
  success: boolean;
  dry_run: boolean;
  total_tracks: number;
  returned_tracks: number;
  has_more: boolean;
  next_after_track_id: number | null;
  previews: Array<{
    file_path: string;
    available: boolean;
    changes: Array<{ changed: boolean }>;
  }>;
  error?: string;
}

export interface MakePerfectRunStatus {
  run_id: string;
  scope: string;
  entity_id: number | null;
  status: 'queued' | 'running' | 'paused' | 'stopped' | 'completed' | 'failed';
  total_tracks: number;
  processed_tracks: number;
  updated_files: number;
  skipped_locked: number;
  batch_id: string | null;
  error: string | null;
}

export interface ManagedPresetSetting {
  key: string;
  label: string;
  category: string;
  description: string;
  target_value: unknown;
  current_value: unknown;
  already_set: boolean;
}

export interface ManagedPresetPayload {
  success: boolean;
  preset_id: string;
  title: string;
  description: string;
  total: number;
  already_set_count: number;
  fully_applied: boolean;
  settings: ManagedPresetSetting[];
}

export function TagHealthCard({
  enabled = true,
  pollIntervalMs = 1500,
}: {
  enabled?: boolean;
  pollIntervalMs?: number;
}) {
  const [health, setHealth] = useState<TagHealthPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [preview, setPreview] = useState<MakePerfectPreviewPayload | null>(null);
  const [busy, setBusy] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [activeRun, setActiveRun] = useState<MakePerfectRunStatus | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const aliveRef = useRef(true);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  const loadHealth = useCallback(async () => {
    try {
      const resp = await fetch('/api/library/v2/tag-health');
      if (!resp.ok) return;
      const data = (await resp.json()) as TagHealthPayload;
      if (aliveRef.current && data?.success) {
        setHealth(data);
        if (data.active_run) {
          setActiveRun((prev) => prev ?? data.active_run ?? null);
        }
      }
    } catch {
      // Non-fatal: card stays hidden if endpoint unavailable in older builds.
    } finally {
      if (aliveRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!enabled) return;
    void loadHealth();
  }, [enabled, loadHealth]);

  // Poll active background Make it perfect run until terminal status.
  useEffect(() => {
    if (!activeRun) return;
    if (
      activeRun.status === 'completed' ||
      activeRun.status === 'failed' ||
      activeRun.status === 'stopped'
    )
      return;

    let cancelled = false;
    const timer = window.setInterval(
      () => {
        void (async () => {
          try {
            const resp = await fetch(
              `/api/library/v2/make-it-perfect/runs/${encodeURIComponent(activeRun.run_id)}`,
            );
            if (!resp.ok || cancelled || !aliveRef.current) return;
            const data = (await resp.json()) as {
              success?: boolean;
              run?: MakePerfectRunStatus;
            };
            if (!data?.success || !data.run || cancelled || !aliveRef.current) return;
            setActiveRun(data.run);
            if (data.run.status === 'completed') {
              setStatusMsg(
                `Make it perfect finished: ${data.run.processed_tracks} of ${data.run.total_tracks} tracks checked, ${data.run.updated_files} files updated. Undo anytime from Retag.`,
              );
              void loadHealth();
            } else if (data.run.status === 'stopped') {
              setStatusMsg(
                `Make it perfect stopped after ${data.run.processed_tracks} of ${data.run.total_tracks} tracks (${data.run.updated_files} files updated).`,
              );
              void loadHealth();
            } else if (data.run.status === 'failed') {
              setErrorMsg(data.run.error || 'Make it perfect failed.');
            }
          } catch {
            // Transient poll failure; retry next tick.
          }
        })();
      },
      Math.max(10, pollIntervalMs),
    );

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeRun, pollIntervalMs, loadHealth]);

  async function runPreview(afterTrackId = 0) {
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const resp = await fetch('/api/library/v2/make-it-perfect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          scope: 'library',
          dry_run: true,
          limit: 50,
          after_track_id: afterTrackId,
        }),
      });
      const data = (await resp.json()) as MakePerfectPreviewPayload;
      if (!resp.ok || !data.success) {
        setErrorMsg(data.error || 'Could not preview Make it perfect.');
        return;
      }
      setPreview(data);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Preview request failed.');
    } finally {
      setBusy(false);
    }
  }

  async function startMakeItPerfect() {
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const resp = await fetch('/api/library/v2/make-it-perfect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope: 'library', dry_run: false }),
      });
      const data = (await resp.json()) as {
        success?: boolean;
        run_id?: string;
        status?: string;
        error?: string;
      };
      if (!resp.ok || !data.success) {
        setErrorMsg(data.error || 'Could not start Make it perfect.');
        return;
      }
      const rid = data.run_id ?? '';
      if (rid) {
        setActiveRun({
          run_id: rid,
          scope: 'library',
          entity_id: null,
          status: 'queued',
          total_tracks: preview?.total_tracks ?? health?.total_tracks ?? 0,
          processed_tracks: 0,
          updated_files: 0,
          skipped_locked: 0,
          batch_id: null,
          error: null,
        });
      }
      setStatusMsg(
        `Make it perfect started in the background (run ${rid}). It pauses automatically during playback and can be undone in one click from Retag.`,
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Could not start Make it perfect.');
    } finally {
      setBusy(false);
    }
  }

  async function stopMakeItPerfect() {
    if (!activeRun) return;
    setStopping(true);
    setErrorMsg(null);
    try {
      const resp = await fetch(
        `/api/library/v2/make-it-perfect/runs/${encodeURIComponent(activeRun.run_id)}/stop`,
        { method: 'POST' },
      );
      const data = (await resp.json()) as {
        success?: boolean;
        run?: MakePerfectRunStatus;
        error?: string;
      };
      if (!resp.ok || !data.success) {
        if (aliveRef.current) {
          setErrorMsg(data.error || 'Could not stop Make it perfect.');
        }
        return;
      }
      const stoppedRun: MakePerfectRunStatus = data.run ?? {
        ...activeRun,
        status: 'stopped',
      };
      if (aliveRef.current) {
        setActiveRun(stoppedRun);
        setStatusMsg(
          `Make it perfect stopped after ${stoppedRun.processed_tracks} of ${stoppedRun.total_tracks} tracks (${stoppedRun.updated_files} files updated).`,
        );
        void loadHealth();
      }
    } catch (err) {
      if (aliveRef.current) {
        setErrorMsg(err instanceof Error ? err.message : 'Could not stop Make it perfect.');
      }
    } finally {
      if (aliveRef.current) setStopping(false);
    }
  }

  if (!enabled || loading || !health) return null;

  const changedInPage = (preview?.previews ?? []).filter((p) =>
    p.changes?.some((c) => c.changed),
  ).length;
  const runInProgress =
    activeRun !== null &&
    (activeRun.status === 'queued' ||
      activeRun.status === 'running' ||
      activeRun.status === 'paused');

  return (
    <Card>
      <SectionLabel
        title="Tag health"
        hint="Starts at 100; each issue category deducts up to 40 points by share affected × weight"
      />
      <div className={css.headerRow}>
        <div className={css.scoreGroup}>
          <span className={css.scoreValue}>{health.score}</span>
          <span className={css.gradeBadge}>
            Grade {health.grade} ({health.badge.replace('_', ' ')})
          </span>
        </div>
        <span>
          {health.total_albums} albums, {health.total_tracks} tracks
        </span>
      </div>
      <p className={css.summaryText}>{health.summary}</p>
      {health.categories && health.categories.length > 0 ? (
        <div className={css.categoryList}>
          {health.categories.slice(0, 6).map((cat) => (
            <span key={cat.job_id} className={css.categoryChip}>
              <span className={css.categoryCount}>{cat.count.toLocaleString()}</span>
              <span>{cat.label}</span>
            </span>
          ))}
        </div>
      ) : null}
      <div className={css.actionsRow}>
        <Btn disabled={busy || runInProgress} onClick={() => void runPreview(0)}>
          {busy ? 'Working...' : 'Preview Make it perfect'}
        </Btn>
        {preview ? (
          <Btn
            kind="primary"
            disabled={busy || runInProgress}
            onClick={() => void startMakeItPerfect()}
          >
            {runInProgress ? 'Running...' : 'Run Make it perfect'}
          </Btn>
        ) : null}
        {preview?.has_more && preview.next_after_track_id != null ? (
          <Btn
            disabled={busy || runInProgress}
            onClick={() => void runPreview(preview.next_after_track_id ?? 0)}
          >
            Next 50 tracks
          </Btn>
        ) : null}
        <Btn kind="ghost" small disabled={busy} onClick={() => void loadHealth()}>
          Refresh
        </Btn>
      </div>
      {preview ? (
        <p className={css.notice}>
          Previewed {preview.returned_tracks} of {preview.total_tracks} tracks ({changedInPage} with
          tag changes in this page).
        </p>
      ) : null}
      {activeRun && runInProgress ? (
        <div className={css.progressRow}>
          <p className={css.progressNotice}>
            {activeRun.status === 'paused'
              ? `Paused for playback or server load (${activeRun.processed_tracks} / ${activeRun.total_tracks} tracks). Resumes automatically when clear.`
              : `Running Make it perfect: ${activeRun.processed_tracks} / ${activeRun.total_tracks} tracks (${activeRun.updated_files} files updated).`}
          </p>
          <Btn kind="danger" small disabled={stopping} onClick={() => void stopMakeItPerfect()}>
            {stopping ? 'Stopping...' : 'Stop'}
          </Btn>
        </div>
      ) : null}
      {statusMsg && !runInProgress ? <p className={css.notice}>{statusMsg}</p> : null}
      {errorMsg ? <p className={css.errorNotice}>{errorMsg}</p> : null}
    </Card>
  );
}

export function ManagedLibraryPresetCard({
  enabled = true,
  onApplied,
}: {
  enabled?: boolean;
  onApplied?: () => void | Promise<void>;
}) {
  const [preset, setPreset] = useState<ManagedPresetPayload | null>(null);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const aliveRef = useRef(true);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  const loadPreset = useCallback(async () => {
    try {
      const resp = await fetch('/api/library/v2/presets/managed-library');
      if (!resp.ok) return;
      const data = (await resp.json()) as ManagedPresetPayload;
      if (aliveRef.current && data?.success) setPreset(data);
    } catch {
      // Non-fatal if endpoint unavailable.
    }
  }, []);

  useEffect(() => {
    if (!enabled) return;
    void loadPreset();
  }, [enabled, loadPreset]);

  if (!enabled || !preset) return null;

  function toggleKey(key: string) {
    setExcluded((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  async function applyPreset() {
    setBusy(true);
    setNotice(null);
    setErrorMsg(null);
    try {
      const resp = await fetch('/api/library/v2/presets/managed-library', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ exclude_keys: [...excluded] }),
      });
      const data = (await resp.json()) as {
        success?: boolean;
        applied?: string[];
        skipped?: string[];
        error?: string;
      };
      if (!resp.ok || !data.success) {
        setErrorMsg(data.error || 'Could not apply Managed library preset.');
        return;
      }
      setNotice(
        `Applied ${data.applied?.length ?? 0} settings` +
          (data.skipped?.length ? ` (${data.skipped.length} skipped)` : '') +
          '. Every option stays individually switchable.',
      );
      await loadPreset();
      await onApplied?.();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Could not apply preset.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <SectionLabel
        title="Managed library preset"
        hint="One choice to turn on the recommended tagging and repair defaults"
      />
      <p className={css.summaryText}>{preset.description}</p>
      <div className={css.presetList}>
        {preset.settings.map((item) => {
          const checked = !excluded.has(item.key);
          return (
            <label key={item.key} className={css.presetItem}>
              <input
                type="checkbox"
                checked={checked}
                disabled={busy}
                onChange={() => toggleKey(item.key)}
              />
              <span>
                <span className={css.presetLabel}>
                  {item.label}
                  {item.already_set ? <span className={css.presetTag}>On</span> : null}
                </span>
                <span className={css.presetDesc}>{item.description}</span>
              </span>
            </label>
          );
        })}
      </div>
      <div className={css.actionsRow}>
        <Btn kind="primary" disabled={busy} onClick={() => void applyPreset()}>
          {busy
            ? 'Applying...'
            : preset.fully_applied
              ? 'Re-apply Managed library preset'
              : 'Apply Managed library preset'}
        </Btn>
      </div>
      {notice ? <p className={css.notice}>{notice}</p> : null}
      {errorMsg ? <p className={css.errorNotice}>{errorMsg}</p> : null}
    </Card>
  );
}

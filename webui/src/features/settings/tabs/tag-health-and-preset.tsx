/**
 * Phase 8 (Tag Health + Make it perfect) and Phase 13 (Managed library onboarding preset)
 * cards for Settings > Library > Tags and artwork (Music).
 */

import { useEffect, useState } from 'react';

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
  previews: Array<{ file_path: string; available: boolean; changes: Array<{ changed: boolean }> }>;
  error?: string;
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

export function TagHealthCard() {
  const [health, setHealth] = useState<TagHealthPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [preview, setPreview] = useState<MakePerfectPreviewPayload | null>(null);
  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const resp = await fetch('/api/library/v2/tag-health');
        if (!resp.ok) return;
        const data = (await resp.json()) as TagHealthPayload;
        if (alive && data?.success) setHealth(data);
      } catch {
        // Non-fatal: card stays hidden if endpoint unavailable in older builds.
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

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
      setStatusMsg(
        `Make it perfect started in the background (run ${data.run_id ?? ''}). It pauses automatically during playback and can be undone in one click from Retag.`,
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Could not start Make it perfect.');
    } finally {
      setBusy(false);
    }
  }

  if (loading || !health) return null;

  const changedInPage = (preview?.previews ?? []).filter((p) =>
    p.changes?.some((c) => c.changed),
  ).length;

  return (
    <Card>
      <SectionLabel title="Tag health" hint="Overall metadata and artwork completeness" />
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
      <div className={css.actionsRow}>
        <Btn disabled={busy} onClick={() => void runPreview(0)}>
          {busy ? 'Working...' : 'Preview Make it perfect'}
        </Btn>
        {preview ? (
          <Btn kind="primary" disabled={busy} onClick={() => void startMakeItPerfect()}>
            Run Make it perfect
          </Btn>
        ) : null}
        {preview?.has_more && preview.next_after_track_id != null ? (
          <Btn disabled={busy} onClick={() => void runPreview(preview.next_after_track_id ?? 0)}>
            Next 50 tracks
          </Btn>
        ) : null}
      </div>
      {preview ? (
        <p className={css.notice}>
          Previewed {preview.returned_tracks} of {preview.total_tracks} tracks ({changedInPage}{' '}
          with tag changes in this page).
        </p>
      ) : null}
      {statusMsg ? <p className={css.notice}>{statusMsg}</p> : null}
      {errorMsg ? <p className={css.errorNotice}>{errorMsg}</p> : null}
    </Card>
  );
}

export function ManagedLibraryPresetCard({ onApplied }: { onApplied?: () => void }) {
  const [preset, setPreset] = useState<ManagedPresetPayload | null>(null);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function loadPreset() {
    try {
      const resp = await fetch('/api/library/v2/presets/managed-library');
      if (!resp.ok) return;
      const data = (await resp.json()) as ManagedPresetPayload;
      if (data?.success) setPreset(data);
    } catch {
      // Non-fatal if endpoint unavailable.
    }
  }

  useEffect(() => {
    void loadPreset();
  }, []);

  if (!preset) return null;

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
      onApplied?.();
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

/**
 * Path Mismatch Moves (#2829): the files Path Mismatch fixes moved, run by
 * run, with Undo. Find Past Moves reads the fixes from before this record
 * (their findings keep where each file came from) and moves back the files
 * an older run took out of a library folder, after a confirm.
 */

import { useState } from 'react';

import type { PastMoves, PathMoveBatch, PathMoveJob } from '../-path-moves.api';

import { fetchPastMoves, fetchPathMoveBatches, runPathMoveJob } from '../-path-moves.api';
import styles from './file-locations-card.module.css';
import { ToolCard, ToolProgress } from './tool-card';

const files = (n: number) => `${n.toLocaleString()} file${n === 1 ? '' : 's'}`;

export function PathMovesCard() {
  const [batches, setBatches] = useState<PathMoveBatch[] | null>(null);
  const [past, setPast] = useState<PastMoves | null>(null);
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<PathMoveJob | null>(null);

  const load = async () => {
    setBusy(true);
    try {
      const found = await fetchPathMoveBatches();
      if (found === null) window.showToast?.('Could not read the moves', 'error');
      else setBatches(found);
    } finally {
      setBusy(false);
    }
  };

  const findPast = async () => {
    setBusy(true);
    try {
      const found = await fetchPastMoves();
      if (found === null) window.showToast?.('Could not look for past moves', 'error');
      else setPast(found);
    } finally {
      setBusy(false);
    }
  };

  const undo = async (batch: PathMoveBatch) => {
    const left = batch.moves - batch.undone;
    const confirmed = await window.showConfirmDialog?.({
      title: 'Undo These Moves',
      message: `Move ${files(left)} back to where they were? A file that moved again since, or whose old place is taken, stays where it is.`,
      confirmText: 'Undo',
      destructive: true,
    });
    if (!confirmed) return;
    setBusy(true);
    try {
      const done = await runPathMoveJob(`/${encodeURIComponent(batch.batch_id)}/undo`, {}, setJob);
      const result = (done?.result ?? {}) as { undone?: number; kept?: number };
      if (done)
        window.showToast?.(
          `Moved ${files(result.undone || 0)} back${result.kept ? `, ${result.kept.toLocaleString()} stayed` : ''}`,
          'success',
        );
      await load();
    } finally {
      setBusy(false);
      setJob(null);
    }
  };

  const restore = async (fromRoot?: string) => {
    if (!past) return;
    const groups = fromRoot ? past.groups.filter((g) => g.from_root === fromRoot) : past.groups;
    const count = groups.reduce((sum, g) => sum + g.restorable, 0);
    const confirmed = await window.showConfirmDialog?.({
      title: 'Move Files Back',
      message: [
        `Move ${files(count)} back into the library folder they came from?`,
        ...groups
          .filter((g) => g.restorable)
          .map((g) => `${g.restorable.toLocaleString()}: ${g.to} back to ${g.from}`),
        'Each one is checked again first, and this can be undone like any other run.',
      ].join('\n\n'),
      confirmText: 'Move back',
      destructive: true,
    });
    if (!confirmed) return;
    setBusy(true);
    try {
      const done = await runPathMoveJob(
        '/past/restore',
        fromRoot ? { from_roots: [fromRoot] } : {},
        setJob,
      );
      const result = (done?.result ?? {}) as { restored?: number; skipped?: number };
      if (done)
        window.showToast?.(
          `Moved ${files(result.restored || 0)} back${result.skipped ? `, ${result.skipped.toLocaleString()} stayed` : ''}`,
          'success',
        );
      await Promise.all([findPast(), load()]);
    } finally {
      setBusy(false);
      setJob(null);
    }
  };

  const running = job?.status === 'running';
  const phase = running
    ? job.waiting
      ? `${job.waiting}…`
      : job.action === 'undo'
        ? 'Moving files back…'
        : 'Moving files back to their library…'
    : batches === null
      ? 'Ready'
      : batches.length
        ? `${batches.length} recorded run${batches.length === 1 ? '' : 's'}`
        : 'No recorded moves yet';

  return (
    <ToolCard
      id="path-moves-card"
      icon="rename"
      title="Path Mismatch Moves"
      info={
        <>
          Every file a Path Mismatch fix moves is recorded here, run by run, and a run can be put
          back. Find Past Moves looks at fixes from before this record and finds files an older run
          moved out of a library folder, so you can move them back.
        </>
      }
      stats={[
        { label: 'Runs:', value: batches ? batches.length : '—' },
        { label: 'Past moves:', value: past ? past.moves : '—' },
      ]}
      controls={
        <>
          <button type="button" id="path-moves-load" disabled={busy} onClick={() => void load()}>
            Show Runs
          </button>
          <button
            type="button"
            id="path-moves-past"
            disabled={busy}
            onClick={() => void findPast()}
          >
            Find Past Moves
          </button>
        </>
      }
      progress={
        <ToolProgress
          phase={phase}
          details={
            running && job.total ? `${job.checked.toLocaleString()} / ${files(job.total)}` : ''
          }
          percent={running && job.total ? (job.checked / job.total) * 100 : 0}
          phaseId="path-moves-phase"
          barId="path-moves-bar"
          detailsId="path-moves-details"
        />
      }
    >
      {batches && batches.length > 0 ? (
        <ul className={styles.runs} aria-label="Recorded runs">
          {batches.map((batch) => (
            <li key={batch.batch_id} className={styles.group}>
              <span className={styles.run}>
                <span>
                  <strong>
                    {batch.kind === 'restore' ? 'Moved back' : 'Path Mismatch'},{' '}
                    {files(batch.moves)}
                  </strong>
                  <span className={styles.roots}>
                    {' '}
                    {batch.finished}
                    {batch.undone ? `, ${batch.undone.toLocaleString()} undone` : ''}
                  </span>
                </span>
                <button
                  type="button"
                  disabled={busy || batch.undone >= batch.moves}
                  onClick={() => void undo(batch)}
                >
                  Undo
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {past ? (
        past.moves ? (
          <>
            <p className={styles.note}>
              {files(past.moves)} moved out of a library folder by older runs:{' '}
              {past.restorable.toLocaleString()} can go back, {past.gone.toLocaleString()} are not
              where the run put them any more, {past.occupied.toLocaleString()} have a file back in
              their old place, {past.no_root.toLocaleString()} came from a folder that is not a
              library folder now.
            </p>
            <ul className={styles.runs} aria-label="Past moves">
              {past.groups.map((group) => (
                <li key={`${group.from_root}|${group.to_root}`} className={styles.group}>
                  <span className={styles.run}>
                    <span>
                      <strong>
                        {group.moves.toLocaleString()} from {group.from}
                      </strong>
                      <span className={styles.roots}>
                        {' '}
                        to {group.to}, {group.restorable.toLocaleString()} can go back
                      </span>
                    </span>
                    <button
                      type="button"
                      disabled={busy || !group.restorable || !group.from_root}
                      onClick={() => void restore(group.from_root)}
                    >
                      Move back
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          </>
        ) : (
          <p className={styles.note}>No files moved out of a library folder by older runs.</p>
        )
      ) : null}
    </ToolCard>
  );
}

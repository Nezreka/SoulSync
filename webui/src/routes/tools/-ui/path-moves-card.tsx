/**
 * Path Mismatch Moves (#2829): the files Path Mismatch fixes moved, run by
 * run, with Undo. Find Past Moves reads the fixes from before this record
 * (their findings keep where each file came from) and moves back the files
 * an older run took out of a library folder, after a confirm.
 */

import { useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { PastMoves, PathMoveBatch, PathMoveJob } from '../-path-moves.api';

import { fetchPastMoves, fetchPathMoveBatches, runPathMoveJob } from '../-path-moves.api';
import styles from './file-locations-card.module.css';
import { ToolCard, ToolProgress } from './tool-card';

const files = (n: number) =>
  i18nT('tools.pathMoves.files', {
    count: n,
    formatted: n.toLocaleString(),
    defaultValue_one: '{{formatted}} file',
    defaultValue_other: '{{formatted}} files',
  });

export function PathMovesCard() {
  const { t } = useTranslation();
  const [batches, setBatches] = useState<PathMoveBatch[] | null>(null);
  const [past, setPast] = useState<PastMoves | null>(null);
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<PathMoveJob | null>(null);

  const load = async () => {
    setBusy(true);
    try {
      const found = await fetchPathMoveBatches();
      if (found === null)
        window.showToast?.(
          i18nT('tools.pathMoves.toast.readError', { defaultValue: 'Could not read the moves' }),
          'error',
        );
      else setBatches(found);
    } finally {
      setBusy(false);
    }
  };

  const findPast = async () => {
    setBusy(true);
    try {
      const found = await fetchPastMoves();
      if (found === null)
        window.showToast?.(
          i18nT('tools.pathMoves.toast.pastError', {
            defaultValue: 'Could not look for past moves',
          }),
          'error',
        );
      else setPast(found);
    } finally {
      setBusy(false);
    }
  };

  const undo = async (batch: PathMoveBatch) => {
    const left = batch.moves - batch.undone;
    const confirmed = await window.showConfirmDialog?.({
      title: i18nT('tools.pathMoves.confirm.undoTitle', { defaultValue: 'Undo These Moves' }),
      message: i18nT('tools.pathMoves.confirm.undoMessage', {
        defaultValue:
          'Move {{files}} back to where they were? A file that moved again since, or whose old place is taken, stays where it is.',
        files: files(left),
      }),
      confirmText: i18nT('common.action.undo', { defaultValue: 'Undo' }),
      destructive: true,
    });
    if (!confirmed) return;
    setBusy(true);
    try {
      const done = await runPathMoveJob(`/${encodeURIComponent(batch.batch_id)}/undo`, {}, setJob);
      const result = (done?.result ?? {}) as { undone?: number; kept?: number };
      if (done)
        window.showToast?.(
          result.kept
            ? i18nT('tools.pathMoves.toast.undoneKept', {
                defaultValue: 'Moved {{files}} back, {{kept}} stayed',
                files: files(result.undone || 0),
                kept: result.kept.toLocaleString(),
              })
            : i18nT('tools.pathMoves.toast.undone', {
                defaultValue: 'Moved {{files}} back',
                files: files(result.undone || 0),
              }),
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
      title: i18nT('tools.pathMoves.confirm.restoreTitle', { defaultValue: 'Move Files Back' }),
      message: [
        i18nT('tools.pathMoves.confirm.restoreIntro', {
          defaultValue: 'Move {{files}} back into the library folder they came from?',
          files: files(count),
        }),
        ...groups
          .filter((g) => g.restorable)
          .map((g) =>
            i18nT('tools.pathMoves.confirm.restoreGroup', {
              defaultValue: '{{n}}: {{to}} back to {{from}}',
              n: g.restorable.toLocaleString(),
              to: g.to,
              from: g.from,
            }),
          ),
        i18nT('tools.pathMoves.confirm.restoreNote', {
          defaultValue:
            'Each one is checked again first, and this can be undone like any other run.',
        }),
      ].join('\n\n'),
      confirmText: i18nT('tools.pathMoves.confirm.restoreConfirm', {
        defaultValue: 'Move back',
      }),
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
          result.skipped
            ? i18nT('tools.pathMoves.toast.restoredSkipped', {
                defaultValue: 'Moved {{files}} back, {{skipped}} stayed',
                files: files(result.restored || 0),
                skipped: result.skipped.toLocaleString(),
              })
            : i18nT('tools.pathMoves.toast.restored', {
                defaultValue: 'Moved {{files}} back',
                files: files(result.restored || 0),
              }),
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
        ? t('tools.pathMoves.phase.movingBack', { defaultValue: 'Moving files back…' })
        : t('tools.pathMoves.phase.movingToLibrary', {
            defaultValue: 'Moving files back to their library…',
          })
    : batches === null
      ? t('tools.pathMoves.phase.ready', { defaultValue: 'Ready' })
      : batches.length
        ? t('tools.pathMoves.phase.recordedRuns', {
            count: batches.length,
            defaultValue_one: '{{count}} recorded run',
            defaultValue_other: '{{count}} recorded runs',
          })
        : t('tools.pathMoves.phase.none', { defaultValue: 'No recorded moves yet' });

  return (
    <ToolCard
      id="path-moves-card"
      icon="rename"
      title={t('tools.pathMoves.title', { defaultValue: 'Path Mismatch Moves' })}
      info={t('tools.pathMoves.info', {
        defaultValue:
          'Every file a Path Mismatch fix moves is recorded here, run by run, and a run can be put back. Find Past Moves looks at fixes from before this record and finds files an older run moved out of a library folder, so you can move them back.',
      })}
      stats={[
        {
          label: t('tools.pathMoves.stats.runs', { defaultValue: 'Runs:' }),
          value: batches ? batches.length : '—',
        },
        {
          label: t('tools.pathMoves.stats.pastMoves', { defaultValue: 'Past moves:' }),
          value: past ? past.moves : '—',
        },
      ]}
      controls={
        <>
          <button type="button" id="path-moves-load" disabled={busy} onClick={() => void load()}>
            {t('tools.pathMoves.button.showRuns', { defaultValue: 'Show Runs' })}
          </button>
          <button
            type="button"
            id="path-moves-past"
            disabled={busy}
            onClick={() => void findPast()}
          >
            {t('tools.pathMoves.button.findPast', { defaultValue: 'Find Past Moves' })}
          </button>
        </>
      }
      progress={
        <ToolProgress
          phase={phase}
          details={
            running && job.total
              ? t('tools.pathMoves.progress.details', {
                  checked: job.checked.toLocaleString(),
                  files: files(job.total),
                  defaultValue: '{{checked}} / {{files}}',
                })
              : ''
          }
          percent={running && job.total ? (job.checked / job.total) * 100 : 0}
          phaseId="path-moves-phase"
          barId="path-moves-bar"
          detailsId="path-moves-details"
        />
      }
    >
      {batches && batches.length > 0 ? (
        <ul
          className={styles.runs}
          aria-label={t('tools.pathMoves.aria.recordedRuns', { defaultValue: 'Recorded runs' })}
        >
          {batches.map((batch) => (
            <li key={batch.batch_id} className={styles.group}>
              <span className={styles.run}>
                <span>
                  <strong>
                    {batch.kind === 'restore'
                      ? t('tools.pathMoves.kind.restore', { defaultValue: 'Moved back' })
                      : t('tools.pathMoves.kind.pathMismatch', { defaultValue: 'Path Mismatch' })}
                    , {files(batch.moves)}
                  </strong>
                  <span className={styles.roots}>
                    {' '}
                    {batch.finished}
                    {batch.undone
                      ? t('tools.pathMoves.batch.undoneSuffix', {
                          defaultValue: ', {{n}} undone',
                          n: batch.undone.toLocaleString(),
                        })
                      : ''}
                  </span>
                </span>
                <button
                  type="button"
                  disabled={busy || batch.undone >= batch.moves}
                  onClick={() => void undo(batch)}
                >
                  {t('common.action.undo', { defaultValue: 'Undo' })}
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
              {t('tools.pathMoves.past.summary', {
                defaultValue:
                  '{{files}} moved out of a library folder by older runs: {{restorable}} can go back, {{gone}} are not where the run put them any more, {{occupied}} have a file back in their old place, {{noRoot}} came from a folder that is not a library folder now.',
                files: files(past.moves),
                restorable: past.restorable.toLocaleString(),
                gone: past.gone.toLocaleString(),
                occupied: past.occupied.toLocaleString(),
                noRoot: past.no_root.toLocaleString(),
              })}
            </p>
            <ul
              className={styles.runs}
              aria-label={t('tools.pathMoves.aria.pastMoves', { defaultValue: 'Past moves' })}
            >
              {past.groups.map((group) => (
                <li key={`${group.from_root}|${group.to_root}`} className={styles.group}>
                  <span className={styles.run}>
                    <span>
                      <strong>
                        {t('tools.pathMoves.group.movesFrom', {
                          defaultValue: '{{n}} from {{from}}',
                          n: group.moves.toLocaleString(),
                          from: group.from,
                        })}
                      </strong>
                      <span className={styles.roots}>
                        {' '}
                        {t('tools.pathMoves.group.toMeta', {
                          defaultValue: 'to {{to}}, {{n}} can go back',
                          to: group.to,
                          n: group.restorable.toLocaleString(),
                        })}
                      </span>
                    </span>
                    <button
                      type="button"
                      disabled={busy || !group.restorable || !group.from_root}
                      onClick={() => void restore(group.from_root)}
                    >
                      {t('tools.pathMoves.button.moveBack', { defaultValue: 'Move back' })}
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          </>
        ) : (
          <p className={styles.note}>
            {t('tools.pathMoves.past.none', {
              defaultValue: 'No files moved out of a library folder by older runs.',
            })}
          </p>
        )
      ) : null}
    </ToolCard>
  );
}

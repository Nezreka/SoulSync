/**
 * One indexing job: live progress while it runs, the report when it's
 * over (#2766 #2773 #2775).
 *
 * While running: the console and file in hand, each console's progress,
 * the whole job's, elapsed time and an ETA only once the server trusts
 * it. Pause stops at the next file boundary; Resume carries on from there;
 * Cancel keeps what was indexed. When it's done, cancelled or failed, the
 * report stays: files processed, distinct games, disc sets and playlists,
 * then per console what's new, already in the library, not verified (with
 * why), unreadable, and what was left out. Failed consoles can be retried.
 */
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { Button } from '@/components/form/form';
import { Badge, Notice } from '@/components/primitives';

import {
  type GamesIndexSystemRow,
  type GamesJob,
  gamesJobAction,
  indexGamesCollection,
} from '../-games.api';
import { formatBytes } from '../-games.format';
import {
  JOB_STATE_LABEL,
  REASON_LABEL,
  formatDuration,
  indexRows,
  isActiveJob,
  jobFraction,
} from './games-jobs';
import styles from './games-jobs.module.css';

const ROW_STATE: Record<GamesIndexSystemRow['state'], string> = {
  waiting: 'Waiting',
  running: 'Indexing',
  done: 'Done',
  failed: 'Failed',
};

function stateTone(
  state: GamesJob['state'],
): 'info' | 'warning' | 'success' | 'neutral' | 'danger' {
  if (state === 'running') return 'info';
  if (state === 'paused' || state === 'interrupted') return 'warning';
  if (state === 'done') return 'success';
  if (state === 'failed') return 'danger';
  return 'neutral';
}

function n(value: number | null | undefined): string {
  return (value ?? 0).toLocaleString();
}

export function JobControls({ job }: { job: GamesJob }) {
  const queryClient = useQueryClient();
  const act = useMutation({
    mutationFn: (action: 'pause' | 'resume' | 'cancel') => gamesJobAction(job.job_id, action),
    onSuccess: (next) => {
      queryClient.setQueryData(['games', 'jobs', 'one', job.job_id], next);
      void queryClient.invalidateQueries({ queryKey: ['games', 'jobs'] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'collections'] });
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
  });
  const cancel = async () => {
    const ok = await window.showConfirmDialog?.({
      title: 'Cancel indexing',
      message:
        'Stop indexing this collection? Games already indexed stay in your library and the report is kept. Nothing in the collection is touched.',
      confirmText: 'Cancel indexing',
      cancelText: 'Keep going',
      destructive: true,
    });
    if (ok !== false) act.mutate('cancel');
  };
  return (
    <div className={styles.row}>
      {job.can_pause ? (
        <Button
          size="sm"
          variant="secondary"
          disabled={act.isPending}
          onClick={() => act.mutate('pause')}
        >
          Pause
        </Button>
      ) : null}
      {job.can_resume ? (
        <Button
          size="sm"
          variant="primary"
          disabled={act.isPending}
          onClick={() => act.mutate('resume')}
        >
          Resume
        </Button>
      ) : null}
      {job.can_cancel ? (
        <Button size="sm" variant="ghost" disabled={act.isPending} onClick={() => void cancel()}>
          Cancel
        </Button>
      ) : null}
    </div>
  );
}

function ProgressBar({ fraction, label }: { fraction: number | null; label: string }) {
  const pct = fraction == null ? null : Math.round(fraction * 100);
  return (
    <div
      className={styles.bar}
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct ?? undefined}
      data-indeterminate={pct == null ? 'true' : undefined}
    >
      <div className={styles.barFill} style={pct == null ? undefined : { width: `${pct}%` }} />
    </div>
  );
}

/** what's happening right now, in one line */
export function jobHeadline(job: GamesJob): string {
  const cur = job.progress.current;
  const files =
    job.progress.counted && job.progress.files_total
      ? `${n(job.progress.files_done)} of ${n(job.progress.files_total)} files`
      : '';
  if (job.state === 'running' && cur) {
    const row = indexRows(job).find((r) => r.folder === cur.folder);
    const inSystem = row ? ` · file ${n(row.files_done + 1)} of ${n(row.files_total)}` : '';
    return `${cur.system.toUpperCase()} (${cur.folder}) · console ${cur.index} of ${cur.of}${inSystem}`;
  }
  return [job.phase, files].filter(Boolean).join(' · ');
}

export function IndexJobPanel({
  job,
  compact = false,
  onOpen,
  onRetry,
}: {
  job: GamesJob;
  compact?: boolean;
  onOpen?: () => void;
  /** the job a retry started, for a page that follows one by its id */
  onRetry?: (started: GamesJob) => void;
}) {
  const active = isActiveJob(job.state);
  const rows = indexRows(job);
  const fraction = jobFraction(job);
  const eta = job.progress.eta_s;
  return (
    <section className={styles.job} aria-label={`${job.title}: ${JOB_STATE_LABEL[job.state]}`}>
      <div className={styles.spread}>
        <div className={styles.row}>
          <strong>{job.title}</strong>
          <Badge tone={stateTone(job.state)}>{JOB_STATE_LABEL[job.state]}</Badge>
          <span className={styles.muted}>
            {formatDuration(job.elapsed_s)}
            {job.state === 'running' && eta != null ? ` · about ${formatDuration(eta)} left` : ''}
          </span>
        </div>
        <div className={styles.row}>
          {onOpen ? (
            <Button size="sm" variant="ghost" onClick={onOpen}>
              Open
            </Button>
          ) : null}
          <JobControls job={job} />
        </div>
      </div>

      {active ? (
        <>
          <ProgressBar fraction={fraction} label="Whole collection" />
          <div className={styles.spread}>
            <span className={styles.sub}>{jobHeadline(job)}</span>
            {job.progress.counted && job.progress.bytes_total ? (
              <span className={styles.muted}>
                {formatBytes(job.progress.bytes_done)} of {formatBytes(job.progress.bytes_total)}
              </span>
            ) : null}
          </div>
          {job.progress.current?.file && job.state === 'running' ? (
            <span className={`${styles.mono} ${styles.muted}`} title="The file being read">
              {job.progress.current.file}
            </span>
          ) : null}
          {job.state === 'interrupted' ? (
            <Notice tone="warning">
              The server restarted while this ran. Resume carries on from where it stopped; nothing
              done so far is lost.
            </Notice>
          ) : null}
          {job.error ? <Notice tone="warning">{job.error}</Notice> : null}
        </>
      ) : null}

      {!compact && active ? <SystemProgress rows={rows} /> : null}
      {!compact && !active ? <IndexReport job={job} onRetry={onRetry} /> : null}
      {compact && !active && job.summary.files != null ? (
        <span className={styles.sub}>{summaryLine(job)}</span>
      ) : null}
    </section>
  );
}

export function summaryLine(job: GamesJob): string {
  const s = job.summary;
  const parts = [
    `${n(s.files)} files`,
    `${n(s.games)} games`,
    `${n(s.new)} new`,
    `${n(s.already)} already in your library`,
  ];
  if (s.unverified) parts.push(`${n(s.unverified)} not verified`);
  if (s.failed) parts.push(`${n(s.failed)} unreadable`);
  return parts.join(' · ');
}

function SystemProgress({ rows }: { rows: GamesIndexSystemRow[] }) {
  if (rows.length === 0) return null;
  return (
    <div className={styles.tableWrap}>
      <table className={styles.table}>
        <thead>
          <tr>
            <th>Console</th>
            <th>State</th>
            <th className={styles.num}>Files</th>
            <th className={styles.num}>Verified</th>
            <th className={`${styles.num} ${styles.hideNarrow}`}>Not verified</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.folder}>
              <td>
                {r.system.toUpperCase()} <span className={styles.muted}>{r.folder}</span>
              </td>
              <td>
                {ROW_STATE[r.state]}
                {r.reused ? <span className={styles.muted}> · unchanged, kept</span> : null}
                {r.error ? <span className={styles.muted}> · {r.error}</span> : null}
              </td>
              <td className={styles.num}>
                {n(r.files_done)} / {n(r.files_total)}
              </td>
              <td className={styles.num}>{n(r.verified)}</td>
              <td className={`${styles.num} ${styles.hideNarrow}`}>{n(r.unverified)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function IndexReport({ job, onRetry }: { job: GamesJob; onRetry?: (started: GamesJob) => void }) {
  const queryClient = useQueryClient();
  const report = job.report;
  const summary = report?.summary ?? job.summary;
  const rows = report?.systems ?? indexRows(job);
  const failed = rows.filter(
    (r) => r.state === 'failed' || r.state === 'waiting' || r.state === 'running' || r.partial,
  );
  const retry = useMutation({
    mutationFn: () =>
      indexGamesCollection(
        job.collection_id as number,
        failed.map((r) => r.folder),
      ),
    onSuccess: (started) => {
      onRetry?.(started);
      void queryClient.invalidateQueries({ queryKey: ['games', 'jobs'] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'collections'] });
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
  });
  const facts: Array<[string, number | undefined]> = [
    ['Files processed', summary.files],
    ['Distinct games', summary.games],
    ['Multi-disc sets', summary.disc_sets],
    ['Playlists', summary.playlists],
    ['New in your library', summary.new],
    ['Already in your library', summary.already],
    ['Not verified', summary.unverified],
    ['Couldn’t be read', summary.failed],
  ];
  return (
    <div className={styles.stack}>
      {job.state === 'cancelled' ? (
        <Notice tone="info">
          Cancelled. What was indexed before that stays in your library; index again to finish.
        </Notice>
      ) : null}
      {job.state === 'failed' && job.error ? <Notice tone="danger">{job.error}</Notice> : null}
      <div className={styles.facts}>
        {facts.map(([label, value]) => (
          <div key={label} className={styles.fact}>
            <span className={styles.factValue}>{n(value)}</span>
            <span className={styles.factLabel}>{label}</span>
          </div>
        ))}
      </div>
      {summary.updated ? (
        <span className={styles.muted}>
          {n(summary.updated)} game file(s) had moved and now point at their new place.
        </span>
      ) : null}
      {summary.missing ? (
        <Notice tone="warning">
          {n(summary.missing)} indexed file(s) are missing. Is the drive or share mounted? Nothing
          was forgotten: index again once it’s back.
        </Notice>
      ) : null}
      {summary.forgotten ? (
        <span className={styles.muted}>
          {n(summary.forgotten)} record(s) whose file is gone were forgotten (the record only).
        </span>
      ) : null}

      {rows.length ? (
        <div className={styles.tableWrap}>
          <table className={styles.table} aria-label="Per console">
            <thead>
              <tr>
                <th>Console</th>
                <th className={styles.num}>Files</th>
                <th className={styles.num}>Games</th>
                <th className={styles.num}>New</th>
                <th className={`${styles.num} ${styles.hideNarrow}`}>Already</th>
                <th className={styles.num}>Not verified</th>
                <th className={`${styles.num} ${styles.hideNarrow}`}>Unreadable</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <ReportRow key={r.folder} row={r} />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {report?.skipped_folders.length ? (
        <details className={styles.details}>
          <summary>
            {report.skipped_folders.length} folder(s) left out ({n(summary.unsupported_folders)} not
            supported)
          </summary>
          <ul className={styles.samples}>
            {report.skipped_folders.map((f) => (
              <li key={f.folder}>
                <span className={styles.mono}>{f.folder}</span>: {f.reason}
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      {failed.length && job.collection_id != null ? (
        <div className={styles.row}>
          <Button
            size="sm"
            variant="secondary"
            disabled={retry.isPending}
            onClick={() => retry.mutate()}
          >
            Retry {failed.length} console{failed.length === 1 ? '' : 's'} that didn’t finish
          </Button>
        </div>
      ) : null}
    </div>
  );
}

function ReportRow({ row }: { row: GamesIndexSystemRow }) {
  const reasons = Object.entries(row.reasons ?? {});
  return (
    <>
      <tr>
        <td>
          {row.system.toUpperCase()} <span className={styles.muted}>{row.folder}</span>
          {row.state === 'failed' ? (
            <div>
              <Badge tone="danger">Failed</Badge> <span className={styles.muted}>{row.error}</span>
            </div>
          ) : row.state !== 'done' ? (
            <div>
              <Badge tone="warning">Not finished</Badge>
            </div>
          ) : row.partial ? (
            <div>
              <Badge tone="warning">Partly read</Badge>{' '}
              <span className={styles.muted}>{row.error}</span>
            </div>
          ) : null}
          {row.missing_note ? <div className={styles.muted}>{row.missing_note}</div> : null}
        </td>
        <td className={styles.num}>{n(row.files_done)}</td>
        <td className={styles.num}>
          {row.games == null ? '–' : n(row.games)}
          {row.disc_sets ? <span className={styles.muted}> ({n(row.disc_sets)} sets)</span> : null}
        </td>
        <td className={styles.num}>{n(row.new)}</td>
        <td className={`${styles.num} ${styles.hideNarrow}`}>{n(row.already)}</td>
        <td className={styles.num}>{n(row.unverified)}</td>
        <td className={`${styles.num} ${styles.hideNarrow}`}>{n(row.failed)}</td>
      </tr>
      {reasons.length ? (
        <tr>
          <td colSpan={7}>
            <details className={styles.details}>
              <summary>
                Why {n(row.unverified + row.failed)} file(s) weren’t added:{' '}
                {reasons.map(([k, v]) => `${REASON_LABEL[k] ?? k} ${n(v)}`).join(', ')}
              </summary>
              <ul className={styles.samples}>
                {(row.samples ?? []).map((s) => (
                  <li key={`${s.file}-${s.status}`}>
                    <span className={styles.mono}>{s.file}</span>: {s.reason}
                  </li>
                ))}
              </ul>
            </details>
          </td>
        </tr>
      ) : null}
    </>
  );
}

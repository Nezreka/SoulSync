/**
 * Catalogs before indexing (#2767 #2772).
 *
 * Verifying a game means comparing its checksum with the console's
 * No-Intro / Redump catalog, so a console without one can't be indexed.
 * This step checks each selected console once (however many folders map
 * to it), explains why, and fetches the missing catalogs (old ones too,
 * if asked) as one job with a row per console. A failure never stops the
 * others; it can be retried, and the consoles that are ready can go ahead
 * without it. Manual sync stays in Advanced. Catalogs are checksum lists,
 * not artwork or descriptions: those come later, from the metadata
 * services, for the games found.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import { Button } from '@/components/form/form';
import { Badge, Notice, Skeleton } from '@/components/primitives';

import {
  type GamesCatalogReadiness,
  type GamesJob,
  fetchGamesCatalogReadiness,
  startGamesDatSync,
} from '../-games.api';
import { datRows } from './games-jobs';
import styles from './games-jobs.module.css';
import { useActiveGamesJobs, useGamesJob } from './use-games-jobs';

const READY_TONE: Record<
  GamesCatalogReadiness['state'],
  'success' | 'warning' | 'danger' | 'neutral'
> = {
  ready: 'success',
  outdated: 'warning',
  missing: 'danger',
  unsupported: 'neutral',
};

const READY_LABEL: Record<GamesCatalogReadiness['state'], string> = {
  ready: 'Ready',
  outdated: 'Ready, over 6 months old',
  missing: 'Missing',
  unsupported: 'Not supported',
};

export function CatalogStep({
  consoles,
  onContinue,
  busy,
}: {
  consoles: string[];
  /** go on to indexing, with the consoles whose catalog is ready */
  onContinue: (ready: string[]) => void;
  busy?: boolean;
}) {
  const queryClient = useQueryClient();
  const readiness = useQuery({
    queryKey: ['games', 'catalogs', 'readiness', consoles],
    queryFn: () => fetchGamesCatalogReadiness(consoles),
    enabled: consoles.length > 0,
  });
  const rows = readiness.data?.systems ?? [];
  const missing = rows.filter((r) => r.state === 'missing');
  const outdated = rows.filter((r) => r.state === 'outdated');
  const ready = rows.filter((r) => r.state === 'ready' || r.state === 'outdated');
  const [refreshOld, setRefreshOld] = useState(false);

  // a sync already running (from this page before, or elsewhere) is followed again
  const active = useActiveGamesJobs('dat_sync');
  const [jobId, setJobId] = useState<string | null>(null);
  useEffect(() => {
    const running = active.data?.jobs.find((j) => j.state === 'running');
    if (running && !jobId) setJobId(running.job_id);
  }, [active.data, jobId]);
  const job = useGamesJob(jobId);
  const syncing = job.data?.state === 'running';
  const wasSyncing = useRef(false);
  useEffect(() => {
    if (syncing) wasSyncing.current = true;
    else if (wasSyncing.current && job.data) {
      wasSyncing.current = false;
      void queryClient.invalidateQueries({ queryKey: ['games', 'catalogs'] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'dashboard'] });
    }
  }, [syncing, job.data, queryClient]);

  const sync = useMutation({
    mutationFn: ({ systems, force }: { systems: string[]; force: boolean }) =>
      startGamesDatSync(systems, force),
    onSuccess: (started: GamesJob) => {
      setJobId(started.job_id);
      queryClient.setQueryData(['games', 'jobs', 'one', started.job_id], started);
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'Couldn’t start the sync.', 'error'),
  });
  const syncRows = job.data ? datRows(job.data) : [];
  const failed = syncRows.filter((r) => r.status === 'failed');

  if (readiness.isPending) return <Skeleton style={{ height: 120, borderRadius: 12 }} />;
  if (readiness.isError) {
    return (
      <Notice tone="danger">
        {readiness.error instanceof Error
          ? readiness.error.message
          : 'Couldn’t check the catalogs.'}
      </Notice>
    );
  }

  const toFetch = [...missing, ...(refreshOld ? outdated : [])].map((r) => r.system);
  return (
    <div className={styles.stack}>
      <p className={styles.sub}>
        SoulSync verifies each game by comparing its checksum with the console’s No-Intro or Redump
        catalog, so a console needs its catalog before it can be indexed. Catalogs are small
        checksum lists, downloaded once and kept; they are not artwork or descriptions (those are
        fetched later for the games that are found).
      </p>

      <div className={styles.pills} aria-label="Catalogs">
        {rows.map((r) => {
          const live = syncRows.find((s) => s.system === r.system);
          return (
            <Badge key={r.system} tone={live?.status === 'failed' ? 'danger' : READY_TONE[r.state]}>
              {r.system.toUpperCase()}{' '}
              {live && live.status !== 'done'
                ? live.status === 'failed'
                  ? `failed: ${live.error}`
                  : live.status === 'syncing'
                    ? 'fetching…'
                    : 'waiting'
                : r.state === 'ready' || r.state === 'outdated'
                  ? `${r.titles.toLocaleString()} titles`
                  : READY_LABEL[r.state]}
            </Badge>
          );
        })}
      </div>

      {missing.length || outdated.length ? (
        <div className={styles.next}>
          {missing.length ? (
            <>
              {missing.length} of {rows.length} console{rows.length === 1 ? '' : 's'} have no
              catalog yet: {missing.map((r) => r.name).join(', ')}. Fetch them now, or go ahead with
              the {ready.length} that are ready and add the rest later.
            </>
          ) : (
            <>Every console has its catalog.</>
          )}
          {outdated.length ? (
            <label className={styles.row}>
              <input
                type="checkbox"
                checked={refreshOld}
                onChange={(e) => setRefreshOld(e.target.checked)}
              />
              Also refresh {outdated.length} catalog{outdated.length === 1 ? '' : 's'} older than 6
              months ({outdated.map((r) => r.system.toUpperCase()).join(', ')})
            </label>
          ) : null}
        </div>
      ) : (
        <Notice tone="success">
          All {rows.length} catalog{rows.length === 1 ? ' is' : 's are'} here.
        </Notice>
      )}

      <div className={styles.row}>
        {toFetch.length ? (
          <Button
            variant={missing.length ? 'primary' : 'secondary'}
            disabled={syncing || sync.isPending}
            onClick={() => sync.mutate({ systems: toFetch, force: refreshOld })}
          >
            {syncing
              ? 'Fetching catalogs…'
              : `Fetch ${toFetch.length} catalog${toFetch.length === 1 ? '' : 's'}`}
          </Button>
        ) : null}
        {failed.length && !syncing ? (
          <Button
            variant="secondary"
            disabled={sync.isPending}
            onClick={() => sync.mutate({ systems: failed.map((r) => r.system), force: false })}
          >
            Retry {failed.length} failed
          </Button>
        ) : null}
        <Button
          variant={missing.length ? 'secondary' : 'primary'}
          disabled={busy || syncing || ready.length === 0}
          onClick={() => onContinue(ready.map((r) => r.system))}
        >
          {missing.length
            ? `Continue with ${ready.length} ready console${ready.length === 1 ? '' : 's'}`
            : 'Continue'}
        </Button>
      </div>

      <details className={styles.details}>
        <summary>Advanced: sync catalogs yourself</summary>
        <div className={styles.stack}>
          <p className={styles.sub}>
            For offline setups, put the .dat files in the DAT folder set in Games settings; SoulSync
            uses a local catalog before downloading one. Refreshing re-downloads every supported
            console’s catalog.
          </p>
          <div className={styles.row}>
            <Button
              size="sm"
              variant="ghost"
              disabled={syncing || sync.isPending}
              onClick={() =>
                sync.mutate({
                  systems: rows.filter((r) => r.state !== 'unsupported').map((r) => r.system),
                  force: true,
                })
              }
            >
              Refresh these {rows.length} catalogs
            </Button>
          </div>
        </div>
      </details>
    </div>
  );
}

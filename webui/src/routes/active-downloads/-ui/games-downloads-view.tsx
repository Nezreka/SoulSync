/**
 * The unified downloads page's GAMES view (P2).
 *
 * Uses the shared DlHeader shell (Music | Video | Games switcher) and surfaces
 * three views per docs/design-games.md §4 + §5:
 *   1. Downloads        — active, completed, failed, and hash-failed grabs
 *   2. Set Extractions  — cartridge full-set selective extraction jobs
 *   3. Hash Verification — DAT hash-verification results (passed / failed)
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useMemo, useState } from 'react';

import type { GamesDownloadItem, GamesDownloadJob } from '@/routes/games/-games.types';

import { Badge, Skeleton } from '@/components/primitives';
import {
  cancelGamesDownload,
  clearFailedGamesDownloads,
  deleteGamesDownload,
  fetchGamesDownloads,
  pollGamesDownloads,
  retryGamesDownload,
  sweepGamesSeeding,
} from '@/routes/games/-games.api';
import { formatBytes } from '@/routes/games/-games.format';

import type { ActionMenuItem } from '../../artist-detail/-ui/action-menu';

import { formatSpeed } from '../-adl.helpers';
import { AdlClientsTab } from './adl-clients';
import {
  DlHeader,
  type DlHeaderChip,
  type DlHeaderTab,
  type DlLive,
  useReportActive,
} from './dl-header';

type GdlView = 'downloads' | 'set_extractions' | 'hash_verification' | 'clients';

const ACTIVE_STATUSES = new Set(['queued', 'downloading', 'extracting', 'verifying']);
const FAILED_STATUSES = new Set(['failed', 'cancelled']);

function downloadTone(status: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (status === 'completed') return 'success';
  if (ACTIVE_STATUSES.has(status)) return 'warning';
  if (status === 'hash_failed' || FAILED_STATUSES.has(status)) return 'danger';
  return 'neutral';
}

function downloadStatusLabel(status: string): string {
  switch (status) {
    case 'queued':
      return 'Queued';
    case 'downloading':
      return 'Downloading';
    case 'extracting':
      return 'Extracting set';
    case 'verifying':
      return 'Verifying DAT hash';
    case 'completed':
      return 'Verified & filed';
    case 'hash_failed':
      return 'Hash failed';
    case 'failed':
      return 'Failed';
    case 'cancelled':
      return 'Cancelled';
    default:
      return status;
  }
}

function jobTone(status: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (status === 'passed' || status === 'completed') return 'success';
  if (status === 'running') return 'warning';
  if (status === 'failed') return 'danger';
  return 'neutral';
}

function sourceLabel(source: string | null): string {
  if (!source) return 'Unknown';
  if (source === 'soulseek') return 'Soulseek';
  if (source === 'torrent') return 'Torrent';
  if (source === 'usenet') return 'Usenet';
  return source;
}

function DownloadCard({
  row,
  onRetry,
  onCancel,
  onDismiss,
}: {
  row: GamesDownloadItem;
  onRetry: (id: number) => void;
  onCancel: (id: number) => void;
  onDismiss: (id: number) => void;
}) {
  const isActive = ACTIVE_STATUSES.has(row.status);
  const canRetry = row.status === 'failed' || row.status === 'hash_failed';

  return (
    <article className="dlc-row" data-gdl-row={row.id}>
      <div className="dlc-main">
        <div className="dlc-head">
          <Link
            className="dlc-title"
            to="/games/library/$gameId"
            params={{ gameId: String(row.game_id) }}
          >
            {row.game_name}
          </Link>
          <Badge tone={downloadTone(row.status)}>{downloadStatusLabel(row.status)}</Badge>
          <Badge tone="neutral">{row.system.toUpperCase()}</Badge>
          <Badge tone="neutral">{sourceLabel(row.source)}</Badge>
          {row.is_set_pack ? <Badge tone="warning">Cartridge set</Badge> : null}
          {row.is_upgrade ? (
            <Badge tone="warning">
              {row.upgrade_reason === 'iso_to_chd' ? 'ISO → CHD' : 'Verified upgrade'}
            </Badge>
          ) : null}
          {row.seeding_status === 'seeding' ? <Badge tone="neutral">Seeding</Badge> : null}
          {row.seeding_status === 'released' ? <Badge tone="success">Seed released</Badge> : null}
        </div>
        <div className="dlc-sub">
          <span>{row.release_title}</span>
          {row.size_bytes ? <span> · {formatBytes(row.size_bytes)}</span> : null}
          {isActive && row.progress > 0 ? <span> · {Math.round(row.progress)}%</span> : null}
          {isActive && row.speed_bps > 0 ? <span> · {formatSpeed(row.speed_bps)}</span> : null}
          {row.filed_filename ? <span> · Filed as {row.filed_filename}</span> : null}
        </div>
        {row.verification_detail ? <div className="dlc-sub">{row.verification_detail}</div> : null}
        {row.error && row.error !== row.verification_detail ? (
          <div className="dlc-error">{row.error}</div>
        ) : null}
      </div>
      <div className="dlc-actions">
        {canRetry ? (
          <button type="button" className="dlc-btn" onClick={() => onRetry(row.id)}>
            Retry next source
          </button>
        ) : null}
        {isActive ? (
          <button type="button" className="dlc-btn dlc-btn-danger" onClick={() => onCancel(row.id)}>
            Cancel
          </button>
        ) : (
          <button type="button" className="dlc-btn" onClick={() => onDismiss(row.id)}>
            Dismiss
          </button>
        )}
      </div>
    </article>
  );
}

function JobCard({ job }: { job: GamesDownloadJob }) {
  const stats = job.stats ?? {};
  const isSet = job.job_type === 'set_extraction';

  return (
    <article className="dlc-row" data-gdl-job={job.id}>
      <div className="dlc-main">
        <div className="dlc-head">
          <span className="dlc-title">{job.title}</span>
          <Badge tone={jobTone(job.status)}>
            {job.status === 'passed'
              ? 'Passed'
              : job.status === 'failed'
                ? 'Failed'
                : job.status === 'completed'
                  ? 'Completed'
                  : 'Running'}
          </Badge>
          <Badge tone="neutral">{job.system.toUpperCase()}</Badge>
          {job.source ? <Badge tone="neutral">{sourceLabel(job.source)}</Badge> : null}
          <Badge tone="neutral">{isSet ? 'Set extraction' : 'DAT hash check'}</Badge>
        </div>
        {job.game_name ? (
          <div className="dlc-sub">
            Game:{' '}
            {job.game_id ? (
              <Link to="/games/library/$gameId" params={{ gameId: String(job.game_id) }}>
                {job.game_name}
              </Link>
            ) : (
              job.game_name
            )}
          </div>
        ) : null}
        {job.detail ? <div className="dlc-sub">{job.detail}</div> : null}
        {isSet && typeof stats.inspected === 'number' ? (
          <div className="dlc-sub">
            Inspected {stats.inspected} · Extracted{' '}
            {typeof stats.wanted_extracted === 'number' ? stats.wanted_extracted : 0} wanted ·
            Skipped {typeof stats.unwanted_skipped === 'number' ? stats.unwanted_skipped : 0}{' '}
            unwanted
            {typeof stats.seeding_action === 'string' ? ` · Seeding: ${stats.seeding_action}` : ''}
          </div>
        ) : null}
        {!isSet && typeof stats.sha1 === 'string' ? (
          <div className="dlc-sub">SHA1: {stats.sha1}</div>
        ) : null}
      </div>
    </article>
  );
}

export function GamesDownloadsView() {
  const queryClient = useQueryClient();
  const [view, setView] = useState<GdlView>('downloads');
  const [filter, setFilter] = useState('all');

  const query = useQuery({
    queryKey: ['games', 'downloads'],
    queryFn: () => fetchGamesDownloads(),
    refetchInterval: (q) => ((q.state.data?.counts.active ?? 0) > 0 ? 3000 : 10_000),
    retry: false,
  });

  const data = query.data;
  const counts = data?.counts;
  useReportActive('games', counts?.active ?? 0);

  const retryMut = useMutation({
    mutationFn: (id: number) => retryGamesDownload(id),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        res.outcome === 'grabbed'
          ? 'Retrying from next source.'
          : res.reason || 'No remaining sources to retry.',
        res.outcome === 'grabbed' ? 'success' : 'info',
      );
    },
  });

  const cancelMut = useMutation({
    mutationFn: (id: number) => cancelGamesDownload(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.('Download cancelled.', 'info');
    },
  });

  const dismissMut = useMutation({
    mutationFn: (id: number) => deleteGamesDownload(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
    },
  });

  const clearFailedMut = useMutation({
    mutationFn: () => clearFailedGamesDownloads(),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(`Cleared ${res.cleared} failed game download(s).`, 'success');
    },
  });

  const pollMut = useMutation({
    mutationFn: () => pollGamesDownloads(),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
    },
  });

  const sweepMut = useMutation({
    mutationFn: () => sweepGamesSeeding(),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `Seeding sweep: ${res.released} released, ${res.seeding} still seeding.`,
        'info',
      );
    },
  });

  const downloads = data?.downloads ?? [];
  const allJobs = data?.jobs ?? [];
  const setJobs = useMemo(() => allJobs.filter((j) => j.job_type === 'set_extraction'), [allJobs]);
  const hashJobs = useMemo(
    () => allJobs.filter((j) => j.job_type === 'hash_verification'),
    [allJobs],
  );

  const tabs: DlHeaderTab[] = [
    { value: 'downloads', label: 'Downloads', badge: counts?.active || null },
    {
      value: 'set_extractions',
      label: 'Set Extractions',
      badge: counts?.set_extractions || null,
    },
    {
      value: 'hash_verification',
      label: 'Hash Verification',
      badge: counts?.verifications_failed || null,
    },
    { value: 'clients', label: 'Clients' },
  ];

  const chips: DlHeaderChip[] = useMemo(() => {
    if (view === 'downloads') {
      return [
        { value: 'all', label: 'All', count: downloads.length },
        {
          value: 'active',
          label: 'Active',
          count: downloads.filter((d) => ACTIVE_STATUSES.has(d.status)).length,
        },
        {
          value: 'completed',
          label: 'Verified',
          count: downloads.filter((d) => d.status === 'completed').length,
        },
        {
          value: 'hash_failed',
          label: 'Hash Failed',
          count: downloads.filter((d) => d.status === 'hash_failed').length,
          bad: true,
        },
        {
          value: 'failed',
          label: 'Failed',
          count: downloads.filter((d) => FAILED_STATUSES.has(d.status)).length,
          bad: true,
        },
      ];
    }
    if (view === 'set_extractions') {
      return [
        { value: 'all', label: 'All', count: setJobs.length },
        {
          value: 'running',
          label: 'Running',
          count: setJobs.filter((j) => j.status === 'running').length,
        },
        {
          value: 'completed',
          label: 'Completed',
          count: setJobs.filter((j) => j.status === 'completed').length,
        },
        {
          value: 'failed',
          label: 'Failed',
          count: setJobs.filter((j) => j.status === 'failed').length,
          bad: true,
        },
      ];
    }
    if (view === 'clients') return [];
    return [
      { value: 'all', label: 'All', count: hashJobs.length },
      {
        value: 'passed',
        label: 'Passed',
        count: hashJobs.filter((j) => j.status === 'passed').length,
      },
      {
        value: 'failed',
        label: 'Failed',
        count: hashJobs.filter((j) => j.status === 'failed').length,
        bad: true,
      },
    ];
  }, [view, downloads, setJobs, hashJobs]);

  const filteredDownloads = useMemo(() => {
    if (filter === 'all') return downloads;
    if (filter === 'active') return downloads.filter((d) => ACTIVE_STATUSES.has(d.status));
    if (filter === 'failed') return downloads.filter((d) => FAILED_STATUSES.has(d.status));
    return downloads.filter((d) => d.status === filter);
  }, [downloads, filter]);

  const filteredSetJobs = useMemo(() => {
    if (filter === 'all') return setJobs;
    return setJobs.filter((j) => j.status === filter);
  }, [setJobs, filter]);

  const filteredHashJobs = useMemo(() => {
    if (filter === 'all') return hashJobs;
    return hashJobs.filter((j) => j.status === filter);
  }, [hashJobs, filter]);

  const live: DlLive | null = useMemo(() => {
    if (!counts || counts.active === 0) return null;
    const activeRows = downloads.filter((d) => ACTIVE_STATUSES.has(d.status));
    const totalSpeed = activeRows.reduce((acc, r) => acc + (r.speed_bps || 0), 0);
    const first = activeRows[0];
    return {
      speedText: totalSpeed > 0 ? formatSpeed(totalSpeed) : '',
      speedBps: totalSpeed,
      downloading: counts.downloading + counts.extracting + counts.verifying,
      done: counts.completed,
      active: counts.active,
      queued: counts.queued,
      failed: counts.failed + counts.hash_failed,
      nowTitle: first?.game_name,
      nowSub: first ? `${first.system.toUpperCase()} · ${sourceLabel(first.source)}` : undefined,
      nowMore: activeRows.length > 1 ? activeRows.length - 1 : 0,
    };
  }, [counts, downloads]);

  const menu: ActionMenuItem[] = [
    { key: 'poll', label: 'Poll active downloads', onSelect: () => pollMut.mutate() },
    { key: 'sweep', label: 'Run seeding sweep', onSelect: () => sweepMut.mutate() },
    {
      key: 'clear-failed',
      label: 'Clear failed downloads',
      onSelect: () => clearFailedMut.mutate(),
      danger: true,
    },
  ];

  const quiet = counts
    ? `No active game downloads. ${counts.verifications_passed} verified${
        counts.verifications_failed ? `, ${counts.verifications_failed} hash failed` : ''
      }.`
    : 'No active game downloads.';

  return (
    <div className="adl-layout" data-gdl-root>
      <div className="adl-main">
        <div className="adl-container">
          <DlHeader
            tabs={tabs}
            view={view}
            onView={(next) => {
              setView(next as GdlView);
              setFilter('all');
            }}
            chips={chips}
            filter={filter}
            onFilter={setFilter}
            historyCount={null}
            onOpenHistory={null}
            menu={menu}
            live={live}
            quiet={quiet}
          />

          <div id="adl-list">
            {view === 'clients' ? (
              <AdlClientsTab />
            ) : query.isPending ? (
              <Skeleton style={{ height: 140, borderRadius: 12 }} />
            ) : query.isError ? (
              <div className="dlc-empty">
                Games downloads require Games setup to be finished first.{' '}
                <Link to="/settings" search={{ media: 'games', tab: 'connections', view: 'games' }}>
                  Finish Games setup
                </Link>
              </div>
            ) : view === 'downloads' ? (
              filteredDownloads.length === 0 ? (
                <div className="dlc-empty">
                  No game downloads here yet. <Link to="/games/wishlist">Open Games Wishlist</Link>{' '}
                  to acquire missing titles.
                </div>
              ) : (
                filteredDownloads.map((row) => (
                  <DownloadCard
                    key={row.id}
                    row={row}
                    onRetry={(id) => retryMut.mutate(id)}
                    onCancel={(id) => cancelMut.mutate(id)}
                    onDismiss={(id) => dismissMut.mutate(id)}
                  />
                ))
              )
            ) : view === 'set_extractions' ? (
              filteredSetJobs.length === 0 ? (
                <div className="dlc-empty">No cartridge set extraction jobs recorded yet.</div>
              ) : (
                filteredSetJobs.map((job) => <JobCard key={job.id} job={job} />)
              )
            ) : filteredHashJobs.length === 0 ? (
              <div className="dlc-empty">No DAT hash-verification results recorded yet.</div>
            ) : (
              filteredHashJobs.map((job) => <JobCard key={job.id} job={job} />)
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

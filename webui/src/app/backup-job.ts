/** A rolling backup can take minutes. Start once and poll the job, even
 * after a temporary network error. Older servers finish in the POST. */
interface BackupResult {
  success?: boolean;
  size_mb?: number;
  error?: string;
}

interface BackupStatus {
  pending?: boolean;
  job_id?: string;
  stage?: string;
  done?: number;
  total?: number;
  result?: BackupResult;
}

const labels: Record<string, string> = {
  check: 'Checking the database',
  copy: 'Copying the database',
  verify: 'Checking the copy',
  transfer: 'Moving the copy to the backup folder',
  confirm: 'Checking the transferred copy',
  rotate: 'Applying retention settings',
  companions: 'Backing up companion databases',
};

export async function runBackup(
  url: '/api/database/backup' | '/api/video/backups',
  report?: (message: string) => void,
): Promise<BackupResult> {
  const response = await fetch(url, { method: 'POST', headers: { Prefer: 'respond-async' } });
  const body = (await response.json()) as BackupResult & BackupStatus;
  if (response.status !== 202 || !body.job_id) return body;
  const statusUrl = `${url}/status/${encodeURIComponent(body.job_id)}`;
  let failures = 0;
  for (;;) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    try {
      const status = await fetch(statusUrl, { cache: 'no-store' });
      if ([401, 403, 404].includes(status.status)) break;
      if (!status.ok) throw new Error('Backup status unavailable');
      const job = (await status.json()) as BackupStatus;
      if (!job.pending && job.result) return job.result;
      if (!job.pending) break;
      failures = 0;
      const stage = labels[job.stage ?? ''] ?? 'Starting backup';
      const percent = job.total ? ` (${Math.floor((100 * (job.done ?? 0)) / job.total)}%)` : '';
      report?.(stage + percent);
    } catch {
      if (++failures >= 3) break;
    }
  }
  return {
    success: false,
    error: 'Could not confirm completion. Check the backup list before retrying.',
  };
}

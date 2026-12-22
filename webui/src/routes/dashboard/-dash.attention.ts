/**
 * What waits on a person, as the dashboard's rows. The counts come in one
 * answer (GET /api/attention), already cut to what this profile may act on.
 */

export interface AttentionPayload {
  /** admins: the review queue is the whole server's */
  review?: { quarantine?: number; unverified?: number };
  imports?: number;
  /** open reports, for whoever answers them */
  issues?: number;
  /** a member's own reports with news they haven't opened */
  replies?: number;
}

export interface AttentionRow {
  key: 'review' | 'imports' | 'issues' | 'replies';
  label: string;
  detail: string;
  href: string;
  action: string;
}

const count = (n: unknown): number =>
  typeof n === 'number' && Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;

const say = (n: number, one: string, many: string) =>
  `${n.toLocaleString()} ${n === 1 ? one : many}`;

export function attentionRows(payload: AttentionPayload | null): AttentionRow[] {
  if (!payload) return [];
  const rows: AttentionRow[] = [];

  const quarantine = count(payload.review?.quarantine);
  const unverified = count(payload.review?.unverified);
  if (quarantine + unverified > 0) {
    rows.push({
      key: 'review',
      label: say(quarantine + unverified, 'download to review', 'downloads to review'),
      detail: [
        quarantine ? `${quarantine.toLocaleString()} in quarantine` : '',
        unverified ? `${unverified.toLocaleString()} not confirmed` : '',
      ]
        .filter(Boolean)
        .join(', '),
      // open the list that has something in it
      href: `/active-downloads?media=music&open=${unverified ? 'review' : 'quarantine'}`,
      action: 'Review downloads',
    });
  }

  const imports = count(payload.imports);
  if (imports) {
    rows.push({
      key: 'imports',
      label: say(imports, 'import is stuck', 'imports are stuck'),
      detail: 'Not matched, or not finished',
      href: '/import?filter=attention',
      action: 'Open Import',
    });
  }

  const issues = count(payload.issues);
  if (issues) {
    rows.push({
      key: 'issues',
      label: say(issues, 'reported problem', 'reported problems'),
      detail: '',
      href: '/issues',
      action: 'Open Issues',
    });
  }

  const replies = count(payload.replies);
  if (replies) {
    rows.push({
      key: 'replies',
      label: say(replies, 'of your reports has news', 'of your reports have news'),
      detail: '',
      href: '/issues',
      action: 'Open Issues',
    });
  }
  return rows;
}

/**
 * What waits on a person, as the dashboard's rows. The counts come in one
 * answer (GET /api/attention), already cut to what this profile may act on.
 */

import { t } from '@/i18n';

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

export function attentionRows(payload: AttentionPayload | null): AttentionRow[] {
  if (!payload) return [];
  const rows: AttentionRow[] = [];

  const quarantine = count(payload.review?.quarantine);
  const unverified = count(payload.review?.unverified);
  if (quarantine + unverified > 0) {
    rows.push({
      key: 'review',
      label: t('dashboard.attention.review', {
        count: quarantine + unverified,
        formatted: (quarantine + unverified).toLocaleString(),
        defaultValue_one: '{{formatted}} download to review',
        defaultValue_other: '{{formatted}} downloads to review',
      }),
      detail: [
        quarantine
          ? t('dashboard.attention.quarantine', {
              defaultValue: '{{formatted}} in quarantine',
              formatted: quarantine.toLocaleString(),
            })
          : '',
        unverified
          ? t('dashboard.attention.unverified', {
              defaultValue: '{{formatted}} not confirmed',
              formatted: unverified.toLocaleString(),
            })
          : '',
      ]
        .filter(Boolean)
        .join(', '),
      // open the list that has something in it
      href: `/active-downloads?media=music&open=${unverified ? 'review' : 'quarantine'}`,
      action: t('dashboard.attention.reviewDownloads', { defaultValue: 'Review downloads' }),
    });
  }

  const imports = count(payload.imports);
  if (imports) {
    rows.push({
      key: 'imports',
      label: t('dashboard.attention.imports', {
        count: imports,
        formatted: imports.toLocaleString(),
        defaultValue_one: '{{formatted}} import is stuck',
        defaultValue_other: '{{formatted}} imports are stuck',
      }),
      detail: t('dashboard.attention.importsDetail', {
        defaultValue: 'Not matched, or not finished',
      }),
      href: '/import?filter=attention',
      action: t('dashboard.attention.openImport', { defaultValue: 'Open Import' }),
    });
  }

  const issues = count(payload.issues);
  if (issues) {
    rows.push({
      key: 'issues',
      label: t('dashboard.attention.issues', {
        count: issues,
        formatted: issues.toLocaleString(),
        defaultValue_one: '{{formatted}} reported problem',
        defaultValue_other: '{{formatted}} reported problems',
      }),
      detail: '',
      href: '/issues',
      action: t('dashboard.attention.openIssues', { defaultValue: 'Open Issues' }),
    });
  }

  const replies = count(payload.replies);
  if (replies) {
    rows.push({
      key: 'replies',
      label: t('dashboard.attention.replies', {
        count: replies,
        formatted: replies.toLocaleString(),
        defaultValue_one: '{{formatted}} of your reports has news',
        defaultValue_other: '{{formatted}} of your reports have news',
      }),
      detail: '',
      href: '/issues',
      action: t('dashboard.attention.openIssues', { defaultValue: 'Open Issues' }),
    });
  }
  return rows;
}

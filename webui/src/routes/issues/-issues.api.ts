import { infiniteQueryOptions, queryOptions, type QueryClient } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';

import type {
  CreateIssuePayload,
  CreateIssueResult,
  IssueCounts,
  IssueCountsResponse,
  IssueDetailResponse,
  IssueListResponse,
  IssuePriority,
  IssueRecord,
  IssuesSearch,
  IssueStatus,
  IssueUpdatePayload,
} from './-issues.types';

// identity is the session now. the old X-Profile-Id header is gone: the
// server ignores it, and sending it only suggested it still mattered.

export const ISSUE_PAGE_SIZE = 50;
export const ISSUES_QUERY_KEY = ['issues'] as const;

export type IssueListFilters = Pick<IssuesSearch, 'status' | 'category' | 'entity'>;

/** whose issues: music's (/api/issues) or the games side's (/api/games/issues) */
export type IssuesSide = 'music' | 'games';
const base = (side: IssuesSide) => (side === 'games' ? 'games/issues' : 'issues');

export async function fetchIssueCounts(side: IssuesSide = 'music'): Promise<IssueCounts> {
  const payload = await readJson<IssueCountsResponse>(apiClient.get(`${base(side)}/counts`));
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('issues.api.loadCountsFailed', { defaultValue: 'Failed to load issue counts' }),
    );
  }
  return payload.counts;
}

export async function fetchIssueList(
  search: IssueListFilters,
  page: { offset?: number; limit?: number } = {},
  side: IssuesSide = 'music',
): Promise<IssueListResponse> {
  const params = new URLSearchParams();
  params.set('limit', String(page.limit ?? ISSUE_PAGE_SIZE));
  if (page.offset) {
    params.set('offset', String(page.offset));
  }
  if (search.status !== 'all') {
    params.set('status', search.status);
  }
  if (search.category !== 'all') {
    params.set('category', search.category);
  }
  if (search.entity) {
    params.set('entity_type', search.entity);
  }

  const payload = await readJson<IssueListResponse>(
    apiClient.get(base(side), { searchParams: params }),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('issues.api.loadIssuesFailed', { defaultValue: 'Failed to load issues' }),
    );
  }
  return payload;
}

export async function fetchIssue(
  issueId: number,
  side: IssuesSide = 'music',
): Promise<IssueRecord> {
  const payload = await readJson<IssueDetailResponse>(apiClient.get(`${base(side)}/${issueId}`));
  if (!payload.success || !payload.issue) {
    throw new Error(
      payload.error || i18nT('issues.api.notFound', { defaultValue: 'Issue not found' }),
    );
  }
  return payload.issue;
}

export async function updateIssue(
  issueId: number,
  updates: IssueUpdatePayload,
  side: IssuesSide = 'music',
): Promise<void> {
  const payload = await readJson<{ success: boolean; error?: string }>(
    apiClient.put(`${base(side)}/${issueId}`, { json: updates }),
  );
  if (!payload.success) {
    throw new Error(
      payload.error || i18nT('issues.api.updateFailed', { defaultValue: 'Failed to update issue' }),
    );
  }
}

export async function addIssueComment(
  issueId: number,
  body: string,
  side: IssuesSide = 'music',
): Promise<number | null> {
  const payload = await readJson<{ success: boolean; id?: number; error?: string }>(
    apiClient.post(`${base(side)}/${issueId}/comments`, { json: { body } }),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('issues.api.replyFailed', { defaultValue: 'Failed to send the reply' }),
    );
  }
  return payload.id ?? null;
}

/**
 * files a report. the server answers one of three ways: a new issue (201),
 * merged into someone else's open report for the same thing (the caller now
 * follows it), or already reported by this same person.
 */
export async function createIssue(
  payload: CreateIssuePayload,
  side: IssuesSide = 'music',
): Promise<CreateIssueResult> {
  const json: Record<string, string> = {
    entity_type: payload.entity_type,
    entity_id: String(payload.entity_id),
    category: payload.category,
    title: payload.title,
    description: payload.description || '',
  };
  // the server ignores priority from members, so only send it when set
  if (payload.priority) {
    json.priority = payload.priority;
  }
  const response = await readJson<{
    success: boolean;
    id?: number;
    merged?: boolean;
    already?: boolean;
    error?: string;
  }>(apiClient.post(base(side), { json }));
  if (!response.success) {
    throw new Error(
      response.error ||
        i18nT('issues.api.submitFailed', { defaultValue: 'Failed to submit issue' }),
    );
  }
  return {
    id: response.id ?? null,
    merged: Boolean(response.merged),
    already: Boolean(response.already),
  };
}

export function createIssueToast(result: CreateIssueResult): {
  message: string;
  type: 'success' | 'info';
} {
  if (result.already) {
    return {
      message: i18nT('issues.api.alreadyReported', {
        defaultValue: "You already reported this. It's still open.",
      }),
      type: 'info',
    };
  }
  if (result.merged) {
    return {
      message: i18nT('issues.api.merged', {
        defaultValue: "Someone already reported this. You'll hear when it's fixed.",
      }),
      type: 'info',
    };
  }
  return {
    message: i18nT('issues.api.reported', { defaultValue: 'Issue reported' }),
    type: 'success',
  };
}

/** admin triage of many at once: one status, one priority, or delete them */
export type IssueBulkChange =
  | { status: IssueStatus }
  | { priority: IssuePriority }
  | { delete: true };

export interface IssueBulkResult {
  done: number;
  failed: number;
}

export async function bulkUpdateIssues(
  ids: number[],
  change: IssueBulkChange,
  side: IssuesSide = 'music',
): Promise<IssueBulkResult> {
  const payload = await readJson<{
    success: boolean;
    done?: number;
    failed?: number;
    error?: string;
  }>(apiClient.post(`${base(side)}/bulk`, { json: { ids, ...change } }));
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('issues.api.bulkFailed', { defaultValue: 'Failed to update the issues' }),
    );
  }
  return { done: payload.done ?? 0, failed: payload.failed ?? 0 };
}

/** the toast after a bulk change: "Resolved 3", and what didn't take */
export function bulkResultToast(
  change: IssueBulkChange,
  result: IssueBulkResult,
): { message: string; type: 'success' | 'warning' } {
  let head: string;
  if ('delete' in change) {
    head = i18nT('issues.bulk.result.deleted', {
      defaultValue: 'Deleted {{count}}',
      count: result.done,
    });
  } else if ('priority' in change) {
    head =
      change.priority === 'high'
        ? i18nT('issues.bulk.result.setPriorityHigh', {
            defaultValue: 'Set high priority on {{count}}',
            count: result.done,
          })
        : change.priority === 'low'
          ? i18nT('issues.bulk.result.setPriorityLow', {
              defaultValue: 'Set low priority on {{count}}',
              count: result.done,
            })
          : i18nT('issues.bulk.result.setPriorityNormal', {
              defaultValue: 'Set normal priority on {{count}}',
              count: result.done,
            });
  } else if (change.status === 'resolved') {
    head = i18nT('issues.bulk.result.resolved', {
      defaultValue: 'Resolved {{count}}',
      count: result.done,
    });
  } else if (change.status === 'dismissed') {
    head = i18nT('issues.bulk.result.dismissed', {
      defaultValue: 'Closed {{count}}',
      count: result.done,
    });
  } else if (change.status === 'in_progress') {
    head = i18nT('issues.bulk.result.started', {
      defaultValue: 'Started {{count}}',
      count: result.done,
    });
  } else {
    head = i18nT('issues.bulk.result.reopened', {
      defaultValue: 'Reopened {{count}}',
      count: result.done,
    });
  }
  if (!result.failed) return { message: head, type: 'success' };
  return {
    message: `${head}${i18nT('issues.bulk.result.failedTail', {
      defaultValue: ", {{count}} didn't change",
      count: result.failed,
    })}`,
    type: 'warning',
  };
}

export async function deleteIssue(issueId: number, side: IssuesSide = 'music'): Promise<void> {
  const payload = await readJson<{ success: boolean; error?: string }>(
    apiClient.delete(`${base(side)}/${issueId}`),
  );
  if (!payload.success) {
    throw new Error(
      payload.error || i18nT('issues.api.deleteFailed', { defaultValue: 'Failed to delete issue' }),
    );
  }
}

// profileId stays in the keys so a profile switch never shows the last
// profile's cached rows, even though the request no longer carries it.

export function issueCountsQueryOptions(profileId: number, side: IssuesSide = 'music') {
  return queryOptions({
    queryKey: [...ISSUES_QUERY_KEY, side, 'counts', profileId],
    queryFn: () => fetchIssueCounts(side),
  });
}

export function issueListQueryOptions(
  profileId: number,
  search: IssueListFilters,
  side: IssuesSide = 'music',
) {
  return infiniteQueryOptions({
    queryKey: [
      ...ISSUES_QUERY_KEY,
      side,
      'list',
      profileId,
      search.status,
      search.category,
      search.entity ?? 'all',
    ],
    queryFn: ({ pageParam }) => fetchIssueList(search, { offset: pageParam }, side),
    initialPageParam: 0,
    getNextPageParam: (lastPage, pages) => nextIssueOffset(lastPage, pages),
  });
}

/** where the next page starts, or undefined when everything is loaded */
export function nextIssueOffset(
  lastPage: IssueListResponse,
  pages: IssueListResponse[],
): number | undefined {
  const loaded = pages.reduce((sum, page) => sum + (page.issues?.length ?? 0), 0);
  // a short page means the end, whatever total says (video's total ignores
  // the category filter)
  if ((lastPage.issues?.length ?? 0) < ISSUE_PAGE_SIZE) return undefined;
  if (typeof lastPage.total === 'number' && loaded >= lastPage.total) return undefined;
  return loaded;
}

export function issueDetailQueryOptions(
  profileId: number,
  issueId: number,
  side: IssuesSide = 'music',
) {
  return queryOptions({
    queryKey: [...ISSUES_QUERY_KEY, side, 'detail', profileId, issueId],
    queryFn: () => fetchIssue(issueId, side),
    enabled: issueId > 0,
  });
}

export function invalidateIssuesQueries(queryClient: QueryClient) {
  return queryClient.invalidateQueries({ queryKey: ISSUES_QUERY_KEY });
}

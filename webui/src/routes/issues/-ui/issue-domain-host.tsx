import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Suspense, lazy, useCallback, useEffect, useState } from 'react';

import { Show } from '@/components/primitives';
import { useProfile } from '@/platform/shell/route-controllers';

import type { IssueCounts, IssueReportPayload } from '../-issues.types';

import { issueCountsQueryOptions, invalidateIssuesQueries } from '../-issues.api';

const ReportIssueModal = lazy(() =>
  import('./report-issue-modal').then((m) => ({ default: m.ReportIssueModal })),
);

/** the badge poll. window focus refetch is off app-wide, so this is what keeps it honest. */
export const ISSUE_BADGE_REFRESH_MS = 60_000;

/**
 * fired by the shell when the server pushes a 'profile:notify' socket event
 * to this profile. core.js owns the socket, so it only has to re-dispatch.
 */
export const PROFILE_NOTIFY_EVENT = 'soulsync:profile-notify';

export function IssueDomainHost() {
  const queryClient = useQueryClient();
  const profile = useProfile();
  const [reportPayload, setReportPayload] = useState<IssueReportPayload | null>(null);
  const profileId = profile.profileId;
  const isAdmin = profile.isAdmin;
  const refreshIssues = useCallback(() => {
    void invalidateIssuesQueries(queryClient);
  }, [queryClient]);

  const countsQuery = useQuery({
    ...issueCountsQueryOptions(profileId),
    refetchInterval: ISSUE_BADGE_REFRESH_MS,
  });

  useEffect(() => {
    if (countsQuery.data) {
      updateBadge(issueBadgeCount(countsQuery.data, isAdmin), issueNavHasWork(countsQuery.data));
    }
  }, [countsQuery.data, isAdmin]);

  // a change on one of our issues lands as a push: refresh the badge, the
  // list and any open thread straight away instead of waiting for the poll
  useEffect(() => {
    const onNotify = (event: Event) => {
      const link = (event as CustomEvent<{ link?: string }>).detail?.link;
      if (!link || link === 'issues') refreshIssues();
    };
    window.addEventListener(PROFILE_NOTIFY_EVENT, onNotify);
    return () => window.removeEventListener(PROFILE_NOTIFY_EVENT, onNotify);
  }, [refreshIssues]);

  useEffect(() => {
    window.SoulSyncIssueDomain = {
      openReportIssue(payload) {
        setReportPayload(payload);
      },
      closeReportIssue() {
        setReportPayload(null);
      },
      refresh: refreshIssues,
    };

    return () => {
      if (window.SoulSyncIssueDomain?.openReportIssue) {
        window.SoulSyncIssueDomain = undefined;
      }
    };
  }, [queryClient]);

  return (
    <Show when={reportPayload}>
      {(payload) => (
        <Suspense fallback={null}>
          <ReportIssueModal
            key={`${payload.entityType}:${payload.entityId}`}
            payload={payload}
            profileId={profileId}
            isAdmin={isAdmin}
            onClose={() => setReportPayload(null)}
            onSubmitted={() => {
              setReportPayload(null);
              refreshIssues();
            }}
          />
        </Suspense>
      )}
    </Show>
  );
}

/** admins see what's open; members see their own reports with news */
export function issueBadgeCount(counts: IssueCounts, isAdmin: boolean): number {
  return isAdmin ? counts.open || 0 : counts.updates || 0;
}

/** nothing open and no news = the nav button hides */
export function issueNavHasWork(counts: IssueCounts): boolean {
  return (counts.open || 0) + (counts.in_progress || 0) + (counts.updates || 0) > 0;
}

function updateBadge(count: number, hasWork: boolean) {
  const badge = document.getElementById('issues-nav-badge');
  if (!badge) return;
  badge.textContent = String(count || 0);
  badge.classList.toggle('hidden', !count);
  badge.closest('.nav-button')?.classList.toggle('nav-idle', !hasWork);
}

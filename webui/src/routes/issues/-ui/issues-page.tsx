import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useEffect, useMemo, useRef, useState } from 'react';

import { Select, TextInput } from '@/components/form';
import { PageFrame, PageHeader } from '@/components/page-header';
import { EmptyState, Show, Spinner } from '@/components/primitives';
import { t as i18nT, useTranslation } from '@/i18n';
import { useProfile, useReactPageShell } from '@/platform/shell/route-controllers';

import type {
  IssueCounts,
  IssueEntityType,
  IssuePriority,
  IssueRecord,
  IssuesSearch,
} from '../-issues.types';

import {
  bulkResultToast,
  bulkUpdateIssues,
  type IssueBulkChange,
  type IssuesSide,
  type IssueListFilters,
  issueCountsQueryOptions,
  issueListQueryOptions,
  invalidateIssuesQueries,
} from '../-issues.api';
import {
  formatIssueAgo,
  formatIssueDate,
  getEntityDetails,
  getEntityLabel,
  getEntityName,
  getIssueArtwork,
  getPriorityClassName,
  ISSUE_CATEGORY_META,
  ISSUE_PRIORITY_META,
  ISSUE_PRIORITY_TITLES,
  ISSUE_STATUS_META,
  getIssueCategoryMeta,
  getIssueStatusMeta,
  issueMatchesText,
  parseSnapshot,
} from '../-issues.helpers';
import {
  IssuesSideContext,
  issuesPath,
  sideEntities,
  useIssuesRoute,
  useIssuesSide,
} from '../-issues.side';
import {
  ISSUE_CATEGORY_VALUES,
  ISSUE_PRIORITY_VALUES,
  ISSUE_SEARCH_STATUS_VALUES,
} from '../-issues.types';
import { IssueDetailModal } from './issue-detail-modal';
import statusStyles from './issue-status.module.css';
import styles from './issues-page.module.css';

/** the issues board: music's at /issues, the games side's at /games/issues */
export function IssuesPage({ side = 'music' }: { side?: IssuesSide } = {}) {
  return (
    <IssuesSideContext.Provider value={side}>
      <IssuesPageBody />
    </IssuesSideContext.Provider>
  );
}

function IssuesPageBody() {
  const { side, params, setSearch } = useIssuesRoute();
  // the games side's pages sit under its own chrome (the /games route)
  useReactPageShell(side === 'games' ? 'games' : 'issues');
  const queryClient = useQueryClient();

  const clearIssueSelection = () => {
    setSearch((prev) => ({ ...prev, issueId: undefined }));
  };

  const handleMutationSuccess = () => {
    clearIssueSelection();
    void invalidateIssuesQueries(queryClient);
  };

  return (
    <>
      <IssueBoard />
      <IssueDetailModal
        issueId={params.issueId}
        onClose={clearIssueSelection}
        onMutationSuccess={handleMutationSuccess}
      />
    </>
  );
}

type IssueScope = 'everyone' | 'mine';

function IssueBoard() {
  const { isAdmin, profileId } = useProfile();
  const { t } = useTranslation();
  const { side, params, setSearch } = useIssuesRoute();
  // text search and the admin's mine/everyone toggle filter the loaded rows;
  // the server has no param for either, and a page of 50 is cheap to scan
  const [text, setText] = useState('');
  const [scope, setScope] = useState<IssueScope>('everyone');

  const countsQuery = useQuery({
    ...issueCountsQueryOptions(profileId, side),
  });
  const issuesQuery = useInfiniteQuery({
    ...issueListQueryOptions(profileId, params, side),
  });
  const loaded = useMemo(
    () => issuesQuery.data?.pages.flatMap((page) => page.issues ?? []) ?? [],
    [issuesQuery.data],
  );
  const total = issuesQuery.data?.pages[0]?.total ?? loaded.length;
  const visible = useMemo(
    () =>
      loaded.filter(
        (issue) =>
          (scope === 'everyone' || issue.profile_id === profileId) && issueMatchesText(issue, text),
      ),
    [loaded, scope, profileId, text],
  );
  const narrowed = Boolean(text.trim()) || scope === 'mine';

  // admin bulk triage: ticked rows, always a subset of what's on screen
  const [picked, setPicked] = useState<ReadonlySet<number>>(() => new Set());
  // a new filter starts a new selection. same set back when nothing is
  // ticked, so this never costs a render (the list rebuilds on each one)
  useEffect(() => {
    setPicked((current) => (current.size ? new Set() : current));
  }, [params.status, params.category, params.entity, text, scope]);
  const selectedIds = useMemo(
    () => visible.filter((issue) => picked.has(issue.id)).map((issue) => issue.id),
    [visible, picked],
  );
  const togglePicked = (id: number) =>
    setPicked((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const onFiltersChange = (filters: Partial<IssueListFilters>) => {
    setSearch((prev) => ({ ...prev, ...filters }));
  };

  return (
    <PageFrame data-testid="issues-board">
      <IssueBoardHeader
        side={side}
        isAdmin={isAdmin}
        category={params.category}
        status={params.status}
        onFiltersChange={onFiltersChange}
      />
      <div className={styles.issuesRefine}>
        <TextInput
          id="issues-filter-text"
          aria-label={t('issues.page.searchLabel', { defaultValue: 'Search issues' })}
          type="search"
          placeholder={t('issues.page.searchPlaceholder', {
            defaultValue: 'Search titles, items, people…',
          })}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        <Show when={sideEntities(side).length > 1}>
          <Select
            id="issues-filter-entity"
            aria-label={t('issues.page.itemTypeLabel', { defaultValue: 'Item type' })}
            value={params.entity ?? 'all'}
            onChange={(event) => {
              const entity = event.target.value as IssueEntityType | 'all';
              onFiltersChange({ entity: entity === 'all' ? undefined : entity });
            }}
          >
            <option value="all">{t('issues.page.allItems', { defaultValue: 'All items' })}</option>
            {sideEntities(side).map((entity) => (
              <option key={entity} value={entity}>
                {entityFilterLabel(entity)}
              </option>
            ))}
          </Select>
        </Show>
        <Show when={isAdmin}>
          <div
            className={styles.issuesScope}
            role="group"
            aria-label={t('issues.page.whoseIssues', { defaultValue: 'Whose issues' })}
          >
            {(['everyone', 'mine'] as const).map((option) => (
              <button
                key={option}
                type="button"
                className={styles.issuesScopeButton}
                aria-pressed={scope === option}
                onClick={() => setScope(option)}
              >
                {option === 'everyone'
                  ? t('issues.page.scopeEveryone', { defaultValue: 'Everyone' })
                  : t('issues.page.scopeMine', { defaultValue: 'Mine' })}
              </button>
            ))}
          </div>
        </Show>
      </div>
      <IssueBoardStats counts={countsQuery.data ?? EMPTY_ISSUE_COUNTS} />
      <IssueBoardList
        filtered={
          params.status !== 'open' ||
          params.category !== 'all' ||
          Boolean(params.entity) ||
          narrowed
        }
        issues={visible}
        issuesError={issuesQuery.error}
        issuesLoading={issuesQuery.isLoading}
        profileId={profileId}
        showReporterName={isAdmin}
        selectable={isAdmin}
        picked={picked}
        onTogglePicked={togglePicked}
      />
      <Show when={isAdmin && selectedIds.length > 0}>
        <IssueBulkBar
          ids={selectedIds}
          total={visible.length}
          onSelectAll={() => setPicked(new Set(visible.map((issue) => issue.id)))}
          onClear={() => setPicked(new Set())}
        />
      </Show>
      <Show when={issuesQuery.hasNextPage}>
        <div className={styles.issuesMore}>
          <span className={styles.issuesMoreCount}>
            {t('issues.page.showing', {
              defaultValue: 'Showing {{loaded}} of {{total}}',
              loaded: loaded.length,
              total,
            })}
          </span>
          <button
            type="button"
            className={styles.issuesMoreButton}
            disabled={issuesQuery.isFetchingNextPage}
            onClick={() => void issuesQuery.fetchNextPage()}
          >
            {issuesQuery.isFetchingNextPage
              ? t('issues.page.loadingMore', { defaultValue: 'Loading…' })
              : t('issues.page.loadMore', { defaultValue: 'Load more' })}
          </button>
        </div>
      </Show>
    </PageFrame>
  );
}

/**
 * the slim bar that shows up once rows are ticked: resolve, close, priority,
 * delete. one call to /bulk, then counts and list refresh together.
 */
function IssueBulkBar({
  ids,
  total,
  onSelectAll,
  onClear,
}: {
  ids: number[];
  total: number;
  onSelectAll: () => void;
  onClear: () => void;
}) {
  const queryClient = useQueryClient();
  const { t } = useTranslation();
  const { side } = useIssuesRoute();
  const [priorityOpen, setPriorityOpen] = useState(false);
  const priorityRef = useRef<HTMLDivElement | null>(null);

  const mutation = useMutation({
    mutationFn: (change: IssueBulkChange) => bulkUpdateIssues(ids, change, side),
    onSuccess: (result, change) => {
      const toast = bulkResultToast(change, result);
      window.showToast?.(toast.message, toast.type);
      onClear();
      void invalidateIssuesQueries(queryClient);
    },
    onError: (error) => {
      window.showToast?.(
        error instanceof Error
          ? error.message
          : t('issues.common.somethingWentWrong', { defaultValue: 'Something went wrong' }),
        'error',
      );
    },
  });

  useEffect(() => {
    if (!priorityOpen) return;
    const onDown = (event: MouseEvent) => {
      if (!priorityRef.current?.contains(event.target as Node)) setPriorityOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setPriorityOpen(false);
    };
    document.addEventListener('mousedown', onDown, true);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('mousedown', onDown, true);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [priorityOpen]);

  const remove = async () => {
    const ok = await window.showConfirmDialog?.({
      title:
        ids.length === 1
          ? t('issues.bulk.deleteTitleOne', { defaultValue: 'Delete this issue?' })
          : t('issues.bulk.deleteTitleMany', {
              defaultValue: 'Delete {{count}} issues?',
              count: ids.length,
            }),
      message: t('issues.bulk.deleteMessage', {
        defaultValue: 'The reports and their threads are removed for good.',
      }),
      confirmText: t('issues.common.delete', { defaultValue: 'Delete' }),
      cancelText: t('issues.common.cancel', { defaultValue: 'Cancel' }),
      destructive: true,
    });
    if (ok) mutation.mutate({ delete: true });
  };

  const busy = mutation.isPending;
  return (
    <div
      className={styles.bulkBar}
      role="toolbar"
      aria-label={t('issues.bulk.toolbarLabel', { defaultValue: 'Selected issues' })}
    >
      <span className={styles.bulkCount} aria-live="polite">
        {t('issues.bulk.selected', { defaultValue: '{{count}} selected', count: ids.length })}
      </span>
      <Show when={ids.length < total}>
        <button type="button" className={styles.bulkQuiet} onClick={onSelectAll}>
          {t('issues.bulk.selectAll', { defaultValue: 'Select all {{total}}', total })}
        </button>
      </Show>
      <span className={styles.bulkSpacer} />
      <button
        type="button"
        className={styles.bulkButton}
        disabled={busy}
        onClick={() => mutation.mutate({ status: 'resolved' })}
      >
        {t('issues.bulk.resolve', { defaultValue: 'Resolve' })}
      </button>
      <button
        type="button"
        className={styles.bulkButton}
        disabled={busy}
        title={t('issues.bulk.closeTitle', { defaultValue: 'Close without a change' })}
        onClick={() => mutation.mutate({ status: 'dismissed' })}
      >
        {t('issues.bulk.close', { defaultValue: 'Close' })}
      </button>
      <div className={styles.bulkMenuRoot} ref={priorityRef}>
        <button
          type="button"
          className={styles.bulkButton}
          disabled={busy}
          aria-haspopup="menu"
          aria-expanded={priorityOpen}
          onClick={() => setPriorityOpen((open) => !open)}
        >
          {t('issues.bulk.priority', { defaultValue: 'Priority ▾' })}
        </button>
        {priorityOpen ? (
          <div
            className={styles.bulkMenu}
            role="menu"
            aria-label={t('issues.common.priority', { defaultValue: 'Priority' })}
          >
            {ISSUE_PRIORITY_VALUES.map((priority, index) => (
              <button
                key={priority}
                autoFocus={index === 0}
                type="button"
                role="menuitem"
                className={styles.bulkMenuItem}
                onClick={() => {
                  setPriorityOpen(false);
                  mutation.mutate({ priority });
                }}
              >
                {ISSUE_PRIORITY_META[priority].label}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      <button
        type="button"
        className={`${styles.bulkButton} ${styles.bulkDanger}`}
        disabled={busy}
        onClick={() => void remove()}
      >
        {t('issues.common.delete', { defaultValue: 'Delete' })}
      </button>
      <button
        type="button"
        className={styles.bulkClose}
        aria-label={t('issues.bulk.clearSelection', { defaultValue: 'Clear selection' })}
        onClick={onClear}
      >
        ×
      </button>
    </div>
  );
}

function entityFilterLabel(entity: IssueEntityType): string {
  if (entity === 'track') {
    return i18nT('issues.page.filterTracks', { defaultValue: 'Tracks' });
  }
  if (entity === 'album') {
    return i18nT('issues.page.filterAlbums', { defaultValue: 'Albums' });
  }
  if (entity === 'artist') {
    return i18nT('issues.page.filterArtists', { defaultValue: 'Artists' });
  }
  return i18nT('issues.page.filterGames', { defaultValue: 'Games' });
}

function IssueBoardHeader({
  side,
  category,
  isAdmin,
  status,
  onFiltersChange,
}: {
  side: IssuesSide;
  category: IssuesSearch['category'];
  isAdmin: boolean;
  status: IssuesSearch['status'];
  onFiltersChange: (filters: Partial<IssueListFilters>) => void;
}) {
  const { t } = useTranslation();
  return (
    <PageHeader
      id="issues-header"
      title={
        side === 'games'
          ? t('issues.page.titleGames', { defaultValue: 'Game Issues' })
          : t('issues.page.title', { defaultValue: 'Issues' })
      }
      subtitle={
        side === 'games'
          ? isAdmin
            ? t('issues.page.subtitleGamesAdmin', {
                defaultValue: 'Problems people reported with games',
              })
            : t('issues.page.subtitleGamesMember', {
                defaultValue: 'Problems you reported with games',
              })
          : // Named against Library Maintenance on purpose. These two look like the
            // same page and are not: nothing here is ever written by a scan, every
            // row is a person reporting something (api/issues.py is the only writer).
            // "Isn't this what Library Maintenance shows as well?" (#1210)
            isAdmin
            ? t('issues.page.subtitleAdmin', {
                defaultValue:
                  'Problems people reported by hand — automated scans live in Library Maintenance',
              })
            : t('issues.page.subtitleMember', {
                defaultValue: 'Problems you reported — automated scans live in Library Maintenance',
              })
      }
      actions={
        <div className={styles.issuesFilters} id="issues-filters">
          <Select
            id="issues-filter-status"
            aria-label={t('issues.page.statusLabel', { defaultValue: 'Status' })}
            value={status}
            onChange={(event) =>
              onFiltersChange({ status: event.target.value as IssuesSearch['status'] })
            }
          >
            {ISSUE_SEARCH_STATUS_VALUES.map((option) => (
              <option key={option} value={option}>
                {getIssueStatusFilterLabel(option)}
              </option>
            ))}
          </Select>
          <Select
            id="issues-filter-category"
            aria-label={t('issues.page.categoryLabel', { defaultValue: 'Category' })}
            value={category}
            onChange={(event) =>
              onFiltersChange({ category: event.target.value as IssuesSearch['category'] })
            }
          >
            <option value="all">
              {t('issues.page.allCategories', { defaultValue: 'All Categories' })}
            </option>
            {issueCategoryFilterGroups()
              .filter((group) => group.side === side)
              .map((group) => (
                <optgroup key={group.label} label={group.label}>
                  {getIssueCategoryFilterOptions(group).map((option) => (
                    <option key={option} value={option}>
                      {ISSUE_CATEGORY_META[option].label}
                    </option>
                  ))}
                </optgroup>
              ))}
          </Select>
        </div>
      }
    />
  );
}

function IssueBoardStats({ counts }: { counts: IssueCounts }) {
  const { t } = useTranslation();
  return (
    <div className={styles.issuesStats} id="issues-stats" data-testid="issue-counts">
      <IssueStatCard
        className={styles.issuesStatOpen}
        label={t('issues.stats.open', { defaultValue: 'Open' })}
        value={counts.open}
      />
      <IssueStatCard
        className={styles.issuesStatProgress}
        label={t('issues.stats.inProgress', { defaultValue: 'In Progress' })}
        value={counts.in_progress}
      />
      <IssueStatCard
        className={styles.issuesStatResolved}
        label={t('issues.stats.resolved', { defaultValue: 'Resolved' })}
        value={counts.resolved}
      />
      <IssueStatCard
        className={styles.issuesStatDismissed}
        label={t('issues.stats.dismissed', { defaultValue: 'Dismissed' })}
        value={counts.dismissed}
      />
      <IssueStatCard
        className={styles.issuesStatTotal}
        label={t('issues.stats.total', { defaultValue: 'Total' })}
        value={counts.total}
      />
    </div>
  );

  function IssueStatCard({
    className,
    label,
    value,
  }: {
    className: string;
    label: string;
    value: number;
  }) {
    return (
      <div className={`${styles.issuesStatCard} ${className}`}>
        <div className={styles.issuesStatNumber}>{value}</div>
        <div className={styles.issuesStatLabel}>{label}</div>
      </div>
    );
  }
}

function IssueBoardList({
  filtered,
  issues,
  issuesError,
  issuesLoading,
  profileId,
  showReporterName,
  selectable,
  picked,
  onTogglePicked,
}: {
  filtered: boolean;
  issues: IssueRecord[];
  issuesError: unknown;
  issuesLoading: boolean;
  profileId: number;
  showReporterName: boolean;
  selectable: boolean;
  picked: ReadonlySet<number>;
  onTogglePicked: (id: number) => void;
}) {
  const { t } = useTranslation();
  const selecting = selectable && issues.some((issue) => picked.has(issue.id));
  return (
    <div
      className={`${styles.issuesList} ${selecting ? styles.issuesListSelecting : ''}`}
      id="issues-list"
      data-testid="issue-list"
    >
      <IssueBoardListContent />
    </div>
  );

  function IssueBoardListContent() {
    if (issuesLoading) {
      return (
        <div className={styles.issuesLoading}>
          <Spinner size={20} tone="soft" />
          {t('issues.page.loadingIssues', { defaultValue: 'Loading issues...' })}
        </div>
      );
    }

    if (issuesError) {
      return (
        <EmptyState
          title={t('issues.page.loadFailed', { defaultValue: 'Failed to load issues' })}
          description={
            issuesError instanceof Error
              ? issuesError.message
              : t('issues.common.unknownError', { defaultValue: 'Unknown error' })
          }
        />
      );
    }

    if (issues.length === 0) {
      return (
        <EmptyState
          icon="🔍"
          title={t('issues.page.emptyTitle', { defaultValue: 'No issues found' })}
          description={
            filtered
              ? t('issues.page.emptyFiltered', { defaultValue: 'Try adjusting your filters' })
              : t('issues.page.emptyNone', { defaultValue: 'No issues have been reported yet' })
          }
        />
      );
    }

    return issues.map((issue) => (
      <div
        key={issue.id}
        className={`${styles.issueRow} ${picked.has(issue.id) ? styles.issueRowPicked : ''}`}
      >
        <Show when={selectable}>
          <input
            type="checkbox"
            className={styles.issueRowCheck}
            aria-label={t('issues.page.selectRow', {
              defaultValue: 'Select {{title}}',
              title: issue.title,
            })}
            checked={picked.has(issue.id)}
            onChange={() => onTogglePicked(issue.id)}
          />
        </Show>
        <IssueBoardCard
          issue={issue}
          showReporterName={showReporterName}
          unread={Boolean(issue.reporter_unread) && issue.profile_id === profileId}
        />
      </div>
    ));
  }
}

function IssueBoardCard({
  issue,
  showReporterName,
  unread,
}: {
  issue: IssueRecord;
  showReporterName: boolean;
  /** the reporter has news on this one they haven't opened */
  unread: boolean;
}) {
  const { t } = useTranslation();
  const snapshot = parseSnapshot(issue.snapshot_data);
  const artwork = getIssueArtwork(snapshot);
  const entityName = getEntityName(issue, snapshot);
  const side = useIssuesSide();
  const details = getEntityDetails(issue, snapshot);
  const statusMeta = getIssueStatusMeta(issue.status) || ISSUE_STATUS_META.open;
  const catMeta = getIssueCategoryMeta(issue.category) || ISSUE_CATEGORY_META.other;
  const priorityClass = getIssuePriorityClassName(getPriorityClassName(issue.priority));
  const statusClassName = getIssueStatusClassName(issue.status);
  const createdDate = formatIssueAgo(issue.created_at);

  return (
    <Link
      className={styles.issueCard}
      data-testid={`issue-card-${issue.id}`}
      to={issuesPath(side)}
      search={(prev: Record<string, unknown>) => ({ ...prev, issueId: issue.id }) as never}
    >
      <div className={styles.issueCardLeft}>
        {artwork ? (
          <img className={styles.issueCardThumb} src={artwork} alt="" />
        ) : (
          <div className={styles.issueCardThumbPlaceholder}>{catMeta.icon}</div>
        )}
      </div>
      <div className={styles.issueCardCenter}>
        <div className={styles.issueCardTitleRow}>
          <span className={styles.issueCardCategoryIcon} title={catMeta.label}>
            {catMeta.icon}
          </span>
          <span className={styles.issueCardTitle}>{issue.title}</span>
          <Show when={unread}>
            <span
              className={styles.issueCardUnread}
              title={t('issues.card.newTitle', { defaultValue: 'New reply or status change' })}
            >
              {t('issues.card.new', { defaultValue: 'New' })}
            </span>
          </Show>
        </div>
        <div className={styles.issueCardEntity}>
          <span className={styles.issueCardEntityType}>{getEntityLabel(issue.entity_type)}</span>
          <span className={styles.issueCardEntityName}>{entityName}</span>
          <Show when={details.length}>
            <span className={styles.issueCardMetaLine}>{details.join(' - ')}</span>
          </Show>
        </div>
        <Show when={issue.description}>
          <div className={styles.issueCardDescription}>{issue.description}</div>
        </Show>
        <div className={styles.issueCardFooter}>
          <span className={styles.issueCardDate} title={formatIssueDate(issue.created_at)}>
            {createdDate}
          </span>
          <Show when={showReporterName && issue.reporter_name}>
            <span className={styles.issueCardProfile}>
              {t('issues.card.by', {
                defaultValue: 'by {{name}}',
                name: issue.reporter_name,
              })}
            </span>
          </Show>
        </div>
      </div>
      <div className={styles.issueCardRight}>
        <span className={`${statusStyles.issueStatusBadge} ${statusClassName}`}>
          {statusMeta.label}
        </span>
        <span
          className={`${statusStyles.issuePriorityDot} ${priorityClass}`}
          title={ISSUE_PRIORITY_TITLES[getPriorityClassName(issue.priority)].label}
        />
      </div>
    </Link>
  );
}

const EMPTY_ISSUE_COUNTS: IssueCounts = {
  open: 0,
  in_progress: 0,
  resolved: 0,
  dismissed: 0,
  total: 0,
};

const ISSUE_STATUS_CLASS_NAMES: Record<IssueRecord['status'], string> = {
  open: statusStyles.issueStatusOpen,
  in_progress: statusStyles.issueStatusProgress,
  resolved: statusStyles.issueStatusResolved,
  dismissed: statusStyles.issueStatusDismissed,
};

const ISSUE_PRIORITY_CLASS_NAMES: Record<IssuePriority, string> = {
  high: statusStyles.issuePriorityHigh,
  low: statusStyles.issuePriorityLow,
  normal: statusStyles.issuePriorityNormal,
};

function getIssueStatusFilterLabel(status: string): string {
  if (status === 'all') {
    return i18nT('issues.filters.allStatuses', { defaultValue: 'All Statuses' });
  }
  if (status === 'open') {
    return i18nT('issues.filters.open', { defaultValue: 'Open' });
  }
  if (status === 'in_progress') {
    return i18nT('issues.filters.inProgress', { defaultValue: 'In Progress' });
  }
  if (status === 'resolved') {
    return i18nT('issues.filters.resolved', { defaultValue: 'Resolved' });
  }
  if (status === 'dismissed') {
    return i18nT('issues.filters.dismissed', { defaultValue: 'Dismissed' });
  }
  return getIssueStatusMeta(status)?.label || status.replace(/_/g, ' ');
}

function getIssueStatusClassName(status: IssueRecord['status']): string {
  return ISSUE_STATUS_CLASS_NAMES[status] || statusStyles.issueStatusOpen;
}

function getIssuePriorityClassName(priority: IssuePriority): string {
  return ISSUE_PRIORITY_CLASS_NAMES[priority] || statusStyles.issuePriorityNormal;
}

type Applies = Array<'track' | 'album' | 'artist' | 'game'>;
const musicOnly = (applies: Applies) => applies.filter((a) => a !== 'game');

interface IssueCategoryFilterGroup {
  side: IssuesSide;
  label: string;
  matches: (applies: Applies) => boolean;
}

function issueCategoryFilterGroups(): IssueCategoryFilterGroup[] {
  return [
    {
      side: 'music',
      label: i18nT('issues.categoryGroups.tracks', { defaultValue: 'Track Issues' }),
      matches: (applies: Applies) =>
        musicOnly(applies).length === 1 && musicOnly(applies).includes('track'),
    },
    {
      side: 'music',
      label: i18nT('issues.categoryGroups.albums', { defaultValue: 'Album Issues' }),
      matches: (applies: Applies) =>
        musicOnly(applies).length === 1 && musicOnly(applies).includes('album'),
    },
    {
      side: 'music',
      label: i18nT('issues.categoryGroups.several', { defaultValue: 'Several' }),
      matches: (applies: Applies) => musicOnly(applies).length > 1,
    },
    {
      side: 'games',
      label: i18nT('issues.categoryGroups.games', { defaultValue: 'Game Issues' }),
      matches: (applies: Applies) => applies.includes('game'),
    },
  ];
}

function getIssueCategoryFilterOptions(group: IssueCategoryFilterGroup) {
  return ISSUE_CATEGORY_VALUES.filter((category) =>
    group.matches(ISSUE_CATEGORY_META[category].applies),
  );
}

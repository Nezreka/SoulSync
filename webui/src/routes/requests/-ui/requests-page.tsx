import { Menu } from '@base-ui/react/menu';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearch } from '@tanstack/react-router';
import clsx from 'clsx';
import { useEffect, useMemo, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { Button, FormField, TextArea } from '@/components/form';
import { refusalMessage, useRequestRights } from '@/platform/shell/my-permissions';
import { useProfile, useReactPageShell } from '@/platform/shell/route-controllers';

import type {
  AcquisitionKind,
  AcquisitionMode,
  AcquisitionModes,
  AwaitingMedia,
  RequestItem,
  RequestTab,
} from '../-requests.types';

import {
  AWAITING_QUERY_KEY,
  approveAllMusicRequests,
  approveMediaRequest,
  approveMusicRequest,
  approveMusicVideoRequest,
  declineMediaRequest,
  declineMusicRequest,
  declineMusicVideoRequest,
  deleteMediaRequest,
  deleteMusicRequest,
  deleteMusicVideoRequest,
  fetchAwaitingQueue,
  invalidateMusicRequests,
  markMediaRequestPicked,
  markMusicRequestsSeen,
  musicRequestsQueryOptions,
  normalizeModes,
  releaseMediaRequestToAuto,
  releaseMusicRequestToAuto,
  releaseVideoRequestToAuto,
  saveAcquisitionModes,
  withdrawMediaRequest,
  withdrawMusicRequest,
  withdrawMusicVideoRequest,
} from '../-requests.api';
import {
  REQUEST_TABS,
  type RequestFilters,
  type RequestItemKind,
  type RequestSortKey,
  applyFiltersAndSort,
  buildRequestItems,
  canAnswer,
  countForTab,
  emptyText,
  exactTime,
  filterRequestItems,
  itemHistoryEvents,
  itemImage,
  itemKey,
  itemKind,
  itemLastModifiedAt,
  itemMeta,
  itemOwner,
  itemQualityProfile,
  itemRequestedAt,
  itemRequesterName,
  itemSourceLabel,
  itemTargetLibrary,
  itemTitle,
  itemTracks,
  kindLabel,
  parseServerTime,
  quotaLine,
  relativeTime,
  showPickTab,
  statusText,
  subLine,
  tabLabel,
  whoAsked,
} from '../-requests.helpers';
import { requestSearchSchema } from '../-requests.types';
import { AccessRequests } from './access-requests';
import { ApprovalSettingsDialog } from './approval-settings';
import { copyCount, FRIEND_COPIES_KEY, FriendCopies, useFriendCopies } from './friend-copies';
import { PickQueue, pickItems, type PickItem } from './pick-queue';
import styles from './requests-page.module.css';

export const PROFILE_NOTIFY_EVENT = 'soulsync:profile-notify';

function toast(
  message: string,
  type: 'success' | 'error' | 'info' | 'warning' = 'success',
  opts?: { history?: boolean },
) {
  if (opts) window.showToast?.(message, type, null, opts);
  else window.showToast?.(message, type);
}

/** a failed action: the server's refusal in its own calm words (#2166, the
 *  shell shows the same words, so the toast dedupes), anything else as an
 *  error */
function failToast(error: unknown, fallback: string) {
  const refused = refusalMessage((error as { data?: unknown } | null)?.data);
  if (refused) {
    // a refusal is said once, not kept in the notification panel (#2191)
    toast(refused, 'info', { history: false });
    return;
  }
  toast(error instanceof Error ? error.message : fallback, 'error');
}

function refreshBadge() {
  window.refreshMusicRequestsBadge?.();
}

/** the kind whose setting decides a waiting ask's approval, or null when
 *  it has nothing to pick between (a music video, a podcast episode) */
export function pickKind(item: RequestItem): AcquisitionKind | null {
  if (item.source === 'pending') return 'music';
  if (item.source === 'media-pending' && item.media.kind === 'audiobook') return 'audiobook';
  return null;
}

/** the other way to approve one ask: "Approve & pick release" when the
 *  setting downloads automatically, "Approve & auto-download" when it holds */
export function alternateApproval(
  item: RequestItem,
  modes: AcquisitionModes,
): { mode: AcquisitionMode; label: string } | null {
  const kind = pickKind(item);
  if (!kind) return null;
  return modes[kind] === 'manual'
    ? { mode: 'auto', label: 'Approve & auto-download' }
    : { mode: 'manual', label: 'Approve & pick release' };
}

/** every request (/requests), or one kind's on its own side's page: the
 *  games side's at /games/requests shows its game requests */
export function RequestsPage({ only }: { only?: RequestItemKind } = {}) {
  // the games side's pages sit under its own chrome (the /games route)
  useReactPageShell(only === 'game' ? 'games' : 'requests');
  const { isAdmin: shellAdmin, profileId } = useProfile();
  // who answers and who sees whose (#2166): admins everything; a moderator
  // answers other people's asks, never their own; see-everyone's shows the
  // household's asks with names
  const rights = useRequestRights();
  const isAdmin = shellAdmin || rights.isAdmin;
  const answerRights = { isAdmin, moderate: rights.moderate };
  const showNames = isAdmin || rights.seeAll;
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { tab } = requestSearchSchema.parse(useSearch({ strict: false }));
  const pagePath = only === 'game' ? '/games/requests' : '/requests';
  const [declining, setDeclining] = useState<RequestItem | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [sort, setSort] = useState<RequestSortKey>('requested_desc');
  const [filters, setFilters] = useState<RequestFilters>({
    requester: '',
    kind: '',
    library: '',
    quality: '',
  });
  // who may pick a release for a held request: the same people who answer
  const decider = isAdmin || rights.moderate;

  const listQuery = useQuery(musicRequestsQueryOptions(profileId));
  const modes = listQuery.data?.acquisition ?? normalizeModes(undefined);
  const awaitingQuery = useQuery({
    queryKey: [...AWAITING_QUERY_KEY, profileId],
    queryFn: () => fetchAwaitingQueue(profileId),
    enabled: decider,
  });
  // copies between friends' servers: the admin's, and not the games side's
  const copies = useFriendCopies(isAdmin && !only).data;
  const picks = useMemo(
    () => (awaitingQuery.data ? pickItems(awaitingQuery.data) : []),
    [awaitingQuery.data],
  );
  const pickCount = awaitingQuery.data ? picks.length : (listQuery.data?.awaiting ?? 0);
  const anyManual = Object.values(modes).includes('manual');
  const pickTab = showPickTab(decider, pickCount, anyManual);
  const tabs = REQUEST_TABS.filter((t) => t.id !== 'pick' || pickTab);

  // a member opening the page has read their news
  useEffect(() => {
    if (isAdmin) return;
    markMusicRequestsSeen(profileId)
      .then(refreshBadge)
      .catch(() => undefined);
  }, [isAdmin, profileId]);

  // the server tells us when something moved (approved, arrived, new ask)
  useEffect(() => {
    const onNotify = (event: Event) => {
      const link = (event as CustomEvent<{ link?: string }>).detail?.link;
      if (link !== 'requests') return;
      void invalidateMusicRequests(queryClient);
      void queryClient.invalidateQueries({ queryKey: FRIEND_COPIES_KEY });
    };
    window.addEventListener(PROFILE_NOTIFY_EVENT, onNotify);
    return () => window.removeEventListener(PROFILE_NOTIFY_EVENT, onNotify);
  }, [queryClient]);

  const items = useMemo(() => {
    const all = listQuery.data ? buildRequestItems(listQuery.data) : [];
    return only ? all.filter((item) => itemKind(item) === only) : all;
  }, [listQuery.data, only]);
  const tabVisible = useMemo(() => filterRequestItems(items, tab), [items, tab]);
  const visible = useMemo(
    () => applyFiltersAndSort(tabVisible, filters, sort),
    [tabVisible, filters, sort],
  );
  const hasFilters = Boolean(
    filters.requester || filters.kind || filters.library || filters.quality,
  );
  const filterOptions = useMemo(() => {
    const uniq = (arr: string[]) =>
      [...new Set(arr.filter(Boolean))].sort((a, b) => a.localeCompare(b));
    return {
      requesters: uniq(items.map((it) => itemRequesterName(it))),
      kinds: uniq(items.map((it) => itemKind(it))),
      libraries: uniq(items.map((it) => itemTargetLibrary(it))),
      qualities: uniq(items.map((it) => itemQualityProfile(it))),
    };
  }, [items]);

  const afterChange = () => {
    void invalidateMusicRequests(queryClient);
    refreshBadge();
  };

  // one song of a playlist's request, answered on its own (#2302)
  const answerSong = useMutation({
    mutationFn: ({ item, trackId, yes }: { item: RequestItem; trackId: string; yes: boolean }) => {
      if (item.source !== 'pending') throw new Error('That request isn’t waiting any more');
      const body = {
        profile_id: item.group.profile_id,
        key: item.group.key,
        track_ids: [trackId],
      };
      return yes ? approveMusicRequest(profileId, body) : declineMusicRequest(profileId, body);
    },
    onSuccess: (_data, { yes }) => {
      toast(yes ? 'Approved that song' : 'Declined that song', yes ? 'success' : 'info');
      afterChange();
    },
    onError: (error) => {
      failToast(error, 'Could not answer that song');
      afterChange();
    },
  });

  const approve = useMutation({
    // acquisition: the approver's choice for this one (#2199); left out, the
    // kind's setting decides
    mutationFn: ({ item, acquisition }: { item: RequestItem; acquisition?: AcquisitionMode }) => {
      if (item.source === 'video-pending') {
        return approveMusicVideoRequest(profileId, item.video.id);
      }
      if (item.source === 'media-pending') {
        return approveMediaRequest(profileId, item.media.id, acquisition);
      }
      if (item.source !== 'pending') throw new Error('That request isn’t waiting any more');
      return approveMusicRequest(profileId, {
        profile_id: item.group.profile_id,
        key: item.group.key,
        ...(acquisition ? { acquisition } : {}),
      });
    },
    onSuccess: (_data, { item, acquisition }) => {
      const name =
        item.source === 'pending'
          ? item.group.requester_name
          : item.source === 'video-pending'
            ? item.video.requester_name
            : item.source === 'media-pending'
              ? item.media.requester_name
              : '';
      const kind = pickKind(item);
      const held = kind != null && (acquisition ?? modes[kind]) === 'manual';
      if (held) toast('Approved. Pick its release on the Pick a release tab');
      else toast(name ? `Approved. ${name} will hear when it lands` : 'Approved');
      afterChange();
    },
    onError: (error) => {
      failToast(error, 'Could not approve that request');
      afterChange();
    },
  });

  const decline = useMutation({
    mutationFn: ({ item, response }: { item: RequestItem; response: string }) => {
      if (item.source === 'video-pending') {
        return declineMusicVideoRequest(profileId, item.video.id, response || undefined);
      }
      if (item.source === 'media-pending') {
        return declineMediaRequest(profileId, item.media.id, response || undefined);
      }
      if (item.source !== 'pending') throw new Error('That request isn’t waiting any more');
      return declineMusicRequest(profileId, {
        profile_id: item.group.profile_id,
        key: item.group.key,
        response: response || undefined,
      });
    },
    onSuccess: () => {
      toast('Declined', 'info');
      setDeclining(null);
      afterChange();
    },
    onError: (error) => {
      failToast(error, 'Could not decline that request');
    },
  });

  const withdraw = useMutation({
    mutationFn: (item: RequestItem) => {
      if (item.source === 'video-pending') {
        return withdrawMusicVideoRequest(profileId, item.video.id);
      }
      if (item.source === 'media-pending') {
        return withdrawMediaRequest(profileId, item.media.id);
      }
      if (item.source !== 'pending') throw new Error('That request isn’t waiting any more');
      return withdrawMusicRequest(profileId, item.group.key);
    },
    onSuccess: () => {
      toast('Request withdrawn', 'info');
      afterChange();
    },
    onError: (error) => {
      failToast(error, 'Could not withdraw that request');
    },
  });

  const remove = useMutation({
    mutationFn: (item: RequestItem) => {
      if (item.source === 'video-history') {
        return deleteMusicVideoRequest(profileId, item.video.id);
      }
      if (item.source === 'media-history') {
        return deleteMediaRequest(profileId, item.media.id);
      }
      if (item.source !== 'history') throw new Error('Only finished requests can be removed');
      return deleteMusicRequest(profileId, item.row.id);
    },
    onSuccess: afterChange,
    onError: (error) => {
      failToast(error, 'Could not remove that request');
    },
  });

  const saveModes = useMutation({
    mutationFn: (changed: Partial<AcquisitionModes>) => saveAcquisitionModes(profileId, changed),
    onSuccess: () => {
      toast('Saved');
      setSettingsOpen(false);
      afterChange();
    },
    onError: (error) => failToast(error, 'Could not save the approval settings'),
  });

  const handBack = useMutation({
    mutationFn: (item: PickItem) => {
      if (item.source === 'music') {
        return releaseMusicRequestToAuto(profileId, {
          profile_id: item.group.profile_id,
          key: item.group.key,
        });
      }
      if (item.source === 'media') return releaseMediaRequestToAuto(profileId, item.media.id);
      return releaseVideoRequestToAuto(profileId, item.video.id);
    },
    onSuccess: () => {
      toast('It downloads automatically now');
      afterChange();
    },
    onError: (error) => failToast(error, 'Could not hand that request to the automatic download'),
  });

  const bookPicked = useMutation({
    mutationFn: (media: AwaitingMedia) => markMediaRequestPicked(profileId, media.id),
    onSuccess: (_d, media) => {
      toast(
        media.requester_name
          ? `On its way. ${media.requester_name} will hear when it lands`
          : 'On its way',
      );
      afterChange();
    },
    onError: (error) =>
      failToast(error, 'The release is on its way, but the request didn’t update'),
  });

  const approveAll = useMutation({
    mutationFn: () => approveAllMusicRequests(profileId),
    onSuccess: (approved) => {
      toast(
        approved === 0
          ? 'Nothing was waiting'
          : `Approved ${approved} request${approved === 1 ? '' : 's'}. Everyone who asked will hear`,
      );
      afterChange();
    },
    onError: (error) => {
      failToast(error, 'Could not approve those requests');
      afterChange();
    },
  });

  const waitingCount =
    (listQuery.data?.pending.length ?? 0) +
    (listQuery.data?.pendingVideos.length ?? 0) +
    (listQuery.data?.pendingMedia?.length ?? 0);

  const confirmApproveAll = async () => {
    const noun = waitingCount === 1 ? 'request' : 'requests';
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: `Approve all ${waitingCount} ${noun}?`,
          message:
            'Everything waiting starts downloading, and everyone who asked hears it’s on the way.',
          confirmText: 'Approve all',
        })
      : true;
    if (ok) approveAll.mutate();
  };

  const confirmWithdraw = async (item: RequestItem) => {
    const stored = item.source === 'video-pending' || item.source === 'media-pending';
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: 'Withdraw request',
          message: stored
            ? `Take back your request for ${itemTitle(item)}?`
            : `Take back your request for ${itemTitle(item)}? It comes off your wishlist too.`,
          confirmText: 'Withdraw',
          destructive: true,
        })
      : true;
    if (ok) withdraw.mutate(item);
  };

  const setTab = (next: RequestTab) => {
    void navigate({ to: pagePath, search: { tab: next } as never, replace: true });
  };

  const busy =
    approve.isPending ||
    approveAll.isPending ||
    withdraw.isPending ||
    remove.isPending ||
    handBack.isPending;
  const quotaText = isAdmin ? '' : quotaLine(listQuery.data?.quota);

  return (
    <div className="page-shell pgf-shell">
      <div className="pgf-page pgf-page--plain">
        <header className={styles.head}>
          <div className={styles.headText}>
            <h1 className="pgf-title">{only === 'game' ? 'Game Requests' : 'Requests'}</h1>
            <p className="pgf-status">
              {isAdmin
                ? 'What your household asked for. Approve once, everyone who asked hears about it.'
                : rights.moderate
                  ? 'What your household asked for. You answer everyone’s asks but your own.'
                  : rights.seeAll
                    ? 'What your household asked for, and where it’s at.'
                    : 'What you asked for, and where it’s at.'}
            </p>
            {quotaText ? <p className={styles.quota}>{quotaText}</p> : null}
          </div>
          <div className={styles.headActions}>
            {isAdmin ? (
              <Button variant="ghost" size="sm" onClick={() => setSettingsOpen(true)}>
                Approval settings
              </Button>
            ) : null}
            {isAdmin && waitingCount > 1 ? (
              <Button
                variant="secondary"
                size="sm"
                disabled={busy}
                onClick={() => void confirmApproveAll()}
              >
                {approveAll.isPending ? 'Approving…' : 'Approve all'}
              </Button>
            ) : null}
          </div>
        </header>

        <div className={`pgf-pills ${styles.tabs}`} role="tablist" aria-label="Request status">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={tab === t.id}
              className="pgf-pill"
              onClick={() => setTab(t.id)}
            >
              {tabLabel(
                t,
                t.id === 'pick' ? pickCount : countForTab(items, t.id) + copyCount(t.id, copies),
              )}
            </button>
          ))}
        </div>

        {tab !== 'pick' && items.length > 0 ? (
          <div className={styles.controls} role="region" aria-label="Filter and sort requests">
            {showNames && filterOptions.requesters.length > 0 ? (
              <label className={styles.control}>
                <span className={styles.controlLabel}>Requester</span>
                <select
                  className={styles.controlSelect}
                  aria-label="Filter by requester"
                  value={filters.requester}
                  onChange={(e) => setFilters((f) => ({ ...f, requester: e.target.value }))}
                >
                  <option value="">All requesters</option>
                  {filterOptions.requesters.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            {filterOptions.kinds.length > 1 || filters.kind ? (
              <label className={styles.control}>
                <span className={styles.controlLabel}>Media type</span>
                <select
                  className={styles.controlSelect}
                  aria-label="Filter by media type"
                  value={filters.kind}
                  onChange={(e) => setFilters((f) => ({ ...f, kind: e.target.value }))}
                >
                  <option value="">All types</option>
                  {filterOptions.kinds.map((k) => (
                    <option key={k} value={k}>
                      {kindLabel(k as ReturnType<typeof itemKind>)}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            {filterOptions.libraries.length > 0 ? (
              <label className={styles.control}>
                <span className={styles.controlLabel}>Library</span>
                <select
                  className={styles.controlSelect}
                  aria-label="Filter by library"
                  value={filters.library}
                  onChange={(e) => setFilters((f) => ({ ...f, library: e.target.value }))}
                >
                  <option value="">All libraries</option>
                  {filterOptions.libraries.map((lib) => (
                    <option key={lib} value={lib}>
                      {lib}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            {filterOptions.qualities.length > 0 ? (
              <label className={styles.control}>
                <span className={styles.controlLabel}>Quality</span>
                <select
                  className={styles.controlSelect}
                  aria-label="Filter by quality profile"
                  value={filters.quality}
                  onChange={(e) => setFilters((f) => ({ ...f, quality: e.target.value }))}
                >
                  <option value="">All qualities</option>
                  {filterOptions.qualities.map((q) => (
                    <option key={q} value={q}>
                      {q}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <label className={styles.control}>
              <span className={styles.controlLabel}>Sort</span>
              <select
                className={styles.controlSelect}
                aria-label="Sort requests"
                value={sort}
                onChange={(e) => setSort(e.target.value as RequestSortKey)}
              >
                <option value="requested_desc">Request date (newest)</option>
                <option value="requested_asc">Request date (oldest)</option>
                <option value="modified_desc">Last modified</option>
                <option value="requester_asc">Requester (A–Z)</option>
                <option value="status_asc">Status</option>
              </select>
            </label>
            {hasFilters ? (
              <button
                type="button"
                className={styles.controlReset}
                onClick={() => setFilters({ requester: '', kind: '', library: '', quality: '' })}
              >
                Reset ({visible.length}/{tabVisible.length})
              </button>
            ) : null}
          </div>
        ) : null}

        {isAdmin ? <AccessRequests /> : null}
        {copies ? <FriendCopies tab={tab} data={copies} /> : null}
        {tab === 'pick' && decider ? (
          <PickQueue
            items={picks}
            loading={awaitingQuery.isPending}
            failed={awaitingQuery.isError}
            busy={busy}
            onRetry={() => void awaitingQuery.refetch()}
            onPicked={afterChange}
            onBookGrabbed={(media) => bookPicked.mutate(media)}
            onAuto={(item) => handBack.mutate(item)}
          />
        ) : listQuery.isError ? (
          <div className={styles.empty}>
            Couldn’t load requests.{' '}
            <button
              type="button"
              className={styles.linkButton}
              onClick={() => void listQuery.refetch()}
            >
              Try again
            </button>
          </div>
        ) : listQuery.isPending ? (
          <div className={styles.empty}>Loading…</div>
        ) : visible.length === 0 &&
          !hasFilters &&
          copyCount(tab, copies) > 0 ? null : visible.length === 0 ? (
          <div className={styles.empty}>
            {hasFilters
              ? 'No requests match the current filters.'
              : emptyText(tab, isAdmin, listQuery.data?.asksFirst ?? false)}
          </div>
        ) : (
          <ul className={styles.list}>
            {visible.map((item) => (
              <RequestRow
                key={itemKey(item)}
                onSong={(trackId, yes) => answerSong.mutate({ item, trackId, yes })}
                busy={busy || answerSong.isPending}
                answer={canAnswer(item, answerRights, profileId)}
                showNames={showNames}
                viewerId={profileId}
                item={item}
                modes={modes}
                onGoPick={decider ? () => setTab('pick') : undefined}
                onApprove={(acquisition) => approve.mutate({ item, acquisition })}
                onDecline={() => setDeclining(item)}
                onRemove={() => remove.mutate(item)}
                onWithdraw={() => void confirmWithdraw(item)}
              />
            ))}
          </ul>
        )}

        {isAdmin ? (
          <ApprovalSettingsDialog
            open={settingsOpen}
            modes={modes}
            animeSide={listQuery.data?.animeSide ?? false}
            saving={saveModes.isPending}
            onClose={() => setSettingsOpen(false)}
            onSave={(changed) => saveModes.mutate(changed)}
          />
        ) : null}

        <DeclineDialog
          item={declining}
          pending={decline.isPending}
          onClose={() => setDeclining(null)}
          onConfirm={(response) => {
            if (declining) decline.mutate({ item: declining, response });
          }}
        />
      </div>
    </div>
  );
}

function UserAvatar({
  name,
  avatarUrl,
  avatarColor,
  isSystem,
}: {
  name: string;
  avatarUrl?: string | null;
  avatarColor?: string | null;
  isSystem?: boolean;
}) {
  const [failed, setFailed] = useState(false);
  if (isSystem || name === 'System') {
    return (
      <span className={clsx(styles.avatar, styles.avatarSystem)} aria-hidden="true">
        ⚙
      </span>
    );
  }
  const initials =
    name
      .trim()
      .split(/\s+/)
      .slice(0, 2)
      .map((p) => p[0] || '')
      .join('')
      .toUpperCase() || '?';
  const style =
    avatarColor && /^#[0-9a-f]{3,8}$/i.test(avatarColor)
      ? { backgroundColor: avatarColor }
      : undefined;
  return (
    <span className={styles.avatar} style={style} aria-hidden="true">
      {avatarUrl && !failed ? (
        <img src={avatarUrl} alt="" loading="lazy" onError={() => setFailed(true)} />
      ) : (
        initials
      )}
    </span>
  );
}

function RelativeTime({ value, fallback = '—' }: { value?: string | null; fallback?: string }) {
  const rel = relativeTime(value);
  if (!rel) return <span className={styles.muted}>{fallback}</span>;
  const exact = exactTime(value);
  const ms = parseServerTime(value);
  return (
    <time
      className={styles.time}
      dateTime={ms != null ? new Date(ms).toISOString() : undefined}
      title={exact || undefined}
    >
      {rel}
    </time>
  );
}

const EVENT_LABELS: Record<string, string> = {
  submitted: 'Request submitted',
  approved: 'Request approved',
  declined: 'Request declined',
  modified: 'Request updated',
  download_started: 'Download initiated',
  available: 'Available in library',
};

function RequestRow({
  busy,
  answer,
  showNames,
  viewerId,
  item,
  modes,
  onGoPick,
  onApprove,
  onDecline,
  onRemove,
  onWithdraw,
  onSong,
}: {
  /** approve or decline one song of a playlist's request */
  onSong: (trackId: string, yes: boolean) => void;
  busy: boolean;
  /** may approve or decline this one (an admin, or a moderator and not theirs) */
  answer: boolean;
  showNames: boolean;
  viewerId: number;
  item: RequestItem;
  modes: AcquisitionModes;
  /** a decider: an approved ask waiting for a pick links to the pick tab */
  onGoPick?: () => void;
  /** acquisition: the other way than the kind's setting, for this one */
  onApprove: (acquisition?: AcquisitionMode) => void;
  onDecline: () => void;
  onRemove: () => void;
  onWithdraw: () => void;
}) {
  const [showTracks, setShowTracks] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [imageFailed, setImageFailed] = useState(false);
  const go = useNavigate();
  const kind = itemKind(item);
  // a book links to its own page from the request (#2635)
  const bookAsin =
    (item.source === 'media-pending' || item.source === 'media-history') &&
    item.media.kind === 'audiobook'
      ? item.media.item_key
      : '';
  const image = itemImage(item);
  const tracks = itemTracks(item);
  const pending = item.status === 'pending';
  const alternate = answer ? alternateApproval(item, modes) : null;
  const kindForPick = pickKind(item);
  const holdsByDefault = kindForPick != null && modes[kindForPick] === 'manual';
  // withdraw is yours alone, whoever else can see it
  const mine = itemOwner(item) === viewerId;
  const meta = itemMeta(item);
  const reason =
    item.source === 'history'
      ? item.row.admin_response
      : item.source === 'video-history'
        ? item.video.admin_response
        : item.source === 'media-history'
          ? item.media.admin_response
          : null;
  const requesterDisplay = showNames && !mine ? itemRequesterName(item) : 'You';
  const requestedAt = itemRequestedAt(item);
  const lastModAt = itemLastModifiedAt(item);
  const historyEvents = itemHistoryEvents(item);
  const decisionVerb = item.status === 'declined' ? 'Declined' : 'Approved';
  const sourceLabel = itemSourceLabel(item);

  return (
    <li className={styles.row} data-status={item.status}>
      <div className={styles.rowTop}>
        <div className={styles.thumb} aria-hidden="true">
          {image && !imageFailed ? (
            <img src={image} alt="" loading="lazy" onError={() => setImageFailed(true)} />
          ) : (
            <span className={styles.thumbGlyph}>
              {kind === 'album'
                ? '◎'
                : kind === 'playlist'
                  ? '≡'
                  : kind === 'track'
                    ? '♪'
                    : kind === 'audiobook'
                      ? '▤'
                      : kind === 'podcast'
                        ? '◉'
                        : kind === 'game'
                          ? '◆'
                          : '▶'}
            </span>
          )}
        </div>

        <div className={styles.main}>
          <div className={styles.titleLine}>
            <span className={styles.rowTitle}>{itemTitle(item)}</span>
            <span className={styles.kind}>{kindLabel(kind)}</span>
          </div>
          {subLine(item) ? <div className={styles.sub}>{subLine(item)}</div> : null}
          <div className={styles.who} title={exactTime(requestedAt) || undefined}>
            <UserAvatar
              name={requesterDisplay}
              avatarUrl={meta.requester_avatar_url}
              avatarColor={meta.requester_avatar_color}
            />
            <span>{whoAsked(item, showNames, Date.now(), viewerId)}</span>
          </div>
          {reason ? <div className={styles.reason}>“{reason}”</div> : null}
          {showTracks && tracks.length > 0 ? (
            <ol className={styles.tracks}>
              {tracks.map((t) => (
                <li key={t.id}>
                  {t.title}
                  {t.artist && kind === 'playlist' ? ` · ${t.artist}` : ''}
                  {/* a playlist's songs can each be answered on their own */}
                  {kind === 'playlist' && pending && answer && tracks.length > 1 ? (
                    <>
                      {' '}
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={busy}
                        aria-label={`Approve ${t.title}`}
                        onClick={() => onSong(t.id, true)}
                      >
                        Approve
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={busy}
                        aria-label={`Decline ${t.title}`}
                        onClick={() => onSong(t.id, false)}
                      >
                        Decline
                      </Button>
                    </>
                  ) : null}
                </li>
              ))}
            </ol>
          ) : null}
        </div>

        <div className={styles.side}>
          <span className={styles.status} data-status={item.status}>
            {statusText(item)}
          </span>
          {answer ? (
            <Button
              variant="primary"
              size="sm"
              disabled={busy}
              title={holdsByDefault ? 'Approve, then pick its release' : undefined}
              onClick={() => onApprove()}
            >
              Approve
            </Button>
          ) : null}
          {/* held for a pick: the way there is on the card, not only in the menu (#2634, #2635) */}
          {item.status === 'awaiting_selection' && onGoPick ? (
            <Button variant="primary" size="sm" disabled={busy} onClick={onGoPick}>
              Pick a release
            </Button>
          ) : null}
          <Menu.Root>
            <Menu.Trigger className={styles.more} aria-label={`More for ${itemTitle(item)}`}>
              ⋯
            </Menu.Trigger>
            <Menu.Portal>
              <Menu.Positioner className={styles.menuPositioner} align="end" sideOffset={6}>
                <Menu.Popup className={styles.menu}>
                  {tracks.length > 1 ? (
                    <Menu.Item className={styles.menuItem} onClick={() => setShowTracks((v) => !v)}>
                      {showTracks ? 'Hide tracks' : `Show ${tracks.length} tracks`}
                    </Menu.Item>
                  ) : null}
                  {alternate ? (
                    <Menu.Item
                      className={styles.menuItem}
                      onClick={() => onApprove(alternate.mode)}
                    >
                      {alternate.label}
                    </Menu.Item>
                  ) : null}
                  {bookAsin ? (
                    <Menu.Item
                      className={styles.menuItem}
                      onClick={() =>
                        void go({ to: '/audiobooks/$asin', params: { asin: bookAsin } })
                      }
                    >
                      View audiobook
                    </Menu.Item>
                  ) : null}
                  {answer ? (
                    <Menu.Item
                      className={clsx(styles.menuItem, styles.menuDanger)}
                      onClick={onDecline}
                    >
                      Decline…
                    </Menu.Item>
                  ) : null}
                  {pending && mine ? (
                    <Menu.Item
                      className={clsx(styles.menuItem, styles.menuDanger)}
                      onClick={onWithdraw}
                    >
                      Withdraw
                    </Menu.Item>
                  ) : null}
                  {!pending &&
                  (item.source === 'history' ||
                    item.source === 'video-history' ||
                    item.source === 'media-history') ? (
                    <Menu.Item className={styles.menuItem} onClick={onRemove}>
                      Remove from history
                    </Menu.Item>
                  ) : null}
                </Menu.Popup>
              </Menu.Positioner>
            </Menu.Portal>
          </Menu.Root>
        </div>
      </div>

      <div className={styles.metaGrid}>
        <div className={styles.metaField}>
          <span className={styles.metaLabel}>Requested on</span>
          <span className={styles.metaValue}>
            <RelativeTime value={requestedAt} />
          </span>
        </div>
        <div className={styles.metaField}>
          <span className={styles.metaLabel}>Target library</span>
          <span className={styles.metaValue}>{itemTargetLibrary(item)}</span>
        </div>
        <div className={styles.metaField}>
          <span className={styles.metaLabel}>Quality profile</span>
          <span className={styles.metaValue}>{itemQualityProfile(item)}</span>
        </div>
        {!pending && (meta.approved_by_name || meta.resolved_at) ? (
          <>
            <div className={styles.metaField}>
              <span className={styles.metaLabel}>{decisionVerb} by</span>
              <span className={styles.metaValue}>
                <UserAvatar
                  name={meta.approved_by_name || 'Admin'}
                  avatarUrl={meta.approved_by_avatar_url}
                  avatarColor={meta.approved_by_avatar_color}
                />
                <span>{meta.approved_by_name || 'Admin'}</span>
              </span>
            </div>
            <div className={styles.metaField}>
              <span className={styles.metaLabel}>{decisionVerb} on</span>
              <span className={styles.metaValue}>
                <RelativeTime value={meta.resolved_at} />
              </span>
            </div>
          </>
        ) : null}
        <div className={styles.metaField}>
          <span className={styles.metaLabel}>Request source</span>
          <span className={styles.metaValue}>{sourceLabel}</span>
        </div>
        <div className={styles.metaField}>
          <span className={styles.metaLabel}>Last modified</span>
          <span className={styles.metaValue}>
            {lastModAt ? (
              <>
                <RelativeTime value={lastModAt} />
                {meta.last_modified_by_name ? (
                  <span className={styles.muted}> by {meta.last_modified_by_name}</span>
                ) : null}
              </>
            ) : (
              <span className={styles.muted}>Not modified</span>
            )}
          </span>
        </div>
      </div>

      {historyEvents.length > 0 ? (
        <div className={styles.historyFoot}>
          <button
            type="button"
            className={styles.historyToggle}
            aria-expanded={showHistory}
            onClick={() => setShowHistory((v) => !v)}
          >
            <span>
              {showHistory ? 'Hide request history' : 'View request history'}{' '}
              <span className={styles.historyCount}>{historyEvents.length}</span>
            </span>
            <span className={styles.historyChevron} aria-hidden="true">
              {showHistory ? '▴' : '▾'}
            </span>
          </button>
          {showHistory ? (
            <ol className={styles.timeline}>
              {historyEvents.map((ev, idx) => (
                <li
                  key={`${ev.event_type}-${idx}`}
                  className={styles.timelineItem}
                  data-event={ev.event_type}
                >
                  <span className={styles.timelineDot} aria-hidden="true" />
                  <div className={styles.timelineBody}>
                    <div className={styles.timelineTop}>
                      <span className={styles.timelineTitle}>
                        {EVENT_LABELS[ev.event_type] || 'Event'}
                      </span>
                      <span className={styles.timelineWhen}>
                        <RelativeTime value={ev.created_at} />
                      </span>
                    </div>
                    {ev.actor_name ? (
                      <div className={styles.timelineActor}>
                        <UserAvatar
                          name={ev.actor_name}
                          avatarUrl={ev.actor_avatar_url}
                          avatarColor={ev.actor_avatar_color}
                          isSystem={ev.source === 'system'}
                        />
                        <span>{ev.actor_name}</span>
                      </div>
                    ) : null}
                    {ev.details ? <div className={styles.timelineDetail}>{ev.details}</div> : null}
                  </div>
                </li>
              ))}
            </ol>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

function DeclineDialog({
  item,
  onClose,
  onConfirm,
  pending,
}: {
  item: RequestItem | null;
  onClose: () => void;
  onConfirm: (response: string) => void;
  pending: boolean;
}) {
  const [reason, setReason] = useState('');

  useEffect(() => {
    if (item) setReason('');
  }, [item]);

  const who =
    item?.source === 'pending'
      ? item.group.requester_name
      : item?.source === 'video-pending'
        ? item.video.requester_name
        : item?.source === 'media-pending'
          ? item.media.requester_name
          : '';

  return (
    <DialogFrame open={item != null} onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogHeader title="Decline request">
        {item ? <span>{itemTitle(item)}</span> : null}
      </DialogHeader>
      <DialogBody>
        <FormField label="Reason (optional)" htmlFor="request-decline-reason">
          <TextArea
            id="request-decline-reason"
            rows={3}
            maxLength={500}
            value={reason}
            placeholder={who ? `${who} sees this` : 'They see this'}
            onChange={(event) => setReason(event.target.value)}
          />
        </FormField>
      </DialogBody>
      <DialogFooter>
        <Button variant="ghost" onClick={onClose} disabled={pending}>
          Cancel
        </Button>
        <Button variant="primary" onClick={() => onConfirm(reason.trim())} disabled={pending}>
          {pending ? 'Declining…' : 'Decline'}
        </Button>
      </DialogFooter>
    </DialogFrame>
  );
}

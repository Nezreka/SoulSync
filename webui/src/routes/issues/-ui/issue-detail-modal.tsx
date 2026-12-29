import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { Button } from '@/components/form';
import { EmptyState, Show, Spinner } from '@/components/primitives';
import { t as i18nT, useTranslation } from '@/i18n';
import { useProfile } from '@/platform/shell/route-controllers';
import {
  launchAlbumDownloadWorkflow,
  launchAlbumWishlistWorkflow,
} from '@/platform/workflows/album-workflows';

import type {
  IssueComment,
  IssuePriority,
  IssueRecord,
  IssueSnapshot,
  IssueStatus,
  IssueTrackRow,
  IssueUpdatePayload,
} from '../-issues.types';
import type { EnhancedAlbum, EnhancedTrack } from '../../artist-detail/-artist-detail.enhanced';
import type { ArtPickerTarget } from '../../artist-detail/-artist-detail.manage-actions';

import {
  addIssueComment,
  deleteIssue,
  invalidateIssuesQueries,
  issueDetailQueryOptions,
  updateIssue,
} from '../-issues.api';
import {
  formatFollowers,
  formatIssueAgo,
  formatIssueDate,
  formatStatusLabel,
  getEntityLabel,
  getEntityName,
  getIssueArtistLink,
  getIssueArtwork,
  getIssueCategoryMeta,
  getIssueItemName,
  getPriorityClassName,
  ISSUE_CATEGORY_META,
  ISSUE_PRIORITY_META,
  ISSUE_PRIORITY_TITLES,
  parseSnapshot,
} from '../-issues.helpers';
import { useIssuesSide } from '../-issues.side';
import { ISSUE_PRIORITY_VALUES } from '../-issues.types';
import { requestArtistEdit } from '../../artist-detail/-artist-detail.edit-focus';
import { ArtPicker } from '../../artist-detail/-ui/art-picker';
import { BodyPortal } from '../../artist-detail/-ui/portal';
import { RedownloadModal } from '../../artist-detail/-ui/redownload-modal';
import { ReidentifyModal } from '../../artist-detail/-ui/reidentify-modal';
import { requestFindingsFocus } from '../../tools/-tools.findings-focus';
import styles from './issue-detail-modal.module.css';
import statusStyles from './issue-status.module.css';

/** a fix tool opened from the issue; the issue dialog steps aside while it's up */
type OpenTool =
  | { kind: 'reidentify' }
  | { kind: 'art'; target: ArtPickerTarget; subtitle: string }
  | { kind: 'redownload'; track: EnhancedTrack; album: EnhancedAlbum };

/** where the reported item stands in the library right now */
interface ItemPresence {
  checked: boolean;
  removed: boolean;
  album?: EnhancedAlbum;
  track?: EnhancedTrack;
}

const UNCHECKED: ItemPresence = { checked: false, removed: false };

export function IssueDetailModal({
  issueId,
  onClose,
  onMutationSuccess,
}: {
  issueId?: number;
  onClose: () => void;
  /** the issue is gone (deleted or withdrawn): close and refresh */
  onMutationSuccess: () => void;
}) {
  const { isAdmin, profileId } = useProfile();
  const { t } = useTranslation();
  const side = useIssuesSide();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const selectedIssueQuery = useQuery({
    ...issueDetailQueryOptions(profileId, issueId ?? 0, side),
    enabled: issueId != null,
  });
  const issue = selectedIssueQuery.data ?? null;
  const queryError = selectedIssueQuery.error;
  const queryLoading = selectedIssueQuery.isLoading;
  const [reply, setReply] = useState('');
  const [tool, setTool] = useState<OpenTool | null>(null);
  const [offerResolve, setOfferResolve] = useState(false);
  // the reporter fixing their own words: title and details become fields
  const [draft, setDraft] = useState<{ title: string; description: string } | null>(null);
  // a pending app confirm sits outside the dialog; don't let it read as a dismiss
  const confirmingRef = useRef(false);
  const isOpen = Boolean(issueId || queryLoading || queryError);

  useEffect(() => {
    setReply('');
    setTool(null);
    setOfferResolve(false);
    setDraft(null);
  }, [issueId]);

  const snapshot = issue ? parseSnapshot(issue.snapshot_data) : {};
  const artistLink = issue ? getIssueArtistLink(issue, snapshot) : null;

  // admins act on the item, so check it still exists. the enhanced payload is
  // the artist's full library listing, which also hands the redownload tool
  // the real track and album rows it expects.
  const presenceQuery = useQuery({
    queryKey: ['issues', 'item', artistLink?.artistId ?? ''],
    enabled: Boolean(isAdmin && issue && artistLink),
    staleTime: 60_000,
    retry: false,
    queryFn: async () => {
      const response = await fetch(
        `/api/library/artist/${encodeURIComponent(artistLink!.artistId)}/enhanced`,
      );
      if (response.status === 404) return { success: false } as EnhancedPayload;
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return (await response.json()) as EnhancedPayload;
    },
  });
  const presence: ItemPresence =
    issue && presenceQuery.data ? findItem(issue, presenceQuery.data) : UNCHECKED;

  const refresh = () => {
    void invalidateIssuesQueries(queryClient);
  };

  const updateMutation = useMutation({
    mutationFn: (updates: IssueUpdatePayload) => updateIssue(issue!.id, updates, side),
    onSuccess: (_, updates) => {
      if (updates.status === 'resolved') {
        notify(t('issues.detail.markedResolved', { defaultValue: 'Marked resolved' }), 'success');
      }
      if (updates.title !== undefined) {
        setDraft(null);
        notify(t('issues.common.saved', { defaultValue: 'Saved' }), 'success');
      }
      setOfferResolve(false);
      refresh();
    },
    onError: notifyError,
  });

  const replyMutation = useMutation({
    mutationFn: (body: string) => addIssueComment(issue!.id, body, side),
    onSuccess: () => {
      setReply('');
      refresh();
    },
    onError: notifyError,
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) => deleteIssue(id, side),
    onSuccess: () => {
      notify(t('issues.detail.issueRemoved', { defaultValue: 'Issue removed' }), 'info');
      onMutationSuccess();
    },
    onError: notifyError,
  });

  const downloadWorkflowMutation = useMutation({
    mutationFn: launchAlbumDownloadWorkflow,
    onError: notifyError,
    onSuccess: onClose,
  });

  const wishlistWorkflowMutation = useMutation({
    mutationFn: launchAlbumWishlistWorkflow,
    onError: notifyError,
    onSuccess: () => {
      if (issue && isActive(issue.status)) setOfferResolve(true);
    },
  });

  if (!issue && !queryLoading && !queryError) {
    return null;
  }

  const isReporter = Boolean(issue && issue.profile_id === profileId);
  const busy = updateMutation.isPending || deleteMutation.isPending || replyMutation.isPending;
  const albumWorkflowInput = {
    spotifyAlbumId: String(snapshot.spotify_album_id || ''),
    artistName: String(snapshot.artist_name || ''),
    albumName: String(snapshot.album_title || snapshot.title || ''),
    source: 'issue',
  };

  const confirm = async (options: Parameters<NonNullable<Window['showConfirmDialog']>>[0]) => {
    if (!window.showConfirmDialog) return false;
    confirmingRef.current = true;
    try {
      return await window.showConfirmDialog(options);
    } finally {
      confirmingRef.current = false;
    }
  };

  const removeIssue = async () => {
    if (!issue) return;
    const withdrawing = !isAdmin;
    const ok = await confirm({
      title: withdrawing
        ? t('issues.detail.withdrawTitle', { defaultValue: 'Withdraw this report?' })
        : t('issues.bulk.deleteTitleOne', { defaultValue: 'Delete this issue?' }),
      message: withdrawing
        ? t('issues.detail.withdrawMessage', { defaultValue: 'Your report is removed for good.' })
        : t('issues.detail.deleteMessage', {
            defaultValue: 'The report and its thread are removed for good.',
          }),
      confirmText: withdrawing
        ? t('issues.detail.withdraw', { defaultValue: 'Withdraw' })
        : t('issues.common.delete', { defaultValue: 'Delete' }),
      cancelText: t('issues.common.cancel', { defaultValue: 'Cancel' }),
      destructive: true,
    });
    if (ok) deleteMutation.mutate(issue.id);
  };

  const openArtistPage = (hint?: string) => {
    if (!artistLink) {
      notify(
        t('issues.detail.noItemLink', {
          defaultValue: "This report didn't keep a link to the item",
        }),
        'warning',
      );
      return;
    }
    if (hint) notify(hint, 'info');
    onClose();
    void navigate({
      to: '/artist-detail/$source/$id',
      params: { source: 'library', id: artistLink.artistId },
      search: { name: artistLink.artistName },
    });
  };

  const runFixAction = () => {
    if (!issue?.fix_action) return;
    const entity = issue.entity_type;
    switch (issue.fix_action.id) {
      case 'reidentify':
        if (entity === 'track') {
          setTool({ kind: 'reidentify' });
          return;
        }
        openArtistPage(
          t('issues.detail.hintReidentify', {
            defaultValue: 'Open the track there and pick Re-identify from its menu',
          }),
        );
        return;
      case 'pick_art': {
        const target = artTarget(issue, snapshot);
        if (target) {
          setTool({ kind: 'art', target: target.target, subtitle: target.subtitle });
          return;
        }
        openArtistPage(
          t('issues.detail.hintPickArt', {
            defaultValue: 'Pick the new art from the album there',
          }),
        );
        return;
      }
      case 'redownload':
        // the redownload dialog right here, as in 3.6.1 (its routes take
        // lib2 ids); without the track in hand, the artist page
        if (entity === 'track' && presence.track && presence.album) {
          setTool({ kind: 'redownload', track: presence.track, album: presence.album });
          return;
        }
        openArtistPage(
          t('issues.detail.hintRedownload', {
            defaultValue: 'Open the track there and run Interactive Search for a better copy',
          }),
        );
        return;
      case 'wishlist_missing':
        if (entity !== 'artist' && albumWorkflowInput.albumName) {
          wishlistWorkflowMutation.mutate(albumWorkflowInput);
          return;
        }
        openArtistPage(
          t('issues.detail.hintWishlist', {
            defaultValue: 'Wishlist the missing tracks from the album there',
          }),
        );
        return;
      case 'edit_metadata': {
        // the details form lives in the artist's enhanced view: land there
        // with this album open and its form up (or the track row in view)
        if (!artistLink) {
          openArtistPage();
          return;
        }
        const albumId = entity === 'album' ? issue.entity_id : snapshot.album_id;
        requestArtistEdit({
          artistId: artistLink.artistId,
          albumId: albumId != null ? String(albumId) : undefined,
          trackId: entity === 'track' ? issue.entity_id : undefined,
        });
        openArtistPage(
          entity === 'track'
            ? t('issues.detail.hintEditTrack', {
                defaultValue: 'Click a field in the track row to change it',
              })
            : entity === 'artist'
              ? t('issues.detail.hintEditArtist', {
                  defaultValue: 'Use Edit metadata at the top to change the details',
                })
              : undefined,
        );
        return;
      }
      case 'find_duplicates':
        // the Duplicate Detector's findings, searched for this item (the
        // native job; the old duplicate_detector id maps onto it)
        requestFindingsFocus({
          jobId: 'native_duplicate_detector',
          query: getIssueItemName(issue, snapshot),
        });
        notify(
          t('issues.detail.hintDuplicates', {
            defaultValue: 'Showing the Duplicate Detector findings for this item',
          }),
          'info',
        );
        onClose();
        void navigate({ to: '/tools' });
        return;
      default:
        openArtistPage();
    }
  };

  const closeTool = () => {
    setTool(null);
    if (issue && isActive(issue.status)) setOfferResolve(true);
  };

  const sendReply = () => {
    const body = reply.trim();
    if (body && issue) replyMutation.mutate(body);
  };

  const fixAction =
    isAdmin && issue?.fix_action && isActive(issue.status) ? issue.fix_action : null;
  const menuItems = issue ? buildMenuItems() : [];

  return (
    <>
      <DialogFrame
        open={isOpen && !tool}
        onOpenChange={(nextOpen) => {
          if (!nextOpen && !confirmingRef.current) {
            onClose();
          }
        }}
        className={styles.issueDetailDialog}
      >
        <DialogHeader
          title={
            issue
              ? t('issues.detail.title', { defaultValue: 'Issue #{{id}}', id: issue.id })
              : t('issues.detail.titleLoading', { defaultValue: 'Issue details' })
          }
          closeLabel={t('issues.detail.close', { defaultValue: 'Close issue detail' })}
        />
        <DialogBody>{renderIssueDetailContent()}</DialogBody>
        {issue && (
          <DialogFooter>
            <div className={styles.threadFooter}>
              <div className={styles.threadFooterStart}>
                <Show when={menuItems.length}>
                  <IssueMenu items={menuItems} disabled={busy} />
                </Show>
                <Show when={isAdmin && isActive(issue.status)}>
                  <button
                    type="button"
                    className={styles.quietButton}
                    disabled={busy}
                    onClick={() => updateMutation.mutate({ status: 'resolved' })}
                  >
                    {t('issues.detail.resolve', { defaultValue: 'Resolve' })}
                  </button>
                </Show>
              </div>
              <div className={styles.threadFooterEnd}>
                <Button
                  className={fixAction ? styles.modalButtonSecondary : styles.modalButtonPrimary}
                  type="button"
                  disabled={!reply.trim() || busy}
                  onClick={sendReply}
                >
                  {replyMutation.isPending
                    ? t('issues.detail.sending', { defaultValue: 'Sending…' })
                    : t('issues.detail.sendReply', { defaultValue: 'Send reply' })}
                </Button>
                {fixAction && (
                  <Button
                    className={styles.modalButtonPrimary}
                    type="button"
                    disabled={busy || wishlistWorkflowMutation.isPending || presence.removed}
                    title={
                      presence.removed
                        ? t('issues.detail.itemGoneTitle', {
                            defaultValue: 'The item is no longer in the library',
                          })
                        : undefined
                    }
                    onClick={runFixAction}
                  >
                    {wishlistWorkflowMutation.isPending
                      ? t('issues.common.loading', { defaultValue: 'Loading…' })
                      : fixAction.label}
                  </Button>
                )}
              </div>
            </div>
          </DialogFooter>
        )}
      </DialogFrame>
      {issue && tool ? <BodyPortal>{renderTool(issue, tool)}</BodyPortal> : null}
    </>
  );

  function renderTool(current: IssueRecord, open: OpenTool) {
    if (open.kind === 'reidentify') {
      return (
        <ReidentifyModal
          trackId={current.entity_id}
          trackTitle={String(snapshot.title || current.title)}
          artistName={String(snapshot.artist_name || '')}
          albumTitle={String(snapshot.album_title || '')}
          imageUrl={getIssueArtwork(snapshot)}
          onClose={closeTool}
        />
      );
    }
    if (open.kind === 'art') {
      return (
        <ArtPicker
          target={open.target}
          subtitle={open.subtitle}
          onApplied={() => setOfferResolve(true)}
          onClose={closeTool}
        />
      );
    }
    return (
      <RedownloadModal
        track={open.track}
        album={open.album}
        artistName={String(snapshot.artist_name || '')}
        onReload={refresh}
        onClose={closeTool}
      />
    );
  }

  function buildMenuItems(): MenuItem[] {
    if (!issue) return [];
    const items: MenuItem[] = [];
    if (isAdmin) {
      if (issue.status === 'open') {
        items.push({
          key: 'progress',
          label: t('issues.detail.menu.markInProgress', { defaultValue: 'Mark in progress' }),
          onSelect: () => setStatus('in_progress'),
        });
      }
      if (isActive(issue.status)) {
        items.push({
          key: 'dismiss',
          label: t('issues.detail.menu.dismiss', { defaultValue: 'Dismiss' }),
          onSelect: () => setStatus('dismissed'),
        });
      } else {
        items.push({
          key: 'reopen',
          label: t('issues.detail.menu.reopen', { defaultValue: 'Reopen' }),
          onSelect: () => setStatus('open'),
        });
      }
      items.push({
        key: 'sep-priority',
        label: t('issues.common.priority', { defaultValue: 'Priority' }),
        heading: true,
      });
      for (const priority of ISSUE_PRIORITY_VALUES) {
        items.push({
          key: `priority-${priority}`,
          label: ISSUE_PRIORITY_META[priority].label,
          checked: getPriorityClassName(issue.priority) === priority,
          onSelect: () => setPriority(priority),
        });
      }
      if (issue.entity_type !== 'artist') {
        items.push({
          key: 'sep-album',
          label: t('issues.detail.menu.album', { defaultValue: 'Album' }),
          heading: true,
        });
        items.push({
          key: 'download',
          label: downloadWorkflowMutation.isPending
            ? t('issues.common.loading', { defaultValue: 'Loading…' })
            : t('issues.detail.menu.downloadAlbum', { defaultValue: 'Download album' }),
          onSelect: () => downloadWorkflowMutation.mutate(albumWorkflowInput),
        });
        items.push({
          key: 'wishlist',
          label: t('issues.detail.menu.addToWishlist', {
            defaultValue: 'Add album to wishlist',
          }),
          onSelect: () => wishlistWorkflowMutation.mutate(albumWorkflowInput),
        });
      }
      items.push({
        key: 'delete',
        label: t('issues.detail.menu.deleteIssue', { defaultValue: 'Delete issue' }),
        danger: true,
        onSelect: () => void removeIssue(),
      });
    } else if (isReporter && isActive(issue.status)) {
      items.push({
        key: 'edit',
        label: t('issues.detail.menu.edit', { defaultValue: 'Edit' }),
        onSelect: () =>
          setDraft({ title: issue.title, description: String(issue.description || '') }),
      });
    }
    if (!isAdmin && isReporter && issue.status === 'open') {
      items.push({
        key: 'withdraw',
        label: t('issues.detail.menu.withdraw', { defaultValue: 'Withdraw report' }),
        danger: true,
        onSelect: () => void removeIssue(),
      });
    }
    return items;
  }

  function setStatus(status: IssueStatus) {
    updateMutation.mutate({ status });
  }

  function setPriority(priority: IssuePriority) {
    if (issue && getPriorityClassName(issue.priority) !== priority) {
      updateMutation.mutate({ priority });
    }
  }

  function renderIssueDetailContent() {
    if (queryLoading) {
      return (
        <div className={styles.issuesLoading}>
          <Spinner size={20} tone="soft" />
          {t('issues.detail.loading', { defaultValue: 'Loading issue details...' })}
        </div>
      );
    }

    if (queryError) {
      return (
        <EmptyState
          title={t('issues.detail.loadFailed', { defaultValue: 'Failed to load issue' })}
          description={
            queryError instanceof Error
              ? queryError.message
              : t('issues.common.unknownError', { defaultValue: 'Unknown error' })
          }
        />
      );
    }

    if (!issue) {
      return null;
    }

    const categoryMeta = getIssueCategoryMeta(issue.category) || ISSUE_CATEGORY_META.other;
    const artwork = getIssueArtwork(snapshot);
    const itemName = getEntityName(issue, snapshot);
    const itemContext = getItemContext(issue, snapshot);
    const reporter =
      issue.reporter_name || (isReporter ? t('issues.detail.you', { defaultValue: 'You' }) : '');
    const eyebrow = [categoryMeta.label, reporter, formatIssueAgo(issue.created_at)]
      .filter(Boolean)
      .join(' · ');
    const followers = formatFollowers(
      (issue.followers ?? []).map((f) => String(f.follower_name || '')),
    );
    const priority = getPriorityClassName(issue.priority);

    return (
      <>
        <div className={styles.threadHero}>
          <Show
            when={artwork}
            fallback={<div className={styles.threadHeroArtPlaceholder}>{categoryMeta.icon}</div>}
          >
            <img
              className={`${styles.threadHeroArt} ${issue.entity_type === 'artist' ? styles.threadHeroArtRound : ''}`}
              src={artwork}
              alt=""
            />
          </Show>
          <div className={styles.threadHeroInfo}>
            <div className={styles.threadEyebrow} title={formatIssueDate(issue.created_at)}>
              {eyebrow}
            </div>
            <Show when={!draft}>
              <div className={styles.threadTitle}>{issue.title}</div>
            </Show>
            <div className={styles.threadItem}>
              <span className={styles.threadItemType}>{getEntityLabel(issue.entity_type)}</span>
              <span className={styles.threadItemName}>{itemName}</span>
              <Show when={itemContext}>
                <span className={styles.threadItemContext}> · {itemContext}</span>
              </Show>
            </div>
            <div className={styles.threadItemLinks}>
              <Show when={artistLink && !presence.removed}>
                <button
                  type="button"
                  className={styles.threadLink}
                  onClick={() => openArtistPage()}
                >
                  {openEntityLabel(issue.entity_type)}
                </button>
              </Show>
              <Show when={presence.removed}>
                <span className={styles.threadRemoved}>
                  {t('issues.detail.itemRemoved', {
                    defaultValue: 'Item removed from the library',
                  })}
                </span>
              </Show>
            </div>
          </div>
          <div className={styles.threadHeroSide}>
            <span
              className={`${statusStyles.issueStatusBadge} ${getStatusClassName(issue.status)}`}
            >
              {formatStatusLabel(issue.status)}
            </span>
            <Show when={priority !== 'normal'}>
              <span className={styles.threadPriority}>
                <span
                  className={`${statusStyles.issuePriorityDot} ${getPriorityDotClassName(priority)}`}
                />
                {ISSUE_PRIORITY_TITLES[priority].label}
              </span>
            </Show>
          </div>
        </div>

        <Show when={followers}>
          <div className={styles.threadFollowers}>{followers}</div>
        </Show>

        {draft ? (
          <form
            className={styles.ownerEdit}
            aria-label={t('issues.detail.editReportLabel', { defaultValue: 'Edit your report' })}
            onSubmit={(event) => {
              event.preventDefault();
              if (draft.title.trim()) {
                updateMutation.mutate({
                  title: draft.title.trim(),
                  description: draft.description.trim(),
                });
              }
            }}
          >
            <label className={styles.ownerEditLabel}>
              {t('issues.detail.titleField', { defaultValue: 'Title' })}
              <input
                className={styles.ownerEditInput}
                value={draft.title}
                maxLength={200}
                autoFocus
                onChange={(event) => setDraft({ ...draft, title: event.target.value })}
              />
            </label>
            <label className={styles.ownerEditLabel}>
              {t('issues.detail.detailsField', { defaultValue: 'Details' })}
              <textarea
                className={styles.threadReply}
                value={draft.description}
                maxLength={2000}
                rows={4}
                onChange={(event) => setDraft({ ...draft, description: event.target.value })}
              />
            </label>
            <div className={styles.ownerEditActions}>
              <button type="button" className={styles.quietButton} onClick={() => setDraft(null)}>
                {t('issues.common.cancel', { defaultValue: 'Cancel' })}
              </button>
              <Button
                className={styles.modalButtonPrimary}
                type="submit"
                disabled={!draft.title.trim() || updateMutation.isPending}
              >
                {updateMutation.isPending
                  ? t('issues.detail.saving', { defaultValue: 'Saving…' })
                  : t('issues.common.save', { defaultValue: 'Save' })}
              </Button>
            </div>
          </form>
        ) : null}

        <Show when={offerResolve && isAdmin && isActive(issue.status)}>
          <div className={styles.threadOffer} role="status">
            <span>{t('issues.detail.didItFix', { defaultValue: 'Did that fix it?' })}</span>
            <div className={styles.threadOfferActions}>
              <button
                type="button"
                className={styles.quietButton}
                onClick={() => setOfferResolve(false)}
              >
                {t('issues.detail.notYet', { defaultValue: 'Not yet' })}
              </button>
              <Button
                className={styles.modalButtonPrimary}
                type="button"
                disabled={busy}
                onClick={() => updateMutation.mutate({ status: 'resolved' })}
              >
                {t('issues.detail.markResolved', { defaultValue: 'Mark resolved' })}
              </Button>
            </div>
          </div>
        </Show>

        <ol
          className={styles.thread}
          aria-label={t('issues.detail.threadLabel', { defaultValue: 'Thread' })}
        >
          <ThreadComment
            author={reporter || t('issues.detail.reporter', { defaultValue: 'Reporter' })}
            when={issue.created_at}
            body={issue.description || ''}
            emptyText={t('issues.detail.noDetails', { defaultValue: 'No details given' })}
          />
          <Show when={issue.admin_response && !hasComment(issue.comments, issue.admin_response)}>
            <ThreadComment
              author={t('issues.detail.admin', { defaultValue: 'Admin' })}
              when={issue.updated_at}
              body={issue.admin_response || ''}
            />
          </Show>
          {(issue.comments ?? []).map((comment) =>
            comment.kind === 'event' ? (
              <li key={comment.id} className={styles.threadEvent}>
                <span className={styles.threadEventDot} aria-hidden="true" />
                <span>
                  <strong>
                    {comment.author_name || t('issues.detail.someone', { defaultValue: 'Someone' })}
                  </strong>{' '}
                  {comment.body}
                </span>
                <span className={styles.threadWhen}>{formatIssueAgo(comment.created_at)}</span>
              </li>
            ) : (
              <ThreadComment
                key={comment.id}
                author={
                  comment.author_name || t('issues.detail.someone', { defaultValue: 'Someone' })
                }
                when={comment.created_at}
                body={comment.body}
              />
            ),
          )}
        </ol>

        <textarea
          className={styles.threadReply}
          id="issue-detail-reply-input"
          aria-label={t('issues.detail.replyLabel', { defaultValue: 'Reply' })}
          value={reply}
          onChange={(event) => setReply(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
              event.preventDefault();
              sendReply();
            }
          }}
          placeholder={
            isAdmin
              ? t('issues.detail.replyPlaceholderAdmin', { defaultValue: 'Reply to the reporter…' })
              : t('issues.detail.replyPlaceholder', { defaultValue: 'Add a reply…' })
          }
          maxLength={4000}
          rows={3}
        />

        <ItemDetails issue={issue} snapshot={snapshot} />
      </>
    );
  }
}

interface EnhancedPayload {
  success?: boolean;
  albums?: EnhancedAlbum[];
}

/** is the reported item still in the artist's library listing */
export function findItem(issue: IssueRecord, payload: EnhancedPayload): ItemPresence {
  if (!payload.success) return { checked: true, removed: true };
  if (issue.entity_type === 'artist') return { checked: true, removed: false };
  const albums = payload.albums ?? [];
  if (issue.entity_type === 'album') {
    const album = albums.find((a) => String(a.id) === String(issue.entity_id));
    return { checked: true, removed: !album, album };
  }
  for (const album of albums) {
    const track = (album.tracks ?? []).find((t) => String(t.id) === String(issue.entity_id));
    if (track) return { checked: true, removed: false, album, track };
  }
  // not under this artist any more: deleted, or re-filed somewhere else
  return { checked: true, removed: true };
}

function artTarget(
  issue: IssueRecord,
  snapshot: IssueSnapshot,
): { target: ArtPickerTarget; subtitle: string } | null {
  if (issue.entity_type === 'artist') {
    return {
      target: { kind: 'artist', id: issue.entity_id },
      subtitle: i18nT('issues.detail.artSubtitle', {
        defaultValue: '{{name}} · applies to SoulSync, your server, and artist.jpg on disk',
        name: String(snapshot.name || ''),
      }),
    };
  }
  const albumId = issue.entity_type === 'album' ? issue.entity_id : snapshot.album_id;
  if (albumId == null || albumId === '') return null;
  const albumTitle = String(
    (issue.entity_type === 'album' ? snapshot.title : snapshot.album_title) || '',
  );
  const artistName = String(snapshot.artist_name || '');
  return {
    target: { kind: 'album', id: albumId, artistName, albumTitle },
    subtitle: [artistName, albumTitle].filter(Boolean).join(' · '),
  };
}

function getItemContext(issue: IssueRecord, snapshot: IssueSnapshot): string {
  if (issue.entity_type === 'track') {
    return [snapshot.artist_name, snapshot.album_title].filter(Boolean).map(String).join(' · ');
  }
  if (issue.entity_type === 'album') return String(snapshot.artist_name || '');
  return '';
}

function hasComment(comments: IssueComment[] | undefined, body: string | null | undefined) {
  const text = String(body || '').trim();
  return (comments ?? []).some((c) => c.kind !== 'event' && c.body.trim() === text);
}

function isActive(status: string) {
  return status === 'open' || status === 'in_progress';
}

function ThreadComment({
  author,
  body,
  emptyText,
  when,
}: {
  author: string;
  body: string;
  emptyText?: string;
  when?: string | null;
}) {
  return (
    <li className={styles.threadComment}>
      <span className={styles.threadAvatar} aria-hidden="true">
        {(author.trim()[0] || '?').toUpperCase()}
      </span>
      <div className={styles.threadCommentMain}>
        <div className={styles.threadCommentHead}>
          <span className={styles.threadAuthor}>{author}</span>
          <span className={styles.threadWhen} title={formatIssueDate(when)}>
            {formatIssueAgo(when)}
          </span>
        </div>
        <div className={body ? styles.threadBody : styles.threadBodyEmpty}>{body || emptyText}</div>
      </div>
    </li>
  );
}

interface MenuItem {
  key: string;
  label: ReactNode;
  onSelect?: () => void;
  danger?: boolean;
  checked?: boolean;
  /** a small section label, not clickable */
  heading?: boolean;
}

/**
 * the ⋯ menu. it lives inside the dialog on purpose: a body-level popup
 * counts as an outside press for the modal and would close it.
 */
function IssueMenu({ items, disabled }: { items: MenuItem[]; disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', onDown, true);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('mousedown', onDown, true);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [open]);

  return (
    <div className={styles.menuRoot} ref={rootRef}>
      <button
        type="button"
        className={styles.menuTrigger}
        aria-label={i18nT('issues.detail.moreActions', { defaultValue: 'More actions' })}
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((value) => !value)}
      >
        ⋯
      </button>
      {open ? (
        <div className={styles.menuPopup} role="menu">
          {items.map((item) =>
            item.heading ? (
              <div key={item.key} className={styles.menuHeading}>
                {item.label}
              </div>
            ) : (
              <button
                key={item.key}
                type="button"
                role={item.checked === undefined ? 'menuitem' : 'menuitemradio'}
                aria-checked={item.checked}
                className={`${styles.menuItem} ${item.danger ? styles.menuItemDanger : ''}`}
                onClick={() => {
                  setOpen(false);
                  item.onSelect?.();
                }}
              >
                <span>{item.label}</span>
                {item.checked ? <span aria-hidden="true">✓</span> : null}
              </button>
            ),
          )}
        </div>
      ) : null}
    </div>
  );
}

/** the snapshot the report captured, folded away so the thread leads */
function ItemDetails({ issue, snapshot }: { issue: IssueRecord; snapshot: IssueSnapshot }) {
  const { t } = useTranslation();
  const externalLinks = getExternalLinks(snapshot);
  const trackMetaItems = getTrackMetaItems(snapshot);
  const trackRows = Array.isArray(snapshot.tracks) ? snapshot.tracks : [];
  const albumMetaParts = getAlbumMetaParts(issue, snapshot);
  const genreTags = Array.isArray(snapshot.genres) ? snapshot.genres.slice(0, 5) : [];
  const hasAnything =
    externalLinks.length ||
    trackMetaItems.length ||
    trackRows.length ||
    albumMetaParts.length ||
    genreTags.length ||
    snapshot.file_path;
  if (!hasAnything) return null;

  return (
    <details className={styles.itemDetails}>
      <summary className={styles.itemDetailsSummary}>
        {t('issues.detail.asReported', { defaultValue: 'As it was when reported' })}
        <span className={styles.itemDetailsDate}>{formatIssueDate(issue.created_at)}</span>
      </summary>
      <div className={styles.itemDetailsBody}>
        <Show when={albumMetaParts.length > 0}>
          <div className={styles.issueHeroMeta}>{albumMetaParts.join(' · ')}</div>
        </Show>
        <Show when={genreTags.length}>
          <div className={styles.issueHeroGenres}>
            {genreTags.map((genre) => (
              <span className={styles.issueHeroGenreTag} key={String(genre)}>
                {String(genre)}
              </span>
            ))}
          </div>
        </Show>
        <Show when={externalLinks.length}>
          <div className={styles.issueExternalLinks}>
            {externalLinks.map((link) => (
              <Show
                key={`${link.service}-${link.type}-${link.label}`}
                when={link.url}
                fallback={
                  <span
                    className={`${styles.issueExternalLink} ${styles[link.className]}`}
                    title={t('issues.detail.externalLinkTitle', {
                      defaultValue: '{{service}} {{type}}: {{id}}',
                      service: link.service,
                      type: link.type,
                      id: link.id,
                    })}
                  >
                    <span className={styles.issueExternalLinkService}>{link.service}</span>
                    <span className={styles.issueExternalLinkType}>{link.type}</span>
                  </span>
                }
              >
                <a
                  className={`${styles.issueExternalLink} ${styles[link.className]}`}
                  href={link.url}
                  target="_blank"
                  rel="noreferrer"
                  title={link.label}
                >
                  <span className={styles.issueExternalLinkService}>{link.service}</span>
                  <span className={styles.issueExternalLinkType}>{link.type}</span>
                </a>
              </Show>
            ))}
          </div>
        </Show>

        <Show when={issue.entity_type === 'track' && trackMetaItems.length > 0}>
          <div className={styles.issueDetailSection}>
            <div className={styles.issueDetailSectionTitle}>
              {t('issues.detail.trackDetails', { defaultValue: 'Track Details' })}
            </div>
            <div className={styles.issueDetailMetaGrid}>
              {trackMetaItems.map((item) => (
                <div className={styles.issueMetaItem} key={item.label}>
                  <span className={styles.issueMetaIcon}>{item.icon}</span>
                  <span className={styles.issueMetaLabel}>{item.label}</span>
                  <span className={styles.issueMetaValue}>{item.value}</span>
                </div>
              ))}
            </div>
          </div>
        </Show>

        <Show when={snapshot.file_path}>
          {(filePath) => (
            <div className={styles.issueDetailSection}>
              <div className={styles.issueDetailSectionTitle}>
                {t('issues.detail.filePath', { defaultValue: 'File Path' })}
              </div>
              <div className={styles.issueDetailFilepath}>{String(filePath)}</div>
            </div>
          )}
        </Show>

        <Show when={trackRows.length}>
          <div className={styles.issueDetailSection}>
            <div className={styles.issueDetailSectionTitle}>
              {t('issues.detail.trackListing', { defaultValue: 'Track Listing' })}{' '}
              <span className={styles.issueDetailSectionCount}>
                {t('issues.detail.trackCount', {
                  defaultValue: '{{count}} tracks',
                  defaultValue_one: '{{count}} track',
                  count: trackRows.length,
                })}
              </span>
            </div>
            <div className={styles.issueDetailTracklist}>{renderTrackListing(trackRows)}</div>
          </div>
        </Show>
      </div>
    </details>
  );
}

function notify(message: string, type: 'success' | 'error' | 'warning' | 'info' = 'info') {
  window.showToast?.(message, type);
}

function notifyError(error: unknown) {
  notify(
    error instanceof Error
      ? error.message
      : i18nT('issues.common.somethingWentWrong', { defaultValue: 'Something went wrong' }),
    'error',
  );
}

function renderTrackListing(trackRows: IssueTrackRow[]) {
  const nodes: ReactNode[] = [];
  let lastDisc: number | null = null;
  const hasMultiDisc = trackRows.some((track) => Number(track.disc_number || 1) > 1);

  trackRows.forEach((track, index) => {
    const disc = Number(track.disc_number || 1);
    if (hasMultiDisc && disc !== lastDisc) {
      nodes.push(
        <div className={styles.issueDetailTracklistDisc} key={`disc-${disc}-${index}`}>
          {i18nT('issues.detail.disc', { defaultValue: 'Disc {{number}}', number: disc })}
        </div>,
      );
      lastDisc = disc;
    }

    const format = String(track.format || '').toUpperCase();
    const bitrateValue = typeof track.bitrate === 'number' ? track.bitrate : Number(track.bitrate);
    const bitrate = Number.isFinite(bitrateValue) && bitrateValue > 0 ? `${bitrateValue}k` : '';
    const duration = formatDuration(track.duration);
    const formatClassName = getTrackFormatClassName(format);
    const bitrateClassName = getTrackBitrateClassName(bitrateValue, format);
    nodes.push(
      <div
        className={styles.issueDetailTracklistRow}
        key={String(track.id || `${track.title}-${index}`)}
      >
        <span className={styles.issueDetailTracklistNum}>{String(track.track_number || '-')}</span>
        <span className={styles.issueDetailTracklistTitle}>
          {String(track.title || i18nT('issues.helpers.unknown', { defaultValue: 'Unknown' }))}
        </span>
        <span className={styles.issueDetailTracklistDur}>{duration}</span>
        <span className={styles.issueDetailTracklistMeta}>
          <Show when={format}>
            <span className={`${styles.issueTrackBadge} ${formatClassName}`}>{format}</span>
          </Show>
          <Show when={bitrate}>
            <span className={`${styles.issueTrackBadge} ${bitrateClassName}`}>{bitrate}</span>
          </Show>
        </span>
      </div>,
    );
  });

  return nodes;
}

function getPriorityDotClassName(priority: string) {
  if (priority === 'high') return statusStyles.issuePriorityHigh;
  if (priority === 'low') return statusStyles.issuePriorityLow;
  return statusStyles.issuePriorityNormal;
}

function getTrackFormatClassName(format: string) {
  const lower = format.toLowerCase();
  if (lower === 'flac') return styles.issueTrackBadgeFlac;
  if (lower === 'mp3') return styles.issueTrackBadgeMp3;
  return styles.issueTrackBadgeOther;
}

function getTrackBitrateClassName(bitrate: number, format: string) {
  const lower = format.toLowerCase();
  if (!Number.isFinite(bitrate) || bitrate <= 0) return styles.issueTrackBadgeOther;
  if (bitrate >= 320 || lower === 'flac') return styles.issueTrackBadgeHigh;
  if (bitrate >= 192) return styles.issueTrackBadgeMedium;
  return styles.issueTrackBadgeLow;
}

function getStatusClassName(status: string) {
  if (status === 'in_progress') return statusStyles.issueStatusProgress;
  if (status === 'resolved') return statusStyles.issueStatusResolved;
  if (status === 'dismissed') return statusStyles.issueStatusDismissed;
  return statusStyles.issueStatusOpen;
}

function formatDuration(value: unknown): string {
  const duration = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(duration) || duration <= 0) return '';
  const seconds = duration > 10000 ? Math.floor(duration / 1000) : Math.floor(duration);
  const minutes = Math.floor(seconds / 60);
  const remaining = seconds % 60;
  return `${minutes}:${String(remaining).padStart(2, '0')}`;
}

/** "Open track →", in the item's own words */
function openEntityLabel(entityType: IssueRecord['entity_type']): string {
  if (entityType === 'game') {
    return i18nT('issues.detail.open.game', { defaultValue: 'Open game →' });
  }
  if (entityType === 'track') {
    return i18nT('issues.detail.open.track', { defaultValue: 'Open track →' });
  }
  if (entityType === 'album') {
    return i18nT('issues.detail.open.album', { defaultValue: 'Open album →' });
  }
  return i18nT('issues.detail.open.artist', { defaultValue: 'Open artist →' });
}

/** the words a link's badge prints beside the service's name */
const LINK_TYPE_WORDS = {
  get artist() {
    return i18nT('issues.links.artist', { defaultValue: 'Artist' });
  },
  get album() {
    return i18nT('issues.links.album', { defaultValue: 'Album' });
  },
  get track() {
    return i18nT('issues.links.track', { defaultValue: 'Track' });
  },
  get release() {
    return i18nT('issues.links.release', { defaultValue: 'Release' });
  },
  get recording() {
    return i18nT('issues.links.recording', { defaultValue: 'Recording' });
  },
};

function getExternalLinks(snapshot: ReturnType<typeof parseSnapshot>) {
  const links: Array<{
    className:
      | 'issueExternalLinkSpotify'
      | 'issueExternalLinkMusicBrainz'
      | 'issueExternalLinkDeezer'
      | 'issueExternalLinkTidal'
      | 'issueExternalLinkQobuz';
    id?: string | number;
    label: string;
    service: string;
    type: string;
    url?: string;
  }> = [];
  const link = (
    className: (typeof links)[number]['className'],
    service: string,
    type: string,
    url?: string,
    id?: string | number,
  ) => ({ className, id, label: `${service} ${type}`, service, type, url });
  if (snapshot.spotify_artist_id) {
    links.push(
      link(
        'issueExternalLinkSpotify',
        'Spotify',
        LINK_TYPE_WORDS.artist,
        `https://open.spotify.com/artist/${snapshot.spotify_artist_id}`,
      ),
    );
  }
  if (snapshot.spotify_album_id) {
    links.push(
      link(
        'issueExternalLinkSpotify',
        'Spotify',
        LINK_TYPE_WORDS.album,
        `https://open.spotify.com/album/${snapshot.spotify_album_id}`,
      ),
    );
  }
  if (snapshot.spotify_track_id) {
    links.push(
      link(
        'issueExternalLinkSpotify',
        'Spotify',
        LINK_TYPE_WORDS.track,
        `https://open.spotify.com/track/${snapshot.spotify_track_id}`,
      ),
    );
  }
  if (snapshot.artist_musicbrainz_id) {
    links.push(
      link(
        'issueExternalLinkMusicBrainz',
        'MusicBrainz',
        LINK_TYPE_WORDS.artist,
        `https://musicbrainz.org/artist/${snapshot.artist_musicbrainz_id}`,
      ),
    );
  }
  if (snapshot.musicbrainz_release_id) {
    links.push(
      link(
        'issueExternalLinkMusicBrainz',
        'MusicBrainz',
        LINK_TYPE_WORDS.release,
        `https://musicbrainz.org/release/${snapshot.musicbrainz_release_id}`,
      ),
    );
  }
  if (snapshot.musicbrainz_recording_id) {
    links.push(
      link(
        'issueExternalLinkMusicBrainz',
        'MusicBrainz',
        LINK_TYPE_WORDS.recording,
        `https://musicbrainz.org/recording/${snapshot.musicbrainz_recording_id}`,
      ),
    );
  }
  if (snapshot.artist_deezer_id) {
    links.push(
      link(
        'issueExternalLinkDeezer',
        'Deezer',
        LINK_TYPE_WORDS.artist,
        `https://www.deezer.com/artist/${snapshot.artist_deezer_id}`,
      ),
    );
  }
  if (snapshot.album_deezer_id) {
    links.push(
      link(
        'issueExternalLinkDeezer',
        'Deezer',
        LINK_TYPE_WORDS.album,
        `https://www.deezer.com/album/${snapshot.album_deezer_id}`,
      ),
    );
  }
  if (snapshot.track_deezer_id) {
    links.push(
      link(
        'issueExternalLinkDeezer',
        'Deezer',
        LINK_TYPE_WORDS.track,
        `https://www.deezer.com/track/${snapshot.track_deezer_id}`,
      ),
    );
  }
  if (snapshot.artist_tidal_id) {
    links.push(
      link(
        'issueExternalLinkTidal',
        'Tidal',
        LINK_TYPE_WORDS.artist,
        `https://listen.tidal.com/artist/${snapshot.artist_tidal_id}`,
      ),
    );
  }
  if (snapshot.album_tidal_id) {
    links.push(
      link(
        'issueExternalLinkTidal',
        'Tidal',
        LINK_TYPE_WORDS.album,
        `https://listen.tidal.com/album/${snapshot.album_tidal_id}`,
      ),
    );
  }
  if (snapshot.artist_qobuz_id) {
    links.push(
      link(
        'issueExternalLinkQobuz',
        'Qobuz',
        LINK_TYPE_WORDS.artist,
        undefined,
        snapshot.artist_qobuz_id,
      ),
    );
  }
  if (snapshot.album_qobuz_id) {
    links.push(
      link(
        'issueExternalLinkQobuz',
        'Qobuz',
        LINK_TYPE_WORDS.album,
        undefined,
        snapshot.album_qobuz_id,
      ),
    );
  }
  return links;
}

function getAlbumMetaParts(
  issue: IssueRecord,
  snapshot: ReturnType<typeof parseSnapshot>,
): string[] {
  if (issue.entity_type === 'artist') return [];

  const parts: string[] = [];
  if (snapshot.year) parts.push(String(snapshot.year));
  if (snapshot.record_type) {
    const recordType = String(snapshot.record_type);
    parts.push(releaseTypeLabel(recordType));
  }

  const trackCount =
    issue.entity_type === 'album' ? snapshot.track_count : snapshot.album_track_count;
  if (trackCount) {
    parts.push(
      i18nT('issues.detail.trackCount', {
        defaultValue: '{{count}} tracks',
        defaultValue_one: '{{count}} track',
        count: Number(trackCount),
      }),
    );
  }
  if (snapshot.label) parts.push(String(snapshot.label));

  return parts;
}

function getTrackMetaItems(snapshot: ReturnType<typeof parseSnapshot>) {
  const items: Array<{ icon: string; label: string; value: string }> = [];
  if (snapshot.track_number) {
    items.push({
      icon: '#',
      label: i18nT('issues.detail.meta.track', { defaultValue: 'Track' }),
      value: String(snapshot.track_number),
    });
  }
  const duration = formatDuration(snapshot.duration);
  if (duration) {
    items.push({
      icon: 'T',
      label: i18nT('issues.detail.meta.duration', { defaultValue: 'Duration' }),
      value: duration,
    });
  }
  if (snapshot.format) {
    items.push({
      icon: 'F',
      label: i18nT('issues.detail.meta.format', { defaultValue: 'Format' }),
      value: String(snapshot.format),
    });
  }
  if (snapshot.bitrate)
    items.push({
      icon: 'B',
      label: i18nT('issues.detail.meta.bitrate', { defaultValue: 'Bitrate' }),
      value: `${snapshot.bitrate} kbps`,
    });
  if (snapshot.bpm) {
    items.push({
      icon: 'M',
      label: i18nT('issues.detail.meta.bpm', { defaultValue: 'BPM' }),
      value: String(snapshot.bpm),
    });
  }
  if (snapshot.quality)
    items.push({
      icon: 'Q',
      label: i18nT('issues.detail.meta.quality', { defaultValue: 'Quality' }),
      value: String(snapshot.quality),
    });
  return items;
}

/** "Album", "Single", "EP" — the words the release types are shown in */
function releaseTypeLabel(recordType: string): string {
  const lower = recordType.toLowerCase();
  if (lower === 'album') {
    return i18nT('issues.releaseTypes.album', { defaultValue: 'Album' });
  }
  if (lower === 'single') {
    return i18nT('issues.releaseTypes.single', { defaultValue: 'Single' });
  }
  if (lower === 'ep') return i18nT('issues.releaseTypes.ep', { defaultValue: 'EP' });
  if (lower === 'compilation') {
    return i18nT('issues.releaseTypes.compilation', { defaultValue: 'Compilation' });
  }
  return recordType.charAt(0).toUpperCase() + recordType.slice(1);
}

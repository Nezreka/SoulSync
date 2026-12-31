/**
 * The review-queue actions: play, compare, audit, approve, delete, recover —
 * and their bulk equivalents.
 *
 * Two parallel families on purpose, because the two item types are genuinely
 * different things: an UNVERIFIED row is a file that WAS imported and needs
 * confirming, keyed by library_history id; a QUARANTINED entry was never
 * imported at all and lives only as a file plus a sidecar, keyed by entry id.
 * They hit different endpoints and their confirm copy differs accordingly.
 */

import { t as i18nT } from '@/i18n';
import { openWrongSongSearch } from '@/routes/library/-ui/interactive-search-host';
import { approveQuarantined } from '@/shell/quarantine-approve';

import type { QuarantineApproveResult } from './-adl.api';
import type { AdlDeletedEntry, AdlDownload, AdlQuarantineEntry } from './-adl.types';

import {
  purgeDeletedFiles,
  quarantineApprove,
  quarantineClear,
  quarantineCompareStream,
  quarantineDelete,
  quarantineDeleteMany,
  quarantineEntry,
  quarantineIds,
  quarantineIdsInLibrary,
  quarantinePlay,
  quarantineRecover,
  restoreDeletedFiles,
  verificationApprove,
  verificationCleanOrphans,
  verificationCompareStream,
  verificationDelete,
  verificationEntry,
  verificationPlay,
  verificationWrongSong,
} from './-adl.api';
import { IN_LIBRARY_KIND, type QuarantineKind, verificationHistoryId } from './-adl.helpers';
import { ADL_DONE_STATUSES, ADL_REVIEW_STATUSES } from './-adl.types';

const toast = (message: string, type: string) => window.showToast?.(message, type);

/** Surface the server's error message (extracted by readJson on HTTP 4xx/5xx) instead of a generic label. */
function errMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message.trim() ? error.message : fallback;
}

/**
 * Play a file through the real media player.
 *
 * The player chrome is filled BEFORE the request so the user sees what is
 * loading; the vanilla used the full player rather than a bare Audio element
 * specifically so a re-render could not wipe playback out.
 */
async function playThroughPlayer(
  info: Record<string, unknown>,
  request: () => Promise<{ success?: boolean; error?: string }>,
): Promise<void> {
  try {
    window.setTrackInfo?.(info);
    window.showLoadingAnimation?.();
    const data = await request();
    if (!data.success)
      throw new Error(
        data.error ||
          i18nT('downloads.actions.playbackFailed', { defaultValue: 'Playback failed' }),
      );
    await window.startAudioPlayback?.();
  } catch (error) {
    window.hideLoadingAnimation?.();
    toast(
      i18nT('downloads.actions.playbackFailedDetail', {
        defaultValue: 'Playback failed: {{error}}',
        error: (error as Error).message,
      }),
      'error',
    );
  }
}

/**
 * Find a comparison candidate and stream it.
 *
 * Server-side on purpose: the local file's duration guides the ranking, which
 * is what stops a ten-hour YouTube loop winning the match.
 */
async function compareThroughPlayer(
  request: () => Promise<{ success?: boolean; error?: string; result?: unknown }>,
  setBusy?: (busy: boolean) => void,
  playContext?: { type: 'quarantine' | 'review' },
): Promise<void> {
  setBusy?.(true);
  try {
    const data = await request();
    if (data.success && data.result && typeof window.startStream === 'function') {
      const payload =
        playContext && typeof data.result === 'object'
          ? { ...(data.result as Record<string, unknown>), play_context: playContext }
          : data.result;
      await window.startStream(payload);
    } else {
      toast(
        data.error ||
          i18nT('downloads.actions.noStreamCandidate', {
            defaultValue: 'No stream candidate found for comparison',
          }),
        'error',
      );
    }
  } catch (error) {
    toast(
      i18nT('downloads.actions.streamFailed', {
        defaultValue: 'Stream failed: {{error}}',
        error: (error as Error).message,
      }),
      'error',
    );
  }
  setBusy?.(false);
}

async function openAudit(
  request: () => Promise<{ success?: boolean; error?: string; entry?: unknown }>,
): Promise<void> {
  try {
    const data = await request();
    if (data.success && data.entry && typeof window.openDownloadAuditModal === 'function') {
      window.openDownloadAuditModal(data.entry);
    } else {
      toast(
        data.error ||
          i18nT('downloads.actions.auditDataUnavailable', {
            defaultValue: 'Audit data not available',
          }),
        'error',
      );
    }
  } catch {
    toast(
      i18nT('downloads.actions.auditLoadFailed', { defaultValue: 'Audit load failed' }),
      'error',
    );
  }
}

// ── Unverified (imported, needs confirming) ───────────────────────────────

export function unverifiedPlay(
  dl: AdlDownload | undefined,
  historyId: string,
  options?: { review?: boolean },
): Promise<void> {
  const isReview = options?.review !== false;
  return playThroughPlayer(
    {
      title: dl?.title || i18nT('downloads.actions.reviewTrack', { defaultValue: 'Review track' }),
      artist: dl?.artist || '',
      album: dl?.album || '',
      // Marks it as a local file so the player shows library chrome.
      is_library: true,
      image_url: dl?.artwork || null,
      // Verification playback checks whether the downloaded file is the right
      // song and must not be recorded in listening stats or scrobbles.
      ...(isReview ? { play_context: { type: 'review' } } : {}),
    },
    () => verificationPlay(historyId),
  );
}

export function unverifiedCompare(historyId: string, setBusy?: (busy: boolean) => void) {
  toast(
    i18nT('downloads.actions.searchingStreamComparison', {
      defaultValue: 'Searching stream for comparison…',
    }),
    'info',
  );
  return compareThroughPlayer(() => verificationCompareStream(historyId), setBusy, {
    type: 'review',
  });
}

export function unverifiedAudit(historyId: string) {
  return openAudit(() => verificationEntry(historyId));
}

export async function unverifiedApprove(historyId: string, onDone: () => void): Promise<void> {
  try {
    const data = await verificationApprove(historyId);
    if (data.success) {
      toast(
        i18nT('downloads.actions.markedHumanVerified', {
          defaultValue: 'Marked as human-verified 🛡✔',
        }),
        'success',
      );
      onDone();
    } else
      toast(
        data.error || i18nT('downloads.actions.approveFailed', { defaultValue: 'Approve failed' }),
        'error',
      );
  } catch (error) {
    toast(
      errMessage(
        error,
        i18nT('downloads.actions.approveFailed', { defaultValue: 'Approve failed' }),
      ),
      'error',
    );
  }
}

export async function unverifiedDelete(
  historyId: string,
  onDone: () => void,
  file?: string | null,
): Promise<void> {
  const name = file?.split(/[\\/]/).pop();
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('downloads.actions.deleteUnverifiedFileTitle', {
      defaultValue: 'Delete Unverified File',
    }),
    message: i18nT('downloads.actions.deleteUnverifiedMessage', {
      defaultValue:
        'This permanently deletes {{target}} from disk and removes the review entry. Cannot be undone.',
      target: name
        ? `"${name}"`
        : i18nT('downloads.actions.deleteTargetDownloadedFile', {
            defaultValue: 'the downloaded file',
          }),
    }),
    confirmText: i18nT('common.action.delete', { defaultValue: 'Delete' }),
    cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
    destructive: true,
  });
  if (!confirmed) return;
  try {
    const data = await verificationDelete(historyId);
    if (data.success) {
      if (data.file_deleted === false) {
        toast(
          data.other_file
            ? i18nT('downloads.actions.fileGoneOtherStays', {
                defaultValue:
                  'That file was gone already. The song has another file now, and it stays.',
              })
            : i18nT('downloads.actions.fileGoneEntryRemoved', {
                defaultValue: 'That file was gone already, so only the entry was removed.',
              }),
          'info',
        );
      } else
        toast(i18nT('downloads.actions.fileDeleted', { defaultValue: 'File deleted' }), 'success');
      onDone();
    } else
      toast(
        data.error || i18nT('downloads.actions.deleteFailed', { defaultValue: 'Delete failed' }),
        'error',
      );
  } catch (error) {
    toast(
      errMessage(error, i18nT('downloads.actions.deleteFailed', { defaultValue: 'Delete failed' })),
      'error',
    );
  }
}

/**
 * The file is the wrong song: it goes like a delete (and its source is
 * skipped from now on), the song that was asked for goes back on the
 * wishlist, and the interactive search opens on it to pick the right one.
 * Closing the search leaves the wishlist to keep hunting.
 */
export async function unverifiedWrongSong(
  historyId: string,
  asked: string,
  onDone: () => void,
): Promise<void> {
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('downloads.actions.wrongSongTitle', { defaultValue: 'Wrong song' }),
    message: i18nT('downloads.actions.wrongSongMessage', {
      defaultValue:
        'This deletes the file, skips where it came from next time, and opens a search for {{asked}} so you can pick the right one.',
      asked,
    }),
    confirmText: i18nT('downloads.actions.deleteAndSearch', { defaultValue: 'Delete and search' }),
    cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
    destructive: true,
  });
  if (!confirmed) return;
  try {
    const data = await verificationWrongSong(historyId);
    if (!data.success || !data.wishlist_track) {
      toast(
        data.error ||
          i18nT('downloads.actions.rejectFileFailed', {
            defaultValue: 'Could not reject the file',
          }),
        'error',
      );
      return;
    }
    const removed =
      data.file_deleted === false
        ? i18nT('downloads.actions.recordedFileGone', {
            defaultValue: 'The recorded file was already gone, so no file was deleted.',
          })
        : i18nT('downloads.actions.fileDeletedPeriod', { defaultValue: 'File deleted.' });
    toast(
      `${removed} ${i18nT('downloads.actions.wrongSongPickRight', {
        defaultValue: 'Pick the right one, or close and the wishlist keeps looking.',
      })}`,
      'success',
    );
    onDone();
    openWrongSongSearch(data.wishlist_track);
  } catch (error) {
    toast(
      (error as Error).message ||
        i18nT('downloads.actions.rejectFileFailed', {
          defaultValue: 'Could not reject the file',
        }),
      'error',
    );
  }
}

/** Every row the bulk actions apply to — the same set the ⚠ filter shows. */
export function reviewableHistoryIds(downloads: AdlDownload[]): string[] {
  return downloads
    .filter(
      (d) =>
        ADL_DONE_STATUSES.includes(d.status) &&
        ADL_REVIEW_STATUSES.includes(String(d.verification_status)),
    )
    .map((d) => verificationHistoryId(d))
    .filter((id): id is string => Boolean(id));
}

export async function approveAllUnverified(ids: string[], onDone: () => void): Promise<void> {
  if (!ids.length) return;
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('downloads.actions.approveUnverifiedFilesTitle', {
      defaultValue: 'Approve Unverified Files',
    }),
    message: i18nT('downloads.actions.approveUnverifiedFilesMessage', {
      count: ids.length,
      defaultValue_other:
        'Mark all {{count}} unverified entries as human-verified? The AcoustID scanner will skip them from now on.',
      defaultValue_one:
        'Mark all {{count}} unverified entries as human-verified? The AcoustID scanner will skip them from now on.',
    }),
    confirmText: i18nT('downloads.actions.approveAll', { defaultValue: 'Approve All' }),
    cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
  });
  if (!confirmed) return;

  let ok = 0;
  for (const id of ids) {
    try {
      const data = await verificationApprove(id);
      if (data.success) ok += 1;
    } catch {
      // Counted as a failure by omission; one bad row must not stop the rest.
    }
  }
  toast(
    i18nT('downloads.actions.approvedCount', {
      defaultValue: 'Approved {{ok}}/{{total}} entries 🛡✔',
      ok,
      total: ids.length,
    }),
    ok === ids.length ? 'success' : 'error',
  );
  onDone();
}

export async function deleteAllUnverified(ids: string[], onDone: () => void): Promise<void> {
  if (!ids.length) return;
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('downloads.actions.deleteUnverifiedFilesTitle', {
      defaultValue: 'Delete Unverified Files',
    }),
    message: i18nT('downloads.actions.deleteAllUnverifiedMessage', {
      count: ids.length,
      defaultValue_other:
        'This permanently deletes all {{count}} unverified files from disk and removes their review entries. Cannot be undone.',
      defaultValue_one:
        'This permanently deletes all {{count}} unverified files from disk and removes their review entries. Cannot be undone.',
    }),
    confirmText: i18nT('downloads.actions.deleteAll', { defaultValue: 'Delete All' }),
    cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
    destructive: true,
  });
  if (!confirmed) return;

  let ok = 0;
  let gone = 0;
  for (const id of ids) {
    try {
      const data = await verificationDelete(id);
      if (data.success) ok += 1;
      if (data.success && data.file_deleted === false) gone += 1;
    } catch {
      // As above.
    }
  }
  toast(
    i18nT('downloads.actions.deletedFilesCount', {
      defaultValue: 'Deleted {{deleted}}/{{total}} files',
      deleted: ok - gone,
      total: ids.length,
    }) +
      (gone
        ? i18nT('downloads.actions.deletedFilesGone', {
            count: gone,
            defaultValue_other: ' ({{count}} were gone already)',
            defaultValue_one: ' ({{count}} was gone already)',
          })
        : ''),
    ok === ids.length ? 'success' : 'error',
  );
  onDone();
}

/**
 * Drop review rows whose file is gone.
 *
 * Log rows only — it never deletes a file, and the server refuses outright if
 * the whole library looks offline, so a disconnected NAS cannot wipe the queue.
 */
export async function cleanOrphans(onDone: () => void): Promise<void> {
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('downloads.actions.cleanOrphansTitle', { defaultValue: 'Clean orphaned entries' }),
    message: i18nT('downloads.actions.cleanOrphansMessage', {
      defaultValue:
        'Remove review entries whose file no longer exists on disk (deleted, replaced, or re-downloaded elsewhere)? This removes only the stale log rows — it never deletes a file. It checks the filesystem first and refuses if your library looks offline.',
    }),
    confirmText: i18nT('downloads.actions.cleanUp', { defaultValue: 'Clean up' }),
    cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
  });
  if (!confirmed) return;
  try {
    const data = await verificationCleanOrphans();
    if (data.success) {
      const removed = data.removed ?? 0;
      toast(
        i18nT('downloads.actions.orphansRemoved', {
          count: removed,
          checked: data.checked ?? 0,
          defaultValue_other: 'Removed {{count}} orphaned entries (checked {{checked}})',
          defaultValue_one: 'Removed {{count}} orphaned entry (checked {{checked}})',
        }),
        'success',
      );
      onDone();
    } else
      toast(
        data.error || i18nT('downloads.actions.cleanUpFailed', { defaultValue: 'Clean-up failed' }),
        'error',
      );
  } catch (error) {
    toast(
      errMessage(
        error,
        i18nT('downloads.actions.cleanUpFailed', { defaultValue: 'Clean-up failed' }),
      ),
      'error',
    );
  }
}

// ── Quarantine (never imported) ───────────────────────────────────────────

export function quarantinePlayEntry(entry: AdlQuarantineEntry): Promise<void> {
  return playThroughPlayer(
    {
      // Suffixed so the player cannot be mistaken for the imported copy.
      title: i18nT('downloads.actions.quarantinedTitle', {
        defaultValue: '{{title}} (quarantined)',
        title:
          entry.expected_track ||
          entry.original_filename ||
          i18nT('downloads.actions.quarantinedFile', { defaultValue: 'Quarantined file' }),
      }),
      artist: entry.expected_artist || '',
      album: '',
      is_library: true,
      // Quarantine preview checks the file — never record in stats or scrobbles.
      play_context: { type: 'quarantine' },
    },
    () => quarantinePlay(entry.id),
  );
}

export function quarantineCompare(entry: AdlQuarantineEntry, setBusy?: (busy: boolean) => void) {
  toast(
    i18nT('downloads.actions.searchingStreamQuarantine', {
      defaultValue: 'Searching stream for "{{title}}"…',
      title: entry.expected_track || '',
    }),
    'info',
  );
  return compareThroughPlayer(() => quarantineCompareStream(entry.id), setBusy, {
    type: 'quarantine',
  });
}

export function quarantineAudit(entry: AdlQuarantineEntry) {
  // These files were never imported, so no real history row exists — the
  // backend synthesises a history-shaped entry from the sidecar.
  return openAudit(() => quarantineEntry(entry.id));
}

/**
 * One approve. When the page stops waiting the server still goes on, so a
 * timeout only counts as a failure while the file is still held (#3182).
 */
async function approveHeld(
  id: string,
  extra?: Record<string, unknown>,
): Promise<QuarantineApproveResult> {
  try {
    return await quarantineApprove(id, extra);
  } catch (error) {
    if (!(error instanceof Error && error.name === 'TimeoutError')) throw error;
    const held = await quarantineIds().catch(() => [id]);
    if (held.includes(id)) throw error;
    return { success: true };
  }
}

/** Settles once the list is loaded again, so the button is busy until its row goes. */
export async function quarantineApproveEntry(
  entry: AdlQuarantineEntry,
  onDone: () => void | Promise<void>,
): Promise<void> {
  try {
    const data = await approveQuarantined((extra) => approveHeld(entry.id, extra));
    if (!data) return;
    if (data.success) {
      const removed = data.removed_siblings?.length ?? 0;
      const extra = removed
        ? i18nT('downloads.actions.duplicateCandidatesRemoved', {
            count: removed,
            defaultValue_other: ' ({{count}} duplicate candidates removed)',
            defaultValue_one: ' ({{count}} duplicate candidate removed)',
          })
        : '';
      toast(
        i18nT('downloads.actions.approvedReimporting', {
          defaultValue: 'Approved — re-importing, will be marked human-verified 🛡✔',
        }) + extra,
        'success',
      );
      await onDone();
    } else
      toast(
        data.error || i18nT('downloads.actions.approveFailed', { defaultValue: 'Approve failed' }),
        'error',
      );
  } catch (error) {
    toast(
      errMessage(
        error,
        i18nT('downloads.actions.approveFailed', { defaultValue: 'Approve failed' }),
      ),
      'error',
    );
  }
}

/** The only option for a legacy sidecar with no embedded pipeline context. */
export async function quarantineRecoverEntry(
  entry: AdlQuarantineEntry,
  onDone: () => void | Promise<void>,
): Promise<void> {
  try {
    const data = await quarantineRecover(entry.id);
    if (data.success) {
      toast(
        i18nT('downloads.actions.movedToStaging', {
          defaultValue: 'Moved to Staging — finish via the Import page',
        }),
        'success',
      );
      await onDone();
    } else
      toast(
        data.error || i18nT('downloads.actions.recoverFailed', { defaultValue: 'Recover failed' }),
        'error',
      );
  } catch (error) {
    toast(
      errMessage(
        error,
        i18nT('downloads.actions.recoverFailed', { defaultValue: 'Recover failed' }),
      ),
      'error',
    );
  }
}

export async function quarantineDeleteEntry(
  entry: AdlQuarantineEntry,
  onDone: () => void,
): Promise<void> {
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('downloads.actions.deleteQuarantinedFileTitle', {
      defaultValue: 'Delete Quarantined File',
    }),
    message: i18nT('downloads.actions.deleteQuarantinedFileMessage', {
      defaultValue: 'This permanently removes the file and its metadata sidecar. Cannot be undone.',
    }),
    confirmText: i18nT('common.action.delete', { defaultValue: 'Delete' }),
    cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
    destructive: true,
  });
  if (!confirmed) return;
  try {
    const data = await quarantineDelete(entry.id);
    if (data.success) {
      toast(
        i18nT('downloads.actions.quarantinedFileDeleted', {
          defaultValue: 'Quarantined file deleted',
        }),
        'success',
      );
      onDone();
    } else
      toast(
        data.error || i18nT('downloads.actions.deleteFailed', { defaultValue: 'Delete failed' }),
        'error',
      );
  } catch (error) {
    toast(
      errMessage(error, i18nT('downloads.actions.deleteFailed', { defaultValue: 'Delete failed' })),
      'error',
    );
  }
}

/**
 * Delete every candidate in one group (#1208).
 *
 * A track that failed verification a hundred times shows as one row with "99
 * more" folded behind it, and the row's own Delete only removes the candidate
 * it belongs to - the count ticks 99, 98, 97, each with its own confirm. This
 * is one confirm and one request; the server resolves the group.
 */
export async function quarantineDeleteGroup(
  entry: AdlQuarantineEntry,
  count: number | null,
  onDone: () => void,
): Promise<void> {
  const name =
    entry.expected_track ||
    entry.original_filename ||
    entry.filename ||
    i18nT('downloads.actions.thisTrack', { defaultValue: 'this track' });
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('downloads.actions.deleteAllCandidatesTitle', {
      defaultValue: 'Delete All Candidates',
    }),
    message:
      count === null
        ? i18nT('downloads.actions.deleteCandidatesUnknownMessage', {
            defaultValue:
              'This permanently deletes every quarantined candidate for "{{name}}" and their metadata sidecars — including candidates that are not loaded yet. Cannot be undone.',
            name,
          })
        : i18nT('downloads.actions.deleteCandidatesCountMessage', {
            count,
            defaultValue_other:
              'This permanently deletes all {{count}} quarantined candidates for "{{name}}" and their metadata sidecars. Cannot be undone.',
            defaultValue_one:
              'This permanently deletes all {{count}} quarantined candidates for "{{name}}" and their metadata sidecars. Cannot be undone.',
            name,
          }),
    confirmText:
      count === null
        ? i18nT('downloads.actions.deleteAllLower', { defaultValue: 'Delete all' })
        : i18nT('downloads.actions.deleteAllCount', {
            defaultValue: 'Delete all {{number}}',
            number: count,
          }),
    cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
    destructive: true,
  });
  if (!confirmed) return;
  try {
    const data = await quarantineDelete(entry.id, { siblings: true });
    if (data.success) {
      // The server's tally, not the UI's - the list can be a few seconds stale.
      if (data.deleted != null) {
        const gone = data.deleted;
        toast(
          i18nT('downloads.actions.deletedQuarantinedFiles', {
            count: gone,
            defaultValue_other: 'Deleted {{count}} quarantined files',
            defaultValue_one: 'Deleted {{count}} quarantined file',
          }),
          'success',
        );
      } else if (count === null) {
        // No server tally and no trustworthy local count — don't invent one.
        toast(
          i18nT('downloads.actions.deletedQuarantinedCandidates', {
            defaultValue: 'Deleted the quarantined candidates',
          }),
          'success',
        );
      } else {
        toast(
          i18nT('downloads.actions.deletedQuarantinedFiles', {
            count,
            defaultValue_other: 'Deleted {{count}} quarantined files',
            defaultValue_one: 'Deleted {{count}} quarantined file',
          }),
          'success',
        );
      }
      onDone();
    } else
      toast(
        data.error || i18nT('downloads.actions.deleteFailed', { defaultValue: 'Delete failed' }),
        'error',
      );
  } catch (error) {
    toast(
      errMessage(error, i18nT('downloads.actions.deleteFailed', { defaultValue: 'Delete failed' })),
      'error',
    );
  }
}

const checkingQuarantine = () =>
  i18nT('downloads.actions.checkingQuarantine', { defaultValue: 'Checking your quarantine…' });

/** Stagger between bulk quarantine approvals — each spawns a re-import thread. */
export const QUARANTINE_APPROVE_STAGGER_MS = 500;

export async function approveAllQuarantine(
  onDone: () => void,
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
): Promise<void> {
  let approvable: string[] = [];
  const confirmed = await window.showConfirmAfterCheck?.(
    {
      title: i18nT('downloads.actions.approveQuarantinedFilesTitle', {
        defaultValue: 'Approve Quarantined Files',
      }),
      message: checkingQuarantine(),
      confirmText: i18nT('downloads.actions.approveImportAll', {
        defaultValue: 'Approve & Import All',
      }),
      cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
    },
    async ({ open }) => {
      try {
        approvable = await quarantineIds({ approvable: true });
      } catch {
        if (open())
          toast(
            i18nT('downloads.page.quarantineLoadFailedApproveCancelled', {
              defaultValue:
                "Couldn't load the full quarantine list — Approve All cancelled. Try again in a moment.",
            }),
            'error',
          );
        return null;
      }
      if (!approvable.length) {
        // Legacy sidecars cannot be one-click approved; say so rather than
        // silently doing nothing.
        if (open())
          toast(
            i18nT('downloads.actions.noApprovableEntries', {
              defaultValue: 'No one-click-approvable entries (legacy sidecars need Recover)',
            }),
            'info',
          );
        return null;
      }
      return {
        message: i18nT('downloads.actions.approveQuarantinedFilesMessage', {
          count: approvable.length,
          defaultValue_other:
            'Approve and re-import all {{count}} quarantined files? They will be imported into the library marked human-verified. A song you have by now keeps the better of its two copies.',
          defaultValue_one:
            'Approve and re-import all {{count}} quarantined files? They will be imported into the library marked human-verified. A song you have by now keeps the better of its two copies.',
        }),
      };
    },
  );
  if (!confirmed) return;

  let ok = 0;
  let kept = 0;
  for (const id of approvable) {
    try {
      const data = await approveHeld(id);
      if (data.success) ok += 1;
      if (data.kept_library_copy) kept += 1;
    } catch {
      // Keep going; the toast reports the tally.
    }
    // Each approve spawns a server-side re-import thread — stagger them so a
    // bulk approve does not start fifty at once.
    await sleep(QUARANTINE_APPROVE_STAGGER_MS);
  }
  toast(
    i18nT('downloads.actions.approvedReimportingBulk', {
      defaultValue: 'Approved {{ok}}/{{total}} — re-importing as human-verified',
      ok,
      total: approvable.length,
    }) +
      (kept
        ? i18nT('downloads.actions.keptLibraryCopy', {
            count: kept,
            defaultValue_other: ". {{count}} stay here, your library's copy is as good",
            defaultValue_one: ". {{count}} stays here, your library's copy is as good",
          })
        : ''),
    ok + kept === approvable.length ? 'success' : 'error',
  );
  onDone();
}

export async function clearAllQuarantine(
  entries: AdlQuarantineEntry[],
  onDone: () => void,
  totalCount?: number,
): Promise<void> {
  const count = totalCount ?? entries.length;
  if (!count) return;
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('downloads.actions.clearQuarantineTitle', {
      defaultValue: 'Clear Quarantine',
    }),
    message: i18nT('downloads.actions.clearQuarantineMessage', {
      count,
      defaultValue_other:
        'This permanently deletes all {{count}} quarantined files and their metadata sidecars. Cannot be undone.',
      defaultValue_one:
        'This permanently deletes all {{count}} quarantined files and their metadata sidecars. Cannot be undone.',
    }),
    confirmText: i18nT('downloads.actions.deleteAll', { defaultValue: 'Delete All' }),
    cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
    destructive: true,
  });
  if (!confirmed) return;
  try {
    const data = await quarantineClear();
    if (data.success)
      toast(
        i18nT('downloads.actions.quarantineCleared', { defaultValue: 'Quarantine cleared' }),
        'success',
      );
    else
      toast(
        data.error || i18nT('downloads.actions.clearFailed', { defaultValue: 'Clear failed' }),
        'error',
      );
  } catch (error) {
    toast(
      errMessage(error, i18nT('downloads.actions.clearFailed', { defaultValue: 'Clear failed' })),
      'error',
    );
  }
  onDone();
}

/** How many entries one library check asks about, so the dialog can count along. */
export const LIBRARY_CHECK_SIZE = 100;

/** The ids of one kind in the whole quarantine. Stops early once nobody waits for it. */
async function idsOfKind(
  kind: QuarantineKind,
  say: (message: string) => void,
  open: () => boolean,
): Promise<string[]> {
  if (kind.key !== IN_LIBRARY_KIND) return quarantineIds({ trigger: kind.key });
  const all = await quarantineIds();
  const found: string[] = [];
  for (let i = 0; i < all.length && open(); i += LIBRARY_CHECK_SIZE) {
    say(
      i18nT('downloads.actions.checkingLibrary', {
        defaultValue: 'Checking your library: {{done}} of {{total}} files…',
        done: i,
        total: all.length,
      }),
    );
    found.push(...(await quarantineIdsInLibrary(all.slice(i, i + LIBRARY_CHECK_SIZE))));
  }
  return found;
}

/**
 * "Delete all <kind>" from the review menu: every entry of one kind in the
 * whole list. The dialog opens at once and counts them (#3104), and exactly
 * the ids it counted go, so a file quarantined since then stays.
 */
export async function deleteQuarantineKind(
  kind: QuarantineKind,
  onDone: () => void,
): Promise<void> {
  let ids: string[] = [];
  const confirmed = await window.showConfirmAfterCheck?.(
    {
      title: i18nT('downloads.review.deleteKind', {
        defaultValue: 'Delete all {{label}}',
        label: kind.label,
      }),
      message: checkingQuarantine(),
      confirmText: i18nT('common.action.delete', { defaultValue: 'Delete' }),
      cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
      destructive: true,
    },
    async ({ say, open }) => {
      try {
        ids = await idsOfKind(kind, say, open);
      } catch {
        if (open())
          toast(
            i18nT('downloads.page.quarantineLoadFailedNothingDeleted', {
              defaultValue:
                "Couldn't load the full quarantine list, nothing was deleted. Try again in a moment.",
            }),
            'error',
          );
        return null;
      }
      if (!open()) return null;
      if (!ids.length) {
        toast(
          i18nT('downloads.actions.noQuarantinedFileLeft', {
            defaultValue: 'No quarantined file {{what}} is left',
            what: kind.what,
          }),
          'info',
        );
        onDone();
        return null;
      }
      return {
        message: i18nT('downloads.actions.deleteKindMessage', {
          defaultValue:
            'This permanently deletes the {{files}} {{what}}, and their metadata sidecars. Cannot be undone.',
          files: i18nT('downloads.actions.quarantinedFilesCount', {
            count: ids.length,
            defaultValue_other: '{{count}} quarantined files',
            defaultValue_one: '{{count}} quarantined file',
          }),
          what: kind.what,
        }),
        confirmText: i18nT('downloads.actions.deleteCount', {
          defaultValue: 'Delete {{number}}',
          number: ids.length,
        }),
      };
    },
  );
  if (!confirmed) return;
  const n = ids.length;
  try {
    const data = await quarantineDeleteMany(ids);
    if (data.success) {
      const gone = data.deleted ?? n;
      toast(
        i18nT('downloads.actions.deletedQuarantinedFiles', {
          count: gone,
          defaultValue_other: 'Deleted {{count}} quarantined files',
          defaultValue_one: 'Deleted {{count}} quarantined file',
        }),
        'success',
      );
    } else
      toast(
        data.error || i18nT('downloads.actions.deleteFailed', { defaultValue: 'Delete failed' }),
        'error',
      );
  } catch (error) {
    toast(
      errMessage(error, i18nT('downloads.actions.deleteFailed', { defaultValue: 'Delete failed' })),
      'error',
    );
  }
  onDone();
}

/* ── The deleted-files (recycle bin) actions ─────────────────────────────── */

/**
 * Third family: a DELETED entry was in the library once and got removed by a
 * tool. It has no sidecar and no history row - just the file, its manifest
 * record, and two verbs.
 */

function reportDeletedResult(
  data: { restored?: string[]; purged?: string[]; errors?: { id: string; error: string }[] },
  verbKey: 'restored' | 'deleted',
): void {
  const done = (data.restored ?? data.purged ?? []).length;
  const errors = data.errors ?? [];
  const verb =
    verbKey === 'restored'
      ? i18nT('downloads.actions.verbRestored', { defaultValue: 'Restored' })
      : i18nT('downloads.actions.verbDeleted', { defaultValue: 'Deleted' });
  if (done && !errors.length)
    toast(
      i18nT('downloads.actions.reportDone', {
        count: done,
        verb,
        defaultValue_other: '{{verb}} {{count}} files',
        defaultValue_one: '{{verb}} {{count}} file',
      }),
      'success',
    );
  else if (done)
    toast(
      i18nT('downloads.actions.reportPartial', {
        defaultValue: '{{verb}} {{done}}, {{failed}} failed: {{error}}',
        verb,
        done,
        failed: errors.length,
        error: errors[0].error,
      }),
      'error',
    );
  else if (errors.length) toast(errors[0].error, 'error');
}

export async function restoreDeletedEntry(entry: AdlDeletedEntry, onDone: () => void) {
  try {
    reportDeletedResult(await restoreDeletedFiles([entry.id]), 'restored');
  } catch (error) {
    toast(
      errMessage(
        error,
        i18nT('downloads.actions.restoreFailed', { defaultValue: 'Restore failed' }),
      ),
      'error',
    );
  }
  onDone();
}

export async function purgeDeletedEntry(entry: AdlDeletedEntry, onDone: () => void) {
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('downloads.actions.deletePermanentlyTitle', {
      defaultValue: 'Delete Permanently',
    }),
    message: i18nT('downloads.actions.deletePermanentlyMessage', {
      defaultValue: 'This permanently deletes "{{name}}". It cannot be restored afterwards.',
      name: entry.name,
    }),
    confirmText: i18nT('common.action.delete', { defaultValue: 'Delete' }),
    cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
    destructive: true,
  });
  if (!confirmed) {
    onDone();
    return;
  }
  try {
    reportDeletedResult(await purgeDeletedFiles([entry.id]), 'deleted');
  } catch (error) {
    toast(
      errMessage(error, i18nT('downloads.actions.deleteFailed', { defaultValue: 'Delete failed' })),
      'error',
    );
  }
  onDone();
}

export async function restoreAllDeleted(entries: AdlDeletedEntry[], onDone: () => void) {
  if (!entries.length) return;
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('downloads.actions.restoreAllTitle', { defaultValue: 'Restore All' }),
    message: i18nT('downloads.actions.restoreAllMessage', {
      count: entries.length,
      defaultValue_other:
        'Restore all {{count}} files to where they were removed from? Files whose original path is occupied are skipped.',
      defaultValue_one:
        'Restore all {{count}} files to where they were removed from? Files whose original path is occupied are skipped.',
    }),
    confirmText: i18nT('downloads.actions.restoreAllTitle', { defaultValue: 'Restore All' }),
    cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
  });
  if (!confirmed) return;
  try {
    reportDeletedResult(await restoreDeletedFiles(entries.map((e) => e.id)), 'restored');
  } catch (error) {
    toast(
      errMessage(
        error,
        i18nT('downloads.actions.restoreFailed', { defaultValue: 'Restore failed' }),
      ),
      'error',
    );
  }
  onDone();
}

export async function emptyDeletedBin(count: number, onDone: () => void) {
  if (!count) return;
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('downloads.actions.emptyBinTitle', { defaultValue: 'Empty Bin' }),
    message: i18nT('downloads.actions.emptyBinMessage', {
      count,
      defaultValue_other:
        'This permanently deletes all {{count}} files in the bin. Cannot be undone.',
      defaultValue_one:
        'This permanently deletes all {{count}} files in the bin. Cannot be undone.',
    }),
    confirmText: i18nT('downloads.actions.emptyBinTitle', { defaultValue: 'Empty Bin' }),
    cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
    destructive: true,
  });
  if (!confirmed) return;
  try {
    reportDeletedResult(await purgeDeletedFiles(null, true), 'deleted');
  } catch (error) {
    toast(
      errMessage(
        error,
        i18nT('downloads.actions.emptyBinFailed', { defaultValue: 'Empty bin failed' }),
      ),
      'error',
    );
  }
  onDone();
}

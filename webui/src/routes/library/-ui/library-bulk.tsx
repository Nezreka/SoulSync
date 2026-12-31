/**
 * #2109: pick several artists on the Library list (cards or table) and run one
 * of the artist actions the page already has on all of them: Watchlist,
 * Automatic Search, discography refresh, quality profile and the review lock.
 *
 * A run belongs to the page, not the bar: it carries on while you scroll,
 * filter or open an artist, and the bar says how far it got, what it skipped
 * and what failed. Anything that undoes a choice asks first, in SoulSync's own
 * confirm dialog.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { getShellProfileContext } from '@/platform/shell/bridge';

import type { LibraryV2ArtistSummary } from '../-library-v2.types';

import {
  LIBRARY_V2_QUERY_KEY,
  deleteLibraryV2ArtistsWithFiles,
  deleteLibraryV2Entity,
  fetchLibraryV2ArtistIds,
  fetchLibraryV2JobStatus,
  libraryV2QualityProfilesQueryOptions,
  setLibraryV2Monitored,
  setLibraryV2QualityProfile,
  startLibraryV2DiscographyRefresh,
  startLibraryV2ScopedSearch,
  type LibraryV2BulkFileDeletePreview,
  type LibraryV2ListFilters,
} from '../-library-v2.api';
import { LOCK_QUERY_KEY, setLocksBulk } from '../-review-lock.api';
import { BulkDeleteFilesDialog } from './library-bulk-delete-files';
import css from './library-bulk.module.css';
import styles from './library-v2-page.module.css';

// --- selection -----------------------------------------------------------------

export interface ArtistSelection {
  selected: ReadonlySet<number>;
  /** a click; with shift, everything between it and the last click */
  toggle: (id: number, shift?: boolean) => void;
  setMany: (ids: number[], on: boolean) => void;
  clear: () => void;
}

/** the page's order decides what a shift-click range covers */
export function rangeBetween(order: readonly number[], from: number, to: number): number[] {
  const a = order.indexOf(from);
  const b = order.indexOf(to);
  if (a < 0 || b < 0) return [to];
  const [lo, hi] = a < b ? [a, b] : [b, a];
  return order.slice(lo, hi + 1);
}

export function useArtistSelection(order: readonly number[]): ArtistSelection {
  const [selected, setSelected] = useState<ReadonlySet<number>>(() => new Set());
  const anchor = useRef<number | null>(null);
  const toggle = useCallback(
    (id: number, shift = false) => {
      // read the anchor now: react runs the updater later, after it moved
      const from = anchor.current;
      setSelected((prev) => {
        const next = new Set(prev);
        if (shift && from !== null) {
          // the range takes the state of the row you shift-clicked into
          const on = !prev.has(id);
          for (const each of rangeBetween(order, from, id)) {
            if (on) next.add(each);
            else next.delete(each);
          }
        } else if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
      });
      anchor.current = id;
    },
    [order],
  );
  const setMany = useCallback((ids: number[], on: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev);
      for (const id of ids) {
        if (on) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }, []);
  const clear = useCallback(() => {
    anchor.current = null;
    setSelected(new Set());
  }, []);
  return { selected, toggle, setMany, clear };
}

/** the checkbox on a card or a table row */
export function SelectBox({
  checked,
  label,
  onToggle,
  className = '',
}: {
  checked: boolean;
  label: string;
  onToggle: (shift: boolean) => void;
  className?: string;
}) {
  return (
    <input
      type="checkbox"
      className={`${css.check} ${className}`}
      aria-label={label}
      checked={checked}
      onClick={(event) => {
        event.stopPropagation();
        // the change handler doesn't see the shift key
        onToggle(event.shiftKey);
      }}
      onChange={() => undefined}
    />
  );
}

// --- the run -------------------------------------------------------------------

export interface BulkRun {
  label: string;
  total: number;
  done: number;
  skipped: number;
  failed: number;
  /** the first few failures, named */
  errors: string[];
  running: boolean;
  stopped: boolean;
}

let current: BulkRun | null = null;
let stopRequested = false;
const listeners = new Set<() => void>();

function publish(next: BulkRun | null) {
  current = next;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useBulkRun(): BulkRun | null {
  return useSyncExternalStore(subscribe, () => current);
}

export function stopBulkRun() {
  stopRequested = true;
}

export function dismissBulkRun() {
  if (!current?.running) publish(null);
}

type Outcome = 'done' | 'skipped';

/**
 * Runs ``work`` over ``ids``, ``parallel`` at a time, publishing progress.
 * Stop lets what is in flight finish and starts nothing new.
 */
export async function runBulk(
  label: string,
  ids: number[],
  work: (id: number) => Promise<Outcome>,
  parallel = 3,
): Promise<BulkRun> {
  stopRequested = false;
  let run: BulkRun = {
    label,
    total: ids.length,
    done: 0,
    skipped: 0,
    failed: 0,
    errors: [],
    running: true,
    stopped: false,
  };
  publish(run);
  const queue = [...ids];
  const worker = async () => {
    while (queue.length && !stopRequested) {
      const id = queue.shift()!;
      try {
        const outcome = await work(id);
        run = {
          ...run,
          done: run.done + (outcome === 'done' ? 1 : 0),
          skipped: run.skipped + (outcome === 'skipped' ? 1 : 0),
        };
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        run = {
          ...run,
          failed: run.failed + 1,
          errors: run.errors.length < 3 ? [...run.errors, message] : run.errors,
        };
      }
      publish(run);
    }
  };
  await Promise.all(Array.from({ length: Math.max(1, parallel) }, worker));
  run = { ...run, running: false, stopped: stopRequested };
  publish(run);
  return run;
}

const JOB_POLL_MS = 1500;
const JOB_LIMIT_MS = 15 * 60 * 1000;

/** a background job to its end, so the next artist starts after this one */
export async function waitForJob(jobId: string, poll = JOB_POLL_MS): Promise<void> {
  const started = Date.now();
  for (;;) {
    const state = await fetchLibraryV2JobStatus(jobId);
    if (!state.running) {
      if (state.error) throw new Error(state.error);
      return;
    }
    if (Date.now() - started > JOB_LIMIT_MS)
      throw new Error(
        i18nT('library.bulk.jobStillRunning', { defaultValue: 'Still running, left to finish' }),
      );
    await new Promise((resolve) => setTimeout(resolve, poll));
  }
}

async function confirmed(options: {
  title: string;
  message: string;
  confirmText: string;
  destructive?: boolean;
}): Promise<boolean> {
  if (typeof window.showConfirmDialog !== 'function') return false;
  return Boolean(await window.showConfirmDialog(options));
}

/** #2548: a scrolled list can hold hundreds of picks; from here on, even an
 *  undoable action asks first */
export const LARGE_SELECTION = 50;

// --- the bar -------------------------------------------------------------------

function isAdminProfile(): boolean {
  return getShellProfileContext()?.isAdmin === true;
}

export function ArtistBulkBar({
  selection,
  pageArtists,
  totalMatching,
  filters,
  canWrite,
  canWish,
  canWatch = canWrite,
  canSearch = canWish,
}: {
  selection: ArtistSelection;
  pageArtists: LibraryV2ArtistSummary[];
  /** how many artists the list's filters match, every page */
  totalMatching: number;
  /** the list's own filters, for "select all that match" */
  filters: Parameters<typeof fetchLibraryV2ArtistIds>[0];
  canWrite: boolean;
  canWish: boolean;
  /** #2209: following artists is the Watchlist's; hidden for a profile without it */
  canWatch?: boolean;
  /** #2173: Search missing starts downloads; hidden for a profile that asks first */
  canSearch?: boolean;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const run = useBulkRun();
  const [profile, setProfile] = useState('');
  const [loadingAll, setLoadingAll] = useState(false);
  const [deleteIds, setDeleteIds] = useState<number[] | null>(null);
  const profiles = useQuery({ ...libraryV2QualityProfilesQueryOptions(), enabled: canWrite });
  const count = selection.selected.size;
  const pageIds = pageArtists.map((a) => a.id);
  const allOnPage = pageIds.length > 0 && pageIds.every((id) => selection.selected.has(id));
  const busy = Boolean(run?.running);
  const known = new Map(pageArtists.map((a) => [a.id, a] as const));

  useEffect(() => {
    // a finished run's note goes once the selection does
    if (count === 0 && run && !run.running) {
      const timer = window.setTimeout(dismissBulkRun, 6000);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [count, run]);

  if (count === 0 && !run) return null;

  const ids = () => [...selection.selected];
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    void queryClient.invalidateQueries({ queryKey: LOCK_QUERY_KEY });
  };
  const finish = (result: BulkRun) => {
    refresh();
    const parts = [
      t('library.bulk.toastDone', {
        label: result.label,
        count: result.done,
        formatted: result.done.toLocaleString(),
        defaultValue_one: '{{label}}: {{formatted}} artist done',
        defaultValue_other: '{{label}}: {{formatted}} artists done',
      }),
    ];
    if (result.skipped)
      parts.push(
        t('library.bulk.toastSkipped', {
          n: result.skipped,
          defaultValue: '{{n}} skipped',
        }),
      );
    if (result.failed)
      parts.push(
        t('library.bulk.toastFailed', {
          n: result.failed,
          defaultValue: '{{n}} failed',
        }),
      );
    window.showToast?.(parts.join(', '), result.failed ? 'warning' : 'success');
  };

  // #2209: a member's watchlist is their own, so the words say so
  const addLabel = canWrite
    ? t('library.bulk.addToWatchlist', { defaultValue: 'Add to Watchlist' })
    : t('library.bulk.addToYourWatchlist', { defaultValue: 'Add to your Watchlist' });
  const removeLabel = canWrite
    ? t('library.bulk.removeFromWatchlist', { defaultValue: 'Remove from Watchlist' })
    : t('library.bulk.removeFromYourWatchlist', { defaultValue: 'Remove from your Watchlist' });
  const watch = async (on: boolean) => {
    if (!canWatch) return;
    const list = ids();
    if (
      !on &&
      !(await confirmed({
        title: removeLabel,
        message: t('library.bulk.watchRemoveAsk', {
          count: list.length,
          formatted: list.length.toLocaleString(),
          defaultValue_one:
            'Take {{formatted}} artist off your Watchlist? New releases from them stop being added to your Wishlist. Nothing on disk is touched.',
          defaultValue_other:
            'Take {{formatted}} artists off your Watchlist? New releases from them stop being added to your Wishlist. Nothing on disk is touched.',
        }),
        confirmText: t('library.bulk.removeButton', { defaultValue: 'Remove' }),
        destructive: true,
      }))
    )
      return;
    if (
      on &&
      list.length >= LARGE_SELECTION &&
      !(await confirmed({
        title: addLabel,
        message: t('library.bulk.watchAddAsk', {
          count: list.length,
          formatted: list.length.toLocaleString(),
          defaultValue_one:
            'Add {{formatted}} artist to your Watchlist? Their new releases start going on your Wishlist.',
          defaultValue_other:
            'Add {{formatted}} artists to your Watchlist? Their new releases start going on your Wishlist.',
        }),
        confirmText: t('library.bulk.addButton', { defaultValue: 'Add' }),
      }))
    )
      return;
    finish(
      await runBulk(on ? addLabel : removeLabel, list, async (id) => {
        const row = known.get(id);
        if (row && row.monitored === on) return 'skipped';
        await setLibraryV2Monitored('artists', id, on);
        return 'done';
      }),
    );
  };

  const search = async () => {
    const list = ids();
    if (
      list.length > 10 &&
      !(await confirmed({
        title: t('library.bulk.autoSearch', { defaultValue: 'Automatic Search' }),
        message: t('library.bulk.searchAsk', {
          count: list.length,
          formatted: list.length.toLocaleString(),
          defaultValue_one:
            'Search for the missing tracks and upgrades of {{formatted}} artist? They go one at a time, so this can take a while. You can keep using the page.',
          defaultValue_other:
            'Search for the missing tracks and upgrades of {{formatted}} artists? They go one at a time, so this can take a while. You can keep using the page.',
        }),
        confirmText: t('common.action.search', { defaultValue: 'Search' }),
      }))
    )
      return;
    finish(
      await runBulk(
        t('library.bulk.autoSearch', { defaultValue: 'Automatic Search' }),
        list,
        async (id) => {
          await waitForJob(await startLibraryV2ScopedSearch('artists', id));
          return 'done';
        },
        1,
      ),
    );
  };

  const refreshDiscography = async () => {
    const list = ids();
    if (
      list.length > 5 &&
      !(await confirmed({
        title: t('library.bulk.refreshDiscographiesTitle', {
          defaultValue: 'Refresh discographies',
        }),
        message: t('library.bulk.refreshDiscographyAsk', {
          count: list.length,
          formatted: list.length.toLocaleString(),
          defaultValue_one:
            'Fetch the full discography of {{formatted}} artist from your metadata sources? One artist at a time, a minute or so each for a big catalogue.',
          defaultValue_other:
            'Fetch the full discography of {{formatted}} artists from your metadata sources? One artist at a time, a minute or so each for a big catalogue.',
        }),
        confirmText: t('library.bulk.refreshButton', { defaultValue: 'Refresh' }),
      }))
    )
      return;
    finish(
      await runBulk(
        t('library.bulk.refreshDiscography', { defaultValue: 'Refresh discography' }),
        list,
        async (id) => {
          await waitForJob(await startLibraryV2DiscographyRefresh(id));
          return 'done';
        },
        1,
      ),
    );
  };

  const lock = async (on: boolean) => {
    const list = ids();
    if (
      !on &&
      !(await confirmed({
        title: t('library.bulk.unlock', { defaultValue: 'Unlock' }),
        message: t('library.bulk.unlockAsk', {
          count: list.length,
          formatted: list.length.toLocaleString(),
          defaultValue_one:
            'Unlock {{formatted}} artist? Automatic jobs may change their details and files again.',
          defaultValue_other:
            'Unlock {{formatted}} artists? Automatic jobs may change their details and files again.',
        }),
        confirmText: t('library.bulk.unlock', { defaultValue: 'Unlock' }),
        destructive: true,
      }))
    )
      return;
    if (
      on &&
      list.length >= LARGE_SELECTION &&
      !(await confirmed({
        title: t('library.bulk.lock', { defaultValue: 'Lock' }),
        message: t('library.bulk.lockAsk', {
          count: list.length,
          formatted: list.length.toLocaleString(),
          defaultValue_one:
            'Lock {{formatted}} artist? Automatic jobs stop changing their details and files until you unlock them.',
          defaultValue_other:
            'Lock {{formatted}} artists? Automatic jobs stop changing their details and files until you unlock them.',
        }),
        confirmText: t('library.bulk.lock', { defaultValue: 'Lock' }),
      }))
    )
      return;
    // one request for the lot: the lock route takes a list
    try {
      const updated = await setLocksBulk('artist', list, on);
      refresh();
      window.showToast?.(
        on
          ? t('library.bulk.lockedToast', {
              count: updated,
              formatted: updated.toLocaleString(),
              defaultValue_one: 'Locked {{formatted}} artist',
              defaultValue_other: 'Locked {{formatted}} artists',
            })
          : t('library.bulk.unlockedToast', {
              count: updated,
              formatted: updated.toLocaleString(),
              defaultValue_one: 'Unlocked {{formatted}} artist',
              defaultValue_other: 'Unlocked {{formatted}} artists',
            }),
        'success',
      );
    } catch (error) {
      window.showToast?.(
        error instanceof Error
          ? error.message
          : t('library.bulk.lockChangeFailed', { defaultValue: 'Could not change the locks' }),
        'error',
      );
    }
  };

  // remove several artists at once (#2300): the single remove's own route,
  // one artist at a time. the library rows go, the files on disk stay
  const remove = async () => {
    const list = ids();
    if (
      !(await confirmed({
        title: t('library.bulk.removeFromLibrary', { defaultValue: 'Remove from library' }),
        message: t('library.bulk.removeAsk', {
          count: list.length,
          formatted: list.length.toLocaleString(),
          defaultValue_one:
            'Remove {{formatted}} artist and their releases from your library? Their files stay on disk, and they come off every watchlist. An artist your media server has comes back on its next sync.',
          defaultValue_other:
            'Remove {{formatted}} artists and their releases from your library? Their files stay on disk, and they come off every watchlist. An artist your media server has comes back on its next sync.',
        }),
        confirmText: t('library.bulk.removeConfirm', {
          count: list.length,
          formatted: list.length.toLocaleString(),
          defaultValue_one: 'Remove {{formatted}} artist',
          defaultValue_other: 'Remove {{formatted}} artists',
        }),
        destructive: true,
      }))
    )
      return;
    const result = await runBulk(
      t('library.bulk.removeFromLibrary', { defaultValue: 'Remove from library' }),
      list,
      async (id) => {
        await deleteLibraryV2Entity('artists', id);
        return 'done';
      },
    );
    selection.clear();
    finish(result);
  };

  // #2333: delete the files too. the dialog says what goes and asks; then
  // each artist takes the single delete's path, one at a time, its files
  // into the deleted-files folder and the artist off the library
  const deleteFiles = async (list: number[], preview: LibraryV2BulkFileDeletePreview) => {
    setDeleteIds(null);
    const refused = new Set(preview.blocked.map((b) => b.id));
    const result = await runBulk(
      t('library.bulk.deleteFiles', { defaultValue: 'Delete files' }),
      list,
      async (id) => {
        if (refused.has(id)) return 'skipped';
        const answer = await deleteLibraryV2ArtistsWithFiles([id]);
        const failed = answer.results.find((r) => !r.ok);
        if (failed) {
          const name =
            known.get(id)?.name ??
            t('library.bulk.artistFallbackName', {
              id,
              defaultValue: 'Artist {{id}}',
            });
          throw new Error(
            `${name}: ${failed.error ?? t('library.bulk.notDeleted', { defaultValue: 'not deleted' })}`,
          );
        }
        return 'done';
      },
      1,
    );
    selection.clear();
    finish(result);
  };

  const applyProfile = async () => {
    const chosen = (profiles.data ?? []).find((p) => String(p.id) === profile);
    if (!chosen) return;
    const list = ids();
    if (
      !(await confirmed({
        title: t('library.bulk.changeQualityProfileTitle', {
          defaultValue: 'Change quality profile',
        }),
        message: t('library.bulk.applyProfileAsk', {
          count: list.length,
          formatted: list.length.toLocaleString(),
          name: chosen.name,
          defaultValue_one:
            'Give {{formatted}} artist the “{{name}}” quality profile? Their albums and tracks follow it unless they have their own.',
          defaultValue_other:
            'Give {{formatted}} artists the “{{name}}” quality profile? Their albums and tracks follow it unless they have their own.',
        }),
        confirmText: t('library.bulk.changeButton', { defaultValue: 'Change' }),
      }))
    )
      return;
    setProfile('');
    finish(
      await runBulk(
        t('library.bulk.qualityProfileLabel', { defaultValue: 'Quality profile' }),
        list,
        async (id) => {
          const row = known.get(id);
          if (row && row.quality_profile_explicit && row.quality_profile_id === chosen.id)
            return 'skipped';
          await setLibraryV2QualityProfile('artists', id, chosen.id);
          return 'done';
        },
      ),
    );
  };

  const selectAllMatching = async () => {
    setLoadingAll(true);
    try {
      const all = await fetchLibraryV2ArtistIds(filters);
      selection.setMany(all, true);
    } catch (error) {
      window.showToast?.(
        error instanceof Error
          ? error.message
          : t('library.bulk.selectAllFailed', { defaultValue: 'Could not select every artist' }),
        'error',
      );
    } finally {
      setLoadingAll(false);
    }
  };

  const admin = isAdminProfile();
  return (
    <div
      className={css.bar}
      role="region"
      aria-label={t('library.bulk.selectedArtistsAria', { defaultValue: 'Selected artists' })}
    >
      <div className={css.lead}>
        {count > 0 ? (
          <strong>
            {t('library.bulk.selectedCount', {
              count,
              formatted: count.toLocaleString(),
              defaultValue_one: '{{formatted}} artist selected',
              defaultValue_other: '{{formatted}} artists selected',
            })}
          </strong>
        ) : (
          <strong>{t('library.bulk.nothingSelected', { defaultValue: 'Nothing selected' })}</strong>
        )}
        <button
          type="button"
          className={css.link}
          onClick={() => selection.setMany(pageIds, !allOnPage)}
        >
          {allOnPage
            ? t('library.bulk.unselectShown', { defaultValue: 'Unselect shown' })
            : t('library.bulk.selectShown', { defaultValue: 'Select shown' })}
        </button>
        {totalMatching > count ? (
          <button
            type="button"
            className={css.link}
            disabled={loadingAll}
            onClick={() => void selectAllMatching()}
          >
            {loadingAll
              ? t('library.bulk.selecting', { defaultValue: 'Selecting…' })
              : t('library.bulk.selectAll', {
                  formatted: totalMatching.toLocaleString(),
                  defaultValue: 'Select all {{formatted}}',
                })}
          </button>
        ) : null}
        {count > 0 ? (
          <button type="button" className={css.link} onClick={selection.clear}>
            {t('library.bulk.clear', { defaultValue: 'Clear' })}
          </button>
        ) : null}
      </div>

      {run ? (
        <div className={css.progress} role="status" aria-live="polite">
          <span>
            {t('library.bulk.progressOf', {
              label: run.label,
              done: (run.done + run.skipped + run.failed).toLocaleString(),
              total: run.total.toLocaleString(),
              defaultValue: '{{label}}: {{done}} of {{total}}',
            })}
            {run.skipped
              ? t('library.bulk.progressSkipped', {
                  n: run.skipped,
                  defaultValue: ', {{n}} skipped',
                })
              : ''}
            {run.failed
              ? t('library.bulk.progressFailed', {
                  n: run.failed,
                  defaultValue: ', {{n}} failed',
                })
              : ''}
            {!run.running
              ? run.stopped
                ? t('library.bulk.progressStopped', { defaultValue: ', stopped' })
                : t('library.bulk.progressFinished', { defaultValue: ', finished' })
              : ''}
          </span>
          <span className={css.track} aria-hidden="true">
            <span
              className={css.fill}
              style={{
                width: `${run.total ? ((run.done + run.skipped + run.failed) * 100) / run.total : 0}%`,
              }}
            />
          </span>
          {run.errors.length ? (
            <span className={css.errors} title={run.errors.join('\n')}>
              {run.errors[0]}
            </span>
          ) : null}
          {run.running ? (
            <button type="button" className={css.link} onClick={stopBulkRun}>
              {t('library.bulk.stop', { defaultValue: 'Stop' })}
            </button>
          ) : (
            <button type="button" className={css.link} onClick={dismissBulkRun}>
              {t('library.bulk.dismiss', { defaultValue: 'Dismiss' })}
            </button>
          )}
        </div>
      ) : null}

      {count > 0 ? (
        <div className={css.actions}>
          {canWatch ? (
            <>
              <button
                type="button"
                className={styles.btnGhost}
                disabled={busy}
                onClick={() => void watch(true)}
              >
                {addLabel}
              </button>
              <button
                type="button"
                className={styles.btnGhost}
                disabled={busy}
                onClick={() => void watch(false)}
              >
                {removeLabel}
              </button>
            </>
          ) : null}
          {canSearch ? (
            <button
              type="button"
              className={styles.btnGhost}
              disabled={busy || !canWish}
              title={t('library.bulk.searchMissingTitle', {
                defaultValue: 'Search for missing tracks and upgrades, one artist at a time',
              })}
              onClick={() => void search()}
            >
              {t('library.bulk.searchMissing', { defaultValue: 'Search missing' })}
            </button>
          ) : null}
          {canWrite ? (
            <button
              type="button"
              className={styles.btnGhost}
              disabled={busy}
              onClick={() => void refreshDiscography()}
            >
              {t('library.bulk.refreshDiscography', { defaultValue: 'Refresh discography' })}
            </button>
          ) : null}
          {admin ? (
            <>
              <button
                type="button"
                className={styles.btnGhost}
                disabled={busy || !canWrite}
                onClick={() => void lock(true)}
              >
                {t('library.bulk.lock', { defaultValue: 'Lock' })}
              </button>
              <button
                type="button"
                className={styles.btnGhost}
                disabled={busy || !canWrite}
                onClick={() => void lock(false)}
              >
                {t('library.bulk.unlock', { defaultValue: 'Unlock' })}
              </button>
              <button
                type="button"
                className={styles.btnGhost}
                disabled={busy || !canWrite}
                onClick={() => void remove()}
              >
                {t('library.bulk.removeFromLibrary', { defaultValue: 'Remove from library' })}
              </button>
              <button
                type="button"
                className={styles.btnDangerGhost}
                disabled={busy || !canWrite}
                onClick={() => setDeleteIds(ids())}
              >
                {t('library.bulk.deleteFilesButton', { defaultValue: 'Delete files…' })}
              </button>
            </>
          ) : null}
          {canWrite ? (
            <select
              aria-label={t('library.bulk.qualityProfileAria', {
                defaultValue: 'Quality profile for the selected artists',
              })}
              className={styles.select}
              disabled={busy}
              value={profile}
              onChange={(e) => setProfile(e.target.value)}
            >
              <option value="">
                {t('library.bulk.qualityProfilePlaceholder', { defaultValue: 'Quality profile…' })}
              </option>
              {(profiles.data ?? []).map((p) => (
                <option key={p.id} value={String(p.id)}>
                  {p.name}
                </option>
              ))}
            </select>
          ) : null}
          {profile ? (
            <button
              type="button"
              className={styles.btnGhost}
              disabled={busy}
              onClick={() => void applyProfile()}
            >
              {t('library.bulk.apply', { defaultValue: 'Apply' })}
            </button>
          ) : null}
        </div>
      ) : null}
      {deleteIds ? (
        <BulkDeleteFilesDialog
          ids={deleteIds}
          onCancel={() => setDeleteIds(null)}
          onConfirm={(preview) => void deleteFiles(deleteIds, preview)}
        />
      ) : null}
    </div>
  );
}

export type { LibraryV2ListFilters };

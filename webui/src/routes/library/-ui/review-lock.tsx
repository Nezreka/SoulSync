import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import { DialogFrame } from '@/components/dialog/dialog';
import { dateLocale, t as i18nT, useTranslation } from '@/i18n';
import { getShellProfileContext } from '@/platform/shell/bridge';

import { LIBRARY_V2_QUERY_KEY } from '../-library-v2.api';
import {
  ARTIST_SCOPES,
  LOCK_QUERY_KEY,
  artistReviewQueryOptions,
  fetchArtistReview,
  lockQueryOptions,
  lockedIdsQueryOptions,
  removeLock,
  saveLock,
  scopeCopy,
  type LockEntity,
  type LockScope,
  type LockState,
} from '../-review-lock.api';
import styles from './review-lock.module.css';

/** #2046: the padlock. A person goes through an album, gets it right and
 *  locks it: no job changes it after that, and it counts as reviewed. What
 *  they do by hand on the page still works. */

function isAdmin(): boolean {
  return getShellProfileContext()?.isAdmin === true;
}

/** sqlite's CURRENT_TIMESTAMP is utc with a space in it */
export function lockDate(value: string | null | undefined): string {
  if (!value) return '';
  const date = new Date(
    `${value.replace(' ', 'T')}${/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? '' : 'Z'}`,
  );
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleDateString(dateLocale(), {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  });
}

/** an artist is matched to an artist and filed in a folder of its own */
function artistScopeLabel(scope: LockScope): string | undefined {
  if (scope === 'match') return i18nT('library.lock.artistMatch', { defaultValue: 'Artist match' });
  if (scope === 'files')
    return i18nT('library.lock.artistFolder', { defaultValue: 'Artist folder' });
  return undefined;
}

const VARIANT = { hero: styles.hero, row: styles.row, toolbar: styles.toolbar } as const;

export function Padlock({ locked, size = 16 }: { locked: boolean; size?: number }) {
  return (
    <svg
      className={`${styles.padlock} ${locked ? styles.padlockClosed : ''}`}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      data-locked={locked ? '' : undefined}
    >
      {/* #2119: two drawn shapes, not a css turn of one. the turn alone read
          the same both ways at row size (and safari skipped it) */}
      {locked ? <path d="M8 11V7.5a4 4 0 0 1 8 0V11" /> : <path d="M8 11V7.5a4 4 0 0 1 7.7-1.5" />}
      <rect x="5" y="11" width="14" height="10" rx="2.5" fill={locked ? 'currentColor' : 'none'} />
      <path className={styles.keyhole} d="M12 15v2.5" />
    </svg>
  );
}

/** #2119: a locked album reads as finished, the way a complete one does: what
 *  is on disk is the whole of it. the real total stays in the tooltip. */
export function lockedPresence(
  present: number,
  total: number,
  locked: boolean,
): { present: number; total: number; locked: boolean } {
  if (!locked || present <= 0) return { present, total, locked: false };
  return { present, total: present, locked: true };
}

function useInvalidateLocks() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: LOCK_QUERY_KEY });
  };
}

/** every locked album and artist id, shared by all the padlocks on a page */
export function useLockedIds() {
  const query = useQuery(lockedIdsQueryOptions());
  return {
    albums: new Set(query.data?.albums ?? []),
    artists: new Set(query.data?.artists ?? []),
  };
}

export function ReviewLockButton({
  entity,
  id,
  name,
  artistId,
  variant = 'row',
  onOpenAlbum,
}: {
  entity: LockEntity;
  id: number;
  name: string;
  /** the album's artist: gives the sheet "Lock and next" */
  artistId?: number;
  /** hero: beside a page title. row: on an album's line. toolbar: with the artist's tools */
  variant?: 'hero' | 'row' | 'toolbar';
  onOpenAlbum?: (albumId: number) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const ids = useLockedIds();
  const locked = entity === 'album' ? ids.albums.has(id) : ids.artists.has(id);
  const review = useQuery({
    ...artistReviewQueryOptions(entity === 'artist' ? id : (artistId ?? 0)),
    enabled: entity === 'artist' || (locked && Boolean(artistId)),
  });
  const changed =
    entity === 'album' && locked && (review.data?.changed_album_ids ?? []).includes(id);
  const admin = isAdmin();
  // someone who can't lock sees a padlock only where there is one
  if (!admin && !locked) return null;

  const counts = entity === 'artist' ? review.data : undefined;
  const label = locked
    ? changed
      ? t('library.lock.changedSinceReview', {
          defaultValue: '{{name}} changed since it was reviewed',
          name,
        })
      : t('library.lock.reviewedAndLocked', {
          defaultValue: '{{name}} is reviewed and locked',
          name,
        })
    : t('library.lock.lockAsReviewed', {
        defaultValue: 'Lock {{name}} as reviewed',
        name,
      });
  return (
    <>
      <button
        type="button"
        className={[
          styles.button,
          VARIANT[variant],
          locked ? styles.buttonLocked : '',
          changed ? styles.buttonChanged : '',
        ].join(' ')}
        aria-label={label}
        aria-pressed={locked}
        title={label}
        onClick={(event) => {
          event.stopPropagation();
          setOpen(true);
        }}
      >
        <Padlock locked={locked} size={variant === 'row' ? 15 : 16} />
        {variant === 'toolbar' ? (
          <span className={styles.buttonText}>
            {locked
              ? t('library.lock.locked', { defaultValue: 'Locked' })
              : t('library.lock.lock', { defaultValue: 'Lock' })}
            {counts && counts.albums > 0 ? (
              <span className={styles.count}>
                {t('library.lock.reviewedCount', {
                  defaultValue: '{{reviewed}} of {{total}} reviewed',
                  reviewed: counts.reviewed,
                  total: counts.albums,
                })}
              </span>
            ) : null}
          </span>
        ) : null}
        {variant === 'hero' ? (
          <span className={styles.buttonText}>
            {locked
              ? changed
                ? t('library.lock.changed', { defaultValue: 'Changed' })
                : t('library.lock.reviewed', { defaultValue: 'Reviewed' })
              : t('library.lock.lock', { defaultValue: 'Lock' })}
          </span>
        ) : null}
      </button>
      {open ? (
        // #2143: the sheet is portaled to the body, but its clicks still bubble
        // up the react tree to whatever holds the padlock. on an album row that
        // toggled the row, and two quick presses opened the album page.
        <span className={styles.sheetHost} onClick={(event) => event.stopPropagation()}>
          <ReviewLockSheet
            entity={entity}
            id={id}
            name={name}
            artistId={artistId}
            onOpenAlbum={onOpenAlbum}
            onClose={() => setOpen(false)}
          />
        </span>
      ) : null}
    </>
  );
}

export function ReviewLockSheet({
  entity,
  id,
  name,
  artistId,
  onOpenAlbum,
  onClose,
}: {
  entity: LockEntity;
  id: number;
  name: string;
  artistId?: number;
  onOpenAlbum?: (albumId: number) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const invalidate = useInvalidateLocks();
  const query = useQuery(lockQueryOptions(entity, id));
  const lock = query.data;
  const shown: LockScope[] =
    entity === 'artist' ? ARTIST_SCOPES : (lock?.scope_options ?? []).map((option) => option.scope);
  const [picked, setPicked] = useState<Set<LockScope> | null>(null);
  const [withAlbums, setWithAlbums] = useState(true);
  const [busy, setBusy] = useState(false);
  // focus lands on the name, not on Close with a ring round it
  const titleRef = useRef<HTMLHeadingElement>(null);

  // a lock that exists shows its own switches; a new one starts with all on
  useEffect(() => {
    if (!lock || picked) return;
    setPicked(new Set(lock.locked ? lock.scopes.filter((s) => shown.includes(s)) : shown));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lock]);

  const canLock = Boolean(lock?.can_lock) && isAdmin();
  const scopes = shown.filter((scope) => picked?.has(scope));
  const dirty =
    lock?.locked === true &&
    (scopes.length !== lock.scopes.filter((s) => shown.includes(s)).length ||
      scopes.some((scope) => !lock.scopes.includes(scope)));

  async function run(work: () => Promise<LockState>, done: string): Promise<boolean> {
    setBusy(true);
    try {
      const next = await work();
      queryClient.setQueryData(lockQueryOptions(entity, id).queryKey, next);
      invalidate();
      void queryClient.invalidateQueries({ queryKey: [...LIBRARY_V2_QUERY_KEY, 'history'] });
      window.showToast?.(done, 'success');
      return true;
    } catch (error) {
      window.showToast?.(
        (error as Error).message ||
          t('library.lock.thatDidNotWork', { defaultValue: 'That did not work' }),
        'error',
      );
      return false;
    } finally {
      setBusy(false);
    }
  }

  const lockNow = () =>
    run(
      () =>
        saveLock(entity, id, {
          scopes,
          ...(entity === 'artist' && withAlbums ? { albums: true } : {}),
        }),
      t('library.lock.lockedName', { defaultValue: '{{name}} is locked', name }),
    );

  async function lockAndNext() {
    if (!(await lockNow()) || !artistId) return;
    try {
      const review = await fetchArtistReview(artistId, id);
      if (review.next_album_id && onOpenAlbum) {
        onClose();
        onOpenAlbum(review.next_album_id);
      } else {
        window.showToast?.(
          t('library.lock.lastOne', {
            defaultValue: 'That was the last one. Every album here is reviewed.',
          }),
          'success',
        );
        onClose();
      }
    } catch {
      onClose();
    }
  }

  const reviewed = lockDate(lock?.locked_at);
  const pinned = lock
    ? [
        lock.field_locks.artwork
          ? t('library.lock.artworkPicked', { defaultValue: 'Artwork you picked' })
          : '',
        lock.field_locks.genres
          ? t('library.lock.genresCleanup', { defaultValue: 'Genres from a cleanup' })
          : '',
        lock.field_locks.edition
          ? t('library.lock.editionPinned', { defaultValue: 'Edition you pinned' })
          : '',
      ].filter(Boolean)
    : [];

  return (
    <DialogFrame
      open
      aria-label={
        lock?.locked
          ? t('library.lock.lockedName', { defaultValue: '{{name}} is locked', name })
          : t('library.lock.lockName', { defaultValue: 'Lock {{name}}', name })
      }
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      viewportClassName={styles.viewport}
      initialFocus={titleRef}
      className={styles.sheet}
    >
      <header className={styles.head}>
        <span className={`${styles.seal} ${lock?.locked ? styles.sealLocked : ''}`}>
          <Padlock locked={Boolean(lock?.locked)} size={26} />
        </span>
        <div className={styles.headText}>
          <p className={styles.eyebrow}>
            {entity === 'album'
              ? t('library.lock.album', { defaultValue: 'Album' })
              : t('library.lock.artist', { defaultValue: 'Artist' })}
          </p>
          <h2 ref={titleRef} tabIndex={-1} className={styles.title} title={name}>
            {name}
          </h2>
          <p className={styles.sub}>
            {!lock
              ? ' '
              : lock.locked
                ? reviewed
                  ? t('library.lock.reviewedWithDate', {
                      defaultValue:
                        'Reviewed {{date}}. Nothing automated changes what is switched on below.',
                      date: reviewed,
                    })
                  : t('library.lock.reviewedAlone', {
                      defaultValue:
                        'Reviewed. Nothing automated changes what is switched on below.',
                    })
                : t('library.lock.lockHint', {
                    defaultValue:
                      'Lock it once you have it right. Scans, enrichment and repair jobs leave it alone after that, and it counts as reviewed.',
                  })}
          </p>
        </div>
        <button
          type="button"
          className={styles.close}
          aria-label={t('common.action.close', { defaultValue: 'Close' })}
          onClick={onClose}
        >
          <svg
            width="16"
            height="16"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            aria-hidden="true"
          >
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </header>

      <div className={styles.body}>
        {query.isError ? (
          <p className={styles.note}>
            {t('library.lock.readFailed', { defaultValue: 'Could not read the lock.' })}
          </p>
        ) : !lock || !picked ? (
          <div className={styles.loading} aria-hidden="true" />
        ) : (
          <>
            {lock.changed_since_review ? (
              <div className={styles.changed} role="status">
                <div>
                  <strong>
                    {t('library.lock.changedSinceYourReview', {
                      defaultValue: 'Changed since your review',
                    })}
                  </strong>
                  <span>
                    {t('library.lock.changedDetail', {
                      defaultValue:
                        'A file was replaced, renamed, added or removed after you locked it.',
                    })}
                  </span>
                </div>
                {canLock ? (
                  <button
                    type="button"
                    className={styles.quiet}
                    disabled={busy}
                    onClick={() =>
                      void run(
                        () => saveLock(entity, id, { scopes }),
                        t('library.lock.markedReviewedAgain', {
                          defaultValue: 'Marked as reviewed again',
                        }),
                      )
                    }
                  >
                    {t('library.lock.markReviewedAgain', {
                      defaultValue: 'Mark reviewed again',
                    })}
                  </button>
                ) : null}
              </div>
            ) : null}

            <section>
              <h3 className={styles.label}>
                {t('library.lock.leftAlone', { defaultValue: 'Left alone' })}
              </h3>
              <div className={styles.switches}>
                {shown.map((scope) => {
                  const option = lock.scope_options.find((o) => o.scope === scope);
                  const on = picked.has(scope);
                  return (
                    <button
                      key={scope}
                      type="button"
                      role="switch"
                      aria-checked={on}
                      disabled={!canLock || busy}
                      className={styles.switchRow}
                      onClick={() =>
                        setPicked((current) => {
                          const next = new Set(current ?? []);
                          if (next.has(scope)) next.delete(scope);
                          else next.add(scope);
                          return next;
                        })
                      }
                    >
                      <span>
                        <strong>
                          {(entity === 'artist' && artistScopeLabel(scope)) ||
                            option?.label ||
                            scope}
                        </strong>
                        <small>{scopeCopy(scope, entity)}</small>
                      </span>
                      <span className={styles.switch} aria-hidden="true" />
                    </button>
                  );
                })}
              </div>
              <p className={styles.note}>
                {entity === 'album'
                  ? t('library.lock.noteAlbum', {
                      defaultValue:
                        'Missing tracks still download. A missing or damaged file is still reported, and fixing it is left to you. Anything you do on this page yourself still works.',
                    })
                  : t('library.lock.noteArtist', {
                      defaultValue:
                        'This covers the artist. Albums are locked one by one, so a new release still gets tagged.',
                    })}
              </p>
            </section>

            {entity === 'artist' && !lock.locked && canLock && (lock.review?.albums ?? 0) > 0 ? (
              <button
                type="button"
                role="switch"
                aria-checked={withAlbums}
                className={`${styles.switchRow} ${styles.also}`}
                onClick={() => setWithAlbums((current) => !current)}
              >
                <span>
                  <strong>
                    {t('library.lock.andAllAlbums', { defaultValue: 'And all current albums' })}
                  </strong>
                  <small>
                    {t('library.lock.albumsWithFiles', {
                      defaultValue: '{{count}} with files today',
                      count: lock.review?.albums ?? 0,
                    })}
                    {lock.review?.reviewed
                      ? t('library.lock.alreadyReviewed', {
                          defaultValue: ', {{count}} already reviewed',
                          count: lock.review.reviewed,
                        })
                      : ''}
                  </small>
                </span>
                <span className={styles.switch} aria-hidden="true" />
              </button>
            ) : null}

            {pinned.length ? (
              <section>
                <h3 className={styles.label}>
                  {t('library.lock.alreadyKept', { defaultValue: 'Already kept' })}
                </h3>
                <div className={styles.chips}>
                  {pinned.map((text) => (
                    <span key={text} className={styles.chip}>
                      {text}
                    </span>
                  ))}
                </div>
              </section>
            ) : null}

            {lock.locked ? (
              <section>
                <h3 className={styles.label}>
                  {t('library.lock.keptAway', { defaultValue: 'Kept away' })}
                </h3>
                {lock.skips.length ? (
                  <ul className={styles.skips}>
                    {lock.skips.map((skip) => (
                      <li key={`${skip.scope}:${skip.what}`}>
                        <span className={styles.skipWhat}>{skip.what}</span>
                        <span className={styles.skipMeta}>
                          {lock.scope_options.find((o) => o.scope === skip.scope)?.label ??
                            skip.scope}
                          {skip.times > 1
                            ? t('library.lock.timesCount', {
                                count: skip.times,
                                defaultValue_one: ' · {{count}} time',
                                defaultValue_other: ' · {{count}} times',
                              })
                            : ''}
                          {lockDate(skip.last_at) ? ` · ${lockDate(skip.last_at)}` : ''}
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className={styles.note}>
                    {t('library.lock.nothingTried', {
                      defaultValue: 'Nothing has tried to change it yet.',
                    })}
                  </p>
                )}
              </section>
            ) : null}
          </>
        )}
      </div>

      {lock && picked && canLock ? (
        <footer className={styles.foot}>
          {lock.locked ? (
            <button
              type="button"
              className={styles.quiet}
              disabled={busy}
              onClick={async () => {
                if (
                  await run(
                    () => removeLock(entity, id),
                    t('library.lock.unlockedName', {
                      defaultValue: '{{name}} is unlocked',
                      name,
                    }),
                  )
                )
                  onClose();
              }}
            >
              {t('library.lock.unlock', { defaultValue: 'Unlock' })}
            </button>
          ) : (
            <span />
          )}
          <div className={styles.footEnd}>
            {lock.locked ? (
              <button
                type="button"
                className={styles.primary}
                disabled={busy || !dirty}
                onClick={() =>
                  void run(
                    () => saveLock(entity, id, { scopes, review: false }),
                    scopes.length
                      ? t('library.lock.lockUpdated', { defaultValue: 'Lock updated' })
                      : t('library.lock.unlockedName', {
                          defaultValue: '{{name}} is unlocked',
                          name,
                        }),
                  )
                }
              >
                {t('common.action.save', { defaultValue: 'Save' })}
              </button>
            ) : (
              <>
                {entity === 'album' && artistId && onOpenAlbum ? (
                  <button
                    type="button"
                    className={styles.quiet}
                    disabled={busy || scopes.length === 0}
                    onClick={() => void lockAndNext()}
                  >
                    {t('library.lock.lockAndNext', { defaultValue: 'Lock and next' })}
                  </button>
                ) : null}
                <button
                  type="button"
                  className={styles.primary}
                  disabled={busy || scopes.length === 0}
                  onClick={async () => {
                    if (await lockNow()) onClose();
                  }}
                >
                  <Padlock locked size={15} />
                  {t('library.lock.lock', { defaultValue: 'Lock' })}
                </button>
              </>
            )}
          </div>
        </footer>
      ) : null}
    </DialogFrame>
  );
}

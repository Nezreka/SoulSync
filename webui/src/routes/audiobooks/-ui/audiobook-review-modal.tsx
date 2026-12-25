import { useEffect, useState } from 'react';

import { EmptyState, Spinner } from '@/components/primitives';
import { t as i18nT, useTranslation } from '@/i18n';
import { useMyPermissions } from '@/platform/shell/my-permissions';

import type { AudiobookBlockedRelease, AudiobookRecycledBook } from '../-audiobooks.types';

import {
  clearBlocklist,
  emptyRecycleBin,
  fetchBlocklist,
  fetchRecycleBin,
  purgeRecycledBook,
  restoreRecycledBook,
  unblockRelease,
} from '../-audiobooks.api';
import { AudiobookOverlay } from './audiobook-overlay';
import styles from './audiobooks-page.module.css';

type Pane = 'recycle' | 'blocklist';

function when(seconds: number): string {
  if (!seconds) return '';
  const days = Math.floor((Date.now() / 1000 - seconds) / 86400);
  if (days < 1) return i18nT('audiobooks.review.today', { defaultValue: 'today' });
  if (days === 1) return i18nT('audiobooks.review.yesterday', { defaultValue: 'yesterday' });
  return i18nT('audiobooks.review.daysAgo', {
    defaultValue: '{{count}} days ago',
    count: days,
  });
}

/**
 * The two things SoulSync is holding back: books you deleted, and releases it
 * will not fetch.
 *
 * One modal with two panes, the way the video side pairs them — they answer
 * the same question from opposite ends ("what did I remove, and can I undo
 * it") and splitting them across two entry points made neither discoverable.
 */
export function AudiobookReviewModal({
  onClose,
  initialPane = 'recycle',
}: {
  onClose: () => void;
  initialPane?: Pane;
}) {
  const { t } = useTranslation();
  // the recycle bin is books deleted from shared storage: the admin's
  // (#2201). a member who gets books keeps their own blocklist
  const admin = useMyPermissions().isAdmin;
  const [pane, setPane] = useState<Pane>(admin ? initialPane : 'blocklist');
  const [bin, setBin] = useState<AudiobookRecycledBook[]>([]);
  const [keepDays, setKeepDays] = useState(7);
  const [blocked, setBlocked] = useState<AudiobookBlockedRelease[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');

  const load = async () => {
    const [recycle, blocklist] = await Promise.all([
      admin ? fetchRecycleBin() : Promise.resolve({ entries: [], keepDays: 0 }),
      fetchBlocklist(),
    ]);
    setBin(recycle.entries);
    setKeepDays(recycle.keepDays);
    setBlocked(blocklist);
    setLoading(false);
  };

  useEffect(() => {
    void load();
  }, []);

  const restore = async (entry: AudiobookRecycledBook) => {
    setBusy(entry.name);
    const result = await restoreRecycledBook(entry.name);
    setBusy('');
    if (result.ok) {
      setBin((prev) => prev.filter((e) => e.name !== entry.name));
      setMessage(
        t('audiobooks.review.restored', {
          defaultValue: '"{{title}}" is back in your library.',
          title: entry.original,
        }),
      );
    } else {
      setMessage(
        result.error ||
          t('audiobooks.review.restoreFailed', { defaultValue: 'Could not put that book back.' }),
      );
    }
  };

  const purge = async (entry: AudiobookRecycledBook) => {
    const ok = await window.showConfirmDialog?.({
      title: t('audiobooks.review.purgeTitle', { defaultValue: 'Delete permanently' }),
      message: t('audiobooks.review.purgeMessage', {
        defaultValue: 'Erase "{{title}}" for good? This cannot be undone.',
        title: entry.original,
      }),
      confirmText: t('audiobooks.review.purgeConfirm', { defaultValue: 'Delete' }),
      destructive: true,
    });
    if (ok === false) return;
    setBusy(entry.name);
    await purgeRecycledBook(entry.name);
    setBusy('');
    setBin((prev) => prev.filter((e) => e.name !== entry.name));
  };

  const emptyAll = async () => {
    const ok = await window.showConfirmDialog?.({
      title: t('audiobooks.review.emptyAllTitle', { defaultValue: 'Empty the recycle bin' }),
      message: t('audiobooks.review.emptyAllMessage', {
        defaultValue:
          'Permanently erase all {{count}} books? This frees the space now and cannot be undone.',
        count: bin.length,
      }),
      confirmText: t('audiobooks.review.emptyAllConfirm', { defaultValue: 'Empty bin' }),
      destructive: true,
    });
    if (ok === false) return;
    await emptyRecycleBin();
    setBin([]);
  };

  const unblock = async (key: string) => {
    await unblockRelease(key);
    setBlocked((prev) => prev.filter((r) => r.key !== key));
  };

  const clearAll = async () => {
    const ok = await window.showConfirmDialog?.({
      title: t('audiobooks.review.clearAllTitle', { defaultValue: 'Clear the blocklist' }),
      message: t('audiobooks.review.clearAllMessage', {
        defaultValue: 'Unblock all {{count}} releases? They can be found and grabbed again.',
        count: blocked.length,
      }),
      confirmText: t('audiobooks.review.clearAllConfirm', { defaultValue: 'Clear' }),
      destructive: true,
    });
    if (ok === false) return;
    await clearBlocklist();
    setBlocked([]);
  };

  return (
    <AudiobookOverlay
      onClose={onClose}
      label={t('audiobooks.review.overlayLabel', { defaultValue: 'Recycle bin and blocklist' })}
    >
      <div className={styles.modal}>
        <header className={styles.modalHeader}>
          <div>
            <span className={styles.modalEyebrow}>
              {t('audiobooks.review.eyebrow', { defaultValue: 'Review' })}
            </span>
            <h2 className={styles.modalTitle}>
              {t('audiobooks.review.title', { defaultValue: 'Removed & refused' })}
            </h2>
          </div>
          <button
            type="button"
            className={styles.modalClose}
            onClick={onClose}
            aria-label={t('audiobooks.review.close', { defaultValue: 'Close' })}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path
                d="M6 6l12 12M18 6L6 18"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
              />
            </svg>
          </button>
        </header>

        <div className={styles.reviewPills}>
          {admin && (
            <button
              type="button"
              className={`${styles.reviewPill} ${pane === 'recycle' ? styles.reviewPillActive : ''}`}
              onClick={() => setPane('recycle')}
            >
              {t('audiobooks.review.tabRecycle', {
                defaultValue: '🗑 Recycle bin ({{count}})',
                count: bin.length,
              })}
            </button>
          )}
          <button
            type="button"
            className={`${styles.reviewPill} ${pane === 'blocklist' ? styles.reviewPillActive : ''}`}
            onClick={() => setPane('blocklist')}
          >
            {t('audiobooks.review.tabBlocklist', {
              defaultValue: '⛔ Blocklist ({{count}})',
              count: blocked.length,
            })}
          </button>
        </div>

        {message && <p className={styles.modalMessage}>{message}</p>}

        <div className={styles.modalBody}>
          {loading ? (
            <div className={styles.modalLoading}>
              <Spinner size={18} />
              {t('audiobooks.review.loading', { defaultValue: 'Loading…' })}
            </div>
          ) : pane === 'recycle' ? (
            bin.length === 0 ? (
              <EmptyState
                className={styles.emptyState}
                title={t('audiobooks.review.binEmptyTitle', { defaultValue: 'The bin is empty' })}
                description={
                  keepDays > 0
                    ? t('audiobooks.review.binEmptyWait', {
                        defaultValue:
                          'Deleted books wait here for {{count}} days before being erased, so a mis-click can be undone.',
                        count: keepDays,
                      })
                    : t('audiobooks.review.binEmptyOff', {
                        defaultValue:
                          'Recycling is turned off, so deleting a book erases it immediately.',
                      })
                }
              />
            ) : (
              <>
                <p className={styles.blocklistNote}>
                  {keepDays > 0
                    ? t('audiobooks.review.binNoteErased', {
                        defaultValue:
                          'Erased automatically after {{count}} days. Until then the space is still used — empty the bin to free it now.',
                        count: keepDays,
                      })
                    : t('audiobooks.review.binNoteOff', {
                        defaultValue: 'Recycling is turned off, so nothing new will arrive here.',
                      })}
                </p>
                <ul className={styles.releaseList}>
                  {bin.map((entry) => (
                    <li className={styles.releaseRow} key={entry.name}>
                      <div className={styles.releaseMain}>
                        <span className={styles.releaseTitle}>{entry.original}</span>
                        <div className={styles.releaseTags}>
                          <span className={styles.releaseTag}>
                            {entry.age_days < 1
                              ? t('audiobooks.review.today', { defaultValue: 'today' })
                              : t('audiobooks.review.daysAgo', {
                                  defaultValue: '{{count}} days ago',
                                  count: entry.age_days,
                                })}
                          </span>
                          {keepDays > 0 && (
                            <span className={styles.releaseTag}>
                              {t('audiobooks.review.daysLeft', {
                                defaultValue: '{{count}} days left',
                                count: Math.max(0, Math.ceil(keepDays - entry.age_days)),
                              })}
                            </span>
                          )}
                        </div>
                        {entry.original_path && (
                          <span className={styles.releaseReasons} title={entry.original_path}>
                            {entry.original_path}
                          </span>
                        )}
                      </div>
                      <div className={styles.reviewRowActions}>
                        <button
                          type="button"
                          className={styles.releaseGrab}
                          onClick={() => void restore(entry)}
                          disabled={busy === entry.name}
                        >
                          {busy === entry.name
                            ? '…'
                            : t('audiobooks.review.restore', { defaultValue: 'Restore' })}
                        </button>
                        <button
                          type="button"
                          className={styles.libraryDelete}
                          onClick={() => void purge(entry)}
                          disabled={busy === entry.name}
                        >
                          {t('audiobooks.review.delete', { defaultValue: 'Delete' })}
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
                <button
                  type="button"
                  className={styles.blocklistClear}
                  onClick={() => void emptyAll()}
                >
                  {t('audiobooks.review.emptyBin', {
                    defaultValue: 'Empty the bin and free the space',
                  })}
                </button>
              </>
            )
          ) : blocked.length === 0 ? (
            <EmptyState
              className={styles.emptyState}
              title={t('audiobooks.review.nothingBlockedTitle', {
                defaultValue: 'Nothing is blocked',
              })}
              description={
                <>
                  {t('audiobooks.review.nothingBlockedNote', {
                    defaultValue:
                      'A release lands here when its download fails, so the wishlist stops finding the same broken copy. You can also block one by hand from the releases list.',
                  })}
                </>
              }
            />
          ) : (
            <>
              <p className={styles.blocklistNote}>
                {t('audiobooks.review.blocklistNote', {
                  defaultValue:
                    'These are releases, not books. The books are still wanted — only these particular copies are refused.',
                })}
              </p>
              <ul className={styles.releaseList}>
                {blocked.map((row) => (
                  <li className={styles.releaseRow} key={row.key}>
                    <div className={styles.releaseMain}>
                      <span className={styles.releaseTitle}>{row.release_title || row.key}</span>
                      <div className={styles.releaseTags}>
                        {row.book_title && (
                          <span className={styles.releaseTag}>{row.book_title}</span>
                        )}
                        {row.indexer && <span className={styles.releaseTag}>{row.indexer}</span>}
                        {row.protocol && <span className={styles.releaseTag}>{row.protocol}</span>}
                        {row.blocked_at > 0 && (
                          <span className={styles.releaseTag}>{when(row.blocked_at)}</span>
                        )}
                      </div>
                      {row.reason && <span className={styles.releaseReasons}>{row.reason}</span>}
                    </div>
                    <button
                      type="button"
                      className={styles.releaseGrab}
                      onClick={() => void unblock(row.key)}
                    >
                      {t('audiobooks.review.unblock', { defaultValue: 'Unblock' })}
                    </button>
                  </li>
                ))}
              </ul>
              <button
                type="button"
                className={styles.blocklistClear}
                onClick={() => void clearAll()}
              >
                {t('audiobooks.review.clearWholeBlocklist', {
                  defaultValue: 'Clear the whole blocklist',
                })}
              </button>
            </>
          )}
        </div>
      </div>
    </AudiobookOverlay>
  );
}

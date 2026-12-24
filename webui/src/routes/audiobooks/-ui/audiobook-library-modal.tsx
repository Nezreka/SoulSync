import { Link } from '@tanstack/react-router';
import { useEffect, useMemo, useRef, useState } from 'react';

import { EmptyState } from '@/components/primitives';
import { dateLocale, t as i18nT, useTranslation } from '@/i18n';
import { useMyPermissions } from '@/platform/shell/my-permissions';

import type { AudiobookLibraryEntry, AudiobookLibraryScan } from '../-audiobooks.types';

import { deleteLibraryBook, fetchLibrary, scanLibrary } from '../-audiobooks.api';
import { AudiobookLibraryMatch } from './audiobook-library-match';
import styles from './audiobook-library.module.css';
import { AudiobookOverlay } from './audiobook-overlay';

function size(bytes: number): string {
  return bytes >= 1024 ** 3
    ? i18nT('audiobooks.libraryModal.sizeGb', {
        size: (bytes / 1024 ** 3).toFixed(1),
        defaultValue: '{{size}} GB',
      })
    : i18nT('audiobooks.libraryModal.sizeMb', {
        size: Math.round(bytes / 1024 ** 2),
        defaultValue: '{{size}} MB',
      });
}

function duration(minutes: number): string {
  return minutes >= 60
    ? i18nT('audiobooks.libraryModal.durationHours', {
        hours: Math.floor(minutes / 60),
        minutes: minutes % 60,
        defaultValue: '{{hours}}h {{minutes}}m',
      })
    : i18nT('audiobooks.libraryModal.durationMinutes', {
        minutes,
        defaultValue: '{{minutes}}m',
      });
}

const ORIGINS: Record<string, string> = {
  get soulsync() {
    return i18nT('audiobooks.libraryModal.originSoulsyncDownload', {
      defaultValue: 'SoulSync download',
    });
  },
  get disk() {
    return i18nT('audiobooks.libraryModal.originFoundOnDisk', { defaultValue: 'Found on disk' });
  },
  get unknown() {
    return i18nT('audiobooks.libraryModal.originUnknown', { defaultValue: 'Origin unknown' });
  },
};
const MATCHES: Record<string, string> = {
  get identifier() {
    return i18nT('audiobooks.libraryModal.matchIdentifier', {
      defaultValue: 'Identified by ASIN',
    });
  },
  get automatic() {
    return i18nT('audiobooks.libraryModal.matchAutomatic', { defaultValue: 'Auto-matched' });
  },
  get confirmed() {
    return i18nT('audiobooks.libraryModal.matchConfirmed', { defaultValue: 'Confirmed by you' });
  },
  get unmatched() {
    return i18nT('audiobooks.libraryModal.matchUnmatched', { defaultValue: 'Unmatched' });
  },
  get suggested() {
    return i18nT('audiobooks.libraryModal.matchSuggested', { defaultValue: 'Review matches' });
  },
  get ignored() {
    return i18nT('audiobooks.libraryModal.matchIgnored', { defaultValue: 'Kept unmatched' });
  },
  get changed() {
    return i18nT('audiobooks.libraryModal.matchChanged', {
      defaultValue: 'Files changed · review',
    });
  },
  get error() {
    return i18nT('audiobooks.libraryModal.matchError', { defaultValue: 'Match lookup failed' });
  },
};
function matchedAsin(book: AudiobookLibraryEntry): string {
  // a member's read has no match_status: the server only sends the asin once
  // the match is settled (#2201)
  if (book.match_status === undefined) return book.catalog_asin || '';
  return ['identifier', 'automatic', 'confirmed'].includes(book.match_status)
    ? book.catalog_asin || ''
    : '';
}
function needsReview(book: AudiobookLibraryEntry): boolean {
  return !matchedAsin(book) && book.match_status !== 'ignored';
}

function Cover({ book, admin }: { book: AudiobookLibraryEntry; admin: boolean }) {
  const { t } = useTranslation();
  const [failed, setFailed] = useState(false);
  return (
    <div className={styles.art}>
      {book.cover_url && !failed ? (
        <img src={book.cover_url} alt="" loading="lazy" onError={() => setFailed(true)} />
      ) : (
        <div className={styles.coverFallback} aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.4">
            <path d="M4 14v-3a8 8 0 0 1 16 0v3M4 13H2v7h5v-7H4Zm16 0h2v7h-5v-7h3Z" />
          </svg>
          <span>{book.title}</span>
          <small>
            {book.author ||
              t('audiobooks.libraryModal.coverAudiobook', { defaultValue: 'AUDIOBOOK' })}
          </small>
        </div>
      )}
      {admin && (
        <span className={styles.format}>
          {(book.audio_format || '').toUpperCase() ||
            t('audiobooks.libraryModal.coverAudio', { defaultValue: 'AUDIO' })}
        </span>
      )}
    </div>
  );
}

/**
 * the library itself, with or without a dialog around it.
 *
 * it lives at /audiobooks/library as a page (a url that can be linked,
 * reloaded and sent), and the modal wrapper below is kept for the places
 * that still open it in place. `embedded` hides the dialog's close control
 * and stops links from closing anything.
 */
export function AudiobookLibraryPanel({
  onClose,
  embedded = false,
}: {
  onClose?: () => void;
  embedded?: boolean;
}) {
  const { t } = useTranslation();
  const [books, setBooks] = useState<AudiobookLibraryEntry[]>([]);
  const [root, setRoot] = useState('');
  const [scan, setScan] = useState<AudiobookLibraryScan>({ status: 'never' });
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [filter, setFilter] = useState('');
  const [sort, setSort] = useState('title');
  const [matchFilter, setMatchFilter] = useState('all');
  const [originFilter, setOriginFilter] = useState('all');
  const [reviewBook, setReviewBook] = useState<AudiobookLibraryEntry | null>(null);
  const [confirm, setConfirm] = useState('');
  const [revision, setRevision] = useState(0);
  const [queuedAt, setQueuedAt] = useState(0);
  const scanBaseline = useRef(0);
  // the files, where they came from, matching, delete and the scan are the
  // admin's (#2201): the server sends a member the shelf only and refuses
  // the rest, so a member is never offered any of it
  const admin = useMyPermissions().isAdmin;

  useEffect(() => {
    let active = true;
    let pending = false;
    const refresh = async () => {
      if (pending) return;
      pending = true;
      try {
        const data = await fetchLibrary();
        if (!active) return;
        setBooks(data.books);
        setRoot(data.root);
        setScan(data.scan);
        setLoadError('');
        if (queuedAt && (data.scan.started_at || 0) > scanBaseline.current) {
          setQueuedAt(0);
          setMessage('');
        } else if (queuedAt && Date.now() - queuedAt > 45_000) {
          setQueuedAt(0);
          setMessage(
            i18nT('audiobooks.libraryModal.scanNotStarted', {
              defaultValue:
                'The scan has not started. Check its run history on the Automations page.',
            }),
          );
        }
      } catch (error) {
        if (active)
          setLoadError(
            error instanceof Error
              ? error.message
              : i18nT('audiobooks.libraryModal.loadError', {
                  defaultValue: 'Could not read your library.',
                }),
          );
      } finally {
        pending = false;
        if (active) setLoading(false);
      }
    };
    void refresh();
    const timer = window.setInterval(
      () => void refresh(),
      scan.status === 'running' || queuedAt ? 3000 : 30000,
    );
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [revision, queuedAt, scan.status]);

  const reviewCount = books.filter(needsReview).length;
  const totalBytes = books.reduce((sum, book) => sum + (book.size_bytes || 0), 0);
  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return books
      .filter(
        (book) =>
          (matchFilter === 'all' ||
            (matchFilter === 'review' ? needsReview(book) : Boolean(matchedAsin(book)))) &&
          (originFilter === 'all' || (book.origin || 'unknown') === originFilter) &&
          (!needle ||
            [book.title, book.author, book.narrator, book.series_title].some((s) =>
              s.toLowerCase().includes(needle),
            )),
      )
      .sort((a, b) =>
        sort === 'recent'
          ? b.imported_at - a.imported_at
          : sort === 'size'
            ? b.size_bytes - a.size_bytes
            : (sort === 'author' ? a.author.localeCompare(b.author) : 0) ||
              a.title.localeCompare(b.title),
      );
  }, [books, filter, sort, matchFilter, originFilter]);

  const startScan = async () => {
    scanBaseline.current = scan.started_at || 0;
    setQueuedAt(Date.now());
    setMessage('');
    try {
      await scanLibrary();
    } catch (error) {
      setQueuedAt(0);
      setMessage(
        error instanceof Error
          ? error.message
          : t('audiobooks.libraryModal.scanStartError', {
              defaultValue: 'Could not start the scan.',
            }),
      );
    }
  };

  const remove = async (book: AudiobookLibraryEntry) => {
    setBusy(book.asin);
    try {
      const result = await deleteLibraryBook(book.asin);
      if (result.ok) {
        setBooks((prev) => prev.filter((b) => b.asin !== book.asin));
        setConfirm('');
        setRevision((value) => value + 1);
        setMessage(
          result.recycled
            ? t('audiobooks.libraryModal.deletedToBin', {
                title: book.title,
                defaultValue: '“{{title}}” moved to the recycle bin.',
              })
            : t('audiobooks.libraryModal.deleted', {
                title: book.title,
                defaultValue: '“{{title}}” was deleted.',
              }),
        );
      } else
        setMessage(
          result.error ||
            t('audiobooks.libraryModal.deleteError', {
              defaultValue: 'Could not delete that book.',
            }),
        );
    } catch (error) {
      setMessage(
        error instanceof Error
          ? error.message
          : t('audiobooks.libraryModal.deleteError', {
              defaultValue: 'Could not delete that book.',
            }),
      );
    } finally {
      setBusy('');
    }
  };

  const scanning = scan.status === 'running' || queuedAt > 0;
  const scanText = queuedAt
    ? t('audiobooks.libraryModal.startingScan', { defaultValue: 'Starting scan…' })
    : scan.status === 'running'
      ? scan.phase === 'matching'
        ? t('audiobooks.libraryModal.matchingCatalogue', {
            count: scan.match_checked || 0,
            defaultValue: 'Matching catalogue · {{count}} checked',
          })
        : t('audiobooks.libraryModal.scanningFolder', {
            count: scan.checked || 0,
            defaultValue: 'Scanning folder · {{count}} books checked',
          })
      : scan.status === 'completed' && scan.finished_at
        ? t('audiobooks.libraryModal.lastScanned', {
            when: new Date(scan.finished_at * 1000).toLocaleString(dateLocale()),
            defaultValue: 'Last scanned {{when}}',
          })
        : scan.status === 'never'
          ? t('audiobooks.libraryModal.neverScanned', {
              defaultValue: 'This folder has not been scanned yet',
            })
          : t('audiobooks.libraryModal.scanNeedsAttention', {
              defaultValue: 'Scan needs attention',
            });

  return (
    <section className={`${styles.modal}${embedded ? ` ${styles.embedded}` : ''}`}>
      <header className={styles.header}>
        <div>
          <span className={styles.eyebrow}>
            {t('audiobooks.libraryModal.eyebrow', { defaultValue: 'Audiobooks / On your shelves' })}
          </span>
          <h2>{t('audiobooks.libraryModal.title', { defaultValue: 'Your library' })}</h2>
          <p>
            {loading ? (
              t('audiobooks.libraryModal.reading', { defaultValue: 'Reading your library…' })
            ) : (
              <>
                {t('audiobooks.libraryModal.bookCount', {
                  count: books.length,
                  defaultValue_one: '{{count}} book',
                  defaultValue_other: '{{count}} books',
                })}
                {admin && ' · '}
                {admin &&
                  t('audiobooks.libraryModal.onDisk', {
                    size: size(totalBytes),
                    defaultValue: '{{size}} on disk',
                  })}
              </>
            )}
          </p>
        </div>
        {!embedded && (
          <button
            type="button"
            className={styles.close}
            onClick={onClose}
            aria-label={t('audiobooks.libraryModal.closeLibrary', {
              defaultValue: 'Close library',
            })}
          >
            ×
          </button>
        )}
      </header>

      {!reviewBook && (
        <>
          {admin && (
            <div className={styles.scanPanel}>
              <div className={styles.scanInfo}>
                <strong>
                  <span className={scanning ? styles.activeDot : styles.dot} />
                  {scanText}
                </strong>
                <span className={styles.root} title={root}>
                  {root ||
                    t('audiobooks.libraryModal.setFolder', {
                      defaultValue: 'Set your audiobook folder in Settings → Library',
                    })}
                </span>
                {scan.status === 'completed' && (
                  <small>
                    {t('audiobooks.libraryModal.scanSummary', {
                      added: scan.adopted || 0,
                      updated: scan.updated || 0,
                      removed: scan.removed || 0,
                      defaultValue: '{{added}} added · {{updated}} refreshed · {{removed}} missing',
                    })}
                  </small>
                )}
              </div>
              <div className={styles.scanActions}>
                <button
                  type="button"
                  className={styles.primary}
                  onClick={() => void startScan()}
                  disabled={scanning || loading}
                >
                  {scanning
                    ? t('audiobooks.libraryModal.scanning', { defaultValue: 'Scanning…' })
                    : t('audiobooks.libraryModal.scanFolder', { defaultValue: 'Scan folder' })}
                </button>
                <Link
                  to="/automations"
                  search={{ action: 'audiobook_scan_library' }}
                  onClick={embedded ? undefined : onClose}
                >
                  {t('audiobooks.libraryModal.scheduleHistory', {
                    defaultValue: 'Schedule & history ↗',
                  })}
                </Link>
              </div>
            </div>
          )}
          {admin && scan.error && (
            <p className={styles.notice} role="status">
              {scan.error}
            </p>
          )}
          {message && (
            <p className={styles.notice} role="status">
              {message}
            </p>
          )}
          {loadError && (
            <p className={styles.notice} role="alert">
              {loadError}{' '}
              <button type="button" onClick={() => setRevision((v) => v + 1)}>
                {t('audiobooks.libraryModal.retry', { defaultValue: 'Retry' })}
              </button>
            </p>
          )}

          <div className={styles.toolbar}>
            <input
              type="search"
              aria-label={t('audiobooks.libraryModal.searchLibrary', {
                defaultValue: 'Search library',
              })}
              placeholder={t('audiobooks.libraryModal.searchPlaceholder', {
                defaultValue: 'Search title, author, narrator or series…',
              })}
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
            <select
              aria-label={t('audiobooks.libraryModal.sortLibrary', {
                defaultValue: 'Sort library',
              })}
              value={sort}
              onChange={(e) => setSort(e.target.value)}
            >
              <option value="title">
                {t('audiobooks.libraryModal.sortTitle', { defaultValue: 'Title A–Z' })}
              </option>
              <option value="author">
                {t('audiobooks.libraryModal.sortAuthor', { defaultValue: 'Author A–Z' })}
              </option>
              <option value="recent">
                {t('audiobooks.libraryModal.sortRecent', { defaultValue: 'Recently added' })}
              </option>
              {admin && (
                <option value="size">
                  {t('audiobooks.libraryModal.sortLargest', { defaultValue: 'Largest first' })}
                </option>
              )}
            </select>
          </div>
          {admin && (
            <div className={styles.filters}>
              <button
                type="button"
                aria-pressed={matchFilter === 'all'}
                onClick={() => setMatchFilter('all')}
              >
                {t('audiobooks.libraryModal.filterAll', { defaultValue: 'All books' })}{' '}
                <span>{books.length}</span>
              </button>
              <button
                type="button"
                aria-pressed={matchFilter === 'review'}
                onClick={() => setMatchFilter('review')}
              >
                {t('audiobooks.libraryModal.filterReview', { defaultValue: 'Needs review' })}{' '}
                <span>{reviewCount}</span>
              </button>
              <button
                type="button"
                aria-pressed={matchFilter === 'matched'}
                onClick={() => setMatchFilter('matched')}
              >
                {t('audiobooks.libraryModal.filterMatched', { defaultValue: 'Matched' })}
              </button>
              <select
                aria-label={t('audiobooks.libraryModal.filterOrigin', {
                  defaultValue: 'Filter by download origin',
                })}
                value={originFilter}
                onChange={(e) => setOriginFilter(e.target.value)}
              >
                <option value="all">
                  {t('audiobooks.libraryModal.originAll', { defaultValue: 'All origins' })}
                </option>
                <option value="soulsync">
                  {t('audiobooks.libraryModal.originSoulsyncDownloads', {
                    defaultValue: 'SoulSync downloads',
                  })}
                </option>
                <option value="disk">
                  {t('audiobooks.libraryModal.originFoundOnDisk', {
                    defaultValue: 'Found on disk',
                  })}
                </option>
                <option value="unknown">
                  {t('audiobooks.libraryModal.originUnknown', { defaultValue: 'Origin unknown' })}
                </option>
              </select>
            </div>
          )}
          {admin && Boolean(scan.match_pending) && (
            <p className={styles.notice}>
              {t('audiobooks.libraryModal.pendingNotice', {
                count: scan.match_pending,
                defaultValue:
                  '{{count}} books waiting for catalogue lookup. The automation processes a limited batch each run.',
              })}
            </p>
          )}
          {admin && Boolean(scan.match_errors) && (
            <p className={styles.notice}>
              {t('audiobooks.libraryModal.errorsNotice', {
                count: scan.match_errors,
                defaultValue:
                  '{{count}} catalogue lookups failed. Your files are indexed; matching will retry later.',
              })}
            </p>
          )}
        </>
      )}
      <div className={styles.body} aria-busy={loading}>
        {reviewBook && admin ? (
          <AudiobookLibraryMatch
            book={reviewBook}
            onBack={() => setReviewBook(null)}
            onSaved={() => {
              setReviewBook(null);
              setRevision((v) => v + 1);
              setMessage(
                t('audiobooks.libraryModal.matchUpdated', {
                  defaultValue: 'Catalogue match updated.',
                }),
              );
            }}
          />
        ) : loading ? (
          <p className={styles.empty}>
            {t('audiobooks.libraryModal.loadingShelves', { defaultValue: 'Loading your shelves…' })}
          </p>
        ) : books.length === 0 && !loadError ? (
          <EmptyState
            className={styles.empty}
            title={t('audiobooks.libraryModal.emptyTitle', {
              defaultValue: 'Your books belong here',
            })}
            description={
              admin ? (
                <>
                  {t('audiobooks.libraryModal.emptyAdmin', {
                    defaultValue:
                      'Scan your audiobook folder to find the books you already own, including those added outside SoulSync. Your files stay where they are.',
                  })}
                </>
              ) : (
                <>
                  {t('audiobooks.libraryModal.emptyMember', {
                    defaultValue: 'Nothing on the shelves yet.',
                  })}
                </>
              )
            }
          >
            {admin && (
              <button
                type="button"
                className={styles.primary}
                disabled={scanning}
                onClick={() => void startScan()}
              >
                {scanning
                  ? t('audiobooks.libraryModal.scanning', { defaultValue: 'Scanning…' })
                  : t('audiobooks.libraryModal.scanMyFolder', { defaultValue: 'Scan my folder' })}
              </button>
            )}
          </EmptyState>
        ) : shown.length === 0 && !loadError ? (
          <p className={styles.empty}>
            {t('audiobooks.libraryModal.noMatches', {
              defaultValue: 'No books match these filters.',
            })}
          </p>
        ) : (
          <ul className={styles.grid}>
            {shown.map((book) => (
              <li className={styles.card} key={book.asin}>
                {!matchedAsin(book) ? (
                  <Cover book={book} admin={admin} />
                ) : (
                  <Link
                    to="/audiobooks/$asin"
                    params={{ asin: matchedAsin(book) }}
                    onClick={embedded ? undefined : onClose}
                    aria-label={t('audiobooks.libraryModal.viewBook', {
                      title: book.title,
                      defaultValue: 'View {{title}}',
                    })}
                  >
                    <Cover book={book} admin={admin} />
                  </Link>
                )}
                <h3 title={book.title}>{book.title}</h3>
                <p className={styles.author} title={book.author}>
                  {book.author ||
                    t('audiobooks.libraryModal.unknownAuthor', { defaultValue: 'Unknown author' })}
                </p>
                {book.series_title && (
                  <p className={styles.series} title={book.series_title}>
                    {book.series_title}
                    {book.series_sequence ? ` · ${book.series_sequence}` : ''}
                  </p>
                )}
                <p className={styles.facts}>
                  {admin
                    ? `${book.runtime_minutes > 0 ? `${duration(book.runtime_minutes)} · ` : ''}${size(book.size_bytes)}`
                    : book.runtime_minutes > 0
                      ? duration(book.runtime_minutes)
                      : ''}
                </p>
                {admin && (
                  <div className={styles.badges}>
                    <span data-origin={book.origin || 'unknown'}>
                      {ORIGINS[book.origin || 'unknown']}
                    </span>
                    <button type="button" onClick={() => setReviewBook(book)}>
                      {MATCHES[book.match_status || 'unmatched']}
                    </button>
                  </div>
                )}
                {admin && (
                  <details className={styles.details}>
                    <summary>
                      {t('audiobooks.libraryModal.fileDetails', { defaultValue: 'File details' })}
                    </summary>
                    <p>
                      {book.file_count}{' '}
                      {t('audiobooks.common.audioFile', {
                        count: book.file_count,
                        defaultValue_one: 'audio file',
                        defaultValue_other: 'audio files',
                      })}
                    </p>
                    {book.narrator && (
                      <p>
                        {t('audiobooks.libraryModal.narratedByLine', {
                          name: book.narrator,
                          defaultValue: 'Narrated by {{name}}',
                        })}
                      </p>
                    )}
                    <p className={styles.path}>{book.path}</p>
                    {book.grouping && <p>{book.grouping}</p>}
                    {book.file_paths && book.file_paths.length > 1 && (
                      <details>
                        <summary>
                          {t('audiobooks.libraryModal.showAudioFiles', {
                            count: book.file_paths.length,
                            defaultValue: 'Show {{count}} audio files',
                          })}
                        </summary>
                        <ul className={styles.fileList}>
                          {book.file_paths.map((path) => (
                            <li key={path}>{path}</li>
                          ))}
                        </ul>
                      </details>
                    )}
                    {book.download && (
                      <div className={styles.downloadInfo}>
                        <strong>
                          {t('audiobooks.libraryModal.downloadedBySoulsync', {
                            defaultValue: 'Downloaded by SoulSync',
                          })}
                        </strong>
                        <p>{book.download.release_title}</p>
                        <p>
                          {book.download.indexer || book.download.source}
                          {book.download.completed_at
                            ? ` · ${new Date(book.download.completed_at * 1000).toLocaleDateString(dateLocale())}`
                            : ''}
                        </p>
                      </div>
                    )}
                    <button type="button" onClick={() => setReviewBook(book)}>
                      {t('audiobooks.libraryModal.changeMatch', {
                        defaultValue: 'Change catalogue match',
                      })}
                    </button>
                    {confirm === book.asin ? (
                      <div className={styles.confirm}>
                        <p>
                          {t('audiobooks.libraryModal.deleteConfirm', {
                            defaultValue:
                              'Delete this book from disk? Your recycle bin settings apply.',
                          })}
                        </p>
                        <button
                          type="button"
                          disabled={scanning || !!busy}
                          className={styles.danger}
                          onClick={() => void remove(book)}
                        >
                          {busy === book.asin
                            ? t('audiobooks.libraryModal.deleting', { defaultValue: 'Deleting…' })
                            : t('audiobooks.libraryModal.confirmDelete', {
                                defaultValue: 'Confirm delete',
                              })}
                        </button>
                        <button
                          type="button"
                          disabled={scanning || !!busy}
                          onClick={() => setConfirm('')}
                        >
                          {t('audiobooks.libraryModal.keepBook', { defaultValue: 'Keep book' })}
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        className={styles.danger}
                        disabled={scanning || !!busy}
                        onClick={() => setConfirm(book.asin)}
                      >
                        {t('audiobooks.libraryModal.deleteFromDisk', {
                          defaultValue: 'Delete from disk',
                        })}
                      </button>
                    )}
                  </details>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

export function AudiobookLibraryModal({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  return (
    <AudiobookOverlay
      onClose={onClose}
      label={t('audiobooks.libraryModal.modalLabel', { defaultValue: 'Your audiobook library' })}
    >
      <AudiobookLibraryPanel onClose={onClose} />
    </AudiobookOverlay>
  );
}

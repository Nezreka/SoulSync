import type { ReactNode } from 'react';

import { Link } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import type {
  AudiobookNarratorMode,
  AudiobookWishlistCounts,
  AudiobookWishlistEntry,
  AudiobookWishlistStatus,
  AudiobookWishlistSummary,
} from '@/routes/audiobooks/-audiobooks.types';

import { Skeleton, Spinner } from '@/components/primitives';
import { t as i18nT, useTranslation } from '@/i18n';
import { usePermMode } from '@/platform/shell/my-permissions';
import {
  fetchWishlist,
  removeFromWishlist,
  retryWishlistEntry,
  runWishlistPass,
  searchWishlistBook,
  setNarratorMode,
} from '@/routes/audiobooks/-audiobooks.api';
import { AudiobookReleasesModal } from '@/routes/audiobooks/-ui/audiobook-releases-modal';

import styles from './wishlist-audiobooks.module.css';

const FILTERS: { key: AudiobookWishlistStatus | 'all'; label: string; dotClass?: string }[] = [
  {
    key: 'all',
    get label() {
      return i18nT('wishlist.common.all', { defaultValue: 'All' });
    },
  },
  {
    key: 'wanted',
    get label() {
      return i18nT('wishlist.audiobooks.statusLooking', { defaultValue: 'Looking' });
    },
    dotClass: styles.dotLooking,
  },
  {
    key: 'grabbed',
    get label() {
      return i18nT('wishlist.audiobooks.filterInProgress', { defaultValue: 'In progress' });
    },
    dotClass: styles.dotActive,
  },
  {
    key: 'done',
    get label() {
      return i18nT('wishlist.common.inLibrary', { defaultValue: 'In library' });
    },
    dotClass: styles.dotDone,
  },
  {
    key: 'failed',
    get label() {
      return i18nT('wishlist.audiobooks.statusNotFoundYet', { defaultValue: 'Not found yet' });
    },
    dotClass: styles.dotFailed,
  },
  {
    key: 'cancelled',
    get label() {
      return i18nT('wishlist.audiobooks.statusCancelled', { defaultValue: 'Cancelled' });
    },
    dotClass: styles.dotCancelled,
  },
];

const STATUS_LABELS: Record<AudiobookWishlistStatus, string> = {
  get wanted() {
    return i18nT('wishlist.audiobooks.statusLooking', { defaultValue: 'Looking' });
  },
  get searching() {
    return i18nT('wishlist.audiobooks.statusSearchingNow', { defaultValue: 'Searching now' });
  },
  get grabbed() {
    return i18nT('wishlist.audiobooks.statusQueued', { defaultValue: 'Queued' });
  },
  get cancelled() {
    return i18nT('wishlist.audiobooks.statusCancelled', { defaultValue: 'Cancelled' });
  },
  get done() {
    return i18nT('wishlist.audiobooks.statusInYourLibrary', { defaultValue: 'In your library' });
  },
  get failed() {
    return i18nT('wishlist.audiobooks.statusNotFoundYet', { defaultValue: 'Not found yet' });
  },
};

function relativeTime(seconds: number): string {
  if (!seconds) return i18nT('wishlist.audiobooks.time.never', { defaultValue: 'never' });
  const delta = Date.now() / 1000 - seconds;
  if (delta < 90) return i18nT('wishlist.audiobooks.time.justNow', { defaultValue: 'just now' });
  const minutes = Math.round(delta / 60);
  if (minutes < 60)
    return i18nT('wishlist.audiobooks.time.minutesAgo', {
      count: minutes,
      defaultValue: '{{count}}m ago',
    });
  const hours = Math.round(minutes / 60);
  if (hours < 24)
    return i18nT('wishlist.audiobooks.time.hoursAgo', {
      count: hours,
      defaultValue: '{{count}}h ago',
    });
  return i18nT('wishlist.audiobooks.time.daysAgo', {
    count: Math.round(hours / 24),
    defaultValue: '{{count}}d ago',
  });
}

function downloadStatusLabel(status?: string): string {
  switch (status) {
    case 'downloading':
      return i18nT('wishlist.audiobooks.statusDownloading', { defaultValue: 'Downloading' });
    case 'queued':
      return i18nT('wishlist.audiobooks.statusQueued', { defaultValue: 'Queued' });
    case 'paused':
      return i18nT('wishlist.audiobooks.statusPaused', { defaultValue: 'Paused' });
    case 'unavailable':
      return i18nT('wishlist.audiobooks.statusWaitingForClient', {
        defaultValue: 'Waiting for client',
      });
    case 'staged':
      return i18nT('wishlist.audiobooks.statusCheckingFiles', { defaultValue: 'Checking files' });
    case 'importing':
      return i18nT('wishlist.audiobooks.statusImporting', { defaultValue: 'Importing' });
    case 'cancelled':
      return i18nT('wishlist.audiobooks.statusCancelled', { defaultValue: 'Cancelled' });
    default:
      return i18nT('wishlist.audiobooks.statusWaitingForClient', {
        defaultValue: 'Waiting for client',
      });
  }
}

function getStatusBadgeClass(status: AudiobookWishlistStatus): string {
  switch (status) {
    case 'done':
      return styles.badgeDone;
    case 'grabbed':
      return styles.badgeActive;
    case 'searching':
      return styles.badgeSearching;
    case 'wanted':
      return styles.badgeLooking;
    case 'failed':
      return styles.badgeFailed;
    default:
      return '';
  }
}

const RING_CIRCUMFERENCE = 2 * Math.PI * 26;

/**
 * The audiobooks half of the wishlist page.
 *
 * Shares the music tab's premier (wlp-*) design system:
 * - Same hero, stats, triage banner and command bar as music
 * - Interactive status chips with glowing indicator dots
 * - Dual view modes: Gallery Grid & Bookshelf List
 * - 3D book cover depth with spine sheen and hover elevation
 * - Narrator lock toggles and series badges
 */
export function WishlistAudiobooks({
  mediaTabs,
  onClearAll,
  onSearchAlso,
  onQueryChange,
}: {
  /** the Music | Audiobooks switch, drawn in this list's header */
  mediaTabs?: ReactNode;
  onClearAll?: () => void;
  /**
   * Reports the search box text, so the page can apply the same filter to the
   * audio plays it lists below (they are not part of this list).
   */
  onQueryChange?: (query: string) => void;
  /**
   * Also search whatever else is filed as an audiobook but wanted elsewhere (audio
   * plays from the music search). Resolves to a sentence for the notice, or ''.
   */
  onSearchAlso?: () => Promise<string>;
} = {}) {
  const { t } = useTranslation();
  const [items, setItems] = useState<AudiobookWishlistEntry[]>([]);
  const [counts, setCounts] = useState<AudiobookWishlistCounts | null>(null);
  const [worker, setWorker] = useState<AudiobookWishlistSummary | null>(null);
  const [loading, setLoading] = useState(true);
  // the last read failed (#2603): with nothing shown yet that's an error to
  // retry, never "No audiobooks wanted yet"; with a list shown it stays
  const [loadFailed, setLoadFailed] = useState(false);
  const loadingNow = useRef(false);
  const [filter, setFilter] = useState<AudiobookWishlistStatus | 'all'>('all');
  const [query, setQuery] = useState('');
  useEffect(() => {
    onQueryChange?.(query);
  }, [query, onQueryChange]);
  const [searching, setSearching] = useState(false);
  const [searchingAsin, setSearchingAsin] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const [releasesFor, setReleasesFor] = useState<AudiobookWishlistEntry | null>(null);
  // an admin's view of every profile's books (#2640), each row named
  const [everyone, setEveryone] = useState(false);
  const [canSeeEveryone, setCanSeeEveryone] = useState(false);
  /** whose wish an action is for: the row's owner in everyone's view, else your own */
  const owner = (item: AudiobookWishlistEntry) => (everyone ? item.profile_id : undefined);
  const sameRow = (item: AudiobookWishlistEntry, asin: string, profileId?: number) =>
    item.asin === asin && (profileId === undefined || item.profile_id === profileId);
  // searching indexers and picking a release is getting books right away
  // (#2198): a profile that asks first, or can't get books, keeps its list
  // and each book's status, and the server refuses the rest
  const canGet = usePermMode('books') === 'download';

  const [viewMode, setViewMode] = useState<'grid' | 'shelf'>(() => {
    try {
      const stored = window.localStorage.getItem('audiobookWishlistView');
      return stored === 'shelf' ? 'shelf' : 'grid';
    } catch {
      return 'grid';
    }
  });

  const handleSetViewMode = (mode: 'grid' | 'shelf') => {
    setViewMode(mode);
    try {
      window.localStorage.setItem('audiobookWishlistView', mode);
    } catch {
      // ignore local storage errors
    }
  };

  const load = useCallback(async () => {
    if (loadingNow.current) return; // one read at a time, however slow
    loadingNow.current = true;
    try {
      const view = await fetchWishlist(everyone);
      setLoadFailed(Boolean(view.failed));
      if (!view.failed) {
        setCanSeeEveryone(Boolean(view.canSeeEveryone));
        setItems(view.items);
        setCounts(view.counts);
        setWorker(view.worker);
      }
      setLoading(false);
    } finally {
      loadingNow.current = false;
    }
  }, [everyone]);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 20000);
    return () => window.clearInterval(timer);
  }, [load]);

  const shown = useMemo(() => {
    let list = items;
    if (filter !== 'all') {
      list = list.filter((item) => item.status === filter);
    }
    const q = query.trim().toLowerCase();
    if (q) {
      list = list.filter((item) => {
        const title = (item.title || '').toLowerCase();
        const authors = (item.authors || []).join(' ').toLowerCase();
        const narrators = (item.narrators || []).join(' ').toLowerCase();
        const series = (item.series_title || '').toLowerCase();
        return (
          title.includes(q) || authors.includes(q) || narrators.includes(q) || series.includes(q)
        );
      });
    }
    return list;
  }, [items, filter, query]);

  const searchNow = async () => {
    setSearching(true);
    setNotice('');
    const [summary, also] = await Promise.all([
      runWishlistPass(),
      onSearchAlso ? onSearchAlso() : Promise.resolve(''),
    ]);
    setSearching(false);
    let books: string;
    if (!summary) {
      books = t('wishlist.audiobooks.noticePassFailed', {
        defaultValue: 'Could not run a search pass.',
      });
    } else {
      const checked = summary.checked ?? 0;
      books =
        checked === 0
          ? t('wishlist.audiobooks.noticeNothingDue', {
              defaultValue: 'Nothing was due for another look yet.',
            })
          : t('wishlist.audiobooks.noticeCheckedSent', {
              defaultValue: 'Checked {{checked}}, sent {{sent}} to downloads.',
              checked,
              sent: summary.grabbed ?? 0,
            });
    }
    setNotice([books, also].filter(Boolean).join(' '));
    await load();
  };

  const searchBook = async (asin: string, profileId?: number) => {
    setSearchingAsin(asin);
    setNotice('');
    const res = await searchWishlistBook(asin, profileId);
    setSearchingAsin(null);
    if (!res.success) {
      setNotice(
        t('wishlist.audiobooks.noticeSearchFailed', {
          defaultValue: 'Search failed for {{asin}}: {{error}}',
          asin,
          error:
            res.error || t('wishlist.audiobooks.unknownError', { defaultValue: 'Unknown error' }),
        }),
      );
    } else if (res.outcome?.grabbed) {
      setNotice(
        t('wishlist.audiobooks.noticeFoundGrabbed', {
          defaultValue: 'Found and sent to downloads!',
        }),
      );
    } else if (res.outcome?.found && res.outcome.found > 0) {
      setNotice(
        t('wishlist.audiobooks.noticeFoundReleases', {
          count: res.outcome.found,
          defaultValue: 'Found {{count}} releases (not grabbed).',
        }),
      );
    } else {
      setNotice(
        t('wishlist.audiobooks.noticeNoReleases', {
          defaultValue: 'No releases found for this title yet.',
        }),
      );
    }
    await load();
  };

  const changeNarratorMode = async (
    asin: string,
    mode: AudiobookNarratorMode,
    profileId?: number,
  ) => {
    setItems((current) =>
      current.map((item) =>
        sameRow(item, asin, profileId) ? { ...item, narrator_mode: mode } : item,
      ),
    );
    const ok = await setNarratorMode(asin, mode, profileId);
    if (!ok) await load();
  };

  const remove = async (asin: string, profileId?: number) => {
    setItems((current) => current.filter((item) => !sameRow(item, asin, profileId)));
    await removeFromWishlist(asin, profileId);
    await load();
  };

  const lookAgain = async (asin: string, profileId?: number) => {
    setItems((current) =>
      current.map((item) =>
        sameRow(item, asin, profileId)
          ? { ...item, status: 'wanted', last_error: '', last_attempt_at: 0 }
          : item,
      ),
    );
    const ok = await retryWishlistEntry(asin, profileId);
    if (!ok) await load();
  };

  const backoffHours = Math.round((worker?.retry_after_seconds ?? 0) / 3600);
  const failedCount = counts?.failed ?? 0;

  return (
    <div className={styles.panel}>
      {/* ── Hero — same wlp markup as the music tab ─────────────────────── */}
      <header className="pgf-head wlp-hero">
        <div className="pgf-actions wlp-hero-side">
          {mediaTabs}
          <div
            className="wlp-nextrun"
            title={
              backoffHours > 0
                ? t('wishlist.audiobooks.scheduleTooltipBackoff', {
                    count: backoffHours,
                    defaultValue:
                      "The automation searches your indexers on a schedule. Each title waits {{count}} hours between attempts so indexers don't rate-limit you. Customise frequency anytime on the Automations page.",
                  })
                : t('wishlist.audiobooks.scheduleTooltip', {
                    defaultValue:
                      'The automation searches your indexers on a schedule, around the clock. Customise frequency anytime on the Automations page.',
                  })
            }
          >
            <div className="wlp-ring" aria-hidden="true">
              <svg viewBox="0 0 64 64">
                <circle className="wlp-ring-bg" cx="32" cy="32" r="26" />
                <circle
                  className={`wlp-ring-fg${searching ? ' is-live' : ''}`}
                  cx="32"
                  cy="32"
                  r="26"
                  strokeDasharray={`${RING_CIRCUMFERENCE * 0.22} ${RING_CIRCUMFERENCE}`}
                  strokeDashoffset={0}
                />
              </svg>
              <span className="wlp-ring-center">{searching ? '⟳' : '🎧'}</span>
            </div>
            <div className="wlp-nextrun-meta">
              <span className="wlp-nextrun-label">
                {worker?.automation_name ??
                  t('wishlist.audiobooks.defaultAutomationName', {
                    defaultValue: 'Auto-Process Audiobook Wishlist',
                  })}
              </span>
              <span className="wlp-nextrun-time">
                {searching
                  ? t('wishlist.audiobooks.searching', { defaultValue: 'Searching…' })
                  : t('wishlist.audiobooks.workerActive', { defaultValue: 'Active' })}
              </span>
              <span className="wlp-cycle-badge">
                {worker
                  ? t('wishlist.audiobooks.batchPerPass', {
                      count: worker.batch_size,
                      defaultValue: 'Batch of {{count}} per pass',
                    })
                  : t('wishlist.audiobooks.onSchedule', { defaultValue: 'On a schedule' })}
              </span>
            </div>
          </div>
        </div>
        <div className="pgf-head-main">
          <h1 className="pgf-title">
            {t('wishlist.common.wishlist', { defaultValue: 'Wishlist' })}
          </h1>
          {counts && counts.total > 0 ? (
            <div className="pgf-status wlp-stats">
              <div className="wlp-stat">
                <span className="wlp-stat-value">{counts.total}</span>
                <span className="wlp-stat-label">
                  {t('wishlist.common.wanted', { defaultValue: 'Wanted' })}
                </span>
              </div>
              <div className="wlp-stat">
                <span className="wlp-stat-value">{counts.wanted ?? 0}</span>
                <span className="wlp-stat-label">
                  {t('wishlist.audiobooks.statusLooking', { defaultValue: 'Looking' })}
                </span>
              </div>
              <div className="wlp-stat">
                <span className="wlp-stat-value">
                  {(counts.searching ?? 0) + (counts.grabbed ?? 0)}
                </span>
                <span className="wlp-stat-label">
                  {t('wishlist.audiobooks.statInFlight', { defaultValue: 'In Flight' })}
                </span>
              </div>
              <div className="wlp-stat">
                <span className="wlp-stat-value">{counts.done ?? 0}</span>
                <span className="wlp-stat-label">
                  {t('wishlist.audiobooks.statInLibrary', { defaultValue: 'In Library' })}
                </span>
              </div>
              {failedCount > 0 && (
                <div className="wlp-stat">
                  <span className="wlp-stat-value wlp-stat-value--warn">{failedCount}</span>
                  <span className="wlp-stat-label">
                    {t('wishlist.audiobooks.statNotFoundYet', { defaultValue: 'Not Found Yet' })}
                  </span>
                </div>
              )}
            </div>
          ) : (
            <p className="pgf-status">
              {t('wishlist.audiobooks.subtitleEmpty', {
                defaultValue: "Every book you're hunting down.",
              })}
            </p>
          )}
        </div>
      </header>

      {failedCount > 0 && (
        <div className="wlp-triage" role="alert">
          <span className="wlp-triage-icon" aria-hidden="true">
            ⚠
          </span>
          <span className="wlp-triage-text">
            <strong>
              {t('wishlist.audiobooks.triageNotFound', {
                count: failedCount,
                defaultValue_one: '{{count}} title not found yet.',
                defaultValue_other: '{{count}} titles not found yet.',
              })}
            </strong>{' '}
            {t('wishlist.audiobooks.triageKeepsLooking', {
              defaultValue: 'The automation keeps looking on its schedule',
            })}
            {canGet ? (
              <>
                {' '}
                {t('wishlist.audiobooks.triageRunPassHint', {
                  defaultValue: "— run a pass now, or review what's stuck.",
                })}
              </>
            ) : (
              '.'
            )}
          </span>
          <div className="wlp-triage-actions">
            {canGet && (
              <button
                type="button"
                className="wlp-btn wlp-btn--sm wlp-btn--primary"
                disabled={searching}
                onClick={() => void searchNow()}
              >
                {searching ? (
                  <>
                    <Spinner size={14} tone="light" />
                    {t('wishlist.audiobooks.searching', { defaultValue: 'Searching…' })}
                  </>
                ) : (
                  <>⚡ {t('wishlist.common.searchNow', { defaultValue: 'Search now' })}</>
                )}
              </button>
            )}
            <button
              type="button"
              className="wlp-btn wlp-btn--sm"
              onClick={() => setFilter('failed')}
            >
              {t('wishlist.audiobooks.review', { defaultValue: 'Review' })}
            </button>
          </div>
        </div>
      )}

      {notice && <p className={styles.notice}>{notice}</p>}

      {/* ── Command bar — same wlp markup as the music tab ──────────────── */}
      <div className="pgf-bar wlp-cmdbar">
        <div
          className="pgf-pills wlp-segmented"
          role="tablist"
          aria-label={t('wishlist.audiobooks.viewMode', { defaultValue: 'View mode' })}
        >
          <button
            type="button"
            className="pgf-pill"
            role="tab"
            aria-selected={viewMode === 'grid'}
            onClick={() => handleSetViewMode('grid')}
            title={t('wishlist.audiobooks.posterGalleryViewTitle', {
              defaultValue: 'Poster Gallery View',
            })}
          >
            ⊞ {t('wishlist.audiobooks.viewGrid', { defaultValue: 'Grid' })}
          </button>
          <button
            type="button"
            className="pgf-pill"
            role="tab"
            aria-selected={viewMode === 'shelf'}
            onClick={() => handleSetViewMode('shelf')}
            title={t('wishlist.audiobooks.detailedShelfViewTitle', {
              defaultValue: 'Detailed Shelf View',
            })}
          >
            ☰ {t('wishlist.audiobooks.viewShelf', { defaultValue: 'Shelf' })}
          </button>
        </div>

        {canSeeEveryone ? (
          <button
            type="button"
            className={`pgf-pill wlp-chip${everyone ? ' active' : ''}`}
            aria-pressed={everyone}
            title={t('wishlist.audiobooks.everyoneBooksTitle', {
              defaultValue: "Every profile's wanted audiobooks, with whose each one is",
            })}
            onClick={() => {
              setEveryone((v) => !v);
              setLoading(true);
            }}
          >
            {t('wishlist.audiobooks.everyoneBooks', { defaultValue: "Everyone's books" })}
          </button>
        ) : null}
        {counts && counts.total > 0 && (
          <nav
            aria-label={t('wishlist.audiobooks.filterByStatus', {
              defaultValue: 'Filter by status',
            })}
            className={styles.chipNav}
          >
            {FILTERS.map((entry) => {
              const total = entry.key === 'all' ? counts.total : (counts[entry.key] ?? 0);
              if (entry.key !== 'all' && total === 0) return null;
              const isSelected = filter === entry.key;
              return (
                <button
                  key={entry.key}
                  type="button"
                  className={`pgf-pill wlp-chip${isSelected ? ' active' : ''}`}
                  onClick={() => setFilter(entry.key)}
                >
                  <span className={`${styles.filterDot} ${entry.dotClass || ''}`} />
                  {entry.label}
                  <span className="wlp-count">{total}</span>
                </button>
              );
            })}
          </nav>
        )}

        <div className={`wlp-search ${styles.cmdSearch}`}>
          <input
            type="text"
            className={styles.cmdInput}
            placeholder={t('wishlist.audiobooks.filterPlaceholder', {
              defaultValue: 'Filter by title, author, narrator, or series…',
            })}
            aria-label={t('wishlist.audiobooks.filterAria', {
              defaultValue: 'Filter audiobook wishlist',
            })}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {query && (
            <button
              type="button"
              className={styles.searchClear}
              onClick={() => setQuery('')}
              title={t('wishlist.audiobooks.clearFilter', { defaultValue: 'Clear filter' })}
              aria-label={t('wishlist.audiobooks.clearFilter', { defaultValue: 'Clear filter' })}
            >
              ✕
            </button>
          )}
        </div>
        {onClearAll && (
          <button type="button" className="wlp-btn wlp-btn--danger" onClick={onClearAll}>
            {t('wishlist.common.clearAllButton', { defaultValue: 'Clear All' })}
          </button>
        )}

        {canGet && (
          <button
            type="button"
            className="wlp-btn wlp-btn--primary"
            aria-label={t('wishlist.common.searchNow', { defaultValue: 'Search now' })}
            disabled={searching}
            onClick={() => void searchNow()}
          >
            {searching ? (
              <>
                <Spinner size={14} tone="light" />
                {t('wishlist.audiobooks.searching', { defaultValue: 'Searching…' })}
              </>
            ) : (
              <>⚡ {t('wishlist.common.searchNow', { defaultValue: 'Search now' })}</>
            )}
          </button>
        )}
      </div>

      {/* ── Content Presentation ───────────────────────────────────────── */}
      {loading ? (
        <Skeleton className={styles.skeleton} />
      ) : loadFailed && items.length === 0 ? (
        <div className="wlp-empty" role="alert">
          <h3>
            {t('wishlist.audiobooks.loadFailedTitle', {
              defaultValue: "Couldn't load your audiobook wishlist",
            })}
          </h3>
          <p>
            {t('wishlist.audiobooks.loadFailedBody', {
              defaultValue: "The server didn't answer in time. Your books are still there.",
            })}
          </p>
          <button type="button" className="wlp-btn wlp-btn--primary" onClick={() => void load()}>
            {t('wishlist.common.tryAgain', { defaultValue: 'Try again' })}
          </button>
        </div>
      ) : shown.length === 0 ? (
        <div className="wlp-empty">
          <div className="wlp-empty-icon" aria-hidden="true">
            🎧
          </div>
          <h3>
            {items.length === 0
              ? t('wishlist.audiobooks.emptyTitle', { defaultValue: 'No audiobooks wanted yet' })
              : query
                ? t('wishlist.audiobooks.emptySearchTitle', {
                    defaultValue: 'No audiobooks matching "{{query}}"',
                    query,
                  })
                : t('wishlist.audiobooks.emptyFilterTitle', {
                    defaultValue: 'Nothing in this state',
                  })}
          </h3>
          <p>
            {items.length === 0
              ? t('wishlist.audiobooks.emptyBody', {
                  defaultValue:
                    'Add an audiobook from the catalogue and SoulSync will continually look across your indexers.',
                })
              : query
                ? t('wishlist.audiobooks.emptySearchBody', {
                    defaultValue: 'Try adjusting your search query or clear the filter.',
                  })
                : t('wishlist.audiobooks.emptyFilterBody', {
                    defaultValue: 'Try selecting a different status filter above.',
                  })}
          </p>
          {items.length === 0 ? (
            <Link to="/audiobooks" className="wlp-btn wlp-btn--primary">
              {t('wishlist.audiobooks.browseAudiobooks', { defaultValue: 'Browse audiobooks' })}
            </Link>
          ) : query ? (
            <button type="button" className="wlp-btn wlp-btn--primary" onClick={() => setQuery('')}>
              {t('wishlist.audiobooks.clearFilter', { defaultValue: 'Clear filter' })}
            </button>
          ) : null}
        </div>
      ) : viewMode === 'shelf' ? (
        /* ── Bookshelf Detailed List View ─────────────────────────────── */
        <ul className={styles.shelfList}>
          {shown.map((item) => (
            <li className={styles.shelfRow} key={`${item.profile_id ?? 0}:${item.asin}`}>
              <div className={styles.shelfThumb}>
                <Link to="/audiobooks/$asin" params={{ asin: item.asin }}>
                  {item.cover_url ? (
                    <img className={styles.shelfCover} src={item.cover_url} alt="" loading="lazy" />
                  ) : (
                    <span className={styles.coverBlank} aria-hidden="true">
                      &#9835;
                    </span>
                  )}
                </Link>
              </div>

              <div className={styles.shelfInfo}>
                <Link
                  to="/audiobooks/$asin"
                  params={{ asin: item.asin }}
                  className={styles.shelfTitle}
                >
                  {item.title}
                </Link>
                <div className={styles.shelfMeta}>
                  <span>{item.authors.join(', ')}</span>
                  {everyone && item.profile_name ? (
                    <span>
                      {t('wishlist.audiobooks.forProfile', {
                        defaultValue: 'For {{profile}}',
                        profile: item.profile_name,
                      })}
                    </span>
                  ) : null}
                  {item.narrators.length > 0 && (
                    <button
                      type="button"
                      className={`${styles.narratorPill} ${
                        item.narrator_mode === 'exact' ? styles.narratorLocked : styles.narratorAny
                      }`}
                      onClick={() =>
                        void changeNarratorMode(
                          item.asin,
                          item.narrator_mode === 'exact' ? 'any' : 'exact',
                          owner(item),
                        )
                      }
                      title={
                        item.narrator_mode === 'exact'
                          ? t('wishlist.audiobooks.narratorLockedTitleShelf', {
                              defaultValue: 'Narrator locked to {{narrator}} — click to accept any',
                              narrator: item.narrators[0],
                            })
                          : t('wishlist.audiobooks.anyNarratorAcceptedTitle', {
                              defaultValue: 'Any narrator accepted — click to lock',
                            })
                      }
                    >
                      🎙️ {item.narrators[0]} {item.narrator_mode === 'exact' ? '🔒' : ''}
                    </button>
                  )}
                  {item.series_title && (
                    <span className={styles.series}>
                      <span className={styles.seriesBadge}>
                        {item.series_sequence
                          ? t('wishlist.audiobooks.bookOfSeries', {
                              sequence: item.series_sequence,
                              defaultValue: 'Book {{sequence}} of ',
                            })
                          : ''}
                      </span>
                      {item.series_title}
                    </span>
                  )}
                  <span className={styles.trail} title={item.last_error || undefined}>
                    {item.attempt_count === 0
                      ? t('wishlist.audiobooks.notLookedYet', {
                          defaultValue: 'Not looked for yet',
                        })
                      : t('wishlist.audiobooks.lookedTrail', {
                          defaultValue: 'Looked {{attempts}}× · last {{when}}',
                          attempts: item.attempt_count,
                          when: relativeTime(item.last_attempt_at),
                        })}
                    {item.last_error && (
                      <span className={styles.trailError}> · {item.last_error}</span>
                    )}
                  </span>
                </div>
              </div>

              <div className={styles.shelfDetails}>
                <div className={styles.shelfBadgeCol}>
                  <span className={`${styles.badge} ${getStatusBadgeClass(item.status)}`}>
                    <span className={styles.badgePulse} />
                    {item.status === 'grabbed'
                      ? downloadStatusLabel(item.download_status)
                      : (STATUS_LABELS[item.status] ?? item.status)}
                  </span>
                </div>

                <div className={styles.shelfActions}>
                  {canGet && (
                    <button
                      type="button"
                      className={`${styles.action} ${styles.actionPrimary}`}
                      title={t('wishlist.audiobooks.searchIndexersGrabNow', {
                        defaultValue: 'Search indexers and grab now',
                      })}
                      aria-label={t('wishlist.audiobooks.searchForTitleNow', {
                        defaultValue: 'Search for {{title}} now',
                        title: item.title,
                      })}
                      disabled={searchingAsin === item.asin}
                      onClick={() => void searchBook(item.asin, owner(item))}
                    >
                      {searchingAsin === item.asin
                        ? t('wishlist.audiobooks.searching', { defaultValue: 'Searching…' })
                        : t('common.action.search', { defaultValue: 'Search' })}
                    </button>
                  )}
                  {(item.status === 'failed' || item.status === 'cancelled') && (
                    <button
                      type="button"
                      className={styles.action}
                      title={t('wishlist.audiobooks.lookAgainNextPassTitle', {
                        defaultValue: 'Look again on next pass',
                      })}
                      onClick={() => void lookAgain(item.asin, owner(item))}
                    >
                      {t('wishlist.audiobooks.lookAgain', { defaultValue: 'Look again' })}
                    </button>
                  )}
                  {canGet && (
                    <button
                      type="button"
                      className={styles.action}
                      onClick={() => setReleasesFor(item)}
                    >
                      {t('wishlist.audiobooks.findReleases', { defaultValue: 'Find releases' })}
                    </button>
                  )}
                  <button
                    type="button"
                    className={`${styles.action} ${styles.actionDanger}`}
                    onClick={() => void remove(item.asin, owner(item))}
                  >
                    {t('wishlist.common.remove', { defaultValue: 'Remove' })}
                  </button>
                </div>
              </div>
            </li>
          ))}
        </ul>
      ) : (
        /* ── Gallery Poster Grid View ─────────────────────────────────── */
        <ul className={styles.grid}>
          {shown.map((item) => (
            <li className={styles.card} key={`${item.profile_id ?? 0}:${item.asin}`}>
              <div className={styles.coverContainer}>
                <Link
                  to="/audiobooks/$asin"
                  params={{ asin: item.asin }}
                  className={styles.coverLink}
                  aria-label={item.title}
                >
                  <div className={styles.art}>
                    {item.cover_url ? (
                      <img className={styles.cover} src={item.cover_url} alt="" loading="lazy" />
                    ) : (
                      <span className={styles.coverBlank} aria-hidden="true">
                        &#9835;
                      </span>
                    )}
                    {/* 3D book spine gradient sheen */}
                    <span className={styles.spineSheen} aria-hidden="true" />
                    <span className={styles.scrim} aria-hidden="true" />
                    <span className={`${styles.badge} ${getStatusBadgeClass(item.status)}`}>
                      <span className={styles.badgePulse} />
                      {item.status === 'grabbed'
                        ? downloadStatusLabel(item.download_status)
                        : (STATUS_LABELS[item.status] ?? item.status)}
                    </span>
                  </div>
                </Link>
                <button
                  type="button"
                  className={styles.quickRemove}
                  title={t('wishlist.common.removeFromWishlist', {
                    defaultValue: 'Remove from wishlist',
                  })}
                  aria-label={t('wishlist.audiobooks.removeTitleAria', {
                    defaultValue: 'Remove {{title}} from wishlist',
                    title: item.title,
                  })}
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    void remove(item.asin, owner(item));
                  }}
                >
                  ✕
                </button>
              </div>

              <div className={styles.info}>
                <Link to="/audiobooks/$asin" params={{ asin: item.asin }} className={styles.title}>
                  {item.title}
                </Link>
                <span className={styles.byline}>{item.authors.join(', ')}</span>
                {everyone && item.profile_name ? (
                  <span className={styles.byline}>
                    {t('wishlist.audiobooks.forProfile', {
                      defaultValue: 'For {{profile}}',
                      profile: item.profile_name,
                    })}
                  </span>
                ) : null}

                {item.narrators.length > 0 && (
                  <button
                    type="button"
                    className={`${styles.narratorPill} ${
                      item.narrator_mode === 'exact' ? styles.narratorLocked : styles.narratorAny
                    }`}
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      void changeNarratorMode(
                        item.asin,
                        item.narrator_mode === 'exact' ? 'any' : 'exact',
                        owner(item),
                      );
                    }}
                    title={
                      item.narrator_mode === 'exact'
                        ? t('wishlist.audiobooks.narratorLockedTitle', {
                            defaultValue:
                              'Narrator locked to {{narrator}} — click to accept any narrator',
                            narrator: item.narrators[0],
                          })
                        : t('wishlist.audiobooks.anyNarratorAcceptedTitle', {
                            defaultValue: 'Any narrator accepted — click to lock',
                          })
                    }
                  >
                    🎙️ {item.narrators[0]} {item.narrator_mode === 'exact' ? '🔒' : ''}
                  </button>
                )}

                {item.series_title && (
                  <span className={styles.series}>
                    <span className={styles.seriesBadge}>
                      {item.series_sequence
                        ? t('wishlist.audiobooks.bookOfSeries', {
                            sequence: item.series_sequence,
                            defaultValue: 'Book {{sequence}} of ',
                          })
                        : ''}
                    </span>
                    {item.series_title}
                  </span>
                )}

                <span className={styles.trail} title={item.last_error || undefined}>
                  {item.attempt_count === 0
                    ? t('wishlist.audiobooks.notLookedYet', {
                        defaultValue: 'Not looked for yet',
                      })
                    : t('wishlist.audiobooks.lookedTrail', {
                        defaultValue: 'Looked {{attempts}}× · last {{when}}',
                        attempts: item.attempt_count,
                        when: relativeTime(item.last_attempt_at),
                      })}
                  {item.last_error && (
                    <span className={styles.trailError}> · {item.last_error}</span>
                  )}
                </span>
              </div>

              <div className={styles.actions} onClick={(e) => e.stopPropagation()}>
                {canGet && (
                  <button
                    type="button"
                    className={`${styles.action} ${styles.actionPrimary}`}
                    title={t('wishlist.audiobooks.searchIndexersGrabNow', {
                      defaultValue: 'Search indexers and grab now',
                    })}
                    aria-label={t('wishlist.audiobooks.searchForTitleNow', {
                      defaultValue: 'Search for {{title}} now',
                      title: item.title,
                    })}
                    disabled={searchingAsin === item.asin}
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      void searchBook(item.asin, owner(item));
                    }}
                  >
                    {searchingAsin === item.asin
                      ? t('wishlist.audiobooks.searching', { defaultValue: 'Searching…' })
                      : t('common.action.search', { defaultValue: 'Search' })}
                  </button>
                )}
                {item.narrators.length > 0 && (
                  <button
                    type="button"
                    className={styles.action}
                    title={
                      item.narrator_mode === 'exact'
                        ? t('wishlist.audiobooks.onlyNarratorTitle', {
                            defaultValue:
                              "Only {{narrator}}'s reading will do — click to accept any narrator",
                            narrator: item.narrators[0],
                          })
                        : t('wishlist.audiobooks.anyNarratorTitle', {
                            defaultValue:
                              'Any narrator will do — click to hold out for the one you picked',
                          })
                    }
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      void changeNarratorMode(
                        item.asin,
                        item.narrator_mode === 'exact' ? 'any' : 'exact',
                        owner(item),
                      );
                    }}
                  >
                    {item.narrator_mode === 'exact'
                      ? t('wishlist.audiobooks.narratorLocked', { defaultValue: 'Narrator locked' })
                      : t('wishlist.audiobooks.anyNarrator', { defaultValue: 'Any narrator' })}
                  </button>
                )}
                {(item.status === 'failed' || item.status === 'cancelled') && (
                  <button
                    type="button"
                    className={styles.action}
                    title={
                      item.status === 'cancelled'
                        ? t('wishlist.audiobooks.cancelledRetryTitle', {
                            defaultValue:
                              'Cancelled downloads are never retried on their own — want it again',
                          })
                        : t('wishlist.audiobooks.skipWaitTitle', {
                            defaultValue: 'Skip the wait and look on the next pass',
                          })
                    }
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      void lookAgain(item.asin, owner(item));
                    }}
                  >
                    {t('wishlist.audiobooks.lookAgain', { defaultValue: 'Look again' })}
                  </button>
                )}
                {canGet && (
                  <button
                    type="button"
                    className={styles.action}
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      setReleasesFor(item);
                    }}
                  >
                    {t('wishlist.audiobooks.findReleases', { defaultValue: 'Find releases' })}
                  </button>
                )}
                <button
                  type="button"
                  className={`${styles.action} ${styles.actionDanger}`}
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    void remove(item.asin, owner(item));
                  }}
                >
                  {t('wishlist.common.remove', { defaultValue: 'Remove' })}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      {canGet && releasesFor && (
        <AudiobookReleasesModal
          asin={releasesFor.asin}
          title={releasesFor.title}
          onClose={() => setReleasesFor(null)}
        />
      )}
    </div>
  );
}

import { Link } from '@tanstack/react-router';
import { useCallback, useEffect, useRef, useState } from 'react';

import type { AudiobookFollowedAuthor } from '@/routes/audiobooks/-audiobooks.types';

import { t as i18nT, useTranslation } from '@/i18n';
import { usePermMode } from '@/platform/shell/my-permissions';
import { removeWithUndo, useRemoved } from '@/platform/undo';
import {
  fetchFollowedAuthors,
  followRole,
  runAuthorScan,
  unfollowAuthor,
} from '@/routes/audiobooks/-audiobooks.api';

import { AudiobookAuthorSettingsModal } from './audiobook-author-settings-modal';
// Deliberately the podcast tab's stylesheet, not a private one. A followed
// author and a followed show are the same idea and were drawn two different
// ways; reusing the classes means one card design to maintain and any future
// change to it lands on both.
import styles from './watchlist-page.module.css';

/**
 * Where a card goes. Authors and narrators have a page of their own; a series
 * does not, so it opens the catalogue search for its name.
 */
function cardLink(role: 'author' | 'narrator' | 'series', name: string) {
  if (role === 'series') {
    return { to: '/audiobooks' as const, search: { q: name, type: 'title' as const } };
  }
  if (role === 'narrator') {
    return { to: '/audiobooks/narrator/$name' as const, params: { name } };
  }
  return { to: '/audiobooks/author/$name' as const, params: { name } };
}

function roleLabel(role: 'author' | 'narrator' | 'series') {
  if (role === 'narrator') {
    return i18nT('watchlist.audiobooksTab.roleNarrator', { defaultValue: 'Narrator' });
  }
  if (role === 'series') {
    return i18nT('watchlist.audiobooksTab.roleSeries', { defaultValue: 'Series' });
  }
  return i18nT('watchlist.audiobooksTab.roleAuthor', { defaultValue: 'Author' });
}

/** A backfill follow carries a sentinel date from before audiobooks existed; say what it means. */
function watchingLine(since: string | undefined, role: 'author' | 'narrator' | 'series') {
  if (!since) return roleLabel(role);
  if (since < '1970-01-01') {
    return i18nT('watchlist.audiobooksTab.everyVolume', {
      defaultValue: '{{role}} · every volume',
      role: roleLabel(role),
    });
  }
  return i18nT('watchlist.audiobooksTab.watchingSince', {
    defaultValue: 'Watching since {{date}}',
    date: since,
  });
}

function relativeTime(seconds: number): string {
  if (!seconds) return i18nT('watchlist.audiobooksTab.time.never', { defaultValue: 'never' });
  const delta = Date.now() / 1000 - seconds;
  if (delta < 90)
    return i18nT('watchlist.audiobooksTab.time.justNow', { defaultValue: 'just now' });
  const minutes = Math.round(delta / 60);
  if (minutes < 60) {
    return i18nT('watchlist.audiobooksTab.time.minutesAgo', {
      count: minutes,
      defaultValue: '{{count}}m ago',
    });
  }
  const hours = Math.round(minutes / 60);
  if (hours < 24) {
    return i18nT('watchlist.audiobooksTab.time.hoursAgo', {
      count: hours,
      defaultValue: '{{count}}h ago',
    });
  }
  return i18nT('watchlist.audiobooksTab.time.daysAgo', {
    count: Math.round(hours / 24),
    defaultValue: '{{count}}d ago',
  });
}

const WATCHED_AUTHORS = 'watchlist-authors';

/** one name can be followed as an author, a narrator and a series */
const authorKey = (author: AudiobookFollowedAuthor) => `${followRole(author)}:${author.name}`;

interface WatchlistAudiobooksTabProps {
  searchFilter?: string;
}

/**
 * Authors you follow, and what following them has turned up.
 *
 * Following an author does not queue their back catalogue — it records the day
 * you followed and picks up only what they publish after it. That is why each
 * card shows the watching-since date: without it "0 releases" reads as a
 * broken scan rather than an author who has not published since Tuesday.
 */
export function WatchlistAudiobooksTab({ searchFilter = '' }: WatchlistAudiobooksTabProps) {
  const { t } = useTranslation();
  const [allAuthors, setAuthors] = useState<AudiobookFollowedAuthor[]>([]);
  const removed = useRemoved(WATCHED_AUTHORS);
  const authors = allAuthors.filter((a) => !removed.has(authorKey(a)));
  const [loading, setLoading] = useState(true);
  const [scanning, setScanning] = useState(false);
  // checking now wishlists what it finds for every follower, which the pass
  // grabs: getting books right away (#2198), the server refuses the rest
  const canGet = usePermMode('books') === 'download';
  const [notice, setNotice] = useState('');
  const [openMenu, setOpenMenu] = useState<string | null>(null);
  const [settingsFor, setSettingsFor] = useState<AudiobookFollowedAuthor | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(async () => {
    const rows = await fetchFollowedAuthors();
    setAuthors(rows);
    setLoading(false);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // Close the dropdown on an outside click, the same way the podcast cards do.
  useEffect(() => {
    if (!openMenu) return;
    const onDocClick = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setOpenMenu(null);
      }
    };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [openMenu]);

  const remove = (author: AudiobookFollowedAuthor) => {
    setOpenMenu(null);
    setSettingsFor(null);
    removeWithUndo({
      scope: WATCHED_AUTHORS,
      ids: [authorKey(author)],
      message: t('watchlist.audiobooksTab.toast.unwatched', {
        defaultValue: 'Stopped watching {{name}}',
        name: author.name,
      }),
      commit: async () => {
        const gone = await unfollowAuthor(author.name, followRole(author));
        if (!gone) {
          throw new Error(
            t('watchlist.audiobooksTab.error.stillOnWatchlist', {
              defaultValue: '{{name}} is still on your watchlist',
              name: author.name,
            }),
          );
        }
        await load();
      },
    });
  };

  const scanNow = async () => {
    setScanning(true);
    setNotice('');
    const summary = await runAuthorScan();
    setScanning(false);
    if (summary) {
      const found = summary.wishlisted ?? 0;
      setNotice(
        found > 0
          ? t('watchlist.audiobooksTab.notice.wishlisted', {
              count: found,
              defaultValue_one: 'Wishlisted {{count}} new release.',
              defaultValue_other: 'Wishlisted {{count}} new releases.',
            })
          : t('watchlist.audiobooksTab.notice.noNewReleases', {
              defaultValue: 'No new releases since the last look.',
            }),
      );
    }
    void load();
  };

  const filtered = searchFilter
    ? authors.filter((a) => a.name.toLowerCase().includes(searchFilter.toLowerCase()))
    : authors;

  if (loading) {
    return (
      <div className={styles.podcastsTabContainer}>
        <p style={{ color: 'var(--text-secondary)' }}>
          {t('watchlist.audiobooksTab.loading', { defaultValue: 'Loading followed authors…' })}
        </p>
      </div>
    );
  }

  if (authors.length === 0) {
    return (
      <div className="watchlist-page-empty" style={{ padding: '40px 0', textAlign: 'center' }}>
        <p style={{ color: 'var(--text-secondary)' }}>
          {t('watchlist.audiobooksTab.emptyHint', {
            defaultValue:
              'You are not following any authors yet. Open an author from the audiobooks page and use the watchlist button to have their next release picked up automatically.',
          })}
        </p>
        <Link to="/audiobooks" className="btn btn--primary">
          {t('watchlist.audiobooksTab.browseAudiobooks', { defaultValue: 'Browse Audiobooks' })}
        </Link>
      </div>
    );
  }

  return (
    <div className={styles.podcastsTabContainer}>
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          gap: 16,
          marginBottom: 14,
          flexWrap: 'wrap',
        }}
      >
        <p style={{ margin: 0, fontSize: 13, color: 'var(--text-secondary)' }}>
          {t('watchlist.audiobooksTab.scheduleHint', {
            defaultValue:
              'Checked once a day. Authors and narrators: only books published after you followed. Series: every missing volume, or new books only if you chose that.',
          })}
        </p>
        {canGet && (
          <button
            type="button"
            className="btn btn--primary"
            onClick={() => void scanNow()}
            disabled={scanning}
          >
            {scanning
              ? t('watchlist.audiobooksTab.checking', { defaultValue: 'Checking…' })
              : t('watchlist.audiobooksTab.checkNow', { defaultValue: 'Check now' })}
          </button>
        )}
      </div>

      {notice && (
        <p style={{ margin: '0 0 12px', fontSize: 12.5, color: 'var(--text-secondary)' }}>
          {notice}
        </p>
      )}

      {filtered.length === 0 ? (
        <div className="watchlist-page-empty" style={{ padding: '40px 0' }}>
          <p style={{ color: 'var(--text-secondary)' }}>
            {t('watchlist.audiobooksTab.noMatch', {
              defaultValue: 'No authors match "{{query}}"',
              query: searchFilter,
            })}
          </p>
        </div>
      ) : (
        <div className={styles.podcastsGrid}>
          {filtered.map((author) => {
            const role = followRole(author);
            const rowKey = `${role}:${author.name}`;
            const isMenuOpen = openMenu === rowKey;
            const autoOn = author.auto_wishlist !== 0;

            return (
              <Link
                key={rowKey}
                {...cardLink(role, author.name)}
                className={styles.podcastCard}
                aria-label={author.name}
              >
                <div className={styles.podcastArtWrapper}>
                  {/* Their own cover art, the same source the author pages use. */}
                  {author.cover_url ? (
                    <img
                      src={author.cover_url}
                      alt={author.name}
                      className={styles.podcastArt}
                      loading="lazy"
                    />
                  ) : (
                    <div className={styles.podcastArtPlaceholder}>📚</div>
                  )}

                  <div
                    className={styles.podcastActions}
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                    }}
                    ref={isMenuOpen ? menuRef : undefined}
                  >
                    <button
                      type="button"
                      className={styles.podcastMenuBtn}
                      title={t('watchlist.audiobooksTab.authorOptions', {
                        defaultValue: 'Author options',
                      })}
                      aria-label={t('watchlist.audiobooksTab.authorOptions', {
                        defaultValue: 'Author options',
                      })}
                      onClick={() => setOpenMenu(isMenuOpen ? null : rowKey)}
                    >
                      •••
                    </button>

                    {isMenuOpen && (
                      <div className={styles.podcastDropdownMenu}>
                        <button
                          type="button"
                          className={styles.podcastDropdownItem}
                          onClick={() => {
                            setOpenMenu(null);
                            setSettingsFor(author);
                          }}
                        >
                          <span>⚙️</span>
                          <span>
                            {t('watchlist.audiobooksTab.watchlistSettings', {
                              defaultValue: 'Watchlist Settings',
                            })}
                          </span>
                        </button>
                        <button
                          type="button"
                          className={`${styles.podcastDropdownItem} ${styles.podcastDropdownItemDanger}`}
                          onClick={() => remove(author)}
                        >
                          <span>🗑️</span>
                          <span>
                            {t('watchlist.common.removeFromWatchlist', {
                              defaultValue: 'Remove from Watchlist',
                            })}
                          </span>
                        </button>
                      </div>
                    )}
                  </div>
                </div>

                <div className={styles.podcastContent}>
                  <div className={styles.podcastTitle} title={author.name}>
                    {author.name}
                  </div>
                  <div className={styles.podcastAuthor}>
                    {watchingLine(author.since_date, role)}
                  </div>

                  <div className={styles.podcastBadgesRow}>
                    {autoOn ? (
                      <span
                        className={styles.podcastBadgeSuccess}
                        title={t('watchlist.audiobooksTab.autoWishlistHint', {
                          defaultValue: 'New releases are added to your wishlist automatically',
                        })}
                      >
                        {t('watchlist.audiobooksTab.autoWishlistBadge', {
                          defaultValue: '⚡ Auto-wishlist',
                        })}
                      </span>
                    ) : (
                      <span
                        className={styles.podcastBadgeMuted}
                        title={t('watchlist.audiobooksTab.monitoredHint', {
                          defaultValue: 'New releases are recorded but not downloaded',
                        })}
                      >
                        {t('watchlist.audiobooksTab.monitoredBadge', {
                          defaultValue: '👁️ Monitored',
                        })}
                      </span>
                    )}

                    <span
                      className={styles.podcastBadgeRetention}
                      title={
                        author.narrator_mode === 'any'
                          ? t('watchlist.audiobooksTab.anyNarratorHint', {
                              defaultValue: 'Any narrator is accepted for their new releases',
                            })
                          : t('watchlist.audiobooksTab.exactNarratorHint', {
                              defaultValue: 'Only the narrator credited on the book itself',
                            })
                      }
                    >
                      {author.narrator_mode === 'any'
                        ? t('watchlist.audiobooksTab.anyNarratorBadge', {
                            defaultValue: '🎙️ Any narrator',
                          })
                        : t('watchlist.audiobooksTab.exactNarratorBadge', {
                            defaultValue: '🎙️ Exact narrator',
                          })}
                    </span>

                    {author.found_total > 0 && (
                      <span className={styles.podcastBadgeCount}>
                        {t('watchlist.audiobooksTab.foundCount', {
                          defaultValue: '{{total}} found',
                          total: author.found_total,
                        })}
                      </span>
                    )}
                  </div>

                  <div className={styles.podcastFooter}>
                    <span className={styles.podcastScanText}>
                      {author.last_error
                        ? t('watchlist.audiobooksTab.lastCheckFailed', {
                            defaultValue: 'Last check failed: {{error}}',
                            error: author.last_error,
                          })
                        : t('watchlist.audiobooksTab.lastChecked', {
                            defaultValue: 'Checked {{when}}',
                            when: relativeTime(author.last_scanned_at),
                          })}
                    </span>
                  </div>
                </div>
              </Link>
            );
          })}
        </div>
      )}

      {settingsFor && (
        <AudiobookAuthorSettingsModal
          author={settingsFor}
          isOpen={Boolean(settingsFor)}
          onClose={() => setSettingsFor(null)}
          onSaved={() => void load()}
          onRemove={() => remove(settingsFor)}
        />
      )}
    </div>
  );
}

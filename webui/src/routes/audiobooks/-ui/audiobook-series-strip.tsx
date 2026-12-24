import { Link } from '@tanstack/react-router';
import { useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { AudiobookItem } from '../-audiobooks.types';

import { fetchFollowedAuthors, followWatchlist, unfollowAuthor } from '../-audiobooks.api';
import styles from './audiobooks-page.module.css';

interface AudiobookSeriesStripProps {
  seriesTitle: string;
  books: AudiobookItem[];
  currentAsin: string;
}

export type SeriesOwnership = 'owned' | 'edition' | null;

/**
 * what the strip says about each book: 'owned' when this asin is in the
 * library, 'edition' when it isn't but another book at the same number is.
 * a series lists the novel, its dramatized version and the part 1 / part 2
 * splits as separate books at one number, and owning any of them means you
 * have that story.
 */
export function seriesOwnership(books: readonly AudiobookItem[]): Map<string, SeriesOwnership> {
  const ownedAt = new Set<string>();
  for (const book of books) {
    const seq = book.series[0]?.sequence;
    if (book.owned && seq) ownedAt.add(seq);
  }
  const out = new Map<string, SeriesOwnership>();
  for (const book of books) {
    const seq = book.series[0]?.sequence;
    out.set(book.asin, book.owned ? 'owned' : seq && ownedAt.has(seq) ? 'edition' : null);
  }
  return out;
}

/**
 * The Audible ASIN of the series this strip is about.
 *
 * Not `books[0].series[0]`: a book can sit in several series (a saga and the
 * sub-series inside it), and the first entry may be the parent. The entry whose
 * title is the strip's own is the one that identifies it. Empty when no book
 * carries an ASIN for it, and the scan then matches by name.
 */
export function seriesAsinFor(books: readonly AudiobookItem[], seriesTitle: string): string {
  for (const book of books) {
    const entry = book.series.find((s) => s.title === seriesTitle && s.asin);
    if (entry?.asin) return entry.asin;
  }
  return '';
}

/**
 * The series in reading order, with the book you are looking at marked.
 *
 * Order comes from the sequence Audible prints, so half-numbered novellas land
 * between the novels they sit between (Edgedancer at 2.5) and companions with
 * no number sit at the end. This is the view that answers "what do I listen to
 * next", which is the question a series page exists for.
 */
export function AudiobookSeriesStrip({
  seriesTitle,
  books,
  currentAsin,
}: AudiobookSeriesStripProps) {
  const { t } = useTranslation();
  const seriesAsin = seriesAsinFor(books, seriesTitle);
  const [watching, setWatching] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  useEffect(() => {
    let cancelled = false;
    void fetchFollowedAuthors().then((rows) => {
      if (!cancelled) {
        setWatching(rows.some((r) => r.role === 'series' && r.name === seriesTitle));
      }
    });
    return () => {
      cancelled = true;
    };
  }, [seriesTitle]);

  /**
   * Following a series asks for the volumes that already exist as well as the
   * next one: nobody follows a twenty-three book series to hear only about
   * number twenty-four. Anything owned or already wanted is skipped by the scan.
   */
  const follow = async (backfill: boolean) => {
    setBusy(true);
    setNote('');
    const result = await followWatchlist(seriesTitle, books[0]?.cover_url ?? '', {
      role: 'series',
      seriesAsin,
      backfill,
    });
    setBusy(false);
    if (!result.ok) {
      setNote(
        i18nT('audiobooks.series.couldNotFollow', {
          defaultValue: 'Could not follow this series.',
        }),
      );
      return;
    }
    setWatching(true);
    if (backfill) {
      const n = result.wishlisted ?? 0;
      setNote(
        n > 0
          ? i18nT('audiobooks.series.addedToWishlist', {
              count: n,
              defaultValue_one: '{{count}} book added to the wishlist.',
              defaultValue_other: '{{count}} books added to the wishlist.',
            })
          : i18nT('audiobooks.series.nothingMissing', { defaultValue: 'Nothing missing.' }),
      );
    }
  };

  const unfollow = async () => {
    setBusy(true);
    const ok = await unfollowAuthor(seriesTitle, 'series');
    setBusy(false);
    if (ok) {
      setWatching(false);
      setNote('');
    }
  };

  if (books.length <= 1) return null;
  const ownership = seriesOwnership(books);
  const ownedCount = books.filter((b) => b.owned).length;

  return (
    <section className={styles.seriesStrip}>
      <header className={styles.railHeader}>
        <div>
          <h2 className={styles.railTitle}>{seriesTitle}</h2>
          <p className={styles.railSubtitle}>
            {t('audiobooks.series.booksInReadingOrder', {
              count: books.length,
              defaultValue_one: '{{count}} book in reading order',
              defaultValue_other: '{{count}} books in reading order',
            })}
            {ownedCount > 0
              ? ` · ${t('audiobooks.series.ownedInLibrary', {
                  count: ownedCount,
                  defaultValue: '{{count}} in your library',
                })}`
              : ''}
          </p>
        </div>
        <div>
          {watching ? (
            <button
              type="button"
              className={`library-artist-watchlist-btn watching`}
              disabled={busy}
              onClick={() => void unfollow()}
              title={t('audiobooks.series.stopFollowing', {
                defaultValue: 'Stop following this series',
              })}
            >
              <span className="watchlist-icon">👁️</span>
              <span className="watchlist-text">
                {busy
                  ? t('audiobooks.series.updating', { defaultValue: 'Updating…' })
                  : t('audiobooks.series.followingSeries', { defaultValue: 'Following series' })}
              </span>
            </button>
          ) : (
            <>
              <button
                type="button"
                className="library-artist-watchlist-btn"
                // following wishlists books to download: hidden for a profile
                // that can't get books (body[data-books-get=none], #2166)
                data-books-action
                disabled={busy}
                onClick={() => void follow(true)}
                title={t('audiobooks.series.followSeriesTitle', {
                  defaultValue:
                    'Wishlist every book you are missing, and pick up new ones automatically',
                })}
              >
                <span className="watchlist-icon">👁️</span>
                <span className="watchlist-text">
                  {busy
                    ? t('audiobooks.series.updating', { defaultValue: 'Updating…' })
                    : t('audiobooks.series.followSeries', { defaultValue: 'Follow series' })}
                </span>
              </button>{' '}
              <button
                type="button"
                className="library-artist-watchlist-btn"
                data-books-action
                disabled={busy}
                onClick={() => void follow(false)}
                title={t('audiobooks.series.onlyNewBooksTitle', {
                  defaultValue: 'Only books published from today on',
                })}
              >
                <span className="watchlist-text">
                  {t('audiobooks.series.newBooksOnly', { defaultValue: 'New books only' })}
                </span>
              </button>
            </>
          )}
          {note && <p className={styles.railSubtitle}>{note}</p>}
        </div>
      </header>

      <ol className={styles.seriesTrack}>
        {books.map((book) => {
          const entry = book.series[0];
          const current = book.asin === currentAsin;
          const own = ownership.get(book.asin);
          return (
            <li className={styles.seriesItem} key={book.asin}>
              <Link
                to="/audiobooks/$asin"
                params={{ asin: book.asin }}
                className={`${styles.seriesLink} ${current ? styles.seriesLinkCurrent : ''} ${
                  own === 'owned' ? styles.seriesLinkOwned : ''
                }`}
                aria-current={current ? 'true' : undefined}
              >
                <span className={styles.seriesBadge}>{entry?.sequence || '—'}</span>
                {book.cover_url ? (
                  <img className={styles.seriesCover} src={book.cover_url} alt="" loading="lazy" />
                ) : (
                  <div
                    className={`${styles.seriesCover} ${styles.coverFallback}`}
                    aria-hidden="true"
                  />
                )}
                <span className={styles.seriesMeta}>
                  <span className={styles.seriesTitleText}>{book.title}</span>
                  {book.runtime_formatted && (
                    <span className={styles.seriesRuntime}>{book.runtime_formatted}</span>
                  )}
                </span>
                {own === 'owned' ? (
                  <span
                    className={styles.seriesOwned}
                    title={t('audiobooks.common.alreadyInLibrary', {
                      defaultValue: 'Already in your library',
                    })}
                  >
                    <svg viewBox="0 0 16 16" width="10" height="10" aria-hidden="true">
                      <path
                        d="M2 8.5 6 12.5 14 4"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2.4"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                    {t('audiobooks.common.owned', { defaultValue: 'Owned' })}
                  </span>
                ) : own === 'edition' ? (
                  <span
                    className={styles.seriesEdition}
                    title={t('audiobooks.series.otherEditionTitle', {
                      defaultValue: 'You have another edition of this book',
                    })}
                  >
                    {t('audiobooks.series.otherEdition', { defaultValue: 'Other edition' })}
                  </span>
                ) : null}
                {current && (
                  <span className={styles.seriesCurrentTag}>
                    {t('audiobooks.series.youreHere', { defaultValue: 'You’re here' })}
                  </span>
                )}
              </Link>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

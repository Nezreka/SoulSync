import { Link } from '@tanstack/react-router';
import { useEffect, useState } from 'react';

import { EmptyState, Skeleton } from '@/components/primitives';
import { useTranslation } from '@/i18n';

import type { AudiobookPersonProfile, AudiobookRole } from '../-audiobooks.types';

import { fetchPersonProfile, followAuthor, unfollowAuthor } from '../-audiobooks.api';
import { AudiobookBackButton } from './audiobook-back-button';
import { AudiobookRail } from './audiobook-rail';
import { AudiobookWorks } from './audiobook-works';
import styles from './audiobooks-page.module.css';

interface AudiobookPersonPageProps {
  name: string;
  role: AudiobookRole;
}

/**
 * An author or narrator page.
 *
 * Deliberately not a result grid. A search for "Brandon Sanderson" returns
 * thirty titles in no useful order; what a listener actually wants is the shape
 * of the work — which series exist, what order they go in, what is standalone,
 * and who he works with. So the bibliography arrives grouped: a strip per series
 * in reading order, standalones in their own grid, and the collaborators as
 * links, because "the other books this narrator did with this author" is a real
 * question and one click from here.
 */
export function AudiobookPersonPage({ name, role }: AudiobookPersonPageProps) {
  const { t } = useTranslation();
  const [profile, setProfile] = useState<AudiobookPersonProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [watching, setWatching] = useState(false);
  const [followBusy, setFollowBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setProfile(null);
    void (async () => {
      const found = await fetchPersonProfile(name, role);
      if (cancelled) return;
      setProfile(found);
      setWatching(Boolean(found?.watching));
      setLoading(false);
    })();
    return () => {
      cancelled = true;
    };
  }, [name, role]);

  if (loading) {
    return (
      <div className={styles.personPage}>
        <AudiobookBackButton />
        <Skeleton className={styles.detailSkeleton} />
      </div>
    );
  }

  if (!profile || profile.total_books === 0) {
    return (
      <div className={styles.personPage}>
        <AudiobookBackButton />
        <EmptyState
          className={styles.emptyState}
          title={t('audiobooks.common.nothingFound', { defaultValue: 'Nothing found' })}
          description={
            <>
              {t('audiobooks.person.noAudiobooksFor', {
                name,
                role:
                  role === 'author'
                    ? t('audiobooks.person.roleAuthorLower', { defaultValue: 'author' })
                    : t('audiobooks.person.roleNarratorLower', { defaultValue: 'narrator' }),
                defaultValue: 'The catalogue has no audiobooks credited to {{name}} as {{role}}.',
              })}
            </>
          }
        />
      </div>
    );
  }

  /**
   * Following an author records TODAY as the cutoff, so their back catalogue is
   * never queued — only what they publish from here. A narrator has no release
   * of their own, so only authors can be followed.
   */
  const toggleFollow = async () => {
    setFollowBusy(true);
    const next = !watching;
    setWatching(next);
    const ok = next
      ? await followAuthor(profile.name, profile.highlights[0]?.cover_url ?? '')
      : await unfollowAuthor(profile.name);
    if (!ok) setWatching(!next);
    setFollowBusy(false);
  };

  const collaboratorRole: AudiobookRole = role === 'author' ? 'narrator' : 'author';
  const collaboratorLabel =
    role === 'author'
      ? t('audiobooks.common.narratedBy', { defaultValue: 'Narrated by' })
      : t('audiobooks.person.writesWith', { defaultValue: 'Writes with' });
  // Their best-rated covers stand in for a portrait: Audible's catalogue has no
  // author images, and their own work is a truer likeness than an initial.
  const fan = profile.highlights
    .map((book) => book.cover_url_large || book.cover_url)
    .filter((cover): cover is string => Boolean(cover))
    .slice(0, 3);
  const backdrop = fan[0];
  // Rounded to hours: "1201 hrs 26 mins" is a receipt, not a headline.
  const listeningHours = Math.round(profile.total_runtime_minutes / 60);

  return (
    <div className={styles.personPage}>
      <AudiobookBackButton />

      <header className={styles.personHeader}>
        {backdrop && (
          <div className={styles.personBackdrop} style={{ backgroundImage: `url(${backdrop})` }} />
        )}
        <div className={styles.personScrim} />

        <div className={styles.personHeaderInner}>
          <div className={styles.personFan} aria-hidden="true">
            {fan.map((cover, index) => (
              <img
                key={cover}
                className={styles.personFanCover}
                style={{ ['--fan-index' as string]: index }}
                src={cover}
                alt=""
                loading="lazy"
              />
            ))}
          </div>

          <div className={styles.personMeta}>
            <span className={styles.personRole}>
              {role === 'author'
                ? t('audiobooks.common.author', { defaultValue: 'Author' })
                : t('audiobooks.common.narrator', { defaultValue: 'Narrator' })}
            </span>
            <h1 className={styles.personName}>{profile.name}</h1>

            <div className={styles.personFacts}>
              <span className={styles.personFact}>
                <strong>{profile.total_books.toLocaleString()}</strong>{' '}
                {t('audiobooks.person.titleWord', {
                  count: profile.total_books,
                  defaultValue_one: 'title',
                  defaultValue_other: 'titles',
                })}
              </span>
              {profile.series.length > 0 && (
                <span className={styles.personFact}>
                  <strong>{profile.series.length}</strong>{' '}
                  {t('audiobooks.person.seriesWord', {
                    count: profile.series.length,
                    defaultValue_one: 'series',
                    defaultValue_other: 'series',
                  })}
                </span>
              )}
              {listeningHours > 0 && (
                <span className={styles.personFact}>
                  <strong>{listeningHours.toLocaleString()}</strong>{' '}
                  {t('audiobooks.person.hoursWord', {
                    count: listeningHours,
                    defaultValue_one: 'hours',
                    defaultValue_other: 'hours',
                  })}
                </span>
              )}
            </div>

            {profile.genres.length > 0 && (
              <p className={styles.personGenreLine}>{profile.genres.slice(0, 4).join(' · ')}</p>
            )}
            {role === 'author' && (
              <button
                type="button"
                className={`library-artist-watchlist-btn${watching ? ' watching' : ''}`}
                // following wishlists their new books to download: hidden for a
                // profile that can't get books (unfollowing stays)
                data-books-action={watching ? undefined : ''}
                disabled={followBusy}
                onClick={() => void toggleFollow()}
                title={
                  watching
                    ? t('audiobooks.person.removeFromWatchlist', {
                        defaultValue: 'Remove from Watchlist',
                      })
                    : t('audiobooks.person.addToWatchlistTitle', {
                        defaultValue:
                          'Add to Watchlist — new releases are wishlisted automatically',
                      })
                }
              >
                <span className="watchlist-icon">👁️</span>
                <span className="watchlist-text">
                  {followBusy
                    ? t('audiobooks.person.updating', { defaultValue: 'Updating…' })
                    : watching
                      ? t('audiobooks.person.watching', { defaultValue: 'Watching' })
                      : t('audiobooks.person.addToWatchlist', {
                          defaultValue: 'Add to Watchlist',
                        })}
                </span>
              </button>
            )}

            {profile.collaborators.length > 0 && (
              <div className={styles.personCollaborators}>
                <span className={styles.personCollabLabel}>{collaboratorLabel}</span>
                <div className={styles.personCollabList}>
                  {profile.collaborators.slice(0, 5).map((collaborator) => (
                    <Link
                      key={collaborator.name}
                      to={
                        collaboratorRole === 'narrator'
                          ? '/audiobooks/narrator/$name'
                          : '/audiobooks/author/$name'
                      }
                      params={{ name: collaborator.name }}
                      className={styles.personCollabLink}
                    >
                      {collaborator.name}
                      <span className={styles.personCollabCount}>{collaborator.count}</span>
                    </Link>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      </header>

      <AudiobookWorks profile={profile} />

      {profile.highlights.length > 0 && (
        <AudiobookRail
          title={t('audiobooks.person.highestRated', { defaultValue: 'Highest rated' })}
          books={profile.highlights}
        />
      )}
    </div>
  );
}

import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';

import { dateLocale, t as i18nT, useTranslation } from '@/i18n';

import {
  type ArtistYourPlays as Plays,
  artistYourPlaysQueryOptions,
  monthYear,
  rankLabel,
  sinceLabel,
} from '../-artist-your-plays';
import styles from './artist-your-plays.module.css';

function playsLabel(n: number): string {
  return i18nT('library.artistPlays.playsCount', {
    count: n,
    formatted: n.toLocaleString('en-US'),
    defaultValue_one: '{{formatted}} play',
    defaultValue_other: '{{formatted}} plays',
  });
}

function monthName(key: string, style: 'short' | 'long'): string {
  const [year, month] = key.split('-').map(Number);
  return new Date(year, month - 1, 1).toLocaleString(dateLocale(), {
    month: style,
    ...(style === 'long' ? { year: 'numeric' } : {}),
  });
}

function Months({ months }: { months: Plays['months'] }) {
  const { t } = useTranslation();
  if (!months.length) return null;
  const peak = Math.max(1, ...months.map((m) => m.plays));
  return (
    <figure
      className={styles.months}
      aria-label={t('library.artistPlays.monthsAria', {
        defaultValue: 'Your plays per month, the last 12 months',
      })}
    >
      <div className={styles.bars}>
        {months.map((m) => {
          const tip = t('library.artistPlays.monthTip', {
            defaultValue: '{{month}}: {{plays}}',
            month: monthName(m.month, 'long'),
            plays: playsLabel(m.plays),
          });
          return (
            <span key={m.month} className={styles.col} title={tip} aria-label={tip}>
              <span
                className={m.plays ? styles.bar : `${styles.bar} ${styles.barEmpty}`}
                style={m.plays ? { height: `${(m.plays / peak) * 100}%` } : undefined}
              />
            </span>
          );
        })}
      </div>
      <figcaption className={styles.axis}>
        <span>{monthName(months[0].month, 'short')}</span>
        <span>{monthName(months[months.length - 1].month, 'short')}</span>
      </figcaption>
    </figure>
  );
}

/**
 * "You and <artist>": your own plays of this artist, and the songs of theirs
 * you play most. Nothing renders until you have played them. View Settings
 * can leave either part out, per view.
 */
export function ArtistYourPlays({
  artistId,
  artistName,
  plays: showPlays = true,
  mostPlayed: showMost = true,
}: {
  artistId: number;
  artistName: string;
  plays?: boolean;
  mostPlayed?: boolean;
}) {
  const { t } = useTranslation();
  const options = artistYourPlaysQueryOptions(artistId);
  const query = useQuery({ ...options, enabled: options.enabled && (showPlays || showMost) });
  const plays = query.data;
  if (!plays || !plays.play_count) return null;
  const most = showMost && plays.top_tracks.length > 0;
  if (!showPlays && !most) return null;
  return (
    <section
      className={showPlays && most ? styles.panel : `${styles.panel} ${styles.panelSingle}`}
      aria-label={t('library.artistPlays.youAnd', {
        defaultValue: 'You and {{artist}}',
        artist: artistName,
      })}
    >
      {showPlays ? (
        <div className={styles.card}>
          <p className={styles.eyebrow}>
            {t('library.artistPlays.youAnd', {
              defaultValue: 'You and {{artist}}',
              artist: artistName,
            })}
          </p>
          <p className={styles.total}>
            <b>{plays.play_count.toLocaleString('en-US')}</b>
            <span>
              {t('library.artistPlays.playNoun', {
                count: plays.play_count,
                defaultValue_one: 'play',
                defaultValue_other: 'plays',
              })}
            </span>
          </p>
          <ul className={styles.facts}>
            <li>{rankLabel(plays.rank, plays.artists_played)}</li>
            {plays.first_played ? (
              <li>
                {t('library.artistPlays.firstListened', {
                  defaultValue: 'First listened {{date}}',
                  date: monthYear(plays.first_played),
                })}
              </li>
            ) : null}
            {plays.last_played ? (
              <li>
                {t('library.artistPlays.lastPlayed', {
                  defaultValue: 'Last played {{when}}',
                  when: sinceLabel(plays.last_played),
                })}
                {plays.plays_30d
                  ? t('library.artistPlays.last30Days', {
                      defaultValue: ' · {{formatted}} in the last 30 days',
                      formatted: plays.plays_30d.toLocaleString('en-US'),
                    })
                  : ''}
              </li>
            ) : null}
          </ul>
          <Months months={plays.months} />
        </div>
      ) : null}
      {most ? (
        <div className={styles.most}>
          <p className={styles.eyebrow}>
            {t('library.artistPlays.youPlayMost', { defaultValue: 'You play most' })}
          </p>
          <ol className={styles.tracks}>
            {plays.top_tracks.map((track, index) => {
              const body = (
                <>
                  <span className={styles.num}>{index + 1}</span>
                  {track.thumb_url ? (
                    <img className={styles.thumb} src={track.thumb_url} alt="" loading="lazy" />
                  ) : (
                    <span className={styles.thumb} aria-hidden="true" />
                  )}
                  <span className={styles.name}>
                    <span className={styles.title} title={track.title}>
                      {track.title}
                    </span>
                    <span className={styles.sub}>
                      {track.last_played
                        ? t('library.artistPlays.lastPlayedLower', {
                            defaultValue: 'last played {{when}}',
                            when: sinceLabel(track.last_played),
                          })
                        : ''}
                    </span>
                  </span>
                  <span className={styles.count}>{playsLabel(track.play_count)}</span>
                </>
              );
              return (
                <li key={`${track.title}-${index}`}>
                  {track.album_id ? (
                    <Link
                      from="/library"
                      to="/library"
                      search={(previous) => ({ ...previous, album: track.album_id ?? undefined })}
                      className={styles.row}
                      title={
                        track.album
                          ? t('library.artistPlays.openAlbum', {
                              defaultValue: 'Open {{album}}',
                              album: track.album,
                            })
                          : t('library.artistPlays.openTheAlbum', {
                              defaultValue: 'Open the album',
                            })
                      }
                    >
                      {body}
                    </Link>
                  ) : (
                    <div className={styles.row}>{body}</div>
                  )}
                </li>
              );
            })}
          </ol>
        </div>
      ) : null}
    </section>
  );
}

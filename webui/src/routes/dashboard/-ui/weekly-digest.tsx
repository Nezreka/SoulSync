/**
 * WeeklyDigest — this-week listening banner under the header.
 *
 * One fetch of /api/stats/weekly-digest on mount: hours listened, tracks,
 * top artist, new discoveries, streak, and 7 daily buckets for the chart.
 * Renders NOTHING while loading, on failure, or when there are no plays in
 * the window (listening stats off, or a fresh install) — the calm-page rule.
 */

import { useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import { dateLocale } from '../-dash.locale';

interface DigestDay {
  date: string;
  day: string;
  hours: number;
  /** plays that day */
  tracks?: number;
  /** the album played most that day, and its cover when the library has one */
  album?: string | null;
  cover?: string | null;
}

interface RepeatAlbum {
  name: string;
  artist: string | null;
  play_count: number;
  image_url?: string | null;
}

interface WeeklyDigestData {
  tracks_played: number;
  time_ms: number;
  top_artist: string | null;
  /** the library's own picture of that artist, when it has one */
  top_artist_image?: string | null;
  discoveries: number;
  streak_days: number;
  start_date: string;
  end_date: string;
  daily: DigestDay[];
  /** the seven days before these, for the comparison */
  previous_time_ms?: number;
  /** the albums played most this week */
  on_repeat?: RepeatAlbum[];
}

/** "1h 12m" for a day's bar; hours come rounded to a tenth from the server. */
function dayTime(hours: number): string {
  const minutes = Math.round(hours * 60);
  if (minutes <= 0) return '';
  if (minutes >= 60) {
    const hours = i18nT('dashboard.time.hoursShort', {
      defaultValue: '{{count}}h',
      count: Math.floor(minutes / 60),
    });
    return minutes % 60
      ? `${hours} ${i18nT('dashboard.time.minutesShort', { defaultValue: '{{count}}m', count: minutes % 60 })}`
      : hours;
  }
  return i18nT('dashboard.time.minutesShort', { defaultValue: '{{count}}m', count: minutes });
}

/** The same, short enough to sit over a bar on a phone: "2.6h", "36m". */
function dayTimeShort(hours: number): string {
  if (hours * 60 < 0.5) return '0';
  return hours >= 1
    ? i18nT('dashboard.time.hoursShort', {
        defaultValue: '{{count}}h',
        count: Number(hours.toFixed(1).replace(/\.0$/, '')),
      })
    : i18nT('dashboard.time.minutesShort', {
        defaultValue: '{{count}}m',
        count: Math.round(hours * 60),
      });
}

/** This week against the one before it, in words. Null with nothing to compare. */
export function weekTrend(
  timeMs: number,
  previousMs: number | undefined,
): { text: string; tone: 'up' | 'down' | 'same' } | null {
  if (!previousMs || previousMs <= 0) return null;
  const diff = timeMs - previousMs;
  if (Math.abs(diff) < 5 * 60000) {
    return {
      text: i18nT('dashboard.digest.trendSame', { defaultValue: 'about the same as last week' }),
      tone: 'same',
    };
  }
  return diff > 0
    ? {
        text: i18nT('dashboard.digest.trendUp', {
          defaultValue: '{{hours}} more than last week',
          hours: formatHours(diff),
        }),
        tone: 'up',
      }
    : {
        text: i18nT('dashboard.digest.trendDown', {
          defaultValue: '{{hours}} less than last week',
          hours: formatHours(-diff),
        }),
        tone: 'down',
      };
}

/** A cover that hides itself when it will not load. */
function Cover({ src, className }: { src?: string | null; className: string }) {
  const [failed, setFailed] = useState(false);
  if (!src || failed) return <span className={`${className} ${className}--none`} />;
  return (
    <img className={className} src={src} alt="" loading="lazy" onError={() => setFailed(true)} />
  );
}

function formatHours(timeMs: number): string {
  const totalMinutes = Math.round(timeMs / 60000);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  if (hours > 0) {
    const h = i18nT('dashboard.time.hoursShort', { defaultValue: '{{count}}h', count: hours });
    const m = i18nT('dashboard.time.minutesShort', { defaultValue: '{{count}}m', count: minutes });
    return `${h} ${m}`;
  }
  return i18nT('dashboard.time.minutesShort', { defaultValue: '{{count}}m', count: minutes });
}

function formatRange(start: string, end: string): string {
  const locale = dateLocale();
  const fmt = (iso: string) =>
    new Date(`${iso}T12:00:00`).toLocaleDateString(locale, {
      month: 'short',
      day: 'numeric',
    });
  return `${fmt(start)} – ${fmt(end)}`;
}

export function WeeklyDigest() {
  const { t } = useTranslation();
  const [digest, setDigest] = useState<WeeklyDigestData | null>(null);
  const [artFailed, setArtFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetch('/api/stats/weekly-digest')
      .then((response) => response.json())
      .then((data) => {
        if (cancelled) return;
        if (data?.success && typeof data.tracks_played === 'number' && data.tracks_played > 0) {
          setDigest(data as WeeklyDigestData);
        }
      })
      .catch(() => {
        // Banner stays hidden on failure; an empty digest renders nothing.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!digest) return null;

  const maxHours = Math.max(0.1, ...digest.daily.map((d) => d.hours));
  const trend = weekTrend(digest.time_ms, digest.previous_time_ms);
  const repeats = (digest.on_repeat ?? []).slice(0, 3);
  const openStats = () => void window.navigateToPage?.('stats');

  return (
    <section
      className="weekly-digest"
      data-card="weekly-digest"
      aria-label={t('dashboard.digest.aria', { defaultValue: 'This week in your library' })}
    >
      <div className="wd-head">
        <span className="wd-kicker">
          {t('dashboard.digest.kicker', { defaultValue: 'This week' })}
        </span>
        <span className="wd-range">{formatRange(digest.start_date, digest.end_date)}</span>
        <button type="button" className="wd-link" onClick={openStats}>
          {t('dashboard.digest.fullStats', { defaultValue: 'Full stats' })}
        </button>
      </div>
      <div className="wd-body">
        <div className="wd-lead">
          <span className="wd-num">{formatHours(digest.time_ms)}</span>
          <span className="wd-label">
            {t('dashboard.digest.listenedAcross', {
              count: digest.tracks_played,
              formatted: digest.tracks_played.toLocaleString(),
              defaultValue_one: 'listened across {{formatted}} track',
              defaultValue_other: 'listened across {{formatted}} tracks',
            })}
          </span>
          {trend ? <span className={`wd-trend wd-trend--${trend.tone}`}>{trend.text}</span> : null}
        </div>
        <div className="wd-chart">
          {digest.daily.map((day, index) => {
            const time = dayTime(day.hours);
            const classes = [
              'wd-bar-col',
              index === digest.daily.length - 1 ? 'wd-bar-col--today' : '',
              day.hours > 0 && day.hours === maxHours ? 'wd-bar-col--best' : '',
              day.hours > 0 ? '' : 'wd-bar-col--none',
            ];
            const said = time
              ? `${time}${
                  day.tracks
                    ? `, ${t('dashboard.digest.playsCount', {
                        count: day.tracks,
                        defaultValue_one: '{{count}} play',
                        defaultValue_other: '{{count}} plays',
                      })}`
                    : ''
                }${day.album ? `, ${t('dashboard.digest.mostly', { defaultValue: 'mostly {{album}}', album: day.album })}` : ''}`
              : t('dashboard.digest.nothingPlayed', { defaultValue: 'Nothing played' });
            return (
              <span className={classes.filter(Boolean).join(' ')} key={day.date} title={said}>
                <span className="wd-val">{dayTimeShort(day.hours)}</span>
                <span className="wd-stick">
                  <span
                    className="wd-bar"
                    style={{ height: `${Math.round((day.hours / maxHours) * 100)}%` }}
                  >
                    {day.cover ? <Cover src={day.cover} className="wd-bar-cover" /> : null}
                  </span>
                </span>
                <span className="wd-day">{day.day}</span>
              </span>
            );
          })}
        </div>
      </div>
      {repeats.length ? (
        <div
          className="wd-repeat"
          aria-label={t('dashboard.digest.onRepeatAria', { defaultValue: 'On repeat this week' })}
        >
          <p className="wd-repeat-title">
            {t('dashboard.digest.onRepeat', { defaultValue: 'On repeat' })}
          </p>
          {repeats.map((album) => (
            <div className="wd-repeat-row" key={`${album.name}|${album.artist ?? ''}`}>
              <Cover src={album.image_url} className="wd-repeat-art" />
              <span className="wd-repeat-text">
                <b title={album.name}>{album.name}</b>
                {album.artist ? <span>{album.artist}</span> : null}
              </span>
              <span className="wd-repeat-plays">
                {t('dashboard.digest.playsCount', {
                  count: album.play_count,
                  defaultValue_one: '{{count}} play',
                  defaultValue_other: '{{count}} plays',
                })}
              </span>
            </div>
          ))}
        </div>
      ) : null}
      <div className="wd-chips">
        {digest.top_artist && (
          <span className="wd-chip wd-chip--artist">
            {digest.top_artist_image && !artFailed ? (
              <img
                src={digest.top_artist_image}
                alt=""
                loading="lazy"
                onError={() => setArtFailed(true)}
              />
            ) : null}
            <b>{digest.top_artist}</b>
            {t('dashboard.digest.topArtist', { defaultValue: 'top artist' })}
          </span>
        )}
        <span className="wd-chip">
          <b>{digest.discoveries}</b>
          {t('dashboard.digest.newDiscoveries', {
            count: digest.discoveries,
            defaultValue_one: 'new discovery',
            defaultValue_other: 'new discoveries',
          })}
        </span>
        <span className="wd-chip">
          <b>
            {t('dashboard.digest.streakDays', {
              defaultValue: '{{count}}-day',
              count: digest.streak_days,
            })}
          </b>
          {t('dashboard.digest.streakLabel', { defaultValue: 'streak' })}
        </span>
      </div>
    </section>
  );
}

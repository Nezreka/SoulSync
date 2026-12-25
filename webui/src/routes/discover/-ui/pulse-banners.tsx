import { useEffect, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { TasteGap, WeekSummary } from '../-discover.pulse';

import { tasteGapLine } from '../-discover.pulse';

/**
 * the banners that are about you, not the catalogue.
 *
 * each one is data the app already had and never showed on discover: your
 * week from the stats worker, the genre you play far past what you own, and
 * a new release from the artist on repeat. each renders nothing when its
 * data isn't there, so a fresh install never sees a banner of zeroes.
 */

const fmt = new Intl.NumberFormat();

function reducedMotion(): boolean {
  return Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
}

/** true once the element has been on screen (and straight away without an observer). */
export function useSeenOnce<T extends Element>(): [React.RefObject<T | null>, boolean] {
  const ref = useRef<T | null>(null);
  const [seen, setSeen] = useState(() => typeof IntersectionObserver === 'undefined');
  useEffect(() => {
    const el = ref.current;
    if (seen || !el || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setSeen(true);
          observer.disconnect();
        }
      },
      { threshold: 0.35 },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [seen]);
  return [ref, seen];
}

/**
 * a section's entrance: false until it first scrolls into view, then true for
 * good. a callback ref, so it works for a section that appears late. true
 * straight away without an observer or with reduced motion, so nothing is
 * ever left hidden.
 */
export function useReveal<T extends Element>(): [(el: T | null) => void, boolean] {
  const [el, setEl] = useState<T | null>(null);
  const [shown, setShown] = useState(
    () => typeof IntersectionObserver === 'undefined' || reducedMotion(),
  );
  useEffect(() => {
    if (shown || !el) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setShown(true);
          observer.disconnect();
        }
      },
      { threshold: 0.12 },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [el, shown]);
  return [setEl, shown];
}

/** eases a number up from 0 to target once `run` turns true. */
export function useCountUp(target: number, run: boolean, ms = 1100): number {
  const [value, setValue] = useState(() => (run && reducedMotion() ? target : 0));
  useEffect(() => {
    if (!run) return;
    if (reducedMotion() || typeof requestAnimationFrame === 'undefined') {
      setValue(target);
      return;
    }
    let raf = 0;
    const start = performance.now();
    // read the clock here, not the frame's timestamp: that one isn't on
    // performance.now's clock everywhere, and a mismatch stalls the count
    const tick = () => {
      const p = Math.min(1, (performance.now() - start) / ms);
      setValue(Math.round(target * (1 - Math.pow(1 - p, 3))));
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [target, run, ms]);
  return value;
}

export interface WeekBannerProps {
  week: WeekSummary;
  onPlayTop: () => void;
  playing?: boolean;
}

/** your week in music: the number, the shape of the week, who you played most. */
export function WeekBanner({ week, onPlayTop, playing = false }: WeekBannerProps) {
  const { t } = useTranslation();
  const up = week.change !== null && week.change >= 0;
  const artist = week.topArtist;
  const [ref, seen] = useSeenOnce<HTMLElement>();
  const shown = useCountUp(week.plays, seen);
  return (
    <section
      ref={ref}
      className={`dsc-pulse dsc-week${seen ? ' in-view' : ''}`}
      aria-label={t('discover.pulseBanners.weekTitle', { defaultValue: 'Your week in music' })}
    >
      {artist?.image_url ? (
        <div
          className="dsc-week-wash"
          aria-hidden="true"
          style={{ backgroundImage: `url('${artist.image_url}')` }}
        />
      ) : null}
      <div className="dsc-week-main">
        <span className="dsc-pulse-eyebrow">
          {t('discover.pulseBanners.weekTitle', { defaultValue: 'Your week in music' })}
        </span>
        <div className="dsc-week-figure">
          <strong aria-label={fmt.format(week.plays)}>{fmt.format(shown)}</strong>
          <span>{t('discover.pulseBanners.playsWord', { defaultValue: 'plays' })}</span>
          {week.change !== null ? (
            <span
              className={`dsc-week-change ${up ? 'up' : 'down'}`}
              title={t('discover.pulseBanners.changeTitle', {
                defaultValue: 'Compared with the 7 days before',
              })}
            >
              {up ? '↑' : '↓'} {Math.abs(week.change)}%
            </span>
          ) : null}
        </div>
        <p className="dsc-week-sub">
          {t('discover.pulseBanners.artistsCount', {
            count: week.artists,
            defaultValue: '{{artists}} artists',
            artists: fmt.format(week.artists),
          })}
          {week.streak > 1
            ? ` · ${t('discover.pulseBanners.streak', {
                count: week.streak,
                defaultValue: '{{count}}-day streak',
              })}`
            : ''}
          {week.topGenre
            ? ` · ${t('discover.pulseBanners.mostly', {
                defaultValue: 'mostly {{genre}}',
                genre: week.topGenre.toLowerCase(),
              })}`
            : ''}
        </p>
        <div className="dsc-pulse-actions">
          {week.topTracks.length > 0 ? (
            <button
              type="button"
              className="dsc-pulse-btn primary"
              onClick={onPlayTop}
              disabled={playing}
            >
              <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
                <path d="M8 5.5v13l11-6.5z" fill="currentColor" />
              </svg>
              {playing
                ? t('discover.pulseBanners.starting', { defaultValue: 'Starting…' })
                : t('discover.pulseBanners.playTop', { defaultValue: 'Play your top tracks' })}
            </button>
          ) : null}
          <a className="dsc-pulse-btn" href="/stats">
            {t('discover.pulseBanners.yourStats', { defaultValue: 'Your stats' })}
          </a>
        </div>
      </div>

      {week.days.length > 1 ? (
        <div className="dsc-week-chart" role="img" aria-label={daysLabel(week)}>
          {week.days.map((d, i) => (
            <div
              className="dsc-week-day"
              key={d.date}
              title={t('discover.pulseBanners.dayTitle', {
                date: d.date,
                count: d.plays,
                defaultValue: '{{date}}: {{plays}} plays',
                plays: fmt.format(d.plays),
              })}
            >
              <div className="dsc-week-bar-slot">
                <div
                  className="dsc-week-bar"
                  style={
                    {
                      height: `${Math.max(4, Math.round(d.share * 100))}%`,
                      '--bar-delay': `${i * 70}ms`,
                    } as React.CSSProperties
                  }
                />
              </div>
              <span className="dsc-week-day-label">{d.label}</span>
            </div>
          ))}
        </div>
      ) : null}

      {artist ? (
        <div className="dsc-week-top">
          {artist.image_url ? (
            <img className="dsc-week-top-img" src={artist.image_url} alt="" loading="lazy" />
          ) : (
            <span className="dsc-week-top-img dsc-week-top-img--blank" aria-hidden="true">
              {artist.name.slice(0, 1)}
            </span>
          )}
          <span className="dsc-week-top-label">
            {t('discover.pulseBanners.onRepeat', { defaultValue: 'On repeat' })}
          </span>
          <span className="dsc-week-top-name">{artist.name}</span>
          {artist.play_count ? (
            <span className="dsc-week-top-plays">
              {t('discover.pulseBanners.playsCount', {
                count: artist.play_count,
                defaultValue: '{{plays}} plays',
                plays: fmt.format(artist.play_count),
              })}
            </span>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

/** the chart as a sentence, for screen readers. */
export function daysLabel(week: WeekSummary): string {
  return i18nT('discover.pulseBanners.daysLabel', {
    defaultValue: 'Plays per day: {{days}}',
    days: week.days.map((d) => `${d.date} ${d.plays}`).join(', '),
  });
}

export interface TasteGapBannerProps {
  gap: TasteGap;
  onExplore: (genre: string) => void;
}

/** the genre you play far more than you own, with the way to fix it. */
export function TasteGapBanner({ gap, onExplore }: TasteGapBannerProps) {
  const { t } = useTranslation();
  const played = Math.round(gap.playedPct);
  const owned = Math.round(gap.ownedPct * 10) / 10;
  // both bars on one scale, the track a little longer than the bigger one
  const scale = (pct: number) =>
    `${Math.max(1, Math.round((pct / (gap.playedPct * 1.15)) * 100))}%`;
  return (
    <section
      className="dsc-pulse dsc-gap"
      aria-label={t('discover.pulseBanners.tasteGapAria', { defaultValue: 'Taste gap' })}
    >
      <span className="dsc-pulse-eyebrow">
        {t('discover.pulseBanners.missingEyebrow', { defaultValue: 'Your collection is missing' })}
      </span>
      <h3 className="dsc-gap-genre">{gap.genre}</h3>
      <p className="dsc-gap-line">{tasteGapLine(gap)}</p>
      <div className="dsc-gap-bars">
        <div className="dsc-gap-row">
          <span>{t('discover.pulseBanners.yourPlays', { defaultValue: 'Your plays' })}</span>
          <div className="dsc-gap-track">
            <div className="dsc-gap-fill played" style={{ width: scale(gap.playedPct) }} />
          </div>
          <b>{played}%</b>
        </div>
        <div className="dsc-gap-row">
          <span>{t('discover.pulseBanners.yourLibrary', { defaultValue: 'Your library' })}</span>
          <div className="dsc-gap-track">
            <div className="dsc-gap-fill" style={{ width: scale(gap.ownedPct) }} />
          </div>
          <b>{owned}%</b>
        </div>
      </div>
      <div className="dsc-pulse-actions">
        <button type="button" className="dsc-pulse-btn" onClick={() => onExplore(gap.genre)}>
          {t('discover.pulseBanners.explore', {
            defaultValue: 'Explore {{genre}}',
            genre: gap.genre.toLowerCase(),
          })}
        </button>
      </div>
    </section>
  );
}

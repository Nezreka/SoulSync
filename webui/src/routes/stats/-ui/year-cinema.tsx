import { useQuery } from '@tanstack/react-query';
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent,
  type ReactNode,
} from 'react';

import { dateLocale, useTranslation } from '@/i18n';
import {
  isEmbedBlockedError,
  loadYouTubeIframeApi,
  YT_STATE,
  type YouTubePlayer,
} from '@/routes/artist-detail/-artist-detail.youtube-api';
import { fetchBackdropVideo } from '@/routes/discover/-discover.backdrop';

import type { YearCardModel } from '../-year.card';
import type { ListeningPersona, PersonaCrest, SlideMood } from '../-year.persona';
import type { YearInListening } from '../-year.types';
import type { ReelBeatClock, ReelScene } from '../-year.video';

import { prefersReducedMotion } from '../-year.animation';
import { formatHour } from '../-year.helpers';
import { beatPulseAt, deriveListeningPersona, summarizeClock } from '../-year.persona';
import { drawReelFrame, reelDuration } from '../-year.video';
import styles from './year-story.module.css';

export function TiltGlassCard({
  className,
  children,
  intensity = 10,
}: {
  className?: string;
  children: ReactNode;
  intensity?: number;
}) {
  const [tilt, setTilt] = useState({ rx: 0, ry: 0, gx: 50, gy: 50 });

  const onMove = (e: MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = (e.clientX - rect.left) / Math.max(1, rect.width);
    const py = (e.clientY - rect.top) / Math.max(1, rect.height);
    setTilt({
      rx: (0.5 - py) * intensity,
      ry: (px - 0.5) * intensity * 1.15,
      gx: Math.round(px * 100),
      gy: Math.round(py * 100),
    });
  };

  const style = {
    ['--gx' as string]: `${tilt.gx}%`,
    ['--gy' as string]: `${tilt.gy}%`,
    transform: `perspective(900px) rotateX(${tilt.rx}deg) rotateY(${tilt.ry}deg)`,
  } as CSSProperties;

  return (
    <div
      className={`${styles.tiltGlass}${className ? ` ${className}` : ''}`}
      style={style}
      onMouseMove={onMove}
      onMouseLeave={() => setTilt({ rx: 0, ry: 0, gx: 50, gy: 50 })}
    >
      <div className={styles.tiltGlassGlare} aria-hidden="true" />
      {children}
    </div>
  );
}

type CinemaYouTubePlayer = YouTubePlayer & {
  mute?: () => void;
  unMute?: () => void;
  setVolume?: (volume: number) => void;
  getDuration?: () => number;
  getCurrentTime?: () => number;
  seekTo?: (seconds: number, allowSeekAhead?: boolean) => void;
};

/**
 * Full-bleed, color-graded, 25%-seeked Official Music Video layer for Year in Listening.
 *
 * Uses its own isolated CSS classes (never `.dsc-backdrop-video`) so the 16:9
 * iframe stays mathematically centered edge-to-edge across any viewport with
 * zero hard edges. Automatically seeks to 25% into the video (right into the
 * chorus/visual peak) and syncs its own audio when unmuted so the song and
 * music video stay in lockstep.
 */
export function YearCinemaVideo({
  artist,
  title,
  enabled,
  muted,
  spotlight,
  onLiveChange,
}: {
  artist: string | null;
  title?: string | null;
  enabled: boolean;
  muted: boolean;
  spotlight: boolean;
  onLiveChange: (live: boolean) => void;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const playerRef = useRef<CinemaYouTubePlayer | null>(null);
  const mutedRef = useRef(muted);
  mutedRef.current = muted;
  const liveChangeRef = useRef(onLiveChange);
  liveChangeRef.current = onLiveChange;

  const [refused, setRefused] = useState<ReadonlySet<string>>(() => new Set());
  const [live, setLive] = useState(false);
  const reduced = prefersReducedMotion();
  const active = enabled && !reduced && Boolean(artist);

  const bySong = useQuery({
    queryKey: ['discover', 'backdrop-video', artist ?? '', title ?? ''] as const,
    queryFn: () => fetchBackdropVideo(artist ?? '', title),
    enabled: active && Boolean(title),
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 60 * 60 * 1000,
    retry: false,
  });
  const songVid = bySong.data?.video_id ?? null;
  const usableSongVid = songVid && !refused.has(songVid) ? songVid : null;

  const needArtist = active && (!title || ((bySong.isFetched || bySong.isError) && !usableSongVid));
  const byArtist = useQuery({
    queryKey: ['discover', 'backdrop-video', artist ?? '', ''] as const,
    queryFn: () => fetchBackdropVideo(artist ?? ''),
    enabled: needArtist,
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 60 * 60 * 1000,
    retry: false,
  });
  const artistVid = byArtist.data?.video_id ?? null;
  const videoId = usableSongVid ?? (artistVid && !refused.has(artistVid) ? artistVid : null);

  useEffect(() => {
    liveChangeRef.current(live);
  }, [live]);

  useEffect(() => {
    setLive(false);
    if (!active || !videoId || !hostRef.current) return;

    let player: CinemaYouTubePlayer | null = null;
    let cancelled = false;
    let seekedToQuarter = false;
    const mountPoint = document.createElement('div');
    hostRef.current.appendChild(mountPoint);

    const seekToQuarter = (target: CinemaYouTubePlayer) => {
      if (seekedToQuarter) return;
      const dur = target.getDuration?.() ?? 0;
      if (Number.isFinite(dur) && dur > 30) {
        seekedToQuarter = true;
        const targetSec = Math.round(dur * 0.25);
        const cur = target.getCurrentTime?.() ?? 0;
        if (Math.abs(cur - targetSec) > 6) {
          target.seekTo?.(targetSec, true);
        }
      }
    };

    void loadYouTubeIframeApi().then((api) => {
      if (cancelled || !api) return;
      player = new api.Player(mountPoint, {
        videoId,
        host: 'https://www.youtube-nocookie.com',
        width: '100%',
        height: '100%',
        playerVars: {
          autoplay: 1,
          mute: 1,
          controls: 0,
          loop: 1,
          playlist: videoId,
          playsinline: 1,
          modestbranding: 1,
          rel: 0,
          iv_load_policy: 3,
          disablekb: 1,
          fs: 0,
          start: 45,
        },
        events: {
          onReady: (e) => {
            if (cancelled) return;
            const target = e.target as CinemaYouTubePlayer;
            playerRef.current = target;
            seekToQuarter(target);
            target.setVolume?.(80);
            if (mutedRef.current) target.mute?.();
            else target.unMute?.();
            target.playVideo();
          },
          onStateChange: (e) => {
            if (cancelled) return;
            if (e.data === YT_STATE.PLAYING) {
              const target = e.target as CinemaYouTubePlayer;
              seekToQuarter(target);
              if (mutedRef.current) target.mute?.();
              else {
                target.unMute?.();
                target.setVolume?.(80);
              }
              setLive(true);
            }
          },
          onError: (e) => {
            if (cancelled) return;
            setLive(false);
            if (isEmbedBlockedError(e.data) || e.data === 100 || e.data === 2 || e.data === 5) {
              setRefused((prev) => (prev.has(videoId) ? prev : new Set(prev).add(videoId)));
            }
          },
        },
      }) as CinemaYouTubePlayer;
    });

    return () => {
      cancelled = true;
      playerRef.current = null;
      setLive(false);
      try {
        player?.destroy();
      } catch {
        /* already destroyed */
      }
      mountPoint.remove();
    };
  }, [active, videoId]);

  // Live mute/unmute sync without tearing down the player
  useEffect(() => {
    const p = playerRef.current;
    if (!p) return;
    if (muted) p.mute?.();
    else {
      p.unMute?.();
      p.setVolume?.(80);
    }
  }, [muted]);

  if (!active || !videoId) return null;

  return (
    <div
      className={`${styles.cinemaMvLayer}${live ? ` ${styles.cinemaMvLive}` : ''}${
        spotlight ? ` ${styles.cinemaMvSpotlight}` : ''
      }`}
      aria-hidden="true"
    >
      <div ref={hostRef} className={styles.cinemaMvHost} />
      <div className={styles.cinemaMvTint} />
      <div className={styles.cinemaMvVignette} />
    </div>
  );
}

/**
 * Live ambient beat-reactive canvas backdrop behind the Year in Listening story.
 *
 * Reads the active slide's mood colors and, when a soundtrack is playing,
 * pulses gently to the song's BPM using `audio.currentTime` (never attaching
 * Web Audio nodes to the shared player element so playback is never disrupted).
 */
export function YearAmbientCanvas({
  mood,
  playing,
  bpm,
  audioElement,
  chapterKey = 0,
}: {
  mood: SlideMood;
  playing: boolean;
  bpm?: number | null;
  audioElement: () => HTMLAudioElement | null;
  chapterKey?: number;
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const moodRef = useRef(mood);
  const playingRef = useRef(playing);
  const bpmRef = useRef(bpm);
  const shockRef = useRef(0);
  moodRef.current = mood;
  playingRef.current = playing;
  bpmRef.current = bpm;

  // Trigger a luminous expanding topographic shockwave on every chapter change
  useEffect(() => {
    shockRef.current = performance.now();
  }, [chapterKey]);

  useEffect(() => {
    if (prefersReducedMotion()) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext('2d');
    } catch {
      return;
    }
    if (!ctx) return;

    let raf = 0;
    let width = 0;
    let height = 0;

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      width = window.innerWidth || 1280;
      height = window.innerHeight || 720;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx!.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    window.addEventListener('resize', resize);

    const draw = (now: number) => {
      const sec = now / 1000;
      const m = moodRef.current;
      const audio = audioElement();
      const beatTime = playingRef.current && audio && !audio.paused ? audio.currentTime : sec;
      const pulse = playingRef.current ? beatPulseAt(beatTime, bpmRef.current ?? 118) : 0.22;
      const shockElapsed = (now - shockRef.current) / 900;
      const shock = shockElapsed >= 0 && shockElapsed < 1 ? 1 - shockElapsed : 0;

      ctx!.clearRect(0, 0, width, height);

      // Bold, living Spotify-2026-style topographic elevation contours that drift & breathe on the beat
      const cx = width * (0.5 + Math.sin(sec * 0.14) * 0.05);
      const cy = height * (0.48 + Math.cos(sec * 0.12) * 0.04);
      const baseR = Math.min(width, height) * 0.16;
      ctx!.save();
      for (let ring = 0; ring < 9; ring += 1) {
        const radiusX = baseR + ring * 78 + pulse * (18 + ring * 7) + shock * 28;
        const radiusY = radiusX * 0.7;
        ctx!.strokeStyle = ring % 3 === 0 ? m.accent : ring % 3 === 1 ? m.secondary : m.tertiary;
        ctx!.lineWidth = ring % 3 === 0 ? 1.75 : 1.1;
        ctx!.globalAlpha = (ring % 3 === 0 ? 0.14 : 0.085) + pulse * (0.11 - ring * 0.008);
        ctx!.beginPath();
        for (let a = 0; a <= Math.PI * 2 + 0.12; a += 0.12) {
          const morph =
            Math.sin(a * 3 + sec * (0.55 + ring * 0.07) + ring * 0.9) * (24 + pulse * 22) +
            Math.cos(a * 2 - sec * 0.42 + ring * 1.4) * (16 + ring * 3.5);
          const x = cx + Math.cos(a) * (radiusX + morph);
          const y = cy + Math.sin(a) * (radiusY + morph * 0.85);
          if (a === 0) ctx!.moveTo(x, y);
          else ctx!.lineTo(x, y);
        }
        ctx!.closePath();
        ctx!.stroke();
      }

      // Expanding luminous chapter-cut shockwave ring
      if (shock > 0) {
        const sr = (1 - shock) * Math.max(width, height) * 0.65;
        ctx!.strokeStyle = m.accent;
        ctx!.lineWidth = 2.5 * shock;
        ctx!.globalAlpha = 0.28 * shock;
        ctx!.beginPath();
        ctx!.arc(width / 2, height * 0.48, sr, 0, Math.PI * 2);
        ctx!.stroke();
      }

      // Floating bokeh dust particles
      for (let i = 0; i < 30; i++) {
        const seed = i * 137.508;
        const x =
          ((Math.sin(seed) * 0.5 + 0.5) * width + Math.sin(sec * 0.35 + i) * 36 + width) % width;
        const speed = 10 + (i % 5) * 5;
        const y = height - ((sec * speed + i * 79) % (height + 40)) + 20;
        const r = 1.6 + (i % 4) * 1.2 + pulse * 0.9;
        ctx!.fillStyle = i % 3 === 0 ? m.secondary : i % 2 === 0 ? m.accent : m.tertiary;
        ctx!.globalAlpha = 0.1 + (i % 3) * 0.05 + pulse * 0.08;
        ctx!.beginPath();
        ctx!.arc(x, y, r, 0, Math.PI * 2);
        ctx!.fill();
      }

      // Dual audio-reactive harmonic horizon ribbons along the bottom
      if (playingRef.current) {
        const step = Math.max(10, Math.floor(width / 96));
        const baseY = height - 66;
        for (let w = 0; w < 2; w += 1) {
          ctx!.strokeStyle = w === 0 ? m.accent : m.tertiary;
          ctx!.lineWidth = w === 0 ? 2 : 1.2;
          ctx!.globalAlpha = (w === 0 ? 0.24 : 0.14) + pulse * 0.2;
          ctx!.beginPath();
          for (let x = 0; x <= width; x += step) {
            const norm = x / width;
            const env = Math.sin(norm * Math.PI);
            const amp = (8 + pulse * (w === 0 ? 24 : 15)) * env;
            const y =
              baseY +
              Math.sin(norm * (14 + w * 4) + sec * (4.4 - w)) *
                amp *
                Math.cos(norm * 5 - sec * 2.1 + w);
            if (x === 0) ctx!.moveTo(x, y);
            else ctx!.lineTo(x, y);
          }
          ctx!.stroke();
        }
      }
      ctx!.restore();

      raf = requestAnimationFrame(draw);
    };

    raf = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('resize', resize);
    };
  }, [audioElement]);

  return <canvas ref={canvasRef} className={styles.ambientCanvas} aria-hidden="true" />;
}

/** 24-hour radial polar Sound Clock + daypart energy breakdown. */
export function SoundClockSlide({ year }: { year: YearInListening }) {
  const { t } = useTranslation();
  const weekdayFormat = new Intl.DateTimeFormat(dateLocale() ?? 'en-US', {
    weekday: 'narrow',
    timeZone: 'UTC',
  });
  const weekdayLabels = Array.from({ length: 7 }, (_, i) =>
    weekdayFormat.format(new Date(Date.UTC(2024, 0, 1 + i))),
  );
  const clock = useMemo(
    () => summarizeClock(year.hours, year.weekdays, year.top_hour?.hour),
    [year.hours, year.weekdays, year.top_hour?.hour],
  );
  const [hoveredHour, setHoveredHour] = useState<number | null>(null);
  const focusedHour = hoveredHour ?? clock.peakHour;
  const focusedLabel = formatHour(focusedHour);
  const focusedPlays = focusedHour !== null ? clock.hours[focusedHour] : 0;
  const peakLabel = formatHour(clock.peakHour);
  const favoriteHour = t('stats.year.cinema.favoriteHour', { defaultValue: 'your favorite hour' });

  const size = 290;
  const cx = size / 2;
  const cy = size / 2;
  const innerR = 54;
  const maxBar = 72;

  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>
        {t('stats.year.cinema.whenYouListened', { defaultValue: 'When you listened' })}
      </p>
      {peakLabel ? (
        <h2 className={styles.heroSmall}>
          {t('stats.year.cinema.aroundHour', { hour: peakLabel, defaultValue: 'Around {{hour}}' })}
        </h2>
      ) : (
        <h2 className={styles.heroSmall}>
          {t('stats.year.cinema.rhythmTitle', { defaultValue: 'Your 24-hour rhythm' })}
        </h2>
      )}
      <p className={styles.lede}>
        {t('stats.year.cinema.peakHourLede', {
          defaultValue: "More than any other hour, that's when you pressed play.",
        })}
        {clock.peakDayName
          ? ` ${t('stats.year.cinema.peakDayLede', {
              day: clock.peakDayName,
              defaultValue: '{{day}}s were your loudest days.',
            })}`
          : ''}
      </p>

      <div className={styles.clockWrap}>
        <svg
          className={styles.clockSvg}
          viewBox={`0 0 ${size} ${size}`}
          role="img"
          aria-label={t('stats.year.cinema.clockAria', {
            hour: peakLabel ?? favoriteHour,
            defaultValue: '24-hour listening clock peaking around {{hour}}',
          })}
        >
          <circle cx={cx} cy={cy} r={innerR + maxBar + 8} className={styles.clockTrackRing} />
          <circle cx={cx} cy={cy} r={innerR} className={styles.clockInnerRing} />

          {clock.hours.map((count, h) => {
            const angle = (h / 24) * Math.PI * 2 - Math.PI / 2;
            const frac = clock.maxHourPlays > 0 ? count / clock.maxHourPlays : 0;
            const len = count > 0 ? 10 + frac * (maxBar - 10) : 5;
            const x1 = cx + Math.cos(angle) * (innerR + 4);
            const y1 = cy + Math.sin(angle) * (innerR + 4);
            const x2 = cx + Math.cos(angle) * (innerR + 4 + len);
            const y2 = cy + Math.sin(angle) * (innerR + 4 + len);
            const isPeak = h === clock.peakHour;
            const isActive = h === focusedHour;
            return (
              <line
                key={h}
                x1={x1}
                y1={y1}
                x2={x2}
                y2={y2}
                className={`${styles.clockRay} ${isPeak ? styles.clockRayPeak : ''} ${isActive ? styles.clockRayActive : ''}`}
                onMouseEnter={() => setHoveredHour(h)}
                onMouseLeave={() => setHoveredHour(null)}
              >
                <title>
                  {t('stats.year.cinema.hourPlaysTitle', {
                    hour: formatHour(h),
                    formatted: count.toLocaleString(dateLocale()),
                    defaultValue: '{{hour}}: {{formatted}} plays',
                  })}
                </title>
              </line>
            );
          })}

          <text x={cx} y={18} textAnchor="middle" className={styles.clockTick}>
            {t('stats.year.cinema.tick12a', { defaultValue: '12a' })}
          </text>
          <text x={size - 16} y={cy + 4} textAnchor="middle" className={styles.clockTick}>
            {t('stats.year.cinema.tick6a', { defaultValue: '6a' })}
          </text>
          <text x={cx} y={size - 8} textAnchor="middle" className={styles.clockTick}>
            {t('stats.year.cinema.tick12p', { defaultValue: '12p' })}
          </text>
          <text x={18} y={cy + 4} textAnchor="middle" className={styles.clockTick}>
            {t('stats.year.cinema.tick6p', { defaultValue: '6p' })}
          </text>

          <text x={cx} y={cy - 4} textAnchor="middle" className={styles.clockCenterTime}>
            {focusedLabel ?? '--'}
          </text>
          <text x={cx} y={cy + 16} textAnchor="middle" className={styles.clockCenterPlays}>
            {focusedPlays > 0
              ? t('stats.year.cinema.centerPlays', {
                  formatted: focusedPlays.toLocaleString(dateLocale()),
                  defaultValue: '{{formatted}} plays',
                })
              : t('stats.year.cinema.quiet', { defaultValue: 'quiet' })}
          </text>
        </svg>

        <div className={styles.clockRightCol}>
          <div className={styles.clockMeta}>
            {clock.dayparts.map((part) => (
              <div key={part.label} className={styles.daypartCard}>
                <span className={styles.daypartValue}>{part.share}%</span>
                <span className={styles.daypartLabel}>{part.label}</span>
              </div>
            ))}
          </div>
          {Array.isArray(year.weekdays) && year.weekdays.some((n) => n > 0) ? (
            <div
              className={styles.weekdayPanel}
              aria-label={t('stats.year.cinema.weekdayAria', {
                defaultValue: 'Listening by day of week',
              })}
            >
              <div className={styles.weekdayHeader}>
                <span>{t('stats.year.cinema.weeklyPulse', { defaultValue: 'Weekly Pulse' })}</span>
                {clock.weekendShare > 0 ? (
                  <em>
                    {t('stats.year.cinema.weekendShare', {
                      share: clock.weekendShare,
                      defaultValue: '{{share}}% weekends',
                    })}
                  </em>
                ) : null}
              </div>
              <div className={styles.weekdayBars}>
                {weekdayLabels.map((lbl, idx) => {
                  const val = year.weekdays?.[idx] ?? 0;
                  const maxW = Math.max(1, ...(year.weekdays ?? [1]));
                  const isMax = val === maxW && val > 0;
                  return (
                    <div key={`${lbl}-${idx}`} className={styles.weekdayCol}>
                      <span className={styles.weekdayTrack}>
                        <span
                          className={`${styles.weekdayFill}${isMax ? ` ${styles.weekdayFillPeak}` : ''}`}
                          style={{ height: `${Math.max(10, Math.round((val / maxW) * 100))}%` }}
                        />
                      </span>
                      <span className={styles.weekdayLbl}>{lbl}</span>
                    </div>
                  );
                })}
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

function CrestGlyph({ crest }: { crest: PersonaCrest }) {
  switch (crest) {
    case 'moon':
      return (
        <svg viewBox="0 0 64 64" className={styles.crestSvg} aria-hidden="true">
          <path
            d="M42 38a18 18 0 0 1-22-22 18 18 0 1 0 22 22Z"
            fill="none"
            stroke="currentColor"
            strokeWidth="3"
            strokeLinejoin="round"
          />
          <circle cx="44" cy="18" r="2.5" fill="currentColor" />
          <circle cx="51" cy="26" r="1.8" fill="currentColor" />
        </svg>
      );
    case 'flame':
      return (
        <svg viewBox="0 0 64 64" className={styles.crestSvg} aria-hidden="true">
          <path
            d="M33 10c4 9 13 13 13 25a14 14 0 1 1-28 0c0-7 4-13 8-17 0 5 3 7 5 7-1-6 0-11 2-15Z"
            fill="none"
            stroke="currentColor"
            strokeWidth="3"
            strokeLinejoin="round"
          />
        </svg>
      );
    case 'vinyl':
      return (
        <svg viewBox="0 0 64 64" className={styles.crestSvg} aria-hidden="true">
          <circle cx="32" cy="32" r="22" fill="none" stroke="currentColor" strokeWidth="3" />
          <circle
            cx="32"
            cy="32"
            r="13"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeDasharray="6 4"
          />
          <circle cx="32" cy="32" r="5" fill="currentColor" />
        </svg>
      );
    case 'compass':
      return (
        <svg viewBox="0 0 64 64" className={styles.crestSvg} aria-hidden="true">
          <circle cx="32" cy="32" r="22" fill="none" stroke="currentColor" strokeWidth="3" />
          <polygon
            points="32,16 38,32 32,48 26,32"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.5"
          />
          <circle cx="32" cy="32" r="3" fill="currentColor" />
        </svg>
      );
    case 'prism':
      return (
        <svg viewBox="0 0 64 64" className={styles.crestSvg} aria-hidden="true">
          <polygon
            points="32,12 52,48 12,48"
            fill="none"
            stroke="currentColor"
            strokeWidth="3"
            strokeLinejoin="round"
          />
          <line
            x1="32"
            y1="12"
            x2="32"
            y2="48"
            stroke="currentColor"
            strokeWidth="2"
            opacity="0.6"
          />
        </svg>
      );
    case 'sun':
      return (
        <svg viewBox="0 0 64 64" className={styles.crestSvg} aria-hidden="true">
          <circle cx="32" cy="32" r="11" fill="none" stroke="currentColor" strokeWidth="3" />
          {[0, 45, 90, 135, 180, 225, 270, 315].map((deg) => (
            <line
              key={deg}
              x1="32"
              y1="10"
              x2="32"
              y2="16"
              stroke="currentColor"
              strokeWidth="3"
              strokeLinecap="round"
              transform={`rotate(${deg} 32 32)`}
            />
          ))}
        </svg>
      );
    case 'stack':
      return (
        <svg viewBox="0 0 64 64" className={styles.crestSvg} aria-hidden="true">
          <polygon
            points="32,14 52,24 32,34 12,24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.8"
          />
          <polyline
            points="12,33 32,43 52,33"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.8"
          />
          <polyline
            points="12,42 32,52 52,42"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.8"
          />
        </svg>
      );
    default:
      return (
        <svg viewBox="0 0 64 64" className={styles.crestSvg} aria-hidden="true">
          <polyline
            points="10,34 20,34 26,18 33,46 40,26 45,34 54,34"
            fill="none"
            stroke="currentColor"
            strokeWidth="3.2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );
  }
}

/** Your Listening DNA / Archetype reveal slide — styled as a 3D Holographic Membership Pass. */
export function PersonaSlide({ year }: { year: YearInListening }) {
  const { t } = useTranslation();
  const persona: ListeningPersona = useMemo(() => deriveListeningPersona(year), [year]);
  const yr = (year.period?.end ?? '').slice(0, 4) || String(new Date().getFullYear());
  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>
        {t('stats.year.cinema.dnaKicker', { defaultValue: 'Your listening DNA' })}
      </p>
      <TiltGlassCard className={styles.dnaPass} intensity={9}>
        <div className={styles.dnaPassHeader}>
          <span>
            {t('stats.year.cinema.passport', {
              year: yr,
              defaultValue: 'SOULSYNC SONIC PASSPORT · {{year}}',
            })}
          </span>
          <span>{t('stats.year.cinema.verified', { defaultValue: 'VERIFIED' })}</span>
        </div>
        <div
          className={styles.personaCrest}
          style={{
            ['--persona-accent' as string]: persona.accent,
            ['--persona-secondary' as string]: persona.secondary,
          }}
        >
          <span className={styles.personaRing} aria-hidden="true" />
          <CrestGlyph crest={persona.crest} />
        </div>
        <h2 className={styles.heroSmall}>{persona.title}</h2>
        <div className={styles.personaChips}>
          <span className={styles.personaStatusChip}>
            {t('stats.year.cinema.soundStatus', {
              value: persona.soundStatus,
              defaultValue: 'Sound Status: {{value}}',
            })}
          </span>
          <span className={styles.personaPlaceChip}>
            {t('stats.year.cinema.listeningPlace', {
              value: persona.listeningPlace,
              defaultValue: 'Listening Place: {{value}}',
            })}
          </span>
        </div>
        <p className={styles.personaTagline}>{persona.tagline}</p>
        <p className={styles.lede}>{persona.description}</p>
        <div className={styles.personaTraits}>
          {persona.traits.map((trait) => (
            <div key={trait.label} className={styles.personaTrait}>
              <strong>{trait.value}</strong>
              <span>{trait.label}</span>
            </div>
          ))}
        </div>
      </TiltGlassCard>
    </div>
  );
}

/**
 * Live in-app Cinema Reel Preview Theater: plays the exact motion-graphics
 * reel (`drawReelFrame`) at 60fps right inside the Keepsake Studio before/while
 * the user downloads the video.
 */
export function ReelTheaterModal({
  card,
  year,
  scenes,
  images,
  cardImages,
  beat,
  onClose,
  onDownload,
}: {
  card: YearCardModel;
  year: YearInListening;
  scenes: ReelScene[];
  images: Map<string, CanvasImageSource | null>;
  cardImages: (CanvasImageSource | null)[];
  beat: ReelBeatClock | null;
  onClose: () => void;
  onDownload: () => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const { t } = useTranslation();
  const total = useMemo(() => reelDuration(scenes), [scenes]);
  const [playing, setPlaying] = useState(true);
  const [elapsed, setElapsed] = useState(0);
  const elapsedRef = useRef(0);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext('2d');
    } catch {
      return;
    }
    if (!ctx) return;

    drawReelFrame(ctx, card, year, scenes, elapsedRef.current, images, cardImages, beat);
    if (!playing) return;

    let raf = 0;
    let last = performance.now();
    const tick = (now: number) => {
      const dt = now - last;
      last = now;
      const next = elapsedRef.current + dt;
      if (next >= total) {
        elapsedRef.current = total;
        setElapsed(total);
        drawReelFrame(ctx!, card, year, scenes, total, images, cardImages, beat);
        setPlaying(false);
        return;
      }
      elapsedRef.current = next;
      setElapsed(next);
      drawReelFrame(ctx!, card, year, scenes, next, images, cardImages, beat);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, card, year, scenes, images, cardImages, beat, total]);

  const restart = () => {
    elapsedRef.current = 0;
    setElapsed(0);
    setPlaying(true);
  };

  const progress = total > 0 ? Math.min(1, elapsed / total) : 0;

  return (
    <div
      className={styles.theaterBackdrop}
      role="dialog"
      aria-modal="true"
      aria-label={t('stats.year.cinema.reelPreviewAria', {
        defaultValue: 'Your Year Reel Preview',
      })}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className={styles.theaterBox}>
        <div className={styles.theaterTop}>
          <span className={styles.theaterBadge}>
            {t('stats.year.cinema.liveCinemaReel', { defaultValue: 'Live Cinema Reel' })}
          </span>
          <button
            type="button"
            className={styles.theaterClose}
            onClick={onClose}
            aria-label={t('stats.year.cinema.closeReelAria', {
              defaultValue: 'Close reel preview',
            })}
          >
            ✕
          </button>
        </div>
        <div className={styles.theaterCanvasWrap}>
          <canvas
            ref={canvasRef}
            className={styles.theaterCanvas}
            width={card.width}
            height={card.height}
            style={{ aspectRatio: `${card.width} / ${card.height}` }}
          />
        </div>
        <div className={styles.theaterBar}>
          <div className={styles.theaterTrack} aria-hidden="true">
            <span style={{ width: `${progress * 100}%` }} />
          </div>
          <div className={styles.theaterActions}>
            <button
              type="button"
              className={styles.copyButton}
              onClick={() => (elapsed >= total ? restart() : setPlaying((p) => !p))}
            >
              {elapsed >= total
                ? t('stats.year.cinema.replay', { defaultValue: 'Replay' })
                : playing
                  ? t('stats.year.cinema.pause', { defaultValue: 'Pause' })
                  : t('stats.year.cinema.play', { defaultValue: 'Play' })}
            </button>
            <button type="button" className={styles.copyButton} onClick={restart}>
              {t('stats.year.cinema.restart', { defaultValue: 'Restart' })}
            </button>
            <button
              type="button"
              className={styles.saveButton}
              onClick={() => {
                onClose();
                onDownload();
              }}
            >
              {t('stats.year.cinema.downloadVideo', { defaultValue: 'Download video' })}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import { Spinner } from '@/components/primitives';
import { dateLocale, useTranslation } from '@/i18n';

import type { YearAlbum, YearInListening, YearSlideKind } from '../-year.types';

import {
  countUpDuration,
  countUpValue,
  prefersReducedMotion,
  staggerDelay,
} from '../-year.animation';
import {
  fetchAlbumPlayTracks,
  fetchYearSoundtrack,
  saveYearPlaylist,
  yearInListeningQueryOptions,
} from '../-year.api';
import { onTheBeat, soundtrackGrid } from '../-year.beats';
import {
  DEFAULT_YEAR_CARD_OPTIONS,
  MAX_YEAR_CARD_STATS,
  YEAR_CARD_ASPECTS,
  YEAR_CARD_ASPECT_KEYS,
  YEAR_CARD_LAYOUTS,
  YEAR_CARD_LAYOUT_KEYS,
  YEAR_CARD_PALETTES,
  YEAR_CARD_STAT_DEFS,
  YEAR_CARD_TEXTURES,
  YEAR_CARD_TEXTURE_LABELS,
  YEAR_CARD_THEMES,
  buildYearCardModel,
  drawYearCard,
  toggleCardStat,
  type YearCardAspect,
  type YearCardLayout,
  type YearCardOptions,
  type YearCardTexture,
  type YearCardTheme,
} from '../-year.card';
import {
  buildCalendar,
  buildYearSlides,
  describeListeningTime,
  formatHour,
  formatStoryDate,
  monthBarHeight,
  peakMonthPlays,
  sharePercent,
} from '../-year.helpers';
import { describeTimeComparison, SLIDE_MOODS, summarizeSeasons } from '../-year.persona';
import { shouldAutostart, StorySoundtrack, type SoundtrackTrack } from '../-year.soundtrack';
import {
  buildReelScenes,
  canRecordVideo,
  recordReel,
  videoFilename,
  type ReelBeatClock,
} from '../-year.video';
import { ArtOr } from './year-art';
import {
  PersonaSlide,
  ReelTheaterModal,
  SoundClockSlide,
  TiltGlassCard,
  YearAmbientCanvas,
  YearCinemaVideo,
} from './year-cinema';
import {
  ArtistSprintSlide,
  ListeningAgeSlide,
  ListeningPlaceSlide,
  ReceiptSlide,
  SongQuizSlide,
  SoundStatusSlide,
  TradingCardsSlide,
  YearBookSlide,
} from './year-interactive';
import styles from './year-story.module.css';

/**
 * Your Year in Listening — a takeover, not a section.
 *
 * Three things make the format work, in order of importance: a FIXED period
 * rather than a filter, a SEQUENCE of single-idea moments rather than a grid,
 * and something to keep at the end. All three are structural, which is why the
 * slide list comes from `buildYearSlides` (tested separately) and this file
 * only renders whichever slides that returned.
 *
 * Open state lives in the URL (`?story=year`) so the story is linkable and
 * survives a reload, the same way the range and tab already do.
 *
 * ARTWORK is the point, not decoration — this surface is carried by it. Every
 * row that names an artist, album or track shows its image, and every artist
 * row links through to artist detail. The images arrive already attached by
 * `core/stats/enrich.py`; the fallback below is for rows the library has no
 * art for, which must render as a shape rather than a hole.
 */

/** Artist detail is reached through the library source, same as the page. */

interface YearStoryProps {
  onClose: () => void;
}

const AUTOPLAY_SLIDE_MS = 6_500;

export function YearStory({ onClose }: YearStoryProps) {
  const { t } = useTranslation();
  const { data, isPending, isError, error } = useQuery(yearInListeningQueryOptions());
  const [step, setStep] = useState(0);
  const [direction, setDirection] = useState<'next' | 'prev'>('next');
  const [autoPlay, setAutoPlay] = useState(false);
  const [videoEnabled, setVideoEnabled] = useState(true);
  // the music video behind the story: the trading card picked, its sound, and
  // whether youtube is really playing it (the sound button waits for that)
  const [cardVideo, setCardVideo] = useState<StageVideo | null>(null);
  const [videoSound, setVideoSound] = useState(false);
  const [videoLive, setVideoLive] = useState(false);
  const touchStartX = useRef<number | null>(null);

  const slides = useMemo(() => buildYearSlides(data), [data]);
  const soundtrack = useStorySoundtrack(Boolean(data?.has_data && data.totals.plays > 0));
  // A shorter story after a refetch must not strand the reader past the end.
  const current = Math.min(step, slides.length - 1);
  const activeKind = slides[current] ?? 'opening';
  const mood = SLIDE_MOODS[activeKind];

  const stageVideo = useMemo(
    () => (data ? stageVideoFor(activeKind, data, cardVideo) : null),
    [activeKind, data, cardVideo],
  );
  const videoAllowed = videoEnabled && Array.isArray(data?.hours);
  const stageVideoKey = stageVideo ? `${stageVideo.artist}\u0000${stageVideo.title ?? ''}` : '';

  // a new video starts silent; the soundtrack cues that song if you own it
  useEffect(() => {
    setVideoSound(false);
    if (stageVideo && videoAllowed) {
      void soundtrack.controller.playMatching(stageVideo.artist, stageVideo.title);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed on the video, not the object
  }, [stageVideoKey, videoAllowed]);

  // the video carries the sound only while it plays with its sound on
  const videoHasSound = videoLive && videoSound && videoAllowed && Boolean(stageVideo);
  useEffect(() => {
    soundtrack.controller.setDuckedForVideo(videoHasSound);
  }, [soundtrack.controller, videoHasSound]);
  useEffect(() => () => soundtrack.controller.setDuckedForVideo(false), [soundtrack.controller]);

  const next = useCallback(() => {
    setDirection('next');
    setStep((s) => Math.min(s + 1, slides.length - 1));
  }, [slides.length]);

  const previous = useCallback(() => {
    setDirection('prev');
    setStep((s) => Math.max(s - 1, 0));
  }, []);

  // Auto-advance through chapters when Story Mode is toggled on; stops at Keepsake Studio.
  useEffect(() => {
    if (!autoPlay || prefersReducedMotion() || current >= slides.length - 1) {
      if (autoPlay && current >= slides.length - 1) setAutoPlay(false);
      return;
    }
    const timer = window.setTimeout(() => {
      setStep((s) => Math.min(s + 1, slides.length - 1));
    }, AUTOPLAY_SLIDE_MS);
    return () => window.clearTimeout(timer);
  }, [autoPlay, current, slides.length]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const tag = (event.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA') {
        if (event.key === 'Escape') (event.target as HTMLElement).blur();
        return;
      }
      if (event.key === 'Escape') {
        onClose();
        return;
      }
      if (event.key === 'ArrowRight' || event.key === ' ' || event.key === 'Enter') {
        event.preventDefault();
        setAutoPlay(false);
        next();
        return;
      }
      if (event.key === 'ArrowLeft') {
        event.preventDefault();
        setAutoPlay(false);
        previous();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [next, previous, onClose]);

  // A takeover that leaves the page behind it scrolling is disorienting.
  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, []);

  const moodStyle = {
    ['--mood-accent' as string]: mood.accent,
    ['--mood-secondary' as string]: mood.secondary,
    ['--mood-tertiary' as string]: mood.tertiary,
    ['--mood-bg-from' as string]: mood.bgFrom,
    ['--mood-bg-mid' as string]: mood.bgMid,
    ['--mood-bg-to' as string]: mood.bgTo,
    ['--autoplay-ms' as string]: `${AUTOPLAY_SLIDE_MS}ms`,
  };

  const soundtrackPlaying =
    (soundtrack.controller.state === 'playing' || soundtrack.controller.state === 'starting') &&
    !soundtrack.controller.muted;

  const onTouchStart = (e: React.TouchEvent) => {
    touchStartX.current = e.touches[0]?.clientX ?? null;
  };

  const onTouchEnd = (e: React.TouchEvent) => {
    const startX = touchStartX.current;
    touchStartX.current = null;
    if (startX === null) return;
    const endX = e.changedTouches[0]?.clientX ?? startX;
    const delta = endX - startX;
    if (Math.abs(delta) < 48) return;
    setAutoPlay(false);
    if (delta < 0) next();
    else previous();
  };

  return createPortal(
    <div
      className={styles.overlay}
      style={moodStyle}
      data-year-story-overlay
      data-slide-kind={activeKind}
      role="dialog"
      aria-modal="true"
      aria-label={t('stats.year.story.heroTitle', { defaultValue: 'Your Year in Listening' })}
    >
      <div className={styles.aurora} aria-hidden="true">
        <div className={styles.auroraOrb1} />
        <div className={styles.auroraOrb2} />
        <div className={styles.auroraOrb3} />
      </div>

      <YearCinemaVideo
        artist={stageVideo?.artist ?? null}
        title={stageVideo?.title}
        enabled={videoAllowed && Boolean(stageVideo)}
        muted={!videoSound}
        spotlight={activeKind !== 'trading-cards'}
        onLiveChange={setVideoLive}
      />

      <YearAmbientCanvas
        mood={mood}
        playing={soundtrackPlaying}
        bpm={soundtrack.controller.current?.bpm}
        audioElement={audioElement}
        chapterKey={current}
      />

      <div className={styles.filmGrain} aria-hidden="true" />

      <div
        className={styles.pips}
        role="tablist"
        aria-label={t('stats.year.story.chaptersAria', { defaultValue: 'Story chapters' })}
      >
        {slides.map((slide, index) => {
          const done = index < current;
          const active = index === current;
          return (
            <button
              key={slide}
              type="button"
              role="tab"
              aria-selected={active}
              aria-label={t('stats.year.story.jumpToSlide', {
                defaultValue: 'Jump to {{label}}',
                label: SLIDE_MOODS[slide].label,
              })}
              title={SLIDE_MOODS[slide].label}
              className={`${styles.pip} ${done ? styles.pipDone : ''} ${active ? styles.pipActive : ''} ${
                active && autoPlay ? styles.pipAutoPlaying : ''
              }`}
              onClick={() => {
                setAutoPlay(false);
                setDirection(index < current ? 'prev' : 'next');
                setStep(index);
              }}
            >
              <span className={styles.pipFill} aria-hidden="true" />
            </button>
          );
        })}
      </div>

      <SoundtrackPill controller={soundtrack} />

      <div className={styles.topRightActions}>
        {Array.isArray(data?.hours) ? (
          <button
            type="button"
            className={`${styles.autoPlayButton} ${videoEnabled ? styles.videoToggleOn : ''}`}
            aria-pressed={videoEnabled}
            aria-label={
              videoEnabled
                ? t('stats.year.story.backdropsOffAria', {
                    defaultValue: 'Turn off music video backdrops',
                  })
                : t('stats.year.story.backdropsOnAria', {
                    defaultValue: 'Turn on music video backdrops',
                  })
            }
            onClick={() => setVideoEnabled((v) => !v)}
          >
            <span aria-hidden="true">🎬</span>
            <span>
              {videoEnabled
                ? t('stats.year.story.mvOn', { defaultValue: 'MVs On' })
                : t('stats.year.story.mvOff', { defaultValue: 'MVs Off' })}
            </span>
          </button>
        ) : null}
        {videoLive && videoAllowed && stageVideo ? (
          <button
            type="button"
            className={`${styles.autoPlayButton} ${videoSound ? styles.videoToggleOn : ''}`}
            aria-pressed={videoSound}
            aria-label={
              videoSound
                ? t('stats.year.story.mvMuteAria', { defaultValue: 'Mute the music video' })
                : t('stats.year.story.mvSoundAria', {
                    defaultValue: 'Play the music video with sound',
                  })
            }
            onClick={() => setVideoSound((v) => !v)}
          >
            <span aria-hidden="true">{videoSound ? '🔊' : '🔇'}</span>
            <span>
              {videoSound
                ? t('stats.year.story.mvSoundOn', { defaultValue: 'MV sound' })
                : t('stats.year.story.mvMuted', { defaultValue: 'MV muted' })}
            </span>
          </button>
        ) : null}
        {slides.length > 1 && current < slides.length - 1 ? (
          <button
            type="button"
            className={`${styles.autoPlayButton} ${autoPlay ? styles.autoPlayActive : ''}`}
            aria-pressed={autoPlay}
            aria-label={
              autoPlay
                ? t('stats.year.story.autoPlayPauseAria', { defaultValue: 'Pause story auto-play' })
                : t('stats.year.story.autoPlayAria', { defaultValue: 'Auto-play story' })
            }
            onClick={() => setAutoPlay((v) => !v)}
          >
            <span aria-hidden="true">{autoPlay ? '⏸' : '▶'}</span>
            <span>
              {autoPlay
                ? t('stats.year.story.autoPlaying', { defaultValue: 'Playing' })
                : t('stats.year.story.autoPlay', { defaultValue: 'Auto-play' })}
            </span>
          </button>
        ) : null}
        <button
          type="button"
          className={styles.close}
          onClick={onClose}
          aria-label={t('stats.year.story.closeAria', { defaultValue: 'Close your year' })}
        >
          ✕
        </button>
      </div>

      <div className={styles.stage} onTouchStart={onTouchStart} onTouchEnd={onTouchEnd}>
        {isPending ? (
          <div className={styles.loadingWrap}>
            <Spinner className={styles.storySpinner} size={36} tone="soft" />
            <p className={styles.quiet}>
              {t('stats.year.story.loading', { defaultValue: 'Reading your year…' })}
            </p>
          </div>
        ) : isError ? (
          <div className={styles.slide}>
            <p className={styles.quiet}>
              {error instanceof Error
                ? error.message
                : t('stats.year.story.loadError', { defaultValue: 'Could not read your year.' })}
            </p>
          </div>
        ) : (
          <div key={activeKind} className={styles.chapterTransition} data-dir={direction}>
            <YearSlide
              kind={activeKind}
              year={data}
              onNavigate={onClose}
              soundtrack={soundtrack}
              cardVideoArtist={videoAllowed ? (cardVideo?.artist ?? null) : null}
              onSelectCardVideo={(artist, title) => setCardVideo({ artist, title })}
              onStartAutoPlay={() => {
                setAutoPlay(true);
                next();
              }}
              onAdvanceNext={next}
            />
          </div>
        )}
      </div>

      {slides.includes('receipt') && activeKind !== 'receipt' && activeKind !== 'card' ? (
        <button
          type="button"
          className={styles.receiptPeekBtn}
          aria-label={t('stats.year.story.receiptPeekAria', {
            defaultValue: 'Open your listening receipt',
          })}
          title={t('stats.year.story.receiptPeekTitle', { defaultValue: 'View Listening Receipt' })}
          onClick={() => {
            setAutoPlay(false);
            setDirection('next');
            setStep(slides.indexOf('receipt'));
          }}
        >
          <span aria-hidden="true">🧾</span>
          <span>{t('stats.year.story.receiptPeek', { defaultValue: 'Receipt' })}</span>
        </button>
      ) : null}

      <div className={styles.controls}>
        <button
          type="button"
          className={styles.navButton}
          onClick={() => {
            setAutoPlay(false);
            previous();
          }}
          disabled={current === 0}
        >
          {t('stats.year.story.back', { defaultValue: 'Back' })}
        </button>
        <span className={styles.counter}>
          {current + 1} / {slides.length}
        </span>
        <button
          type="button"
          className={styles.navButton}
          onClick={() => {
            setAutoPlay(false);
            if (current === slides.length - 1) onClose();
            else next();
          }}
        >
          {current === slides.length - 1
            ? t('stats.year.story.done', { defaultValue: 'Done' })
            : t('stats.year.story.next', { defaultValue: 'Next' })}
        </button>
      </div>
    </div>,
    document.body,
  );
}

interface StageVideo {
  artist: string;
  title?: string | null;
}

/**
 * which music video plays behind a slide: the #1 artist's (with their most
 * played song when we know it), the #1 song's, or the trading card you
 * picked. every other slide has none, so text never sits on a video
 */
export function stageVideoFor(
  kind: YearSlideKind,
  year: YearInListening,
  cardVideo: StageVideo | null,
): StageVideo | null {
  if (kind === 'top-artist') {
    const top = year.top_artists?.[0];
    if (!top?.name) return null;
    const title =
      top.top_track ?? (year.top_tracks?.[0]?.artist === top.name ? year.top_tracks[0].name : null);
    return { artist: top.name, title };
  }
  if (kind === 'top-track') {
    const track = year.top_tracks?.[0];
    return track?.artist ? { artist: track.artist, title: track.name } : null;
  }
  if (kind === 'trading-cards') return cardVideo;
  return null;
}

/** The soundtrack's state, re-read whenever the controller changes. */
interface SoundtrackHandle {
  controller: StorySoundtrack;
  tracks: SoundtrackTrack[];
  /** bumps on every controller change, so readers re-render */
  version: number;
}

function audioElement(): HTMLAudioElement | null {
  return document.getElementById('audio-player') as HTMLAudioElement | null;
}

/**
 * The story plays the year's top songs you own, in full, through the app's
 * player. It starts by itself only when nothing else is playing; otherwise
 * the pill offers it. Closing the story fades it out.
 */
function useStorySoundtrack(enabled: boolean): SoundtrackHandle {
  const [controller] = useState(
    () =>
      new StorySoundtrack({
        play: (tracks, context) => window.playTrackList?.(tracks, context),
        audio: audioElement,
      }),
  );
  const [version, setVersion] = useState(0);
  const { data: tracks = [] } = useQuery({
    queryKey: ['stats', 'year', 'soundtrack'],
    queryFn: fetchYearSoundtrack,
    enabled,
    staleTime: 5 * 60 * 1000,
    retry: false,
  });

  useEffect(() => controller.subscribe(() => setVersion((v) => v + 1)), [controller]);

  useEffect(() => {
    if (!tracks.length || controller.state !== 'idle') return;
    if (shouldAutostart(audioElement())) void controller.start(tracks);
  }, [tracks, controller]);

  useEffect(
    () => () => {
      void controller.stop();
    },
    [controller],
  );

  return { controller, tracks, version };
}

function SoundtrackPill({ controller: handle }: { controller: SoundtrackHandle }) {
  const { t } = useTranslation();
  const { controller, tracks } = handle;
  if (!tracks.length) return null;
  const playing = controller.state === 'playing' || controller.state === 'starting';
  const track = controller.current ?? tracks[0];
  if (!playing) {
    return (
      <button
        type="button"
        className={styles.soundtrack}
        onClick={() => {
          // a held song plays inside the click (iOS); otherwise start over
          if (!controller.resumeFromClick()) void controller.start(tracks);
        }}
        aria-label={t('stats.year.story.playSoundtrackAria', {
          defaultValue: 'Play your soundtrack: {{title}}',
          title: track.title,
        })}
      >
        <span className={styles.soundtrackIcon} aria-hidden="true">
          ▶
        </span>
        <span className={styles.soundtrackText}>
          <span className={styles.soundtrackLabel}>
            {t('stats.year.story.playSoundtrack', { defaultValue: 'Play your soundtrack' })}
          </span>
          <span className={styles.soundtrackTitle}>{track.title}</span>
        </span>
      </button>
    );
  }
  return (
    <div
      className={styles.soundtrack}
      role="group"
      aria-label={t('stats.year.story.soundtrackAria', { defaultValue: 'Your soundtrack' })}
    >
      <span
        className={`${styles.soundtrackBars} ${controller.muted ? styles.soundtrackBarsMuted : ''}`}
        aria-hidden="true"
      >
        <i />
        <i />
        <i />
      </span>
      <span className={styles.soundtrackText}>
        <span className={styles.soundtrackLabel}>
          {t('stats.year.story.nowPlaying', { defaultValue: 'Now playing' })}
        </span>
        <span className={styles.soundtrackTitle}>
          {track.title}
          {track.artist ? ` · ${track.artist}` : ''}
        </span>
      </span>
      {controller.count > 1 ? (
        <button
          type="button"
          className={styles.soundtrackSkip}
          aria-label={t('stats.year.story.nextSoundtrackAria', {
            defaultValue: 'Next soundtrack song',
          })}
          title={t('stats.year.story.skipSoundtrackTitle', {
            defaultValue: 'Skip to next song in your year soundtrack',
          })}
          onClick={() => void controller.nextTrack()}
        >
          ⏭
        </button>
      ) : null}
      <button
        type="button"
        className={styles.soundtrackMute}
        aria-pressed={controller.muted}
        aria-label={
          controller.muted
            ? t('stats.year.story.unmuteSoundtrackAria', { defaultValue: 'Unmute your soundtrack' })
            : t('stats.year.story.muteSoundtrackAria', { defaultValue: 'Mute your soundtrack' })
        }
        onClick={() => controller.setMuted(!controller.muted)}
      >
        {controller.muted
          ? t('stats.year.story.unmute', { defaultValue: 'Unmute' })
          : t('stats.year.story.mute', { defaultValue: 'Mute' })}
      </button>
    </div>
  );
}

/**
 * A number that counts up to its value once, when its slide arrives.
 *
 * rAF rather than a CSS transition because the thing being animated is the
 * TEXT, not a style. Honours reduce-motion by landing on the value
 * immediately — see `prefersReducedMotion` for why that is not optional.
 */
function useCountUp(target: number): number {
  const [value, setValue] = useState(() => (prefersReducedMotion() ? target : 0));

  useEffect(() => {
    if (prefersReducedMotion()) {
      setValue(target);
      return;
    }
    const duration = countUpDuration(target);
    if (duration <= 0) {
      setValue(target);
      return;
    }
    let frame = 0;
    // The clock is taken from the FIRST rAF timestamp, not from
    // performance.now(). The two are not guaranteed to share a time origin,
    // and where they do not, `elapsed` comes out negative and the number sits
    // at zero forever — an animation that silently never finishes.
    let start: number | null = null;
    const tick = (now: number) => {
      if (start === null) start = now;
      const elapsed = now - start;
      setValue(countUpValue(target, elapsed, duration));
      if (elapsed < duration) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [target]);

  return value;
}

function CountUp({ value, className }: { value: number; className?: string }) {
  const shown = useCountUp(value);
  // aria-label carries the FINAL value so a screen reader is not read a
  // number that is still moving.
  return (
    <span className={className} aria-label={value.toLocaleString(dateLocale())}>
      {shown.toLocaleString(dateLocale())}
    </span>
  );
}

/** Wraps a list item so it fades in behind the ones before it. */
function Reveal({
  index,
  className,
  children,
}: {
  index: number;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div
      className={`${styles.reveal} ${className ?? ''}`}
      style={{ animationDelay: `${staggerDelay(index)}ms` }}
    >
      {children}
    </div>
  );
}

/**
 * Artwork, or a shape that holds the same space.
 *
 * A missing image must never collapse a row — half the point of these slides
 * is the rhythm of the grid, and a library with patchy art would otherwise
 * render as ragged holes. The fallback carries the first letter so a row is
 * still identifiable at a glance.
 */
function Art({ src, name, className }: { src?: string | null; name: string; className: string }) {
  const [failed, setFailed] = useState(false);
  if (!src || failed) {
    return (
      <div className={`${className} ${styles.artFallback}`} aria-hidden="true">
        {(name || '?').charAt(0).toUpperCase()}
      </div>
    );
  }
  return (
    <img className={className} src={src} alt="" loading="lazy" onError={() => setFailed(true)} />
  );
}

/** An artist name that clicks through, when we resolved an id for them. */
function ArtistLink({
  id,
  children,
  className,
  onNavigate,
}: {
  id?: string | number | null;
  children: React.ReactNode;
  className?: string;
  onNavigate: () => void;
}) {
  if (id == null || id === '') {
    return <span className={className}>{children}</span>;
  }
  return (
    <Link
      to="/library"
      search={{ artist: Number(id), view: 'discovery', immersive: true }}
      className={className}
      // The story is an overlay over /stats. Navigating away has to drop the
      // ?story=year param too, or coming Back lands the reader in the middle
      // of a story they had already left.
      onClick={onNavigate}
    >
      {children}
    </Link>
  );
}

function YearSlide({
  kind,
  year,
  onNavigate,
  soundtrack,
  onStartAutoPlay,
  onAdvanceNext,
  cardVideoArtist,
  onSelectCardVideo,
}: {
  kind: YearSlideKind;
  year: YearInListening | undefined;
  onNavigate: () => void;
  soundtrack?: SoundtrackHandle;
  onStartAutoPlay?: () => void;
  onAdvanceNext?: () => void;
  cardVideoArtist?: string | null;
  onSelectCardVideo?: (artist: string, title?: string | null) => void;
}) {
  const { t } = useTranslation();
  if (!year) return null;
  const playsText = (plays: number) =>
    t('stats.year.story.playsFormatted', {
      count: plays,
      formatted: plays.toLocaleString(dateLocale()),
      defaultValue: '{{formatted}} plays',
    });

  switch (kind) {
    case 'opening': {
      const yrWatermark = (year.period.end ?? '').slice(0, 4) || '';
      return (
        <div className={styles.slide}>
          {yrWatermark ? (
            <span className={styles.yearWatermark} aria-hidden="true">
              {yrWatermark}
            </span>
          ) : null}
          <p className={styles.kicker}>{year.period.label}</p>
          <h2 className={styles.hero}>
            {t('stats.year.story.heroTitle', { defaultValue: 'Your Year in Listening' })}
          </h2>
          {year.has_data && year.totals.plays > 0 ? (
            <>
              <p className={styles.lede}>
                {t('stats.year.story.openingLede', {
                  defaultValue: "Twelve months, one story. Let's go.",
                })}
              </p>
              <OpeningCollage year={year} />
              <div className={styles.openingStatsStrip} aria-hidden="true">
                <span>{playsText(year.totals.plays)}</span>
                <span>
                  {t('stats.year.story.artistsFormatted', {
                    count: year.totals.artists,
                    formatted: year.totals.artists.toLocaleString(dateLocale()),
                    defaultValue: '{{formatted}} artists',
                  })}
                </span>
                <span>
                  {t('stats.year.story.daysFormatted', {
                    count: year.totals.active_days,
                    formatted: year.totals.active_days.toLocaleString(dateLocale()),
                    defaultValue: '{{formatted}} days',
                  })}
                </span>
              </div>
              {onStartAutoPlay ? (
                <div className={styles.openingCtaWrap}>
                  <button type="button" className={styles.openingPlayCta} onClick={onStartAutoPlay}>
                    <span aria-hidden="true">▶</span>{' '}
                    {t('stats.year.story.playStory', { defaultValue: 'Play your story' })}
                  </button>
                </div>
              ) : null}
            </>
          ) : (
            <p className={styles.lede}>
              {t('stats.year.story.emptyYear', {
                defaultValue:
                  'Nothing played in this window yet — once SoulSync has some listening history, your year shows up here.',
              })}
            </p>
          )}
        </div>
      );
    }

    case 'totals': {
      const comparison = describeTimeComparison(year.totals.minutes);
      const dayPct = Math.min(100, Math.round((year.totals.active_days / 365) * 100));
      const ringDash = 2 * Math.PI * 22;
      return (
        <div className={styles.slide}>
          <p className={styles.kicker}>
            {t('stats.year.story.totalsKicker', { defaultValue: 'You listened' })}
          </p>
          <div className={styles.editorialVolumeHero}>
            <h2 className={`${styles.hero} ${styles.editorialHeroNumber}`}>
              <CountUp value={year.totals.plays} />
            </h2>
            <p className={styles.lede}>
              {t('stats.year.story.totalsTimesUnit', {
                count: year.totals.plays,
                defaultValue: 'times',
              })}
            </p>
          </div>
          <div className={styles.factRow}>
            <Reveal index={1}>
              <TiltGlassCard className={styles.factGlassCard} intensity={11}>
                <Fact
                  value={describeListeningTime(year.totals.minutes)}
                  label={t('stats.year.story.factOfMusic', { defaultValue: 'of music' })}
                />
              </TiltGlassCard>
            </Reveal>
            <Reveal index={2}>
              <TiltGlassCard className={styles.factGlassCard} intensity={11}>
                <Fact
                  value={year.totals.artists.toLocaleString(dateLocale())}
                  label={t('stats.year.story.factArtists', { defaultValue: 'artists' })}
                />
              </TiltGlassCard>
            </Reveal>
            <Reveal index={3}>
              <TiltGlassCard className={styles.factGlassCard} intensity={11}>
                <div className={styles.activeDaysGauge}>
                  <svg viewBox="0 0 56 56" className={styles.gaugeSvg} aria-hidden="true">
                    <circle cx="28" cy="28" r="22" className={styles.gaugeTrack} />
                    <circle
                      cx="28"
                      cy="28"
                      r="22"
                      className={styles.gaugeFill}
                      strokeDasharray={ringDash}
                      strokeDashoffset={ringDash * (1 - dayPct / 100)}
                    />
                  </svg>
                  <Fact
                    value={year.totals.active_days.toLocaleString(dateLocale())}
                    label={t('stats.year.story.factDaysWithMusic', {
                      defaultValue: 'days with music',
                    })}
                  />
                </div>
              </TiltGlassCard>
            </Reveal>
          </div>
          {comparison ? <p className={styles.glassCallout}>{comparison}</p> : null}
        </div>
      );
    }

    case 'months':
      return <MonthsSlide year={year} />;

    case 'artist-sprint':
      return <ArtistSprintSlide year={year} />;

    case 'top-artist': {
      const top = year.top_artists[0];
      const share = year.totals.plays > 0 ? Math.round((top.plays / year.totals.plays) * 100) : 0;
      const topTrackMatch =
        top.top_track ??
        (year.top_tracks?.[0]?.artist === top.name ? year.top_tracks[0].name : null);
      return (
        <div className={styles.slide}>
          <p className={styles.kicker}>
            {t('stats.year.story.topArtistKicker', { defaultValue: 'Your number one' })}
          </p>
          <div className={styles.headlinerShowcase}>
            <TiltGlassCard className={styles.headlinerCard} intensity={8}>
              <span className={styles.spotlightCone} aria-hidden="true" />
              <span className={styles.stageBadge}>
                {t('stats.year.story.topArtistBadge', { defaultValue: '👑 #1 ARTIST OF THE YEAR' })}
              </span>
              <div className={styles.spotlightAura}>
                <span className={styles.spotlightRing} aria-hidden="true" />
                <Art src={top.image_url} name={top.name} className={styles.heroPortrait} />
              </div>
              <h2 className={styles.hero}>
                <ArtistLink id={top.id} className={styles.heroLink} onNavigate={onNavigate}>
                  {top.name}
                </ArtistLink>
              </h2>
              <p className={styles.lede}>
                <CountUp value={top.plays} />{' '}
                {t('stats.year.story.playsUnit', {
                  count: top.plays,
                  defaultValue: 'plays',
                })}
                {share >= 5 ? (
                  <span className={styles.inlineBadge}>
                    {t('stats.year.story.shareOfYear', {
                      defaultValue: '{{percent}}% of your year',
                      percent: share,
                    })}
                  </span>
                ) : null}
              </p>
              {top.months_on_top > 0 ? (
                <p className={styles.footnote}>
                  {t('stats.year.story.topArtistMonthsNote', {
                    defaultValue: 'Top artist in {{monthsOnTop}} of your {{totalMonths}} months.',
                    monthsOnTop: top.months_on_top,
                    totalMonths: year.period.months,
                  })}
                </p>
              ) : null}
            </TiltGlassCard>
          </div>
        </div>
      );
    }

    case 'artist-countdown': {
      const artists = year.top_artists.slice(0, 5);
      const podiumOrder = artists.length >= 3 ? [artists[1], artists[0], artists[2]] : [];
      const runners = artists.length >= 3 ? artists.slice(3) : artists;
      const maxPlays = Math.max(1, artists[0]?.plays ?? 1);
      return (
        <div className={styles.slide}>
          <p className={styles.kicker}>
            {t('stats.year.story.topArtistsKicker', { defaultValue: 'Your top artists' })}
          </p>
          {podiumOrder.length === 3 ? (
            <div
              className={styles.podiumStage}
              aria-label={t('stats.year.story.podiumAria', { defaultValue: 'Top 3 artist podium' })}
            >
              {podiumOrder.map((artist, slot) => {
                const rank = slot === 1 ? 1 : slot === 0 ? 2 : 3;
                return (
                  <TiltGlassCard
                    key={artist.name}
                    className={`${styles.podiumPedestal} ${
                      rank === 1
                        ? styles.podiumFirst
                        : rank === 2
                          ? styles.podiumSecond
                          : styles.podiumThird
                    }`}
                    intensity={10}
                  >
                    <span className={styles.podiumMedal}>{rank === 1 ? '👑 #1' : `#${rank}`}</span>
                    <Art src={artist.image_url} name={artist.name} className={styles.podiumArt} />
                    <strong className={styles.podiumName}>
                      <ArtistLink id={artist.id} className={styles.rowLink} onNavigate={onNavigate}>
                        {artist.name}
                      </ArtistLink>
                    </strong>
                    <span className={styles.podiumPlays}>{playsText(artist.plays)}</span>
                  </TiltGlassCard>
                );
              })}
            </div>
          ) : null}
          {runners.length ? (
            <div className={styles.leaderboardShell}>
              <ol className={styles.countdown}>
                {runners.map((artist, idx) => {
                  const rank = podiumOrder.length === 3 ? idx + 4 : idx + 1;
                  return (
                    <li
                      key={artist.name}
                      className={`${styles.countdownRow} ${styles.reveal}`}
                      style={{
                        animationDelay: `${staggerDelay(idx, 80)}ms`,
                        ['--row-fill' as string]: `${Math.max(10, Math.round((artist.plays / maxPlays) * 100))}%`,
                      }}
                    >
                      <span className={styles.countdownBarBg} aria-hidden="true" />
                      <span className={styles.countdownRank}>{rank}</span>
                      <Art
                        src={artist.image_url}
                        name={artist.name}
                        className={styles.countdownArt}
                      />
                      <span className={styles.countdownName}>
                        <ArtistLink
                          id={artist.id}
                          className={styles.rowLink}
                          onNavigate={onNavigate}
                        >
                          {artist.name}
                        </ArtistLink>
                      </span>
                      <span className={styles.countdownPlays}>
                        {artist.plays.toLocaleString(dateLocale())}
                      </span>
                    </li>
                  );
                })}
              </ol>
            </div>
          ) : null}
        </div>
      );
    }

    case 'top-albums':
      return (
        <div className={styles.slide}>
          <p className={styles.kicker}>
            {t('stats.year.story.albumsKicker', { defaultValue: 'The albums you lived in' })}
          </p>
          <div className={styles.albumGrid}>
            {year.top_albums.slice(0, 4).map((album, index) => (
              <AlbumCard key={`${album.name}-${album.artist ?? ''}`} album={album} index={index} />
            ))}
          </div>
          <p className={styles.footnote}>
            {t('stats.year.story.albumsNote', { defaultValue: 'Click an album to play it.' })}
          </p>
        </div>
      );

    case 'top-track': {
      const track = year.top_tracks[0];
      const first = formatStoryDate(track.first_played);
      const last = formatStoryDate(track.last_played);
      const spinning = soundtrack?.controller.state === 'playing' && !soundtrack.controller.muted;
      return (
        <div className={styles.slide}>
          <p className={styles.kicker}>
            {t('stats.year.story.topTrackKicker', { defaultValue: 'On repeat' })}
          </p>
          <div className={styles.headlinerShowcase}>
            <TiltGlassCard className={styles.headlinerCard} intensity={8}>
              <span className={styles.stageBadge}>
                {t('stats.year.story.topTrackBadge', { defaultValue: '♪ #1 TRACK OF THE YEAR' })}
              </span>
              <div className={`${styles.vinylStage} ${spinning ? styles.vinylSpinning : ''}`}>
                <span className={styles.vinylDisc} aria-hidden="true">
                  <span className={styles.vinylGrooves} />
                </span>
                <span className={styles.vinylTonearm} aria-hidden="true" />
                <Art src={track.image_url} name={track.name} className={styles.heroSquare} />
                <span className={styles.vinylSpindle} aria-hidden="true" />
              </div>
              <h2 className={styles.heroSmall}>{track.name}</h2>
              {track.artist ? (
                <p className={styles.lede}>
                  <ArtistLink
                    id={track.artist_id}
                    className={styles.rowLink}
                    onNavigate={onNavigate}
                  >
                    {track.artist}
                  </ArtistLink>
                </p>
              ) : null}
              <p className={styles.footnote}>
                {playsText(track.plays)}
                {first && last && first !== last
                  ? t('stats.year.story.topTrackFirstLast', {
                      defaultValue: ' — first on {{first}}, most recently {{last}}',
                      first,
                      last,
                    })
                  : ''}
                {first && last && first === last
                  ? t('stats.year.story.topTrackAllOn', {
                      defaultValue: ' — all on {{first}}',
                      first,
                    })
                  : ''}
              </p>
            </TiltGlassCard>
          </div>
        </div>
      );
    }

    case 'song-countdown': {
      const tracks = year.top_tracks.slice(0, 5);
      const maxPlays = Math.max(1, tracks[0]?.plays ?? 1);
      return (
        <div className={styles.slide}>
          <p className={styles.kicker}>
            {t('stats.year.story.topSongsKicker', { defaultValue: 'Your top songs' })}
          </p>
          <div className={styles.mixtapeShell}>
            <div className={styles.mixtapeHeader} aria-hidden="true">
              <span>
                {t('stats.year.story.mixtapeSideA', { defaultValue: 'SIDE A · TOP 5 ANTHEMS' })}
              </span>
              <span>{t('stats.year.story.mixtapeBrand', { defaultValue: 'HI-FI CHROME' })}</span>
            </div>
            <ol className={styles.countdown}>
              {tracks.map((track, index) => (
                <li
                  key={`${track.name}-${track.artist ?? ''}-${index}`}
                  className={`${styles.countdownRow} ${styles.reveal}`}
                  style={{
                    animationDelay: `${staggerDelay(index, 80)}ms`,
                    ['--row-fill' as string]: `${Math.max(10, Math.round((track.plays / maxPlays) * 100))}%`,
                  }}
                >
                  <span className={styles.countdownBarBg} aria-hidden="true" />
                  <span
                    className={`${styles.countdownRank} ${index === 0 ? styles.countdownRankTop : ''}`}
                  >
                    {index === 0 ? '♫' : index + 1}
                  </span>
                  <Art
                    src={track.image_url}
                    name={track.name}
                    className={styles.countdownSquareArt}
                  />
                  <span className={styles.songRowMeta}>
                    <span className={styles.countdownName}>{track.name}</span>
                    {track.artist ? (
                      <span className={styles.songRowArtist}>
                        <ArtistLink
                          id={track.artist_id}
                          className={styles.rowLink}
                          onNavigate={onNavigate}
                        >
                          {track.artist}
                        </ArtistLink>
                      </span>
                    ) : null}
                  </span>
                  <span className={styles.countdownPlays}>
                    {track.plays.toLocaleString(dateLocale())}
                  </span>
                </li>
              ))}
            </ol>
          </div>
        </div>
      );
    }

    case 'top-genre': {
      const [top, ...rest] = year.top_genres ?? [];
      const allGenres = [top, ...rest].slice(0, 5);
      return (
        <div className={styles.slide}>
          <p className={styles.kicker}>
            {t('stats.year.story.genreKicker', { defaultValue: 'Your sound' })}
          </p>
          <TiltGlassCard className={styles.spectrumShell} intensity={6}>
            <span className={styles.stageBadge}>
              {t('stats.year.story.dominantGenreBadge', {
                defaultValue: 'DOMINANT GENRE · {{share}}',
                share: sharePercent(top.share),
              })}
            </span>
            <h2 className={`${styles.hero} ${styles.genreHero}`}>{top.genre}</h2>
            <p className={styles.lede}>
              {t('stats.year.story.genreShareLede', {
                defaultValue: '{{share}} of what you played',
                share: sharePercent(top.share),
              })}
            </p>
            {allGenres.length > 1 ? (
              <div className={styles.genreOrbs} aria-hidden="true">
                {allGenres.map((g, idx) => {
                  const rel = Math.max(0.42, g.share / top.share);
                  const size = Math.round(62 + rel * 58);
                  return (
                    <span
                      key={g.genre}
                      className={`${styles.genreOrb}${idx === 0 ? ` ${styles.genreOrbMain}` : ''}`}
                      style={{
                        width: `${size}px`,
                        height: `${size}px`,
                        animationDelay: `${idx * 180}ms`,
                      }}
                    >
                      <b>{sharePercent(g.share)}</b>
                      <small>{g.genre}</small>
                    </span>
                  );
                })}
              </div>
            ) : null}
            {rest.length ? (
              <div className={styles.genreBars}>
                {allGenres.map((g, index) => (
                  <Reveal key={g.genre} index={index} className={styles.genreRow}>
                    <span className={styles.genreName}>{g.genre}</span>
                    <span className={styles.genreTrack}>
                      <span
                        className={styles.genreFill}
                        style={{ ['--genre-share' as string]: `${(g.share / top.share) * 100}%` }}
                      />
                    </span>
                    <span className={styles.genreShare}>{sharePercent(g.share)}</span>
                  </Reveal>
                ))}
              </div>
            ) : null}
          </TiltGlassCard>
          <p className={styles.footnote}>
            {t('stats.year.story.genreNote', {
              defaultValue: 'From the genres your library knows for the artists you played.',
            })}
          </p>
        </div>
      );
    }

    case 'streak': {
      const streak = year.streak!;
      const from = formatStoryDate(streak.start);
      const to = formatStoryDate(streak.end);
      const sparks = Math.min(14, Math.max(4, streak.days));
      return (
        <div className={styles.slide}>
          <p className={styles.kicker}>
            {t('stats.year.story.streakKicker', { defaultValue: 'Your longest streak' })}
          </p>
          <TiltGlassCard className={styles.emblemShowcaseCard} intensity={9}>
            <div className={styles.flameCrest} aria-hidden="true">
              <span className={styles.flamePulseRing} />
              <svg viewBox="0 0 64 64" className={styles.crestSvg}>
                <path
                  d="M33 8c5 10 15 15 15 28a16 16 0 1 1-32 0c0-8 4-14 9-19 0 6 3 8 6 8-1-7 0-12 2-17Z"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="3"
                  strokeLinejoin="round"
                />
              </svg>
            </div>
            <h2 className={styles.hero}>
              <CountUp value={streak.days} />
            </h2>
            <p className={styles.lede}>
              {t('stats.year.story.streakUnit', {
                count: streak.days,
                defaultValue: 'days in a row with music',
              })}
            </p>
            <div className={styles.streakChain} aria-hidden="true">
              {Array.from({ length: sparks }, (_, i) => (
                <span
                  key={i}
                  className={styles.streakSpark}
                  style={{ animationDelay: `${i * 75}ms` }}
                />
              ))}
            </div>
            {from && to ? (
              <p className={styles.glassCallout}>
                {t('stats.year.story.streakRange', {
                  defaultValue: 'From {{from}} to {{to}}.',
                  from,
                  to,
                })}
              </p>
            ) : null}
          </TiltGlassCard>
        </div>
      );
    }

    case 'busiest-day': {
      const day = formatStoryDate(year.peak_day.date);
      const isoMatch = /^(\d{4})-(\d{2})-(\d{2})/.exec(year.peak_day.date ?? '');
      const calMonth = isoMatch
        ? new Date(Number(isoMatch[1]), Number(isoMatch[2]) - 1, Number(isoMatch[3]))
            .toLocaleDateString(dateLocale(), { month: 'short' })
            .toUpperCase()
        : null;
      const calDay = isoMatch ? Number(isoMatch[3]) : null;
      return (
        <div className={styles.slide}>
          <p className={styles.kicker}>
            {t('stats.year.story.busiestDayKicker', { defaultValue: 'Your biggest day' })}
          </p>
          <TiltGlassCard className={styles.emblemShowcaseCard} intensity={9}>
            {calMonth && calDay ? (
              <div className={styles.calendarTearOff} aria-hidden="true">
                <span className={styles.tearOffMonth}>{calMonth}</span>
                <strong className={styles.tearOffDay}>{calDay}</strong>
              </div>
            ) : (
              <span className={styles.stageBadge}>
                {t('stats.year.story.peakSessionBadge', {
                  defaultValue: '★ PEAK LISTENING SESSION',
                })}
              </span>
            )}
            <h2 className={styles.heroSmall}>{day}</h2>
            <p className={styles.lede}>
              <CountUp value={year.peak_day.plays} />{' '}
              {t('stats.year.story.playsUnit', {
                count: year.peak_day.plays,
                defaultValue: 'plays',
              })}
              {year.peak_day.minutes ? ` · ${describeListeningTime(year.peak_day.minutes)}` : ''}
            </p>
            {year.peak_day.top_artist ? (
              <p className={styles.glassCallout}>
                {t('stats.year.story.mostlyArtist', {
                  defaultValue: 'Mostly {{artist}}.',
                  artist: year.peak_day.top_artist,
                })}
              </p>
            ) : null}
          </TiltGlassCard>
        </div>
      );
    }

    case 'calendar':
      return <CalendarSlide year={year} />;

    case 'discoveries':
      return (
        <div className={styles.slide}>
          <p className={styles.kicker}>
            {t('stats.year.story.discoveriesKicker', { defaultValue: 'You found them this year' })}
          </p>
          <div className={styles.discoveryGrid}>
            {year.discoveries.slice(0, 8).map((discovery) => (
              <TiltGlassCard key={discovery.name} className={styles.discoveryTilt} intensity={12}>
                <ArtistLink
                  id={discovery.id}
                  className={styles.discoveryCard}
                  onNavigate={onNavigate}
                >
                  <span className={styles.discoveryNewPill}>
                    {t('stats.year.story.discoveryNewPill', { defaultValue: 'NEW' })}
                  </span>
                  <Art
                    src={discovery.image_url}
                    name={discovery.name}
                    className={styles.discoveryArt}
                  />
                  <span className={styles.discoveryName}>{discovery.name}</span>
                  <span className={styles.discoveryPlays}>{playsText(discovery.plays)}</span>
                </ArtistLink>
              </TiltGlassCard>
            ))}
          </div>
          <p className={styles.footnote}>
            {t('stats.year.story.discoveriesNote', {
              defaultValue:
                'Artists whose very first play in your history landed inside this year.',
            })}
          </p>
        </div>
      );

    case 'when': {
      if (Array.isArray(year.hours) && year.hours.some((n) => n > 0)) {
        return <SoundClockSlide year={year} />;
      }
      // with its own slide, the busiest day isn't said twice
      const day = Array.isArray(year.days) ? null : formatStoryDate(year.peak_day.date);
      const hour = formatHour(year.top_hour.hour);
      return (
        <div className={styles.slide}>
          <p className={styles.kicker}>
            {t('stats.year.story.whenKicker', { defaultValue: 'When you listened' })}
          </p>
          {day ? (
            <>
              <h2 className={styles.heroSmall}>{day}</h2>
              <p className={styles.lede}>
                {t('stats.year.story.biggestDayLede', {
                  count: year.peak_day.plays,
                  formatted: year.peak_day.plays.toLocaleString(dateLocale()),
                  defaultValue: 'your biggest day — {{formatted}} plays',
                })}
              </p>
            </>
          ) : null}
          {hour && day ? (
            <p className={styles.footnote}>
              {t('stats.year.story.topHourWithDayNote', {
                defaultValue: 'More than any other hour, you pressed play around {{hour}}.',
                hour,
              })}
            </p>
          ) : hour ? (
            <>
              <h2 className={styles.heroSmall}>
                {t('stats.year.story.aroundHour', { defaultValue: 'Around {{hour}}', hour })}
              </h2>
              <p className={styles.lede}>
                {t('stats.year.story.topHourLede', {
                  defaultValue: "More than any other hour, that's when you pressed play.",
                })}
              </p>
            </>
          ) : null}
        </div>
      );
    }

    case 'trading-cards':
      return (
        <TradingCardsSlide
          year={year}
          activeVideoArtist={cardVideoArtist ?? null}
          onSelectVideo={(artist, title) => onSelectCardVideo?.(artist, title)}
        />
      );

    case 'song-quiz':
      return <SongQuizSlide year={year} onRevealNext={() => onAdvanceNext?.()} />;

    case 'listening-age':
      return <ListeningAgeSlide year={year} />;

    case 'listening-place':
      return <ListeningPlaceSlide year={year} />;

    case 'sound-status':
      return <SoundStatusSlide year={year} />;

    case 'year-book':
      return <YearBookSlide year={year} />;

    case 'persona':
      return <PersonaSlide year={year} />;

    case 'receipt':
      return <ReceiptSlide year={year} />;

    case 'card':
      return <YearCard year={year} soundtrack={soundtrack} />;

    default:
      return null;
  }
}

/** Interactive Month-by-Month equalizer skyline + Seasonal Eras strip. */
function MonthsSlide({ year }: { year: YearInListening }) {
  const { t } = useTranslation();
  const peak = peakMonthPlays(year);
  const busiest = useMemo(
    () => year.months.reduce((best, m) => (m.plays > best.plays ? m : best)),
    [year.months],
  );
  const seasons = useMemo(() => summarizeSeasons(year.months), [year.months]);
  const [selectedMonth, setSelectedMonth] = useState<string | null>(null);
  const spotlight =
    year.months.find((m) => m.month === selectedMonth) ?? (busiest.plays > 0 ? busiest : null);

  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>
        {t('stats.year.story.monthsKicker', { defaultValue: 'Month by month' })}
      </p>
      <div className={styles.monthConsole}>
        <div className={styles.monthStrip}>
          {year.months.map((month, index) => {
            const isPeak = month.plays === peak && peak > 0;
            const isSelected = spotlight?.month === month.month;
            return (
              <button
                key={month.month}
                type="button"
                className={`${styles.monthColumn} ${isSelected ? styles.monthColumnActive : ''}`}
                onMouseEnter={() => setSelectedMonth(month.month)}
                onFocus={() => setSelectedMonth(month.month)}
                onClick={() => setSelectedMonth(month.month)}
                aria-label={
                  month.plays > 0
                    ? `${t('stats.year.story.monthPlays', {
                        count: month.plays,
                        formatted: month.plays.toLocaleString(dateLocale()),
                        label: month.label,
                        defaultValue: '{{label}}: {{formatted}} plays',
                      })}${month.top_artist ? t('stats.year.story.monthLedBy', { defaultValue: ', led by {{artist}}', artist: month.top_artist }) : ''}`
                    : t('stats.year.story.monthEmpty', {
                        defaultValue: '{{label}}: nothing played',
                        label: month.label,
                      })
                }
              >
                <div className={styles.monthBarTrack}>
                  <div
                    className={`${styles.monthBar} ${isPeak ? styles.monthBarPeak : ''}`}
                    style={{
                      ['--bar-height' as string]: `${monthBarHeight(month.plays, peak) * 100}%`,
                      animationDelay: `${staggerDelay(index, 45, 480)}ms`,
                    }}
                    title={
                      month.plays > 0
                        ? `${t('stats.year.story.monthPlays', {
                            count: month.plays,
                            formatted: month.plays.toLocaleString(dateLocale()),
                            label: month.label,
                            defaultValue: '{{label}}: {{formatted}} plays',
                          })}${month.top_artist ? t('stats.year.story.monthArtistDot', { defaultValue: ' · {{artist}}', artist: month.top_artist }) : ''}`
                        : t('stats.year.story.monthEmpty', {
                            defaultValue: '{{label}}: nothing played',
                            label: month.label,
                          })
                    }
                  />
                </div>
                <span className={styles.monthLabel}>{month.label.split(' ')[0]}</span>
              </button>
            );
          })}
        </div>
      </div>
      {spotlight && spotlight.plays > 0 ? (
        <p className={styles.lede}>
          {spotlight.month === busiest.month
            ? t('stats.year.story.loudestMonth', {
                defaultValue: '{{label}} was your loudest month',
                label: spotlight.label,
              })
            : t('stats.year.story.monthPlays', {
                count: spotlight.plays,
                formatted: spotlight.plays.toLocaleString(dateLocale()),
                label: spotlight.label,
                defaultValue: '{{label}}: {{formatted}} plays',
              })}
          {spotlight.top_artist
            ? t('stats.year.story.monthLedBy', {
                defaultValue: ', led by {{artist}}',
                artist: spotlight.top_artist,
              })
            : ''}
          {'.'}
        </p>
      ) : null}
      {seasons.length >= 2 ? (
        <div className={styles.seasonRow}>
          {seasons.map((s) => (
            <TiltGlassCard key={s.key} className={styles.seasonChip} intensity={10}>
              <span className={styles.seasonLabel}>{s.label}</span>
              <strong className={styles.seasonArtist}>
                {s.topArtist ??
                  t('stats.year.story.playsCount', {
                    count: s.plays,
                    defaultValue: '{{count}} plays',
                  })}
              </strong>
            </TiltGlassCard>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/** Every day of the year, one square each, darker the more you played. */
function CalendarSlide({ year }: { year: YearInListening }) {
  const { t } = useTranslation();
  const cal = useMemo(
    () => buildCalendar(year.days ?? [], year.period.start, year.period.end),
    [year],
  );
  const [hovered, setHovered] = useState<{ date: string; plays: number } | null>(null);
  const weekdayFormat = new Intl.DateTimeFormat(dateLocale() ?? 'en-US', {
    weekday: 'short',
    timeZone: 'UTC',
  });
  // Only every other row is named, as before: Mon, Wed, Fri.
  const weekdayLabels = Array.from({ length: 7 }, (_, i) =>
    i === 0 || i === 2 || i === 4 ? weekdayFormat.format(new Date(Date.UTC(2024, 0, 1 + i))) : '',
  );
  const playsText = (plays: number) =>
    t('stats.year.story.playsFormatted', {
      count: plays,
      formatted: plays.toLocaleString(dateLocale()),
      defaultValue: '{{formatted}} plays',
    });
  const dayTitle = (date: string, detail: string) =>
    t('stats.year.story.dayTitle', {
      defaultValue: '{{date}}: {{detail}}',
      date: formatStoryDate(date),
      detail,
    });
  return (
    <div className={styles.slide}>
      <p className={styles.kicker}>
        {t('stats.year.story.calendarKicker', { defaultValue: 'Every day of it' })}
      </p>
      <h2 className={styles.heroSmall}>
        <CountUp value={year.totals.active_days} />{' '}
        {t('stats.year.story.daysWithMusicUnit', {
          count: year.totals.active_days,
          defaultValue: 'days with music',
        })}
      </h2>
      <div className={styles.calendarScroll} style={{ ['--weeks' as string]: cal.weeks.length }}>
        <div
          className={styles.calendar}
          role="img"
          aria-label={t('stats.year.story.calendarAria', {
            count: year.totals.active_days,
            defaultValue: 'A calendar of your year: {{count}} days with music',
          })}
        >
          <div className={styles.calendarMonths} aria-hidden="true">
            {cal.months.map((m) => (
              <span key={`${m.week}-${m.label}`} style={{ gridColumnStart: m.week + 2 }}>
                {m.label}
              </span>
            ))}
          </div>
          <div className={styles.calendarDays} aria-hidden="true">
            {weekdayLabels.map((d, i) => (
              <span key={i}>{d}</span>
            ))}
          </div>
          {cal.weeks.map((week, wi) => (
            <div
              key={wi}
              className={styles.calendarWeek}
              style={{ animationDelay: `${wi * 12}ms` }}
            >
              {week.map((cell) => (
                <span
                  key={cell.date}
                  className={`${styles.calendarCell} ${cell.inYear ? '' : styles.calendarOut}`}
                  data-level={cell.level}
                  onMouseEnter={() => {
                    if (cell.inYear) setHovered({ date: cell.date, plays: cell.plays });
                  }}
                  onMouseLeave={() => setHovered(null)}
                  title={
                    cell.inYear
                      ? dayTitle(
                          cell.date,
                          cell.plays
                            ? playsText(cell.plays)
                            : t('stats.year.story.nothingPlayed', {
                                defaultValue: 'nothing played',
                              }),
                        )
                      : undefined
                  }
                />
              ))}
            </div>
          ))}
        </div>
      </div>
      <div className={styles.calendarReadout} aria-live="polite">
        {hovered
          ? dayTitle(
              hovered.date,
              hovered.plays
                ? playsText(hovered.plays)
                : t('stats.year.story.quietDay', { defaultValue: 'quiet day' }),
            )
          : t('stats.year.story.calendarReadoutHint', {
              defaultValue: 'Hover any square to inspect that day',
            })}
      </div>
      <div className={styles.calendarLegend} aria-hidden="true">
        <span>{t('stats.year.story.legendLess', { defaultValue: 'Less' })}</span>
        {[0, 1, 2, 3, 4].map((l) => (
          <span key={l} className={styles.calendarCell} data-level={l} />
        ))}
        <span>{t('stats.year.story.legendMore', { defaultValue: 'More' })}</span>
      </div>
    </div>
  );
}

/** "Save your year as a playlist": the top 50 or 100 into "Your <year>". */
function SaveYearPlaylist() {
  const { t } = useTranslation();
  const [size, setSize] = useState<50 | 100>(50);
  const [status, setStatus] = useState<'idle' | 'working' | 'error'>('idle');
  const [saved, setSaved] = useState<{ name: string; count: number } | null>(null);
  const save = async () => {
    setStatus('working');
    try {
      const result = await saveYearPlaylist(size);
      setSaved({ name: result.name, count: result.track_count });
      setStatus('idle');
      window.showToast?.(
        result.created
          ? t('stats.year.story.toastPlaylistSaved', {
              name: result.name,
              count: result.track_count,
              defaultValue: 'Saved {{name}}: {{count}} songs',
            })
          : t('stats.year.story.toastPlaylistUpdated', {
              name: result.name,
              count: result.track_count,
              defaultValue: 'Updated {{name}}: {{count}} songs',
            }),
        'success',
      );
    } catch (e) {
      setStatus('error');
      window.showToast?.(
        e instanceof Error
          ? e.message
          : t('stats.year.story.playlistSaveError', {
              defaultValue: 'Could not save the playlist',
            }),
        'error',
      );
    }
  };
  return (
    <div className={styles.playlistSave}>
      <div className={styles.playlistSaveText}>
        <strong>
          {t('stats.year.story.savePlaylistTitle', {
            defaultValue: 'Save your year as a playlist',
          })}
        </strong>
        <span>
          {saved
            ? t('stats.year.story.savePlaylistSavedNote', {
                name: saved.name,
                count: saved.count,
                defaultValue: '{{name}} has your top {{count}} songs. Saving again updates it.',
              })
            : t('stats.year.story.savePlaylistNote', {
                defaultValue: 'Your most played songs, in one playlist you can keep.',
              })}
        </span>
      </div>
      <div className={styles.playlistSaveActions}>
        <div
          className={styles.chipRow}
          role="radiogroup"
          aria-label={t('stats.year.story.playlistSizeAria', { defaultValue: 'How many songs' })}
        >
          {([50, 100] as const).map((n) => (
            <button
              key={n}
              type="button"
              role="radio"
              aria-checked={size === n}
              className={`${styles.chip} ${size === n ? styles.chipActive : ''}`}
              onClick={() => setSize(n)}
            >
              {t('stats.year.story.playlistSizeChip', { defaultValue: 'Top {{size}}', size: n })}
            </button>
          ))}
        </div>
        <button
          type="button"
          className={styles.copyButton}
          disabled={status === 'working'}
          onClick={() => void save()}
        >
          {status === 'working'
            ? t('stats.year.story.playlistSaving', { defaultValue: 'Saving…' })
            : saved
              ? t('stats.year.story.playlistUpdate', { defaultValue: 'Update playlist' })
              : t('stats.year.story.playlistSave', { defaultValue: 'Save as playlist' })}
        </button>
      </div>
    </div>
  );
}

/**
 * An album you can put back on.
 *
 * The year already knows which albums mattered; making them inert would be
 * the surface stopping one step short of the thing the user actually wants.
 * Tracks load AT CLICK TIME — four albums are shown and at most one is
 * played, so fetching every tracklist up front is three wasted queries.
 *
 * An album with no resolved id (or no owned files behind it) stays a card
 * rather than a dead button, because a play control that does nothing is
 * worse than no control.
 */
function AlbumCard({ album, index }: { album: YearAlbum; index: number }) {
  const { t } = useTranslation();
  const [loading, setLoading] = useState(false);
  const playable = album.id != null && album.id !== '';

  const play = async () => {
    if (!playable || loading) return;
    setLoading(true);
    try {
      const tracks = await fetchAlbumPlayTracks(album.id as string | number);
      if (!tracks.length) {
        window.showToast?.(
          t('stats.year.story.albumNoTracks', {
            defaultValue: 'No owned tracks for {{album}} yet',
            album: album.name,
          }),
          'info',
        );
        return;
      }
      await window.playTrackList?.(tracks, album.name);
    } catch {
      window.showToast?.(
        t('stats.year.story.albumPlayError', { defaultValue: 'Could not play that album' }),
        'error',
      );
    } finally {
      setLoading(false);
    }
  };

  const body = (
    <>
      <span className={styles.albumArtWrap}>
        <span className={styles.albumVinylPeek} aria-hidden="true" />
        <Art src={album.image_url} name={album.name} className={styles.albumArt} />
        {playable ? (
          <span className={styles.albumPlayBadge} aria-hidden="true">
            {loading ? '…' : '▶'}
          </span>
        ) : null}
      </span>
      <span className={styles.albumName}>{album.name}</span>
      <span className={styles.albumArtist}>{album.artist}</span>
      <span className={styles.albumPlays}>
        {t('stats.year.story.playsFormatted', {
          count: album.plays,
          formatted: album.plays.toLocaleString(dateLocale()),
          defaultValue: '{{formatted}} plays',
        })}
      </span>
    </>
  );

  const style = { animationDelay: `${staggerDelay(index, 90)}ms` };

  if (!playable) {
    return (
      <TiltGlassCard className={styles.albumTilt} intensity={11}>
        <div className={`${styles.albumCard} ${styles.reveal}`} style={style}>
          {body}
        </div>
      </TiltGlassCard>
    );
  }

  return (
    <TiltGlassCard className={styles.albumTilt} intensity={11}>
      <button
        type="button"
        className={`${styles.albumCard} ${styles.albumCardPlayable} ${styles.reveal}`}
        style={style}
        onClick={() => void play()}
        aria-label={t('stats.year.story.playAlbumAria', {
          defaultValue: 'Play {{album}}',
          album: album.name,
        })}
      >
        {body}
      </button>
    </TiltGlassCard>
  );
}

/** A strip of the year's art under the title — the first thing seen. */
function OpeningCollage({ year }: { year: YearInListening }) {
  const art = useMemo(
    () =>
      Array.from(
        new Set(
          [
            ...(year.top_artists ?? []).map((a) => a.image_url),
            ...(year.top_albums ?? []).map((a) => a.image_url),
            ...(year.discoveries ?? []).map((d) => d.image_url),
          ].filter((url): url is string => Boolean(url)),
        ),
      ).slice(0, 5),
    [year],
  );
  if (!art.length) return null;
  return (
    <div className={styles.collage} aria-hidden="true">
      {art.map((src) => (
        <ArtOr key={src} className={styles.collageArt} src={src} fallback={null} />
      ))}
    </div>
  );
}

function Fact({ value, label }: { value: string; label: string }) {
  return (
    <div className={styles.fact}>
      <strong className={styles.factValue}>{value}</strong>
      <span className={styles.factLabel}>{label}</span>
    </div>
  );
}

/** Load an image for the canvas, or resolve null if it cannot be used.
 *
 *  `crossOrigin='anonymous'` is what keeps the canvas exportable: artwork that
 *  came from the media server is proxied same-origin, but anything from an
 *  external metadata provider is not, and drawing one of those without CORS
 *  taints the canvas so `toBlob` throws. Null here means "draw the tile
 *  empty", which is always better than failing the whole save. */
function loadCardImage(src: string): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

/**
 * The thing you keep — a studio, not a template.
 *
 * Spotify ships one fixed composition because they render it for half a
 * billion people. We render it for one person who owns their music, so the
 * card can offer real choices AND use the actual covers off their disk.
 * Four layouts, three aspects, four themes, and the user picks which numbers
 * appear.
 *
 * Content and geometry live in `-year.card.ts` so both are testable without a
 * canvas; this file wires the controls and owns the export.
 */
function YearCard({ year, soundtrack }: { year: YearInListening; soundtrack?: SoundtrackHandle }) {
  const { t } = useTranslation();
  const [options, setOptions] = useState<YearCardOptions>(DEFAULT_YEAR_CARD_OPTIONS);
  const [status, setStatus] = useState<'idle' | 'working' | 'saved' | 'copied' | 'error'>('idle');
  const [video, setVideo] = useState<{ state: 'idle' | 'recording' | 'error'; progress: number }>({
    state: 'idle',
    progress: 0,
  });
  const [theater, setTheater] = useState<{
    scenes: ReturnType<typeof buildReelScenes>;
    images: Map<string, CanvasImageSource | null>;
    cardImages: (CanvasImageSource | null)[];
    beat: ReelBeatClock | null;
  } | null>(null);
  const videoAbort = useRef<AbortController | null>(null);
  const videoSupported = useMemo(() => canRecordVideo(), []);
  useEffect(() => () => videoAbort.current?.abort(), []);
  const previewRef = useRef<HTMLCanvasElement | null>(null);

  const model = useMemo(() => buildYearCardModel(year, options), [year, options]);
  const set = <K extends keyof YearCardOptions>(key: K, value: YearCardOptions[K]) => {
    setOptions((o) => ({ ...o, [key]: value }));
    setStatus('idle');
  };

  // Live preview, drawn by the SAME pass that exports — the two cannot drift.
  useEffect(() => {
    let cancelled = false;
    const canvas = previewRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    // Draw immediately with no art so the card is never blank while images
    // are in flight, then again once they land.
    drawYearCard(ctx, model, []);
    void Promise.all(model.artUrls.map(loadCardImage)).then((images) => {
      if (cancelled) return;
      ctx.clearRect(0, 0, model.width, model.height);
      drawYearCard(ctx, model, images);
    });

    return () => {
      cancelled = true;
    };
  }, [model]);

  /** Render at full size and hand back a PNG blob, or null. */
  const render = async (): Promise<Blob | null> => {
    const canvas = document.createElement('canvas');
    canvas.width = model.width;
    canvas.height = model.height;
    const ctx = canvas.getContext('2d');
    if (!ctx) return null;

    const images = await Promise.all(model.artUrls.map(loadCardImage));
    drawYearCard(ctx, model, images);

    const toBlob = () =>
      new Promise<Blob | null>((resolve) => {
        try {
          canvas.toBlob(resolve, 'image/png');
        } catch {
          // A tainted canvas throws here rather than resolving null.
          resolve(null);
        }
      });

    let blob = await toBlob();
    if (!blob && images.some(Boolean)) {
      // Almost certainly a tainted canvas from artwork that ignored CORS.
      // The card without its covers is still the card — better than nothing.
      ctx.clearRect(0, 0, model.width, model.height);
      drawYearCard(ctx, { ...model, artUrls: [] }, []);
      blob = await toBlob();
    }
    return blob;
  };

  const save = async () => {
    setStatus('working');
    const blob = await render();
    if (!blob) {
      setStatus('error');
      return;
    }
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = model.filename;
    link.click();
    // Revoking immediately can cancel the download in some browsers.
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
    setStatus('saved');
  };

  /** Straight to the clipboard — the actual share gesture on desktop, where
   *  a downloaded file still has to be found and dragged somewhere. */
  const copy = async () => {
    setStatus('working');
    try {
      const blob = await render();
      if (!blob || typeof ClipboardItem === 'undefined' || !navigator.clipboard?.write) {
        setStatus('error');
        return;
      }
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
      setStatus('copied');
    } catch {
      setStatus('error');
    }
  };

  /**
   * The story as a video, ending on this card. Recorded in real time, so it
   * takes as long as it plays; the soundtrack goes in when it is playing.
   */
  const saveVideo = async () => {
    if (video.state === 'recording') {
      videoAbort.current?.abort();
      return;
    }
    const abort = new AbortController();
    videoAbort.current = abort;
    setVideo({ state: 'recording', progress: 0 });
    try {
      const scenes = buildReelScenes(year);
      const urls = Array.from(
        new Set(
          [
            ...scenes.map((sc) => sc.art),
            ...(year.top_artists ?? []).slice(0, 5).map((a) => a.image_url),
          ].filter((u): u is string => Boolean(u)),
        ),
      );
      const loaded = await Promise.all(urls.map(loadCardImage));
      const images = new Map(urls.map((u, i) => [u, loaded[i]]));
      const cardImages = await Promise.all(model.artUrls.map(loadCardImage));
      let audioStream: MediaStream | null = null;
      const audio = audioElement();
      const ctl = soundtrack?.controller;
      if (audio && ctl?.state === 'playing' && !ctl.muted) {
        try {
          audioStream =
            (audio as HTMLAudioElement & { captureStream?: () => MediaStream }).captureStream?.() ??
            null;
        } catch {
          audioStream = null;
        }
      }
      // cuts on the beat of the song that's playing (else the fixed lengths)
      const beat =
        audioStream && audio
          ? await soundtrackGrid(
              audio.currentSrc || audio.src,
              audio.currentTime,
              abort.signal,
              ctl?.current?.bpm,
            )
          : null;
      const beatClock: ReelBeatClock | null = beat
        ? { bpm: beat.grid.bpm, offset: beat.grid.offset }
        : ctl?.current?.bpm
          ? { bpm: ctl.current.bpm, offset: 0 }
          : null;
      const record = (
        imgs: Map<string, CanvasImageSource | null>,
        cards: (CanvasImageSource | null)[],
      ) =>
        recordReel({
          card: model,
          year,
          // where the song is right now, as recording starts
          scenes:
            beat && audio
              ? onTheBeat(scenes, beat.grid, audio.currentTime - beat.windowStartS)
              : scenes,
          images: imgs,
          cardImages: cards,
          audio: audioStream,
          beat: beatClock,
          signal: abort.signal,
          onProgress: (p) => setVideo({ state: 'recording', progress: p }),
        });
      let result;
      try {
        result = await record(images, cardImages);
      } catch (e) {
        if ((e as DOMException)?.name === 'AbortError') throw e;
        // artwork without CORS taints the canvas; the reel without it still works
        result = await record(new Map(), []);
      }
      const url = URL.createObjectURL(result.blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = videoFilename(model.filename, result.ext);
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
      setVideo({ state: 'idle', progress: 0 });
    } catch (e) {
      setVideo({
        state: (e as DOMException)?.name === 'AbortError' ? 'idle' : 'error',
        progress: 0,
      });
    } finally {
      videoAbort.current = null;
    }
  };

  const openTheater = () => {
    const scenes = buildReelScenes(year);
    const urls = Array.from(
      new Set(
        [
          ...scenes.map((sc) => sc.art),
          ...(year.top_artists ?? []).slice(0, 5).map((a) => a.image_url),
        ].filter((u): u is string => Boolean(u)),
      ),
    );
    const bpm = soundtrack?.controller.current?.bpm;
    const beat: ReelBeatClock | null = bpm ? { bpm, offset: 0 } : null;
    // Open immediately so the cinema preview never stalls waiting on external art,
    // then populate artwork smoothly once images settle.
    setTheater({
      scenes,
      images: new Map(),
      cardImages: [],
      beat,
    });
    void Promise.all([
      Promise.all(urls.map(loadCardImage)),
      Promise.all(model.artUrls.map(loadCardImage)),
    ]).then(([loaded, cardImages]) => {
      const images = new Map(urls.map((u, i) => [u, loaded[i]]));
      setTheater((prev) => (prev ? { ...prev, images, cardImages } : null));
    });
  };

  const statCount = options.stats.length;
  const [pedestalTilt, setPedestalTilt] = useState({ rx: 0, ry: 0, mx: 50, my: 50 });
  const [remixIdx, setRemixIdx] = useState(0);

  const REMIX_PRESETS: Partial<YearCardOptions>[] = [
    { layout: 'vinyl', theme: 'vinyl', texture: 'topo', showBadge: true },
    { layout: 'trading', theme: 'neon', texture: 'grid', showBadge: true },
    { layout: 'festival', theme: 'crimson', texture: 'halftone', showBadge: true },
    { layout: 'receipt', theme: 'midnight', texture: 'smooth', showBadge: true },
    { layout: 'poster', theme: 'aurora', texture: 'topo', showBadge: true },
    { layout: 'vinyl', theme: 'editorial', texture: 'halftone', showBadge: true },
    { layout: 'mosaic', theme: 'sunset', texture: 'smooth', showBadge: true },
    { layout: 'trading', theme: 'chrome', texture: 'topo', showBadge: true },
  ];

  const handleRemix = () => {
    const preset = REMIX_PRESETS[remixIdx % REMIX_PRESETS.length];
    setRemixIdx((i) => i + 1);
    setOptions((prev) => ({ ...prev, ...preset }));
    setStatus('idle');
  };

  const yearNum = (year.period?.end ?? '').slice(0, 4) || String(new Date().getFullYear());
  const unwrappedHeadline = t('stats.year.story.headlineUnwrapped', {
    defaultValue: '{{year}} Unwrapped',
    year: yearNum,
  });
  const onRepeatHeadline = t('stats.year.story.headlineOnRepeat', {
    defaultValue: 'On Repeat All Year',
  });
  const soundtrackHeadline = t('stats.year.story.headlineSoundtrack', {
    defaultValue: 'Soundtrack of {{year}}',
    year: yearNum,
  });
  const headlinePresets = [
    {
      label: t('stats.year.story.headlineDefault', { defaultValue: 'Default' }),
      value: '',
    },
    { label: unwrappedHeadline, value: unwrappedHeadline },
    { label: onRepeatHeadline, value: onRepeatHeadline },
    { label: soundtrackHeadline, value: soundtrackHeadline },
  ];

  return (
    <div className={`${styles.slide} ${styles.studioSlide}`}>
      <div className={styles.studioHeaderRow}>
        <div className={styles.studioHeaderLeft}>
          <p className={styles.kicker}>
            {t('stats.year.story.studioKicker', { defaultValue: 'That was your year' })}
          </p>
          <h2 className={styles.studioTitle}>
            {t('stats.year.story.studioTitle', { defaultValue: 'Keepsake Card Studio' })}
          </h2>
        </div>
        <button
          type="button"
          className={styles.remixButton}
          onClick={handleRemix}
          aria-label={t('stats.year.story.remixAria', { defaultValue: 'Remix card style' })}
        >
          <span aria-hidden="true">✦</span>{' '}
          {t('stats.year.story.remixLook', { defaultValue: 'Remix look' })}
        </button>
      </div>

      <div className={styles.studioWorkspace}>
        {/* Left: Live 3D Card Preview + Export Actions */}
        <div className={styles.studioPreviewCol}>
          <div className={styles.studioStageBox}>
            <div
              className={styles.cardPedestal}
              style={{
                ['--ped-mx' as string]: `${pedestalTilt.mx}%`,
                ['--ped-my' as string]: `${pedestalTilt.my}%`,
                transform: `perspective(1000px) rotateX(${pedestalTilt.rx}deg) rotateY(${pedestalTilt.ry}deg)`,
              }}
              onMouseMove={(e) => {
                const rect = e.currentTarget.getBoundingClientRect();
                const px = (e.clientX - rect.left) / Math.max(1, rect.width);
                const py = (e.clientY - rect.top) / Math.max(1, rect.height);
                setPedestalTilt({
                  rx: (0.5 - py) * 11,
                  ry: (px - 0.5) * 13,
                  mx: Math.round(px * 100),
                  my: Math.round(py * 100),
                });
              }}
              onMouseLeave={() => setPedestalTilt({ rx: 0, ry: 0, mx: 50, my: 50 })}
            >
              <div className={styles.cardPedestalGlare} aria-hidden="true" />
              <canvas
                ref={previewRef}
                className={styles.cardPreview}
                width={model.width}
                height={model.height}
                style={{ aspectRatio: `${model.width} / ${model.height}` }}
                aria-label={t('stats.year.story.cardPreviewAria', {
                  defaultValue: 'Your year card preview',
                })}
              />
            </div>
          </div>

          <div className={styles.studioExportDock}>
            <div className={styles.cardActions}>
              <button type="button" className={styles.saveButton} onClick={() => void save()}>
                {status === 'working'
                  ? t('stats.year.story.cardRendering', { defaultValue: 'Rendering…' })
                  : status === 'saved'
                    ? t('stats.year.story.cardSaved', { defaultValue: 'Saved' })
                    : t('stats.year.story.cardSaveImage', { defaultValue: 'Save image' })}
              </button>
              <button type="button" className={styles.copyButton} onClick={() => void copy()}>
                {status === 'copied'
                  ? t('stats.year.story.cardCopied', { defaultValue: 'Copied' })
                  : t('stats.year.story.cardCopy', { defaultValue: 'Copy' })}
              </button>
            </div>
            <div className={styles.videoActionRow}>
              <button
                type="button"
                className={styles.theaterButton}
                onClick={openTheater}
                aria-label={t('stats.year.story.watchReelAria', {
                  defaultValue: 'Watch your year reel',
                })}
              >
                ▶ {t('stats.year.story.watchReel', { defaultValue: 'Watch reel' })}
              </button>
              {videoSupported ? (
                <button
                  type="button"
                  className={styles.videoButton}
                  onClick={() => void saveVideo()}
                  aria-label={
                    video.state === 'recording'
                      ? t('stats.year.story.stopRecordingAria', {
                          defaultValue: 'Stop recording the video',
                        })
                      : t('stats.year.story.saveVideoAria', {
                          defaultValue: 'Save your year as a video',
                        })
                  }
                >
                  {video.state === 'recording' ? (
                    <>
                      <span className={styles.videoProgress} aria-hidden="true">
                        <span
                          style={{ ['--video-progress' as string]: `${video.progress * 100}%` }}
                        />
                      </span>
                      {t('stats.year.story.recordingProgress', {
                        defaultValue: 'Recording {{progress}}% · Stop',
                        progress: Math.round(video.progress * 100),
                      })}
                    </>
                  ) : (
                    t('stats.year.story.saveVideo', { defaultValue: 'Save video' })
                  )}
                </button>
              ) : null}
            </div>
            {status === 'error' ? (
              <span className={styles.cardError}>
                {t('stats.year.story.cardRenderError', {
                  defaultValue: 'Could not render the card.',
                })}
              </span>
            ) : null}
            {video.state === 'error' ? (
              <span className={styles.cardError}>
                {t('stats.year.story.cardRecordError', {
                  defaultValue: 'Could not record the video.',
                })}
              </span>
            ) : null}
          </div>
        </div>

        {/* Right: Zero-Scroll 2x2 Frosted Glass Bento Control Deck */}
        <div className={styles.studioBentoGrid}>
          <div className={styles.studioBentoPanel}>
            <fieldset className={styles.cardGroup}>
              <legend className={styles.cardControlLabel}>
                {t('stats.year.story.legendLayout', { defaultValue: 'Layout' })}
              </legend>
              <div className={styles.studioLayoutGrid}>
                {YEAR_CARD_LAYOUT_KEYS.map((key) => (
                  <button
                    key={key}
                    type="button"
                    className={`${styles.layoutChip} ${options.layout === key ? styles.chipActive : ''}`}
                    aria-pressed={options.layout === key}
                    title={YEAR_CARD_LAYOUTS[key].blurb}
                    onClick={() => set('layout', key as YearCardLayout)}
                  >
                    <span
                      className={`${styles.layoutGlyph} ${styles[`glyph_${key}`] ?? ''}`}
                      aria-hidden="true"
                    />
                    {YEAR_CARD_LAYOUTS[key].label}
                  </button>
                ))}
              </div>
            </fieldset>

            <fieldset className={styles.cardGroup}>
              <legend className={styles.cardControlLabel}>
                {t('stats.year.story.legendSize', { defaultValue: 'Size' })}
              </legend>
              <div className={styles.chipRow}>
                {YEAR_CARD_ASPECT_KEYS.map((key) => (
                  <button
                    key={key}
                    type="button"
                    className={`${styles.chip} ${options.aspect === key ? styles.chipActive : ''}`}
                    aria-pressed={options.aspect === key}
                    aria-label={t('stats.year.story.aspectAria', {
                      defaultValue: '{{label}} {{ratio}}',
                      label: YEAR_CARD_ASPECTS[key].label,
                      ratio: YEAR_CARD_ASPECTS[key].ratio,
                    })}
                    onClick={() => set('aspect', key as YearCardAspect)}
                  >
                    {YEAR_CARD_ASPECTS[key].label}
                    <em className={styles.chipHint}>{YEAR_CARD_ASPECTS[key].ratio}</em>
                  </button>
                ))}
              </div>
            </fieldset>
          </div>

          <div className={styles.studioBentoPanel}>
            <fieldset className={styles.cardGroup}>
              <legend className={styles.cardControlLabel}>
                {t('stats.year.story.legendTheme', { defaultValue: 'Theme' })}
              </legend>
              <div className={styles.chipRow}>
                {YEAR_CARD_THEMES.map((theme) => (
                  <button
                    key={theme}
                    type="button"
                    className={`${styles.swatch} ${options.theme === theme ? styles.swatchActive : ''}`}
                    style={{
                      background: `linear-gradient(140deg, ${YEAR_CARD_PALETTES[theme].from}, ${YEAR_CARD_PALETTES[theme].to})`,
                      color: YEAR_CARD_PALETTES[theme].text,
                    }}
                    aria-pressed={options.theme === theme}
                    onClick={() => set('theme', theme as YearCardTheme)}
                  >
                    {YEAR_CARD_PALETTES[theme].label}
                  </button>
                ))}
              </div>
            </fieldset>

            <fieldset className={styles.cardGroup}>
              <legend className={styles.cardControlLabel}>
                {t('stats.year.story.legendSurfaceFinish', { defaultValue: 'Surface Finish' })}
              </legend>
              <div className={styles.chipRow}>
                {YEAR_CARD_TEXTURES.map((tex) => (
                  <button
                    key={tex}
                    type="button"
                    className={`${styles.chip} ${(options.texture ?? 'smooth') === tex ? styles.chipActive : ''}`}
                    aria-pressed={(options.texture ?? 'smooth') === tex}
                    onClick={() => set('texture', tex as YearCardTexture)}
                  >
                    {YEAR_CARD_TEXTURE_LABELS[tex]}
                  </button>
                ))}
              </div>
            </fieldset>
          </div>

          <div className={styles.studioBentoPanel}>
            <fieldset className={styles.cardGroup}>
              <legend className={styles.cardControlLabel}>
                {t('stats.year.story.legendNumbers', { defaultValue: 'Numbers' })}{' '}
                <span className={styles.cardCount}>
                  {statCount}/{MAX_YEAR_CARD_STATS}
                </span>
              </legend>
              <div className={styles.chipRow}>
                {YEAR_CARD_STAT_DEFS.map((def) => {
                  const on = options.stats.includes(def.key);
                  const full = !on && statCount >= MAX_YEAR_CARD_STATS;
                  return (
                    <button
                      key={def.key}
                      type="button"
                      className={`${styles.chip} ${on ? styles.chipActive : ''}`}
                      aria-pressed={on}
                      disabled={full}
                      title={
                        full
                          ? t('stats.year.story.statsLimitTitle', {
                              defaultValue: 'Up to {{max}} fit on a card',
                              max: MAX_YEAR_CARD_STATS,
                            })
                          : undefined
                      }
                      onClick={() => set('stats', toggleCardStat(options.stats, def.key))}
                    >
                      {def.label}
                    </button>
                  );
                })}
              </div>
            </fieldset>

            <div className={styles.toggleRow}>
              <label className={styles.cardToggle}>
                <input
                  type="checkbox"
                  checked={options.artwork}
                  onChange={(e) => set('artwork', e.target.checked)}
                />
                {t('stats.year.story.toggleArtwork', { defaultValue: 'Include artwork' })}
              </label>
              <label className={styles.cardToggle}>
                <input
                  type="checkbox"
                  checked={options.showRunnersUp}
                  onChange={(e) => set('showRunnersUp', e.target.checked)}
                />
                {t('stats.year.story.toggleRunnersUp', { defaultValue: 'Name the runners-up' })}
              </label>
              <label className={styles.cardToggle}>
                <input
                  type="checkbox"
                  checked={Boolean(options.showBadge)}
                  onChange={(e) => set('showBadge', e.target.checked)}
                />
                {t('stats.year.story.toggleBadge', { defaultValue: 'Listening DNA stamp' })}
              </label>
            </div>
          </div>

          <div className={styles.studioBentoPanel}>
            <fieldset className={styles.cardGroup}>
              <legend className={styles.cardControlLabel}>
                {t('stats.year.story.legendCustomHeadline', { defaultValue: 'Custom Headline' })}
              </legend>
              <input
                type="text"
                className={styles.headlineInput}
                maxLength={32}
                placeholder={t('stats.year.story.heroTitle', {
                  defaultValue: 'Your Year in Listening',
                })}
                aria-label={t('stats.year.story.customHeadlineAria', {
                  defaultValue: 'Custom card headline',
                })}
                value={options.headline ?? ''}
                onChange={(e) => set('headline', e.target.value)}
              />
              <div className={styles.chipRow}>
                {headlinePresets.map((preset) => (
                  <button
                    key={preset.label}
                    type="button"
                    className={`${styles.chip} ${(options.headline ?? '') === preset.value ? styles.chipActive : ''}`}
                    onClick={() => set('headline', preset.value)}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
            </fieldset>
            <div className={styles.studioPlaylistCompact}>
              <SaveYearPlaylist />
            </div>
          </div>
        </div>
      </div>
      {theater ? (
        <ReelTheaterModal
          card={model}
          year={year}
          scenes={theater.scenes}
          images={theater.images}
          cardImages={theater.cardImages}
          beat={theater.beat}
          onClose={() => setTheater(null)}
          onDownload={() => void saveVideo()}
        />
      ) : null}
    </div>
  );
}

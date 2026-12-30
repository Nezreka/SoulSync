/**
 * the video player. full screen while you watch: the picture, controls that
 * fade out after a moment of stillness, an up-next card near the end. leave
 * it and the video keeps playing in a small window in the corner (and in
 * the transport bar) while you browse; click it to come back.
 *
 * the engine owns the <video>; this only moves it between the two frames.
 *
 * keys while full screen: space or k play/pause, j/l or arrows 10 seconds,
 * up/down volume, f full screen, m mute, n next, e episodes, h chapters,
 * i stats, c subtitles, s skips an intro / recap / credits, r reacts,
 * escape closes what's open, then leaves.
 */

import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';

import { visiting } from '@/platform/share-visit';

import type { PlayerState } from '../../-engine/engine';

import { current, nextIndex } from '../../-engine/queue';
import { clock } from '../../-engine/timeline';
import { LONG_FORM } from '../../-engine/types';
import { placesSaved, usePagesCatchUp } from '../../-lib/places-saved';
import { NextIcon, PauseIcon, PlayIcon } from '../icons';
import { ReportIssueButton } from '../report-issue';
import { MomentsLayer, ReactButton, SendMomentButton, useMomentsFor } from '../social/moments';
import { inPlayer } from '../trailer';
import { ChaptersPanel } from './chapters-panel';
import { isKeyCombo, useSpacePressesButton } from './clicked-button';
import {
  AudioMenu,
  PictureMenu,
  QualityMenu,
  SleepMenu,
  SpeedMenu,
  SubtitleMenu,
  VolumeControl,
} from './controls';
import { EndScreen } from './end-screen';
import { EpisodesPanel } from './episodes-panel';
import { FindSubtitles } from './find-subtitles';
import {
  BackSecondsIcon,
  ChaptersIcon,
  EpisodesIcon,
  CloseIcon,
  ChevronDownBigIcon,
  ForwardSecondsIcon,
  FullscreenIcon,
  PipIcon,
  StatsIcon,
} from './icons';
import { MarkButton, useMarks } from './marks';
import { OutputMenu } from './output-menu';
import {
  handleWatchPartyPlayerToggle,
  PartyReactionsOverlay,
  setActiveWatchPartyId,
} from './party-reactions';
import s from './playback.module.css';
import { QualityBadgeRow } from './quality-badges';
import { ResumeChip, StartOverButton } from './resume';
import { SeekBar } from './seek-bar';
import { SkipButton } from './skip-button';
import { StatsOverlay } from './stats';
import { SubtitleOverlay } from './subtitles';
import { ChannelButtons } from './tuner';
import { useLoading } from './use-loading';
import { dimOpacity, OBJECT_FIT, useBrightness, useFit } from './use-picture';
import { getEngine, usePlayer, useVideoOpen } from './use-player';

const IDLE_MS = 2600;

/** put the engine's <video> into a frame while it's on screen */
function useMountVideo(frame: React.RefObject<HTMLDivElement | null>, active: boolean) {
  useEffect(() => {
    const host = frame.current;
    if (!host || !active) return;
    const video = getEngine().element('video') as HTMLVideoElement;
    video.className = s.videoEl;
    host.appendChild(video);
    return () => {
      // leaving the frame doesn't stop the video: the other frame picks it up
      if (video.parentElement === host) host.removeChild(video);
    };
  }, [frame, active]);
}

/**
 * the picture dimmed: a black layer over the video at the right strength.
 * not a css filter: a browser drawing video in a hardware overlay (most, on
 * a real gpu) skips filters on it, so a filter dims nothing there
 */
function Dimmer({ brightness }: { brightness: number }) {
  const opacity = dimOpacity(brightness);
  if (!opacity) return null;
  return <div className={s.dimmer} style={{ opacity }} aria-hidden="true" />;
}

function FullPlayer({ state, onLeave }: { state: PlayerState; onLeave: () => void }) {
  const engine = getEngine();
  const item = current(state.queue)!;
  const root = useRef<HTMLDivElement>(null);
  const frame = useRef<HTMLDivElement>(null);
  const [idle, setIdle] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [stats, setStats] = useState(false);
  const [episodes, setEpisodes] = useState(false);
  const [chaptersOpen, setChaptersOpen] = useState(false);
  const chaptersButton = useRef<HTMLButtonElement>(null);
  const hasChapters = state.chapters.length > 1;
  const closeChapters = useCallback(() => {
    setChaptersOpen(false);
    chaptersButton.current?.focus({ preventScroll: true });
  }, []);
  const marks = useMarks(item);
  const social = useMomentsFor(item, state);
  const [finding, setFinding] = useState(false);
  const fit = useFit();
  useEffect(() => {
    const el = engine.element('video') as HTMLVideoElement;
    el.style.objectFit = OBJECT_FIT[fit];
  }, [engine, fit]);
  const brightness = useBrightness();
  const loading = useLoading(state);
  const timer = useRef<number | undefined>(undefined);
  useMountVideo(frame, true);

  const episodesOpen = useRef(false);
  episodesOpen.current = episodes || finding || chaptersOpen;
  const wake = useCallback(() => {
    // someone's here: no "are you still watching?"
    getEngine().activity();
    setIdle(false);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setIdle(true), IDLE_MS);
  }, []);
  useEffect(() => {
    wake();
    return () => window.clearTimeout(timer.current);
  }, [wake]);

  useEffect(() => {
    const onChange = () => setFullscreen(document.fullscreenElement === root.current);
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);

  const toggleFullscreen = useCallback(() => {
    if (document.fullscreenElement) void document.exitFullscreen();
    else void root.current?.requestFullscreen?.();
  }, []);

  const spacePresses = useSpacePressesButton();
  // the keys, ahead of the page's own (remote) navigation
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isKeyCombo(e)) return;
      const typing = (e.target as HTMLElement | null)?.closest(
        'input, textarea, select, [role="menu"]',
      );
      if (typing) return;
      // the chapter strip moves along with the arrows and closes on escape itself
      if ((e.target as HTMLElement | null)?.closest?.('[data-own-keys]')) return;
      // a menu or a dialog is open over the player (report an issue, a sheet):
      // its own keys. escape closes it, and only it; space doesn't pause behind it
      if (document.querySelector('[role="menu"], [aria-modal="true"]')) return;
      const v = engine.getState();
      const togglePlayOrParty = () => {
        if (!handleWatchPartyPlayerToggle()) engine.toggle();
      };
      const act: Record<string, () => void> = {
        ' ': togglePlayOrParty,
        k: togglePlayOrParty,
        j: () => engine.skip(-10),
        l: () => engine.skip(10),
        ArrowLeft: () => engine.skip(-10),
        ArrowRight: () => engine.skip(10),
        ArrowUp: () => engine.setVolume(v.volume + 0.05),
        ArrowDown: () => engine.setVolume(v.volume - 0.05),
        f: toggleFullscreen,
        m: () => engine.setMuted(!v.muted),
        n: () => engine.next(),
        i: () => setStats((v) => !v),
        e: () => {
          setChaptersOpen(false);
          // a shared link's episodes are the page behind the video
          if (visiting()) onLeave();
          else setEpisodes((v) => !v);
        },
        h: () => {
          if (v.chapters.length < 2) return;
          setEpisodes(false);
          setFinding(false);
          setChaptersOpen((open) => !open);
        },
        c: () => {
          const first = v.tracks?.subtitles.find((t) => t.kind !== 'unknown');
          engine.setSubtitle(v.subtitle ? null : (first?.id ?? null));
        },
        Escape: () =>
          episodesOpen.current
            ? (setEpisodes(false), setFinding(false), setChaptersOpen(false))
            : document.fullscreenElement
              ? void document.exitFullscreen()
              : onLeave(),
      };
      const fn = act[e.key];
      if (!fn) return;
      // a button you tabbed to takes space and enter itself
      if (e.key === ' ' && spacePresses(e.target)) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      wake();
      fn();
    };
    document.addEventListener('keydown', onKey, true);
    return () => document.removeEventListener('keydown', onKey, true);
  }, [engine, onLeave, spacePresses, toggleFullscreen, wake]);

  const playing = state.status === 'playing' || state.status === 'buffering';
  const video =
    typeof document !== 'undefined' ? (engine.element('video') as HTMLVideoElement) : null;
  const canPip = !!video && 'requestPictureInPicture' in video && document.pictureInPictureEnabled;
  const hasNext = nextIndex(state.queue, false) !== null;

  return (
    <div
      ref={root}
      className={s.full}
      data-idle={idle && playing ? 'true' : undefined}
      onPointerMove={wake}
      onPointerDown={wake}
      role="dialog"
      aria-label={`Playing ${item.title}`}
      data-resume-host
    >
      <div
        ref={frame}
        className={s.fullFrame}
        onClick={() => {
          if (!handleWatchPartyPlayerToggle()) engine.toggle();
        }}
        onDoubleClick={toggleFullscreen}
      />
      <Dimmer brightness={brightness} />

      {state.status === 'loading' || state.status === 'buffering' ? (
        <div className={s.spinner} aria-hidden="true" />
      ) : null}
      {loading ? (
        <div className={s.waking} role="status">
          <span className={s.wakingTitle}>{loading.title}</span>
          {loading.detail ? <span className={s.wakingDetail}>{loading.detail}</span> : null}
        </div>
      ) : null}

      {state.status === 'error' ? (
        <div className={s.fullError} role="alert">
          <p>{state.error}</p>
          <button type="button" className={s.btnLight} onClick={() => engine.stop()} data-nav>
            Close
          </button>
        </div>
      ) : null}

      <PartyReactionsOverlay hudVisible={!idle} />
      {social.on ? <MomentsLayer state={state} moments={social.moments} /> : null}
      <SkipButton state={state} />
      <ResumeChip state={state} place="video" />
      <div className={s.fullTop}>
        <button
          type="button"
          className={s.minimize}
          aria-label="Minimize: keep watching in a small window while you browse"
          title="Minimize (esc)"
          onClick={onLeave}
          data-nav
        >
          <ChevronDownBigIcon />
        </button>
        <div className={s.fullTitles}>
          <span className={s.fullTitle}>{item.title}</span>
          {item.subtitle ? <span className={s.fullSub}>{item.subtitle}</span> : null}
        </div>
        <QualityBadgeRow state={state} />
        {visiting() ? null : (
          <ReportIssueButton
            entityType={item.type}
            entityId={item.id}
            title={item.title}
            subtitle={item.subtitle}
            positionSec={state.position}
            part={item.part}
            iconOnly
            className={s.ctl}
          />
        )}
        <button
          type="button"
          className={s.ctl}
          aria-label="Stop and close"
          onClick={() => {
            setActiveWatchPartyId(null);
            engine.stop();
          }}
          data-nav
        >
          <CloseIcon />
        </button>
      </div>

      <SubtitleOverlay state={state} raised={!(idle && playing)} />
      {stats ? <StatsOverlay state={state} video={video} onClose={() => setStats(false)} /> : null}

      {finding ? (
        <FindSubtitles state={state} onClose={() => setFinding(false)} />
      ) : episodes && item.type === 'episode' ? (
        <EpisodesPanel state={state} onClose={() => setEpisodes(false)} />
      ) : chaptersOpen && hasChapters ? (
        <ChaptersPanel
          chapters={state.chapters}
          position={state.position}
          duration={state.duration}
          onPick={(start) => {
            engine.seek(start);
            closeChapters();
          }}
          onClose={closeChapters}
        />
      ) : (
        <EndScreen state={state} />
      )}

      <div className={s.fullBottom}>
        <SeekBar
          size="large"
          position={state.position}
          duration={state.duration}
          buffered={state.buffered}
          chapters={state.chapters}
          spans={state.tracks?.markers}
          wavy={state.status === 'playing'}
          marks={marks}
          heat={social.moments?.heat}
          peaks={social.moments?.peaks}
          onSeek={(t) => engine.seek(t)}
        />
        <div className={s.fullRow}>
          <div className={s.fullGroup}>
            <button
              type="button"
              className={s.playBtn}
              aria-label={playing ? 'Pause' : 'Play'}
              onClick={() => {
                if (!handleWatchPartyPlayerToggle()) engine.toggle();
              }}
              data-nav
            >
              {playing ? <PauseIcon /> : <PlayIcon />}
            </button>
            <button
              type="button"
              className={s.ctl}
              aria-label="Back 10 seconds"
              onClick={() => engine.skip(-10)}
              data-nav
            >
              <BackSecondsIcon n={10} />
            </button>
            <button
              type="button"
              className={s.ctl}
              aria-label="Forward 10 seconds"
              onClick={() => engine.skip(10)}
              data-nav
            >
              <ForwardSecondsIcon n={10} />
            </button>
            <StartOverButton state={state} />
            <ChannelButtons state={state} />
            <VolumeControl volume={state.volume} muted={state.muted} />
            <OutputMenu />
            <span className={s.fullClock}>
              {clock(state.position)} / {clock(state.duration)}
            </span>
          </div>
          <div className={s.fullGroup}>
            {hasNext ? (
              <button
                type="button"
                className={s.ctl}
                aria-label="Next"
                title="Next (n)"
                onClick={() => engine.next()}
                data-nav
              >
                <NextIcon />
              </button>
            ) : null}
            {item.type === 'episode' && item.parentId ? (
              <button
                type="button"
                className={s.ctl}
                aria-label="Episodes"
                aria-pressed={episodes}
                title="Episodes (e)"
                onClick={() => {
                  setFinding(false);
                  setChaptersOpen(false);
                  if (visiting()) onLeave();
                  else setEpisodes((v) => !v);
                }}
                data-nav
              >
                <EpisodesIcon />
              </button>
            ) : null}
            {hasChapters ? (
              <button
                ref={chaptersButton}
                type="button"
                className={s.ctl}
                aria-label="Chapters"
                aria-pressed={chaptersOpen}
                title="Chapters (h)"
                onClick={() => {
                  setFinding(false);
                  setEpisodes(false);
                  setChaptersOpen((v) => !v);
                }}
                data-nav
              >
                <ChaptersIcon />
              </button>
            ) : null}
            {social.on ? (
              <>
                <ReactButton item={item} className={s.ctl} />
                <SendMomentButton item={item} className={s.ctl} />
              </>
            ) : null}
            {visiting() ? null : <MarkButton item={item} />}
            <AudioMenu state={state} />
            <SubtitleMenu
              state={state}
              onFind={
                (item.type === 'movie' || item.type === 'episode') && !visiting()
                  ? () => {
                      setEpisodes(false);
                      setFinding(true);
                    }
                  : undefined
              }
            />
            <QualityMenu quality={state.quality} />
            <PictureMenu />
            <SpeedMenu rate={state.rate} />
            <SleepMenu state={state} />
            {canPip ? (
              <button
                type="button"
                className={s.ctl}
                aria-label="Picture in picture"
                onClick={() => void video?.requestPictureInPicture?.().catch(() => undefined)}
                data-nav
              >
                <PipIcon />
              </button>
            ) : null}
            <button
              type="button"
              className={s.ctl}
              aria-label="Stats for nerds"
              aria-pressed={stats}
              title="Stats for nerds (i)"
              onClick={() => setStats((v) => !v)}
              data-nav
            >
              <StatsIcon />
            </button>
            <button
              type="button"
              className={s.ctl}
              aria-label={fullscreen ? 'Leave full screen' : 'Full screen'}
              title="Full screen (f)"
              onClick={toggleFullscreen}
              data-nav
            >
              <FullscreenIcon on={fullscreen} />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function MiniPlayer({ onOpen }: { onOpen: () => void }) {
  const frame = useRef<HTMLDivElement>(null);
  const state = usePlayer();
  const brightness = useBrightness();
  useMountVideo(frame, true);
  return (
    <div className={s.mini}>
      <div ref={frame} className={s.miniFrame} />
      <Dimmer brightness={brightness} />
      <SubtitleOverlay state={state} raised={false} />
      <button
        type="button"
        className={s.miniOpen}
        aria-label="Back to full screen"
        onClick={onOpen}
        data-nav
      />
    </div>
  );
}

/** the video, full or mini, while a video is the thing playing */
export function VideoPlayer() {
  const state = usePlayer();
  const [open, setOpen] = useVideoOpen();
  const queryClient = useQueryClient();
  // marked watched: the pages showing it (badges, continue watching) catch up
  useEffect(() => {
    if (state.watchedKey)
      void placesSaved().then(() => queryClient.invalidateQueries({ queryKey: ['player'] }));
  }, [state.watchedKey, queryClient]);
  // stopped, made small, or on to the next one: the page you're back on asks again
  const { item } = state;
  const keepsPlace = !!item && !state.live && LONG_FORM.has(item.type);
  usePagesCatchUp(keepsPlace ? `${item.type}:${item.id}:${open}` : null);
  if (state.kind !== 'video' || !current(state.queue)) return null;
  return inPlayer(
    open ? (
      <FullPlayer
        state={state}
        onLeave={() => {
          getEngine().saveNow();
          setOpen(false);
        }}
      />
    ) : (
      <MiniPlayer onOpen={() => setOpen(true)} />
    ),
  );
}

/**
 * now playing, full screen, for what you listen to. two shapes:
 *   * music: the cover big, the song's heart and add-to-playlist, lyrics
 *     that follow the song, what's next, and a moving background that
 *     follows the music (soulsync's own visuals) tinted by the cover
 *   * a book or a podcast: the cover, its chapters, speed, skip 15 / 30,
 *     the sleep timer up front
 * the transport bar stays the small form: this opens from its cover and
 * closes back to it (the chevron, escape, or the cover again), still
 * playing, so you can browse.
 *
 * keys: space play/pause, arrows 10s (shift: volume), n / p next and
 * previous, l lyrics, q queue, v next visual, escape back to the bar.
 */

import { useEffect, useState } from 'react';

import { visiting } from '@/platform/share-visit';

import type { PlayerState } from '../../-engine/engine';

import {
  autoMixModeLabel,
  cycleAutoMixMode,
  formatMixLabel,
  useAutoMixMode,
} from '../../-engine/automix';
import { useEqState } from '../../-engine/eq';
import { upcoming } from '../../-engine/queue';
import { chapterAt, clock } from '../../-engine/timeline';
import { LONG_FORM } from '../../-engine/types';
import { formatAudioQualityChip } from '../../-lib/audio-quality';
import { fullArt } from '../../-lib/images';
import { roomLine, useListening } from '../../-lib/listening';
import { itemLine } from '../../-lib/missing-songs';
import { NextIcon, PauseIcon, PlayIcon, PrevIcon, ShuffleIcon } from '../icons';
import { PlayerLink } from '../kit';
import { SongActions } from '../music/song-actions';
import { RetryImg } from '../retry-img';
import { ListenTogetherButton } from '../social/listen-together';
import { inPlayer } from '../trailer';
import { isKeyCombo, useSpacePressesButton } from './clicked-button';
import { SleepMenu, SpeedMenu, VolumeControl } from './controls';
import { EqPanel } from './eq-panel';
import {
  BackSecondsIcon,
  ChaptersIcon,
  ChevronDownBigIcon,
  CloseIcon,
  ForwardSecondsIcon,
  LyricsIcon,
  QueueIcon,
  RepeatIcon,
  RepeatOneIcon,
} from './icons';
import { LyricsPanel } from './lyrics-panel';
import { MarkButton, useMarks } from './marks';
import s from './music-view.module.css';
import { OutputMenu } from './output-menu';
import { PlayOnMenu } from './play-on-menu';
import { startsSimilar } from './queue-panel';
import { SeekBar } from './seek-bar';
import { StatsOverlay } from './stats';
import { ChannelButtons } from './tuner';
import { useLoading } from './use-loading';
import { getEngine, usePlayer, useVideoOpen } from './use-player';
import { cycleVisual, Visuals, VisualsMenu } from './visuals';

type Tab = 'lyrics' | 'queue' | 'chapters';

function UpNextList({ state }: { state: PlayerState }) {
  const engine = getEngine();
  const ahead = upcoming(state.queue);
  const [flowing, setFlowing] = useState(false);
  const [flowNote, setFlowNote] = useState<string | null>(null);
  const musicAhead = ahead.filter((a) => a.item.type === 'track').length;

  async function onFlow() {
    setFlowing(true);
    setFlowNote(null);
    try {
      const ok = await engine.flowQueue();
      setFlowNote(ok ? 'Flow ordered' : 'Not enough analysed tracks yet');
    } catch {
      setFlowNote('Could not reorder queue');
    } finally {
      setFlowing(false);
    }
  }

  const flows = musicAhead >= 2 && !state.room;
  const header =
    state.item?.type === 'track' && !visiting() ? (
      <div className={s.upNextHeader}>
        {flows ? (
          <button
            type="button"
            className={s.flowBtn}
            disabled={flowing}
            onClick={() => void onFlow()}
          >
            {flowing ? 'Ordering…' : 'Flow order'}
          </button>
        ) : null}
        <ListenTogetherButton />
        {flowNote ? <span className={s.flowNote}>{flowNote}</span> : null}
      </div>
    ) : null;
  if (!ahead.length)
    return (
      <div className={s.upNextWrap}>
        {header}
        <div className={s.lyricsEmpty}>Nothing after this.</div>
      </div>
    );
  return (
    <div className={s.upNextWrap}>
      {header}
      <ol className={s.upNext}>
        {ahead.slice(0, 200).map(({ item, index }, n) => {
          return [
            startsSimilar(ahead, n) ? (
              <li key="similar" className={s.upNextLabel}>
                More like this
              </li>
            ) : null,
            <li key={`${item.type}:${item.id}:${index}`}>
              <button type="button" className={s.upNextRow} onClick={() => engine.jump(index)}>
                {item.artwork ? <RetryImg src={item.artwork} alt="" loading="lazy" /> : <span />}
                <span className={s.upNextText}>
                  <span className={s.upNextTitle}>{item.title}</span>
                  {itemLine(item) ? <span className={s.upNextSub}>{itemLine(item)}</span> : null}
                </span>
                <span className={s.upNextTime}>{item.duration ? clock(item.duration) : ''}</span>
              </button>
            </li>,
          ];
        })}
      </ol>
    </div>
  );
}

function ChapterList({ state }: { state: PlayerState }) {
  const engine = getEngine();
  const now = chapterAt(state.chapters, state.position);
  if (!state.chapters.length) return <div className={s.lyricsEmpty}>No chapters in this one.</div>;
  return (
    <ol className={s.upNext}>
      {state.chapters.map((c, i) => (
        <li key={`${c.start}-${i}`}>
          <button
            type="button"
            className={s.upNextRow}
            data-now={now === i ? 'true' : undefined}
            onClick={() => engine.seek(c.start)}
          >
            <span className={s.chapterNum}>{i + 1}</span>
            <span className={s.upNextText}>
              <span className={s.upNextTitle}>{c.title || `Chapter ${i + 1}`}</span>
            </span>
            <span className={s.upNextTime}>{clock(c.start)}</span>
          </button>
        </li>
      ))}
    </ol>
  );
}

/** after this long with no mouse, key or touch while music plays, the
 *  controls fade and the visual, the cover and the title stay */
export const REST_AFTER_MS = 45_000;

/** true once the view has rested: any input wakes it */
export function useScreenSaver(active: boolean, after = REST_AFTER_MS): boolean {
  const [resting, setResting] = useState(false);
  useEffect(() => {
    if (!active) {
      setResting(false);
      return;
    }
    let timer = window.setTimeout(() => setResting(true), after);
    const wake = () => {
      setResting(false);
      window.clearTimeout(timer);
      timer = window.setTimeout(() => setResting(true), after);
    };
    const events = ['pointermove', 'pointerdown', 'keydown', 'wheel', 'touchstart'] as const;
    for (const e of events) window.addEventListener(e, wake, { passive: true });
    return () => {
      window.clearTimeout(timer);
      for (const e of events) window.removeEventListener(e, wake);
    };
  }, [active, after]);
  return resting;
}

type WakeLockLike = { release: () => Promise<void> };

/** keep the screen on while something plays with now playing open, and
 *  let it sleep again on pause or close (taken again when the tab returns) */
export function useWakeLock(on: boolean): void {
  useEffect(() => {
    const wl = (
      navigator as Navigator & {
        wakeLock?: { request: (kind: 'screen') => Promise<WakeLockLike> };
      }
    ).wakeLock;
    if (!on || !wl) return;
    let lock: WakeLockLike | null = null;
    let gone = false;
    const take = () => {
      if (gone || document.visibilityState !== 'visible') return;
      wl.request('screen')
        .then((l) => {
          if (gone) void l.release().catch(() => undefined);
          else lock = l;
        })
        .catch(() => undefined); // a browser that says no: the screen sleeps as it would
    };
    take();
    document.addEventListener('visibilitychange', take);
    return () => {
      gone = true;
      document.removeEventListener('visibilitychange', take);
      void lock?.release().catch(() => undefined);
    };
  }, [on]);
}

function View({ state, onClose }: { state: PlayerState; onClose: () => void }) {
  const engine = getEngine();
  const item = state.item!;
  const music = item.type === 'track';
  const long = LONG_FORM.has(item.type);
  const loading = useLoading(state);
  const together = roomLine(useListening(), item);
  const marks = useMarks(item);
  const autoMixMode = useAutoMixMode();
  const mixLabel = formatMixLabel(state.transitionPlan);
  const [tab, setTab] = useState<Tab>(
    music ? 'lyrics' : state.chapters.length ? 'chapters' : 'queue',
  );
  const [statsOpen, setStatsOpen] = useState(false);
  const [eqOpen, setEqOpen] = useState(false);
  const eqState = useEqState();
  const eqEnabled = eqState.profiles[eqState.device].enabled;
  const qualityChip = music
    ? formatAudioQualityChip(
        state.source?.audio,
        state.source?.converted,
        state.level,
        state.source?.mime,
      )
    : null;
  const reducedMotion =
    typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const playing = state.status === 'playing' || state.status === 'buffering';
  const resting = useScreenSaver(music && playing);
  useWakeLock(playing);
  const spacePresses = useSpacePressesButton();
  const chapterIndex = long ? chapterAt(state.chapters, state.position) : -1;
  const chapter = chapterIndex >= 0 ? state.chapters[chapterIndex] : null;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isKeyCombo(e)) return;
      const typing = (e.target as HTMLElement | null)?.closest('input, textarea, select');
      if (
        typing ||
        document.querySelector(
          '[data-player-root] [role="menu"], [data-player-root] [aria-modal="true"]',
        )
      )
        return;
      const v = engine.getState();
      const act: Record<string, () => void> = {
        ' ': () => engine.toggle(),
        k: () => engine.toggle(),
        ArrowLeft: () => (e.shiftKey ? engine.setVolume(v.volume - 0.05) : engine.skip(-10)),
        ArrowRight: () => (e.shiftKey ? engine.setVolume(v.volume + 0.05) : engine.skip(10)),
        n: () => engine.next(),
        p: () => engine.previous(),
        l: () => music && setTab('lyrics'),
        q: () => setTab('queue'),
        v: () => music && cycleVisual(),
        m: () => engine.setMuted(!v.muted),
        Escape: onClose,
      };
      const fn = act[e.key];
      if (!fn) return;
      if (e.key === ' ' && spacePresses(e.target)) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      fn();
    };
    document.addEventListener('keydown', onKey, true);
    return () => document.removeEventListener('keydown', onKey, true);
  }, [engine, music, onClose, spacePresses]);

  const tabs: { id: Tab; label: string; icon: React.ReactNode }[] = [
    ...(music ? [{ id: 'lyrics' as const, label: 'Lyrics', icon: <LyricsIcon /> }] : []),
    ...(long && state.chapters.length
      ? [{ id: 'chapters' as const, label: 'Chapters', icon: <ChaptersIcon /> }]
      : []),
    { id: 'queue', label: 'Up next', icon: <QueueIcon /> },
  ];

  // the big cover and the background want the full picture, not a card's thumb
  const art = fullArt(item.artwork ?? item.backdrop ?? null);
  return inPlayer(
    <div
      className={s.view}
      role="dialog"
      aria-label={`Now playing ${item.title}`}
      data-resting={resting ? 'true' : undefined}
    >
      <Visuals art={art} music={music} />

      <header className={s.top}>
        <button
          type="button"
          className={s.round}
          aria-label="Back to the bar (keeps playing)"
          title="Minimize (esc)"
          onClick={onClose}
          data-nav
        >
          <ChevronDownBigIcon />
        </button>
        <div className={s.from}>
          <span className={s.fromLabel}>Playing from</span>
          {item.href ? (
            <PlayerLink href={item.href} className={s.fromName} onClick={onClose} data-nav>
              {item.parentTitle ?? item.subtitle ?? 'your library'}
            </PlayerLink>
          ) : (
            <span className={s.fromName}>
              {item.parentTitle ?? item.subtitle ?? 'your library'}
            </span>
          )}
        </div>
        <div className={s.topEnd}>
          {visiting() || item.missing || state.room ? null : <PlayOnMenu state={state} />}
          {music ? <VisualsMenu /> : null}
          <button
            type="button"
            className={s.round}
            aria-label="Stop and close"
            onClick={() => engine.stop()}
            data-nav
          >
            <CloseIcon />
          </button>
        </div>
      </header>

      {statsOpen ? (
        <StatsOverlay state={state} video={null} onClose={() => setStatsOpen(false)} />
      ) : null}
      {eqOpen ? <EqPanel onClose={() => setEqOpen(false)} /> : null}

      <main className={s.stage}>
        <section className={s.now}>
          <div className={s.art} data-playing={playing ? 'true' : undefined}>
            {item.animatedArtwork && !reducedMotion ? (
              <video
                className={s.artVideo}
                src={item.animatedArtwork}
                poster={art ?? undefined}
                autoPlay
                loop
                muted
                playsInline
              />
            ) : art ? (
              <RetryImg src={art} alt="" />
            ) : (
              <span className={s.artBlank} />
            )}
          </div>
          <div className={s.meta}>
            <div className={s.titles}>
              <h1 className={s.title}>{item.title}</h1>
              <div className={s.sub}>
                {chapter?.title ?? item.subtitle ?? ''}
                {item.parentTitle && music ? (
                  <>
                    {(chapter?.title ?? item.subtitle) ? ' · ' : ''}
                    {item.href ? (
                      <PlayerLink href={item.href} onClick={onClose} data-nav>
                        {item.parentTitle}
                      </PlayerLink>
                    ) : (
                      item.parentTitle
                    )}
                  </>
                ) : null}
              </div>
              {qualityChip ? (
                <button
                  type="button"
                  className={s.qualityChip}
                  data-tone={qualityChip.tone}
                  data-quality-chip="true"
                  title="Tap for stats for nerds"
                  onClick={() => setStatsOpen((v) => !v)}
                  data-nav
                >
                  {qualityChip.label}
                </button>
              ) : null}
              {item.missing ? (
                <span className={s.qualityChip}>
                  {state.source?.clip ? '30 s clip' : 'Not in your library'}
                </span>
              ) : null}
              {together ? <div className={s.loading}>{together}</div> : null}
              {loading ? <div className={s.loading}>{loading.title}</div> : null}
              {state.status === 'error' ? <div className={s.error}>{state.error}</div> : null}
            </div>
            {music && !item.barred && !visiting() ? <SongActions item={item} journeys /> : null}
          </div>
          <div className={s.seek}>
            <SeekBar
              size="large"
              position={state.position}
              duration={state.duration}
              buffered={state.buffered}
              chapters={state.chapters}
              marks={marks}
              waveform={music ? state.trackAnalysis?.waveform : null}
              mixOutAt={
                music && state.transitionPlan && state.transitionPlan.fadeSec > 0
                  ? state.transitionPlan.mixOutSec
                  : null
              }
              mixFadeSec={music ? state.transitionPlan?.fadeSec : null}
              mixLabel={music ? mixLabel : null}
              onSeek={(t) => engine.seek(t)}
            />
          </div>
          <div className={s.transport}>
            {long ? (
              <button
                type="button"
                className={s.side}
                aria-label="Back 15 seconds"
                onClick={() => engine.skip(-15)}
                data-nav
              >
                <BackSecondsIcon n={15} />
              </button>
            ) : (
              <button
                type="button"
                className={s.side}
                aria-label="Shuffle"
                aria-pressed={state.queue.shuffle}
                disabled={state.room}
                onClick={() => engine.toggleShuffle()}
                data-nav
              >
                <ShuffleIcon />
              </button>
            )}
            <button
              type="button"
              className={s.skip}
              aria-label="Previous"
              onClick={() => engine.previous()}
              data-nav
            >
              <PrevIcon />
            </button>
            <button
              type="button"
              className={s.play}
              aria-label={playing ? 'Pause' : 'Play'}
              onClick={() => engine.toggle()}
              data-nav
            >
              {playing ? <PauseIcon /> : <PlayIcon />}
            </button>
            <button
              type="button"
              className={s.skip}
              aria-label="Next"
              onClick={() => engine.next()}
              data-nav
            >
              <NextIcon />
            </button>
            {long ? (
              <button
                type="button"
                className={s.side}
                aria-label="Forward 30 seconds"
                onClick={() => engine.skip(30)}
                data-nav
              >
                <ForwardSecondsIcon n={30} />
              </button>
            ) : (
              <button
                type="button"
                className={s.side}
                aria-label={`Repeat ${state.queue.repeat}`}
                aria-pressed={state.queue.repeat !== 'off'}
                disabled={state.room}
                onClick={() => engine.cycleRepeat()}
                data-nav
              >
                {state.queue.repeat === 'one' ? <RepeatOneIcon /> : <RepeatIcon />}
              </button>
            )}
          </div>
          <div className={s.extras}>
            <ChannelButtons state={state} />
            {music && !visiting() && !state.room ? (
              <button
                type="button"
                className={s.autoMixPill}
                data-mode={autoMixMode}
                aria-label={`AutoMix: ${autoMixModeLabel(autoMixMode)}`}
                title={mixLabel ?? `AutoMix: ${autoMixModeLabel(autoMixMode)}`}
                onClick={() => {
                  cycleAutoMixMode();
                  engine.refreshTransitionPlan();
                }}
                data-nav
              >
                AutoMix: {autoMixModeLabel(autoMixMode)}
              </button>
            ) : null}
            {visiting() || item.barred ? null : <MarkButton item={item} />}
            <VolumeControl volume={state.volume} muted={state.muted} />
            <OutputMenu />
            {music ? (
              <button
                type="button"
                className={s.eqBtn}
                aria-pressed={eqEnabled}
                data-active={eqEnabled ? 'true' : undefined}
                onClick={() => setEqOpen((v) => !v)}
                title="10-band equalizer"
                data-nav
              >
                {eqEnabled ? `EQ · ${eqState.device}` : 'EQ'}
              </button>
            ) : null}
            {long ? <SpeedMenu rate={state.rate} /> : null}
            <SleepMenu state={state} />
          </div>
        </section>

        <section className={s.panel} aria-label="Lyrics and what's next">
          <div className={s.tabs} role="tablist">
            {tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={tab === t.id}
                className={s.tab}
                onClick={() => setTab(t.id)}
                data-nav
              >
                {t.icon}
                {t.label}
              </button>
            ))}
          </div>
          <div className={s.panelBody}>
            {tab === 'lyrics' && music && !item.barred ? <LyricsPanel state={state} /> : null}
            {tab === 'chapters' ? <ChapterList state={state} /> : null}
            {tab === 'queue' ? <UpNextList state={state} /> : null}
          </div>
        </section>
      </main>
    </div>,
  );
}

/** now playing, full screen, while something you listen to plays and it's open */
export function MusicView() {
  const state = usePlayer();
  const [open, setOpen] = useVideoOpen();
  if (state.kind !== 'audio' || !state.item || !open) return null;
  return <View state={state} onClose={() => setOpen(false)} />;
}

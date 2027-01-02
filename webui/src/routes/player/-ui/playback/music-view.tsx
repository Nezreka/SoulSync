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
 * previous, l lyrics, q queue, v next visual, s skins, escape back to the bar.
 *
 * a skin (-skins/) changes what's in the middle, what's behind it and every
 * colour. the first one, cover, is this page as it has always been. some are
 * the whole player, keys and all (skins/desktop, skins/pocket).
 */

import { type CSSProperties, useEffect, useMemo, useRef, useState } from 'react';

import { visiting } from '@/platform/share-visit';

import type { PlayerState } from '../../-engine/engine';

import {
  autoMixModeLabel,
  cycleAutoMixMode,
  formatMixLabel,
  useAutoMixMode,
} from '../../-engine/automix';
import { eqHeard, useEqState } from '../../-engine/eq';
import { upcoming } from '../../-engine/queue';
import { chapterAt, clock } from '../../-engine/timeline';
import { LONG_FORM } from '../../-engine/types';
import { formatAudioQualityChip } from '../../-lib/audio-quality';
import { fullArt } from '../../-lib/images';
import { roomLine, useListening } from '../../-lib/listening';
import { isFollowedSong } from '../../-lib/playlist-follows';
import { directionForKey } from '../../-lib/spatial';
import { useCover } from '../../-skins/cover';
import { lookOf, lookStyle } from '../../-skins/look';
import { DEFAULT_SKIN } from '../../-skins/shelf';
import { WHOLE } from '../../-skins/skin';
import { drawable } from '../../-skins/stages';
import { useSkins } from '../../-skins/store';
import { NextIcon, PauseIcon, PlayIcon, PrevIcon, ShuffleIcon } from '../icons';
import { PlayerLink } from '../kit';
import { SongActions } from '../music/song-actions';
import { RetryImg } from '../retry-img';
import { ListenTogetherButton } from '../social/listen-together';
import { inPlayer } from '../trailer';
import { isKeyCombo, useSpacePressesButton } from './clicked-button';
import { SleepMenu, SpeedMenu, VolumeControl } from './controls';
import { DjMenu } from './dj-menu';
import { EqPanel } from './eq-panel';
import {
  BackSecondsIcon,
  ChaptersIcon,
  ChevronDownBigIcon,
  CloseIcon,
  ForwardSecondsIcon,
  LyricsIcon,
  QueueIcon,
  SkinsIcon,
} from './icons';
import { LyricsPanel } from './lyrics-panel';
import { MarkButton, useMarks } from './marks';
import s from './music-view.module.css';
import { Orbit, useOrbit } from './orbit';
import o from './orbit.module.css';
import { OutputMenu } from './output-menu';
import { PlayOnMenu } from './play-on-menu';
import { QueueActions, QueueList } from './queue-list';
import { RepeatButton } from './repeat-button';
import { SeekBar, type SeekShape } from './seek-bar';
import { DesktopPlayer } from './skins/desktop/desktop-player';
import { PocketPlayer } from './skins/pocket/pocket-player';
import { RackPlayer } from './skins/rack/rack-player';
import { SkinBackdrop } from './skins/skin-backdrop';
import { SkinPicker } from './skins/skin-picker';
import { SkinStage } from './skins/skin-stage';
import sk from './skins/skins.module.css';
import { StatsOverlay } from './stats';
import { ChannelButtons } from './tuner';
import { useLoading } from './use-loading';
import { getEngine, usePlayer, useVideoOpen } from './use-player';
import { cycleVisual, stepMilkdrop, useVisual, Visuals, VisualsMenu } from './visuals';

type Tab = 'lyrics' | 'queue' | 'chapters';

function UpNextList({ state }: { state: PlayerState }) {
  const ahead = upcoming(state.queue);
  return (
    <div className={s.upNextWrap}>
      {state.item?.type === 'track' && !visiting() ? (
        <div className={s.upNextHeader}>
          <QueueActions state={state} />
          <ListenTogetherButton />
        </div>
      ) : null}
      {ahead.length ? (
        <QueueList state={state} times />
      ) : (
        <div className={s.lyricsEmpty}>Nothing after this.</div>
      )}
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

/** a visual's own ground */
const NIGHT = { kind: 'flat', colors: ['#07080E'], dim: 1, grain: false };

/** the song's loudness as a skin draws it: 0 to 1 in even slices, never quite nothing */
export function levels(waveform: readonly number[], slices = 120): number[] {
  const n = Math.min(slices, waveform.length);
  return Array.from({ length: n }, (_, i) => {
    const from = Math.floor((i * waveform.length) / n);
    const to = Math.max(from + 1, Math.floor(((i + 1) * waveform.length) / n));
    return Math.min(1, Math.max(0.06, Math.max(...waveform.slice(from, to)) / 255));
  });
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
  const eqEnabled = eqHeard(eqState.profiles[eqState.device]);
  const qualityChip = music
    ? formatAudioQualityChip(
        state.source?.audio,
        state.source?.converted,
        state.level,
        state.source?.mime,
        state.source?.smaller?.kbps,
      )
    : null;
  const reducedMotion =
    typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const playing = state.status === 'playing' || state.status === 'buffering';
  const [picking, setPicking] = useState(false);
  const resting = useScreenSaver(music && playing && !picking);
  useWakeLock(playing);
  const spacePresses = useSpacePressesButton();
  /** a skin that is the whole player has keys of its own. true: it took this one */
  const ownKeys = useRef<((e: KeyboardEvent) => boolean) | null>(null);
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
      // a dial or a band of the equalizer is moved with them
      if (directionForKey(e.key) && (e.target as Element).closest?.('[data-own-arrows]')) return;
      if (!picking && !eqOpen && ownKeys.current?.(e)) {
        e.preventDefault();
        e.stopImmediatePropagation();
        return;
      }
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
        s: () => (music || ownKeys.current) && setPicking((on) => !on),
        h: () => music && stepMilkdrop(false),
        H: () => music && stepMilkdrop(true),
        m: () => engine.setMuted(!v.muted),
        Escape: () => (picking ? setPicking(false) : eqOpen ? setEqOpen(false) : onClose()),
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
  }, [engine, eqOpen, music, onClose, picking, spacePresses]);

  const tabs: { id: Tab; label: string; icon: React.ReactNode }[] = [
    ...(music ? [{ id: 'lyrics' as const, label: 'Lyrics', icon: <LyricsIcon /> }] : []),
    ...(long && state.chapters.length
      ? [{ id: 'chapters' as const, label: 'Chapters', icon: <ChaptersIcon /> }]
      : []),
    { id: 'queue', label: 'Up next', icon: <QueueIcon /> },
  ];

  // the big cover and the background want the full picture, not a card's thumb
  const art = fullArt(item.artwork ?? item.backdrop ?? null);

  const { on } = useSkins();
  // a pocket player and a hi-fi play your books and podcasts too
  const spoken = on.stage === 'pocket' || on.stage === 'rack';
  const skinned = on !== DEFAULT_SKIN && drawable(on) && (music || spoken);
  const visual = useVisual();
  // a visual behind a skin is dark, whatever the skin's own background was
  const dark = skinned && music && visual !== 'none';
  const cover = useCover(art, skinned || picking, reducedMotion);
  const look = useMemo(
    () => (skinned ? lookOf(dark ? { ...on, back: NIGHT } : on, cover.colors) : null),
    [skinned, dark, on, cover.colors],
  );
  const waveform = music ? state.trackAnalysis?.waveform : null;
  const wave = useMemo(() => (waveform ? levels(waveform) : []), [waveform]);
  /** the second a hand on the skin holds the song at */
  const [held, setHeld] = useState<number | null>(null);
  const stage = look && on.stage !== 'cover' ? on.stage : null;
  // an endless song shows itself where its cover stands
  const ring = useOrbit() && state.endless === 'on';
  const whole = look && WHOLE.has(on.stage) ? look : null;
  const Whole =
    on.stage === 'pocket' ? PocketPlayer : on.stage === 'rack' ? RackPlayer : DesktopPlayer;
  const heading = whole ? (
    <Whole
      state={state}
      look={whole}
      art={cover.img}
      wave={wave}
      marks={marks}
      quality={qualityChip}
      word={state.status === 'error' ? state.error : (loading?.title ?? together)}
      still={reducedMotion}
      resting={resting && !eqOpen}
      held={held}
      onHold={setHeld}
      keys={ownKeys}
      onClose={onClose}
      onSkins={() => setPicking((v) => !v)}
      onEq={() => setEqOpen((v) => !v)}
      onStats={() => setStatsOpen((v) => !v)}
    />
  ) : (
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
          <span className={s.fromName}>{item.parentTitle ?? item.subtitle ?? 'your library'}</span>
        )}
      </div>
      <div className={s.topEnd}>
        {visiting() || item.missing || state.room ? null : <PlayOnMenu state={state} />}
        {music ? (
          <button
            type="button"
            className={s.round}
            aria-label="Skins"
            title="Skins (s)"
            aria-expanded={picking}
            onClick={() => setPicking((v) => !v)}
            data-nav
          >
            <SkinsIcon />
          </button>
        ) : null}
        {music ? <VisualsMenu ring={state.endless === 'on'} /> : null}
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
  );
  return inPlayer(
    <div
      className={look ? `${s.view} ${sk.skinned}` : s.view}
      style={look ? (lookStyle(look) as CSSProperties) : undefined}
      role="dialog"
      aria-label={`Now playing ${item.title}`}
      data-resting={resting ? 'true' : undefined}
      data-skin={look ? on.id : undefined}
      data-stage={stage ?? undefined}
    >
      {look && !dark ? (
        <SkinBackdrop look={look} art={art} moving={playing && !reducedMotion} />
      ) : (
        <Visuals art={art} music={music} title={item.title} />
      )}

      {heading}

      {statsOpen ? (
        <StatsOverlay state={state} video={null} onClose={() => setStatsOpen(false)} />
      ) : null}
      {eqOpen ? <EqPanel onClose={() => setEqOpen(false)} /> : null}
      {picking ? (
        <SkinPicker
          song={{
            title: item.title,
            artist: item.subtitle ?? '',
            duration: state.duration,
            wave,
            cover,
          }}
          onClose={() => setPicking(false)}
        />
      ) : null}

      {whole ? null : (
        <main className={s.stage}>
          <section className={s.now}>
            {look && stage === 'poster' ? (
              <div className={sk.gap} />
            ) : look && stage ? (
              <SkinStage
                state={state}
                look={look}
                art={cover.img}
                artist={item.subtitle ?? ''}
                wave={wave}
                still={reducedMotion}
                onHold={setHeld}
              />
            ) : (
              <div
                className={s.art}
                data-playing={playing ? 'true' : undefined}
                data-orbit={ring ? 'true' : undefined}
                style={
                  look
                    ? {
                        borderRadius: `calc(var(--u) * ${Math.round((on.corner / 16) * 100) / 100})`,
                      }
                    : undefined
                }
              >
                {ring ? (
                  <>
                    {art ? (
                      <span className={o.round}>
                        <RetryImg src={art} alt="" />
                      </span>
                    ) : null}
                    <Orbit wave={wave} still={reducedMotion} />
                  </>
                ) : item.animatedArtwork && !reducedMotion ? (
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
            )}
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
                    {state.source?.clip
                      ? '30 s clip'
                      : [
                          isFollowedSong(item.id) ? 'Shared playlist' : 'Not in your library',
                          state.source?.service,
                        ]
                          .filter(Boolean)
                          .join(' · ')}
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
                shape={look ? (on.seek as SeekShape) : undefined}
                position={held ?? state.position}
                duration={state.duration}
                buffered={state.buffered}
                chapters={state.chapters}
                marks={marks}
                waveform={waveform}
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
                <RepeatButton state={state} className={s.side} />
              )}
            </div>
            <div className={s.extras}>
              <ChannelButtons state={state} />
              <DjMenu state={state} />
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
      )}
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

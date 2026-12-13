/**
 * the screensaver itself: a full-screen canvas running one scene, in
 * the notice host's shape (flip the store from anywhere; one host,
 * mounted last in the shell, renders it). any key wakes it, a click on
 * the scene wakes it, a gamepad press wakes it; the strip along the
 * bottom (scene, sound, how long before it starts itself, close) is
 * the one place a click means something else. it never starts itself
 * over a video that is playing or up full screen, and if a video
 * starts while it is up, it hands the screen back.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { ChevronIcon, MoonIcon, SoundIcon, SoundOffIcon, XIcon } from '../icons';
import { usePlayer, useVideoOpen } from '../playback/use-player';
import { AmbientAudio } from './audio';
import { SceneRenderer } from './engine';
import { holidayFor } from './holidays';
import { useIdleTimer } from './idle';
import { loadImage, loadScenes, sceneImages, type SceneDef } from './scenes';
import s from './screensaver.module.css';
import {
  closeScreensaver,
  IDLE_CHOICES,
  openScreensaver,
  readPrefs,
  useScreensaverOpen,
  videoIsPlaying,
  writePrefs,
  type ScreensaverPrefs,
} from './store';
import { fetchSaverWeather, WEATHER_REFRESH_MS, type SaverWeather } from './weather';

export { openScreensaver };

const STRIP_HIDE_MS = 3200;

export function ScreensaverHost() {
  const open = useScreensaverOpen();
  const state = usePlayer();
  const [videoOpen] = useVideoOpen();
  const [prefs, setPrefs] = useState<ScreensaverPrefs>(readPrefs);

  // the strip writes the prefs; a fresh open re-reads them
  useEffect(() => {
    if (open) setPrefs(readPrefs());
  }, [open]);

  const changePrefs = useCallback((patch: Partial<ScreensaverPrefs>) => {
    writePrefs(patch);
    setPrefs((p) => ({ ...p, ...patch }));
  }, []);

  // start itself after a quiet while, never over video
  const blocked =
    videoOpen ||
    (state.kind === 'video' && (state.status === 'playing' || state.status === 'buffering'));
  useIdleTimer(!open && !blocked, prefs.idleMinutes > 0 ? prefs.idleMinutes * 60_000 : null, () =>
    openScreensaver(),
  );

  // and a video that starts while the saver is up takes the screen
  // back: the gate above only decides whether the saver may start, so
  // without this a music queue rolling into a music video would play
  // it hidden behind the saver
  useEffect(() => {
    if (open && blocked) closeScreensaver();
  }, [open, blocked]);

  if (!open) return null;
  return <ScreensaverOverlay prefs={prefs} onPrefs={changePrefs} />;
}

function ScreensaverOverlay({
  prefs,
  onPrefs,
}: {
  prefs: ScreensaverPrefs;
  onPrefs: (patch: Partial<ScreensaverPrefs>) => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rendererRef = useRef<SceneRenderer | null>(null);
  const audioRef = useRef<AmbientAudio | null>(null);
  const [scenes, setScenes] = useState<SceneDef[] | null>(null);
  const [images, setImages] = useState<Map<string, HTMLImageElement> | null>(null);
  const [weather, setWeather] = useState<SaverWeather | null>(null);
  const [strip, setStrip] = useState(true);
  const stripTimer = useRef(0);
  const stripRef = useRef<HTMLDivElement>(null);

  const sceneAt = useCallback(
    (list: SceneDef[]) => {
      const at = list.findIndex((sc) => sc.id === prefs.sceneId);
      return at >= 0 ? at : 0;
    },
    [prefs.sceneId],
  );
  const [sceneIdx, setSceneIdx] = useState(0);

  // load the manifest and every scene's art once per open
  useEffect(() => {
    let gone = false;
    void (async () => {
      const list = await loadScenes();
      const files = new Set<string>();
      for (const sc of list) for (const f of sceneImages(sc)) files.add(f);
      const map = new Map<string, HTMLImageElement>();
      await Promise.all(
        [...files].map(async (f) => {
          try {
            map.set(f, await loadImage(f));
          } catch {
            // a missing piece drops its layer/sprite, never the saver
          }
        }),
      );
      if (gone) return;
      setScenes(list);
      setImages(map);
      setSceneIdx(sceneAt(list));
    })();
    return () => {
      gone = true;
    };
    // sceneAt reads the pref at open; a later scene switch is local state
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // the sky outside, read once per open and refreshed while it stays
  // up; null (not set up, disabled, unreachable) leaves the saver
  // exactly as it was without the weather
  useEffect(() => {
    let gone = false;
    const load = async () => {
      const w = await fetchSaverWeather();
      if (!gone) setWeather(w);
    };
    void load();
    const timer = window.setInterval(() => void load(), WEATHER_REFRESH_MS);
    return () => {
      gone = true;
      window.clearInterval(timer);
    };
  }, []);

  // weather that lands after the renderer is already running
  useEffect(() => {
    rendererRef.current?.setWeather(weather);
  }, [weather]);

  const scene = scenes?.[sceneIdx] ?? null;
  const reduced = useRef(
    typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches,
  );

  // run the renderer for the current scene
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !scene || !images) return;
    const renderer = new SceneRenderer(canvas);
    rendererRef.current = renderer;
    renderer.resize();
    // the season is fixed by the local date at open; it filters the
    // cast (the sleigh, the bats) and dresses the scenes that take it
    renderer.setHoliday(holidayFor(new Date()));
    renderer.setScene(scene, images);
    renderer.setWeather(weather);
    if (reduced.current) renderer.renderStill();
    else renderer.start();
    const ro = new ResizeObserver(() => {
      renderer.resize();
      if (reduced.current) renderer.renderStill();
    });
    ro.observe(canvas);
    return () => {
      ro.disconnect();
      renderer.stop();
      rendererRef.current = null;
    };
  }, [scene, images]);

  const pokeStrip = useCallback(() => {
    setStrip(true);
    window.clearTimeout(stripTimer.current);
    stripTimer.current = window.setTimeout(() => setStrip(false), STRIP_HIDE_MS);
  }, []);

  useEffect(() => {
    pokeStrip();
    return () => window.clearTimeout(stripTimer.current);
  }, [pokeStrip]);

  // the mood, when this device wants it
  useEffect(() => {
    if (!prefs.audio || !scene?.audio) return;
    const audio = new AmbientAudio();
    audioRef.current = audio;
    audio.start(scene.audio);
    return () => {
      audio.stop();
      audioRef.current = null;
    };
  }, [prefs.audio, scene]);

  /** is this input aimed at the strip? its controls take keys and
   * gamepad presses like anywhere else in the player; the strip is
   * reachable, not just clickable */
  const inStrip = useCallback((target?: EventTarget | null) => {
    const el = stripRef.current;
    if (!el) return false;
    if (target instanceof Node && el.contains(target)) return true;
    return el.contains(document.activeElement);
  }, []);

  // any key wakes it, except one aimed at the strip's own controls
  useEffect(() => {
    const wake = (e: KeyboardEvent) => {
      // escape always wakes, wherever focus sits
      if (e.key === 'Escape') {
        closeScreensaver();
        return;
      }
      if (inStrip(e.target)) {
        pokeStrip();
        return;
      }
      closeScreensaver();
    };
    window.addEventListener('keydown', wake, true);
    return () => window.removeEventListener('keydown', wake, true);
  }, [inStrip, pokeStrip]);

  // a gamepad press wakes it too (give a held button a second to let
  // go), unless focus sits in the strip, where presses drive it
  useEffect(() => {
    const armedAt = performance.now() + 1000;
    const poll = window.setInterval(() => {
      if (performance.now() < armedAt) return;
      if (inStrip()) return;
      for (const pad of navigator.getGamepads?.() ?? []) {
        if (pad?.buttons.some((b) => b.pressed)) {
          closeScreensaver();
          return;
        }
      }
    }, 250);
    return () => window.clearInterval(poll);
  }, [inStrip]);

  const stepScene = (dir: 1 | -1) => {
    if (!scenes?.length) return;
    const next = (sceneIdx + dir + scenes.length) % scenes.length;
    setSceneIdx(next);
    onPrefs({ sceneId: scenes[next].id });
    pokeStrip();
  };

  return (
    <div
      className={s.overlay}
      role="dialog"
      aria-label={scene ? `Screensaver: ${scene.name}` : 'Screensaver'}
      onPointerMove={pokeStrip}
      onPointerDown={(e) => {
        // a click on the scene itself wakes; the strip stops its own
        if (e.target === e.currentTarget || e.target === canvasRef.current) closeScreensaver();
      }}
    >
      <canvas ref={canvasRef} className={s.canvas} />
      <div
        ref={stripRef}
        className={s.strip}
        data-shown={strip ? 'true' : undefined}
        onPointerDown={(e) => e.stopPropagation()}
        onFocus={pokeStrip}
      >
        <button
          type="button"
          className={s.stripButton}
          aria-label="Previous scene"
          data-nav
          onClick={() => stepScene(-1)}
        >
          <span className={s.flip}>
            <ChevronIcon />
          </span>
        </button>
        <span className={s.sceneName}>{scene?.name ?? 'Screensaver'}</span>
        <button
          type="button"
          className={s.stripButton}
          aria-label="Next scene"
          data-nav
          onClick={() => stepScene(1)}
        >
          <ChevronIcon />
        </button>
        <span className={s.divider} aria-hidden="true" />
        <button
          type="button"
          className={s.stripButton}
          aria-label={prefs.audio ? 'Sound off' : 'Sound on'}
          aria-pressed={prefs.audio}
          data-nav
          onClick={() => onPrefs({ audio: !prefs.audio })}
        >
          {prefs.audio ? <SoundIcon /> : <SoundOffIcon />}
        </button>
        <label className={s.idlePick}>
          <MoonIcon />
          <select
            aria-label="Start the screensaver after"
            data-nav
            value={prefs.idleMinutes}
            onChange={(e) => onPrefs({ idleMinutes: Number(e.target.value) })}
          >
            {IDLE_CHOICES.map((m) => (
              <option key={m} value={m}>
                {m === 0 ? 'Never' : `${m} min`}
              </option>
            ))}
          </select>
        </label>
        <span className={s.divider} aria-hidden="true" />
        <button
          type="button"
          className={s.stripButton}
          aria-label="Close screensaver"
          data-nav
          onClick={() => closeScreensaver()}
        >
          <XIcon />
        </button>
      </div>
    </div>
  );
}

/** the header button: the bell's pill shape, a moon for the saver */
export function ScreensaverButton() {
  return (
    <button
      type="button"
      className={s.headerButton}
      aria-label="Start screensaver"
      title="Screensaver"
      data-nav
      onClick={() => {
        if (!videoIsPlaying()) openScreensaver();
      }}
    >
      <MoonIcon />
    </button>
  );
}

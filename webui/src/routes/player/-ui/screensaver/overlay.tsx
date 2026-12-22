/**
 * the screensaver's scene: the canvas, the engine, the scenes' art, the
 * mood audio and the strip. loaded the first time the saver opens (or
 * the moon button is pointed at), not with the player: it is most of the
 * screensaver's weight, and the first load of every page carried it.
 */

import { QueryClientContext } from '@tanstack/react-query';
import { useContext, useCallback, useEffect, useRef, useState, useMemo } from 'react';

import { remoteImage } from '../../-lib/images';
import { continueQuery } from '../../-player.api';
import { ChevronIcon, MoonIcon, SoundIcon, SoundOffIcon, XIcon } from '../icons';
import { AmbientAudio } from './audio';
import { SceneRenderer } from './engine';
import { FrameStats } from './frame-stats';
import { holidayFor } from './holidays';
import {
  loadImage,
  loadScenes,
  playbackScene,
  playbackImages,
  seasonalArt,
  type SceneDef,
} from './scenes';
import { arrangements, readScore, rememberScore } from './scores';
import s from './screensaver.module.css';
import { closeScreensaver, IDLE_CHOICES, type ScreensaverPrefs } from './store';
import { fetchLocalWeather, WEATHER_REFRESH_MS, type LocalWeather } from './weather';

const STRIP_HIDE_MS = 3200;

export function ScreensaverOverlay({
  prefs,
  onPrefs,
}: {
  prefs: ScreensaverPrefs;
  onPrefs: (patch: Partial<ScreensaverPrefs>) => void;
}) {
  const client = useContext(QueryClientContext);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  // the dev frame-time readout: ?ssfps=1 on the player or the apps' embed
  const fpsRef = useRef<HTMLPreElement>(null);
  const [showFps] = useState(
    () =>
      typeof window !== 'undefined' &&
      new URLSearchParams(window.location.search).get('ssfps') === '1',
  );
  const rendererRef = useRef<SceneRenderer | null>(null);
  const audioRef = useRef<AmbientAudio | null>(null);
  const [scenes, setScenes] = useState<SceneDef[] | null>(null);
  const [images, setImages] = useState<Map<string, HTMLImageElement> | null>(null);
  const [weather, setWeather] = useState<LocalWeather | null>(null);
  const [strip, setStrip] = useState(true);
  // Choose one calendar for loading and playback, even across midnight.
  const [holiday] = useState(() => holidayFor(new Date()));
  const stripTimer = useRef(0);
  const stripRef = useRef<HTMLDivElement>(null);

  const sceneAt = useCallback(
    (list: SceneDef[]) => {
      const id = prefs.sceneId === 'sea' || prefs.sceneId === 'voyage' ? 'toybox' : prefs.sceneId;
      const at = list.findIndex((sc) => sc.id === id);
      return at >= 0 ? at : 0;
    },
    [prefs.sceneId],
  );
  const sceneIdx = scenes?.length ? sceneAt(scenes) : 0;

  // Fetch only the selected world. Keep the previous canvas until its successor is ready.
  useEffect(() => {
    let gone = false;
    void loadScenes().then((list) => {
      if (!gone) setScenes(list.map(playbackScene));
    });
    return () => {
      gone = true;
    };
  }, []);
  const [readyScene, setReadyScene] = useState<SceneDef | null>(null);
  useEffect(() => {
    if (!scenes) return;
    const next = scenes[sceneAt(scenes)];
    if (!next) return;
    let gone = false;
    const map = new Map<string, HTMLImageElement>();
    void Promise.all(
      [...new Set(playbackImages(next, holiday))].map(async (f) => {
        try {
          map.set(f, await loadImage(f));
        } catch {
          /* Missing art is optional. */
        }
      }),
    ).then(() => {
      if (!gone) {
        setImages(map);
        setReadyScene(next);
      }
    });
    return () => {
      gone = true;
    };
  }, [scenes, sceneAt, holiday]);

  // the sky outside, read once per open and refreshed while it stays
  // up; null (not set up, disabled, unreachable) leaves the saver
  // exactly as it was without the weather
  useEffect(() => {
    let gone = false;
    const load = async () => {
      const w = await fetchLocalWeather();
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
    rendererRef.current?.setWeather(weather?.mode ?? null, weather);
  }, [weather]);

  const scene = readyScene;
  const [choices, setChoices] = useState<Record<string, string>>({});
  const scores = useMemo(() => (scene?.audio ? arrangements(scene.id, scene.audio) : []), [scene]);
  const choice = useMemo(
    () => (scene ? (choices[scene.id] ?? readScore(scene.id)) : 'Original'),
    [scene, choices],
  );
  const selected = scores.find((score) => score.title === choice) ?? scores[0];
  const reduced = useRef(
    typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches,
  );

  // run the renderer for the current scene
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !scene || !images) return;
    const renderer = new SceneRenderer(canvas);
    rendererRef.current = renderer;
    const stats = showFps ? new FrameStats() : null;
    renderer.setProbe(stats);
    const readout = stats
      ? window.setInterval(() => {
          if (!fpsRef.current) return;
          const { divisor, density } = renderer.pacer;
          fpsRef.current.textContent =
            stats.report() +
            `\npace 1/${divisor}  density ${density}  canvas ${canvas.width}x${canvas.height}`;
        }, 500)
      : 0;
    renderer.resize();
    // the season is fixed by the local date at open; it filters the
    // cast (the sleigh, the bats) and dresses the scenes that take it
    // If a seasonal download failed, keep the complete ordinary route.
    renderer.setHoliday(
      scene.id === 'city' && !seasonalArt(holiday).every((file) => images.has(file))
        ? null
        : holiday,
    );
    // a fresh seed per open: the skyline, the jitter rolls and the
    // sprite variants re-roll every time the saver starts, instead of
    // every user getting the one skyline the default seed rolls
    renderer.setScene(scene, images, Date.now() % 2147483647 || 1);
    const active = client?.getQueryData<{
      sessions: {
        playing: boolean;
        you?: boolean;
        meta?: { title?: string };
      }[];
    }>(['player', 'watching-now']);
    const recent = client?.getQueryData<{ meta?: { title?: string } }[]>([
      'player',
      'continue',
      '',
    ]);
    renderer.marquee =
      active?.sessions.find((s) => s.playing && s.you)?.meta?.title ||
      recent?.[0]?.meta?.title ||
      '';
    if (client && scene.id === 'city') {
      void client
        .fetchQuery(continueQuery())
        .then(async (rows) => {
          if (rendererRef.current !== renderer) return;
          const unique = new Map<string, string>();
          for (const row of rows) {
            if (row.finished || !row.meta) continue;
            const url = remoteImage(row.meta.backdrop) ?? remoteImage(row.meta.artwork);
            if (url && !unique.has(url))
              unique.set(url, row.meta.parent_title || row.meta.title || 'Continue Watching');
            if (unique.size === 6) break;
          }
          const loaded = new Map<number, { title: string; image: HTMLImageElement }>();
          await Promise.all(
            [...unique].map(async ([url, title], i) => {
              const image = new Image();
              image.src = url;
              try {
                await image.decode();
              } catch {
                return;
              }
              if (rendererRef.current !== renderer) return;
              loaded.set(i, { image, title });
              renderer.banners = [...loaded.entries()].sort(([a], [b]) => a - b).map(([, b]) => b);
              if (!renderer.marquee) renderer.marquee = title;
              if (reduced.current) renderer.renderStill();
            }),
          );
        })
        .catch(() => {
          /* Offline playback keeps the town's own signage. */
        });
    }
    renderer.setWeather(weather?.mode ?? null, weather);
    if (reduced.current) renderer.renderStill();
    else renderer.start();
    const ro = new ResizeObserver(() => {
      renderer.resize();
      if (reduced.current) renderer.renderStill();
    });
    ro.observe(canvas);
    return () => {
      window.clearInterval(readout);
      ro.disconnect();
      renderer.stop();
      rendererRef.current = null;
    };
  }, [scene, images, client, showFps, holiday]);

  // the strip and the pointer show on any movement and hide together after
  // a few still seconds (#2714). never while the pointer rests on the strip
  // or focus is in it (its menu open): those keep it up
  const holdStrip = useRef(false);
  // focus in the strip holds it when it's the menu, or got there by keyboard
  // or gamepad; a clicked button keeps focus but not the strip
  const stripInUse = () => {
    const el = document.activeElement;
    if (!el || !stripRef.current?.contains(el)) return false;
    if (el instanceof HTMLSelectElement) return true;
    try {
      return el.matches(':focus-visible');
    } catch {
      return false;
    }
  };
  const pokeStrip = useCallback(() => {
    setStrip(true);
    window.clearTimeout(stripTimer.current);
    stripTimer.current = window.setTimeout(() => {
      if (!holdStrip.current && !stripInUse()) setStrip(false);
    }, STRIP_HIDE_MS);
  }, []);

  useEffect(() => {
    pokeStrip();
    return () => window.clearTimeout(stripTimer.current);
  }, [pokeStrip]);

  // the mood, when this device wants it
  useEffect(() => {
    if (!prefs.audio || !scene?.audio || !selected) return;
    const audio = new AmbientAudio();
    audioRef.current = audio;
    audio.start(selected.audio, choice === 'Rotate' ? scores : [selected], scene.id === 'voyage');
    return () => {
      audio.stop();
      audioRef.current = null;
    };
  }, [prefs.audio, scene, choice, selected, scores]);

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

    onPrefs({ sceneId: scenes[next].id });
    pokeStrip();
  };

  return (
    <div
      className={s.overlay}
      data-controls={strip ? 'true' : undefined}
      role="dialog"
      aria-label={scene ? `Screensaver: ${scene.name}` : 'Screensaver'}
      onPointerMove={pokeStrip}
      onPointerDown={(e) => {
        // a click on the scene itself wakes; the strip stops its own
        if (e.target === e.currentTarget || e.target === canvasRef.current) closeScreensaver();
      }}
    >
      <canvas ref={canvasRef} className={s.canvas} />
      {showFps && <pre ref={fpsRef} className={s.fps} />}
      <div
        ref={stripRef}
        className={s.strip}
        data-shown={strip ? 'true' : undefined}
        onPointerDown={(e) => e.stopPropagation()}
        onPointerEnter={() => {
          holdStrip.current = true;
          pokeStrip();
        }}
        onPointerLeave={() => {
          holdStrip.current = false;
          pokeStrip();
        }}
        onFocus={pokeStrip}
        onBlur={pokeStrip}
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
        <span className={s.sceneName}>{scenes?.[sceneIdx]?.name ?? 'Screensaver'}</span>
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
        {scene && scores.length > 1 && (
          <label className={s.idlePick}>
            <span aria-hidden="true">♫</span>
            <select
              aria-label="Screensaver music"
              data-nav
              value={choice === 'Rotate' ? choice : selected.title}
              onChange={(e) => {
                const title = e.target.value;
                rememberScore(scene.id, title);
                setChoices((prev) => ({ ...prev, [scene.id]: title }));
              }}
            >
              {scores.map((track) => (
                <option key={track.title} value={track.title}>
                  {track.title}
                </option>
              ))}
              <option value="Rotate">Rotate all</option>
            </select>
          </label>
        )}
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

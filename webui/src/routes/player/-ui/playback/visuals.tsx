/**
 * the music view's background: the cover's colours, the cover itself
 * blurred, and the visuals (soulsync's own from lib/visualizer, and milkdrop)
 * moving to the song. the visual picked is kept on this
 * screen; v steps through them. a viewer who asked for less motion starts
 * with them off.
 */

import { useEffect, useRef, useSyncExternalStore } from 'react';

import { EVERY, milkdrop, type Every } from '@/lib/milkdrop';
import {
  ambientColorsFromImage,
  nextTheme,
  normalizeTheme,
  THEMES,
  Visualizer,
  type ThemeId,
} from '@/lib/visualizer';

import { canRetryArt, retryArt } from '../../-lib/images';
import { RetryImg } from '../retry-img';
import { VisualsIcon } from './icons';
import { PopMenu, type MenuOption } from './menu';
import s from './music-view.module.css';
import { getEngine } from './use-player';

const KEY = 'ss-player:visual';
const DRIFT_KEY = 'ss-player:moving_bg';
let theme: ThemeId | null = null;
let drift: boolean | null = null;
const listeners = new Set<() => void>();

function reducedMotion() {
  return (
    typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches
  );
}

function readDrift(): boolean {
  if (reducedMotion()) return false;
  try {
    return localStorage.getItem(DRIFT_KEY) === '1';
  } catch {
    return false;
  }
}

export function setMovingBg(on: boolean) {
  drift = on;
  try {
    localStorage.setItem(DRIFT_KEY, on ? '1' : '0');
  } catch {
    /* private window */
  }
  for (const l of listeners) l();
}

export function useMovingBg(): boolean {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => (drift ??= readDrift()),
    () => false,
  );
}

function read(): ThemeId {
  try {
    const v = localStorage.getItem(KEY);
    if (v) return normalizeTheme(v);
  } catch {
    /* no storage */
  }
  return reducedMotion() ? 'none' : 'aurora';
}

export function setVisual(id: ThemeId) {
  theme = id;
  try {
    localStorage.setItem(KEY, id);
  } catch {
    /* private window: it lasts the visit */
  }
  for (const l of listeners) l();
}

export function cycleVisual() {
  setVisual(nextTheme(theme ?? read(), true));
}

export function useVisual(): ThemeId {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => (theme ??= read()),
    () => 'none',
  );
}

/** h steps through milkdrop's presets while it's the visual showing */
export function stepMilkdrop(back: boolean) {
  if ((theme ?? read()) !== 'milkdrop') return;
  if (back) milkdrop.previous();
  else milkdrop.next();
}

const EVERY_WORDS: Record<Every, string> = {
  0: 'Never',
  15: 'Every 15 seconds',
  30: 'Every 30 seconds',
  60: 'Every minute',
  song: 'With each song',
};

/** milkdrop's own rows of the menu, on top while it's showing */
function useMilkdropOptions(on: boolean): MenuOption[] {
  const m = useSyncExternalStore(milkdrop.subscribe, milkdrop.getState, milkdrop.getState);
  if (!on) return [];
  if (m.status === 'failed')
    return [
      {
        key: '__md_failed__',
        label: "MilkDrop doesn't run here",
        detail: 'It needs WebGL 2, or its files did not load',
        group: 'MilkDrop',
        keepOpen: true,
        onSelect: () => undefined,
      },
    ];
  return [
    {
      key: '__md_next__',
      label: 'Next preset',
      hint: 'H',
      detail: m.name || 'Loading…',
      group: 'MilkDrop',
      keepOpen: true,
      onSelect: milkdrop.next,
    },
    {
      key: '__md_back__',
      label: 'Previous preset',
      hint: 'Shift H',
      keepOpen: true,
      onSelect: milkdrop.previous,
    },
    {
      key: '__md_fav__',
      label: m.favourite ? 'Remove from favourites' : 'Add to favourites',
      keepOpen: true,
      onSelect: milkdrop.toggleFavourite,
    },
    ...(m.favourites
      ? [
          {
            key: '__md_only__',
            label: `Only favourites (${m.favourites})`,
            selected: m.onlyFavourites,
            keepOpen: true,
            onSelect: () => milkdrop.setOnlyFavourites(!m.onlyFavourites),
          },
        ]
      : []),
    {
      key: '__md_every__',
      label: 'Change preset',
      detail: EVERY_WORDS[m.every],
      keepOpen: true,
      onSelect: () => milkdrop.setEvery(EVERY[(EVERY.indexOf(m.every) + 1) % EVERY.length]),
    },
  ];
}

export function VisualsMenu() {
  const current = useVisual();
  const movingBg = useMovingBg();
  const presets = useMilkdropOptions(current === 'milkdrop');
  return (
    <PopMenu
      label="Visuals"
      title="Visuals (v)"
      below
      icon={<VisualsIcon />}
      options={[
        ...presets,
        {
          key: '__drift__',
          group: presets.length ? 'Background' : undefined,
          label: movingBg ? 'Moving background: On' : 'Moving background: Off',
          detail: 'Cover palette drifts slowly (respects reduced motion)',
          selected: movingBg,
          keepOpen: true,
          onSelect: () => setMovingBg(!movingBg),
        },
        ...THEMES.map((t, i) => ({
          key: t.id,
          group: presets.length && !i ? 'Visuals' : undefined,
          label: t.name,
          detail: t.id === 'none' ? 'Just the cover’s colours' : t.blurb,
          selected: t.id === current,
          keepOpen: true,
          onSelect: () => setVisual(t.id),
        })),
      ]}
    />
  );
}

export function Visuals({
  art,
  music,
  title,
}: {
  art: string | null;
  music: boolean;
  /** the song: some visuals write it, milkdrop can change with it */
  title?: string;
}) {
  const root = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const viz = useRef<Visualizer | null>(null);
  const current = useVisual();
  const movingBg = useMovingBg();
  const on = music && current !== 'none';

  // the visuals: made while they're on, gone when they're off
  useEffect(() => {
    if (!on || !canvas.current) return;
    const engine = getEngine();
    const v = new Visualizer(canvas.current, {
      // asked for here, after the click that opened this view: the audio context may start
      analyser: () => engine.analyser(),
      playing: () => engine.getState().status === 'playing',
    });
    v.setReducedMotion(reducedMotion());
    viz.current = v;
    v.start();
    return () => {
      v.destroy();
      viz.current = null;
    };
  }, [on]);

  useEffect(() => {
    if (on) viz.current?.setTheme(current);
  }, [on, current]);

  useEffect(() => {
    if (on) viz.current?.setTitle(title ?? '');
  }, [on, title]);

  // the cover: its colours tint everything; the painters that draw it get it too
  useEffect(() => {
    const view = root.current?.parentElement;
    if (!art || !view) return;
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.decoding = 'async';
    let gone = false;
    let tries = 0;
    img.onerror = () => {
      // the library's art may be fetched on first ask: try again a moment later
      if (gone || !canRetryArt(art) || tries >= 3) return;
      tries += 1;
      window.setTimeout(() => {
        if (!gone) img.src = retryArt(art, tries);
      }, 1500 * tries);
    };
    img.onload = () => {
      if (gone) return;
      const colors = ambientColorsFromImage(img);
      if (colors) {
        view.style.setProperty('--amb-rgb', `${colors.main.r}, ${colors.main.g}, ${colors.main.b}`);
        view.style.setProperty(
          '--amb2-rgb',
          `${colors.accent.r}, ${colors.accent.g}, ${colors.accent.b}`,
        );
        viz.current?.setPalette(colors.main, colors.accent);
      }
      viz.current?.setArt(img);
    };
    img.src = art;
    return () => {
      gone = true;
    };
  }, [art, on]);

  return (
    <div ref={root} className={s.bg} aria-hidden="true">
      <div className={s.bgTint} data-drift={movingBg && !reducedMotion() ? 'true' : undefined} />
      {art ? <RetryImg className={s.bgArt} src={art} alt="" /> : null}
      {on ? <canvas ref={canvas} className={s.bgCanvas} data-visual={current} /> : null}
    </div>
  );
}

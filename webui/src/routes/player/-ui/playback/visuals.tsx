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

import { loadCover } from '../../-skins/cover';
import { DEFAULT_SKIN } from '../../-skins/shelf';
import { skins, useSkins } from '../../-skins/store';
import { RetryImg } from '../retry-img';
import { VisualsIcon } from './icons';
import { PopMenu, type MenuOption } from './menu';
import s from './music-view.module.css';
import { setOrbit, useOrbit } from './orbit';
import { getEngine } from './use-player';

/** a skin has its own background: a visual goes behind one only when it's picked there */
const KEYS = { cover: 'ss-player:visual', skin: 'ss-player:skin_visual' } as const;
type Under = keyof typeof KEYS;
const under = (): Under => (skins.get().on === DEFAULT_SKIN ? 'cover' : 'skin');
const DRIFT_KEY = 'ss-player:moving_bg';
const theme: Partial<Record<Under, ThemeId>> = {};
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

function read(at: Under): ThemeId {
  try {
    const v = localStorage.getItem(KEYS[at]);
    if (v) return normalizeTheme(v);
  } catch {
    /* no storage */
  }
  return at === 'skin' || reducedMotion() ? 'none' : 'aurora';
}

const picked = (at: Under = under()): ThemeId => (theme[at] ??= read(at));

export function setVisual(id: ThemeId) {
  const at = under();
  theme[at] = id;
  try {
    localStorage.setItem(KEYS[at], id);
  } catch {
    /* private window: it lasts the visit */
  }
  for (const l of listeners) l();
}

export function cycleVisual() {
  setVisual(nextTheme(picked(), true));
}

export function useVisual(): ThemeId {
  useSkins();
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => picked(),
    () => 'none',
  );
}

/** h steps through milkdrop's presets while it's the visual showing */
export function stepMilkdrop(back: boolean) {
  if (picked() !== 'milkdrop') return;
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

/** every visual, and what the one that's on can do. the ring is offered where
 * a song goes on endlessly and its cover is there to make room */
export function useVisualOptions(ring = false): MenuOption[] {
  const current = useVisual();
  const skinned = useSkins().on !== DEFAULT_SKIN;
  const movingBg = useMovingBg();
  const presets = useMilkdropOptions(current === 'milkdrop');
  const orbit = useOrbit();
  return [
    ...(ring
      ? [
          {
            key: '__orbit__',
            label: orbit ? 'Endless ring: On' : 'Endless ring: Off',
            detail: 'The whole song and every place it can jump',
            selected: orbit,
            keepOpen: true,
            onSelect: () => setOrbit(!orbit),
          },
        ]
      : []),
    ...presets,
    // a skin's background moves by itself
    ...(skinned && current === 'none'
      ? []
      : [
          {
            key: '__drift__',
            group: presets.length ? 'Background' : undefined,
            label: movingBg ? 'Moving background: On' : 'Moving background: Off',
            detail: 'Cover palette drifts slowly (respects reduced motion)',
            selected: movingBg,
            keepOpen: true,
            onSelect: () => setMovingBg(!movingBg),
          },
        ]),
    ...THEMES.map((t, i) => ({
      key: t.id,
      group: presets.length && !i ? 'Visuals' : undefined,
      label: t.name,
      detail: t.id !== 'none' ? t.blurb : skinned ? 'The skin’s own' : 'Just the cover’s colours',
      selected: t.id === current,
      keepOpen: true,
      onSelect: () => setVisual(t.id),
    })),
  ];
}

export function VisualsMenu({ ring }: { ring?: boolean }) {
  return (
    <PopMenu
      label="Visuals"
      title="Visuals (v)"
      below
      icon={<VisualsIcon />}
      options={useVisualOptions(ring)}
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
    return loadCover(art, (img) => {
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
    });
  }, [art, on]);

  return (
    <div ref={root} className={s.bg} aria-hidden="true">
      <div className={s.bgTint} data-drift={movingBg && !reducedMotion() ? 'true' : undefined} />
      {art ? <RetryImg className={s.bgArt} src={art} alt="" /> : null}
      {on ? <canvas ref={canvas} className={s.bgCanvas} data-visual={current} /> : null}
    </div>
  );
}

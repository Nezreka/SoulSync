/** the song's cover as a picture to draw with, and its two colours */

import { useEffect, useRef, useState } from 'react';

import { ambientColorsFromImage, type AmbientColors } from '@/lib/visualizer';

import { canRetryArt, retryArt } from '../-lib/images';
import { OURS } from './color';

/** load ``art``. stops, and says nothing more, when what it gives back is called */
export function loadCover(art: string, done: (img: HTMLImageElement) => void): () => void {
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
    if (!gone) done(img);
  };
  img.src = art;
  return () => {
    gone = true;
  };
}

export interface Cover {
  img: HTMLImageElement | null;
  colors: AmbientColors;
}

const STEPS = 10;
const between = (a: AmbientColors, b: AmbientColors, k: number): AmbientColors => {
  const part = (x: number, y: number) => Math.round(x + (y - x) * k);
  const one = (x: AmbientColors['main'], y: AmbientColors['main']) => ({
    r: part(x.r, y.r),
    g: part(x.g, y.g),
    b: part(x.b, y.b),
  });
  return { main: one(a.main, b.main), accent: one(a.accent, b.accent) };
};

/** the cover once it's here. its colours ease over from the song before */
export function useCover(art: string | null, on: boolean, still: boolean): Cover {
  const [cover, setCover] = useState<Cover>({ img: null, colors: OURS });
  const shown = useRef(cover.colors);
  useEffect(() => {
    if (!on) return;
    let timer = 0;
    const go = (img: HTMLImageElement | null, to: AmbientColors) => {
      const from = shown.current;
      window.clearInterval(timer);
      let step = still ? STEPS : 1;
      const next = () => {
        shown.current = step >= STEPS ? to : between(from, to, step / STEPS);
        setCover({ img, colors: shown.current });
        if (step++ >= STEPS) window.clearInterval(timer);
      };
      next();
      if (!still) timer = window.setInterval(next, 60);
    };
    if (!art) {
      go(null, OURS);
      return () => window.clearInterval(timer);
    }
    const stop = loadCover(art, (img) => go(img, ambientColorsFromImage(img) ?? OURS));
    return () => {
      stop();
      window.clearInterval(timer);
    };
  }, [art, on, still]);
  return cover;
}

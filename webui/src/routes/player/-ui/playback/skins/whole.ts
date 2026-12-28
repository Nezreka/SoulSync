/** what the skins that are the whole player have in common: what they're given,
 *  the room they have, and the clock everything on them moves by */

import { useQuery } from '@tanstack/react-query';
import { type RefObject, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import type { PlayerState } from '../../../-engine/engine';
import type { QualityChipInfo } from '../../../-lib/audio-quality';
import type { Look } from '../../../-skins/look';
import type { SeekMark } from '../seek-bar';

import { parseLrc, stanzas } from '../../../-lib/lyrics';
import { lyricsQuery } from '../../../-player.api';
import { Motor } from '../../../-skins/desktop/motor';
import { getEngine } from '../use-player';

export interface WholeProps {
  state: PlayerState;
  look: Look;
  /** the cover, once it's here */
  art: HTMLImageElement | null;
  /** how loud the song is along its length, 0 to 1 */
  wave: readonly number[];
  marks: readonly SeekMark[];
  quality: QualityChipInfo | null;
  /** what it's doing, when that's more than playing: finding a file, an error, who's listening too */
  word: string | null;
  /** less motion was asked for */
  still: boolean;
  /** nobody has touched anything for a while */
  resting: boolean;
  /** the second a hand holds the song at */
  held: number | null;
  onHold: (seconds: number | null) => void;
  /** it gets every key first, and says whether it took it */
  keys: RefObject<((e: KeyboardEvent) => boolean) | null>;
  onClose: () => void;
  onSkins: () => void;
  onEq: () => void;
  onStats: () => void;
}

/** the room there is, in css pixels, and how sharp the screen is */
export function useRoom(ref: RefObject<HTMLElement | null>) {
  const [room, setRoom] = useState({ w: 0, h: 0, sharp: 1 });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const read = () => {
      const w = el.clientWidth || window.innerWidth;
      const h = el.clientHeight || window.innerHeight;
      const sharp = window.devicePixelRatio || 1;
      setRoom((r) => (r.w === w && r.h === h && r.sharp === sharp ? r : { w, h, sharp }));
    };
    read();
    const seen = new ResizeObserver(read);
    seen.observe(el);
    window.addEventListener('resize', read);
    return () => {
      seen.disconnect();
      window.removeEventListener('resize', read);
    };
  }, [ref]);
  return room;
}

/** the clock of what moves to the song. ``every``: see the motor */
export function useMotor(
  { state, wave, still }: Pick<WholeProps, 'state' | 'wave' | 'still'>,
  every?: number,
): Motor {
  const kept = useRef<Motor>(null);
  kept.current ??= new Motor(getEngine(), every);
  const motor = kept.current;
  const playing = state.status === 'playing' || state.status === 'buffering';
  useEffect(() => {
    const at = state.duration > 0 ? state.position / state.duration : 0;
    motor.playing = playing;
    motor.still = still;
    motor.quiet = wave.length ? wave[Math.min(wave.length - 1, Math.floor(at * wave.length))] : 0.5;
    if (playing) return;
    motor.wake();
  });
  useEffect(() => motor.wake(), [motor, playing, still]);
  return motor;
}

/** the covers of the queue, the one playing first */
export function useCovers({ queue, item }: PlayerState): readonly string[] {
  return useMemo(() => {
    const { items, index } = queue;
    const all = [item!, ...items.slice(index + 1), ...items.slice(0, Math.max(0, index))];
    const urls = all.map((i) => i.artwork).filter((u): u is string => !!u);
    return [...new Set(urls)].slice(0, 8);
  }, [queue, item]);
}

/** the words of the song */
export function useSung(item: NonNullable<WholeProps['state']['item']>) {
  const { data } = useQuery({
    ...lyricsQuery(item.id, item.missing ? item : null),
    enabled: item.type === 'track',
  });
  return useMemo(() => {
    const lines = data?.success ? parseLrc(data.enhanced || data.synced) : [];
    return { lines, letter: lines.length || !data?.success ? [] : stanzas(data.plain) };
  }, [data]);
}

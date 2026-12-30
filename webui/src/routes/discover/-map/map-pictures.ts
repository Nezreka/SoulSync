/**
 * pictures for the artists on the screen, asked for in handfuls. what came
 * once is kept for as long as the page is open: the same artists are on
 * several of the maps
 */

import { useEffect, useReducer } from 'react';

import type { Dot } from './scene';

import { askPictures } from './map-api';

const known = new Map<string, string | null>();
const asking = new Map<string, Promise<void>>();

/** the ones already known, without asking */
export function recall(dots: Dot[]) {
  for (const dot of dots) if (dot.pic === undefined) dot.pic = known.get(dot.key);
}

export async function bringPictures(dots: Dot[]): Promise<void> {
  recall(dots);
  const lacking = dots.filter((d) => d.pic === undefined);
  const fresh = lacking.filter((d) => !asking.has(d.key));
  if (fresh.length) {
    const job = fetchThem(fresh).finally(() => {
      for (const dot of fresh) asking.delete(dot.key);
    });
    for (const dot of fresh) asking.set(dot.key, job);
  }
  await Promise.all(lacking.map((d) => asking.get(d.key) ?? Promise.resolve()));
  recall(lacking);
}

async function fetchThem(dots: Dot[]) {
  for (let i = 0; i < dots.length; i += 60) {
    const some = dots.slice(i, i + 60);
    try {
      const found = await askPictures(
        some.filter((d) => d.id !== null).map((d) => d.id!),
        some.filter((d) => d.id === null).map((d) => d.name),
      );
      for (const d of some) {
        known.set(d.key, (d.id === null ? found.names[d.name] : found.ids[String(d.id)]) ?? null);
      }
    } catch {
      // their first letter stands there instead, and the next one who looks asks again
      for (const d of some) d.pic = null;
    }
  }
}

/** brings the pictures of a list, and draws it again when they came */
export function usePictures(dots: Dot[]) {
  const [, came] = useReducer((n: number) => n + 1, 0);
  const keys = dots.map((d) => d.key).join('|');
  useEffect(() => {
    if (dots.every((d) => d.pic !== undefined)) return undefined;
    let here = true;
    void bringPictures(dots).then(() => here && came());
    return () => {
      here = false;
    };
    // the same people in another array are nobody new
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keys]);
}

/** for the tests */
export const forgetPictures = () => known.clear();

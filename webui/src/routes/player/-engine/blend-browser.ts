/** the sound between two songs, from the server and decoded (blend.ts) */

import { apiClient } from '@/app/api-client';
import { appURL } from '@/platform/url-base';

import type { Blend, BlendInfo } from './blend';

import { BLEND_LONGEST } from './blend';

interface Answer extends Partial<BlendInfo> {
  success: boolean;
  ready?: boolean;
  url?: string;
}

/** it's a few seconds' work: how often to ask whether it's there (ms) */
const EVERY = 2_000;
const TRIES = 30;

export interface BlendAsk {
  from: string;
  to: string;
  /** how far each song is turned up or down (dB) */
  fromDb: number;
  toDb: number;
  /** still these two songs? */
  wanted: () => boolean;
}

/** null: nothing goes between these two, or it couldn't be had */
export async function fetchBlend(ctx: BaseAudioContext, ask: BlendAsk): Promise<Blend | null> {
  for (let n = 0; n < TRIES; n++) {
    if (n) await new Promise((ok) => setTimeout(ok, EVERY));
    if (!ask.wanted()) return null;
    const said = await apiClient
      .get(`player/music/blend/${ask.from}/${ask.to}`, {
        searchParams: {
          mode: 'dj',
          longest: BLEND_LONGEST,
          from_db: ask.fromDb.toFixed(1),
          to_db: ask.toDb.toFixed(1),
        },
        timeout: 15_000,
      })
      .json<Answer>();
    if (!said.ready) continue;
    if (!said.url || (said.kind !== 'beat' && said.kind !== 'fade')) return null;
    const res = await fetch(appURL(said.url), { credentials: 'same-origin' });
    if (!res.ok || !ask.wanted()) return null;
    return { info: said as BlendInfo, sound: await ctx.decodeAudioData(await res.arrayBuffer()) };
  }
  return null;
}

/** endless in this browser: the server's plan for the song, and its sound in memory */

import { apiClient, readJson } from '@/app/api-client';

import type { PlayItem } from './types';

import { getCachedTrackBlob, browserTrackUrl } from './crossfade';
import { type EndlessOut, type EndlessPlan, EndlessSound } from './endless';

const ASK_AGAIN_MS = 2_500;

export interface EndlessAsk {
  item: PlayItem;
  out: EndlessOut | null;
  /** the song moved on by itself to ``at`` */
  landed: (at: number) => void;
  /** is it still this song, and still endless? */
  wanted: () => boolean;
  /** the server has to listen through it first */
  finding: () => void;
}

/** the song, ready to go on forever, or why it can't. '' when nobody waits any more */
export async function endlessSound(ask: EndlessAsk): Promise<EndlessSound | string> {
  const { item, out, wanted } = ask;
  if (item.missing || !/^\d+$/.test(item.id)) return 'not_here';
  if (!out) return 'no_web_audio';
  let plan: EndlessPlan & { ready: boolean };
  for (let said = false; ; ) {
    plan = await readJson(apiClient.get(`player/music/endless/${item.id}`));
    if (!wanted()) return '';
    if (plan.ready) break;
    if (!said) ask.finding();
    said = true;
    await new Promise((done) => setTimeout(done, ASK_AGAIN_MS));
    if (!wanted()) return '';
  }
  if (!plan.suited) return plan.why ?? 'nothing_alike';
  const blob = getCachedTrackBlob(item.id) ?? (await fetched(item.id));
  if (!wanted()) return '';
  const song = await out.ctx.decodeAudioData(await blob.arrayBuffer());
  return wanted() ? new EndlessSound(out, song, plan, ask.landed) : '';
}

async function fetched(id: string): Promise<Blob> {
  const r = await fetch(browserTrackUrl(id), { credentials: 'same-origin' });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.blob();
}

export const FINDING =
  'Listening for places where this song can go on from itself. It plays on meanwhile';

/** why a song just repeats, for the person who asked for endless */
export function whyNot(why: string): string {
  if (why === 'short') return 'This song is too short for Endless, so it repeats';
  if (why === 'long') return 'This song is too long for Endless, so it repeats';
  if (why === 'no_beat') return 'This song has no steady beat for Endless, so it repeats';
  if (why === 'nothing_alike')
    return 'No two parts of this song are alike enough for Endless, so it repeats';
  if (why === 'not_here') return 'Endless needs a song from your library, so this one repeats';
  if (why === 'no_web_audio') return "This browser can't do Endless, so the song repeats";
  return "Endless didn't work for this song, so it repeats";
}

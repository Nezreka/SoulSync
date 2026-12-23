/** "get it" for a song that isn't in the library: onto this profile's
 *  wishlist, or asked for, whichever it may do */

import type { PlayItem } from '../../-engine/types';

import { requestMusicTrack } from '../../-player.api';
import { notify } from '../notice';

type Song = Pick<PlayItem, 'title' | 'subtitle' | 'parentTitle' | 'duration' | 'artwork'>;

const SAID = {
  wishlist: 'is on your wishlist',
  requested: 'was asked for',
  owned: 'is in your library already',
} as const;

export async function getSong(item: Song): Promise<boolean> {
  const res = await requestMusicTrack({
    title: item.title,
    artist: item.subtitle ?? '',
    album: item.parentTitle ?? null,
    duration_ms: item.duration ? Math.round(item.duration * 1000) : null,
    image_url: item.artwork ?? null,
  }).catch(() => ({ state: 'error' as const, message: "Couldn't get that song. Try again." }));
  if (res.state === 'error') notify(res.message, 'error');
  else notify(`${item.title} ${SAID[res.state]}`);
  return res.state !== 'error';
}

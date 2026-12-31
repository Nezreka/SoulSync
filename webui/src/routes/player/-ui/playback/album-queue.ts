/**
 * an album as a queue, for a play button that isn't on its page: a card, a
 * menu, a shared card. with the songs that aren't in the library, when this
 * profile plays those.
 */

import type { QueryClient } from '@tanstack/react-query';

import type { PlayItem } from '../../-engine/types';
import type { LibAlbumDetail } from '../../-player.types';

import { playsMissingSongs } from '../../-lib/missing-songs';
import { albumItems } from '../../-lib/play-items';
import { albumQuery, playerSettingsQuery } from '../../-player.api';

/** an album nobody has a song of gets its track list when it's first asked for */
const WAIT_MS = 15_000;
const EVERY_MS = 1000;

export async function fetchAlbumQueue(
  client: QueryClient,
  id: number,
): Promise<{ album: LibAlbumDetail | null; items: PlayItem[] }> {
  const mine = await client.fetchQuery(playerSettingsQuery()).catch(() => null);
  const missing = playsMissingSongs(mine?.settings);
  let album = await client.fetchQuery(albumQuery(id));
  let items = album ? albumItems(album, missing) : [];
  const until = Date.now() + WAIT_MS;
  while (
    missing &&
    !items.length &&
    album?.tracklist_sync?.status === 'pending' &&
    Date.now() < until
  ) {
    await new Promise((done) => setTimeout(done, EVERY_MS));
    album = await client.fetchQuery({ ...albumQuery(id), staleTime: 0 });
    items = album ? albumItems(album, missing) : [];
  }
  return { album, items };
}

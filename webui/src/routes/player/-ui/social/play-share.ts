/**
 * what was sent: where its page is, and playing it (from the moment it was
 * sent from, or from the start). an episode plays on into the show.
 */

import { useQueryClient } from '@tanstack/react-query';

import type { PlayItem } from '../../-engine/types';
import type { Share } from '../../-player.types';

import { remoteImage } from '../../-lib/images';
import { albumItems, bookItem, episodeItems, movieItem } from '../../-lib/play-items';
import { youtubeVideoHref } from '../../-lib/rails';
import { albumQuery, booksQuery, movieDetailQuery, showDetailQuery } from '../../-player.api';
import { usePlayTitle } from '../playback/play-title';
import { playItems } from '../playback/use-player';

type Sent = Pick<
  Share,
  'item_type' | 'item_id' | 'parent_id' | 'title' | 'subtitle' | 'artwork' | 'at'
>;

/** the title's page in the player, when it has one */
export function shareHref(s: Sent): string | null {
  const id = encodeURIComponent(s.item_id);
  switch (s.item_type) {
    case 'movie':
      return `/player/movies/${id}`;
    case 'show':
      return `/player/tv/${id}`;
    case 'episode':
      return s.parent_id ? `/player/tv/${s.parent_id}/episode/${id}` : null;
    case 'album':
      return `/player/music/album/${id}`;
    case 'track':
      return s.parent_id ? `/player/music/album/${s.parent_id}` : null;
    case 'audiobook':
      return `/player/audiobooks/${id}`;
    case 'podcast_episode':
      return s.parent_id ? `/player/podcasts/${encodeURIComponent(s.parent_id)}` : null;
    case 'youtube':
      return youtubeVideoHref(s.item_id, s.parent_id) ?? null;
  }
  return null;
}

/** a podcast episode needs its feed's audio url, which a share doesn't carry */
export const canPlayShare = (s: Sent) => s.item_type !== 'podcast_episode';

export function usePlayShare() {
  const queryClient = useQueryClient();
  const playTitle = usePlayTitle();
  /** ``fromMoment``: start where it was sent from; else from the start */
  return async (s: Sent, fromMoment: boolean): Promise<boolean> => {
    const startAt = fromMoment && s.at != null ? s.at : 0;
    const opts = { startAt };
    const plain = (type: PlayItem['type']): PlayItem => ({
      type,
      id: s.item_id,
      title: s.title,
      subtitle: s.subtitle ?? undefined,
      artwork: remoteImage(s.artwork),
      backdrop: remoteImage(s.artwork, 'hero'),
      href: shareHref(s) ?? undefined,
      parentId: s.parent_id ?? undefined,
    });
    switch (s.item_type) {
      case 'movie': {
        const id = Number(s.item_id);
        const m = await queryClient.fetchQuery(movieDetailQuery(id));
        playItems([movieItem({ id, title: m.title, year: m.year })], 0, opts);
        return true;
      }
      case 'show':
        await playTitle('show', Number(s.item_id));
        return true;
      case 'episode': {
        const showId = Number(s.parent_id);
        if (Number.isFinite(showId) && showId > 0) {
          const show = await queryClient.fetchQuery(showDetailQuery(showId));
          const queue = episodeItems(
            { id: showId, title: show.title },
            show.seasons ?? [],
            Number(s.item_id),
          );
          if (queue.length && queue[0].id === s.item_id) {
            playItems(queue, 0, opts);
            return true;
          }
        }
        playItems([plain('episode')], 0, opts);
        return true;
      }
      case 'album': {
        const album = await queryClient.fetchQuery(albumQuery(Number(s.item_id)));
        const queue = album ? albumItems(album) : [];
        if (queue.length) playItems(queue);
        return queue.length > 0;
      }
      case 'audiobook': {
        const books = await queryClient.fetchQuery(booksQuery());
        const book = books.find((b) => b.asin === s.item_id);
        playItems([book ? bookItem(book) : plain('audiobook')], 0, opts);
        return true;
      }
      case 'track':
      case 'youtube':
        playItems([plain(s.item_type)], 0, opts);
        return true;
    }
    return false;
  };
}

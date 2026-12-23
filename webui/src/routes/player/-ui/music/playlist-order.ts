/** pinning playlists and putting them in your own order, from anywhere in the player */

import { useQueryClient } from '@tanstack/react-query';

import { shelfOrder, withOrder, withoutOrder } from '@/features/playlists/own-order';

import { playlistsQuery, type PlaylistSummary } from '../../-player.api';
import { notify } from '../notice';

export function usePlaylistOrder() {
  const queryClient = useQueryClient();
  const { queryKey } = playlistsQuery();
  const redraw = (change: (list: PlaylistSummary[]) => PlaylistSummary[]) =>
    queryClient.setQueryData(playlistsQuery().queryKey, (was) =>
      was ? { ...was, yours: change(was.yours), mirrored: change(was.mirrored) } : was,
    );

  return {
    pin: async (p: Pick<PlaylistSummary, 'id' | 'name' | 'pinned'>) => {
      try {
        const now = await shelfOrder.pin(p.id, !p.pinned);
        redraw((list) => list.map((x) => (x.id === p.id ? { ...x, ...now } : x)));
        void queryClient.invalidateQueries({ queryKey: ['player', 'playlist', p.id] });
        notify(now.pinned ? `${p.name} is pinned to the top` : `${p.name} is unpinned`);
      } catch {
        notify(`Couldn't ${p.pinned ? 'unpin' : 'pin'} ${p.name}. Try again.`, 'error');
      }
    },
    save: async (ids: number[]) => {
      redraw((list) => withOrder(list, ids));
      try {
        await shelfOrder.save(ids);
      } catch {
        notify("Couldn't save that order. Try again.", 'error');
        void queryClient.invalidateQueries({ queryKey });
      }
    },
    reset: async (ids: number[]) => {
      try {
        await shelfOrder.clear(ids);
        redraw((list) => withoutOrder(list, ids));
      } catch {
        notify("Couldn't reset your order. Try again.", 'error');
      }
    },
  };
}

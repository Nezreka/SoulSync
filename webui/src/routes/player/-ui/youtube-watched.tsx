/**
 * youtube gets the watched tools a show has: mark a video watched or not
 * from its card menu, mark a whole channel (it asks first, it's every video),
 * and the menu says which way it goes from the card's own check.
 */

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, type ReactNode } from 'react';

import type { RailCard } from '../-lib/rails';
import type { CardAction } from './kit';

import { markWatched } from '../-player.api';
import { styles as s } from './kit';
import { notifyError } from './notice';
import { ConfirmSheet } from './sheet';
import { useYoutubeWatchlistActions } from './watchlist';

/** the video a card is and whether its check says watched; null for any other card */
export function ytCardWatched(card: RailCard): { id: string; watched: boolean } | null {
  // yt: the youtube pages' cards, youtube: home's row. a continue card has a
  // source and its own "mark as finished" already
  const m = /^(?:yt|youtube):(.+)$/.exec(card.key);
  if (!m || card.source) return null;
  return { id: m[1], watched: card.have === 'Watched' };
}

/** mark youtube watched or not, then every page showing it catches up */
export function useMarkYoutubeWatched() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (v: { type: 'youtube' | 'youtube_channel'; ids: string[]; watched: boolean }) =>
      markWatched(v.type, v.ids, v.watched),
    onError: notifyError("Couldn't save that"),
    // the youtube pages, the catalog's row, continue watching
    onSettled: () => void queryClient.invalidateQueries({ queryKey: ['player'] }),
  });
}

/** a youtube card's menu: the watchlist, then watched or not */
export function useYoutubeCardActions(): (card: RailCard) => CardAction[] {
  const watchlist = useYoutubeWatchlistActions();
  const mark = useMarkYoutubeWatched();
  return (card) => {
    const out = watchlist(card);
    const v = ytCardWatched(card);
    if (v)
      out.push({
        label: v.watched ? 'Mark unwatched' : 'Mark watched',
        onSelect: () => mark.mutate({ type: 'youtube', ids: [v.id], watched: !v.watched }),
      });
    return out;
  };
}

/** the words for marking a whole channel, from how many are left */
export function channelMarkWords(unwatched: number, total: number) {
  const allWatched = total > 0 && unwatched === 0;
  return {
    allWatched,
    label: allWatched ? 'Mark all unwatched' : 'Mark all watched',
    title: allWatched ? 'Mark the channel unwatched?' : 'Mark the channel watched?',
    body: allWatched
      ? `All ${total.toLocaleString()} videos go back to unwatched, and where you were in each is forgotten.`
      : `${unwatched.toLocaleString()} unwatched ${unwatched === 1 ? 'video gets' : 'videos get'} a check, the ones SoulSync hasn't listed on the page too.`,
  };
}

/** "mark the whole channel" with the ask before it: open it, and the sheet to draw */
export function useChannelWatchedConfirm(): [
  (channel: { id: string; title: string; unwatched: number; total: number }) => void,
  ReactNode,
] {
  const mark = useMarkYoutubeWatched();
  const [asking, setAsking] = useState<{
    id: string;
    title: string;
    unwatched: number;
    total: number;
  } | null>(null);
  const words = asking ? channelMarkWords(asking.unwatched, asking.total) : null;
  const sheet =
    asking && words ? (
      <ConfirmSheet
        title={words.title}
        confirm={words.label}
        busy={mark.isPending}
        onClose={() => setAsking(null)}
        onConfirm={() =>
          mark.mutate(
            { type: 'youtube_channel', ids: [asking.id], watched: !words.allWatched },
            { onSettled: () => setAsking(null) },
          )
        }
      >
        <p>
          <strong>{asking.title}</strong>: {words.body}
        </p>
      </ConfirmSheet>
    ) : null;
  return [setAsking, sheet];
}

/** the channel page's button beside play */
export function MarkChannelButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button type="button" className={s.btn} onClick={onClick} data-nav>
      {label}
    </button>
  );
}

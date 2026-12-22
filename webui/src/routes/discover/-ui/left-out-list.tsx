import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import {
  fetchLeftOut,
  LEFT_OUT_KEY,
  letIn,
  type LeftOutItem,
} from '../../../features/left-out/left-out';

export const LEFT_OUT_HINT =
  "Plays of these stay in your history, stats and scrobbles. They don't shape your mixes, radio or recommendations. Add one from the menu of a song, an artist, a playlist or a mix.";

const KIND: Record<LeftOutItem['kind'], string> = {
  artist: 'Artist',
  track: 'Song',
  playlist: 'Playlist',
  mix: 'Mix',
};

/**
 * What you keep out of your recommendations, in the Blocked Artists modal:
 * where you manage what discovery goes by.
 */
export function LeftOutList() {
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: LEFT_OUT_KEY, queryFn: fetchLeftOut });
  const [busy, setBusy] = useState<number | null>(null);
  const items = query.data ?? [];

  const putBack = async (item: LeftOutItem) => {
    setBusy(item.id);
    await letIn(queryClient, item);
    setBusy(null);
  };

  return (
    <section
      className="discover-blacklist-modal-list"
      data-left-out=""
      aria-label="Kept out of your recommendations"
    >
      <h3 className="discover-blacklist-name">Kept out of your recommendations</h3>
      <p className="discover-blacklist-date">{LEFT_OUT_HINT}</p>
      {query.isError ? (
        <div className="discover-blacklist-empty">Couldn&apos;t load this list</div>
      ) : items.length === 0 ? (
        <div className="discover-blacklist-empty">
          {query.isPending ? 'Loading...' : 'Everything you play counts'}
        </div>
      ) : (
        items.map((item) => (
          <div key={item.id} className="discover-blacklist-item">
            <span className="discover-blacklist-name">
              {item.kind === 'track' && item.artist ? `${item.name} by ${item.artist}` : item.name}
            </span>
            <span className="discover-blacklist-date">{KIND[item.kind]}</span>
            <button
              type="button"
              className="discover-blacklist-remove"
              title={`Use ${item.name} in my recommendations again`}
              aria-label={`Use ${item.name} in my recommendations again`}
              disabled={busy === item.id}
              onClick={() => void putBack(item)}
            >
              ✕
            </button>
          </div>
        ))
      )}
    </section>
  );
}

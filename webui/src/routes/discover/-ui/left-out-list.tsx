import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { useTranslation } from '@/i18n';

import {
  fetchLeftOut,
  LEFT_OUT_KEY,
  letIn,
  type LeftOutItem,
} from '../../../features/left-out/left-out';

export const LEFT_OUT_HINT =
  "Plays of these stay in your history, stats and scrobbles. They don't shape your mixes, radio or recommendations. Add one from the menu of a song, an artist, a playlist or a mix.";

const KIND_KEYS: Record<LeftOutItem['kind'], string> = {
  artist: 'discover.leftOut.kindArtist',
  track: 'discover.leftOut.kindSong',
  playlist: 'discover.leftOut.kindPlaylist',
  mix: 'discover.leftOut.kindMix',
};

const KIND_FALLBACK: Record<LeftOutItem['kind'], string> = {
  artist: 'Artist',
  track: 'Song',
  playlist: 'Playlist',
  mix: 'Mix',
};

/**
 * What your taste isn't learned from, in the Blocked Artists modal:
 * where you manage what discovery goes by.
 */
export function LeftOutList() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: LEFT_OUT_KEY, queryFn: fetchLeftOut });
  const [busy, setBusy] = useState<number | null>(null);
  const items = query.data ?? [];

  const putBack = async (item: LeftOutItem) => {
    setBusy(item.id);
    await letIn(queryClient, item);
    setBusy(null);
  };

  const title = t('discover.leftOut.title', { defaultValue: "Your taste isn't learned from" });
  return (
    <section className="discover-blacklist-modal-list" data-left-out="" aria-label={title}>
      <h3 className="discover-blacklist-heading">{title}</h3>
      <p className="discover-blacklist-hint">
        {t('discover.leftOut.hint', { defaultValue: LEFT_OUT_HINT })}
      </p>
      {query.isError ? (
        <div className="discover-blacklist-empty">
          {t('discover.leftOut.loadFailed', { defaultValue: "Couldn't load this list" })}
        </div>
      ) : items.length === 0 ? (
        <div className="discover-blacklist-empty">
          {query.isPending
            ? t('discover.leftOut.loading', { defaultValue: 'Loading...' })
            : t('discover.leftOut.empty', { defaultValue: 'Everything you play counts' })}
        </div>
      ) : (
        items.map((item) => {
          const putBackLabel = t('discover.leftOut.putBack', {
            defaultValue: 'Learn my taste from {{name}} again',
            name: item.name,
          });
          return (
            <div key={item.id} className="discover-blacklist-item">
              <span className="discover-blacklist-name">
                {item.kind === 'track' && item.artist
                  ? t('discover.leftOut.trackBy', {
                      defaultValue: '{{name}} by {{artist}}',
                      name: item.name,
                      artist: item.artist,
                    })
                  : item.name}
              </span>
              <span className="discover-blacklist-date">
                {t(KIND_KEYS[item.kind], { defaultValue: KIND_FALLBACK[item.kind] })}
              </span>
              <button
                type="button"
                className="discover-blacklist-remove"
                title={putBackLabel}
                aria-label={putBackLabel}
                disabled={busy === item.id}
                onClick={() => void putBack(item)}
              >
                ✕
              </button>
            </div>
          );
        })
      )}
    </section>
  );
}

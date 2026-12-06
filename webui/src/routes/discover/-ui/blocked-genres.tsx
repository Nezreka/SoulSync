import { QueryClientContext, useQuery } from '@tanstack/react-query';
import { useContext, useState } from 'react';

import { addGenreBlock, fetchGenreBlocks, removeGenreBlock } from '../-discover.api';

export const GENRE_BLOCKS_KEY = ['discover-genre-blocks'] as const;

export const GENRE_BLOCKS_HINT =
  'Never recommended: mixes, recipes, stations and shelves skip them. A genre takes its sub-genres too (metal takes black metal). Music you own stays.';

/**
 * Blocked genres, in the Blocked Artists modal: where you manage what
 * discovery avoids. Type one or pick from the genres your library uses most.
 */
export function BlockedGenres() {
  const queryClient = useContext(QueryClientContext);
  const query = useQuery({ queryKey: GENRE_BLOCKS_KEY, queryFn: fetchGenreBlocks });
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const blocked = query.data?.genres ?? [];
  const taken = new Set(blocked.map((g) => g.toLowerCase()));
  const draftKey = draft.trim().toLowerCase();
  const offered = (query.data?.suggestions ?? [])
    .filter((g) => !taken.has(g.toLowerCase()))
    .filter((g) => !draftKey || g.toLowerCase().includes(draftKey))
    .slice(0, 12);

  const change = (run: () => Promise<{ success?: boolean; error?: string }>, done: string) => {
    setBusy(true);
    run()
      .then((res) => {
        if (res.success === false) throw new Error(res.error || 'failed');
        window.showToast?.(done, 'success');
        setDraft('');
        void queryClient?.invalidateQueries({ queryKey: GENRE_BLOCKS_KEY });
        // shelves, mixes and recipes rebuild without it
        void queryClient?.invalidateQueries({ queryKey: ['discover'] });
      })
      .catch(() => window.showToast?.("Couldn't change it. Try again in a moment.", 'error'))
      .finally(() => setBusy(false));
  };
  const block = (genre: string) => {
    const g = genre.trim();
    if (g) change(() => addGenreBlock(g), `${g} won't be recommended`);
  };

  return (
    <section
      className="discover-blacklist-modal-list"
      data-genre-blocks=""
      aria-label="Blocked genres"
    >
      <h3 className="discover-blacklist-name">Blocked genres</h3>
      <p className="discover-blacklist-date">{GENRE_BLOCKS_HINT}</p>
      <form
        className="discover-blacklist-modal-search"
        onSubmit={(e) => {
          e.preventDefault();
          block(draft);
        }}
      >
        <input
          type="text"
          aria-label="Genre to block"
          placeholder="Type a genre to block..."
          autoComplete="off"
          value={draft}
          disabled={busy}
          onChange={(e) => setDraft(e.target.value)}
        />
      </form>
      {offered.length > 0 && (
        <div className="dbl-search-results" role="group" aria-label="Genres to pick from">
          {offered.map((g) => (
            <button
              key={g}
              type="button"
              className="dbl-search-item"
              disabled={busy}
              onClick={() => block(g)}
            >
              <span className="dbl-search-name">{g}</span>
              <span className="dbl-search-action">Block</span>
            </button>
          ))}
        </div>
      )}
      {query.isError ? (
        <div className="discover-blacklist-empty">Couldn&apos;t load the blocked genres</div>
      ) : blocked.length === 0 ? (
        <div className="discover-blacklist-empty">
          {query.isPending ? 'Loading...' : 'No blocked genres'}
        </div>
      ) : (
        blocked.map((g) => (
          <div key={g} className="discover-blacklist-item">
            <span className="discover-blacklist-name">{g}</span>
            <button
              type="button"
              className="discover-blacklist-remove"
              title={`Unblock ${g}`}
              aria-label={`Unblock ${g}`}
              disabled={busy}
              onClick={() => change(() => removeGenreBlock(g), `${g} can be recommended again`)}
            >
              ✕
            </button>
          </div>
        ))
      )}
    </section>
  );
}

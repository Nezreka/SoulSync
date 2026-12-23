import { QueryClientContext, useQuery } from '@tanstack/react-query';
import { useContext, useState } from 'react';

import { useTranslation } from '@/i18n';

import { addGenreBlock, fetchGenreBlocks, removeGenreBlock } from '../-discover.api';

export const GENRE_BLOCKS_KEY = ['discover-genre-blocks'] as const;

export const GENRE_BLOCKS_HINT =
  'Never recommended: mixes, recipes, stations and shelves skip them. A genre takes its sub-genres too (metal takes black metal). Music you own stays.';

/**
 * Blocked genres, in the Blocked Artists modal: where you manage what
 * discovery avoids. Type one or pick from the genres your library uses most.
 */
export function BlockedGenres() {
  const { t } = useTranslation();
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
      .catch(() =>
        window.showToast?.(
          t('discover.blockedGenres.changeFailed', {
            defaultValue: "Couldn't change it. Try again in a moment.",
          }),
          'error',
        ),
      )
      .finally(() => setBusy(false));
  };
  const block = (genre: string) => {
    const g = genre.trim();
    if (g)
      change(
        () => addGenreBlock(g),
        t('discover.blockedGenres.blockedToast', {
          genre: g,
          defaultValue: "{{genre}} won't be recommended",
        }),
      );
  };

  return (
    <section
      className="discover-blacklist-modal-list"
      data-genre-blocks=""
      aria-label={t('discover.blockedGenres.blockedGenres', {
        defaultValue: 'Blocked genres',
      })}
    >
      <h3 className="discover-blacklist-name">
        {t('discover.blockedGenres.blockedGenres', { defaultValue: 'Blocked genres' })}
      </h3>
      <p className="discover-blacklist-date">
        {t('discover.blockedGenres.hint', {
          defaultValue:
            'Never recommended: mixes, recipes, stations and shelves skip them. A genre takes its sub-genres too (metal takes black metal). Music you own stays.',
        })}
      </p>
      <form
        className="discover-blacklist-modal-search"
        onSubmit={(e) => {
          e.preventDefault();
          block(draft);
        }}
      >
        <input
          type="text"
          aria-label={t('discover.blockedGenres.genreToBlock', { defaultValue: 'Genre to block' })}
          placeholder={t('discover.blockedGenres.placeholder', {
            defaultValue: 'Type a genre to block...',
          })}
          autoComplete="off"
          value={draft}
          disabled={busy}
          onChange={(e) => setDraft(e.target.value)}
        />
      </form>
      {offered.length > 0 && (
        <div
          className="dbl-search-results"
          role="group"
          aria-label={t('discover.blockedGenres.genresToPick', {
            defaultValue: 'Genres to pick from',
          })}
        >
          {offered.map((g) => (
            <button
              key={g}
              type="button"
              className="dbl-search-item"
              disabled={busy}
              onClick={() => block(g)}
            >
              <span className="dbl-search-name">{g}</span>
              <span className="dbl-search-action">
                {t('discover.blockedGenres.block', { defaultValue: 'Block' })}
              </span>
            </button>
          ))}
        </div>
      )}
      {query.isError ? (
        <div className="discover-blacklist-empty">
          {t('discover.blockedGenres.loadFailed', {
            defaultValue: "Couldn't load the blocked genres",
          })}
        </div>
      ) : blocked.length === 0 ? (
        <div className="discover-blacklist-empty">
          {query.isPending
            ? t('discover.blockedGenres.loading', { defaultValue: 'Loading...' })
            : t('discover.blockedGenres.empty', { defaultValue: 'No blocked genres' })}
        </div>
      ) : (
        blocked.map((g) => (
          <div key={g} className="discover-blacklist-item">
            <span className="discover-blacklist-name">{g}</span>
            <button
              type="button"
              className="discover-blacklist-remove"
              title={t('discover.blockedGenres.unblockGenre', {
                genre: g,
                defaultValue: 'Unblock {{genre}}',
              })}
              aria-label={t('discover.blockedGenres.unblockGenre', {
                genre: g,
                defaultValue: 'Unblock {{genre}}',
              })}
              disabled={busy}
              onClick={() =>
                change(
                  () => removeGenreBlock(g),
                  t('discover.blockedGenres.unblockedToast', {
                    genre: g,
                    defaultValue: '{{genre}} can be recommended again',
                  }),
                )
              }
            >
              ✕
            </button>
          </div>
        ))
      )}
    </section>
  );
}

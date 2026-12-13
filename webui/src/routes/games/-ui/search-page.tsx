/**
 * Games Search page (/games/search): mirrors Music's /search and Video's
 * /video-search as the primary Find surface for the DAT catalog.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';

import { addGameToWishlist, fetchGamesSetup, searchGamesCatalog } from '../-games.api';
import styles from './games.module.css';

function ownershipTone(owned: boolean, romsOwned: number, romsTotal: number) {
  if (owned) return 'success' as const;
  if (romsOwned > 0 && romsTotal > 0) return 'warning' as const;
  return 'neutral' as const;
}

function ownershipLabel(owned: boolean, romsOwned: number, romsTotal: number) {
  if (owned) return 'Owned';
  if (romsOwned > 0 && romsTotal > 0) return `Partial (${romsOwned}/${romsTotal})`;
  return 'Missing';
}

export function GamesSearchPage() {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState('');
  const [system, setSystem] = useState('');
  const trimmed = query.trim();

  const setup = useQuery({ queryKey: ['games', 'setup'], queryFn: fetchGamesSetup });
  const results = useQuery({
    queryKey: ['games', 'search', trimmed, system],
    queryFn: () => searchGamesCatalog(trimmed, system || undefined),
    enabled: trimmed.length > 0,
  });

  const wishlistMut = useMutation({
    mutationFn: (gameId: number) => addGameToWishlist({ game_id: gameId }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.('Added game to wishlist.', 'success');
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not add game to wishlist.',
        'error',
      );
    },
  });

  const systems = setup.data?.dat.systems ?? [];
  const hits = results.data?.results ?? [];

  return (
    <PageFrame>
      <PageHeader
        title="Search"
        subtitle="Find games across all loaded DAT catalogs — owned, partial, or missing."
      />
      <div className={styles.page}>
        <div className={styles.controls}>
          <input
            className={styles.searchInput}
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search games by title…"
            aria-label="Search games"
            autoFocus
          />
          <select
            className={styles.select}
            value={system}
            onChange={(event) => setSystem(event.target.value)}
            aria-label="Filter by system"
          >
            <option value="">All systems</option>
            {systems.map((entry) => (
              <option key={entry.code} value={entry.code}>
                {entry.name}
              </option>
            ))}
          </select>
        </div>

        {!trimmed ? (
          <p className={styles.empty}>
            Type a game title to search your DAT catalogs. Missing titles can be added straight to
            your wishlist.
          </p>
        ) : results.isPending ? (
          <Skeleton style={{ height: 200, borderRadius: 14 }} />
        ) : hits.length === 0 ? (
          <p className={styles.empty}>No catalog games matched &ldquo;{trimmed}&rdquo;.</p>
        ) : (
          <div className={styles.grid}>
            {hits.map((game) => (
              <article key={game.id} className={styles.card}>
                <Link
                  className={styles.cardLink}
                  to="/games/library/$gameId"
                  params={{ gameId: String(game.id) }}
                >
                  <div className={styles.art}>
                    {game.boxart_url ? (
                      <img src={game.boxart_url} alt={game.name} loading="lazy" />
                    ) : (
                      <span className={styles.artFallback}>{game.system.toUpperCase()}</span>
                    )}
                  </div>
                  <div className={styles.cardBody}>
                    <h3 className={styles.cardTitle}>{game.name}</h3>
                    <div className={styles.cardMeta}>
                      <span>{game.system.toUpperCase()}</span>
                      <Badge tone={ownershipTone(game.owned, game.roms_owned, game.roms_total)}>
                        {ownershipLabel(game.owned, game.roms_owned, game.roms_total)}
                      </Badge>
                    </div>
                  </div>
                </Link>
                {!game.owned && !game.wishlisted ? (
                  <div style={{ padding: '0 12px 12px' }}>
                    <button
                      type="button"
                      className={styles.buttonPlain}
                      style={{ width: '100%' }}
                      disabled={wishlistMut.isPending}
                      onClick={() => wishlistMut.mutate(game.id)}
                    >
                      + Wishlist
                    </button>
                  </div>
                ) : null}
              </article>
            ))}
          </div>
        )}
      </div>
    </PageFrame>
  );
}
